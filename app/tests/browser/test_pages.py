"""Every page in Chromium on a phone (issue #164, spec section 7 point 7 and NFR1.1)."""

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import ConsoleMessage, Page

from persistence.models import ParentAccount
from tests.browser import checks
from tests.browser.conftest import NewContext
from tests.browser.tour import first_screens, tour
from tests.integration.test_settlement import Bank

pytestmark = pytest.mark.django_db(transaction=True)

Check = Callable[[Page], list[str]]


@pytest.fixture(params=["cs-CZ", "en-GB"], ids=["czech", "english"])
def locale(request: pytest.FixtureRequest) -> str:
    """The language that the browser asks for."""
    return request.param


@pytest.fixture
def page(new_context: NewContext, locale: str) -> Page:
    return new_context(locale=locale).new_page()


def assert_every_page(
    check: Check,
    page: Page,
    bank: Bank,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    wrong, shown = [], 0
    language = page.evaluate("navigator.language")[:2]
    for name in tour(page, bank, monkeypatch, tmp_path):
        shown += 1
        assert page.locator("html").get_attribute("lang") == language, name
        wrong += [f"{name}: {finding}" for finding in check(page)]
    # A tour that stops early would pass every check.
    assert shown > 50
    assert not wrong, "\n" + "\n".join(wrong)


@pytest.mark.parametrize(
    ("width", "font_size"), [(320, 16), (390, 32)], ids=["320px", "390px-text-200"]
)
def test_section_7_7_fits_a_phone(
    new_context: NewContext,
    filled_bank: Bank,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    width: int,
    font_size: int,
    locale: str,
):
    context = new_context(viewport={"width": width, "height": 640}, locale=locale)
    page = context.new_page()
    # The setting of the browser, not a style of the page.
    session = context.new_cdp_session(page)
    session.send("Page.enable")
    session.send("Page.setFontSizes", {"fontSizes": {"standard": font_size}})
    page.goto("/sign-in")
    size = page.evaluate("getComputedStyle(document.documentElement).fontSize")
    assert size == f"{font_size}px"
    assert_every_page(checks.wider_than_the_page, page, filled_bank, monkeypatch, tmp_path)


def test_section_7_7_touch_targets(
    page: Page, filled_bank: Bank, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    assert_every_page(checks.small_targets, page, filled_bank, monkeypatch, tmp_path)


def test_section_7_7_names(
    page: Page, filled_bank: Bank, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    assert_every_page(checks.without_name, page, filled_bank, monkeypatch, tmp_path)


def test_section_7_7_contrast(
    page: Page, filled_bank: Bank, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    assert_every_page(checks.low_contrast, page, filled_bank, monkeypatch, tmp_path)


def test_section_7_7_before_there_is_a_bank(server: None, page: Page):
    wrong = []
    for name in first_screens(page):
        for found in (
            checks.wider_than_the_page,
            checks.small_targets,
            checks.without_name,
            checks.low_contrast,
            checks.wrong_period_labels,
        ):
            wrong += [f"{name}: {finding}" for finding in found(page)]
    assert not wrong, "\n" + "\n".join(wrong)


def test_loc_003_no_czech_on_an_english_page(
    new_context: NewContext, filled_bank: Bank, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    page = new_context(locale="en-GB").new_page()
    assert_every_page(checks.czech_text, page, filled_bank, monkeypatch, tmp_path)


def test_loc_003_no_czech_before_there_is_a_bank(server: None, new_context: NewContext):
    page = new_context(locale="en-GB").new_page()
    wrong = [
        f"{name}: {found}" for name in first_screens(page) for found in checks.czech_text(page)
    ]
    assert not wrong, "\n" + "\n".join(wrong)


def test_loc_003_czech_is_seen(new_context: NewContext, eva: ParentAccount):
    """The two checks above would be worth nothing if they found nothing."""
    page = new_context(locale="cs-CZ").new_page()
    page.goto("/sign-in")
    found = " ".join(checks.czech_text(page))
    # With accents and without them.
    assert '"přihlásit"' in found
    assert '"heslo"' in found


def test_nfr_1_1_no_policy_violation(
    page: Page,
    filled_bank: Bank,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    errors: list[str] = []

    def note(message: ConsoleMessage) -> None:
        # The browser reports these answers too; the tour asks for them on purpose.
        expected = "Failed to load resource" in message.text and any(
            f"status of {status}" in message.text for status in (404, 500, 503)
        )
        if message.type == "error" and not expected:
            errors.append(f"{page.url}: {message.text}")

    page.on("console", note)
    page.on("pageerror", lambda error: errors.append(f"{page.url}: {error}"))
    for _name in tour(page, filled_bank, monkeypatch, tmp_path):
        page.wait_for_timeout(50)  # for what the page does after it has loaded
    assert not errors, "\n" + "\n".join(errors)


def test_nfr_1_1_no_policy_violation_is_seen(page: Page, eva: ParentAccount):
    """The check above would be worth nothing if the browser said nothing."""
    errors: list[str] = []
    page.on("console", lambda message: errors.append(message.text))
    page.goto("/sign-in")
    page.evaluate("document.body.setAttribute('style', 'color: red')")
    page.wait_for_timeout(100)
    assert any("Content Security Policy" in text for text in errors)


def test_loc_003_header_of_the_catalog_is_not_czech_text():
    assert {"project", "charset", "plural"} & checks._czech_words() == set()
