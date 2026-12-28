"""The savings simulators: pages that estimate and save nothing (TIM-025, US2.5, US2.6).

Both are forms sent with GET, so they work in child view and without JavaScript.
"""

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from django import forms
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.formats import number_format
from django.utils.html import format_html
from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from domain.bank_store import BankConfiguration
from domain.errors import DomainError, InvalidNumberError, UnknownId
from domain.interest import RatePeriod, require_rate_units
from domain.money import MAX_MONEY_HALERS, parse_hundredths, require_non_negative_amount
from domain.simulator import (
    MAX_SIMULATED_WEEKS,
    BalanceAfter,
    LimitReached,
    NotWithinHorizon,
    Reached,
    Unreachable,
    balance_after,
    weeks_to_goal,
)
from mfb import services
from web.decorators import settles_due_interest
from web.looks import look_of
from web.rates import RATE_LABELS, WEEKS_PER_YEAR
from web.templatetags.bank import money, parse_typed_amount, plain_number, rate

_LABELS = {
    "balance": _("Money at the start (Kč)"),
    "deposit": _("Deposit each week (Kč)"),
    "goal": _("Amount to save (Kč)"),
    "weeks": _("Number of weeks"),
}


class EstimateForm(forms.Form):
    """What is typed into a simulator; `cleaned_data` has the numbers of the asked fields."""

    use_required_attribute = False

    def __init__(
        self,
        data: Any,
        *,
        period: RatePeriod,
        names: tuple[str, ...],
        initial_rate_units: int | None = None,
    ) -> None:
        # Bound only if something was sent, so that a page just opened shows no errors.
        sent = data if any(name in data for name in names) else None
        super().__init__(sent)
        self.period = period
        for name in names:
            if name == "question":
                choices = [
                    ("goal", _("How long will it take?")),
                    ("weeks", _("How much will I have?")),
                ]
                self.fields[name] = forms.ChoiceField(
                    label=_("What do you want to know?"),
                    choices=choices,
                    widget=forms.RadioSelect,
                    initial="goal",
                    required=False,
                )
                continue
            label = RATE_LABELS[period] if name == "rate" else _LABELS[name]
            attrs = {
                "inputmode": "numeric" if name == "weeks" else "decimal",
                "autocomplete": "off",
                # The place of the error, which HTMX replaces without touching the input.
                "aria-describedby": f"id_{name}_errors",
            }
            self.fields[name] = forms.CharField(
                label=label, required=False, widget=forms.TextInput(attrs=attrs)
            )
        if initial_rate_units is not None:
            self.fields["rate"].initial = plain_number(initial_rate_units)

    def clean(self) -> dict[str, Any]:
        data = self.cleaned_data
        question = data.get("question")
        unasked = {"goal"} if question == "weeks" else {"weeks"} if question is not None else set()
        for name in self.fields:
            if name == "question" or name in unasked:
                continue
            text = data.get(name, "")
            if not text:
                required = forms.Field.default_error_messages["required"]
                self.add_error(name, forms.ValidationError(required, code="required"))
                continue
            try:
                data[name] = self._number(name, text)
            except forms.ValidationError as error:
                self.add_error(name, error)
        return data

    def _number(self, name: str, text: str) -> int:
        if name == "weeks":
            digits = "".join(text.split())
            # The length first: `int` refuses a very long text with an error of its own.
            if re.fullmatch("[0-9]{1,9}", digits) and int(digits) <= MAX_SIMULATED_WEEKS:
                return int(digits)
            message = gettext("Enter a whole number of weeks from 0 to %(maximum)s.")
            raise forms.ValidationError(message % {"maximum": _whole(MAX_SIMULATED_WEEKS)})
        try:
            if name == "rate":
                return require_rate_units(parse_hundredths(text), self.period)
            return require_non_negative_amount(parse_typed_amount(text))
        except InvalidNumberError:
            message = gettext(
                "Enter a number with at most 2 decimal places, for example %(example)s."
            )
            example = gettext("50 or 12.50")
            raise forms.ValidationError(message % {"example": example}) from None
        except DomainError:
            if name == "rate":
                message = gettext("Enter a rate from 0%% to %(maximum)s.")
                maximum = rate(self.period.max_rate_units)
            else:
                message = gettext("Enter an amount from 0 to %(maximum)s.")
                maximum = money(MAX_MONEY_HALERS)
            raise forms.ValidationError(message % {"maximum": maximum}) from None


