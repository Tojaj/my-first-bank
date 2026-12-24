"""The setup of a new bank (issue #155), and what the pages say about a rate."""

import re
from datetime import time
from typing import Any

import pytest
from django.test import Client

from domain.clock import FakeClock
from domain.interest import RatePeriod
from mfb import services
from persistence.models import AppState, BankConfiguration, Profile
from tests.e2e.conftest import PASSWORD, SignIn
from tests.e2e.test_accounts import new_account
from tests.e2e.test_bank_pages import main, words
from tests.e2e.test_changes import ENTRIES_KEPT, inputs, post, unlock
from tests.integration.test_settlement import MINUTE, WEEK, Bank
from web.rates import annual_percent, rate_warnings, year_text

pytestmark = pytest.mark.django_db

URL = "/bank/setup"
WEEKLY = f"{URL}?period=week"
# Sunday 18:00 in Prague, two minutes after the start of the clock.
FIRST = 1_783_872_000_000
FULL_WEEK = (
    "The first interest after this change will be at the full weekly amount even for a shorter "
    "period."
)


@pytest.fixture
def new_parent(client: Client, server: None, sign_in: SignIn, settings: Any) -> Client:
    """The browser of a parent whose bank is not set up yet."""
    settings.DETECTED_ZONE = "Europe/Prague"
    sign_in()
    return client


def entries(**changed: str) -> dict[str, str]:
    return {
        "period": "week",
        "rate": "0,2",
        "day": "7",
        "time": "18:00",
        "zone": "Europe/Prague",
        **changed,
    }


def reviewed(browser: Client, **changed: str) -> dict[str, str]:
    """The hidden fields of the summary."""
    fields = inputs(main(post(browser, WEEKLY, entries(**changed), "review")))
    assert "seen_first_cycle" in fields
    return fields


def selected(page: str, name: str) -> str:
    [options] = re.findall(rf'<select name="{name}".*?</select>', page, re.S)
    [value] = re.findall(r'<option value="([^"]*)" selected>', options)
    return value


# From the first account to the first child


def test_spr_030_from_first_account_to_first_child(
    client: Client, server: None, clock: FakeClock, settings: Any
):
    settings.SETUP_CODE = ""
    settings.DETECTED_ZONE = "Europe/Prague"
    response = client.post("/setup", new_account("eva", "Eva Nová"))
    assert response["Location"] == URL

    page = main(client.get(URL))
    assert '<form action="/bank/setup">' in page
    assert re.findall(r'name="period" value="(\w+)"( checked)?', page) == [
        ("week", " checked"),
        ("month", ""),
        ("year", ""),
    ]
    assert "cannot be changed later" in page
    assert "every week" in page
    assert 'href="/import"' in page

    page = main(client.get(WEEKLY))
    assert "Interest in % per week" in page
    fields = inputs(page)
    assert (fields["period"], fields["rate"], fields["time"]) == ("week", "0.20", "18:00")
    assert selected(page, "day") == "7"
    assert selected(page, "zone") == "Europe/Prague"

    fields |= {"day": "7", "zone": "Europe/Prague"}
    page = main(post(client, WEEKLY, fields, "review"))
    text = words(page)
    assert "Interest 0.2 % per week" in text
    assert "Day of the interest Sunday" in text
    assert "Time of the interest 18:00" in text
    assert "First interest July 12, 2026, 6 p.m." in text
    assert "The bank will run on the time of Europe/Prague." in text
    assert "With this rate 1,000 Kč becomes 1,109.48 Kč in one year. You add 109.48 Kč." in text
    assert FULL_WEEK in text
    assert "Attention" not in text

    response = post(client, WEEKLY, inputs(page), "confirm")
    assert response["Location"] == "/children/new"
    assert "The bank is set up." in main(client.get("/children/new"))
    stored = BankConfiguration.objects.get()
    assert (stored.bank_zone_id, stored.rate_period, stored.global_rate_units) == (
        "Europe/Prague",
        "week",
        20,
    )
    assert (stored.schedule_day, stored.schedule_local_time) == (7, time(18, 0))
    assert stored.next_cycle_scheduled_for == FIRST
    assert stored.activated_at == clock.now_utc_ms()
    assert client.get(URL)["Location"] == "/"
    assert client.get(WEEKLY)["Location"] == "/"


