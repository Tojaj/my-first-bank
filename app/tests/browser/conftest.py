"""The running app in Chromium: a real server with the filled bank, in Czech (issue #164)."""

import os
from collections.abc import Callable, Iterator

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.requests import FormKind
from persistence.models import Envelope, ParentAccount
from tests.e2e.conftest import PASSWORD, bank, clock, eva, server  # noqa: F401 - fixtures
from tests.integration.test_settlement import Bank

# Playwright runs an event loop in this thread, and Django would then refuse the database.
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "1"

# The narrowest phone that the pages have to fit.
PHONE = {"width": 320, "height": 640}

# 28 letters without a place to break a line.
LONG_NAME = "Nejneobhospodařovávatelnější"

type NewContext = Callable[..., BrowserContext]


@pytest.fixture(scope="session")
def chromium() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        # MFB_CHROMIUM: a Chromium that is already installed, instead of Playwright's own.
        browser = playwright.chromium.launch(executable_path=os.environ.get("MFB_CHROMIUM"))
        yield browser
        browser.close()


@pytest.fixture(autouse=True)
def czech_pages(czech: None) -> None:
    """What users see."""


@pytest.fixture
def new_context(chromium: Browser, live_server) -> Iterator[NewContext]:
    """A browser of its own, by default a narrow phone."""
    contexts: list[BrowserContext] = []

    def create(**options) -> BrowserContext:
        options = {"base_url": live_server.url, "viewport": PHONE, **options}
        context = chromium.new_context(**options)
        context.set_default_timeout(10_000)
        contexts.append(context)
        return context

    yield create
    for context in contexts:
        context.close()


@pytest.fixture
def page(new_context: NewContext) -> Page:
    return new_context().new_page()


def sign_in(page: Page) -> None:
    page.goto("/sign-in")
    page.fill("#id_sign_in_name", "eva")
    page.fill("#id_password", PASSWORD)
    press(page, "main form button[type=submit]")


def press(page: Page, selector: str) -> None:
    """Click what loads another page, and wait until it is there."""
    with page.expect_navigation():
        page.click(selector)


@pytest.fixture
def filled_bank(bank: Bank, eva: ParentAccount, clock: FakeClock) -> Bank:  # noqa: F811
    """The filled bank, and a child with the longest words and large amounts.

    Two envelopes have a goal, one on the way and one far exceeded, so that every part of a
    progress bar is on some page.
    """
    child = bank.create_profile(LONG_NAME)
    bank.bonus(child.default_envelope_id, 9_999_999_900)
    second = bank.profiles.create_envelope(
        bank.token(FormKind.CREATE_ENVELOPE), child.profile_id, EnvelopeSettings(LONG_NAME)
    )
    bank.bonus(second, 500)
    Envelope.objects.filter(name="Hrad").update(target_amount_halers=250_000)
    Envelope.objects.filter(id=child.default_envelope_id).update(target_amount_halers=1_000)
    return bank
