"""The pages on which a parent changes the interest rates (US1.7, FR4.3 to FR4.5)."""

from typing import Any
from uuid import UUID

from django import forms
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from domain.bank import require_active_envelope
from domain.bank_store import BankConfiguration
from domain.configuration import require_configuration
from domain.gateway import WriteContext
from domain.interest import RatePeriod
from domain.rates import is_late_increase
from domain.requests import FormKind
from domain.schedule import NextCycle
from mfb import services
from web.changes import (
    Changed,
    ChangeForm,
    ChangePage,
    HundredthsField,
    NoChange,
    Review,
    Saved,
    change_form,
    confirmed_form,
)
from web.forms import prepare_rate_field
from web.looks import look_of
from web.rates import full_first_interest, rate_warnings, year_text
from web.templatetags.bank import local_time, old_and_new, rate_per

# The rate of the whole bank, or one that only the envelope has.
_SHARED = "shared"
_OWN = "own"


def _seen_number() -> forms.IntegerField:
    return forms.IntegerField(required=False, widget=forms.HiddenInput)


class SharedRateForm(ChangeForm):
    # `__init__` replaces the check, because the range depends on the period.
    rate = HundredthsField(check=lambda units: units)
    seen_rate = _seen_number()
    seen_next_cycle = _seen_number()

    def __init__(
        self,
        data: QueryDict | None = None,
        *,
        initial: dict[str, Any] | None = None,
        period: RatePeriod,
    ) -> None:
        super().__init__(data, initial=initial)
        values = self.data if self.is_bound else self.initial
        prepare_rate_field(self.fields["rate"], period, values.get("rate"))


class EnvelopeRateForm(SharedRateForm):
    field_order = ("source", "rate")
    # The browser cannot know that the rate is only needed beside the second choice.
    use_required_attribute = False

    source = forms.ChoiceField(label=_("Interest for the envelope"), widget=forms.RadioSelect)
    seen_shared_rate = _seen_number()

    def __init__(
        self,
        data: QueryDict | None = None,
        *,
        initial: dict[str, Any] | None = None,
        period: RatePeriod,
        shared_units: int,
    ) -> None:
        super().__init__(data, initial=initial, period=period)
        self.fields["rate"].required = self.data.get("source") != _SHARED
        same = gettext("Same as the whole bank (%(rate)s)")
        self.fields["source"].choices = [  # type: ignore[attr-defined] - a ChoiceField
            (_SHARED, same % {"rate": rate_per(shared_units, period)}),
            (_OWN, gettext("Only this envelope")),
        ]

    def clean(self) -> dict[str, Any]:
        """Ignore the rate beside the shared one, where it is not visible, and neither is an error.

        It stays as it was typed, for a parent who returns to the form and selects the other choice.
        """
        if self.cleaned_data.get("source") == _SHARED:
            self.errors.pop("rate", None)
            self.cleaned_data["rate"] = self.data.get("rate", "")
        return self.cleaned_data


def _own_units(values: dict[str, Any]) -> int | None:
    """The rate that only the envelope gets, or None for that of the whole bank."""
    return values["rate"] if values["source"] == _OWN else None


