"""The common form of all changes (issue #154), with a confirmed form that only this file has."""

import json
import re
from typing import Any, ClassVar
from uuid import UUID

import pytest
from django import forms
from django.contrib.sessions.models import Session
from django.http import HttpRequest, HttpResponse
from django.test import Client
from django.urls import include, path

from domain import errors
from domain.errors import DomainError, InsufficientFunds, SummaryChanged
from domain.gateway import PlannedOperation, WriteContext
from domain.ledger import ItemType, PlannedItem, check_operation
from domain.matching import TerminationReason
from domain.money import MAX_MONEY_HALERS, require_positive_amount
from domain.requests import FormKind
from mfb import services
from persistence.models import AppState, Operation, Profile
from persistence.request_tokens import issue_token
from persistence.sessions import SessionStore
from tests.e2e.conftest import PASSWORD
from tests.e2e.test_bank_pages import UNKNOWN_ID, main, words
from tests.integration.test_settlement import SUNDAY, WEEK, Bank, balance
from web.changes import (
    AmountField,
    Changed,
    ChangeForm,
    ChangePage,
    NoteField,
    Review,
    change_form,
    confirmed_form,
    refusal_text,
)
from web.templatetags.bank import money

pytestmark = [pytest.mark.django_db, pytest.mark.urls(__name__)]

ENTRIES_KEPT = "Nothing was saved yet. What you entered is still in the form."


class WithdrawalForm(ChangeForm):
    error_fields: ClassVar = {InsufficientFunds: "amount"}

    amount = AmountField(label="Amount", check=require_positive_amount)
    note = NoteField(label="Note", required=False)
    seen_balance = forms.IntegerField(required=False, widget=forms.HiddenInput)


@change_form(WithdrawalForm)
def withdrawal(request: HttpRequest, envelope_id: UUID) -> HttpResponse:
    """What #157 will do, with a balance that must not change between review and confirmation."""
    page = ChangePage(
        kind=FormKind.WITHDRAWAL,
        title="Withdraw",
        button="Withdraw the money",
        done="The money was withdrawn.",
        back="/",
        changed=lambda current: Changed(f"The balance is now {money(current)}."),
    )

    def plan(context: WriteContext, values: dict[str, Any]) -> tuple[int, PlannedOperation]:
        item = PlannedItem(str(envelope_id), ItemType.WITHDRAWAL, -values["amount"], values["note"])
        check_operation(context.ledger, [item])
        current = context.ledger.envelope(str(envelope_id)).balance_halers
        return current, PlannedOperation([item])

    def review(values: dict[str, Any]) -> Review:
        current, _ = services.gateway.preview(lambda context: plan(context, values))
        return Review(
            facts=[
                ("Amount", money(values["amount"])),
                ("Balance after", money(current - values["amount"])),
                ("Note", values["note"]),
            ],
            seen={"seen_balance": current},
            warnings=["This is final."],
        )

    def save(token: str, values: dict[str, Any]) -> str:
        def confirmed(context: WriteContext) -> PlannedOperation:
            current, planned = plan(context, values)
            if current != values["seen_balance"]:
                raise SummaryChanged(current=current)
            return planned

        services.gateway.execute_operation(FormKind.WITHDRAWAL, token, confirmed)
        return f"/envelopes/{envelope_id}"

    return confirmed_form(request, page, review=review, save=save)


urlpatterns = [
    path("withdraw/<uuid:envelope_id>", withdrawal),
    path("", include("mfb.urls")),
]


@pytest.fixture
def lego(bank: Bank) -> str:
    """An envelope with exactly 1 000 Kč, in a week in which nothing is due."""
    return bank.create_envelope("Lego", 100_000)


def inputs(page: str) -> dict[str, str]:
    """The fields of the form of the page and their values, without the form in the header."""
    found = {}
    for tag in re.findall(r"<input[^>]*>", page):
        [name] = re.findall(r' name="([^"]*)"', tag)
        value = re.findall(r' value="([^"]*)"', tag)
        found[name] = value[0] if value else ""
    return found


def review_url(lego: str) -> str:
    return f"/withdraw/{lego}"


def post(browser: Client, url: str, fields: dict[str, str], action: str = "") -> Any:
    return browser.post(url, {**fields, "action": action} if action else fields)


