"""The page on which a parent enters a deposit (issue #156)."""

import html
import re
from datetime import date
from typing import Any

import pytest
from django.test import Client

from domain.bank_store import EnvelopeSettings
from domain.deposits import DepositPart
from domain.matching import MatchingTerms
from domain.matching_rules import MatchingService
from domain.money import MAX_MONEY_HALERS
from domain.requests import FormKind
from domain.schedule import end_of_day
from mfb import services
from persistence.models import Envelope, Item, MatchingRule, Operation, Profile
from tests.e2e.conftest import PASSWORD
from tests.e2e.test_bank_pages import UNKNOWN_ID, main, words
from tests.e2e.test_changes import ENTRIES_KEPT, inputs
from tests.integration.test_settlement import SUNDAY, WEEK, Bank, balance

pytestmark = pytest.mark.django_db

# When the tests begin, five milliseconds after an interest cycle.
TODAY = date(2026, 7, 19)
NEXT_CYCLE = SUNDAY + 2 * WEEK


class Anna:
    """A child with three empty envelopes, and the browser of the parent."""

    def __init__(self, browser: Client, bank: Bank) -> None:
        self.browser = browser
        self.bank = bank
        created = bank.create_profile("Anna")
        self.id = created.profile_id
        self.savings = created.default_envelope_id
        self.lego = self.add_envelope("Lego")
        self.bike = self.add_envelope("Bike")
        self.page = f"/children/{self.id}"
        self.url = f"{self.page}/deposit"

    def add_envelope(self, name: str) -> str:
        token = self.bank.token(FormKind.CREATE_ENVELOPE)
        return services.bank.create_envelope(token, self.id, EnvelopeSettings(name))

    def archive(self, envelope_id: str) -> None:
        services.bank.archive_envelope(
            self.bank.token(FormKind.ARCHIVE_ENVELOPE), envelope_id, frozenset()
        )

    def add_rule(self, envelope_id: str, coefficient: int = 100, **terms: Any) -> str:
        return MatchingService(services.gateway).create(
            self.bank.token(FormKind.CREATE_MATCHING),
            envelope_id,
            MatchingTerms(coefficient, **terms),
        )

    def deposit(self, envelope_id: str, halers: int) -> None:
        """What the other parent does meanwhile."""
        parts = [DepositPart(envelope_id, halers)]
        lines = services.ledger.preview_deposit(self.id, halers, parts, "")
        token = self.bank.token(FormKind.DEPOSIT)
        confirmed = [each.line for each in lines]
        services.ledger.deposit(token, self.id, halers, parts, "", confirmed)

    def later(self, utc_ms: int) -> None:
        """Let time pass; the parent has to unlock again."""
        self.bank.clock.set(utc_ms)
        self.browser.post("/sign-in", {"sign_in_name": "eva", "password": PASSWORD})

    def typed(self, total: str, note: str = "", **parts: str) -> dict[str, str]:
        """The fields of the form; `parts` by the names `savings`, `lego` and `bike`.

        Amounts are typed after "Amounts you choose" was selected, unless `into` says otherwise.
        """
        into = parts.pop("into", "parts")
        typed = {f"part_{getattr(self, name)}": amount for name, amount in parts.items()}
        return {"total": total, "into": into, "note": note, **typed}

    def review(self, total: str, note: str = "", **parts: str) -> str:
        return self.send(self.typed(total, note, **parts), "review")

    def send(self, fields: dict[str, str], action: str = "confirm") -> str:
        return main(self.answer(fields, action))

    def answer(self, fields: dict[str, str], action: str = "confirm") -> Any:
        return self.browser.post(self.url, {**fields, "action": action})

    def saved(self, fields: dict[str, str]) -> str:
        """Confirm, and return the text of the page that opens."""
        response = self.answer(fields)
        assert (response.status_code, response["Location"]) == (302, self.page)
        return words(main(self.browser.get(self.page)))

    def balances(self) -> tuple[int, int, int]:
        return balance(self.savings), balance(self.lego), balance(self.bike)


@pytest.fixture
def anna(parent: Client, bank: Bank) -> Anna:
    return Anna(parent, bank)


def test_section_5_2_commas_between_thousands(anna: Anna, settings: Any):
    text = words(anna.review("1,234.50", lego="1,000"))
    assert "Whole deposit 1,234.50 Kč" in text
    assert "Lego +1,000 Kč" in text
    settings.LANGUAGE_CODE = "cs"
    page = anna.review("1,000", lego="1,000")
    assert 'id="id_total_error"' in page
    assert f'id="id_part_{anna.lego}_error"' in page


