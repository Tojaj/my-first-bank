"""The banner about new interest, until someone closes it (issue #163, section 7 point 3)."""

import re
from typing import Any

import pytest
from django.db.models import Sum
from django.test import Client

from domain.ledger import ItemType
from mfb import services
from persistence.models import AppState, CompletedCycle, CompletedCycleRow, Item
from tests.e2e.conftest import SignIn
from tests.e2e.test_access import stored_rows
from tests.e2e.test_bank_pages import child_url, envelope_url, words
from tests.e2e.test_banners import banners, damage, not_finished
from tests.integration.test_bank_data import bank_rows
from tests.integration.test_settlement import SUNDAY, WEEK, Bank
from web.session import LAST_PARENT_WRITE_AT
from web.templatetags.bank import money

pytestmark = pytest.mark.django_db

# `Bank` has two completed cycles, SUNDAY and a week later.
LAST = SUNDAY + WEEK


def news(response: Any) -> str:
    """The HTML of the banner about interest, or an empty string."""
    assert response.status_code == 200
    found = re.findall(r'<div class="new-interest.*?</div>', response.text, re.S)
    assert len(found) <= 1
    return found[0] if found else ""


def press_ok(browser: Client, page: Any) -> Any:
    """Submit the form of the banner as the browser does."""
    form = news(page)
    assert 'action="/interest-seen"' in form
    fields = dict(re.findall(r'<input type="hidden" name="(cycle|next)" value="([^"]*)"', form))
    return browser.post("/interest-seen", fields)


def marker() -> int | None:
    return AppState.objects.get().closed_cycle_utc_ms


def interest_since(utc_ms: int, **filters: Any) -> str:
    """The posted items themselves, read without the code under test."""
    items = Item.objects.filter(
        type=ItemType.INTEREST.value, cycle__scheduled_for__gt=utc_ms, **filters
    )
    return words(money(items.aggregate(total=Sum("balance_delta_halers"))["total"]))


def test_section_7_3_banner_has_the_icon_of_interest(parent: Client):
    """Asked for in issue #165."""
    assert '<use href="#i-interest"/>' in news(parent.get("/"))


def test_section_7_3_three_weeks_one_banner(parent: Client, bank: Bank):
    press_ok(parent, parent.get("/"))
    bank.clock.set(LAST + 3 * WEEK + 5)
    page: Any = parent.get("/")
    text = words(news(page))
    assert f"New interest: {interest_since(LAST)} for 3 weeks" in text
    assert 'role="status"' in news(page)
    assert f'href="{child_url("Eva")}/history?type=INTEREST"' in news(page)
    assert "limit" not in text


def test_section_7_3_one_week(parent: Client, bank: Bank):
    press_ok(parent, parent.get("/"))
    bank.clock.set(LAST + WEEK)
    text = words(news(parent.get("/")))
    assert f"New interest: {interest_since(LAST)} for 1 week " in text


def test_section_7_3_interest_of_each_child(parent: Client, bank: Bank):
    press_ok(parent, parent.get("/"))
    adam = bank.create_profile("Adam")
    bank.bonus(adam.default_envelope_id, 50_000)
    # Has no interest yet, so its page announces none.
    bank.create_profile("Nela")
    bank.clock.set(LAST + 2 * WEEK)

    home = news(parent.get("/"))
    # Not 4: a week counts once, however many children it paid.
    assert f"New interest: {interest_since(LAST)} for 2 weeks" in words(home)
    assert home.index("Adam") < home.index("Eva")
    assert "Nela" not in home
    for name in ("Adam", "Eva"):
        total = interest_since(LAST, child__name=name)
        assert total != interest_since(LAST)
        for url in (child_url(name), f"{child_url(name)}/history"):
            assert f"New interest: {total} for 2 weeks" in words(news(parent.get(url)))
    eva = interest_since(LAST, child__name="Eva")
    assert eva in words(news(parent.get(envelope_url("Kolo"))))
    assert not news(parent.get(child_url("Nela")))


def test_section_7_3_stays_until_closed(parent: Client, sign_in: SignIn):
    other = Client()
    sign_in(browser=other)
    other.post("/lock")
    for _ in range(2):
        for browser in (parent, other):
            assert news(browser.get("/"))
    assert marker() is None

    before = bank_rows()
    url = f"{child_url('Eva')}/history?type=INTEREST"
    response = press_ok(other, other.get(url))
    assert (response.status_code, response.headers["Location"]) == (302, url)
    assert marker() == LAST
    assert bank_rows() == before
    for browser in (parent, other):
        assert not news(browser.get("/"))