def test_spr_030_home_page_leads_to_the_setup(new_parent: Client):
    assert f'href="{URL}"' in main(new_parent.get("/"))
    new_parent.post("/lock")
    assert f'href="{URL}"' not in main(new_parent.get("/"))
    assert new_parent.get(URL)["Location"] == f"/unlock?next={URL}"


def test_spr_030_unknown_period_asks_again(new_parent: Client):
    assert 'name="period" value="week"' in main(new_parent.get(f"{URL}?period=day"))
    assert post(new_parent, URL, entries(period="day"), "review").status_code == 400
    without = {name: value for name, value in entries().items() if name != "period"}
    assert post(new_parent, URL, without, "review").status_code == 400


# Rate


@pytest.mark.parametrize(("period", "prefilled"), [("week", "0.20"), ("month", ""), ("year", "")])
def test_spr_030_rate_is_prefilled_only_for_the_week(
    new_parent: Client, period: str, prefilled: str
):
    url = f"{URL}?period={period}"
    page = main(new_parent.get(url))
    assert f"Interest in % per {period}" in page
    assert inputs(page)["rate"] == prefilled
    page = main(post(new_parent, url, entries(period=period, rate=""), "review"))
    assert "This field is empty. Nothing was saved." in page
    assert inputs(page)["rate"] == ""


def test_tim_022_range_depends_on_the_period(new_parent: Client):
    page = main(post(new_parent, WEEKLY, entries(rate="100,01"), "review"))
    assert "The rate must be from 0 % to 100 %." in words(page)
    assert 'id="id_rate_error"' in page
    url = f"{URL}?period=year"
    page = main(post(new_parent, url, entries(period="year", rate="100,01"), "review"))
    assert "Interest 100.01 % per year" in words(page)
    post(new_parent, url, inputs(page), "confirm")
    stored = BankConfiguration.objects.get()
    assert (stored.rate_period, stored.global_rate_units) == ("year", 10_001)


def test_tim_022_table_of_the_periods(new_parent: Client):
    page = main(new_parent.get(URL))
    assert "What 1,000 Kč becomes after one year, without further deposits" in words(page)
    rows = [words(row) for row in re.findall(r"<tr>.*?</tr>", page, re.S)]
    assert rows == [
        "Rate per week per month per year",
        "0.2 % 1,109.48 Kč 1,024.28 Kč 1,002 Kč",
        "1 % 1,677.68 Kč 1,127.34 Kč 1,010.04 Kč",
        "2 % 2,800.32 Kč 1,270.54 Kč 1,020.19 Kč",
        "5 % 12,642.76 Kč 1,815.86 Kč 1,051.24 Kč",
    ]
    assert "The interest is money that you will pay to the child." in page


def test_tim_022_what_the_rate_costs_in_a_year():
    assert words(year_text(20, RatePeriod.WEEK)) == (
        "With this rate 1,000 Kč becomes 1,109.48 Kč in one year. You add 109.48 Kč."
    )
    assert words(year_text(0, RatePeriod.YEAR)) == (
        "With this rate 1,000 Kč becomes 1,000 Kč in one year. You add 0 Kč."
    )
    assert words(year_text(10_000, RatePeriod.WEEK)) == (
        "With this rate 1,000 Kč becomes more than 99,999,999.99 Kč within one year, which is "
        "more than the app can count."
    )