@change_form(SharedRateForm)
def shared_rate(request: HttpRequest) -> HttpResponse:
    """The rate of all envelopes without their own one."""
    bank = services.overview.settings()
    if bank is None:
        # The home page says that the bank must be set up first (SPR-029).
        return redirect("home")
    period = bank.rate_period

    def review(values: dict[str, Any]) -> Review | NoChange:
        def read(context: WriteContext) -> tuple[BankConfiguration, int]:
            return require_configuration(context), context.now_utc_ms

        stored, now_utc_ms = services.gateway.preview(read)
        old, new = stored.global_rate_units, values["rate"]
        if old == new:
            return _no_change(
                gettext("The rate of the whole bank is already %(rate)s."), rate_per(old, period)
            )
        return _review(
            stored,
            now_utc_ms,
            change=(
                gettext("Interest for the whole bank"),
                old_and_new(rate_per(old, period), rate_per(new, period)),
            ),
            old_units=old,
            new_units=new,
            seen={"seen_rate": old},
        )

    def save(token: str, values: dict[str, Any]) -> Saved:
        services.configuration.change_global_rate(
            token, values["seen_rate"], values["rate"], values["seen_next_cycle"]
        )
        return Saved(reverse("settings"))

    def changed(current: int | NextCycle) -> Changed:
        if isinstance(current, NextCycle):
            return _next_cycle_changed(current)
        return _shared_rate_changed(current, period)

    note = gettext("This is the rate of all envelopes without a rate of their own.")
    if names := _envelopes_with_own_rate(period):
        text = gettext("These envelopes have a rate of their own, which stays as it is: %(names)s.")
        note = f"{note} {text % {'names': ', '.join(names)}}"
    page = ChangePage(
        kind=FormKind.CHANGE_GLOBAL_RATE,
        title=gettext("Change the interest of the whole bank"),
        button=gettext("Save the rate"),
        done=gettext("The rate was saved."),
        back=reverse("settings"),
        note=note,
        changed=changed,
        form_options={"period": period},
    )
    initial = {"rate": bank.global_rate_units}
    return confirmed_form(request, page, initial=initial, review=review, save=save)