def test_section_7_3_closing_does_not_extend_write_mode(parent: Client):
    before = parent.session.get(LAST_PARENT_WRITE_AT)
    press_ok(parent, parent.get("/"))
    assert marker() == LAST
    assert parent.session.get(LAST_PARENT_WRITE_AT) == before


def test_section_7_3_interest_after_opening_is_announced(parent: Client, bank: Bank):
    opened = parent.get("/")
    bank.clock.set(LAST + WEEK)
    services.gateway.settle_due_cycles()
    press_ok(parent, opened)
    assert marker() == LAST
    assert f"{interest_since(LAST)} for 1 week " in words(news(parent.get("/")))


def test_section_7_3_closing_settles_nothing(parent: Client, bank: Bank):
    opened = parent.get("/")
    bank.clock.set(LAST + WEEK)
    before = bank_rows()
    press_ok(parent, opened)
    assert bank_rows() == before


def test_section_7_3_closing_twice(parent: Client, bank: Bank):
    first = parent.get("/")
    bank.clock.set(LAST + WEEK)
    second = parent.get("/")
    press_ok(parent, second)
    assert marker() == LAST + WEEK
    # The same again, then an older one than the marker.
    for page in (second, first):
        assert press_ok(parent, page).status_code == 302
        assert marker() == LAST + WEEK


@pytest.mark.parametrize("cycle", [LAST + 1, LAST + WEEK, 1, 2**63 - 1])
def test_section_7_3_unknown_cycle(parent: Client, cycle: int):
    before = stored_rows()
    assert parent.post("/interest-seen", {"cycle": cycle}).status_code == 302
    assert stored_rows() == before


@pytest.mark.parametrize("cycle", ["", "x", "-1", str(2**63)])
def test_section_7_3_invalid_cycle(parent: Client, cycle: str):
    before = stored_rows()
    assert parent.post("/interest-seen", {"cycle": cycle}).status_code == 400
    assert stored_rows() == before


@pytest.mark.parametrize("url", ["https://example.com/", "//example.com", "/interest-seen", ""])
def test_section_7_3_closing_leads_only_to_a_page_of_the_app(parent: Client, url: str):
    response: Any = parent.post("/interest-seen", {"cycle": LAST, "next": url})
    assert response.headers["Location"] == "/"


def test_section_7_3_sign_in_does_not_lead_to_the_ok_button(client: Client, sign_in: SignIn):
    assert sign_in(url="/sign-in?next=/interest-seen").headers["Location"] == "/"


def test_section_7_3_no_interest_no_banner(parent: Client, bank: Bank):
    press_ok(parent, parent.get("/"))
    bank.configure(global_rate_units=0)
    bank.clock.set(LAST + 2 * WEEK)
    assert not news(parent.get("/"))
    assert CompletedCycle.objects.count() == 4

    # The weeks without interest are not counted later either.
    bank.configure(global_rate_units=100)
    bank.clock.set(LAST + 3 * WEEK)
    text = words(news(parent.get("/")))
    assert f"{interest_since(LAST)} for 1 week " in text


def test_section_7_3_no_banner_before_the_first_interest(
    server: None, activated_bank: Any, client: Client, sign_in: SignIn
):
    sign_in()
    assert not news(client.get("/"))


def test_tim_023_limited_interest_is_mentioned(parent: Client):
    first = CompletedCycleRow.objects.filter(cycle__scheduled_for=SUNDAY, envelope__name="Hrad")
    first.update(capped=True)
    page: Any = parent.get("/")
    # The banner about the state is only about the last cycle.
    assert not banners(page)
    assert "largest amount that an envelope can hold" in words(news(page))

    CompletedCycleRow.objects.filter(cycle__scheduled_for=LAST).update(capped=True)
    page = parent.get("/")
    [state] = banners(page)
    assert page.text.index(state) < page.text.index(news(page))


def test_section_7_3_not_over_unverified_data(parent: Client, monkeypatch: pytest.MonkeyPatch):
    opened = parent.get("/")
    not_finished(monkeypatch)
    assert not news(parent.get("/"))
    damage()
    assert not news(parent.get("/"))
    response = press_ok(parent, opened)
    assert response.status_code == 302
    assert marker() is None
    assert "have not been verified" in words(parent.get("/").text)


@pytest.mark.usefixtures("czech")
def test_section_7_3_czech(parent: Client, bank: Bank):
    text = words(news(parent.get("/")))
    assert f"Nový úrok: {interest_since(0)} za 2 týdny" in text
    bank.clock.set(LAST + 3 * WEEK)
    assert "za 5 týdnů" in words(news(parent.get("/")))
