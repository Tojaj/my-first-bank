"""Splitting a child's deposit among envelopes (OPR-001 to OPR-005)."""

from collections.abc import Sequence
from dataclasses import dataclass

from domain.errors import AllocationExceedsTotal
from domain.money import require_non_negative_amount, require_positive_amount


@dataclass(frozen=True)
class DepositPart:
    """What a parent entered for one envelope; it may be zero or repeat an envelope."""

    envelope_id: str
    amount_halers: int


@dataclass(frozen=True)
class DepositLine:
    """The final amount for one envelope, always positive."""

    envelope_id: str
    amount_halers: int
    # Part of the amount that was added automatically; only the default envelope can have it.
    remainder_halers: int = 0


def allocate_deposit(
    total_halers: int, parts: Sequence[DepositPart], default_envelope_id: str
) -> tuple[DepositLine, ...]:
    """Return one line per envelope; the amounts add up to the total.

    The lines keep the order in which the envelopes were entered. The default envelope comes last
    if it gets only the remainder.
    """
    # Every amount before any sum, or a negative part could hide in one (OPR-005).
    require_positive_amount(total_halers)
    for part in parts:
        require_non_negative_amount(part.amount_halers)

    amounts: dict[str, int] = {}
    for part in parts:
        if part.amount_halers:
            amounts[part.envelope_id] = amounts.get(part.envelope_id, 0) + part.amount_halers
    remainder = total_halers - sum(amounts.values())
    if remainder < 0:
        raise AllocationExceedsTotal(excess_halers=-remainder)
    if remainder:
        amounts[default_envelope_id] = amounts.get(default_envelope_id, 0) + remainder
    return tuple(
        DepositLine(envelope_id, amount, remainder if envelope_id == default_envelope_id else 0)
        for envelope_id, amount in amounts.items()
    )
