"""The pages on which a parent sets what they add to deposits (US1.7, FR6.1 to FR6.4)."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, cast
from uuid import UUID

from django import forms
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.html import escape
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from domain.configuration import require_configuration
from domain.errors import (
    AmountOutOfRangeError,
    BudgetBelowDrawdown,
    DomainError,
    EndNotInFuture,
    UnknownId,
)
from domain.gateway import Change, WriteContext, WriteGateway
from domain.matching import MatchingRule, MatchingTerms, check_terms
from domain.matching_rules import MatchingService
from domain.money import (
    parse_hundredths,
    require_non_negative_amount,
    require_positive_amount,
)
from domain.requests import FormKind
from mfb import services
from persistence.overview import EnvelopeOverview
from web.changes import (
    SEEN,
    Changed,
    ChangeForm,
    ChangePage,
    DateField,
    HundredthsField,
    Review,
    change_form,
    confirmed_form,
)
from web.templatetags.bank import day, local_time, money
from web.templatetags.ledger import ends_otherwise

# The deposit of the example: 100 Kč.
_EXAMPLE_HALERS = 10_000


# Forms


def _require_coefficient(hundredths: int) -> int:
    check_terms(MatchingTerms(hundredths))
    return hundredths


class _BudgetField(HundredthsField):
    """Says how to set no limit, because a parent may try 0 for it (OPR-014)."""

    def checked(self, text: str) -> int | None:
        try:
            return super().checked(text)
        except AmountOutOfRangeError as error:
            message = gettext(
                "The limit must be from %(minimum)s to %(maximum)s. Nothing was saved. For no "
                "limit leave the field empty."
            )
            raise forms.ValidationError(
                message % {"minimum": money(error.minimum), "maximum": money(error.maximum)}
            ) from None


def _seen_number() -> forms.IntegerField:
    return forms.IntegerField(required=False, widget=forms.HiddenInput)


class NewRuleForm(ChangeForm):
    error_fields: ClassVar = {EndNotInFuture: "last_day", BudgetBelowDrawdown: "budget"}

    coefficient = HundredthsField(
        label=_("For every 1 Kč of the child the parent adds (Kč)"),
        check=_require_coefficient,
        widget=forms.TextInput(
            attrs={
                "inputmode": "decimal",
                "autocomplete": "off",
                "hx-get": reverse_lazy("matching-example"),
                "hx-trigger": "input changed delay:300ms",
                "hx-sync": "this:replace",
                "hx-target": "#id_coefficient_helptext",
            }
        ),
    )
    minimum = HundredthsField(
        label=_("Smallest deposit in Kč (optional)"),
        required=False,
        check=require_non_negative_amount,
        help_text=_("The parent adds nothing to a smaller deposit."),
    )
    budget = _BudgetField(
        label=_("Parent adds at most, in Kč (optional)"),
        required=False,
        check=require_positive_amount,
        help_text=_("For all deposits together. Empty means no limit."),
    )
    last_day = DateField(
        label=_("Last day (optional)"),
        required=False,
        help_text=_("The rule holds for the whole of this day. Empty means no end."),
    )

    def __init__(self, data: QueryDict | None = None, *, initial: dict[str, Any] | None = None):
        super().__init__(data, initial=initial)
        values = self.data if self.is_bound else self.initial
        self.fields["coefficient"].help_text = _example_text(values.get("coefficient"))


class EditRuleForm(NewRuleForm):
    """`rule` is the ID of the rule, so that an old page never changes a newer rule."""

    rule = forms.UUIDField(widget=forms.HiddenInput)
    # Empty before the first summary.
    seen_coefficient = _seen_number()
    seen_minimum = _seen_number()
    seen_budget = _seen_number()
    seen_last_day = DateField(required=False, widget=forms.HiddenInput)
    seen_drawn = _seen_number()


class EndRuleForm(ChangeForm):
    rule = forms.UUIDField(widget=forms.HiddenInput)


def _terms(values: Mapping[str, Any], prefix: str = "") -> MatchingTerms:
    """The terms from the values of a form, or with `seen_` the seen ones."""
    return MatchingTerms(
        coefficient_hundredths=values[f"{prefix}coefficient"],
        min_deposit_halers=values[f"{prefix}minimum"] or 0,
        budget_halers=values[f"{prefix}budget"],
        expires_date=values[f"{prefix}last_day"],
    )


def _values(terms: MatchingTerms, prefix: str = "") -> dict[str, Any]:
    """The opposite of `_terms`."""
    return {
        f"{prefix}coefficient": terms.coefficient_hundredths,
        f"{prefix}minimum": terms.min_deposit_halers or None,
        f"{prefix}budget": terms.budget_halers,
        f"{prefix}last_day": terms.expires_date,
    }


def _example_text(typed: str | int | None) -> str:
    """What a rule does with a deposit, for a coefficient that may still be wrong or empty."""
    deposit = {"deposit": money(_EXAMPLE_HALERS)}
    try:
        coefficient = typed if isinstance(typed, int) else parse_hundredths(typed or "")
        added = _EXAMPLE_HALERS * _require_coefficient(coefficient) // 100
    except DomainError:
        text = gettext("Write the amount to see what the parent adds to a deposit of %(deposit)s.")
        return text % deposit
    text = gettext("For a deposit of %(deposit)s the parent adds %(added)s.")
    return text % {**deposit, "added": money(added)}


@require_safe
def example(request: HttpRequest) -> HttpResponse:
    """The sentence below the coefficient, which HTMX replaces while the parent types."""
    return HttpResponse(escape(_example_text(request.GET.get("coefficient"))))


# Pages


class _Rehearsal:
    """Performs a change inside `gateway.preview`, which then takes it back.

    So a summary shows what the service itself would store, and is refused for the same reasons.
    """

    def __init__(self, context: WriteContext) -> None:
        self._context = context

    def execute_change(self, kind: FormKind, token: str, change: Change) -> dict[str, Any]:
        return change(self._context)


def _rehearsal(context: WriteContext) -> MatchingService:
    # The service only ever calls `execute_change`.
    return MatchingService(cast(WriteGateway, _Rehearsal(context)))


@dataclass(frozen=True)
class _Rehearsed:
    """A rule before and after a change that is not saved yet."""

    before: MatchingRule
    after: MatchingRule
    # The zone of the bank.
    zone_id: str


def _rehearse(rule_id: str, change: Callable[[MatchingService, MatchingRule], None]) -> _Rehearsed:
    def read(context: WriteContext) -> _Rehearsed:
        before = context.bank.matching_rule(rule_id)
        change(_rehearsal(context), before)
        after = context.bank.matching_rule(rule_id)
        return _Rehearsed(before, after, require_configuration(context).schedule.zone_id)

    return services.gateway.preview(read)


@change_form(NewRuleForm)
def matching(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    """The form for a new rule, or the terms of the one that holds now."""
    found = services.overview.envelope(str(envelope_id))
    envelope = found.envelope
    url = reverse("envelope", args=[envelope_id])
    if request.method != "POST":
        if _is_archived(found):
            return redirect(url)
        if envelope.active_rule is not None:
            bank = services.overview.settings()
            if bank is None:
                # The bank was deleted after its envelope was read.
                return redirect("home")
            context = {
                "title": _title(found),
                "note": _only_deposits(),
                "envelope": envelope,
                "rule": envelope.active_rule,
                "bank": bank,
            }
            return render(request, "web/matching.html", context)

    def review(values: dict[str, Any]) -> Review:
        terms = _terms(values)

        def read(context: WriteContext) -> None:
            _rehearsal(context).create("", envelope.id, terms)

        services.gateway.preview(read)
        return Review(facts=[(gettext("Envelope"), envelope.name), *_facts(terms)])

    def save(token: str, values: dict[str, Any]) -> str:
        services.matching.create(token, envelope.id, _terms(values))
        return url

    page = ChangePage(
        kind=FormKind.CREATE_MATCHING,
        title=_title(found),
        button=gettext("Save the rule"),
        done=gettext("The rule was saved."),
        back=url,
        note=_only_deposits(),
    )
    # The same amount as the child.
    return confirmed_form(request, page, initial={"coefficient": 100}, review=review, save=save)


@change_form(EditRuleForm)
def edit_rule(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    found = services.overview.envelope(str(envelope_id))
    rule = found.envelope.active_rule
    url = reverse("matching", args=[envelope_id])
    initial = {}
    if request.method != "POST":
        if _is_archived(found) or rule is None:
            # That page explains it, or leads to one that does.
            return redirect(url)
        initial = {"rule": rule.id, **_values(rule.terms)}

    def review(values: dict[str, Any]) -> Review:
        terms = _terms(values)

        def change(service: MatchingService, before: MatchingRule) -> None:
            service.edit("", before.id, before.terms, before.drawn_halers, terms)

        rehearsed = _rehearse(_rule_id(found, values), change)
        before, drawn = rehearsed.before, rehearsed.before.drawn_halers
        remaining = None if terms.budget_halers is None else terms.budget_halers - drawn
        notes = [gettext("Earlier deposits do not change.")]
        if text := _other_end(rehearsed):
            notes.append(text)
        warnings = []
        if remaining == 0:
            text = gettext(
                "The parent has already added the whole new limit, so the rule ends at once."
            )
            warnings.append(text)
        return Review(
            facts=[
                (gettext("Envelope"), found.envelope.name),
                *_changed_facts(before.terms, terms),
                (gettext("Added so far"), money(drawn)),
                (gettext("Parent can still add"), _limit_text(remaining)),
            ],
            notes=notes,
            seen={**_values(before.terms, SEEN), "seen_drawn": drawn},
            warnings=warnings,
        )

    def save(token: str, values: dict[str, Any]) -> str:
        services.matching.edit(
            token,
            _rule_id(found, values),
            seen_terms=_terms(values, SEEN),
            seen_drawn_halers=values["seen_drawn"],
            terms=_terms(values),
        )
        return reverse("envelope", args=[envelope_id])

    def changed(current: MatchingRule) -> Changed:
        text = gettext("The rule was changed or used meanwhile. Added so far: %(drawn)s.")
        return Changed(text % {"drawn": money(current.drawn_halers)})

    page = ChangePage(
        kind=FormKind.EDIT_MATCHING,
        title=gettext("Change what the parent adds (envelope: %(name)s)")
        % {"name": found.envelope.name},
        button=gettext("Save the rule"),
        done=gettext("The rule was saved."),
        back=url,
        note=_only_deposits(),
        changed=changed,
    )
    return confirmed_form(request, page, initial=initial, review=review, save=save)


@change_form(EndRuleForm)
def end_rule(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    found = services.overview.envelope(str(envelope_id))
    rule = found.envelope.active_rule
    url = reverse("matching", args=[envelope_id])
    initial = {}
    if request.method != "POST":
        if _is_archived(found) or rule is None:
            return redirect(url)
        initial = {"rule": rule.id}

    def review(values: dict[str, Any]) -> Review:
        def change(service: MatchingService, before: MatchingRule) -> None:
            service.end("", before.id)

        before = _rehearse(_rule_id(found, values), change).before
        return Review(
            facts=[
                (gettext("Envelope"), found.envelope.name),
                *_facts(before.terms),
                (gettext("Added so far"), money(before.drawn_halers)),
            ],
            notes=[gettext("What the parent has already added stays in the envelope.")],
            warnings=[
                gettext(
                    "This is final: the rule cannot be started again. After it only a new rule can "
                    "follow."
                )
            ],
        )

    def save(token: str, values: dict[str, Any]) -> str:
        services.matching.end(token, _rule_id(found, values))
        return reverse("envelope", args=[envelope_id])

    page = ChangePage(
        kind=FormKind.END_MATCHING,
        title=gettext("End what the parent adds (envelope: %(name)s)")
        % {"name": found.envelope.name},
        button=gettext("End the rule"),
        done=gettext("The rule was ended."),
        back=url,
    )
    return confirmed_form(request, page, initial=initial, review=review, save=save)


def _is_archived(found: EnvelopeOverview) -> bool:
    """Its page says so. A POST gets the answer of the service, which may be a repeated one."""
    return found.envelope.archived or found.child_archived


def _rule_id(found: EnvelopeOverview, values: Mapping[str, Any]) -> str:
    """The rule in the form, if it is one of this envelope; its rules never move to another."""
    rule_id = str(values["rule"])
    active = found.envelope.active_rule
    if rule_id not in {active and active.id, *(rule.id for rule in found.ended_rules)}:
        raise UnknownId(unknown_id=rule_id)
    return rule_id


# Texts


def _title(found: EnvelopeOverview) -> str:
    text = gettext("What the parent adds to deposits (envelope: %(name)s)")
    return text % {"name": found.envelope.name}


def _only_deposits() -> str:
    return gettext(
        "This applies only to the child's own deposits: a bonus from the parent, a transfer or a "
        "correction adds nothing."
    )


def _facts(terms: MatchingTerms) -> list[tuple[str, str]]:
    """The terms, each with a name that says who adds and to what (OPR-011)."""
    minimum, last_day = terms.min_deposit_halers, terms.expires_date
    return [
        (
            gettext("For every 1 Kč of the child the parent adds"),
            money(terms.coefficient_hundredths),
        ),
        (gettext("Smallest deposit"), money(minimum) if minimum else gettext("any")),
        (
            gettext("Valid"),
            gettext("no end")
            if last_day is None
            else gettext("until %(day)s inclusive") % {"day": day(last_day)},
        ),
        (gettext("Parent adds at most"), _limit_text(terms.budget_halers)),
    ]


def _changed_facts(old: MatchingTerms, new: MatchingTerms) -> list[tuple[str, str]]:
    same = gettext("%(value)s (no change)")
    return [
        (name, same % {"value": before} if before == after else f"{before} → {after}")
        for (name, before), (_name, after) in zip(_facts(old), _facts(new), strict=True)
    ]


def _limit_text(halers: int | None) -> str:
    return gettext("no limit") if halers is None else money(halers)


def _other_end(rehearsed: _Rehearsed) -> str:
    """The exact end, if it is not the one that the last day has in the zone of the bank now."""
    rule, zone_id = rehearsed.after, rehearsed.zone_id
    end = rule.expires_at_utc_ms
    if end is None or not ends_otherwise(rule, zone_id):
        return ""
    text = gettext(
        "The time zone of the bank has changed since the last day was chosen, so it ends on "
        "%(time)s."
    )
    return text % {"time": local_time(end, zone_id)}