def test_tim_022_sentence_beside_the_rate(new_parent: Client):
    page = main(new_parent.get(WEEKLY))
    [help_text] = re.findall(r'<p class="help" id="id_rate_helptext"[^>]*>(.*?)</p>', page)
    assert "becomes 1,109.48\u00a0Kč in one year" in help_text
    assert 'hx-get="/rate-in-a-year?period=week"' in page
    assert 'hx-target="#id_rate_helptext"' in page

    answer: Any = new_parent.get("/rate-in-a-year?period=month&rate=1")
    assert "becomes 1,127.34\u00a0Kč in one year" in answer.text
    empty = "Write the rate to see what 1,000\u00a0Kč becomes in one year."
    page = main(new_parent.get(f"{URL}?period=month"))
    assert empty in page
    assert 'hx-get="/rate-in-a-year?period=month"' in page
    for query in ("", "?period=month", "?period=day&rate=1", "?period=week&rate=101"):
        answer = new_parent.get(f"/rate-in-a-year{query}")
        assert (answer.status_code, answer.text) == (200, empty)

    # After a refusal it belongs to what was typed.
    page = main(post(new_parent, WEEKLY, entries(rate="1", time="7:00"), "review"))
    assert "becomes 1,677.68\u00a0Kč in one year" in page


def test_tim_022_warning_text(new_parent: Client, czech: None):
    assert rate_warnings(20, RatePeriod.WEEK) == []
    # 1 % per week is still usual; its yield is the example inside the sentence.
    assert rate_warnings(100, RatePeriod.WEEK) == []
    assert annual_percent(100, RatePeriod.WEEK) == "68\u00a0%"
    assert annual_percent(10_000, RatePeriod.WEEK).startswith("450\u00a0000\u00a0000")
    [text] = rate_warnings(1_000, RatePeriod.WEEK)
    assert words(text) == (
        "Pozor: 10 % týdně ≈ 14 000 % ročně (1 % týdně ≈ 68 % ročně; banky dávají ~2 % ročně)."
    )
    [text] = rate_warnings(200, RatePeriod.YEAR)
    assert words(text).startswith("Pozor: 2 % ročně ≈ 2,0 % ročně (")
    [late] = rate_warnings(100, RatePeriod.WEEK, is_late=True)
    assert late == "Zvýšení se po doúčtování použije v plné výši i na kratší období."

    page = main(post(new_parent, WEEKLY, entries(rate="10"), "review"))
    assert "Pozor: 10 % týdně" in words(page)
    assert "První úrok po této změně bude v plné týdenní výši i za kratší období." in page
    post(new_parent, WEEKLY, inputs(page), "confirm")
    assert BankConfiguration.objects.get().global_rate_units == 1_000


# Schedule and zone


def test_tim_026_every_day_and_time(new_parent: Client):
    for typed in ("24:00", "7:00", "18:00:00", "18 : 00", ""):
        page = main(post(new_parent, WEEKLY, entries(time=typed), "review"))
        assert "Nothing was saved." in page, typed
        assert 'id="id_time_error"' in page, typed
    assert post(new_parent, WEEKLY, entries(day="8"), "review").status_code == 200
    fields = reviewed(new_parent, day="3", time=" 23:59 ")
    assert (fields["day"], fields["time"]) == ("3", "23:59")
    post(new_parent, WEEKLY, fields, "confirm")
    stored = BankConfiguration.objects.get()
    assert (stored.schedule_day, stored.schedule_local_time) == (3, time(23, 59))


def test_tim_001_every_zone_can_be_chosen(new_parent: Client):
    page = main(new_parent.get(WEEKLY))
    [options] = re.findall(r'<select name="zone".*?</select>', page, re.S)
    zones = re.findall(r'<option value="([^"]*)"', options)
    assert zones == sorted(zones)
    assert {"Europe/Prague", "America/New_York", "Etc/UTC"} <= set(zones)
    assert "UTC" not in zones
    for unknown in ("Mars/Base", "UTC", ""):
        page = main(post(new_parent, WEEKLY, entries(zone=unknown), "review"))
        assert 'id="id_zone_error"' in page
        assert "Nothing was saved." in page
    # New York is six hours behind Prague.
    page = main(post(new_parent, WEEKLY, entries(zone="America/New_York"), "review"))
    assert "The bank will run on the time of America/New_York." in page
    assert inputs(page)["seen_first_cycle"] == str(FIRST + 6 * 60 * MINUTE)