def reviewed(browser: Client, lego: str, amount: str = "100", note: str = "") -> dict[str, str]:
    """The hidden fields of the summary."""
    response = post(browser, review_url(lego), {"amount": amount, "note": note}, "review")
    fields = inputs(main(response))
    assert "seen_balance" in fields
    return fields


# Summary and confirmation


def test_opr_029_summary_shows_the_normalized_values(parent: Client, lego: str):
    page = main(parent.get(review_url(lego)))
    assert '<button type="submit" name="action" value="review">Continue</button>' in page
    assert "token" not in inputs(page)
    assert re.search(r'<input[^>]* name="amount"[^>]* inputmode="decimal"', page)

    page = main(post(parent, review_url(lego), {"amount": " 1 00,5 ", "note": "  a  b "}, "review"))
    text = words(page)
    assert "Amount 100.50 Kč Balance after 899.50 Kč Note a b" in text
    assert "This is final." in text
    fields = inputs(page)
    assert (fields["amount"], fields["note"]) == ("100.50", "a  b")
    assert fields["seen_balance"] == "100000"
    assert all('type="hidden"' in tag for tag in re.findall(r"<input[^>]*>", page))
    assert balance(lego) == 100_000


def test_opr_028_confirmation_saves_and_edit_returns(parent: Client, lego: str):
    fields = reviewed(parent, lego, "100,50", "Hračka")
    page = main(post(parent, review_url(lego), fields, "edit"))
    assert inputs(page)["amount"] == "100.50"
    assert inputs(page)["note"] == "Hračka"
    assert 'value="review"' in page
    assert "Nothing was saved" not in page
    assert balance(lego) == 100_000

    response = post(parent, review_url(lego), fields, "confirm")
    assert (response.status_code, response["Location"]) == (302, f"/envelopes/{lego}")
    assert "The money was withdrawn." in main(parent.get(response["Location"]))
    assert balance(lego) == 89_950


def test_tim_018_double_submit_saves_once(parent: Client, lego: str):
    fields = reviewed(parent, lego)
    before = Operation.objects.count()
    answers = [post(parent, review_url(lego), fields, "confirm") for _ in range(2)]
    assert [answer["Location"] for answer in answers] == [f"/envelopes/{lego}"] * 2
    assert Operation.objects.count() == before + 1
    assert balance(lego) == 90_000


def test_tim_018_token_of_another_form_is_refused(parent: Client, bank: Bank, lego: str):
    fields = reviewed(parent, lego)
    for token in (issue_token(FormKind.BONUS, bank.clock), "forged", ""):
        page = main(post(parent, review_url(lego), {**fields, "token": token}, "confirm"))
        assert "The form has expired. Nothing was saved." in page
        assert "Balance after" in page
        again = inputs(page)
        assert again["amount"] == fields["amount"]
        assert again["token"] not in (token, fields["token"])
    assert balance(lego) == 100_000
    post(parent, review_url(lego), again, "confirm")
    assert balance(lego) == 90_000


def test_opr_029_changed_summary_is_shown_again(parent: Client, bank: Bank, lego: str):
    fields = reviewed(parent, lego)
    bank.withdraw(lego, 5_000)
    page = main(post(parent, review_url(lego), fields, "confirm"))
    text = words(page)
    assert "The balance is now 950 Kč." in text
    assert "Nothing was saved. Check the summary and confirm it again." in text
    assert "Balance after 850 Kč" in text
    again = inputs(page)
    assert again["seen_balance"] == "95000"
    assert again["token"] != fields["token"]
    assert balance(lego) == 95_000
    post(parent, review_url(lego), again, "confirm")
    assert balance(lego) == 85_000


def test_opr_029_newly_inadmissible_change_is_refused(parent: Client, bank: Bank, lego: str):
    fields = reviewed(parent, lego)
    bank.withdraw(lego, 99_000)
    page = main(post(parent, review_url(lego), fields, "confirm"))
    assert "available balance 10 Kč, requested 100 Kč" in words(page)
    assert inputs(page)["amount"] == "100"
    assert 'value="review"' in page
    assert balance(lego) == 1_000


