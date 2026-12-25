"""The pages for a bonus, a withdrawal, a transfer and a correction (US1.6, US1.8, US1.9, FR3.2)."""

from collections.abc import Callable, Sequence
from enum import StrEnum
from itertools import count
from typing import Any, ClassVar
from uuid import UUID

from django import forms
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_safe

from domain.errors import (
    BankNotReady,
    DomainError,
    EnvelopeArchived,
    InsufficientFunds,
    InvalidTransfer,
    MoneyLimitExceeded,
    UnknownId,
)
from domain.ledger import CorrectionCategory
from domain.money import require_positive_amount
from domain.operations import BalanceChange
from domain.requests import FormKind
from mfb import services
from persistence.overview import EnvelopeOverview, EnvelopeRow, HistoryItem
from web.changes import (
    ChangeForm,
    ChangePage,
    HundredthsField,
    NoteField,
    Review,
    SelectField,
    change_form,
    confirmed_form,
    refusal_text,
)
from web.decorators import settles_due_interest
from web.looks import look_of
from web.templatetags.bank import local_time, money, old_and_new, signed_money
from web.templatetags.ledger import CORRECTION_CATEGORIES, correction_category, item_type


class _Direction(StrEnum):
    ADD = "add"
    TAKE = "take"


def _amount_field() -> HundredthsField:
    return HundredthsField(label=_("Amount in Kč"), check=require_positive_amount)


def _note_field() -> NoteField:
    return NoteField(label=_("Note (optional)"), required=False)


class AmountForm(ChangeForm):
    """A bonus or a withdrawal."""

    error_fields: ClassVar = {InsufficientFunds: "amount", MoneyLimitExceeded: "amount"}

    amount = _amount_field()
    note = _note_field()


class TransferForm(ChangeForm):
    error_fields: ClassVar = {
        InsufficientFunds: "amount",
        MoneyLimitExceeded: "amount",
        InvalidTransfer: "target",
    }

    # Any ID is let through, so that the service gives the reason for one that is not offered.
    target = SelectField(label=_("To the envelope"))
    amount = _amount_field()

    def __init__(
        self,
        data: QueryDict | None = None,
        *,
        initial: dict[str, Any] | None = None,
        targets: Sequence[EnvelopeRow],
    ) -> None:
        super().__init__(data, initial=initial)
        target = self.fields["target"]
        assert isinstance(target, SelectField)  # noqa: S101 - declared above
        target.offer([(row.id, _with_balance(row)) for row in targets])

    def refuse(self, error: DomainError, kind: FormKind) -> None:
        """An envelope archived meanwhile is not in the list any more, so say it there."""
        if isinstance(error, EnvelopeArchived) and error.envelope_id == self.data.get("target"):
            self.add_error("target", refusal_text(error, kind))
        else:
            super().refuse(error, kind)


class CorrectionForm(ChangeForm):
    error_fields: ClassVar = {InsufficientFunds: "amount", MoneyLimitExceeded: "amount"}

    # Not a sign of the amount: phone keyboards for numbers often have no minus.
    direction = SelectField(
        label=_("What to do with the balance"),
        choice=_Direction,
        choices=[
            (_Direction.ADD.value, _("Add to the balance")),
            (_Direction.TAKE.value, _("Take from the balance")),
        ],
        widget=forms.RadioSelect(),
    )
    amount = _amount_field()
    category = SelectField(
        label=_("Which total it belongs to"),
        choice=CorrectionCategory,
        choices=[(category.value, text) for category, text in CORRECTION_CATEGORIES.items()],
    )
    note = _note_field()