# The form


def test_us_1_3_form(anna: Anna):
    assert f'<a href="{anna.url}">Enter a deposit</a>' in main(anna.browser.get(anna.page))
    page = main(anna.browser.get(anna.url))
    names = [name for name in inputs(page) if name.startswith("part_")]
    # The default envelope first, then by name.
    assert names == [f"part_{each}" for each in (anna.savings, anna.bike, anna.lego)]
    text = words(page)
    assert "Enter a deposit (child: Anna)" in text
    assert "This envelope also gets whatever is left of the deposit." in text
    assert text.count("whatever is left") == 1
    # FR3.7
    assert "enter it today and explain it in the note" in text
    assert 'type="date"' not in page


def test_fr_2_7_opened_from_an_envelope(anna: Anna):
    url = f"{anna.url}?envelope={anna.lego}"
    assert f'href="{url}"' in main(anna.browser.get(f"/envelopes/{anna.lego}"))
    page = main(anna.browser.get(url))
    names = [name for name in inputs(page) if name.startswith("part_")]
    assert names == [f"part_{each}" for each in (anna.lego, anna.savings, anna.bike)]
    for unknown in ("x", UNKNOWN_ID):
        assert anna.browser.get(f"{anna.url}?envelope={unknown}").status_code == 200


def test_fr_2_7_only_the_default_envelope(anna: Anna):
    anna.archive(anna.lego)
    anna.archive(anna.bike)
    page = main(anna.browser.get(anna.url))
    assert not any(name.startswith("part_") or name == "into" for name in inputs(page))
    anna.saved(inputs(anna.review("10")))
    assert balance(anna.savings) == 1_000


def test_section_6_4_no_link_in_child_view_or_the_archive(anna: Anna):
    anna.browser.post("/lock")
    for url in (anna.page, f"/envelopes/{anna.lego}"):
        assert "/deposit" not in main(anna.browser.get(url))
    anna.browser.post("/unlock", {"password": PASSWORD})
    Profile.objects.filter(id=anna.id).update(archived=True)
    assert "/deposit" not in main(anna.browser.get(anna.page))
    response: Any = anna.browser.get(anna.url)
    assert (response.status_code, response["Location"]) == (302, anna.page)
    assert "This child is archived" in anna.review("10")


def test_section_7_8_deposit_of_an_unknown_child(parent: Client):
    assert parent.get(f"/children/{UNKNOWN_ID}/deposit").status_code == 404


# Where the deposit goes (issue #229)


def selected(page: str) -> str:
    """The value of the choice that is selected."""
    [tag] = [tag for tag in re.findall(r"<input[^>]*>", page) if " checked" in tag]
    assert ' name="into"' in tag
    return re.findall(r' value="([^"]*)"', tag)[0]


def test_us_1_3_choices(anna: Anna):
    page = main(anna.browser.get(anna.url))
    values = re.findall(r'<input[^>]* name="into" value="([^"]*)"', page)
    assert values == [anna.savings, anna.bike, anna.lego, "evenly", "parts"]
    text = words(page)
    assert (
        "Where to put the deposit Savings Bike Lego or split it "
        "Evenly between all Amounts you choose" in text
    )
    assert selected(page) == anna.savings
    # The same color as on the page of the child, whatever the order of this list.
    page = main(anna.browser.get(f"{anna.url}?envelope={anna.lego}"))
    assert re.findall(r'<span class="mark (env-\d)">.*?</span><span>(\w+)', page) == [
        ("env-3", "Lego"),
        ("env-1", "Savings"),
        ("env-2", "Bike"),
    ]


def test_fr_2_7_envelope_of_the_page_is_selected(anna: Anna):
    assert selected(main(anna.browser.get(f"{anna.url}?envelope={anna.lego}"))) == anna.lego
    anna.archive(anna.lego)
    for unknown in ("x", UNKNOWN_ID, anna.lego):
        page = main(anna.browser.get(f"{anna.url}?envelope={unknown}"))
        assert selected(page) == anna.savings


@pytest.mark.parametrize("name", ["savings", "lego"])
def test_opr_001_whole_deposit_into_one_envelope(anna: Anna, name: str):
    into = getattr(anna, name)
    # What was typed for the parts before, here even wrong, does not count.
    page = anna.review("200", into=into, bike="sto")
    text = words(page)
    assert f"{name.capitalize()} +200 Kč Balance: 0 Kč → 200 Kč" in text
    assert "The rest goes to" not in text
    assert "Bike" not in text
    anna.saved(inputs(page))
    assert balance(into) == sum(anna.balances()) == 20_000