def test_section_5_8_available_and_required(parent: Client, lego: str, settings: Any):
    data = {"amount": "1 500", "note": ""}
    text = (
        "Cannot perform withdrawal of 1,500 Kč: available balance 1,000 Kč, requested 1,500 Kč. "
        "Nothing was saved. Reduce the amount or select another envelope."
    )
    page = main(post(parent, review_url(lego), data, "review"))
    assert text in words(page)
    # At the field, which also keeps what was typed.
    assert '<ul class="errorlist" id="id_amount_error"><li>Cannot' in page
    assert inputs(page)["amount"] == "1 500"
    settings.LANGUAGE_CODE = "cs"
    text = (
        "Nelze provést výběr 1 500 Kč: dostupný zůstatek 1 000 Kč, požadováno 1 500 Kč. "
        "Nic se neuložilo. Snižte částku nebo vyberte jinou obálku."
    )
    assert text in words(main(post(parent, review_url(lego), data, "review")))


@pytest.mark.parametrize(
    ("typed", "reason"),
    [
        ("", "This field is empty."),
        ("  ", "This field is empty."),
        ("0", "The amount must be from 0.01 Kč to 99,999,999.99 Kč."),
        ("-5", "The amount must be from 0.01 Kč"),
        ("1,00,000", "This is not a number with at most two decimal places."),
        ("sto", "This is not a number"),
        ("9" * 40, "The number is too long."),
    ],
)
def test_section_5_2_amount(parent: Client, lego: str, typed: str, reason: str):
    page = main(post(parent, review_url(lego), {"amount": typed, "note": ""}, "review"))
    text = words(page)
    assert reason in text
    assert "Nothing was saved." in text
    assert "Correct the marked fields." in text
    assert inputs(page)["amount"] == typed


def test_dat_014_bank_that_is_not_ready(parent: Client, lego: str):
    fields = reviewed(parent, lego)
    AppState.objects.update(is_ready=False)
    for action in ("review", "confirm"):
        page = main(post(parent, review_url(lego), fields, action))
        assert "Nothing was saved, because the data of the bank have not been verified." in page
        # An error of the whole form.
        assert '<div class="banner error" role="alert">' in page
        assert inputs(page)["amount"] == "100"
    assert balance(lego) == 100_000


def test_section_7_8_form_of_an_unknown_id(parent: Client, bank: Bank):
    data = {"amount": "1", "note": ""}
    assert post(parent, review_url(UNKNOWN_ID), data, "review").status_code == 404


def test_opr_029_incomplete_request_is_refused(parent: Client, lego: str):
    fields = reviewed(parent, lego)
    without_seen = {name: value for name, value in fields.items() if name != "seen_balance"}
    for bad, action in (
        (fields, ""),
        (fields, "other"),
        (without_seen, "confirm"),
        ({**fields, "seen_balance": "many"}, "confirm"),
    ):
        assert post(parent, review_url(lego), bad, action).status_code == 400
    assert balance(lego) == 100_000


# Text for every refusal

# No form of a change can cause these, so the common function has no text for them.
WITHOUT_TEXT = {
    # The form handles them itself.
    "SummaryChanged": "shows the new summary",
    "InvalidRequestToken": "asks to confirm again",
    "UnknownId": "page 404",
    # The pages of the accounts have their own texts.
    "PasswordTooShort": "account pages",
    "PasswordMismatch": "account pages",
    "CommonPassword": "account pages",
    "SignInNameTaken": "account pages",
    "AccountsExist": "account pages",
    "WrongCredentials": "account pages",
    "SignInLocked": "account pages",
    "UnknownAccount": "only the operator's command",
    "OnlyAccount": "only the operator's command",
    # The pages for import and deletion have their own texts.
    "DeletionNotConfirmed": "deletion page",
    "BackupOutdated": "deletion page",
    "BankFilesNotDeleted": "deletion page",
    "BackupRefused": "import page",
    "NotABackup": "import page",
    "BackupDamaged": "import page",
    "UnsupportedBackupVersion": "import page",
    "BackupTooLarge": "import and export pages",
    "InvalidBackupData": "import page",
    "InconsistentBackup": "import page",
    "WeeksOutOfRange": "the simulator changes nothing",
    "EmptyOperation": "a mistake in the code: every form posts at least one item",
    "LedgerInconsistent": "damaged data: the error belongs into the log",
}

