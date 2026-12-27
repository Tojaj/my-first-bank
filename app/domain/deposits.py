"""Splitting a child's deposit among envelopes and matching it (OPR-001 to OPR-005, OPR-010)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from domain.errors import AllocationExceedsTotal
from domain.matching import MatchingOutcome, MatchingRule, assess_deposit
from domain.money import require_non_negative_amount, require_positive_amount

HALERS_PER_CROWN = 100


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
    # What the parent adds to the amount (OPR-012); not a part of it.
    bonus_halers: int = 0


@dataclass(frozen=True)
class MatchedLine:
    """A line with its bonus and what the matching rule of its envelope did."""

    line: DepositLine
    # None: the envelope never had a rule (OPR-017 point 1).
    outcome: MatchingOutcome | None


def split_evenly(total_halers: int, envelope_ids: Sequence[str]) -> list[DepositPart]:
    """The same part for each envelope, as if a parent had typed it (OPR-001 point 6).

    In whole crowns, or in halers if there is less than one crown for each. `allocate_deposit`
    then adds what is left to the default envelope.
    """
    unit = HALERS_PER_CROWN if total_halers >= HALERS_PER_CROWN * len(envelope_ids) else 1
    share = total_halers // (unit * len(envelope_ids)) * unit
    return [DepositPart(envelope_id, share) for envelope_id in envelope_ids]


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


def match_deposit(
    lines: Sequence[DepositLine], rules: Mapping[str, MatchingRule | None], now_utc_ms: int
) -> tuple[MatchedLine, ...]:
    """Add the bonus to every line. Both the summary and the posting use this (DAT-011).

    `lines` come from `allocate_deposit`: a bonus is calculated once from the whole amount for an
    envelope (OPR-010, OPR-012). `rules` has the current rule of the envelope of every line.
    """

    def match(line: DepositLine) -> MatchedLine:
        rule = rules[line.envelope_id]
        if rule is None:
            return MatchedLine(line, None)
        outcome = assess_deposit(rule, line.amount_halers, now_utc_ms)
        return MatchedLine(replace(line, bonus_halers=outcome.bonus_halers), outcome)

    return tuple(match(line) for line in lines)