@pytest.mark.parametrize(
    ("total", "savings", "others", "rest"),
    [("100", "34", "33", "1"), ("300", "100", "100", ""), ("2", "0.68", "0.66", "0.02")],
)
def test_opr_001_even_split(anna: Anna, total: str, savings: str, others: str, rest: str):
    page = anna.review(total, into="evenly")
    text = words(page)
    automatic = f"The rest goes to the default envelope: {rest} Kč " if rest else ""
    assert f"Savings +{savings} Kč {automatic}Balance" in text
    assert f"Bike +{others} Kč Balance" in text
    assert f"Lego +{others} Kč Balance" in text
    anna.saved(inputs(page))
    assert sum(anna.balances()) == int(total) * 100


def test_opr_010_even_split_can_miss_the_smallest_deposit(anna: Anna):
    anna.add_rule(anna.lego, min_deposit_halers=5_000)
    assert "The parent adds nothing: the smallest deposit" in words(
        anna.review("100", into="evenly")
    )


def test_dat_011_even_split_with_other_envelopes_than_in_the_summary(anna: Anna):
    fields = inputs(anna.review("100", into="evenly"))
    anna.archive(anna.lego)
    page = anna.send(fields)
    text = words(page)
    assert "The envelopes of this child have changed in the meantime. Nothing was saved." in text
    assert "What the parent adds" not in text
    assert "Savings +50 Kč" in text
    anna.add_envelope("Train")
    page = anna.send(inputs(page))
    assert "Train +33 Kč" in words(page)
    assert sum(anna.balances()) == 0
    anna.saved(inputs(page))
    assert anna.balances() == (3_400, 0, 3_300)


def test_dat_011_even_split_left_with_the_default_envelope(anna: Anna):
    fields = inputs(anna.review("100", into="evenly"))
    anna.archive(anna.lego)
    anna.archive(anna.bike)
    page = anna.send(fields)
    assert "The envelopes of this child have changed in the meantime." in page
    anna.saved(inputs(page))
    assert balance(anna.savings) == 10_000


def test_opr_024_selected_envelope_was_archived(anna: Anna):
    fields = inputs(anna.review("30", into=anna.lego))
    anna.archive(anna.lego)
    page = anna.send(fields)
    assert "This envelope is archived, so it can only be viewed. Nothing was saved." in page
    assert 'id="id_into_error"' in page
    assert "Lego (archived)" in page
    assert selected(page) == anna.lego
    assert anna.balances() == (0, 0, 0)
    anna.archive(anna.bike)
    # Also if only the default envelope is left; its deposit needs no new summary.
    assert 'id="id_into_error"' in anna.send(fields)
    anna.saved(inputs(anna.review("30", into=anna.savings)))
    assert balance(anna.savings) == 3_000


def test_dat_011_other_envelopes_do_not_matter_for_one_envelope(anna: Anna):
    fields = inputs(anna.review("30", into=anna.savings))
    anna.archive(anna.lego)
    anna.archive(anna.bike)
    anna.saved(fields)
    assert balance(anna.savings) == 3_000


def test_dat_011_renamed_envelope_does_not_matter_for_an_even_split(anna: Anna):
    fields = inputs(anna.review("100", into="evenly"))
    Envelope.objects.filter(id=anna.bike).update(name="Zebra")
    anna.saved(fields)
    assert anna.balances() == (3_400, 3_300, 3_300)


def test_opr_001_without_a_choice_the_amounts_count(anna: Anna):
    typed = anna.typed("30", lego="10")
    del typed["into"]
    anna.saved(inputs(anna.send(typed, "review")))
    assert anna.balances() == (2_000, 1_000, 0)


def test_dat_015_limit_of_the_selected_envelope(anna: Anna):
    anna.bank.bonus(anna.lego, MAX_MONEY_HALERS)
    for into in (anna.lego, "evenly"):
        page = anna.review("30", into=into)
        assert "it would exceed the limit" in page
        assert 'id="id_into_error"' in page


def test_opr_024_even_split_of_a_child_archived_meanwhile(anna: Anna):
    fields = inputs(anna.review("30", into="evenly"))
    services.bank.archive_profile(anna.bank.token(FormKind.ARCHIVE_PROFILE), anna.id, frozenset())
    assert "This child is archived" in anna.send(fields)