def test_tim_001_detected_utc_asks_for_a_check(new_parent: Client, settings: Any):
    question = "Check the time zone"
    assert question not in main(new_parent.get(WEEKLY))
    settings.DETECTED_ZONE = "Etc/UTC"
    page = main(new_parent.get(WEEKLY))
    assert question in page
    assert selected(page, "zone") == "Etc/UTC"


# Nothing before the confirmation


def test_spr_030_nothing_is_stored_before_the_confirmation(new_parent: Client):
    fields = reviewed(new_parent, rate="3", day="2")
    page = main(post(new_parent, WEEKLY, fields, "edit"))
    assert inputs(page)["rate"] == "3"
    assert selected(page, "day") == "2"
    assert not BankConfiguration.objects.exists()
    # A new attempt starts with the presets.
    page = main(new_parent.get(WEEKLY))
    assert inputs(page)["rate"] == "0.20"
    assert selected(page, "day") == "7"


def test_spr_030_kept_rate_returns_only_with_its_period(new_parent: Client):
    monthly = f"{URL}?period=month"
    for next_url, kept in ((monthly, True), (WEEKLY, False)):
        new_parent.post("/lock")
        refused = post(new_parent, monthly, entries(period="month", rate="7"), "review")
        assert refused["Location"] == f"/unlock?next={URL}%3Fperiod%3Dmonth"
        assert ENTRIES_KEPT in main(new_parent.get(refused["Location"]))
        assert unlock(new_parent, refused["Location"])["Location"] == monthly
        page = main(new_parent.get(next_url))
        assert (ENTRIES_KEPT in page) is kept
        assert (inputs(page)["rate"] == "7") is kept


def test_spr_030_second_activation_is_refused(new_parent: Client, sign_in: SignIn):
    other = Client()
    sign_in(browser=other)
    late = reviewed(other, rate="5")
    first = reviewed(new_parent)
    for _ in range(2):
        # Sent twice, it gives the same answer.
        response = post(new_parent, WEEKLY, first, "confirm")
        assert response["Location"] == "/children/new"
    for action in ("confirm", "review"):
        page = main(post(other, WEEKLY, late, action))
        assert "The bank is already set up. Nothing was saved." in page
    assert BankConfiguration.objects.get().global_rate_units == 20


def test_tim_007_first_instant_passed_during_the_setup(new_parent: Client, clock: FakeClock):
    fields = reviewed(new_parent)
    assert fields["seen_first_cycle"] == str(FIRST)
    clock.set(FIRST)
    page = main(post(new_parent, WEEKLY, fields, "confirm"))
    text = words(page)
    assert "The first interest will be later than shown: July 19, 2026, 6 p.m." in text
    assert "First interest July 19, 2026, 6 p.m." in text
    assert not BankConfiguration.objects.exists()
    post(new_parent, WEEKLY, inputs(page), "confirm")
    assert BankConfiguration.objects.get().next_cycle_scheduled_for == FIRST + WEEK


def test_dat_014_setup_of_a_bank_that_is_not_ready(new_parent: Client):
    AppState.objects.update(is_ready=False)
    page = main(post(new_parent, WEEKLY, entries(), "review"))
    assert "Nothing was saved, because the data of the bank have not been verified." in page


def test_spr_030_setup_of_an_existing_bank(parent: Client, bank: Bank):
    before = Profile.objects.count()
    assert parent.get(URL)["Location"] == "/"
    page = main(post(parent, WEEKLY, entries(), "review"))
    assert "The bank is already set up." in page
    assert Profile.objects.count() == before
    assert services.overview.settings() is not None
    assert PASSWORD not in page
