"""The pages for a bonus, a withdrawal, a transfer and a correction (issue #157)."""

import html
import re
from typing import Any

import pytest
from django.test import Client

from domain.money import MAX_MONEY_HALERS
from domain.requests import FormKind
from mfb import services
from persistence import startup
from persistence.ledger import LedgerStore
from persistence.models import Item, Operation, Profile
from tests.e2e.conftest import PASSWORD
from tests.e2e.test_bank_pages import UNKNOWN_ID, main, words
from tests.e2e.test_changes import ENTRIES_KEPT, inputs
from tests.e2e.test_deposit import Anna
from tests.integration.test_settlement import Bank, balance

pytestmark = pytest.mark.django_db

KINDS = ("bonus", "withdrawal", "transfer", "correction")


class Family(Anna):
    """Anna with 1 000 Kč in Lego and nothing in her other envelopes."""

    def __init__(self, browser: Client, bank: Bank) -> None:
        super().__init__(browser, bank)
        bank.bonus(self.lego, 100_000)
        self.item = Item.objects.get(envelope_id=self.lego).item_id

    def address(self, kind: str) -> str:
        return f"/envelopes/{self.lego}/{kind}"

    def entries(self, kind: str, amount: str = "300") -> dict[str, str]:
        """What a parent types so that `amount` leaves Lego, or is added by a bonus."""
        extra = {
            "transfer": {"target": self.bike},
            "correction": {"direction": "take", "category": "none"},
        }
        return {"amount": amount, **extra.get(kind, {})}

    def submit(self, url: str, fields: dict[str, str], action: str = "review") -> str:
        return main(self.browser.post(url, {**fields, "action": action}))

    def summary(self, kind: str, **fields: str) -> str:
        return self.submit(self.address(kind), {**self.entries(kind), **fields})

    def confirm(self, url: str, page: str) -> str:
        """Confirm the summary, and return the text of the envelope page that opens."""
        fields = {name: html.unescape(value) for name, value in inputs(page).items()}
        response: Any = self.browser.post(url, {**fields, "action": "confirm"})
        assert (response.status_code, response["Location"]) == (302, f"/envelopes/{self.lego}")
        return words(main(self.browser.get(response["Location"])))


@pytest.fixture
def anna(parent: Client, bank: Bank) -> Family:
    return Family(parent, bank)


def facts(page: str) -> str:
    return words(page.split('<dl class="review">')[1].split("</dl>")[0])


# The envelope page


def test_section_7_1_buttons_of_an_envelope(anna: Family):
    page = main(anna.browser.get(f"/envelopes/{anna.lego}"))
    direct, more = page.split('<div class="menu" id="more" popover>')
    assert '<button type="button" popovertarget="more">More</button>' in direct
    more = more.split("</div>")[0]
    for kind in ("withdrawal", "transfer"):
        assert f'href="{anna.address(kind)}"' in direct
    for kind in ("bonus", "correction", "edit"):
        assert f'href="{anna.address(kind)}"' in more
    assert f"/children/{anna.id}/deposit" in direct


def test_section_6_4_no_buttons_in_child_view_or_the_archive(anna: Family):
    def links() -> list[str]:
        pages = (f"/envelopes/{anna.lego}", f"/children/{anna.id}/history")
        found = "".join(main(anna.browser.get(url)) for url in pages)
        return re.findall(r'href="[^"]*/(?:bonus|withdrawal|transfer|correction)"', found)

    assert len(links()) == 6
    anna.browser.post("/lock")
    assert links() == []
    anna.browser.post("/unlock", {"password": PASSWORD})
    Profile.objects.filter(id=anna.id).update(archived=True)
    assert links() == []
    for kind in KINDS:
        response: Any = anna.browser.get(anna.address(kind))
        assert (response.status_code, response["Location"]) == (302, f"/envelopes/{anna.lego}")


# Withdrawal


