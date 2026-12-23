"""The whole bank read or stored at once, for an export and an import (SPR-021).

Only the write gateway may call these functions, inside its transaction: everything must come from
one moment, and an import must happen as a whole or not at all.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from itertools import batched
from typing import Any

from django.db import connection
from django.db.models import Model
from django.db.transaction import TransactionManagementError

from domain.backup import (
    BackupEnvelope,
    BackupProfile,
    BackupRule,
    BankData,
    CompletedCycle,
    RuleEnd,
)
from domain.bank_store import EnvelopeSettings
from domain.ledger import PostedItem, PostedOperation
from domain.matching import MatchingTerms, TerminationReason
from domain.settlement import CycleRow, RateSource
from persistence import models
from persistence.bank import BankStore, rule_columns
from persistence.ledger import posted_operation
from persistence.settlement import completed_cycle_row

# Rows that refer to others come before them; the self-references of items do not matter.
_TABLES: tuple[type[Model], ...] = (
    models.Item,
    models.CompletedCycleRow,
    models.CompletedCycle,
    models.Operation,
    models.MatchingRule,
    models.Envelope,
    models.Profile,
    models.BankConfiguration,
)
# Keeps few model objects in memory at a time; a long history has over 100 000 items.
_BATCH = 2_000


def load_bank() -> BankData | None:
    """Read the bank, or return None before its activation."""
    configuration = BankStore().configuration()
    if configuration is None:
        return None
    envelopes = tuple(_envelopes())
    default_ids = {
        envelope.profile_id: envelope.id for envelope in envelopes if envelope.is_default
    }
    return BankData(
        configuration=configuration,
        completed_cycles=tuple(_completed_cycles()),
        profiles=tuple(
            BackupProfile(
                id=profile.id,
                name=profile.name,
                archived=profile.archived,
                default_envelope_id=default_ids[profile.id],
            )
            for profile in models.Profile.objects.all()
        ),
        envelopes=envelopes,
        rules=tuple(_rules()),
        operations=tuple(_operations()),
    )


def clear_bank() -> None:
    """Delete the bank with all its history; accounts and `app_state` stay."""
    _require_transaction()
    with connection.cursor() as cursor:
        for model in _TABLES:
            # Not delete(), which refuses posted rows. SQLite checks the links at the commit.
            table = connection.ops.quote_name(model._meta.db_table)
            cursor.execute(f"DELETE FROM {table}")  # noqa: S608 - names from the models


def store_bank(bank: BankData) -> None:
    """Store a checked bank as it is; there must be none."""
    _require_transaction()
    BankStore().add_configuration(bank.configuration)
    models.Profile.objects.bulk_create(
        models.Profile(id=profile.id, name=profile.name, archived=profile.archived)
        for profile in bank.profiles
    )
    models.Envelope.objects.bulk_create(
        models.Envelope(
            id=envelope.id,
            profile_id=envelope.profile_id,
            name=envelope.settings.name,
            description=envelope.settings.description,
            target_amount_halers=envelope.settings.goal_halers,
            custom_rate_units=envelope.individual_rate_units,
            archived=envelope.archived,
            is_default=envelope.is_default,
        )
        for envelope in bank.envelopes
    )
    models.MatchingRule.objects.bulk_create(
        models.MatchingRule(
            matching_id=rule.id,
            envelope_id=rule.envelope_id,
            termination_reason=rule.end and rule.end.reason.value,
            recognized_at_utc_ms=rule.end and rule.end.recognized_at_utc_ms,
            created_at_utc_ms=rule.created_at_utc_ms,
            **rule_columns(rule.terms, rule.expires_at_utc_ms),
        )
        for rule in bank.rules
    )
    _insert(
        models.CompletedCycle,
        (
            models.CompletedCycle(
                cycle_id=cycle.cycle_id,
                scheduled_for=cycle.scheduled_for_utc_ms,
                actual_processed_at_utc_ms=cycle.processed_at_utc_ms,
            )
            for cycle in bank.completed_cycles
        ),
    )
    _insert(
        models.CompletedCycleRow,
        (
            completed_cycle_row(cycle.cycle_id, row)
            for cycle in bank.completed_cycles
            for row in cycle.rows
        ),
    )
    _insert(
        models.Operation,
        (
            models.Operation(
                operation_id=operation.operation_id,
                operation_sequence=operation.sequence,
                posted_at_utc_ms=operation.posted_at_utc_ms,
            )
            for operation in bank.operations
        ),
    )
    _insert(
        models.Item,
        (
            _item(operation.operation_id, position, item)
            for operation in bank.operations
            for position, item in enumerate(operation.items, start=1)
        ),
    )


def _require_transaction() -> None:
    if not connection.in_atomic_block:
        raise TransactionManagementError("replacing the bank needs an open transaction")


def _insert(model: type[Any], rows: Iterable[Model]) -> None:
    for batch in batched(rows, _BATCH, strict=False):
        model.objects.bulk_create(batch)


def _envelopes() -> Iterator[BackupEnvelope]:
    for row in models.Envelope.objects.all():
        yield BackupEnvelope(
            id=row.id,
            profile_id=row.profile_id,
            settings=EnvelopeSettings(row.name, row.description, row.target_amount_halers),
            individual_rate_units=row.custom_rate_units,
            archived=row.archived,
            is_default=row.is_default,
        )


def _rules() -> Iterator[BackupRule]:
    for row in models.MatchingRule.objects.all():
        end = None
        # The database allows only both or neither.
        if row.termination_reason is not None and row.recognized_at_utc_ms is not None:
            end = RuleEnd(TerminationReason(row.termination_reason), row.recognized_at_utc_ms)
        yield BackupRule(
            id=row.matching_id,
            envelope_id=row.envelope_id,
            terms=MatchingTerms(
                coefficient_hundredths=row.coefficient_hundredths,
                min_deposit_halers=row.min_deposit_halers,
                budget_halers=row.total_budget_halers,
                expires_date=row.expires_date,
            ),
            expires_at_utc_ms=row.expires_at_utc_ms,
            end=end,
            created_at_utc_ms=row.created_at_utc_ms,
        )


def _completed_cycles() -> Iterator[CompletedCycle]:
    rows: defaultdict[str, list[CycleRow]] = defaultdict(list)
    for row in models.CompletedCycleRow.objects.iterator(_BATCH):
        rows[row.cycle_id].append(
            CycleRow(
                envelope_id=row.envelope_id,
                child_id=row.child_id,
                base_halers=row.base_halers,
                rate_units=row.rate_units,
                rate_source=RateSource(row.rate_source_kind),
                interest_halers=row.interest_halers,
                capped=row.capped,
                carry_after=row.carry_after,
            )
        )
    for cycle in models.CompletedCycle.objects.iterator(_BATCH):
        yield CompletedCycle(
            scheduled_for_utc_ms=cycle.scheduled_for,
            processed_at_utc_ms=cycle.actual_processed_at_utc_ms,
            rows=tuple(rows[cycle.cycle_id]),
        )


def _operations() -> Iterator[PostedOperation]:
    items: defaultdict[str, list[models.Item]] = defaultdict(list)
    for item in models.Item.objects.order_by("position").iterator(_BATCH):
        items[item.operation_id].append(item)
    for operation in models.Operation.objects.iterator(_BATCH):
        yield posted_operation(operation, items.pop(operation.operation_id))


def _item(operation_id: str, position: int, item: PostedItem) -> models.Item:
    return models.Item(
        item_id=item.item_id,
        operation_id=operation_id,
        position=position,
        child_id=item.child_id,
        envelope_id=item.envelope_id,
        envelope_name_at_time=item.envelope_name_at_time,
        type=item.type.value,
        balance_delta_halers=item.delta_halers,
        note=item.note,
        correction_category=item.correction_category and item.correction_category.value,
        correction_ref_item_id=item.correction_ref_item_id,
        matching_id=item.matching_id,
        matching_reason=item.matching_reason and item.matching_reason.value,
        source_deposit_item_id=item.source_deposit_item_id,
        cycle_id=item.cycle_id,
    )