def test_opr_029_unknown_choice_is_refused(anna: Anna, bank: Bank):
    for bad in ("x", UNKNOWN_ID, bank.savings):
        assert anna.answer(anna.typed("30", into=bad), "review").status_code == 400


def test_section_6_4_choice_survives_editing_and_unlocking(anna: Anna):
    fields = inputs(anna.review("30", into="evenly"))
    assert selected(anna.send(fields, "edit")) == "evenly"
    anna.browser.post("/lock")
    refused: Any = anna.answer(fields)
    anna.browser.post(refused["Location"], {"password": PASSWORD})
    page = main(anna.browser.get(anna.url))
    assert ENTRIES_KEPT in page
    assert selected(page) == "evenly"


# Splitting


def test_opr_001_remainder_goes_to_the_default_envelope(anna: Anna):
    # By its role, not by its name.
    Envelope.objects.filter(id=anna.savings).update(name="Reserve")
    page = anna.review("1 000", savings="200", lego="300")
    text = words(page)
    assert "Whole deposit 1,000 Kč" in text
    assert "Reserve +700 Kč The rest goes to the default envelope: 500 Kč" in text
    assert "Lego +300 Kč" in text
    assert "Bike" not in text
    assert anna.balances() == (0, 0, 0)
    assert "Deposit saved." in anna.saved(inputs(page))
    assert anna.balances() == (70_000, 30_000, 0)


def test_opr_002_too_much_is_refused(anna: Anna):
    page = anna.review("1 000", lego="700", bike="500")
    assert (
        "The parts add up to 200 Kč more than the whole deposit. Nothing was saved."
        in page.replace("\u00a0", " ")
    )
    assert inputs(page)[f"part_{anna.lego}"] == "700"
    assert 'value="review"' in page


def test_opr_003_zero_and_empty_parts(anna: Anna):
    page = anna.review("10", savings="", lego="0", bike=" ")
    text = words(page)
    assert "Savings +10 Kč The rest goes to the default envelope: 10 Kč" in text
    assert "Lego" not in text
    anna.saved(inputs(page))
    assert anna.balances() == (1_000, 0, 0)
    # The whole deposit must be there.
    assert "This field is empty." in anna.review("", lego="1")
    assert "The amount must be from 0.01 Kč" in words(anna.review("0"))


def test_opr_005_negative_part_is_refused(anna: Anna):
    page = anna.review("10", lego="-1", bike="11")
    assert "The amount must be from 0 Kč to 99,999,999.99 Kč." in words(page)
    assert f'id="id_part_{anna.lego}_error"' in page


# Summary


@pytest.mark.parametrize(
    ("budget", "bonus", "outcome"),
    [
        (None, 200, "The parent adds 200 Kč."),
        (
            12_000,
            120,
            "The parent adds 120 Kč. "
            "That is all that is left up to the limit, so the rule then ends.",
        ),
    ],
)
def test_section_7_9_summary(anna: Anna, budget: int | None, bonus: int, outcome: str):
    anna.bank.bonus(anna.savings, 100_000)
    anna.add_rule(anna.bike, min_deposit_halers=10_000, budget_halers=budget)
    page = anna.review("1000,00", " Od  babičky ", lego="300", bike="200")
    assert words(page.split("Check the summary.")[1].split("<form")[0]) == (
        "Whole deposit 1,000 Kč "
        "Savings +500 Kč "
        "The rest goes to the default envelope: 500 Kč "
        "Balance: 1,000 Kč → 1,500 Kč "
        f"Bike +200 Kč {outcome} "
        "Parent adds 1 Kč for every 1 Kč of the child "
        f"Balance: 0 Kč → {200 + bonus} Kč "
        "Lego +300 Kč "
        "Balance: 0 Kč → 300 Kč "
        "Note Od babičky"
    )
    text = anna.saved({name: html.unescape(value) for name, value in inputs(page).items()})
    assert f"Deposit saved. The parent added {bonus} Kč." in text
    assert anna.balances() == (150_000, 30_000, (200 + bonus) * 100)
    assert set(Item.objects.filter(child_id=anna.id, type="CHILD_DEPOSIT").values_list("note")) == {
        ("Od  babičky",)
    }


