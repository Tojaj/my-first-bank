"""Terms of a matching rule and the bonus it adds to a child's deposit (OPR-010 to OPR-017).

The preview and the posting both use `assess_deposit`, so they cannot differ. Nothing here
posts an item or ends a rule.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from domain.errors import CoefficientOutOfRange, LedgerInconsistent
from domain.ledger import MatchingReason
from domain.money import require_non_negative_amount, require_positive_amount

_MIN_COEFFICIENT = 1
_MAX_COEFFICIENT = 1_000


class TerminationReason(StrEnum):
    """Why a matching rule ended for good (OPR-019); values as in the backup format."""

    DISABLED_BY_PARENT = "disabledByParent"
    ARCHIVED_ENVELOPE = "disabledArchivedEnvelope"
    ARCHIVED_PROFILE = "disabledArchivedProfile"
    EXPIRED = "expired"
    EXHAUSTED = "exhausted"


@dataclass(frozen=True, slots=True)
class MatchingTerms:
    """What a parent enters about a matching rule. `None` means no limit and is never 0."""

    # What the parent adds to 1 Kč of the child, in hundredths (OPR-011, OPR-012).
    coefficient_hundredths: int
    min_deposit_halers: int = 0
    budget_halers: int | None = None
    # The last day of the rule in the zone of the bank (OPR-013).
    expires_date: date | None = None


@dataclass(frozen=True, slots=True)
class MatchingRule:
    """Current state of a matching rule."""

    id: str
    envelope_id: str
    terms: MatchingTerms
    # None: no end. The rule holds only before this instant (OPR-013).
    expires_at_utc_ms: int | None
    # Sum of the bonuses the rule has paid (OPR-016 point 7).
    drawn_halers: int
    # None: no end is recorded, although the rule may have expired already (OPR-019 point 4).
    termination_reason: TerminationReason | None


@dataclass(frozen=True, slots=True)
class MatchingOutcome:
    """What a rule does with one deposit, and why."""

    matching_id: str
    reason: MatchingReason
    bonus_halers: int
    # Budget left after this deposit; None: no budget.
    remaining_halers: int | None
    # Why the deposit ends the rule, if it does.
    ends_as: TerminationReason | None


def check_terms(terms: MatchingTerms) -> None:
    """Raise a `DomainError` unless the terms are within their limits (OPR-012, OPR-014)."""
    if not _MIN_COEFFICIENT <= terms.coefficient_hundredths <= _MAX_COEFFICIENT:
        raise CoefficientOutOfRange(
            hundredths=terms.coefficient_hundredths,
            minimum=_MIN_COEFFICIENT,
            maximum=_MAX_COEFFICIENT,
        )
    require_non_negative_amount(terms.min_deposit_halers)
    if terms.budget_halers is not None:
        require_positive_amount(terms.budget_halers)


def has_expired(expires_at_utc_ms: int | None, now_utc_ms: int) -> bool:
    """Whether the end of a rule has come; the instant itself is already after it (OPR-013)."""
    return expires_at_utc_ms is not None and now_utc_ms >= expires_at_utc_ms


def assess_deposit(rule: MatchingRule, allocation_halers: int, now_utc_ms: int) -> MatchingOutcome:
    """The outcome of the rule for the whole amount deposited into its envelope (OPR-017)."""
    require_positive_amount(allocation_halers)
    remaining = _remaining_budget(rule)
    reason, bonus = _reason_and_bonus(rule, remaining, allocation_halers, now_utc_ms)
    if remaining is not None:
        remaining -= bonus
    ends_as = None
    if reason is MatchingReason.EXPIRED:
        ends_as = TerminationReason.EXPIRED
    elif remaining == 0 and reason is not MatchingReason.INACTIVE:
        ends_as = TerminationReason.EXHAUSTED
    return MatchingOutcome(rule.id, reason, bonus, remaining, ends_as)


def _remaining_budget(rule: MatchingRule) -> int | None:
    if rule.terms.budget_halers is None:
        return None
    remaining = rule.terms.budget_halers - rule.drawn_halers
    if remaining < 0:
        raise LedgerInconsistent(matching_id=rule.id)
    return remaining


def _reason_and_bonus(
    rule: MatchingRule, remaining: int | None, allocation_halers: int, now_utc_ms: int
) -> tuple[MatchingReason, int]:
    """The first reason that applies, in the order of OPR-017 point 2, and its bonus."""
    if rule.termination_reason is not None:
        return MatchingReason.INACTIVE, 0
    if has_expired(rule.expires_at_utc_ms, now_utc_ms):
        return MatchingReason.EXPIRED, 0
    if allocation_halers < rule.terms.min_deposit_halers:
        return MatchingReason.BELOW_MINIMUM, 0
    if remaining == 0:
        return MatchingReason.EXHAUSTED, 0
    # HALF_UP to whole halers (OPR-012 point 4).
    theoretical = (allocation_halers * rule.terms.coefficient_hundredths + 50) // 100
    if theoretical == 0:
        return MatchingReason.ZERO_NO_ITEM, 0
    if remaining is not None and theoretical > remaining:
        return MatchingReason.CAPPED, remaining
    return MatchingReason.APPLIED, theoretical
