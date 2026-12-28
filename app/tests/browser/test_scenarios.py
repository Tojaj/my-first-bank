"""Ways through the app that need a real browser (issue #164)."""

import re

import pytest
from playwright.sync_api import Page, expect

from domain.clock import FakeClock
from domain.ledger import ItemType
from persistence.models import Envelope
from tests.browser.conftest import NewContext, press, sign_in
from tests.e2e.conftest import PASSWORD
from tests.integration.test_settlement import MINUTE, Bank, balance

pytestmark = pytest.mark.django_db(transaction=True)


def results_of_filter_and_simulator(page: Page, bank: Bank) -> tuple[list[str], list[str]]:
    """What the history filter and both simulators answer, and the addresses that HTMX asked."""
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if "hx-request" in r.headers else None)
    sign_in(page)
    results = []

    page.goto(f"/children/{bank.eva.profile_id}/history")
    page.wait_for_load_state("networkidle")
    everything = page.locator("#history ul").inner_text()
    page.click(".filter summary")
    page.select_option("#history_type", ItemType.PARENT_BONUS.value)
    page.click("#history_show")
    page.wait_for_url(re.compile("type="))
    expect(page.locator("#history ul")).not_to_have_text(everything, use_inner_text=True)
    results.append(page.locator("#history ul").inner_text())

    castle = Envelope.objects.get(name="Hrad").id
    for url, typed in (
        ("/simulator", {"balance": "100", "deposit": "50", "rate": "1", "goal": "1000"}),
        (f"/envelopes/{castle}/simulator", {"deposit": "50", "goal": "1000"}),
    ):
        page.goto(url)
        page.wait_for_load_state("networkidle")
        for name, value in typed.items():
            if page.locator(f"#id_{name}").count():
                page.fill(f"#id_{name}", value)
        page.click("main button[type=submit]")
        expect(page.locator("#result p").first).to_be_visible()
        page.wait_for_load_state("networkidle")
        results.append(page.locator("#result").inner_text())
    return results, asked


def test_nfr_1_1_filter_and_simulator(new_context: NewContext, filled_bank: Bank):
    with_script, asked = results_of_filter_and_simulator(new_context().new_page(), filled_bank)
    without_script, not_asked = results_of_filter_and_simulator(
        new_context(java_script_enabled=False).new_page(), filled_bank
    )
    # Otherwise the two runs would be the same one twice.
    assert asked
    assert not not_asked
    assert without_script == with_script
    assert "Bonus od rodiče" in with_script[0]
    assert all("týd" in answer for answer in with_script[1:])


def test_section_6_4_deposit_after_unlocking(page: Page, filled_bank: Bank, clock: FakeClock):
    castle = Envelope.objects.get(name="Hrad").id
    before = balance(castle)
    sign_in(page)
    page.goto(f"/children/{filled_bank.eva.profile_id}/deposit")
    page.fill("#id_total", "120")
    # The parts are out of the way until they are needed (issue #229).
    assert not page.is_visible(f"#id_part_{castle}")
    page.check("[name=into][value=parts]")
    page.fill(f"#id_part_{castle}", "70")
    page.fill("#id_note", "Kapesné")

    clock.set(clock.now_utc_ms() + 16 * MINUTE)
    press(page, "main button[value=review]")
    assert "/unlock?next=" in page.url
    page.fill("#id_password", PASSWORD)
    press(page, "main button.primary")

    assert page.input_value("#id_total") == "120"
    assert page.is_checked("[name=into][value=parts]")
    assert page.input_value(f"#id_part_{castle}") == "70"
    assert page.input_value("#id_note") == "Kapesné"
    press(page, "main button[value=review]")
    press(page, "main button[value=confirm]")
    expect(page.locator("main")).to_contain_text("Vklad je uložený")
    # The 70 Kč of the part and as much from the parent, by the rule of the envelope.
    assert balance(castle) == before + 14_000


