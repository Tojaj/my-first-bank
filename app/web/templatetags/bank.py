"""How pages show amounts, rates and times: the only place that formats values (LOC-006).

The formats follow the active language, and so does the reading of a typed amount. The examples
below are Czech. The formats of English dates are in mfb/formats/.
"""

from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from django import template
from django.utils.formats import date_format, get_format, number_format
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.utils.translation import gettext

from domain.clock import utc_ms_to_datetime
from domain.interest import RatePeriod
from domain.money import parse_amount

register = template.Library()

# No-break space, so that a value and its unit stay on one line.
_NB = "\u00a0"
# The real sign, which screen readers say, unlike a hyphen.
_MINUS = "\u2212"


def _number(hundredths: int, places: int) -> str:
    value = Decimal(hundredths).scaleb(-2)
    return number_format(value, decimal_pos=places, force_grouping=True)


def plain_number(hundredths: int) -> str:
    """`1000,50`: a value inside a form field, as a parent would type it."""
    return number_format(Decimal(hundredths).scaleb(-2), 2 if hundredths % 100 else 0)


def parse_typed_amount(text: str) -> int:
    """Halers of an amount typed on a page in the active language (section 5 point 2).

    It reads whatever `crowns` and `plain_number` write. Only for money: a rate or a coefficient
    never has commas between thousands, so it is read by `parse_hundredths`.
    """
    return parse_amount(text, thousands_commas=get_format("THOUSAND_SEPARATOR") == ",")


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
    """An amount that can go either way: `+3 Kč`, `0 Kč`, or a real minus sign."""
    sign = "+" if halers > 0 else _MINUS if halers < 0 else ""
    return f"{sign}{money(abs(halers))}"


@register.filter
def opposite(halers: int) -> int:
    """For money that left, whose total is stored without a sign."""
    return -halers


@register.filter
def big_money(halers: int) -> SafeString:
    """An amount for large print, where the currency is smaller than the number."""
    return _big(crowns(halers))


@register.filter
def big_signed_money(halers: int) -> SafeString:
    return _big(signed_money(halers).removesuffix(f"{_NB}Kč"))


@register.filter
def amount_size(halers: int) -> str:
    """The class of a large amount: a long one needs smaller print to fit on a phone."""
    if halers < 10_000_00:
        return ""
    return "long" if halers < 1_000_000_00 else "longer"


def _big(number: str) -> SafeString:
    return format_html("{}<small>{}Kč</small>", number, _NB)


def old_and_new(old: str, new: str) -> SafeString:
    """What a change replaces, for a summary; the new value is the one that matters."""
    return format_html("{} → <strong>{}</strong>", old, new)


@register.filter
def rate(units: int) -> str:
    """A rate in units of 0.01 percentage point as `0,2 %`, without trailing zeros."""
    places = 0 if units % 100 == 0 else 1 if units % 10 == 0 else 2
    return percent(_number(units, places))


@register.filter
def percent(number: int | str) -> str:
    """A number that is already formatted, with its sign: `25 %`, in English `25%`."""
    return gettext("%(number)s%%") % {"number": number}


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


@register.filter
def minus(value: int, other: int) -> int:
    return value - other


@register.filter
def between(value: int, limits: str) -> int:
    """The value, or the nearest of the limits such as `"0 100"` if it is outside."""
    lowest, highest = map(int, limits.split())
    return min(max(value, lowest), highest)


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