@change_form(EnvelopeRateForm)
def envelope_rate(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    found = services.overview.envelope(str(envelope_id))
    envelope = found.envelope
    url = reverse("envelope", args=[envelope_id])
    if request.method != "POST" and (envelope.archived or found.child_archived):
        # Its page says so. A POST gets the answer of the service, which may be a repeated one.
        return redirect(url)
    bank = services.overview.settings()
    if bank is None:
        # The bank was deleted after its envelope was read.
        return redirect("home")
    period = bank.rate_period

    def review(values: dict[str, Any]) -> Review | NoChange:
        def read(context: WriteContext) -> tuple[BankConfiguration, int, int | None, int]:
            stored = require_configuration(context)
            state = require_active_envelope(context, envelope.id)
            own_units = context.bank.envelope_rate(envelope.id)
            return stored, context.now_utc_ms, own_units, state.balance_halers

        stored, now_utc_ms, old, balance_halers = services.gateway.preview(read)
        new = _own_units(values)
        shared_units = stored.global_rate_units
        if old == new:
            if old is None:
                text = gettext(
                    "This envelope already has the same rate as the whole bank: %(rate)s."
                )
                return _no_change(text, rate_per(shared_units, period))
            text = gettext("This envelope already has a rate of its own: %(rate)s.")
            return _no_change(text, rate_per(old, period))
        old_text = _effective_text(old, shared_units, period)
        new_text = _effective_text(new, shared_units, period)
        return _review(
            stored,
            now_utc_ms,
            change=(gettext("Interest"), old_and_new(old_text, new_text)),
            # What the envelope really gets, so that the warnings compare the same thing.
            old_units=shared_units if old is None else old,
            new_units=shared_units if new is None else new,
            seen={"seen_rate": old, "seen_shared_rate": shared_units},
            envelope_name=envelope.name,
            balance_halers=balance_halers,
        )

    def save(token: str, values: dict[str, Any]) -> Saved:
        services.bank.change_envelope_rate(
            token,
            envelope.id,
            values["seen_rate"],
            _own_units(values),
            values["seen_next_cycle"],
            seen_global_units=values["seen_shared_rate"],
        )
        return Saved(url)

    def changed(current: int | NextCycle | BankConfiguration | None) -> Changed:
        match current:
            case None:
                text = gettext(
                    "This envelope has changed in the meantime. "
                    "It now has the same rate as the whole bank."
                )
                return Changed(text)
            case NextCycle():
                return _next_cycle_changed(current)
            case BankConfiguration():
                return _shared_rate_changed(current.global_rate_units, period)
            case _:
                text = gettext(
                    "The rate of this envelope has changed in the meantime. It is now: %(rate)s."
                )
                return Changed(text % {"rate": rate_per(current, period)})

    page = ChangePage(
        kind=FormKind.CHANGE_ENVELOPE_RATE,
        title=gettext("Change the interest (envelope: %(name)s)") % {"name": envelope.name},
        button=gettext("Save the rate"),
        done=gettext("The rate was saved."),
        back=url,
        look=look_of(found),
        note=gettext(
            "A rate of %(rate)s only for this envelope means no interest, whatever "
            "the rate of the whole bank is."
        )
        % {"rate": rate_per(0, period)},
        changed=changed,
        form_options={"period": period, "shared_units": bank.global_rate_units},
    )
    initial = {
        # Also if it follows the bank: whoever comes here usually wants another rate for it.
        "source": _OWN,
        "rate": envelope.rate_units if envelope.has_own_rate else None,
    }
    return confirmed_form(request, page, initial=initial, review=review, save=save)


def _review(
    stored: BankConfiguration,
    now_utc_ms: int,
    *,
    change: tuple[str, str],
    old_units: int,
    new_units: int,
    seen: dict[str, Any],
    envelope_name: str | None = None,
    balance_halers: int = 0,
) -> Review:
    """The summary of both pages. The units are those of the rates that really apply."""
    period = stored.rate_period
    next_utc_ms = stored.next_cycle.scheduled_for_utc_ms
    facts = [change]
    if envelope_name is not None:
        facts.insert(0, (gettext("Envelope"), envelope_name))
    facts.append(
        (
            gettext("First interest with the new rate"),
            local_time(next_utc_ms, stored.schedule.zone_id),
        )
    )
    notes = [full_first_interest()]
    # What each rate makes of the example, then of the money in the envelope.
    for halers in (None, balance_halers) if balance_halers else (None,):
        if old_units != new_units:
            notes.append(year_text(old_units, period, balance_halers=halers, is_current=True))
        notes.append(year_text(new_units, period, balance_halers=halers))
    is_late = is_late_increase(old_units, new_units, now_utc_ms, next_utc_ms)
    return Review(
        facts=facts,
        notes=notes,
        seen={**seen, "seen_next_cycle": next_utc_ms},
        warnings=rate_warnings(new_units, period, is_late=is_late),
    )


def _effective_text(own_units: int | None, shared_units: int, period: RatePeriod) -> str:
    """The rate that applies to an envelope and whose it is, as on the page of the envelope."""
    # Not inside the f-string, where older versions of gettext do not find the texts.
    if own_units is None:
        units, whose = shared_units, gettext("same as the whole bank")
    else:
        units, whose = own_units, gettext("only this envelope")
    return f"{rate_per(units, period)} ({whose})"


def _envelopes_with_own_rate(period: RatePeriod) -> list[str]:
    """Archived ones are left out, because they get no interest."""
    return [
        f"{child.name}: {row.name} ({rate_per(row.rate_units, period)})"
        for child in services.overview.children().active
        for row in services.overview.child(child.id).envelopes
        if row.has_own_rate
    ]


def _no_change(what_applies: str, rate: str) -> NoChange:
    start = gettext("Nothing was saved, because nothing would change.")
    return NoChange(f"{start} {what_applies % {'rate': rate}}")


def _shared_rate_changed(units: int, period: RatePeriod) -> Changed:
    text = gettext("The rate of the whole bank has changed in the meantime. It is now: %(rate)s.")
    return Changed(text % {"rate": rate_per(units, period)})


def _next_cycle_changed(cycle: NextCycle) -> Changed:
    """Interest was added since the summary, or the schedule was changed."""
    text = gettext("The next interest is now planned for %(time)s.")
    return Changed(text % {"time": local_time(cycle.scheduled_for_utc_ms, cycle.zone_id)})