ERRORS: list[DomainError] = [
    errors.InvalidNumberError(),
    errors.NumberTooLongError(digits=31, maximum=30),
    errors.AmountOutOfRangeError(amount=0, minimum=1, maximum=MAX_MONEY_HALERS),
    errors.RateOutOfRange(units=9_999, maximum=1_000),
    errors.CoefficientOutOfRange(hundredths=0, minimum=1, maximum=1_000),
    errors.ZeroAmountError(),
    errors.ControlCharacterError(position=0),
    errors.TextLengthError(length=31, minimum=1, maximum=30),
    errors.InvalidTransfer(),
    errors.EnvelopeArchived(envelope_id="1"),
    errors.ProfileArchived(profile_id="1"),
    errors.NotArchived(active_id="1"),
    errors.DefaultEnvelopeProtected(envelope_id="1"),
    errors.BalanceNotZero(balances_halers={"1": 100}),
    errors.InsufficientFunds(available_halers=1, requested_halers=2),
    errors.MoneyLimitExceeded(envelope_id="1"),
    errors.AllocationExceedsTotal(excess_halers=100),
    errors.EnvelopeOfAnotherProfile(envelope_id="1"),
    errors.ReferenceToAnotherEnvelope(item_id="1"),
    errors.MatchingAlreadyActive(matching_id="1"),
    errors.MatchingEnded(matching_id="1", reason=TerminationReason.EXPIRED),
    errors.EndNotInFuture(expires_at_utc_ms=1),
    errors.BudgetBelowDrawdown(drawn_halers=100),
    errors.BankNotReady(),
    errors.BankNotActivated(),
    errors.BankAlreadyActivated(),
    errors.UnknownZone(zone_id="Mars/Base"),
    errors.InvalidLocalTime(),
    errors.InvalidDate(),
]


def subclasses(parent_class: type[DomainError]) -> set[str]:
    direct = parent_class.__subclasses__()
    return {found.__name__ for found in direct}.union(*(subclasses(found) for found in direct))


def test_section_5_7_every_domain_error_has_a_text():
    shown = {type(error).__name__ for error in ERRORS}
    assert shown.isdisjoint(WITHOUT_TEXT)
    assert shown | set(WITHOUT_TEXT) == subclasses(DomainError)
    for error in ERRORS:
        text = refusal_text(error, FormKind.TRANSFER)
        assert "Nothing was saved" in text, error
        assert "%(" not in text


@pytest.mark.parametrize("kind", [FormKind.WITHDRAWAL, FormKind.TRANSFER, FormKind.CORRECTION])
def test_section_5_8_each_operation_that_takes_money(kind: FormKind):
    error = InsufficientFunds(available_halers=1, requested_halers=2)
    assert f"Cannot perform {kind.value} of 0.02\u00a0Kč" in refusal_text(error, kind)


def test_section_5_7_error_without_a_text_is_raised():
    error = errors.LedgerInconsistent(cycle_id="1")
    with pytest.raises(errors.LedgerInconsistent):
        refusal_text(error, FormKind.WITHDRAWAL)
    with pytest.raises(InsufficientFunds):
        refusal_text(InsufficientFunds(available_halers=1, requested_halers=2), FormKind.DEPOSIT)


# Typed values survive the end of write mode


def session(browser: Client) -> str:
    """Everything that the server keeps for this browser."""
    data = SessionStore(browser.cookies["sessionid"].value).load()
    return json.dumps(data, ensure_ascii=False)


def unlock(browser: Client, url: str) -> Any:
    return browser.post(url, {"password": PASSWORD})


