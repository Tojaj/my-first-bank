"""Rate rules and the interest of one week (TIM-022, TIM-023)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.errors import AmountOutOfRangeError, InvalidNumberError, RateOutOfRange
from domain.interest import (
    CreditedInterest,
    RatePeriod,
    WeeklyInterest,
    credit_interest,
    require_rate_units,
    weekly_interest,
)
from domain.money import MAX_MONEY_HALERS, parse_hundredths

WEEK, MONTH, YEAR = RatePeriod.WEEK, RatePeriod.MONTH, RatePeriod.YEAR

# Written out here, not read from the code under test (TIM-022 points 2 and 4).
MAXIMUMS = {WEEK: 10_000, MONTH: 40_000, YEAR: 520_000}
FRACTIONS = {WEEK: (1, 10_000), MONTH: (3, 130_000), YEAR: (1, 520_000)}


@pytest.mark.parametrize("period", RatePeriod)
def test_tim_022_rate_range(period: RatePeriod) -> None:
    maximum = MAXIMUMS[period]
    assert period.max_rate_units == maximum
    for units in (0, maximum):
        assert require_rate_units(units, period) == units
    for units in (-1, maximum + 1):
        with pytest.raises(RateOutOfRange) as caught:
            require_rate_units(units, period)
        assert (caught.value.units, caught.value.maximum) == (units, maximum)


def test_tim_022_rate_text() -> None:
    assert require_rate_units(parse_hundredths("1,25"), WEEK) == 125
    with pytest.raises(InvalidNumberError):
        parse_hundredths("1,234")
    units = parse_hundredths("100,01")
    assert units == 10_001
    with pytest.raises(RateOutOfRange):
        require_rate_units(units, WEEK)


@pytest.mark.parametrize(
    ("period", "base", "units", "carry", "interest", "carry_after"),
    [
        (WEEK, 100_000, 100, 0, 1_000, 0),
        (WEEK, 100_000, 125, 0, 1_250, 0),
        (MONTH, 100_000, 400, 0, 923, 10_000),
        (YEAR, 100_000, 520, 0, 100, 0),
        (YEAR, 40_000, 100, 0, 7, 360_000),
        (YEAR, 40_007, 100, 360_000, 8, 200_700),
        (WEEK, 49, 100, 0, 0, 4_900),
        (WEEK, 49, 100, 4_900, 0, 9_800),
        (WEEK, 49, 100, 9_800, 1, 4_700),
        (WEEK, 0, 10_000, 5, 0, 5),
        (WEEK, 9_999_999_999, 10_000, 0, 9_999_999_999, 0),
    ],
)
def test_tim_022_weekly_interest(
    period: RatePeriod, base: int, units: int, carry: int, interest: int, carry_after: int
) -> None:
    assert weekly_interest(base, units, period, carry) == WeeklyInterest(interest, carry_after)


@pytest.mark.parametrize("calculate", [weekly_interest, credit_interest])
@pytest.mark.parametrize("period", RatePeriod)
def test_tim_022_carry_out_of_range_is_a_defect(calculate, period: RatePeriod) -> None:
    divisor = FRACTIONS[period][1]
    assert calculate(0, 0, period, divisor - 1).carry_after == divisor - 1
    for carry in (-1, divisor):
        with pytest.raises(ValueError, match=str(carry)):
            calculate(0, 0, period, carry)


@pytest.mark.parametrize("calculate", [weekly_interest, credit_interest])
def test_tim_022_base_and_rate_are_validated(calculate) -> None:
    for base in (-1, MAX_MONEY_HALERS + 1):
        with pytest.raises(AmountOutOfRangeError):
            calculate(base, 100, WEEK, 0)
    for units in (-1, 10_001):
        with pytest.raises(RateOutOfRange):
            calculate(100, units, WEEK, 0)


@given(
    period=st.sampled_from(RatePeriod),
    weeks=st.lists(
        st.tuples(
            st.integers(0, MAX_MONEY_HALERS),
            # Per mille of the maximum rate, so that every period gets its whole range.
            st.integers(0, 1_000),
        ),
        max_size=30,
    ),
)
def test_tim_022_no_remainder_is_lost(period: RatePeriod, weeks: list[tuple[int, int]]) -> None:
    numerator, divisor = FRACTIONS[period]
    exact = paid = carry = 0
    for base, per_mille in weeks:
        units = MAXIMUMS[period] * per_mille // 1_000
        week = weekly_interest(base, units, period, carry)
        carry = week.carry_after
        paid += week.interest_halers
        exact += base * units * numerator
        assert 0 <= carry < divisor
    assert divisor * paid + carry == exact


@pytest.mark.parametrize(
    ("balance", "units", "carry", "credited", "carry_after", "capped"),
    [
        (9_999_999_900, 1, 0, 99, 9_900, True),
        (9_999_999_999, 1, 9_900, 0, 9_899, True),
        (9_999_999_999, 0, 0, 0, 0, False),
        (4_999_999_999, 10_000, 0, 4_999_999_999, 0, False),
        (5_000_000_000, 10_000, 0, 4_999_999_999, 0, True),
    ],
)
def test_tim_023_interest_is_capped(
    balance: int, units: int, carry: int, credited: int, carry_after: int, capped: bool
) -> None:
    assert credit_interest(balance, units, WEEK, carry) == CreditedInterest(
        credited, carry_after, capped
    )


def test_tim_023_interest_that_fits_exactly_is_not_capped() -> None:
    # 1 % is 99 009 900.98; the carry adds 0.02, and the new balance is exactly the maximum.
    assert credit_interest(9_900_990_098, 100, WEEK, 200) == CreditedInterest(99_009_901, 0, False)
