"""The pages with the children and their envelopes (issue #151)."""

import html
import re
from typing import Any

import pytest
from django.db import OperationalError
from django.test import Client

from domain.clock import FakeClock
from domain.errors import BankNotReady, LedgerInconsistent
from mfb import services
from persistence.models import BankConfiguration, Envelope, MatchingRule, Operation, Profile
from tests.e2e.conftest import SignIn
from tests.integration.test_settlement import MINUTE, SUNDAY, WEEK, Bank

pytestmark = pytest.mark.django_db

UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"


def main(response: Any) -> str:
    """The HTML of the page without its header, which has buttons of its own."""
    assert response.status_code == 200
    [found] = re.findall(r"<main>.*</main>", response.text, re.S)
    return found


def words(page: str) -> str:
    """The text that a person reads, with single ordinary spaces."""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", page)).split())


def child_url(name: str) -> str:
    return f"/children/{Profile.objects.get(name=name).id}"


def envelope_url(name: str) -> str:
    return f"/envelopes/{Envelope.objects.get(name=name).id}"


def set_goal(name: str, halers: int) -> None:
    Envelope.objects.filter(name=name).update(target_amount_halers=halers)


# Home page


def test_section_7_1_home_page(parent: Client):
    page = main(parent.get("/"))
    active, archive = page.split("<h2>Archive</h2>")
    assert f'<a href="{child_url("Eva")}">Eva</a>' in active
    assert "Total balance: 934.12 Kč" in words(active)
    assert "Jan" not in active
    assert f'<a href="{child_url("Jan")}">Jan</a>' in archive
    assert "Interest for the whole bank: 1 % per week" in words(page)
    assert 'href="/settings"' in page


def test_section_7_8_no_children(
    server: None, activated_bank: FakeClock, client: Client, sign_in: SignIn
):
    sign_in()
    page = main(client.get("/"))
    assert "Create the first child" in page
    assert "Archive" not in page
    assert 'role="alert"' not in page


def test_section_7_8_only_archived_children(parent: Client):
    Profile.objects.update(archived=True)
    page = main(parent.get("/"))
    assert "Create the first child" not in page
    assert "All children are archived." in page


def test_spr_030_home_page_before_activation(client: Client, server: None, sign_in: SignIn):
    sign_in()
    page = main(client.get("/"))
    assert "The bank is not set up yet." in page
    assert 'href="/import"' in page
    assert "Create the first child" not in page
    client.post("/lock")
    page = main(client.get("/"))
    assert "The bank is not set up yet." in page
    assert 'href="/import"' not in page


# Child


def test_fr_7_2_child_page(parent: Client):
    set_goal("Kolo", 4_000)
    page = main(parent.get(child_url("Eva")))
    assert "<h1>Eva</h1>" in page
    text = words(page)
    assert "Total balance: 934.12 Kč" in text
    for metric in (
        "Own deposits 10.91 Kč",
        "Bonuses 1,005 Kč",
        "Interest earned 18.19 Kč",
        "Withdrawals 100.01 Kč",
        "Unclassified corrections (total) +0.03 Kč",
    ):
        assert metric in text
    active, archive = page.split("<h2>Archived envelopes</h2>")
    for name in ("Hrad", "Kolo"):
        assert f'<a href="{envelope_url(name)}">{name}</a>' in active
    assert "Staré" not in active
    assert f'<a href="{envelope_url("Staré")}">Staré</a>' in archive

    _, castle, bike = re.findall(r'<section class="card">.*?</section>', active, re.S)
    assert "Balance: 13.18 Kč" in words(castle)
    assert "Interest: 1 % per week (same as the whole bank)" in words(castle)
    assert "Parent adds 1 Kč for every 1 Kč of the child" in words(castle)
    assert "Goal" not in castle
    assert "Balance: 10 Kč" in words(bike)
    assert "Interest: 0 % per week (only this envelope)" in words(bike)
    assert "Parent adds" not in bike
    assert "Goal: 10 Kč / 40 Kč (25 %)" in words(bike)
    assert re.search(r'<progress max="100" value="25"', bike)


def test_section_7_1_envelope_page(parent: Client):
    Envelope.objects.filter(name="Hrad").update(description="Velký hrad", custom_rate_units=125)
    page = main(parent.get(envelope_url("Hrad")))
    assert "<h1>Hrad</h1>" in page
    assert f'href="{child_url("Eva")}"' in page
    text = words(page)
    for value in (
        "Velký hrad",
        "Balance: 13.18 Kč. Of that, interest: 0.25 Kč.",
        "Interest: 1.25 % per week (only this envelope)",
        "Own deposits 7.90 Kč",
        "Bonuses 5 Kč",
        "Interest earned 0.25 Kč",
        "Withdrawals 0 Kč",
        "Internal transfers 0 Kč",
        "Unclassified corrections (total) +0.03 Kč",
        "Parent adds 1 Kč for every 1 Kč of the child",
        "Smallest deposit 0.05 Kč",
        "Last day July 11, 2027",
        "Parent can still add no limit",
    ):
        assert value in text
    assert "time zone" not in text