def test_section_6_4_typed_values_survive_unlocking(parent: Client, lego: str):
    fields = reviewed(parent, lego, "123,45", "Tajemství")
    parent.post("/lock")
    refused = parent.post(
        review_url(lego),
        {**fields, "action": "confirm", "password": "hunter2-hunter2", "other": "stray"},
    )
    assert refused["Location"] == f"/unlock?next={review_url(lego)}"
    kept = session(parent)
    assert "Tajemství" in kept
    for secret in (fields["token"], "hunter2-hunter2", "stray", "confirm"):
        assert secret not in kept
    assert ENTRIES_KEPT in main(parent.get(refused["Location"]))
    # Another page does not show them, and neither does this one before the password.
    assert "Tajemství" not in main(parent.get("/"))
    assert parent.get(review_url(lego)).status_code == 303

    target = unlock(parent, refused["Location"])["Location"]
    assert "Tajemství" not in main(parent.get("/children/new"))
    assert parent.head(target).status_code == 200
    page = main(parent.get(target))
    assert ENTRIES_KEPT in page
    assert (inputs(page)["amount"], inputs(page)["note"]) == ("123.45", "Tajemství")
    assert 'value="review"' in page
    assert balance(lego) == 100_000
    # Shown once.
    assert "Tajemství" not in session(parent)
    page = main(parent.get(target))
    assert ENTRIES_KEPT not in page
    assert inputs(page)["amount"] == ""


def test_section_6_4_invalid_entries_come_back_as_typed(parent: Client, lego: str):
    parent.post("/lock")
    refused = post(parent, review_url(lego), {"amount": "sto", "note": " x "}, "review")
    unlock(parent, refused["Location"])
    page = main(parent.get(review_url(lego)))
    assert (inputs(page)["amount"], inputs(page)["note"]) == ("sto", " x ")
    assert "This is not a number" not in page


def test_section_6_4_only_the_last_form_is_kept(parent: Client, lego: str):
    parent.post("/lock")
    post(parent, review_url(lego), {"amount": "1", "note": "první"}, "review")
    parent.post("/children/new", {"name": "Druhé"})
    assert "první" not in session(parent)
    assert "Druhé" in session(parent)
    # A form that keeps nothing.
    parent.post("/accounts/new", {"sign_in_name": "třetí", "new_password": PASSWORD})
    assert "třetí" not in session(parent)
    assert PASSWORD not in session(parent)


def test_section_6_4_long_entries_are_not_kept(parent: Client, lego: str):
    parent.post("/lock")
    post(parent, review_url(lego), {"amount": "1", "note": "první"}, "review")
    refused = post(parent, review_url(lego), {"amount": "1", "note": "ř" * 6_000}, "review")
    assert "ř" not in session(parent)
    assert "první" not in session(parent)
    assert "Nothing was saved. Unlock, then repeat the step." in main(
        parent.get(refused["Location"])
    )


def test_section_6_4_saved_change_drops_the_entries(parent: Client, lego: str):
    parent.post("/lock")
    refused = parent.post("/children/new", {"name": "Zapomenuté"})
    unlock(parent, refused["Location"])
    post(parent, review_url(lego), reviewed(parent, lego), "confirm")
    assert "Zapomenuté" not in session(parent)
    parent.post("/lock")
    parent.post("/children/new", {"name": "Zapomenuté"})
    parent.post("/sign-out")
    assert not Session.objects.exists()


def test_section_6_4_form_page_asks_for_the_password(parent: Client, bank: Bank, lego: str):
    parent.post("/lock")
    for url in (
        review_url(lego),
        "/children/new",
        f"/children/{bank.eva.profile_id}/edit",
        f"/children/{bank.eva.profile_id}/envelopes/new",
        f"/envelopes/{lego}/edit",
    ):
        response: Any = parent.get(url)
        assert (response.status_code, response["Location"]) == (303, f"/unlock?next={url}")


# Preview


def test_tim_002_summary_counts_interest_that_is_due(parent: Client, bank: Bank, lego: str):
    bank.clock.set(SUNDAY + 2 * WEEK)
    parent.post("/unlock", {"password": PASSWORD})
    page = main(post(parent, review_url(lego), {"amount": "100", "note": ""}, "review"))
    assert "Balance after 910 Kč" in words(page)


# The shared part of a page


def test_section_7_7_hidden_fields_and_errors_of_the_whole_form(parent: Client, bank: Bank):
    page = main(parent.get(f"/envelopes/{bank.savings}/edit"))
    assert re.search(r'<input type="hidden" name="seen_name" value="Savings"', page)
    assert "Seen name" not in page
    Profile.objects.filter(id=bank.eva.profile_id).update(archived=True)
    response = parent.post(f"/envelopes/{bank.savings}/edit", inputs(page))
    assert (
        '<div class="banner error" role="alert"><p>This child is archived, so it can only '
        "be viewed. Nothing was saved. Restore the child first.</p>" in main(response)
    )
