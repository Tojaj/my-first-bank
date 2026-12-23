"""The interest of one cycle for all envelopes of the bank (TIM-003, TIM-024)."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from domain.interest import RatePeriod, credit_interest
from domain.ledger import ItemType, PlannedItem


class RateSource(StrEnum):
    """Where the rate of an envelope came from, with the values of the backup schema."""

    GLOBAL = "global"
    INDIVIDUAL = "individual"


@dataclass(frozen=True)
class AssessedEnvelope:
    """An active envelope just before the cycle."""

    envelope_id: str
    child_id: str
    balance_halers: int
    # None: the global rate applies. 0 is a rate of its own (TIM-022 point 2).
    individual_rate_units: int | None
    # `carry_after` of its latest earlier cycle, otherwise 0.
    carry: int


@dataclass(frozen=True)
class CycleRow:
    """How the interest of one envelope was calculated, also when it is 0 (TIM-024 point 2)."""

    envelope_id: str
    child_id: str
    base_halers: int
    rate_units: int
    rate_source: RateSource
    interest_halers: int
    capped: bool
    carry_after: int


def assess_envelope(
    envelope: AssessedEnvelope, global_rate_units: int, period: RatePeriod
) -> CycleRow:
    """Calculate the row of one envelope; an individual rate goes before the global one."""
    if envelope.individual_rate_units is None:
        source, units = RateSource.GLOBAL, global_rate_units
    else:
        source, units = RateSource.INDIVIDUAL, envelope.individual_rate_units
    interest = credit_interest(envelope.balance_halers, units, period, envelope.carry)
    return CycleRow(
        envelope_id=envelope.envelope_id,
        child_id=envelope.child_id,
        base_halers=envelope.balance_halers,
        rate_units=units,
        rate_source=source,
        interest_halers=interest.interest_halers,
        capped=interest.capped,
        carry_after=interest.carry_after,
    )


def interest_items(cycle_id: str, rows: Iterable[CycleRow]) -> list[PlannedItem]:
    """The items of the cycle's one operation; a zero result has none (TIM-003 point 2)."""
    return [
        PlannedItem(row.envelope_id, ItemType.INTEREST, row.interest_halers, cycle_id=cycle_id)
        for row in rows
        if row.interest_halers > 0
    ]
