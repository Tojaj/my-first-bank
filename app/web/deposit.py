"""The page on which a parent enters and splits a child's deposit (US1.3, OPR-001 to OPR-005)."""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from django import forms
from django.core.exceptions import BadRequest
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from domain.deposits import DepositLine, DepositPart
from domain.errors import DomainError, EnvelopeArchived, MoneyLimitExceeded
from domain.ledger import ItemType, MatchingReason
from domain.money import require_non_negative_amount, require_positive_amount
from domain.operations import DepositPreviewLine
from domain.requests import FormKind
from mfb import services
from persistence.overview import EnvelopeRow
from web.changes import (
    Changed,
    ChangeForm,
    ChangePage,
    HundredthsField,
    NoteField,
    Review,
    ReviewPart,
    Saved,
    change_form,
    confirmed_form,
    refusal_text,
)
from web.looks import ARCHIVED, looks_of
from web.templatetags.bank import money
from web.templatetags.ledger import matching_reason, planned_matching_reason

# The field for one envelope is named by this and its ID.
_PART = "part_"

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


class DepositForm(ChangeForm):
    """The whole deposit, a note, and a part for each of the `envelopes` of the child.

    An archived envelope has a field only if an amount was typed for it before: the parent must
    see it and decide, because it would otherwise go into the default envelope (DAT-011 point 4).
    """

    total = HundredthsField(label=_("Whole deposit in Kč"), check=require_positive_amount)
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
        known = {_PART + row.id for row in envelopes}
        if data is not None and any(name.startswith(_PART) and name not in known for name in data):
            raise BadRequest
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

    def refuse(self, error: DomainError, kind: FormKind) -> None:
        """Show an error of one envelope at its part."""
        if isinstance(error, EnvelopeArchived | MoneyLimitExceeded):
            name = _PART + error.envelope_id
            if name in self.fields:
                self.add_error(name, refusal_text(error, kind))
                return
        super().refuse(error, kind)


class _PartField(HundredthsField):
    """`look` is the color of the envelope, read by parts/field.html."""

    def __init__(self, *, look: str, **options: Any) -> None:
        super().__init__(**options)
        self.look = look


def _part_field(row: EnvelopeRow, look: str) -> _PartField:
    name = gettext("%(name)s (archived)") % {"name": row.name} if row.archived else row.name
    return _PartField(
        look=look,
        label=gettext("Envelope %(name)s: part in Kč") % {"name": name},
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
    confirmed: tuple[DepositLine, ...] = ()

    def review(values: dict[str, Any]) -> Review:
        lines = services.ledger.preview_deposit(
            child.id, values["total"], _parts(values), values["note"]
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
            token, child.id, values["total"], _parts(values), values["note"], confirmed
        )
        bonus = sum(item.delta_halers for item in posted.items if item.type is ItemType.MATCHING)
        return Saved(url, matching_reason(MatchingReason.APPLIED, bonus) if bonus else "")

    def changed(current: Sequence[DepositLine]) -> Changed:
        return Changed(_changed_bonuses(confirmed, current, envelopes))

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
    return confirmed_form(request, page, review=review, save=save)


def _parts(values: Mapping[str, Any]) -> list[DepositPart]:
    """The typed parts, in an order that does not change when an envelope is renamed.

    The lines that the parent confirms have the same order, and are compared as a whole.
    """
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
        text = gettext("Automatic rest to the default envelope: %(amount)s")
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


def _changed_bonuses(
    confirmed: Sequence[DepositLine],
    current: Sequence[DepositLine],
    envelopes: Sequence[EnvelopeRow],
) -> str:
    """The old and new bonus of each envelope where they differ.

    Everything else in the lines follows from the input alone.
    """
    old = {line.envelope_id: line.bonus_halers for line in confirmed}
    new = {line.envelope_id: line.bonus_halers for line in current}
    changes = [
        gettext("Envelope %(name)s: before %(old)s, now %(new)s.")
        % {"name": row.name, "old": money(old.get(row.id, 0)), "new": money(new[row.id])}
        for row in envelopes
        if row.id in new and new[row.id] != old.get(row.id, 0)
    ]
    return " ".join([gettext("What the parent adds changed meanwhile."), *changes])
