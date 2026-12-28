"""The page on which a parent enters and splits a child's deposit (US1.3, OPR-001 to OPR-005)."""

from collections.abc import Mapping, Sequence, Set
from typing import Any, cast
from uuid import UUID

from django import forms
from django.core.exceptions import BadRequest
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from domain.deposits import DepositLine, DepositPart, split_evenly
from domain.errors import DomainError, EnvelopeArchived, MoneyLimitExceeded
from domain.ledger import ItemType, MatchingReason
from domain.money import require_non_negative_amount, require_positive_amount
from domain.operations import DepositPreviewLine
from domain.requests import FormKind
from mfb import services
from persistence.overview import EnvelopeRow
from web.changes import (
    AmountField,
    Changed,
    ChangeForm,
    ChangePage,
    NoteField,
    Review,
    ReviewPart,
    Saved,
    SelectField,
    change_form,
    confirmed_form,
    refusal_text,
)
from web.looks import ARCHIVED, looks_of
from web.templatetags.bank import money
from web.templatetags.ledger import matching_reason, planned_matching_reason
from web.templatetags.parts import icon

# The field for one envelope is named by this and its ID.
_PART = "part_"

# The values of `into` beside the IDs of the envelopes.
_EVENLY = "evenly"
_BY_AMOUNTS = "parts"

# The rule cannot add anything any more, so its ratio would only confuse.
_RULE_IS_OVER = frozenset(
    {MatchingReason.INACTIVE, MatchingReason.EXPIRED, MatchingReason.EXHAUSTED}
)


class _SeenLinesField(forms.CharField):
    """The confirmed `DepositLine`s as a text: `ID:amount:remainder:bonus`, separated by spaces."""

    widget = forms.HiddenInput

    def clean(self, value: Any) -> tuple[DepositLine, ...]:
        try:
            return tuple(self._line(*each.split(":")) for each in (value or "").split())
        except (TypeError, ValueError):
            raise forms.ValidationError("malformed") from None

    @staticmethod
    def _line(envelope_id: str, amount: str, remainder: str, bonus: str) -> DepositLine:
        return DepositLine(envelope_id, int(amount), int(remainder), int(bonus))

    def prepare_value(self, value: Any) -> Any:
        if not isinstance(value, tuple):
            return value
        return " ".join(
            f"{line.envelope_id}:{line.amount_halers}:{line.remainder_halers}:{line.bonus_halers}"
            for line in value
        )


class _IntoField(SelectField):
    """Where the deposit goes: the ID of an envelope, `_EVENLY` or `_BY_AMOUNTS`.

    A missing value means by amounts: a summary made when the child had only the default envelope
    does not have it, and must stay valid when another envelope is added.
    """

    # The number of choices above the separator, read by parts/field.html.
    separate_after = 0
    # Every value that a page of this child could have sent.
    known: Set[str] = frozenset()

    def offer_envelopes(self, envelopes: Sequence[EnvelopeRow], looks: Mapping[str, str]) -> None:
        self.offer(
            [
                *(
                    (row.id, _choice("envelope", _shown_name(row), looks.get(row.id, ARCHIVED)))
                    for row in envelopes
                ),
                (_EVENLY, _choice("split-evenly", gettext("Evenly between all"))),
                (_BY_AMOUNTS, _choice("split-by-amounts", gettext("Amounts you choose"))),
            ]
        )
        self.separate_after = len(envelopes)

    def checked(self, text: str) -> Any:
        if text and text not in self.known:
            raise BadRequest
        return text or _BY_AMOUNTS


def _choice(icon_name: str, text: str, look: str = "") -> SafeString:
    return format_html(
        '<span class="mark {}">{}</span><span>{}</span>', look, icon(icon_name), text
    )


