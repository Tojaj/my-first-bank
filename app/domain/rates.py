"""What the confirmation of a new rate warns about (TIM-022 point 8). Nothing here blocks it."""

from decimal import ROUND_HALF_UP, Context, Decimal
from fractions import Fraction

from domain.interest import RatePeriod, require_rate_units

# 0.1 % and 5 % per week; both are still usual.
_LOWEST_USUAL = Fraction(1, 1_000)
_HIGHEST_USUAL = Fraction(5, 100)

_WEEKS_PER_YEAR = 52
_LATE_MS = 7 * 24 * 60 * 60 * 1000

_TWO_DIGITS = Context(prec=2, rounding=ROUND_HALF_UP)


def is_unusual(units: int, period: RatePeriod) -> bool:
    """Whether the exact weekly equivalent of the rate is outside 0.1 % to 5 %."""
    return not _LOWEST_USUAL <= _weekly_rate(units, period) <= _HIGHEST_USUAL


def annual_yield_percent(units: int, period: RatePeriod) -> Decimal:
    """Effective yield of a year of weekly interest, in percent, to two significant digits.

    A large result has an exponent (`1.4E+4`); format it with `f` to show it in full.
    """
    percent = ((1 + _weekly_rate(units, period)) ** _WEEKS_PER_YEAR - 1) * 100
    # The only rounding: both operands are exact, however many digits they have.
    return _TWO_DIGITS.divide(Decimal(percent.numerator), Decimal(percent.denominator))


def is_late_increase(
    old_units: int, new_units: int, now_utc_ms: int, next_cycle_utc_ms: int
) -> bool:
    """Whether a higher rate comes at most 7 days before the cycle that will use it in full.

    Takes effective rates: for an envelope without its own rate, the global one.
    """
    return new_units > old_units and next_cycle_utc_ms - now_utc_ms <= _LATE_MS


def _weekly_rate(units: int, period: RatePeriod) -> Fraction:
    """The rate as a part of the balance per week (TIM-022 point 4)."""
    return Fraction(require_rate_units(units, period) * period.numerator, period.divisor)