def test_fr_4_3_own_rate_is_asked_only_for_this_envelope(page: Page, filled_bank: Bank):
    castle = Envelope.objects.get(name="Hrad").id
    sign_in(page)
    page.goto(f"/envelopes/{castle}/rate")
    # The field, the sentence about a year and the note about 0 % (issue #254).
    parts = [
        page.locator("#id_rate"),
        page.locator("#id_rate_helptext"),
        page.locator("form>.help"),
    ]
    for part in parts:
        expect(part).to_be_visible()
    page.fill("#id_rate", "12")
    page.check("[name=source][value=shared]")
    for part in parts:
        expect(part).to_be_hidden()
    page.check("[name=source][value=own]")
    for part in parts:
        expect(part).to_be_visible()
    assert page.input_value("#id_rate") == "12"
    press(page, "main button[value=review]")
    press(page, "main button[value=confirm]")
    assert Envelope.objects.get(id=castle).custom_rate_units == 1_200


def test_spr_030_first_day(server: None, page: Page):
    page.goto("/")
    assert page.url.endswith("/setup")
    page.fill("#id_sign_in_name", "eva")
    page.fill("#id_display_name", "Eva Nová")
    for field in page.locator("main input[type=password]").all():
        field.fill(PASSWORD)
    press(page, "main button.primary")

    press(page, "main button.primary")  # rate per week, as offered
    press(page, "main button[value=review]")  # the offered rate, day and time
    press(page, "main button[value=confirm]")

    assert page.url.endswith("/children/new")
    page.fill("#id_name", "Anička")
    press(page, "main button.primary")
    press(page, "main a[href$='/envelopes/new']")
    page.fill("#id_name", "Kolo")
    press(page, "main button.primary")

    press(page, "main a[href*='/deposit?envelope=']")
    page.fill("#id_total", "250")
    press(page, "main button[value=review]")
    press(page, "main button[value=confirm]")

    page.goto("/")
    press(page, "main a[href^='/children/']:has-text('Anička')")
    expect(page.locator(".hero-box .amount")).to_have_text(re.compile(r"^250\sKč$"))


def test_section_6_5_nothing_after_sign_out(page: Page, filled_bank: Bank):
    sign_in(page)
    page.goto("/")
    press(page, f"main a[href='/children/{filled_bank.eva.profile_id}']")
    expect(page.locator("main")).to_contain_text("Kč")
    press(page, "main a[href$='/history']")
    # A part of the page that HTMX loads; it could stay in a cache of its own.
    page.click(".filter summary")
    page.select_option("#history_type", ItemType.PARENT_BONUS.value)
    page.click("#history_show")
    page.wait_for_url(re.compile("type="))
    page.goto("/settings")
    press(page, "form[action='/sign-out'] button")

    for _ in range(5):
        page.go_back()
        page.wait_for_load_state("networkidle")
        assert "Kč" not in page.content()
    stored = page.evaluate("""async () => ({
      local: Object.keys(localStorage),
      session: {...sessionStorage},
      databases: (await indexedDB.databases()).map(database => database.name),
      caches: window.caches ? await caches.keys() : [],
      here: location.pathname + location.search,
    })""")
    # HTMX always notes the address of the page that is shown, and nothing else of it.
    address = stored.pop("here")
    assert address.startswith("/sign-in")
    assert stored.pop("session") == {"htmx-current-path-for-history": address}
    assert stored == {"local": [], "databases": [], "caches": []}
    assert "sessionid" not in [cookie.get("name") for cookie in page.context.cookies()]


UNLOCKED = "Odemčeno pro rodiče"


def end_write_mode_in(clock: FakeClock, seconds: int) -> None:
    """Move the clock of the server; the browser has its own, which really has to run."""
    clock.advance(15 * MINUTE - seconds * 1000)


def test_section_6_4_open_page_locks_its_header(page: Page, filled_bank: Bank, clock: FakeClock):
    sign_in(page)
    end_write_mode_in(clock, 1)
    page.goto(f"/children/{filled_bank.eva.profile_id}/deposit")
    expect(page.locator("header.unlocked")).to_contain_text(UNLOCKED)
    page.fill("#id_total", "120")
    page.focus("#id_note")
    clock.advance(1001)
    expect(page.locator("header button")).to_have_text("Odemknout")
    assert page.locator("header").count() == 1
    assert UNLOCKED not in page.inner_text("header")
    assert page.input_value("#id_total") == "120"
    assert page.evaluate("document.activeElement.id") == "id_note"


