"""How pages show amounts, rates and times: the only place that formats values (LOC-006).

The formats follow the active language, which outside the tests is always Czech.
"""

from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from django import template
from django.utils.formats import date_format, number_format
from django.utils.translation import gettext

from domain.clock import utc_ms_to_datetime
from domain.interest import RatePeriod

register = template.Library()

# No-break space, so that a value and its unit stay on one line.
_NB = "\u00a0"


def _number(hundredths: int, places: int) -> str:
    value = Decimal(hundredths).scaleb(-2)
    return number_format(value, decimal_pos=places, force_grouping=True)


def plain_number(hundredths: int) -> str:
    """`1000,50`: a value inside a form field, as a parent would type it."""
    return number_format(Decimal(hundredths).scaleb(-2), 2 if hundredths % 100 else 0)


@register.filter
def crowns(halers: int) -> str:
    """An amount without `Kč`, for a text that has the unit only once: `1 000,50`."""
    return _number(halers, 2 if halers % 100 else 0)


@register.filter
def money(halers: int) -> str:
    """`1 000,50 Kč`; whole crowns without decimals."""
    return f"{crowns(halers)}{_NB}Kč"


@register.filter
def signed_money(halers: int) -> str:
    """An amount that can go either way: `+3 Kč`, `-3 Kč`, `0 Kč`."""
    return f"{'+' if halers > 0 else ''}{money(halers)}"


@register.filter
def rate(units: int) -> str:
    """A rate in units of 0.01 percentage point as `0,2 %`, without trailing zeros."""
    places = 0 if units % 100 == 0 else 1 if units % 10 == 0 else 2
    return f"{_number(units, places)}{_NB}%"


@register.filter
def rate_per(units: int, period: RatePeriod) -> str:
    """A rate with the period of the bank: `0,2 % týdně`."""
    match period:
        case RatePeriod.WEEK:
            text = gettext("%(rate)s per week")
        case RatePeriod.MONTH:
            text = gettext("%(rate)s per month")
        case RatePeriod.YEAR:
            text = gettext("%(rate)s per year")
    return text % {"rate": rate(units)}


@register.filter
def percent_of(part: int, whole: int) -> int:
    """Rounded down, so that 99.9 % never looks like a reached goal."""
    return part * 100 // whole


def _local(utc_ms: int, zone_id: str):
    return utc_ms_to_datetime(utc_ms).astimezone(ZoneInfo(zone_id))


@register.filter
def local_time(utc_ms: int, zone_id: str) -> str:
    """Date and time of a moment in this zone."""
    return date_format(_local(utc_ms, zone_id), "DATETIME_FORMAT")


@register.filter
def local_date(utc_ms: int, zone_id: str) -> str:
    """Date of a moment in this zone."""
    return day(_local(utc_ms, zone_id).date())


@register.filter
def day(value: date) -> str:
    """A date that is already the one in the bank's zone."""
    return date_format(value, "DATE_FORMAT")
