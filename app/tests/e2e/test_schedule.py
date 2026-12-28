"""The change of the day, time and zone of the interest (issue #159)."""

import re
from datetime import time
from typing import Any

import pytest
from django.test import Client

from domain.clock import FakeClock
from mfb import services
from persistence.models import BankConfiguration, CompletedCycle, Item, Operation
from tests.e2e.conftest import PASSWORD, SignIn
from tests.e2e.test_bank_pages import envelope_url, main, words
from tests.e2e.test_changes import inputs, post
from tests.integration.test_settlement import DAY, SUNDAY, WEEK, Bank

pytestmark = pytest.mark.django_db

URL = "/settings/schedule"
HOUR = DAY // 24
# The filled bank has completed the cycle of July 19 and plans the one of July 26, both a Sunday.
LAST = SUNDAY + WEEK
WEDNESDAY = LAST + 3 * DAY
FULL_WEEK = (
    "The first interest after this change will be at the full weekly amount even for a shorter "
    "period."
)
SHORTER = "This is shorter than a week."
LONGER = "This is longer than a week."


def stored() -> BankConfiguration:
    return BankConfiguration.objects.get()


def entries(**changed: str) -> dict[str, str]:
    return {"day": "3", "time": "18:00", "zone": "Europe/Prague", **changed}


def reviewed(browser: Client, **changed: str) -> tuple[str, dict[str, str]]:
    """The summary as text and its hidden fields."""
    page = main(post(browser, URL, entries(**changed), "review"))
    fields = inputs(page)
    assert "seen_next_cycle" in fields
    return words(page), fields


def confirmed(browser: Client, fields: dict[str, str]) -> Any:
    return post(browser, URL, fields, "confirm")


def unlocked(browser: Client) -> Client:
    """The password again, after the clock has moved."""
    browser.post("/unlock", {"password": PASSWORD})
    return browser


def selected(page: str, name: str) -> str:
    [options] = re.findall(rf'<select name="{name}".*?</select>', page, re.S)
    [value] = re.findall(r'<option value="([^"]*)" selected>', options)
    return value


def test_tim_009_form_starts_with_the_current_values(parent: Client, bank: Bank):
    page = main(parent.get(URL))
    assert selected(page, "day") == "7"
    assert selected(page, "zone") == "Europe/Prague"
    assert inputs(page)["time"] == "18:00"


def test_tim_009_summary_sunday_to_wednesday(parent: Client, bank: Bank):
    text, fields = reviewed(parent)
    assert "Sunday 18:00 Europe/Prague → Wednesday 18:00 Europe/Prague" in text
    assert "Next interest before the change 26 July 2026, 18:00 Europe/Prague" in text
    assert "Next interest after the change 22 July 2026, 18:00 Europe/Prague" in text
    assert "From the last interest to the next one: 3 days." in text
    assert SHORTER in text
    assert LONGER not in text
    assert FULL_WEEK in text
    assert stored().schedule_day == 7

    response = confirmed(parent, fields)
    assert response["Location"] == "/settings"
    assert "The day and time of the interest were changed." in main(parent.get("/settings"))
    assert (stored().schedule_day, stored().next_cycle_scheduled_for) == (3, WEDNESDAY)


def test_tim_009_summary_back_to_sunday_with_a_longer_gap(parent: Client, bank: Bank):
    confirmed(parent, reviewed(parent)[1])
    # Monday after the Wednesday's interest.
    bank.clock.set(WEDNESDAY + 5 * DAY)
    text, fields = reviewed(unlocked(parent), day="7")
    assert "Wednesday 18:00 Europe/Prague → Sunday 18:00 Europe/Prague" in text
    assert "From the last interest to the next one: 11 days." in text
    assert LONGER in text
    assert SHORTER not in text
    confirmed(parent, fields)
    assert stored().next_cycle_scheduled_for == SUNDAY + 3 * WEEK


def test_tim_009_exactly_a_week_is_not_warned_about(parent: Client, bank: Bank):
    text, _ = reviewed(parent, day="7", zone="Europe/Berlin")
    assert "From the last interest to the next one: 7 days." in text
    assert SHORTER not in text
    assert LONGER not in text


def test_tim_009_week_in_which_the_clocks_are_moved_is_a_week(
    parent: Client, bank: Bank, sign_in: SignIn
):
    # Monday after the interest of October 18; the clocks go back on October 25.
    bank.clock.set(SUNDAY + 14 * WEEK + DAY)
    # The session has ended meanwhile.
    sign_in()
    text, _ = reviewed(parent, day="7", zone="Europe/Berlin")
    assert "Next interest after the change 25 October 2026, 18:00 Europe/Berlin" in text
    assert "From the last interest to the next one: 7 days." in text
    assert SHORTER not in text
    assert LONGER not in text


def test_tim_009_days_are_calendar_dates(parent: Client, bank: Bank):
    # Two days and twelve hours from Sunday evening to Wednesday morning.
    text, _ = reviewed(parent, time="06:00")
    assert "From the last interest to the next one: 3 days." in text


def test_tim_009_gap_counts_from_the_setup_before_the_first_interest(
    client: Client, server: None, activated_bank: FakeClock, eva: Any, sign_in: SignIn
):
    # Activated on Friday July 10, a little before the fixture's clock.
    BankConfiguration.objects.update(activated_at=SUNDAY - 2 * DAY)
    sign_in()
    text, _ = reviewed(client)
    assert "From the setup of the bank to the first interest: 5 days." in text
    assert "From the last interest" not in text


