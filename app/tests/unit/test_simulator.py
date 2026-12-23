"""Savings simulator (TIM-025, TIM-022 points 5 and 6)."""

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from domain.errors import AmountOutOfRangeError, RateOutOfRange, WeeksOutOfRange
from domain.interest import RatePeriod
from domain.money import MAX_MONEY_HALERS
from domain.simulator import (
    BalanceAfter,
    LimitReached,
    NotWithinHorizon,
    Reached,
    Unreachable,
    balance_after,
    weeks_to_goal,
)

WEEK, MONTH, YEAR = RatePeriod.WEEK, RatePeriod.MONTH, RatePeriod.YEAR


@pytest.mark.parametrize(
    ("balance", "deposit", "units", "goal", "result"),
    [
        (100, 0, 0, 100, Reached(0, 100)),
        (0, 0, 100, 0, Reached(0, 0)),
        (0, 0, 100, 100, Unreachable()),
        (100, 0, 0, 101, Unreachable()),
        (0, 1, 0, 5_200, Reached(5_200, 5_200)),
        (0, 1, 0, 5_201, NotWithinHorizon(5_200)),
        (6_000_000_000, 0, 10_000, 9_000_000_000, LimitReached(1, 6_000_000_000)),
        (100_000, 0, 100, 103_030, Reached(3, 103_030)),
        # The remainder alone moves this balance: 1 % of 1 haler pays after 100 weeks.
        (1, 0, 100, 2, Reached(100, 2)),
        # The first week pays 0.9999 halers, so a remainder not starting at 0 would show.
        (9_999, 0, 1, 10_000, Reached(2, 10_000)),
        # Exactly the maximum is still valid; one haler more is not.
        (9_999_999_998, 1, 0, MAX_MONEY_HALERS, Reached(1, MAX_MONEY_HALERS)),
        (9_999_999_996, 2, 0, MAX_MONEY_HALERS, LimitReached(2, 9_999_999_998)),
    ],
)
def test_tim_025_weeks_to_goal(balance: int, deposit: int, units: int, goal: int, result) -> None:
    assert weeks_to_goal(balance, deposit, units, WEEK, goal) == result


@pytest.mark.parametrize(
    ("balance", "deposit", "units", "period", "weeks", "result"),
    [
        (100_000, 0, 100, WEEK, 3, BalanceAfter(103_030)),
        (0, 10_000, 100, WEEK, 2, BalanceAfter(20_301)),
        (40_000, 0, 100, YEAR, 2, BalanceAfter(40_015)),
        # 923 + 10 000/130 000, then 931 + 91 000/130 000 with the remainder.
        (100_000, 0, 400, MONTH, 2, BalanceAfter(101_854)),
        (9_999, 0, 1, WEEK, 1, BalanceAfter(9_999)),
        (500, 0, 0, WEEK, 5_200, BalanceAfter(500)),
        (500, 7, 100, WEEK, 0, BalanceAfter(500)),
        (9_999_999_999, 1, 0, WEEK, 1, LimitReached(1, 9_999_999_999)),
        (9_999_999_998, 1, 0, WEEK, 1, BalanceAfter(9_999_999_999)),
        # 1 % is 99 009 900.99, which fills the balance to exactly the maximum.
        (9_900_990_099, 0, 100, WEEK, 1, BalanceAfter(9_999_999_999)),
        # 1 % is 99 009 901, one haler over it.
        (9_900_990_100, 0, 100, WEEK, 1, LimitReached(1, 9_900_990_100)),
        (3_000_000_000, 0, 10_000, WEEK, 5, LimitReached(2, 6_000_000_000)),
    ],
)
def test_tim_025_balance_after(
    balance: int, deposit: int, units: int, period: RatePeriod, weeks: int, result
) -> None:
    assert balance_after(balance, deposit, units, period, weeks) == result


@pytest.mark.parametrize("weeks", [-1, 5_201, 6_000])
def test_tim_025_number_of_weeks_is_not_clipped(weeks: int) -> None:
    with pytest.raises(WeeksOutOfRange) as caught:
        balance_after(500, 0, 0, WEEK, weeks)
    assert (caught.value.weeks, caught.value.maximum) == (weeks, 5_200)


@pytest.mark.parametrize("invalid", [-1, MAX_MONEY_HALERS + 1])
def test_tim_025_amounts_are_validated_before_shortcuts(invalid: int) -> None:
    # Without the invalid value, each of these is answered in 0 weeks or as unreachable.
    for balance, deposit, goal in [(invalid, 0, 0), (200, invalid, 100), (0, 0, invalid)]:
        with pytest.raises(AmountOutOfRangeError):
            weeks_to_goal(balance, deposit, 0, WEEK, goal)
    for balance, deposit in [(invalid, 0), (0, invalid)]:
        with pytest.raises(AmountOutOfRangeError):
            balance_after(balance, deposit, 0, WEEK, 0)


@pytest.mark.parametrize(
    ("units", "period"), [(-1, WEEK), (10_001, WEEK), (40_001, MONTH), (520_001, YEAR)]
)
def test_tim_025_rate_is_validated_before_shortcuts(units: int, period: RatePeriod) -> None:
    with pytest.raises(RateOutOfRange):
        weeks_to_goal(200, 0, units, period, 100)
    with pytest.raises(RateOutOfRange):
        balance_after(200, 0, units, period, 0)


@given(
    balance=st.integers(0, 1_000_000),
    deposit=st.integers(0, 100_000),
    # Per mille of the maximum rate, so that every period gets its whole range.
    per_mille=st.integers(0, 1_000),
    period=st.sampled_from(RatePeriod),
    growth=st.integers(1, 10_000_000),
)
def test_tim_025_both_variants_agree(
    balance: int, deposit: int, per_mille: int, period: RatePeriod, growth: int
) -> None:
    units = period.max_rate_units * per_mille // 1_000
    goal = balance + growth
    result = weeks_to_goal(balance, deposit, units, period, goal)
    assert isinstance(result, Unreachable) == (deposit == 0 and (balance == 0 or units == 0))
    assume(isinstance(result, Reached))
    assert isinstance(result, Reached)
    assert result.weeks > 0
    reached = balance_after(balance, deposit, units, period, result.weeks)
    assert reached == BalanceAfter(result.balance_halers)
    assert result.balance_halers >= goal
    before = balance_after(balance, deposit, units, period, result.weeks - 1)
    assert isinstance(before, BalanceAfter)
    assert before.balance_halers < goal