def test_section_7_1_signs_of_transfers(parent: Client, bank: Bank):
    assert "Internal transfers +7 Kč" in words(main(parent.get(envelope_url("Kolo"))))
    page = main(parent.get(f"/envelopes/{bank.savings}"))
    assert "Internal transfers -7 Kč" in words(page)
    assert "The parent adds nothing to deposits now." in words(page)


def test_opr_011_other_terms_of_the_matching(parent: Client):
    MatchingRule.objects.filter(termination_reason=None).update(
        coefficient_hundredths=50,
        min_deposit_halers=0,
        total_budget_halers=20_000,
        expires_date=None,
        expires_at_utc_ms=None,
    )
    text = words(main(parent.get(envelope_url("Hrad"))))
    assert "Parent adds 0.50 Kč for every 1 Kč of the child" in text
    assert "Smallest deposit any" in text
    assert "Last day no end" in text
    assert "Parent can still add 200 Kč" in text


def test_opr_013_exact_end_after_a_change_of_the_zone(parent: Client):
    BankConfiguration.objects.update(bank_zone_id="America/New_York")
    text = words(main(parent.get(envelope_url("Hrad"))))
    # The start of 12 July in Prague.
    assert "Last day July 11, 2027" in text
    assert "it ends on July 11, 2027, 6 p.m." in text


@pytest.mark.parametrize(
    ("period", "english", "in_czech"),
    [("month", "1 % per month", "1 % měsíčně"), ("year", "1 % per year", "1 % ročně")],
)
def test_tim_022_rate_has_the_period_of_the_bank(
    parent: Client, settings: Any, period: str, english: str, in_czech: str
):
    BankConfiguration.objects.update(rate_period=period)
    for language, text in (("en", english), ("cs", in_czech)):
        settings.LANGUAGE_CODE = language
        for url in ("/", child_url("Eva"), envelope_url("Hrad")):
            assert text in words(main(parent.get(url)))


def test_section_7_8_no_goal(parent: Client):
    Envelope.objects.update(target_amount_halers=None)
    for url in (child_url("Eva"), envelope_url("Hrad")):
        page = main(parent.get(url))
        assert "<progress" not in page
        assert "Goal" not in page
        assert 'role="alert"' not in page


@pytest.mark.parametrize(
    ("goal", "percent", "bar", "reached"),
    [
        (1_318, 100, 100, True),
        (1_000, 131, 100, True),
        (1_319, 99, 99, False),
        (9_999_999_999, 0, 0, False),
    ],
)
def test_opr_023_goal_reached(parent: Client, goal: int, percent: int, bar: int, reached: bool):
    set_goal("Hrad", goal)
    for url in (child_url("Eva"), envelope_url("Hrad")):
        page = main(parent.get(url))
        assert f"({percent} %)" in words(page)
        assert f'<progress max="100" value="{bar}"' in page
        assert ("The goal is reached." in page) == reached


def test_opr_023_almost_reached_goal_is_not_100_percent(parent: Client, bank: Bank):
    # 910.94 Kč of 911.03 Kč is 99.99 %.
    Envelope.objects.filter(id=bank.savings).update(target_amount_halers=91_103)
    page = words(main(parent.get(f"/envelopes/{bank.savings}")))
    assert "(99 %)" in page
    assert "reached" not in page


def test_fr_2_9_archived_ones_open_for_reading(parent: Client):
    page = main(parent.get(envelope_url("Staré")))
    assert "This envelope is archived." in page
    assert "Own deposits 0.01 Kč" in words(page)
    assert "adds nothing" not in page
    page = main(parent.get(child_url("Jan")))
    assert "This child is archived." in page
    # An envelope that is not archived itself, of an archived child.
    [envelope] = re.findall(r'"(/envelopes/[^"]+)"', page)
    assert "This child is archived." in main(parent.get(envelope))
    for url in (child_url("Eva"), envelope_url("Hrad")):
        assert "is archived" not in main(parent.get(url))


def test_section_6_5_child_view_shows_everything_and_no_buttons(parent: Client):
    pages = {
        "/": ["Eva", "Jan"],
        child_url("Eva"): ["Hrad", "Kolo", "Staré"],
        child_url("Jan"): ["Total balance"],
        envelope_url("Hrad"): ["Own deposits"],
        envelope_url("Staré"): ["Own deposits"],
    }
    parent.post("/lock")
    for url, texts in pages.items():
        page = main(parent.get(url))
        assert all(text in page for text in texts), url
        # The filter of the history changes nothing.
        page = re.sub(r'<form class="filter" [^>]*>.*?</form>', "", page, flags=re.S)
        assert not re.findall(r"<button|<form|<input|disabled", page), url


