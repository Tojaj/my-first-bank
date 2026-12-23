"""Settlement of due interest cycles (TIM-002, TIM-003, TIM-017)."""

from collections.abc import Iterable

from django.db import transaction
from django.db.models import Max, OuterRef, Subquery, Sum

from domain.errors import LedgerInconsistent
from domain.ledger import interest_operation_id
from domain.schedule import NextCycle, following_cycle
from domain.settlement import AssessedEnvelope, CycleRow, assess_envelope, interest_items
from persistence.bank import BankStore
from persistence.ledger import LedgerStore
from persistence.models import BankConfiguration, CompletedCycle, CompletedCycleRow, Envelope


class InterestSettler:
    """Implements `domain.gateway.DueCycleSettler`."""

    def __init__(self) -> None:
        self._bank = BankStore()
        self._ledger = LedgerStore()

    def settle_due(self, now_utc_ms: int) -> None:
        # Each cycle in its own transaction: it stays settled whatever happens to the next one.
        while self._settle_next(now_utc_ms):
            pass

    def _settle_next(self, now_utc_ms: int) -> bool:
        """Settle the stored next cycle if it is due; return whether it was."""
        with transaction.atomic(durable=True):
            # Read here and not once for all cycles, so that nothing stale is ever posted.
            configuration = self._bank.configuration()
            if configuration is None:
                return False  # not activated, so there is no cycle either
            cycle = configuration.next_cycle
            _require_after_completed(cycle)
            if cycle.scheduled_for_utc_ms > now_utc_ms:
                return False

            rows = [
                assess_envelope(
                    envelope, configuration.global_rate_units, configuration.rate_period
                )
                for envelope in _active_envelopes()
            ]
            _store_completed(cycle, now_utc_ms, rows)
            if items := interest_items(cycle.cycle_id, rows):
                operation_id = interest_operation_id(cycle.cycle_id)
                self._ledger.post_operation(operation_id, now_utc_ms, items)
            _store_next(following_cycle(configuration.schedule, cycle))
            return True


def _require_after_completed(cycle: NextCycle) -> None:
    """The boundary that no cycle may cross backwards (TIM-010 point 2)."""
    latest = CompletedCycle.objects.aggregate(latest=Max("scheduled_for"))["latest"]
    if latest is not None and cycle.scheduled_for_utc_ms <= latest:
        raise LedgerInconsistent(cycle_id=cycle.cycle_id)


def _active_envelopes() -> list[AssessedEnvelope]:
    """Every envelope that takes part in a new cycle, read with one query."""
    latest_row = CompletedCycleRow.objects.filter(envelope=OuterRef("pk")).order_by(
        "-cycle__scheduled_for"
    )
    envelopes = (
        Envelope.objects.filter(archived=False, profile__archived=False)
        .annotate(
            balance=Sum("items__balance_delta_halers", default=0),
            # No row, no carry: the envelope is new.
            carry=Subquery(latest_row.values("carry_after")[:1]),
        )
        .order_by("id")
        .values_list("id", "profile_id", "balance", "custom_rate_units", "carry")
    )
    return [
        AssessedEnvelope(envelope_id, child_id, balance, individual_rate_units, carry or 0)
        for envelope_id, child_id, balance, individual_rate_units, carry in envelopes
    ]


def _store_completed(cycle: NextCycle, now_utc_ms: int, rows: Iterable[CycleRow]) -> None:
    CompletedCycle.objects.create(
        cycle_id=cycle.cycle_id,
        scheduled_for=cycle.scheduled_for_utc_ms,
        actual_processed_at_utc_ms=now_utc_ms,
    )
    CompletedCycleRow.objects.bulk_create(completed_cycle_row(cycle.cycle_id, row) for row in rows)


def completed_cycle_row(cycle_id: str, row: CycleRow) -> CompletedCycleRow:
    """The calculated row of one envelope, ready to be stored."""
    return CompletedCycleRow(
        cycle_id=cycle_id,
        child_id=row.child_id,
        envelope_id=row.envelope_id,
        base_halers=row.base_halers,
        rate_units=row.rate_units,
        rate_source_kind=row.rate_source.value,
        interest_halers=row.interest_halers,
        capped=row.capped,
        carry_after=row.carry_after,
    )


def _store_next(cycle: NextCycle) -> None:
    BankConfiguration.objects.update(
        next_cycle_requested_local_date=cycle.requested_local_date,
        next_cycle_requested_local_time=cycle.requested_local_time,
        next_cycle_scheduled_for=cycle.scheduled_for_utc_ms,
        next_cycle_zone_id=cycle.zone_id,
        next_cycle_utc_offset_seconds=cycle.utc_offset_seconds,
    )