def test_section_6_4_open_page_follows_another_tab(page: Page, filled_bank: Bank, clock: FakeClock):
    sign_in(page)
    end_write_mode_in(clock, 1)
    page.goto("/settings")
    other = page.context.new_page()
    other.goto(f"/children/{filled_bank.eva.profile_id}/edit")
    other.fill("#id_name", "Evička")
    press(other, "main button.primary")
    page.focus("header button")
    with page.expect_response("**/header"):
        clock.advance(1001)
    # Unlocked again until a later end, with the focus where it was.
    expect(page.locator("header.unlocked")).to_have_attribute(
        "hx-trigger", re.compile("every 899s")
    )
    assert page.evaluate("document.activeElement.closest('form').getAttribute('action')") == "/lock"

    press(other, "header button")
    # The browser says this when the parent returns to the tab or wakes the phone.
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page.locator("header button")).to_have_text("Odemknout")


def test_section_6_4_header_is_checked_again_after_an_outage(
    page: Page, filled_bank: Bank, clock: FakeClock
):
    sign_in(page)
    page.goto("/settings")
    page.wait_for_load_state("networkidle")
    clock.advance(16 * MINUTE)
    page.context.set_offline(True)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page.locator("header.unlocked")).to_be_visible()
    page.context.set_offline(False)
    expect(page.locator("header button")).to_have_text("Odemknout")


HIDDEN_BY_HEADER = """() => {
  const header = document.querySelector('header').getBoundingClientRect();
  const focused = document.activeElement.getBoundingClientRect();
  if (header.top !== 0) return `the header is at ${header.top}`;
  return focused.top < header.bottom - 0.5 ?
    `${document.activeElement.outerHTML.slice(0, 80)} is at ${focused.top}, ` +
    `the header ends at ${header.bottom}` : '';
}"""


@pytest.mark.parametrize(("width", "font_size"), [(320, 16), (390, 32), (320, 32)])
def test_section_7_7_header_stays_and_covers_no_focus(
    new_context: NewContext, filled_bank: Bank, width: int, font_size: int
):
    context = new_context(viewport={"width": width, "height": 640})
    page = context.new_page()
    session = context.new_cdp_session(page)
    session.send("Page.enable")
    session.send("Page.setFontSizes", {"fontSizes": {"standard": font_size}})
    sign_in(page)
    castle = Envelope.objects.get(name="Hrad").id
    page.goto(f"/envelopes/{castle}/correction")
    page.wait_for_load_state("networkidle")
    # At least half of the screen is left for the page.
    assert page.evaluate("document.querySelector('header').offsetHeight") < 320
    page.evaluate("scrollTo(0, document.body.scrollHeight)")
    assert page.evaluate("scrollY") > 0
    page.locator("main button").last.focus()
    wrong = []
    for _ in range(4):
        page.keyboard.press("Shift+Tab")
        wrong.append(page.evaluate(HIDDEN_BY_HEADER))
    assert not any(wrong), wrong

    # The bar is always in view, so going to its button moves nothing.
    scrolled = page.evaluate("() => { scrollTo(0, 200); return scrollY; }")
    page.focus("header a")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.id") == "lock-button"
    assert page.evaluate("scrollY") == scrolled > 0

    page.goto(f"/envelopes/{castle}")
    page.evaluate("document.querySelector('.history').id = 'target'")
    page.evaluate("location.hash = 'target'")
    page.evaluate("document.querySelector('.history').tabIndex = -1")
    page.evaluate("document.querySelector('.history').focus({preventScroll: true})")
    assert not page.evaluate(HIDDEN_BY_HEADER)

    page.click("[popovertarget]:has-text('Další')")
    top = page.evaluate("""() => {
      const menu = document.querySelector(':popover-open').getBoundingClientRect();
      const at = document.elementFromPoint(menu.left + menu.width / 2, menu.top + 30);
      return Boolean(at.closest(':popover-open'));
    }""")
    assert top
    page.keyboard.press("Escape")

    page.click("header button")
    expect(page.locator("header.unlocked")).to_have_count(0)
    page.evaluate("scrollTo(0, document.body.scrollHeight)")
    assert page.evaluate("document.querySelector('header').getBoundingClientRect().bottom") < 0
