"""Interest rates and the interest of one week (TIM-022, TIM-023).

Settlement and the simulator share `weekly_interest`, so they cannot differ. Settlement calls it
through `credit_interest`, which also applies the balance limit.
Nothing here posts an item or changes a cycle.
"""

from dataclasses import dataclass
from enum import StrEnum

from domain.errors import RateOutOfRange
from domain.money import MAX_MONEY_HALERS, require_non_negative_amount


class RatePeriod(StrEnum):
    """Period in which the bank quotes its rates, with the values of the backup schema."""

    WEEK = "week"
    MONTH = "month"
    YEAR = "year"

    @property
    def max_rate_units(self) -> int:
        """The highest permitted rate, equal to 100 % per week (TIM-022 point 2)."""
        return _MAX_RATE_UNITS[self]

    @property
    def numerator(self) -> int:
        """`N` of TIM-022 point 4."""
        return _WEEKLY_SHARE[self][0]

    @property
    def divisor(self) -> int:
        """`D` of TIM-022 point 4; a carry is always below it."""
        return _WEEKLY_SHARE[self][1]


_MAX_RATE_UNITS = {
    RatePeriod.WEEK: 10_000,
    RatePeriod.MONTH: 40_000,
    RatePeriod.YEAR: 520_000,
}

# One rate unit is 1/10 000 of the base per period; a month is 52/12 weeks, a year 52 weeks.
_WEEKLY_SHARE = {
    RatePeriod.WEEK: (1, 10_000),
    RatePeriod.MONTH: (3, 130_000),
    RatePeriod.YEAR: (1, 520_000),
}


@dataclass(frozen=True, slots=True)
class WeeklyInterest:
    """Exact interest of one week; `carry_after` is the unpaid part of a haler, in 1/`D`."""

    interest_halers: int
    carry_after: int


@dataclass(frozen=True, slots=True)
class CreditedInterest:
    """Interest that fits in the envelope; `capped` if the balance limit reduced it."""

    interest_halers: int
    carry_after: int
    capped: bool


def require_rate_units(units: int, period: RatePeriod) -> int:
    """Return the rate if it is from 0 to the maximum of the period (TIM-022 point 2)."""
    if not 0 <= units <= period.max_rate_units:
        raise RateOutOfRange(units=units, maximum=period.max_rate_units)
    return units


def weekly_interest(base_halers: int, units: int, period: RatePeriod, carry: int) -> WeeklyInterest:
    """Interest of one week and the new remainder, without the balance limit (TIM-022 point 4)."""
    require_non_negative_amount(base_halers)
    require_rate_units(units, period)
    if not 0 <= carry < period.divisor:
        raise ValueError(f"carry {carry} is not from 0 to {period.divisor - 1}")
    return WeeklyInterest(*divmod(base_halers * units * period.numerator + carry, period.divisor))


def credit_interest(
    balance_halers: int, units: int, period: RatePeriod, carry: int
) -> CreditedInterest:
    """Interest of one week reduced to what the balance limit allows (TIM-023).

    The whole halers over the limit are lost; the remainder is kept as usual.
    """
    week = weekly_interest(balance_halers, units, period, carry)
    headroom = MAX_MONEY_HALERS - balance_halers
    return CreditedInterest(
        interest_halers=min(week.interest_halers, headroom),
        carry_after=week.carry_after,
        capped=week.interest_halers > headroom,
    )