def test_tim_009_due_interest_is_settled_first(parent: Client, bank: Bank):
    before = CompletedCycle.objects.count()
    _, fields = reviewed(parent)
    bank.clock.set(SUNDAY + 2 * WEEK)
    page = main(confirmed(unlocked(parent), fields))
    assert CompletedCycle.objects.count() == before + 1
    # The proposed Wednesday has passed, so it is the next one now.
    assert "29 July 2026, 18:00" in words(page)
    assert stored().schedule_day == 7
    confirmed(parent, inputs(page))
    assert stored().next_cycle_scheduled_for == WEDNESDAY + WEEK


def test_tim_009_instant_passed_before_the_confirmation(parent: Client, bank: Bank):
    _, fields = reviewed(parent)
    bank.clock.set(WEDNESDAY)
    page = main(confirmed(unlocked(parent), fields))
    text = words(page)
    assert (
        "With this change, the next interest will come at a different time than shown: "
        "29 July 2026, 18:00 Europe/Prague." in text
    )
    assert "Next interest after the change 29 July 2026, 18:00" in text
    assert stored().schedule_day == 7
    confirmed(parent, inputs(page))
    assert stored().next_cycle_scheduled_for == WEDNESDAY + WEEK


def test_tim_009_same_values_keep_the_plan(parent: Client, bank: Bank):
    before = (stored().next_cycle_scheduled_for, Operation.objects.count())
    text, fields = reviewed(parent, day="7")
    assert "The day, time and time zone are the same as now. Nothing will change." in text
    assert "Next interest 26 July 2026, 18:00 Europe/Prague" in text
    assert FULL_WEEK not in text
    assert confirmed(parent, fields)["Location"] == "/settings"
    assert "Nothing changed." in main(parent.get("/settings"))
    assert (stored().next_cycle_scheduled_for, Operation.objects.count()) == before


def test_tim_010_boundary_after_the_clock_was_set_back(parent: Client, bank: Bank):
    bank.clock.set(SUNDAY - DAY)
    text, fields = reviewed(unlocked(parent))
    # Not July 15: the cycle of July 19 is already completed.
    assert "Next interest after the change 22 July 2026, 18:00" in text
    confirmed(parent, fields)
    assert stored().next_cycle_scheduled_for == WEDNESDAY


def test_tim_008_other_zone(parent: Client, bank: Bank, settings: Any):
    settings.DETECTED_ZONE = "Asia/Tokyo"
    assert selected(main(parent.get(URL)), "zone") == "Europe/Prague"
    items = sorted(Item.objects.values_list("item_id", "operation__posted_at_utc_ms"))
    cycles = sorted(CompletedCycle.objects.values_list("cycle_id", "scheduled_for"))
    assert "19 July 2026, 18:00" in words(main(parent.get(envelope_url("Hrad"))))

    text, fields = reviewed(parent, day="7", zone="America/New_York")
    assert "Sunday 18:00 Europe/Prague → Sunday 18:00 America/New_York" in text
    assert "Next interest before the change 26 July 2026, 18:00 Europe/Prague" in text
    # Six hours later, on the Sunday whose interest Prague's time has just added.
    assert "19 July 2026, 18:00 America/New_York" in text
    assert "From the last interest to the next one: 0 days." in text
    assert SHORTER in text
    confirmed(parent, fields)

    assert stored().bank_zone_id == "America/New_York"
    assert sorted(Item.objects.values_list("item_id", "operation__posted_at_utc_ms")) == items
    assert sorted(CompletedCycle.objects.values_list("cycle_id", "scheduled_for")) == cycles
    assert "19 July 2026, 12:00" in words(main(parent.get(envelope_url("Hrad"))))


def test_opr_029_schedule_changed_by_the_other_parent(parent: Client, bank: Bank, sign_in: SignIn):
    _, fields = reviewed(parent)
    other = Client()
    sign_in(browser=other)
    _, other_fields = reviewed(other, day="1", time="07:30")
    confirmed(other, other_fields)

    page = main(confirmed(parent, fields))
    text = words(page)
    assert (
        "The schedule has changed in the meantime. It is now: Monday 07:30 Europe/Prague." in text
    )
    assert "Monday 07:30 Europe/Prague → Wednesday 18:00 Europe/Prague" in text
    assert stored().schedule_day == 1
    confirmed(parent, inputs(page))
    assert (stored().schedule_day, stored().schedule_local_time) == (3, time(18, 0))


def test_tim_009_wrong_values(parent: Client, bank: Bank):
    for changed in ({"time": "24:00"}, {"zone": "Mars/Base"}, {"day": "8"}):
        page = main(post(parent, URL, entries(**changed), "review"))
        assert "Correct the marked fields." in page, changed
    _, fields = reviewed(parent)
    for name in ("seen_day", "seen_time", "seen_zone", "seen_next_cycle"):
        assert confirmed(parent, {**fields, name: ""}).status_code == 400, name
    assert stored().schedule_day == 7


def test_tim_009_not_set_up_bank(client: Client, server: None, eva: Any, sign_in: SignIn):
    sign_in()
    assert client.get(URL)["Location"] == "/"
    assert f'href="{URL}"' not in main(client.get("/settings"))
    page = main(post(client, URL, entries(), "review"))
    assert "The bank is not set up yet." in page


def test_tim_009_settings_lead_to_the_page(parent: Client, bank: Bank):
    assert f'href="{URL}"' in main(parent.get("/settings"))
    assert services.overview.settings() is not None


def test_tim_002_opening_the_page_settles_due_interest(parent: Client, bank: Bank):
    before = CompletedCycle.objects.count()
    bank.clock.set(SUNDAY + 2 * WEEK)
    assert unlocked(parent).get(URL).status_code == 200
    assert CompletedCycle.objects.count() == before + 1