def test_fr_5_1_withdrawal(anna: Family):
    url = anna.address("withdrawal")
    page = main(anna.browser.get(url))
    assert "Withdraw money (child: Anna, envelope: Lego)" in words(page)
    assert "Available balance: 1,000 Kč." in words(page)
    page = anna.summary("withdrawal", amount="300,50", note="Kino")
    assert facts(page) == "Amount 300.50 Kč Lego: balance 1,000 Kč → 699.50 Kč Note Kino"
    assert "Do not forget to hand over the money to the child." in words(page)
    assert balance(anna.lego) == 100_000
    text = anna.confirm(url, page)
    assert "Withdrawal saved." in text
    assert balance(anna.lego) == 69_950
    assert LedgerStore().envelope_metrics(anna.lego).withdrawals == 30_050
    # The exact balance is allowed.
    anna.confirm(url, anna.summary("withdrawal", amount="699,50"))
    assert balance(anna.lego) == 0


@pytest.mark.parametrize("kind", KINDS)
def test_section_5_2_commas_between_thousands(anna: Family, kind: str, settings: Any):
    url = anna.address(kind)
    page = anna.summary(kind, amount="1,000")
    assert "1,000 Kč" in facts(page)
    # The value of the summary is read again, also after a return to the form.
    fields = {name: html.unescape(value) for name, value in inputs(page).items()}
    assert fields["amount"] == "1000"
    assert "1,000 Kč" in facts(anna.submit(url, fields))
    # What was typed comes back as it was typed.
    mistake = {"target": ""} if kind == "transfer" else {"note": "x" * 1000}
    page = anna.summary(kind, amount="1,000", **mistake)
    assert inputs(page)["amount"] == "1,000"
    settings.LANGUAGE_CODE = "cs"
    page = anna.summary(kind, amount="1,000")
    assert 'id="id_amount_error"' in page
    assert inputs(page)["amount"] == "1,000"
    assert balance(anna.lego) == 100_000


@pytest.mark.parametrize("kind", ["withdrawal", "transfer", "correction"])
def test_section_5_8_more_than_available(anna: Family, kind: str):
    anna.bank.bonus(anna.savings, 200_000)
    page = anna.summary(kind, amount="1 500")
    assert (
        f"Cannot perform {kind} of 1,500 Kč: available balance 1,000 Kč, requested 1,500 Kč. "
        "Nothing was saved. Reduce the amount or select another envelope." in words(page)
    )
    assert 'id="id_amount_error"' in page
    assert 'value="review"' in page
    assert '<a href="#id_amount">Reduce the amount to at most 1,000' in page
    text = "Select the envelope Savings (2,000 Kč)"
    assert f'<a href="/envelopes/{anna.savings}/{kind}">{text}</a>' in page.replace("\xa0", " ")
    assert f'href="/envelopes/{anna.bike}/{kind}"' in page
    assert f'href="{anna.address(kind)}"' not in page


def test_section_5_8_no_smaller_amount_from_an_empty_envelope(anna: Family):
    page = anna.submit(f"/envelopes/{anna.bike}/withdrawal", {"amount": "1"})
    assert "available balance 0 Kč" in words(page)
    assert "#id_amount" not in page
    assert f'href="{anna.address("withdrawal")}"' in page


# Bonus


def test_opr_006_bonus_adds_no_matching(anna: Family):
    anna.add_rule(anna.lego)
    url = anna.address("bonus")
    text = words(main(anna.browser.get(url)))
    assert "does not count as a deposit of the child, and matching adds nothing to it." in text
    page = anna.summary("bonus", amount="50", note="Vysvědčení")
    assert facts(page) == "Amount 50 Kč Lego: balance 1,000 Kč → 1,050 Kč Note Vysvědčení"
    assert "Bonus saved." in anna.confirm(url, page)
    assert balance(anna.lego) == 105_000
    assert Item.objects.filter(envelope_id=anna.lego, note="Vysvědčení").count() == 1
    metrics = LedgerStore().envelope_metrics(anna.lego)
    assert (metrics.own_deposits, metrics.bonuses) == (0, 105_000)


# Transfer