def test_opr_017_every_reason_in_the_summary(anna: Anna):
    def summary(amount: str) -> str:
        page = anna.review(amount, lego=amount)
        for stored in ("belowMinimum", "zeroNoItem", "inactive", "expired", "exhausted"):
            assert stored not in page
        return words(page)

    assert "The parent adds" not in summary("10")
    anna.add_rule(anna.lego, 1, min_deposit_halers=20, budget_halers=10)
    text = summary("0,10")
    assert "The parent adds nothing: the smallest deposit for the rule is 0.20 Kč." in text
    assert "Parent adds 0.01 Kč for every 1 Kč of the child" in text
    assert "The parent adds nothing: the bonus would be too small to add" in summary("0,20")
    assert "The parent adds 0.05 Kč." in summary("5")
    assert "The parent adds 0.10 Kč. That is all that is left up to the limit" in summary("20")
    anna.saved(inputs(anna.review("20", lego="20")))
    text = summary("20")
    assert "The parent adds nothing: the rule has ended." in text
    assert "for every 1 Kč" not in text
    rule = anna.add_rule(anna.lego, expires_date=TODAY)
    # No page can bring a rule into this state, but an import could.
    anna.deposit(anna.lego, 100)
    MatchingRule.objects.filter(matching_id=rule).update(total_budget_halers=100)
    assert "The parent adds nothing: the limit has already been reached." in summary("20")
    MatchingRule.objects.filter(matching_id=rule).update(total_budget_halers=None)
    anna.later(end_of_day(TODAY, "Europe/Prague"))
    text = summary("20")
    assert "The parent adds nothing: the last day of the rule has passed." in text
    assert "for every 1 Kč" not in text


def test_section_5_5_summary_in_czech(anna: Anna, czech: None):
    anna.add_rule(anna.lego, budget_halers=12_000)
    page = anna.review("1 000,50", lego="200")
    text = words(page)
    assert "Celý vklad 1 000,50 Kč" in text
    assert "Automatický zbytek do výchozí obálky: 800,50 Kč" in text
    assert "Rodič přidá 1 Kč za každou 1 Kč dítěte" in text
    assert "Rodič přidá 120 Kč." in text
    assert "Vklad je uložený. Rodič přidal 120 Kč." in anna.saved(inputs(page))


# Changes between the summary and the confirmation


def test_dat_011_budget_used_by_the_other_parent(anna: Anna):
    anna.add_rule(anna.lego, budget_halers=25_000)
    first = inputs(anna.review("200", lego="200"))
    anna.deposit(anna.lego, 10_000)
    page = anna.send(first)
    text = words(page)
    assert (
        "What the parent adds has changed in the meantime. "
        "Envelope Lego: before 200 Kč, now 150 Kč. "
        "Nothing was saved. Check the summary and confirm it again." in text
    )
    assert "Balance: 200 Kč → 550 Kč" in text
    assert balance(anna.lego) == 20_000
    again = inputs(page)
    assert again["token"] != first["token"]
    assert "The parent added 150 Kč." in anna.saved(again)
    assert balance(anna.lego) == 55_000


def test_dat_011_only_the_changed_bonus_is_listed(anna: Anna):
    anna.add_rule(anna.lego, budget_halers=25_000)
    anna.add_rule(anna.bike)
    fields = inputs(anna.review("300", lego="200", bike="100"))
    anna.deposit(anna.lego, 10_000)
    text = words(anna.send(fields))
    assert "Envelope Lego: before 200 Kč, now 150 Kč. Nothing was saved." in text
    assert "Envelope Bike: before" not in text


def test_dat_011_rule_expired_during_the_confirmation(anna: Anna):
    anna.add_rule(anna.lego, expires_date=TODAY)
    fields = inputs(anna.review("200", lego="200"))
    anna.later(end_of_day(TODAY, "Europe/Prague"))
    page = anna.send(fields)
    text = words(page)
    assert "Envelope Lego: before 200 Kč, now 0 Kč. Nothing was saved." in text
    assert "The parent adds nothing: the last day of the rule has passed." in text
    assert balance(anna.lego) == 0
    text = anna.saved(inputs(page))
    assert "Deposit saved." in text
    assert "The parent added" not in text
    assert balance(anna.lego) == 20_000


def test_dat_011_interest_during_the_confirmation_needs_no_new_one(anna: Anna):
    anna.bank.bonus(anna.savings, 100_000)
    fields = inputs(anna.review("10"))
    anna.later(NEXT_CYCLE)
    anna.saved(fields)
    assert balance(anna.savings) == 102_000


