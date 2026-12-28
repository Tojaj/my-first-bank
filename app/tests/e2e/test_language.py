"""The language of each device (issue #240, spec LOC-003)."""

import re
from http.cookies import Morsel
from typing import Any

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import OperationalError, connection
from django.test import Client

from domain.clock import FakeClock
from mfb import services
from persistence.models import Envelope, ParentAccount
from tests.e2e.conftest import PASSWORD, SignIn
from tests.e2e.test_bank_pages import main
from tests.e2e.test_changes import inputs
from tests.e2e.test_deposit import Anna
from tests.e2e.test_operations import KINDS, Family, facts
from tests.e2e.test_schedule import entries as schedule_entries
from tests.integration.test_settlement import Bank, balance

pytestmark = pytest.mark.django_db

YEAR = 365 * 24 * 60 * 60


def choose(browser: Client, language: str, back: str = "/settings") -> Any:
    return browser.post("/language", {"language": language, "next": back})


def language_of(browser: Client, url: str = "/sign-in", asked: str = "") -> str:
    headers = {"accept-language": asked} if asked else None
    page = browser.get(url, headers=headers).content.decode()
    [language] = re.findall(r'<html lang="(\w+)">', page)
    # The texts too, not only the attribute; both are in the title of every page.
    assert ("Dětská Rodičovská Banka</title>" in page) == (language == "cs")
    assert ("My First Bank</title>" in page) == (language == "en")
    return language


def switch(page: str) -> str:
    [found] = re.findall(r'<form[^>]* action="/language".*?</form>', page, re.S)
    return found


def current(page: str) -> list[str]:
    return re.findall(r'value="(\w+)"[^>]* aria-current="true"', switch(page))


# Which language


@pytest.mark.parametrize(
    ("asked", "language"),
    [
        ("cs", "cs"),
        ("cs-CZ,cs;q=0.9,en;q=0.8", "cs"),
        ("en-GB,en;q=0.9,cs;q=0.8", "en"),
        ("de-DE,de;q=0.9,cs;q=0.5", "cs"),
        ("de-DE,de;q=0.9", "en"),
        ("*", "en"),
        ("", "en"),
    ],
)
def test_loc_003_new_device_follows_its_browser(eva: ParentAccount, asked: str, language: str):
    assert language_of(Client(), asked=asked) == language


@pytest.mark.parametrize(("chosen", "asked"), [("en", "cs"), ("cs", "en"), ("cs", "de")])
def test_loc_003_choice_wins_over_the_browser(eva: ParentAccount, chosen: str, asked: str):
    browser = Client()
    choose(browser, chosen)
    assert language_of(browser, asked=asked) == chosen


def test_loc_003_choice_is_a_cookie_for_a_year(client: Client, eva: ParentAccount):
    response = choose(client, "cs")
    cookie: Morsel[str] = response.cookies[settings.LANGUAGE_COOKIE_NAME]
    assert (cookie.value, cookie["max-age"], cookie["path"]) == ("cs", YEAR, "/")
    assert cookie["httponly"]
    assert cookie["samesite"] == "Lax"


def test_loc_003_choice_stays_after_signing_out(client: Client, sign_in: SignIn):
    choose(client, "cs")
    sign_in()
    assert language_of(client, "/settings", asked="en") == "cs"
    client.post("/sign-out")
    assert language_of(client, asked="en") == "cs"


def test_loc_003_two_devices_of_one_parent(sign_in: SignIn):
    tablet, phone = Client(), Client()
    for browser in (tablet, phone):
        sign_in(browser=browser)
    choose(tablet, "cs")
    assert language_of(tablet, "/settings", asked="en") == "cs"
    assert language_of(phone, "/settings", asked="en") == "en"


@pytest.mark.parametrize("value", ["de", "xx", "", "../cs", "c" * 5000])
def test_loc_003_worthless_cookie_is_ignored(eva: ParentAccount, value: str):
    browser = Client()
    browser.cookies[settings.LANGUAGE_COOKIE_NAME] = value
    assert language_of(browser, asked="cs") == "cs"


# The switch


def test_loc_003_switch_before_there_is_an_account(client: Client, clock: FakeClock):
    page = client.get("/setup").content.decode()
    assert current(page) == ["en"]
    response = choose(client, "cs", "/setup")
    assert (response.status_code, response["Location"]) == (302, "/setup")
    assert current(client.get("/setup").content.decode()) == ["cs"]