def test_dat_010_transfer(anna: Family):
    url = anna.address("transfer")
    page = main(anna.browser.get(url))
    assert re.findall(r'<option value="([^"]*)"', page) == ["", anna.savings, anna.bike]
    assert "note" not in inputs(page)
    page = anna.summary("transfer")
    assert facts(page) == (
        "Amount 300 Kč From the envelope Lego To the envelope Bike "
        "Lego: balance 1,000 Kč → 700 Kč Bike: balance 0 Kč → 300 Kč"
    )
    assert "Transfer saved." in anna.confirm(url, page)
    assert anna.balances() == (0, 70_000, 30_000)
    # Nothing is chosen for the parent.
    page = anna.summary("transfer", target="")
    assert "This field is empty." in page
    assert 'id="id_target_error"' in page


def test_dat_010_transfer_only_within_one_child(anna: Family):
    for forged in (anna.bank.savings, anna.lego):
        page = anna.summary("transfer", target=forged)
        assert "Money can only be transferred between two different envelopes of one child." in page
        assert 'id="id_target_error"' in page
        fields = {**inputs(anna.summary("transfer")), "target": forged}
        page = anna.submit(anna.address("transfer"), fields, "confirm")
        assert "Money can only be transferred" in page
    refused = anna.browser.post(
        anna.address("transfer"),
        {**anna.entries("transfer"), "target": UNKNOWN_ID, "action": "review"},
    )
    assert refused.status_code == 404
    assert anna.balances() == (0, 100_000, 0)


def test_us_1_6_no_other_envelope(anna: Family, bank: Bank):
    only = bank.create_profile("Jan")
    page = main(anna.browser.get(f"/envelopes/{only.default_envelope_id}/transfer"))
    assert "There is no other envelope to transfer money to." in page
    assert f'href="/children/{only.profile_id}/envelopes/new"' in page
    assert "<form" not in page


# Correction


@pytest.mark.parametrize("direction", ["add", "take"])
@pytest.mark.parametrize(
    ("category", "metric", "name"),
    [
        ("ownDeposits", "own_deposits", "Own deposits"),
        ("bonuses", "bonuses", "Bonuses"),
        ("interests", "interest", "Interest earned"),
        ("withdrawals", "withdrawals", "Withdrawals"),
        ("none", "unclassified_corrections", ""),
    ],
)
def test_dat_003_correction_of_each_category(
    anna: Family, direction: str, category: str, metric: str, name: str
):
    before = getattr(LedgerStore().envelope_metrics(anna.lego), metric)
    page = anna.summary("correction", amount="20", direction=direction, category=category)
    text = words(page)
    delta = 2_000 if direction == "add" else -2_000
    ways = {True: "up", False: "down"}
    assert f"The balance will go {ways[delta > 0]} by 20 Kč." in text
    change = -delta if category == "withdrawals" else delta
    if name:
        assert f"{name} will go {ways[change > 0]} by 20 Kč." in text
    else:
        assert "Own deposits, bonuses, interest earned and withdrawals will not change." in text
    assert "Correction saved." in anna.confirm(anna.address("correction"), page)
    assert balance(anna.lego) == 100_000 + delta
    assert getattr(LedgerStore().envelope_metrics(anna.lego), metric) == before + change


def test_dat_003_nothing_is_preset(anna: Family):
    page = main(anna.browser.get(anna.address("correction")))
    assert re.findall(r'<input type="radio" name="direction" value="(\w+)"', page) == [
        "add",
        "take",
    ]
    assert "checked" not in page
    assert re.findall(r'value="([^"]*)" selected', page) == [""]
    assert "already added are not calculated again" in words(page)
    page = anna.summary("correction", direction="", category="")
    assert page.count("This field is empty.") == 2
    for name in ("direction", "category"):
        fields = {**anna.entries("correction"), name: "x", "action": "review"}
        assert anna.browser.post(anna.address("correction"), fields).status_code == 400


def test_section_7_7_error_of_the_direction_is_linked_to_its_choices(anna: Family):
    page = anna.summary("correction", direction="")
    [ids] = re.findall(r'<fieldset [^>]*aria-describedby="([^"]*)"', page)
    texts = [re.findall(rf'id="{each}"[^>]*>(.*?)</', page, re.S) for each in ids.split()]
    assert "This field is empty." in words(str(texts))