def test_dat_011_renamed_envelope_needs_no_new_confirmation(anna: Anna):
    """The name changes the order of the envelopes on the page."""
    fields = inputs(anna.review("30", lego="10", bike="20"))
    Envelope.objects.filter(id=anna.bike).update(name="Zebra")
    anna.saved(fields)
    assert anna.balances() == (0, 1_000, 2_000)


def test_tim_002_summary_counts_interest_that_is_due(anna: Anna):
    anna.bank.bonus(anna.savings, 100_000)
    anna.later(NEXT_CYCLE)
    assert "Balance: 1,010 Kč → 1,020 Kč" in words(anna.review("10"))


def test_tim_018_double_click_posts_once(anna: Anna):
    # The first one uses up the budget, so the second would now be another deposit.
    anna.add_rule(anna.lego, budget_halers=1_000)
    fields = inputs(anna.review("10", lego="10"))
    before = Operation.objects.count()
    for _ in range(2):
        assert "Deposit saved. The parent added 10 Kč." in anna.saved(fields)
    assert Operation.objects.count() == before + 1
    assert balance(anna.lego) == 2_000


def test_dat_015_limit(anna: Anna):
    """Refused before the summary, at the envelope that would have too much."""
    anna.bank.bonus(anna.lego, MAX_MONEY_HALERS - 1_999)
    anna.add_rule(anna.lego)
    # Only together with the bonus.
    page = anna.review("10", lego="10")
    assert "it would exceed the limit 99,999,999.99 Kč" in words(page)
    assert f'id="id_part_{anna.lego}_error"' in page
    assert 'value="review"' in page
    assert "Lego +9.99 Kč The parent adds 9.99 Kč." in words(anna.review("9,99", lego="9,99"))
    assert "The amount must be from 0.01 Kč to" in words(anna.review("100000000"))


def test_opr_024_archived_envelope_is_not_offered(anna: Anna):
    fields = inputs(anna.review("30", lego="10", bike="20"))
    unused = inputs(anna.review("30", bike="20"))
    anna.archive(anna.lego)
    assert f"part_{anna.lego}" not in inputs(main(anna.browser.get(anna.url)))

    # Its part must not go silently into another envelope.
    page = anna.send(fields)
    assert "This envelope is archived, so it can only be viewed. Nothing was saved." in page
    assert f'id="id_part_{anna.lego}_error"' in page
    assert "Lego (archived)" in page
    assert inputs(page)[f"part_{anna.lego}"] == "10"
    assert anna.balances() == (0, 0, 0)
    # A new summary without it, and a confirmation in which it was empty.
    assert "Savings +10 Kč" in words(anna.send({**inputs(page), f"part_{anna.lego}": ""}, "review"))
    anna.saved(unused)
    assert anna.balances() == (1_000, 0, 2_000)


def test_opr_029_new_envelope_during_the_confirmation(anna: Anna):
    fields = inputs(anna.review("10"))
    anna.add_envelope("Train")
    anna.saved(fields)
    assert balance(anna.savings) == 1_000


# Requests and typed values


def test_opr_029_values_that_no_page_sends_are_refused(anna: Anna, bank: Bank):
    fields = inputs(anna.review("10", lego="5"))
    without_seen = {name: value for name, value in fields.items() if name != "seen_lines"}
    for bad in (
        without_seen,
        {**fields, "seen_lines": "x"},
        {**fields, "seen_lines": f"{anna.lego}:5:0:0:0"},
        {**fields, "seen_lines": f"{anna.lego}:5:0:many"},
        {**fields, f"part_{bank.savings}": "1"},
        {**fields, "part_x": "1"},
    ):
        assert anna.answer(bad).status_code == 400
    assert anna.balances() == (0, 0, 0)


def test_section_6_4_typed_values_survive_unlocking(anna: Anna):
    anna.url += f"?envelope={anna.lego}"
    anna.browser.post("/lock")
    refused: Any = anna.answer(anna.typed("30", "Od babičky", lego="10", bike="sto"), "review")
    assert refused.status_code == 303
    # Meanwhile the other parent archives an envelope for which an amount was typed.
    anna.archive(anna.bike)
    target: Any = anna.browser.post(refused["Location"], {"password": PASSWORD})
    assert target["Location"] == anna.url
    page = main(anna.browser.get(anna.url))
    assert ENTRIES_KEPT in page
    fields = inputs(page)
    assert (fields["total"], fields["note"]) == ("30", "Od babičky")
    assert (fields[f"part_{anna.lego}"], fields[f"part_{anna.bike}"]) == ("10", "sto")
