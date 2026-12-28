"""What the pages say about a rate before a parent chooses it (TIM-022 point 8, FR4.4)."""

from decimal import Decimal

from django.http import HttpRequest, HttpResponse
from django.utils.formats import number_format
from django.utils.html import escape
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from domain.errors import DomainError
from domain.interest import RatePeriod, require_rate_units
from domain.money import MAX_MONEY_HALERS, parse_hundredths
from domain.rates import annual_yield_percent, is_unusual
from domain.simulator import BalanceAfter, LimitReached, balance_after
from web.templatetags.bank import money, percent, rate_per

RATE_LABELS = {
    RatePeriod.WEEK: _("Interest in % per week"),
    RatePeriod.MONTH: _("Interest in % per month"),
    RatePeriod.YEAR: _("Interest in % per year"),
}
PERIOD_LABELS = {
    RatePeriod.WEEK: _("per week"),
    RatePeriod.MONTH: _("per month"),
    RatePeriod.YEAR: _("per year"),
}

WEEKS_PER_YEAR = 52
# The amount of all examples: 1 000 Kč.
EXAMPLE_HALERS = 100_000
_TABLE_RATES = (20, 100, 200, 500)


def year_table() -> list[tuple[int, list[int]]]:
    """Rates, each with what the example becomes in a year if it is per week, month and year."""
    rows = []
    for units in _TABLE_RATES:
        balances = []
        for period in RatePeriod:
            result = _after_a_year(units, period)
            # Impossible for the fixed rates above.
            assert not isinstance(result, LimitReached)  # noqa: S101
            balances.append(result.balance_halers)
        rows.append((units, balances))
    return rows


def year_text(
    units: int, period: RatePeriod, *, balance_halers: int | None = None, is_current: bool = False
) -> str:
    """What the rate costs the parent in a year, for the example or for a balance of an envelope.

    `is_current`: the rate that a new one will replace.
    """
    if balance_halers is None:
        start_halers = EXAMPLE_HALERS
        start = money(start_halers)
    else:
        start_halers = balance_halers
        start = gettext("%(balance)s in this envelope") % {"balance": money(start_halers)}
    result = _after_a_year(units, period, start_halers)
    if isinstance(result, LimitReached):
        if is_current:
            text = gettext(
                "With the current rate %(start)s becomes more than %(maximum)s within one year, "
                "which is more than the app can count."
            )
        else:
            text = gettext(
                "With this rate %(start)s becomes more than %(maximum)s within one year, which is "
                "more than the app can count."
            )
        return text % {"start": start, "maximum": money(MAX_MONEY_HALERS)}
    if is_current:
        text = gettext(
            "With the current rate %(start)s becomes %(end)s in one year. You add %(added)s."
        )
    else:
        text = gettext("With this rate %(start)s becomes %(end)s in one year. You add %(added)s.")
    return text % {
        "start": start,
        "end": money(result.balance_halers),
        "added": money(result.balance_halers - start_halers),
    }


def typed_year_text(typed: str | int | None, period: RatePeriod) -> str:
    """`year_text` for what is in the field of the rate, which may still be wrong or empty."""
    try:
        units = typed if isinstance(typed, int) else parse_hundredths(typed or "")
        return year_text(require_rate_units(units, period), period)
    except DomainError:
        text = gettext("Enter the rate to see what %(start)s becomes in one year.")
        return text % {"start": money(EXAMPLE_HALERS)}


def rate_warnings(units: int, period: RatePeriod, *, is_late: bool = False) -> list[str]:
    """What the summary of a new rate warns about; nothing here blocks it.

    `is_late`: the answer of `is_late_increase` for a rate that replaces another one.
    """
    warnings = []
    if is_unusual(units, period):
        text = gettext(
            "Attention: %(rate)s ≈ %(yield)s per year (1%% per week ≈ 68%% per year; banks "
            "give ~2%% per year)."
        )
        warnings.append(
            text % {"rate": rate_per(units, period), "yield": annual_percent(units, period)}
        )
    if is_late:
        warnings.append(
            gettext(
                "The increase will, after subsequent settlement, be applied in full even to a "
                "shorter period."
            )
        )
    return warnings


def full_first_interest() -> str:
    return gettext(
        "The first interest after this change will be at the full weekly amount even for a "
        "shorter period."
    )


def annual_percent(units: int, period: RatePeriod) -> str:
    """The effective annual yield, already rounded to two digits: `68 %`."""
    # Without the exponent that a large yield has.
    value = Decimal(f"{annual_yield_percent(units, period):f}")
    return percent(number_format(value, force_grouping=True))


@require_safe
def rate_in_a_year(request: HttpRequest) -> HttpResponse:
    """The sentence beside a field of a rate, which HTMX replaces while the parent types."""
    try:
        period = RatePeriod(request.GET.get("period", ""))
    except ValueError:
        period = RatePeriod.WEEK
        typed = None
    else:
        typed = request.GET.get("rate")
    return HttpResponse(escape(typed_year_text(typed, period)))


def _after_a_year(
    units: int, period: RatePeriod, start_halers: int = EXAMPLE_HALERS
) -> BalanceAfter | LimitReached:
    return balance_after(start_halers, 0, units, period, WEEKS_PER_YEAR)