def test_loc_003_switch_signed_out(client: Client, eva: ParentAccount):
    page = client.get("/sign-in?next=/simulator%3Fweeks%3D1").content.decode()
    # The page that the parent wanted to open is not lost.
    [back] = re.findall(r'name="next" value="([^"]*)"', switch(page))
    assert back == "/sign-in?next=/simulator%3Fweeks%3D1"
    assert choose(client, "cs", back)["Location"] == back
    assert current(client.get(back).content.decode()) == ["cs"]
    # Choosing a language needs no session and starts none.
    assert not Session.objects.exists()


@pytest.mark.parametrize("language", ["cs", "en"])
def test_loc_003_switch_names_each_language_in_itself(parent: Client, language: str):
    choose(parent, language)
    found = switch(parent.get("/settings").content.decode())
    buttons = re.findall(r"<button([^>]*)>(.*?)</button>", found, re.S)
    names = [re.sub(r"<svg.*?</svg>", "", text).strip() for _, text in buttons]
    assert names == ["Čeština", "English"]
    for (attributes, _), code in zip(buttons, ["cs", "en"], strict=True):
        assert f'name="language" value="{code}"' in attributes
        # A screen reader then pronounces the name in its own language.
        assert f'lang="{code}"' in attributes
        assert ('aria-current="true"' in attributes) == (code == language)


def test_section_6_4_switch_does_not_touch_write_mode(
    parent: Client, clock: FakeClock, sign_in: SignIn
):
    clock.advance(4 * 60_000)
    assert "11 more minutes" in parent.get("/settings").content.decode()
    choose(parent, "en")
    assert "11 more minutes" in parent.get("/settings").content.decode()

    parent.post("/lock")
    response = choose(parent, "cs")
    assert (response.status_code, response["Location"]) == (302, "/settings")
    page = parent.get("/settings").content.decode()
    assert current(page) == ["cs"]
    assert 'action="/lock"' not in page
    assert 'action="/unlock"' in page


def test_loc_003_switch_is_not_beside_what_is_typed(parent: Client, bank: Bank):
    child = f"/children/{bank.eva.profile_id}"
    pages = ["/", child, f"{child}/deposit", "/children/new", "/settings/rate", "/simulator"]
    for url in [*pages, "/accounts/new", "/account/password", "/unlock"]:
        response = parent.get(url)
        assert response.status_code == 200, url
        assert 'action="/language"' not in response.content.decode(), url


@pytest.mark.parametrize(
    "back",
    [
        "https://evil.example/",
        "//evil.example/",
        "/\\evil.example",
        "javascript:alert(1)",
        "settings",
        "",
        # Addresses that only accept POST, or ask for the password again.
        "/language",
        "/sign-out",
        "/lock",
    ],
)
def test_loc_003_switch_returns_only_to_a_page_of_the_app(
    client: Client, eva: ParentAccount, back: str
):
    response = choose(client, "cs", back)
    assert (response.status_code, response["Location"]) == (302, "/")
    assert language_of(client) == "cs"


def test_loc_003_only_a_post_with_a_known_language(client: Client, eva: ParentAccount):
    assert client.get("/language?language=cs").status_code == 405
    for fields in ({}, {"language": "de"}, {"language": "cs-CZ"}, {"language": ""}):
        response = client.post("/language", fields)
        assert response.status_code == 400
        assert settings.LANGUAGE_COOKIE_NAME not in response.cookies
    assert language_of(client) == "en"


def test_nfr_2_3_switch_needs_a_csrf_token(eva: ParentAccount):
    browser = Client(enforce_csrf_checks=True)
    page = browser.get("/sign-in").content.decode()
    assert choose(browser, "cs").status_code == 403
    [token] = re.findall(r'name="csrfmiddlewaretoken" value="([^"]*)"', switch(page))
    fields = {"language": "cs", "next": "/sign-in", "csrfmiddlewaretoken": token}
    assert browser.post("/language", fields).status_code == 302
    assert language_of(browser) == "cs"


# Every page


def test_loc_003_no_cache_mixes_the_languages(client: Client, sign_in: SignIn):
    sign_in()
    for url in ("/sign-in", "/settings", "/header", "/no-such-page", "/healthz"):
        for browser in (Client(), client):
            varies = {part.strip() for part in browser.get(url)["Vary"].split(",")}
            assert {"Cookie", "Accept-Language"} <= varies, url