def test_fr_3_2_five_thousand_instead_of_five_hundred(anna: Family):
    anna.deposit(anna.lego, 500_000)
    item = Item.objects.get(envelope_id=anna.lego, type="CHILD_DEPOSIT").item_id
    link = f"/items/{item}/correction"
    for url in (f"/envelopes/{anna.lego}", f"/children/{anna.id}/history"):
        assert f'<a href="{link}" hx-boost="false">Correct</a>' in main(anna.browser.get(url))
    response: Any = anna.browser.get(link)
    url = f"{anna.address('correction')}?item={item}"
    assert (response.status_code, response["Location"]) == (302, url)

    corrects = "Corrects: Own deposit +5,000 Kč, "
    text = words(main(anna.browser.get(url)))
    assert re.search(
        re.escape(corrects) + r"\d+ \w+ \d+, \d\d:\d\d\. Available balance: 6,000 Kč\.", text
    )
    fields = {"direction": "take", "amount": "4500", "category": "ownDeposits", "note": "Překlep"}
    page = anna.submit(url, fields)
    assert corrects in words(page)
    assert "Lego: balance 6,000 Kč → 1,500 Kč" in words(page)
    assert "Own deposits will go down by 4,500 Kč." in words(page)
    assert corrects in anna.confirm(url, page)
    stored = Item.objects.get(type="CORRECTION", envelope_id=anna.lego)
    assert (stored.balance_delta_halers, stored.correction_ref_item_id) == (-450_000, item)
    assert stored.note == "Překlep"


def test_opr_008_reference_limits_nothing(anna: Family):
    """More than the item, in its direction, in another category, and twice."""
    url = f"{anna.address('correction')}?item={anna.item}"
    fields = {"direction": "add", "amount": "2000", "category": "interests"}
    for _ in range(2):
        anna.confirm(url, anna.submit(url, fields))
    assert balance(anna.lego) == 500_000
    # Also a correction can be corrected.
    second = Item.objects.filter(type="CORRECTION", envelope_id=anna.lego)[0].item_id
    url = f"{anna.address('correction')}?item={second}"
    assert "Corrects: Correction +2,000 Kč" in words(main(anna.browser.get(url)))


def test_dat_007_reference_to_another_envelope(anna: Family):
    other = Item.objects.filter(envelope_id=anna.bank.savings)[0].item_id
    for wrong in (other, UNKNOWN_ID, "x", ""):
        url = f"{anna.address('correction')}?item={wrong}"
        assert anna.browser.get(url).status_code == 404
        fields = {**anna.entries("correction"), "action": "review"}
        assert anna.browser.post(url, fields).status_code == 404
    assert anna.browser.get(f"/items/{UNKNOWN_ID}/correction").status_code == 404


