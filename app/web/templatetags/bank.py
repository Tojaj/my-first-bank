"""How pages show amounts, rates and times: the only place that formats values (LOC-006).

The formats follow the active language, which outside the tests is always Czech.
"""

from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from django import template
from django.utils.formats import date_format, number_format

from domain.clock import utc_ms_to_datetime

register = template.Library()

# No-break space, so that a value and its unit stay on one line.
_NB = "\u00a0"


def _number(hundredths: int, places: int) -> str:
    value = Decimal(hundredths).scaleb(-2)
    return number_format(value, decimal_pos=places, force_grouping=True)


@register.filter
def money(halers: int) -> str:
    """`1 000,50 Kč`; whole crowns without decimals."""
    return f"{_number(halers, 2 if halers % 100 else 0)}{_NB}Kč"


@register.filter
def rate(units: int) -> str:
    """A rate in units of 0.01 percentage point as `0,2 %`, without trailing zeros."""
    places = 0 if units % 100 == 0 else 1 if units % 10 == 0 else 2
    return f"{_number(units, places)}{_NB}%"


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
