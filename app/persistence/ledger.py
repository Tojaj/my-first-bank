"""The ledger in the database: posting operations, balances and metrics (DAT-001, DAT-010)."""

import uuid
from collections.abc import Sequence

from django.db import connection
from django.db.models import Max, QuerySet, Sum
from django.db.transaction import TransactionManagementError

from domain.errors import UnknownId
from domain.ledger import (
    CorrectionCategory,
    EnvelopeState,
    ItemType,
    MatchingReason,
    Metrics,
    PlannedItem,
    PostedItem,
    PostedOperation,
    check_operation,
    check_operation_id,
    metrics_from_sums,
)
from persistence.models import Envelope, Item, Operation, Profile


class LedgerStore:
    """Implements `domain.ledger.LedgerView`. Keeps no state: everything is read when asked for.

    Every method that takes the ID of an envelope, profile or item raises `UnknownId` if there is
    none. Balances and metrics include archived envelopes (DAT-005).
    """

    def envelope(self, envelope_id: str) -> EnvelopeState:
        return _envelope_state(Envelope.objects.filter(id=envelope_id), envelope_id)

    def default_envelope(self, profile_id: str) -> EnvelopeState:
        return _envelope_state(
            Envelope.objects.filter(profile_id=profile_id, is_default=True), profile_id
        )

    def item_envelope_id(self, item_id: str) -> str:
        item = Item.objects.filter(item_id=item_id).first()
        if item is None:
            raise UnknownId(unknown_id=item_id)
        return item.envelope_id

    def envelope_balance(self, envelope_id: str) -> int:
        return _balance(_envelope_items(envelope_id))

    def child_balance(self, profile_id: str) -> int:
        return _balance(_child_items(profile_id))

    def envelope_metrics(self, envelope_id: str) -> Metrics:
        return _metrics(_envelope_items(envelope_id))

    def child_metrics(self, profile_id: str) -> Metrics:
        return _metrics(_child_items(profile_id))

    def find_operation(self, operation_id: str) -> PostedOperation | None:
        """Return the posted operation, equal to what `post_operation` returned, or None."""
        operation = Operation.objects.filter(operation_id=operation_id).first()
        if operation is None:
            return None
        items = Item.objects.filter(operation_id=operation_id).order_by("position")
        return posted_operation(operation, items)

    def post_operation(
        self, operation_id: str, now_utc_ms: int, items: Sequence[PlannedItem]
    ) -> PostedOperation:
        """Check and store an operation; a `DomainError` or `ValueError` means nothing was written.

        Only the write gateway may call this, in its transaction: the checks, the sequence number
        and the rows must see the same state (DAT-010).
        """
        if not connection.in_atomic_block:
            raise TransactionManagementError("post_operation needs an open transaction")
        _require_integers(now_utc_ms, *(item.delta_halers for item in items))
        check_operation(self, items)
        check_operation_id(operation_id, items)

        last = Operation.objects.aggregate(last=Max("operation_sequence", default=0))["last"]
        operation = Operation.objects.create(
            operation_id=operation_id, operation_sequence=last + 1, posted_at_utc_ms=now_utc_ms
        )
        envelopes = Envelope.objects.in_bulk({item.envelope_id for item in items})
        item_ids = [str(uuid.uuid4()) for _ in items]
        rows = [
            Item(
                item_id=item_ids[position - 1],
                operation=operation,
                position=position,
                child_id=envelopes[item.envelope_id].profile_id,
                envelope_id=item.envelope_id,
                envelope_name_at_time=envelopes[item.envelope_id].name,
                type=item.type.value,
                balance_delta_halers=item.delta_halers,
                note=item.note,
                correction_category=item.correction_category and item.correction_category.value,
                correction_ref_item_id=item.correction_ref_item_id,
                cycle_id=item.cycle_id,
                matching_id=item.matching_id,
                matching_reason=item.matching_reason and item.matching_reason.value,
                source_deposit_item_id=item.source_position and item_ids[item.source_position - 1],
            )
            for position, item in enumerate(items, start=1)
        ]
        Item.objects.bulk_create(rows)
        return posted_operation(operation, rows)


def _envelope_state(envelopes: QuerySet[Envelope], searched_id: str) -> EnvelopeState:
    envelope = envelopes.select_related("profile").first()
    if envelope is None:
        raise UnknownId(unknown_id=searched_id)
    return EnvelopeState(
        id=envelope.id,
        profile_id=envelope.profile_id,
        name=envelope.name,
        is_default=envelope.is_default,
        archived=envelope.archived,
        profile_archived=envelope.profile.archived,
        balance_halers=_balance(Item.objects.filter(envelope_id=envelope.id)),
    )


def _envelope_items(envelope_id: str) -> QuerySet[Item]:
    if not Envelope.objects.filter(id=envelope_id).exists():
        raise UnknownId(unknown_id=envelope_id)
    return Item.objects.filter(envelope_id=envelope_id)


def _child_items(profile_id: str) -> QuerySet[Item]:
    if not Profile.objects.filter(id=profile_id).exists():
        raise UnknownId(unknown_id=profile_id)
    return Item.objects.filter(child_id=profile_id)


def _balance(items: QuerySet[Item]) -> int:
    return items.aggregate(balance=Sum("balance_delta_halers", default=0))["balance"]


def _metrics(items: QuerySet[Item]) -> Metrics:
    sums = items.values_list("type", "correction_category").annotate(Sum("balance_delta_halers"))
    return metrics_from_sums(
        (ItemType(item_type), _category(category), halers) for item_type, category, halers in sums
    )


def _category(value: str | None) -> CorrectionCategory | None:
    return None if value is None else CorrectionCategory(value)


def _matching_reason(value: str | None) -> MatchingReason | None:
    return None if value is None else MatchingReason(value)


def _require_integers(*values: int) -> None:
    """Refuse floats at run time too: Django would silently cut 1.5 to 1 when storing it."""
    for value in values:
        if type(value) is not int:
            raise TypeError(f"expected an integer, got {value!r}")


def posted_operation(
    operation: Operation, items: Sequence[Item] | QuerySet[Item]
) -> PostedOperation:
    """The stored operation as a value; `items` must be in the order of `position`."""
    return PostedOperation(
        operation_id=operation.operation_id,
        sequence=operation.operation_sequence,
        posted_at_utc_ms=operation.posted_at_utc_ms,
        items=tuple(
            PostedItem(
                item_id=item.item_id,
                child_id=item.child_id,
                envelope_id=item.envelope_id,
                envelope_name_at_time=item.envelope_name_at_time,
                type=ItemType(item.type),
                delta_halers=item.balance_delta_halers,
                note=item.note,
                correction_category=_category(item.correction_category),
                correction_ref_item_id=item.correction_ref_item_id,
                cycle_id=item.cycle_id,
                matching_id=item.matching_id,
                matching_reason=_matching_reason(item.matching_reason),
                source_deposit_item_id=item.source_deposit_item_id,
            )
            for item in items
        ),
    )