def test_section_7_8_error_pages_follow_the_language(client: Client, sign_in: SignIn):
    sign_in()
    choose(client, "cs")
    assert "Tato stránka neexistuje." in client.get("/no-such-page").content.decode()
    elsewhere = client.get("/", headers={"host": "elsewhere.example"})
    assert elsewhere.status_code == 400
    assert '<html lang="cs">' in elsewhere.content.decode()
    assert client.get("/healthz").content == b"ok"


@pytest.mark.parametrize(("asked", "language"), [("cs", "cs"), ("en", "en")])
def test_section_7_8_error_before_the_session_is_read(
    monkeypatch: pytest.MonkeyPatch, eva: ParentAccount, asked: str, language: str
):
    """The page must not have the language of the request that this thread answered before."""
    other = "en" if language == "cs" else "cs"
    assert language_of(Client(), asked=other) == other

    def broken() -> None:
        raise OperationalError("disk I/O error")

    monkeypatch.setattr(connection, "ensure_connection", broken)
    browser = Client(raise_request_exception=False)
    browser.cookies["sessionid"] = "x" * 32
    response = browser.get("/", headers={"accept-language": asked})
    assert response.status_code == 500
    assert f'<html lang="{language}">' in response.content.decode()


# What is typed and saved


@pytest.fixture
def anna(parent: Client, bank: Bank) -> Family:
    return Family(parent, bank)


@pytest.mark.parametrize(("before", "after"), [("cs", "en"), ("en", "cs")])
@pytest.mark.parametrize("kind", KINDS)
def test_loc_003_confirmed_amount_is_the_shown_one(
    anna: Family, kind: str, before: str, after: str
):
    """The language is changed in another tab while the summary waits."""
    choose(anna.browser, before)
    anna.bank.bonus(anna.lego, 1_000_000)
    held = balance(anna.lego)
    typed = "1 234,50" if before == "cs" else "1,234.50"
    page = anna.summary(kind, amount=typed)
    assert ("1 234,50 Kč" if before == "cs" else "1,234.50 Kč") in facts(page)
    choose(anna.browser, after)
    anna.confirm(anna.address(kind), page)
    assert balance(anna.lego) == held + (123_450 if kind == "bonus" else -123_450)


@pytest.mark.parametrize(("before", "after"), [("cs", "en"), ("en", "cs")])
def test_loc_003_confirmed_deposit_is_the_shown_one(anna: Anna, before: str, after: str):
    choose(anna.browser, before)
    url = f"/children/{anna.id}/deposit"
    typed = {"total": "1000,50", "into": "parts", f"part_{anna.lego}": "600,25"}
    held = balance(anna.lego), balance(anna.savings)
    fields = inputs(main(anna.browser.post(url, {**typed, "action": "review"})))
    choose(anna.browser, after)
    response = anna.browser.post(url, {**fields, "action": "confirm"})
    assert response.status_code == 302
    assert balance(anna.lego) - held[0] == 60_025
    assert balance(anna.savings) - held[1] == 40_025


@pytest.mark.parametrize(("before", "after"), [("cs", "en"), ("en", "cs")])
def test_loc_003_confirmed_rate_and_schedule_are_the_shown_ones(
    parent: Client, before: str, after: str
):
    changes = {"/settings/rate": {"rate": "0,75"}, "/settings/schedule": schedule_entries()}
    for url, typed in changes.items():
        choose(parent, before)
        fields = inputs(main(parent.post(url, {**typed, "action": "review"})))
        choose(parent, after)
        response = parent.post(url, {**fields, "action": "confirm"})
        assert response.status_code == 302, url
    bank = services.overview.settings()
    assert bank is not None
    assert bank.global_rate_units == 75
    assert f"{bank.schedule.local_time:%H:%M}" == schedule_entries()["time"]


def test_opr_022_first_envelope_has_the_language_of_the_page(parent: Client, bank: Bank):
    names = {}
    for language, child in (("cs", "Adam"), ("en", "Bára")):
        choose(parent, language)
        fields = inputs(main(parent.get("/children/new"))) | {"name": child}
        assert parent.post("/children/new", fields).status_code == 302
        names[child] = Envelope.objects.get(profile__name=child).name
    assert names == {"Adam": "Spoření", "Bára": "Savings"}
    # The older one keeps its name.
    assert Envelope.objects.get(profile__name="Adam").name == "Spoření"


def test_loc_003_language_is_kept_when_a_session_starts(client: Client, eva: ParentAccount):
    choose(client, "cs")
    client.post("/sign-in", {"sign_in_name": "eva", "password": PASSWORD})
    assert language_of(client, "/settings") == "cs"