def test_dat_007_item_from_an_older_page_of_the_history(
    anna: Family, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("persistence.overview.HISTORY_PAGE_SIZE", 1)
    for _ in range(2):
        anna.bank.bonus(anna.lego, 100)
    page = main(anna.browser.get(f"{anna.address('correction')}?item={anna.item}"))
    assert "Corrects: Bonus from the parent +1,000 Kč" in words(page)


def test_dat_014_correct_link_while_the_bank_is_not_ready(
    anna: Family, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(startup, "_last_result", None)
    response: Any = anna.browser.get(f"/items/{anna.item}/correction")
    assert (response.status_code, response["Location"]) == (302, "/")
    assert "the data of the bank have not been verified" in anna.browser.get("/").text


# All four


@pytest.mark.parametrize("kind", KINDS)
def test_opr_007_zero_is_refused(anna: Family, kind: str):
    for amount in ("0", "-5"):
        page = anna.summary(kind, amount=amount)
        assert "The amount must be from 0.01 Kč to 99,999,999.99 Kč." in words(page)
        assert 'id="id_amount_error"' in page
    assert balance(anna.lego) == 100_000


@pytest.mark.parametrize("kind", KINDS)
def test_tim_018_double_click_posts_once(anna: Family, kind: str):
    page = anna.summary(kind)
    before = Operation.objects.count()
    texts = [anna.confirm(anna.address(kind), page) for _ in range(2)]
    assert texts[0] == texts[1]
    assert Operation.objects.count() == before + 1
    assert balance(anna.lego) == (130_000 if kind == "bonus" else 70_000)


@pytest.mark.parametrize("kind", KINDS)
def test_opr_024_archived_envelope(anna: Family, kind: str):
    fields = inputs(anna.summary(kind))
    anna.bank.withdraw(anna.lego, 100_000)
    anna.archive(anna.lego)
    before = Operation.objects.count()
    page = anna.submit(anna.address(kind), fields, "confirm")
    assert "This envelope is archived, so it can only be viewed. Nothing was saved." in page
    assert Operation.objects.count() == before


def test_opr_024_archived_target(anna: Family):
    fields = inputs(anna.summary("transfer"))
    anna.archive(anna.bike)
    page = anna.submit(anna.address("transfer"), fields, "confirm")
    assert "This envelope is archived" in page
    assert 'id="id_target_error"' in page
    assert f'value="{anna.bike}"' not in page
    assert anna.balances() == (0, 100_000, 0)


@pytest.mark.parametrize("kind", ["withdrawal", "transfer", "correction"])
def test_dat_011_balance_fell_before_the_confirmation(anna: Family, kind: str):
    fields = inputs(anna.summary(kind))
    anna.bank.withdraw(anna.lego, 80_000)
    page = anna.submit(anna.address(kind), fields, "confirm")
    assert "available balance 200 Kč, requested 300 Kč. Nothing was saved." in words(page)
    assert inputs(page)["amount"] == "300"
    assert anna.balances() == (0, 20_000, 0)


def test_dat_015_limit(anna: Family):
    anna.bank.bonus(anna.bike, MAX_MONEY_HALERS)
    page = anna.summary("transfer")
    assert "it would exceed the limit 99,999,999.99 Kč" in words(page)
    assert 'id="id_amount_error"' in page
    largest = "99999999,99"
    assert "it would exceed the limit" in anna.summary("bonus", amount=largest)
    assert "it would exceed the limit" in anna.summary(
        "correction", direction="add", amount=largest
    )


def test_section_6_4_typed_values_survive_unlocking(anna: Family):
    url = f"{anna.address('correction')}?item={anna.item}"
    fields = {**anna.entries("correction", "sto"), "note": "Oprava"}
    anna.browser.post("/lock")
    refused: Any = anna.browser.post(url, {**fields, "action": "review"})
    target: Any = anna.browser.post(refused["Location"], {"password": PASSWORD})
    assert target["Location"] == url
    page = main(anna.browser.get(url))
    assert ENTRIES_KEPT in page
    assert (inputs(page)["amount"], inputs(page)["note"]) == ("sto", "Oprava")
    assert re.findall(r'value="(\w+)"[^>]* checked', page) == ["take"]
    assert re.findall(r'value="(\w+)" selected', page) == ["none"]


def test_section_5_8_in_czech(anna: Family, czech: None):
    text = words(anna.summary("withdrawal", amount="1500"))
    assert "Nelze provést výběr 1 500 Kč: dostupný zůstatek 1 000 Kč, požadováno 1 500 Kč." in text
    assert "Snížit částku nejvýše na 1 000 Kč" in text
    text = words(anna.summary("correction", category="withdrawals"))
    assert "Do které kategorie patří" in words(main(anna.browser.get(anna.address("correction"))))
    assert "Zůstatek se sníží o 300 Kč. Výběry se zvýší o 300 Kč." in text


def test_tim_018_token_belongs_to_one_form(anna: Family):
    fields = inputs(anna.summary("withdrawal"))
    fields["token"] = anna.bank.token(FormKind.BONUS)
    page = anna.submit(anna.address("withdrawal"), fields, "confirm")
    assert "The form has expired. Nothing was saved." in page
    assert services.overview.envelope(anna.lego).envelope.balance_halers == 100_000