@require_safe
@settles_due_interest
def simulator(request: HttpRequest, profile_id: UUID | None = None) -> HttpResponse:
    """All values are typed; the rate starts with the global one (US2.6).

    The child only says where the page leads back to. It is a part of the path, not of the
    query, which holds what was typed into the form.
    """
    context: dict[str, Any] = {}
    url = reverse("simulator")
    if profile_id is not None:
        try:
            context["child"] = services.overview.child(str(profile_id))
        except UnknownId:
            raise Http404 from None
        url = reverse("child-simulator", args=[profile_id])
    bank = _bank_settings()
    form = EstimateForm(
        request.GET,
        period=bank.rate_period,
        names=("question", "balance", "deposit", "rate", "goal", "weeks"),
        initial_rate_units=bank.global_rate_units,
    )
    result = None
    if form.is_valid():
        data = form.cleaned_data
        inputs = (data["balance"], data["deposit"], data["rate"], bank.rate_period)
        if data["question"] == "weeks":
            result = _sentence(balance_after(*inputs, data["weeks"]), data["weeks"])
        else:
            result = _sentence(weeks_to_goal(*inputs, data["goal"]))
    return _page(request, url, form, result, context | {"bank": bank})


@require_safe
@settles_due_interest
def envelope_simulator(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    """With the balance, goal and effective rate of the envelope (US2.5)."""
    try:
        found = services.overview.envelope(str(envelope_id))
    except UnknownId:
        raise Http404 from None
    bank = _bank_settings()
    envelope = found.envelope
    context = {"bank": bank, "page": found, "envelope": envelope, "look": look_of(found)}
    if envelope.archived or found.child_archived:
        return render(request, "web/simulator.html", context)
    goal = envelope.goal_halers
    form = EstimateForm(
        request.GET,
        period=bank.rate_period,
        names=("deposit",) if goal else ("goal", "deposit"),
    )
    result = None
    if form.is_valid():
        data = form.cleaned_data
        result = _sentence(
            weeks_to_goal(
                envelope.balance_halers,
                data["deposit"],
                envelope.rate_units,
                bank.rate_period,
                goal or data["goal"],
            )
        )
    url = reverse("envelope-simulator", args=[envelope_id])
    return _page(request, url, form, result, context)


def _page(
    request: HttpRequest,
    url: str,
    form: EstimateForm,
    result: str | None,
    context: dict[str, Any],
) -> HttpResponse:
    if request.headers.get("HX-Request") == "true" and form.is_bound:
        # Sent after each change: a field that is not filled in yet is not a mistake.
        for name in list(form.errors):
            if form.has_error(name, "required"):
                del form.errors[name]
    # Joined here: an empty part of the list would make HTMX fail.
    slots = ",".join(f"#{field.auto_id}_errors" for field in form if field.name != "question")
    context |= {"url": url, "form": form, "result": result, "error_slots": slots}
    return render(request, "web/simulator.html", context)


def _bank_settings() -> BankConfiguration:
    bank = services.overview.settings()
    if bank is None:
        raise Http404
    return bank


def _sentence(
    result: Reached | Unreachable | NotWithinHorizon | LimitReached | BalanceAfter,
    weeks: int = 0,
) -> str:
    """The answer in words; `weeks` is the number that `BalanceAfter` was asked for.

    The part that answers the question is in `<strong>`.
    """
    match result:
        case Reached(weeks=0):
            return format_html("<strong>{}</strong>", gettext("You already have enough."))
        case Reached() if result.weeks < WEEKS_PER_YEAR:
            text = ngettext(
                "You will have it <strong>in {weeks} week</strong>, with {amount}.",
                "You will have it <strong>in {weeks} weeks</strong>, with {amount}.",
                result.weeks,
            )
            return format_html(text, weeks=result.weeks, amount=money(result.balance_halers))
        case Reached():
            years = Decimal(result.weeks) / WEEKS_PER_YEAR
            text = ngettext(
                "You will have it <strong>in {weeks} week</strong> (about {years} years), "
                "with {amount}.",
                "You will have it <strong>in {weeks} weeks</strong> (about {years} years), "
                "with {amount}.",
                result.weeks,
            )
            return format_html(
                text,
                weeks=_whole(result.weeks),
                years=number_format(years.quantize(Decimal("0.1"), ROUND_HALF_UP), 1),
                amount=money(result.balance_halers),
            )
        case Unreachable():
            return gettext(
                "Without deposits and interest the money will not grow, so this amount cannot "
                "be reached."
            )
        case NotWithinHorizon():
            text = gettext(
                "Not even in {weeks} weeks (100 years). By then you would have "
                "<strong>{amount}</strong>."
            )
            return format_html(
                text,
                weeks=_whole(MAX_SIMULATED_WEEKS),
                amount=money(result.balance_halers),
            )
        case LimitReached():
            text = gettext(
                "In week {week} the amount would be higher than the app can count "
                "({maximum}). A week before that, you would have <strong>{amount}</strong>."
            )
            return format_html(
                text,
                week=_whole(result.week),
                maximum=money(MAX_MONEY_HALERS),
                amount=money(result.last_balance_halers),
            )
        case BalanceAfter():
            text = ngettext(
                "After {weeks} week you will have <strong>{amount}</strong>.",
                "After {weeks} weeks you will have <strong>{amount}</strong>.",
                weeks,
            )
            return format_html(text, weeks=_whole(weeks), amount=money(result.balance_halers))


def _whole(number: int) -> str:
    return number_format(number, decimal_pos=0, force_grouping=True)