@change_form(AmountForm)
def bonus(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    found = services.overview.envelope(str(envelope_id))
    if _only_readable(request, found):
        return redirect(_url(found))

    def review(values: dict[str, Any]) -> Review:
        change = services.ledger.preview_bonus(found.envelope.id, values["amount"], values["note"])
        return Review(facts=_facts(values, _balance(found.envelope, change)))

    def save(token: str, values: dict[str, Any]) -> str:
        services.ledger.bonus(token, found.envelope.id, values["amount"], values["note"])
        return _url(found)

    page = ChangePage(
        kind=FormKind.BONUS,
        title=_title(gettext("Add a bonus (child: %(child)s, envelope: %(envelope)s)"), found),
        button=gettext("Save the bonus"),
        done=gettext("Bonus saved."),
        back=_url(found),
        look=look_of(found),
        note=gettext(
            "A bonus is money from the parent. It does not count as a deposit of the child, and "
            "matching adds nothing to it."
        ),
    )
    return confirmed_form(request, page, review=review, save=save)


@change_form(AmountForm)
def withdrawal(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    found = services.overview.envelope(str(envelope_id))
    if _only_readable(request, found):
        return redirect(_url(found))

    def review(values: dict[str, Any]) -> Review:
        change = services.ledger.preview_withdrawal(
            found.envelope.id, values["amount"], values["note"]
        )
        return Review(
            facts=_facts(values, _balance(found.envelope, change)),
            notes=[gettext("Do not forget to hand over the money to the child.")],
        )

    def save(token: str, values: dict[str, Any]) -> str:
        services.ledger.withdraw(token, found.envelope.id, values["amount"], values["note"])
        return _url(found)

    page = ChangePage(
        kind=FormKind.WITHDRAWAL,
        title=_title(gettext("Withdraw money (child: %(child)s, envelope: %(envelope)s)"), found),
        button=gettext("Save the withdrawal"),
        done=gettext("Withdrawal saved."),
        back=_url(found),
        look=look_of(found),
        note=_available(found),
        ways_out=_ways_out(found, "withdrawal"),
    )
    return confirmed_form(request, page, review=review, save=save)


@change_form(TransferForm)
def transfer(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    found = services.overview.envelope(str(envelope_id))
    if _only_readable(request, found):
        return redirect(_url(found))
    child = services.overview.child(found.child_id)
    targets = [row for row in child.envelopes if row.id != found.envelope.id]
    title = _title(gettext("Transfer money (child: %(child)s, envelope: %(envelope)s)"), found)
    if request.method != "POST" and not targets:
        context = {"title": title, "child": child, "back": _url(found)}
        return render(request, "web/no_transfer.html", context)

    def review(values: dict[str, Any]) -> Review:
        source, target = services.ledger.preview_transfer(
            found.envelope.id, values["target"], values["amount"]
        )
        # Read again, because the envelope may be newer than the list above.
        row = services.overview.envelope(values["target"]).envelope
        return Review(
            facts=[
                (gettext("Amount"), money(values["amount"])),
                (gettext("From the envelope"), found.envelope.name),
                (gettext("To the envelope"), row.name),
                _balance(found.envelope, source),
                _balance(row, target),
            ]
        )

    def save(token: str, values: dict[str, Any]) -> str:
        services.ledger.transfer(token, found.envelope.id, values["target"], values["amount"])
        return _url(found)

    page = ChangePage(
        kind=FormKind.TRANSFER,
        title=title,
        button=gettext("Save the transfer"),
        done=gettext("Transfer saved."),
        back=_url(found),
        look=look_of(found),
        note=_available(found),
        form_options={"targets": targets},
        ways_out=_ways_out(found, "transfer"),
    )
    return confirmed_form(request, page, review=review, save=save)


@change_form(CorrectionForm)
def correction(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    """`?item=<id>` names the item that is being corrected. It limits nothing (OPR-008)."""
    found = services.overview.envelope(str(envelope_id))
    corrected = _item(found, request.GET["item"]) if "item" in request.GET else None
    if _only_readable(request, found):
        return redirect(_url(found))
    corrected_id = None if corrected is None else corrected.id

    def review(values: dict[str, Any]) -> Review:
        delta, category = _delta(values), values["category"]
        change = services.ledger.preview_correction(
            found.envelope.id, delta, category, values["note"], corrected_id
        )
        return Review(
            facts=_facts(values, _balance(found.envelope, change)),
            notes=[
                *([] if corrected is None else [_corrects(corrected)]),
                *_correction_in_words(delta, category),
            ],
        )

    def save(token: str, values: dict[str, Any]) -> str:
        services.ledger.correct(
            token,
            found.envelope.id,
            _delta(values),
            values["category"],
            values["note"],
            corrected_id,
        )
        return _url(found)

    note = [
        _available(found),
        gettext(
            "Matching and interest that were already added are not calculated again. If they "
            "should change too, enter another correction."
        ),
    ]
    if corrected is not None:
        # An English time may already end with one: "6 p.m.".
        note.insert(0, _corrects(corrected).removesuffix(".") + ".")
    page = ChangePage(
        kind=FormKind.CORRECTION,
        title=_title(
            gettext("Correct the balance (child: %(child)s, envelope: %(envelope)s)"), found
        ),
        button=gettext("Save the correction"),
        done=gettext("Correction saved."),
        back=_url(found),
        look=look_of(found),
        note=" ".join(note),
        ways_out=_ways_out(found, "correction"),
    )
    return confirmed_form(request, page, review=review, save=save)


@require_safe
@settles_due_interest
def correct_item(request: HttpRequest, item_id: UUID) -> HttpResponse:
    """Lead from an item of any history to the form in its envelope."""
    try:
        envelope_id = services.gateway.preview(
            lambda context: context.ledger.item_envelope_id(str(item_id))
        )
    except UnknownId:
        raise Http404 from None
    except BankNotReady as error:
        messages.warning(request, refusal_text(error))
        return redirect("home")
    return redirect(reverse("correction", args=[envelope_id], query={"item": item_id}))


def _only_readable(request: HttpRequest, found: EnvelopeOverview) -> bool:
    """Whether to show the envelope, which says that it is archived, instead of a form.

    A POST gets the answer of the service, which may be a repeated one.
    """
    return request.method != "POST" and (found.envelope.archived or found.child_archived)


def _url(found: EnvelopeOverview) -> str:
    return reverse("envelope", args=[found.envelope.id])


def _title(text: str, found: EnvelopeOverview) -> str:
    return text % {"child": found.child_name, "envelope": found.envelope.name}


def _available(found: EnvelopeOverview) -> str:
    amount = money(found.envelope.balance_halers)
    return gettext("Available balance: %(amount)s.") % {"amount": amount}


def _with_balance(row: EnvelopeRow) -> str:
    return f"{row.name} ({money(row.balance_halers)})"


def _ways_out(
    found: EnvelopeOverview, url_name: str
) -> Callable[[DomainError], Sequence[tuple[str, str]]]:
    """Links to a smaller amount and to the same form of the other envelopes (FR5.1)."""

    def links(error: DomainError) -> list[tuple[str, str]]:
        if not isinstance(error, InsufficientFunds):
            return []
        smaller = []
        if error.available_halers:
            text = gettext("Reduce the amount to at most %(available)s")
            smaller = [(text % {"available": money(error.available_halers)}, "#id_amount")]
        text = gettext("Select the envelope %(name)s")
        others = [
            (text % {"name": _with_balance(row)}, reverse(url_name, args=[row.id]))
            for row in services.overview.child(found.child_id).envelopes
            if row.id != found.envelope.id
        ]
        return smaller + others

    return links


def _facts(values: dict[str, Any], balance: tuple[str, str]) -> list[tuple[str, str]]:
    facts = [(gettext("Amount"), money(values["amount"])), balance]
    if values["note"]:
        facts.append((gettext("Note"), values["note"]))
    return facts


def _balance(row: EnvelopeRow, change: BalanceChange) -> tuple[str, str]:
    name = gettext("%(name)s: balance") % {"name": row.name}
    return name, old_and_new(money(change.old_halers), money(change.new_halers))


def _delta(values: dict[str, Any]) -> int:
    return values["amount"] if values["direction"] is _Direction.ADD else -values["amount"]


def _correction_in_words(delta: int, category: CorrectionCategory) -> list[str]:
    """How the balance and the chosen total change (DAT-003 point 3)."""
    amount = money(abs(delta))
    if delta > 0:
        balance = gettext("The balance will go up by %(amount)s.") % {"amount": amount}
    else:
        balance = gettext("The balance will go down by %(amount)s.") % {"amount": amount}
    if category is CorrectionCategory.NONE:
        return [
            balance,
            gettext("Own deposits, bonuses, interest earned and withdrawals will not change."),
        ]
    # Only the withdrawals go down when the balance goes up.
    if (delta > 0) != (category is CorrectionCategory.WITHDRAWALS):
        total = gettext("%(total)s will go up by %(amount)s.")
    else:
        total = gettext("%(total)s will go down by %(amount)s.")
    return [balance, total % {"total": correction_category(category), "amount": amount}]


def _item(found: EnvelopeOverview, item_id: str) -> HistoryItem:
    """The item of this envelope, or the 404 page."""
    for page in count(1):
        history = services.overview.history(envelope_id=found.envelope.id, page=page)
        for item in history.items:
            if item.id == item_id:
                return item
        if not history.has_older:
            break
    raise Http404


def _corrects(item: HistoryItem) -> str:
    bank = services.overview.settings()
    if bank is None:
        # The bank was deleted after the item was read.
        raise Http404
    return gettext("Corrects: %(type)s %(amount)s, %(time)s") % {
        "type": item_type(item.type),
        "amount": signed_money(item.delta_halers),
        "time": local_time(item.posted_at_utc_ms, bank.schedule.zone_id),
    }