class DepositForm(ChangeForm):
    """The whole deposit, where it goes, a note, and a part for each of the child's `envelopes`.

    The parts count, and are visible, only if the deposit is split by amounts. An archived envelope
    has a field only if an amount was typed for it before: the parent must see it and decide,
    because it would otherwise go into the default envelope (DAT-011 point 4).
    """

    total = AmountField(label=_("Whole deposit in Kč"), check=require_positive_amount)
    into = _IntoField(
        label=_("Where to put the deposit"), required=False, widget=forms.RadioSelect()
    )
    note = NoteField(label=_("Note (optional)"), required=False)
    seen_lines = _SeenLinesField(required=False)

    def __init__(
        self,
        data: QueryDict | None = None,
        *,
        initial: dict[str, Any] | None = None,
        envelopes: Sequence[EnvelopeRow],
        looks: Mapping[str, str],
    ) -> None:
        super().__init__(data, initial=initial)
        typed: Mapping[str, Any] = data if data is not None else initial or {}
        parts: dict[str, forms.Field] = {}
        # With only the default envelope there is nothing to split.
        can_split = any(not row.archived and not row.is_default for row in envelopes)
        for row in envelopes:
            name = _PART + row.id
            if (can_split and not row.archived) or typed.get(name) not in (None, ""):
                parts[name] = _part_field(row, looks.get(row.id, ARCHIVED))
        known = {row.id for row in envelopes}
        if data is not None and any(
            name.startswith(_PART) and name.removeprefix(_PART) not in known for name in data
        ):
            raise BadRequest
        into = typed.get("into")
        if can_split or into:
            field = cast(_IntoField, self.fields["into"])
            field.offer_envelopes(
                [row for row in envelopes if not row.archived or row.id == into], looks
            )
            # An envelope archived meanwhile is refused later, with its own explanation.
            field.known = {*known, _EVENLY, _BY_AMOUNTS}
        else:
            del self.fields["into"]
        note = self.fields.pop("note")
        self.fields |= {**parts, "note": note}

    @classmethod
    def typed_values(cls, data: QueryDict) -> dict[str, list[str]]:
        parts = {name: data.getlist(name) for name in data if name.startswith(_PART)}
        return super().typed_values(data) | parts

    @classmethod
    def initial_from(cls, typed: Mapping[str, list[str]]) -> dict[str, Any]:
        parts = {name: values[-1] for name, values in typed.items() if name.startswith(_PART)}
        return super().initial_from(typed) | parts

    def clean(self) -> dict[str, Any]:
        """Forget the parts if they are not used; they are not visible, and neither are errors."""
        if self.cleaned_data.get("into", _BY_AMOUNTS) != _BY_AMOUNTS:
            for name in self.fields:
                if name.startswith(_PART):
                    self.errors.pop(name, None)
                    self.cleaned_data[name] = None
        return self.cleaned_data

    def refuse(self, error: DomainError, kind: FormKind) -> None:
        """Show an error of one envelope where the parent chose it."""
        if isinstance(error, EnvelopeArchived | MoneyLimitExceeded):
            by_amounts = self.cleaned_data.get("into", _BY_AMOUNTS) == _BY_AMOUNTS
            name = _PART + error.envelope_id if by_amounts else "into"
            if name in self.fields:
                self.add_error(name, refusal_text(error, kind))
                return
        super().refuse(error, kind)


class _PartField(AmountField):
    """`look` is the color of the envelope, read by parts/field.html."""

    def __init__(self, *, look: str, **options: Any) -> None:
        super().__init__(**options)
        self.look = look


def _shown_name(row: EnvelopeRow) -> str:
    return gettext("%(name)s (archived)") % {"name": row.name} if row.archived else row.name


def _part_field(row: EnvelopeRow, look: str) -> _PartField:
    return _PartField(
        look=look,
        label=gettext("Envelope %(name)s: part in Kč") % {"name": _shown_name(row)},
        required=False,
        check=require_non_negative_amount,
        help_text=(
            gettext("This envelope also gets whatever is left of the deposit.")
            if row.is_default
            else ""
        ),
    )