@pytest.mark.parametrize("kind", ["children", "envelopes"])
def test_section_7_8_unknown_id(parent: Client, bank: Bank, kind: str):
    # The ID of the other kind is unknown too.
    other = {"children": bank.savings, "envelopes": bank.eva.profile_id}[kind]
    for unknown in (UNKNOWN_ID, other, "1"):
        response = parent.get(f"/{kind}/{unknown}")
        assert response.status_code == 404
        assert "This page does not exist." in response.content.decode()


def test_loc_008_names_are_escaped(parent: Client):
    Profile.objects.filter(name="Eva").update(name="<b>Eva</b>")
    Envelope.objects.filter(name="Hrad").update(
        name="<i>Hrad</i>",
        description="<u>x</u> javascript:alert(1) https://lego.example/?a=1&b=2.",
    )
    envelope = parent.get(envelope_url("<i>Hrad</i>")).content.decode()
    for page in (
        parent.get("/").content.decode(),
        parent.get(child_url("<b>Eva</b>")).content.decode(),
        envelope,
    ):
        assert "&lt;b&gt;Eva&lt;/b&gt;" in page
        assert not re.findall(r"<[biu]>", page)
    assert 'href="javascript' not in envelope
    assert (
        '<a href="https://lego.example/?a=1&amp;b=2" rel="noopener noreferrer">'
        "https://lego.example/?a=1&amp;b=2</a>." in envelope
    )


def test_loc_003_pages_in_czech(parent: Client, czech: None):
    set_goal("Hrad", 1_000)
    home = words(main(parent.get("/")))
    assert "Úrok pro celou banku: 1 % týdně" in home
    child = words(main(parent.get(child_url("Eva"))))
    assert "Archivované obálky" in child
    assert "(jako celá banka)" in child
    assert "(jen tato obálka)" in child
    envelope = words(main(parent.get(envelope_url("Hrad"))))
    assert "Zůstatek: 13,18 Kč. Z toho úroky: 0,25 Kč." in envelope
    assert "Rodič přidá 1 Kč za každou 1 Kč dítěte" in envelope
    assert "Nezařazené korekce (součet) +0,03 Kč" in envelope
    assert "Poslední den 11. července 2027" in envelope


# Interest that is due when a page is opened


def bank_urls() -> list[str]:
    kolo = envelope_url("Kolo")
    return ["/", child_url("Eva"), kolo, "/simulator", f"{kolo}/simulator"]


def test_tim_002_opening_settles_due_interest(parent: Client, bank: Bank):
    Envelope.objects.filter(name="Kolo").update(custom_rate_units=100)
    before = Operation.objects.count()
    bank.clock.set(SUNDAY + 2 * WEEK - 1)
    assert "Balance: 10 Kč" in words(main(parent.get(envelope_url("Kolo"))))
    assert Operation.objects.count() == before
    bank.clock.set(SUNDAY + 2 * WEEK)
    for _ in range(2):
        assert "Balance: 10.10 Kč" in words(main(parent.get(envelope_url("Kolo"))))
        assert Operation.objects.count() == before + 1


@pytest.mark.parametrize("index", range(5))
def test_tim_002_every_bank_page_settles(parent: Client, bank: Bank, index: int):
    before = Operation.objects.count()
    bank.clock.set(SUNDAY + 2 * WEEK)
    assert parent.get(bank_urls()[index]).status_code == 200
    assert Operation.objects.count() == before + 1


def test_tim_002_nothing_due_takes_no_lock(parent: Client, monkeypatch: pytest.MonkeyPatch):
    # Counted, because the page would hide an error raised here.
    calls: list[None] = []
    monkeypatch.setattr(services.gateway, "settle_due_cycles", lambda: calls.append(None))
    for url in bank_urls():
        assert parent.get(url).status_code == 200
    assert not calls


@pytest.mark.parametrize(
    ("error", "logged"),
    [
        (OperationalError("database is locked"), True),
        (LedgerInconsistent(cycle_id="1"), True),
        (BankNotReady(), False),
    ],
)
def test_tim_002_page_opens_when_settling_fails(
    parent: Client,
    bank: Bank,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    logged: bool,
):
    def fail() -> None:
        raise error

    monkeypatch.setattr(services.gateway, "settle_due_cycles", fail)
    bank.clock.set(SUNDAY + 2 * WEEK + MINUTE)
    caplog.clear()
    for url in bank_urls():
        assert "Kč" in main(parent.get(url))
    expected = ["web.decorators"] * (len(bank_urls()) * logged)
    assert [record.name for record in caplog.records] == expected
