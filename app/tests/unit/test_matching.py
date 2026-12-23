"""Matching terms and the bonus on a deposit (OPR-010 to OPR-017)."""

from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.bank_store import TerminationReason
from domain.errors import AmountOutOfRangeError, CoefficientOutOfRange, LedgerInconsistent
from domain.ledger import MatchingReason
from domain.matching import (
    MatchingOutcome,
    MatchingRule,
    MatchingTerms,
    assess_deposit,
    check_terms,
)
from domain.money import MAX_MONEY_HALERS

# 2026-11-01 00:00 in Prague, the end of a rule valid until 2026-10-31.
END = 1_793_487_600_000


def make_rule(
    terms: MatchingTerms,
    *,
    drawn: int = 0,
    expires_at: int | None = None,
    ended: TerminationReason | None = None,
) -> MatchingRule:
    return MatchingRule("rule", "lego", terms, expires_at, drawn, ended)


@pytest.mark.parametrize(
    ("coefficient", "minimum", "budget", "drawn", "deposit", "bonus", "reason", "ends_as"),
    [
        (100, 10_000, 100_000, 0, 60_000, 60_000, "applied", None),
        (100, 10_000, 100_000, 0, 150_000, 100_000, "capped", "exhausted"),
        (100, 0, 100_000, 0, 100_000, 100_000, "applied", "exhausted"),
        (100, 0, 100_000, 88_000, 50_000, 12_000, "capped", "exhausted"),
        (100, 10_000, None, 0, 9_999, 0, "belowMinimum", None),
        (100, 10_000, None, 0, 10_000, 10_000, "applied", None),
        (200, 0, None, 0, 10_000, 20_000, "applied", None),
        (125, 0, None, 0, 10_000, 12_500, "applied", None),
        (50, 0, None, 0, 1, 1, "applied", None),
        (50, 0, None, 0, 2, 1, "applied", None),
        (1, 0, 10_000, 0, 1, 0, "zeroNoItem", None),
        (1, 0, None, 0, 49, 0, "zeroNoItem", None),
        (1, 0, None, 0, 50, 1, "applied", None),
        (1_000, 0, 10_000, 0, 2_000_000_000, 10_000, "capped", "exhausted"),
        (100, 0, 100, 100, 50, 0, "exhausted", "exhausted"),
        # Not in the issue: nothing is left, although the reason is an earlier one.
        (100, 10_000, 100, 100, 50, 0, "belowMinimum", "exhausted"),
    ],
)
def test_opr_017_outcome(
    coefficient: int,
    minimum: int,
    budget: int | None,
    drawn: int,
    deposit: int,
    bonus: int,
    reason: str,
    ends_as: str | None,
) -> None:
    rule = make_rule(MatchingTerms(coefficient, minimum, budget), drawn=drawn)
    assert assess_deposit(rule, deposit, END) == MatchingOutcome(
        matching_id="rule",
        reason=MatchingReason(reason),
        bonus_halers=bonus,
        remaining_halers=None if budget is None else budget - drawn - bonus,
        ends_as=None if ends_as is None else TerminationReason(ends_as),
    )


def test_opr_013_expiry_boundary() -> None:
    rule = make_rule(MatchingTerms(100, budget_halers=1_000), drawn=300, expires_at=END)
    assert assess_deposit(rule, 50, END - 1) == MatchingOutcome(
        "rule", MatchingReason.APPLIED, 50, 650, None
    )
    for now in (END, END + 1):
        assert assess_deposit(rule, 50, now) == MatchingOutcome(
            "rule", MatchingReason.EXPIRED, 0, 700, TerminationReason.EXPIRED
        )


@pytest.mark.parametrize("ended", TerminationReason)
def test_opr_017_first_reason_wins(ended: TerminationReason) -> None:
    # Expired, below the minimum and with no budget left, all at once.
    terms = MatchingTerms(100, min_deposit_halers=100, budget_halers=500)
    expired = make_rule(terms, drawn=500, expires_at=END)
    assert assess_deposit(expired, 99, END) == MatchingOutcome(
        "rule", MatchingReason.EXPIRED, 0, 0, TerminationReason.EXPIRED
    )
    # A rule that has ended cannot end again.
    assert assess_deposit(replace(expired, termination_reason=ended), 99, END) == MatchingOutcome(
        "rule", MatchingReason.INACTIVE, 0, 0, None
    )


def test_opr_012_coefficient_range() -> None:
    for coefficient in (1, 1_000):
        check_terms(MatchingTerms(coefficient))
    for coefficient in (0, -1, 1_001):
        with pytest.raises(CoefficientOutOfRange) as caught:
            check_terms(MatchingTerms(coefficient))
        error = caught.value
        assert (error.hundredths, error.minimum, error.maximum) == (coefficient, 1, 1_000)


def test_opr_014_zero_values() -> None:
    for minimum in (0, 9_999_999_999):
        check_terms(MatchingTerms(100, min_deposit_halers=minimum))
    for minimum in (-1, 10_000_000_000):
        with pytest.raises(AmountOutOfRangeError):
            check_terms(MatchingTerms(100, min_deposit_halers=minimum))
    for budget in (1, 9_999_999_999):
        check_terms(MatchingTerms(100, budget_halers=budget))
    for budget in (0, -1, 10_000_000_000):
        with pytest.raises(AmountOutOfRangeError):
            check_terms(MatchingTerms(100, budget_halers=budget))


@pytest.mark.parametrize("ended", [None, TerminationReason.EXHAUSTED])
def test_opr_016_overdrawn_budget_is_damage(ended: TerminationReason | None) -> None:
    rule = make_rule(MatchingTerms(100, budget_halers=100), drawn=101, ended=ended)
    with pytest.raises(LedgerInconsistent) as caught:
        assess_deposit(rule, 50, END)
    assert caught.value.matching_id == "rule"


def test_opr_010_allocation_must_be_positive() -> None:
    for allocation in (0, -1, MAX_MONEY_HALERS + 1):
        with pytest.raises(AmountOutOfRangeError):
            assess_deposit(make_rule(MatchingTerms(100)), allocation, END)


def test_opr_019_termination_reasons() -> None:
    # The values of the backup format, written out here.
    assert [str(reason) for reason in TerminationReason] == [
        "disabledByParent",
        "disabledArchivedEnvelope",
        "disabledArchivedProfile",
        "expired",
        "exhausted",
    ]


@given(
    allocation=st.integers(1, MAX_MONEY_HALERS),
    coefficient=st.integers(1, 1_000),
    remaining=st.integers(0, MAX_MONEY_HALERS),
    drawn=st.integers(0, MAX_MONEY_HALERS),
)
def test_opr_016_bonus_stays_within_the_budget(
    allocation: int, coefficient: int, remaining: int, drawn: int
) -> None:
    budget = max(1, min(drawn + remaining, MAX_MONEY_HALERS))
    drawn = min(drawn, budget)
    limited = make_rule(MatchingTerms(coefficient, budget_halers=budget), drawn=drawn)
    outcome = assess_deposit(limited, allocation, END)
    assert 0 <= outcome.bonus_halers <= budget - drawn
    assert outcome.remaining_halers == budget - drawn - outcome.bonus_halers

    unlimited = make_rule(MatchingTerms(coefficient), drawn=drawn)
    bonus = assess_deposit(unlimited, allocation, END).bonus_halers
    assert bonus == (allocation * coefficient + 50) // 100