@change_form(DepositForm)
def deposit(request: HttpRequest, profile_id: UUID) -> HttpResponse:
    child = services.overview.child(str(profile_id))
    url = reverse("child", args=[profile_id])
    if request.method != "POST" and child.archived:
        # Its page says so. A POST gets the answer of the service, which may be a repeated one.
        return redirect(url)
    opened_from = request.GET.get("envelope")
    # The order is otherwise kept: the default envelope first.
    envelopes = sorted(
        (*child.envelopes, *child.archived_envelopes), key=lambda row: row.id != opened_from
    )
    looks = looks_of(child.envelopes)
    active = [row.id for row in child.envelopes]
    initial = {}
    if len(active) > 1:
        default = next(row.id for row in child.envelopes if row.is_default)
        initial["into"] = opened_from if opened_from in active else default
    confirmed: tuple[DepositLine, ...] = ()

    def parts(values: Mapping[str, Any]) -> list[DepositPart]:
        return _parts(values, active)

    def review(values: dict[str, Any]) -> Review:
        lines = services.ledger.preview_deposit(
            child.id, values["total"], parts(values), values["note"]
        )
        return Review(
            facts=[(gettext("Note"), values["note"])] if values["note"] else [],
            total_halers=values["total"],
            parts=_review_parts(lines, envelopes, looks),
            seen={"seen_lines": tuple(each.line for each in lines)},
        )

    def save(token: str, values: dict[str, Any]) -> Saved:
        nonlocal confirmed
        confirmed = values["seen_lines"]
        posted = services.ledger.deposit(
            token, child.id, values["total"], parts(values), values["note"], confirmed
        )
        bonus = sum(item.delta_halers for item in posted.items if item.type is ItemType.MATCHING)
        return Saved(url, matching_reason(MatchingReason.APPLIED, bonus) if bonus else "")

    def changed(current: Sequence[DepositLine]) -> Changed:
        return Changed(_changed_lines(confirmed, current, envelopes))

    page = ChangePage(
        kind=FormKind.DEPOSIT,
        title=gettext("Enter a deposit (child: %(name)s)") % {"name": child.name},
        button=gettext("Save the deposit"),
        done=gettext("Deposit saved."),
        back=url,
        note=gettext(
            "A deposit cannot be entered for an earlier day. If you forgot one, enter it today and "
            "explain it in the note."
        ),
        changed=changed,
        form_options={"envelopes": envelopes, "looks": looks},
    )
    return confirmed_form(request, page, initial=initial, review=review, save=save)


def _parts(values: Mapping[str, Any], active: Sequence[str]) -> list[DepositPart]:
    """The part of each envelope, in an order that does not change when one is renamed.

    The lines that the parent confirms have the same order, and are compared as a whole. `active`
    are the envelopes that share an even split.
    """
    into = values.get("into", _BY_AMOUNTS)
    if into == _EVENLY:
        return split_evenly(values["total"], sorted(active))
    if into != _BY_AMOUNTS:
        return [DepositPart(into, values["total"])]
    return [
        DepositPart(name.removeprefix(_PART), values[name])
        for name in sorted(values)
        if name.startswith(_PART) and values[name] is not None
    ]


def _review_parts(
    lines: Sequence[DepositPreviewLine],
    envelopes: Sequence[EnvelopeRow],
    looks: Mapping[str, str],
) -> list[ReviewPart]:
    """What each envelope gets, in the order of the form (section 7 point 9)."""
    by_id = {each.line.envelope_id: each for each in lines}
    return [
        _review_part(row.name, looks.get(row.id, ARCHIVED), by_id[row.id])
        for row in envelopes
        if row.id in by_id
    ]


def _review_part(name: str, look: str, each: DepositPreviewLine) -> ReviewPart:
    rest = ""
    if each.line.remainder_halers:
        text = gettext("The rest goes to the default envelope: %(amount)s")
        rest = text % {"amount": money(each.line.remainder_halers)}
    matching = []
    if each.rule is not None and each.outcome is not None:
        reason, terms = each.outcome.reason, each.rule.terms
        matching.append(
            planned_matching_reason(reason, each.line.bonus_halers, terms.min_deposit_halers)
        )
        if reason not in _RULE_IS_OVER:
            ratio = gettext("Parent adds %(amount)s for every 1 Kč of the child")
            matching.append(ratio % {"amount": money(terms.coefficient_hundredths)})
    return ReviewPart(
        name=name,
        look=look,
        amount_halers=each.line.amount_halers,
        rest=rest,
        matching=matching,
        old_balance_halers=each.old_balance_halers,
        new_balance_halers=each.new_balance_halers,
    )


def _changed_lines(
    confirmed: Sequence[DepositLine],
    current: Sequence[DepositLine],
    envelopes: Sequence[EnvelopeRow],
) -> str:
    """The old and new bonus of each envelope where they differ.

    The amounts follow from the input alone, except for an even split among other envelopes.
    """
    if _amounts(confirmed) != _amounts(current):
        return gettext("The envelopes of this child have changed in the meantime.")
    old = {line.envelope_id: line.bonus_halers for line in confirmed}
    new = {line.envelope_id: line.bonus_halers for line in current}
    changes = [
        gettext("Envelope %(name)s: before %(old)s, now %(new)s.")
        % {"name": row.name, "old": money(old.get(row.id, 0)), "new": money(new[row.id])}
        for row in envelopes
        if row.id in new and new[row.id] != old.get(row.id, 0)
    ]
    return " ".join([gettext("What the parent adds has changed in the meantime."), *changes])


def _amounts(lines: Sequence[DepositLine]) -> dict[str, tuple[int, int]]:
    return {line.envelope_id: (line.amount_halers, line.remainder_halers) for line in lines}
