"""What the summary of a rate change warns about (issue #85)."""

from decimal import Decimal

import pytest

from domain.errors import RateOutOfRange
from domain.interest import RatePeriod
from domain.rates import annual_yield_percent, is_late_increase, is_unusual

WEEK, MONTH, YEAR = RatePeriod.WEEK, RatePeriod.MONTH, RatePeriod.YEAR
DAY_MS = 24 * 60 * 60 * 1000
CYCLE = 1_783_872_000_000


@pytest.mark.parametrize(
    ("units", "period", "unusual"),
    [
        (10, WEEK, False),
        (500, WEEK, False),
        (0, WEEK, True),
        (9, WEEK, True),
        (501, WEEK, True),
        (44, MONTH, False),
        (2_166, MONTH, False),
        (43, MONTH, True),
        (2_167, MONTH, True),
        (520, YEAR, False),
        (26_000, YEAR, False),
        (519, YEAR, True),
        (26_001, YEAR, True),
    ],
)
def test_tim_022_unusual_rate(units: int, period: RatePeriod, unusual: bool):
    assert is_unusual(units, period) is unusual


@pytest.mark.parametrize(
    ("units", "period", "percent"),
    [
        (100, WEEK, "68"),
        (1_000, WEEK, "14000"),
        (20, WEEK, "11"),
        (1, WEEK, "0.52"),
        (1_200, YEAR, "13"),
        (0, WEEK, "0"),
        # 12 * 12 / 52 = 2.77 % per week.
        (1_200, MONTH, "310"),
        # The highest rates: 100 % per week doubles the balance 52 times, 400 % per month is
        # 92.3 % per week.
        (10_000, WEEK, "4.5E+17"),
        (40_000, MONTH, "5.9E+16"),
        (520_000, YEAR, "4.5E+17"),
    ],
)
def test_tim_022_annual_yield(units: int, period: RatePeriod, percent: str):
    assert annual_yield_percent(units, period) == Decimal(percent)


def test_tim_022_no_warning_for_a_rate_outside_the_range():
    with pytest.raises(RateOutOfRange):
        is_unusual(10_001, WEEK)
    with pytest.raises(RateOutOfRange):
        annual_yield_percent(-1, WEEK)


@pytest.mark.parametrize(
    ("old", "new", "before_cycle_ms", "late"),
    [
        (100, 500, 2 * DAY_MS, True),
        (500, 100, 2 * DAY_MS, False),
        (100, 100, 2 * DAY_MS, False),
        (100, 101, 7 * DAY_MS, True),
        (100, 101, 7 * DAY_MS + 1, False),
    ],
)
def test_tim_022_late_increase(old: int, new: int, before_cycle_ms: int, late: bool):
    assert is_late_increase(old, new, CYCLE - before_cycle_ms, CYCLE) is late
