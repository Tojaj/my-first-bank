"""Signing in and out, and the life of a session (issue #109, spec section 6)."""

import re
from datetime import timedelta
from typing import Any

import pytest
from django.contrib.auth import authenticate
from django.contrib.sessions.models import Session
from django.db import connection
from django.test import Client
from django.utils import timezone

from domain.clock import FakeClock
from persistence.accounts import ParentAccounts
from persistence.app_state import ensure_app_state
from persistence.models import ParentAccount, Profile
from tests.e2e.conftest import PASSWORD, SignIn, T

pytestmark = pytest.mark.django_db

MINUTE = 60_000
DAY = 24 * 60 * MINUTE
WRONG = "wrong horse battery"
NEW_PASSWORD = "purple tractor lullaby"  # noqa: S105 - test data


def cookie(client: Client) -> str:
    return client.cookies["sessionid"].value


def browser_with(session_key: str) -> Client:
    client = Client()
    client.cookies["sessionid"] = session_key
    return client


def is_signed_in(client: Client) -> bool:
    response: Any = client.get("/")
    if response.status_code == 200:
        return True
    assert response.status_code == 302
    assert response["Location"] == "/sign-in?next=/"
    return False


# Access


def test_section_6_5_anonymous_sees_only_sign_in(client: Client, eva: ParentAccount):
    Profile.objects.create(id="0b3f3c0e-6b0e-4a53-9a43-3d4b3a0f4f11", name="Zuzanka")
    home: Any = client.get("/")
    page: Any = client.get("/sign-in?next=/")
    assert (home.status_code, home["Location"]) == (302, "/sign-in?next=/")
    assert page.status_code == 200
    assert 'name="password"' in page.text
    for response in (home, page):
        # Without the head, whose settings of HTMX have the letters "Eva" in "allowEval".
        body = response.text.partition("<body>")[2]
        assert "Zuzanka" not in body
        assert "Eva" not in body


def test_section_6_5_home_after_sign_in(client: Client, sign_in: SignIn):
    response = sign_in()
    assert (response.status_code, response["Location"]) == (302, "/")
    home: Any = client.get("/settings")
    assert "Eva Nová" in home.text
    assert 'action="/sign-out"' in home.text


def test_section_6_5_pages_are_not_kept_by_the_browser(client: Client, sign_in: SignIn):
    sign_in()
    for path in ("/", "/no-such-page"):
        response: Any = client.get(path)
        assert response["Cache-Control"] == "no-store"


def test_section_6_5_sign_in_works_while_the_bank_is_not_ready(client: Client, sign_in: SignIn):
    assert ensure_app_state().is_ready is False
    sign_in()
    assert is_signed_in(client)


def test_healthz_makes_no_query_even_with_a_cookie(
    sign_in: SignIn, client: Client, django_assert_num_queries: Any
):
    sign_in()
    for browser in (Client(), client, browser_with("x" * 32)):
        with django_assert_num_queries(0):
            response: Any = browser.get("/healthz")
        assert response.content == b"ok"


# The session


def test_section_6_3_cookie_flags(client: Client, sign_in: SignIn):
    sign_in()
    morsel = client.cookies["sessionid"]
    assert morsel["httponly"] is True
    assert morsel["samesite"] == "Lax"
    assert morsel["max-age"] == 2_592_000
    assert not morsel["secure"]


def test_section_6_3_cookie_changes_on_every_sign_in(client: Client, sign_in: SignIn):
    sign_in()
    first = cookie(client)
    sign_in()
    second = cookie(client)
    assert first != second
    assert is_signed_in(browser_with(second))
    assert not is_signed_in(browser_with(first))
    assert Session.objects.count() == 1


def test_section_6_3_each_request_renews_the_session(client: Client, sign_in: SignIn):
    sign_in()
    soon = timezone.now() + timedelta(minutes=1)
    Session.objects.update(expire_date=soon)
    client.get("/")
    renewed = Session.objects.get().expire_date
    assert renewed > timezone.now() + timedelta(days=29, hours=23)


def test_section_6_3_inactive_session_ends(client: Client, sign_in: SignIn):
    sign_in()
    Session.objects.update(expire_date=timezone.now() - timedelta(seconds=1))
    assert not is_signed_in(client)


def test_section_6_3_sign_in_deletes_expired_sessions(sign_in: SignIn):
    sign_in(browser=Client())
    Session.objects.update(expire_date=timezone.now() - timedelta(seconds=1))
    sign_in()
    assert Session.objects.count() == 1


def test_section_6_3_absolute_maximum(client: Client, sign_in: SignIn, clock: FakeClock):
    sign_in()
    for _ in range(89):
        clock.advance(DAY)
        assert is_signed_in(client)
    clock.set(T + 90 * DAY - 1)
    assert is_signed_in(client)
    clock.advance(1)
    assert not is_signed_in(client)
    assert not Session.objects.exists()


def test_section_6_3_unlocking_does_not_extend_the_session(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    clock.set(T + 89 * DAY)
    unlocked: Any = client.post("/unlock", {"password": PASSWORD})
    assert unlocked.status_code == 302
    clock.set(T + 90 * DAY - 1)
    assert is_signed_in(client)
    clock.advance(1)
    assert not is_signed_in(client)


def test_section_6_3_sign_out(client: Client, sign_in: SignIn):
    sign_in()
    old = cookie(client)
    refused: Any = client.get("/sign-out")
    assert refused.status_code == 405
    assert is_signed_in(client)
    response: Any = client.post("/sign-out")
    assert (response.status_code, response["Location"]) == (302, "/sign-in")
    assert not Session.objects.exists()
    assert not is_signed_in(client)
    assert not is_signed_in(browser_with(old))


def test_section_6_8_reset_ends_the_sessions(client: Client, sign_in: SignIn, clock: FakeClock):
    """Django compares the session with the account's current password hash."""
    sign_in()
    assert is_signed_in(client)
    ParentAccounts(clock).reset_password("eva", NEW_PASSWORD, NEW_PASSWORD)
    assert not is_signed_in(client)
    sign_in(NEW_PASSWORD)
    assert is_signed_in(client)


def test_section_6_3_unknown_cookie_stores_no_session(client: Client, eva: ParentAccount):
    """Otherwise anyone on the network could fill the database."""
    for path in ("/", "/sign-in", "/no-such-page"):
        browser_with("x" * 32).get(path)
    browser_with("x" * 32).get("/", headers={"host": "elsewhere.example"})
    assert not Session.objects.exists()


def test_section_6_2_database_has_no_usable_session(client: Client, sign_in: SignIn):
    sign_in()
    client.get("/")
    key = cookie(client)
    with connection.cursor() as cursor:
        for table in connection.introspection.table_names(cursor):
            cursor.execute(f'SELECT * FROM "{table}"')  # noqa: S608 - names from the database
            assert key not in repr(cursor.fetchall()), table
    stored = Session.objects.get().session_key
    assert re.fullmatch("[0-9a-f]{40}", stored)
    assert not is_signed_in(browser_with(stored))
    assert is_signed_in(client)


# Passwords


def test_section_6_6_wrong_name_and_wrong_password_look_the_same(sign_in: SignIn):
    responses = [sign_in(WRONG), sign_in(name="adam"), sign_in(name="x" * 500)]
    messages = [
        re.findall(r'<div class="banner error" role="alert">.*?</div>', r.text, re.S)
        for r in responses
    ]
    assert messages[0]
    assert messages[0] == messages[1] == messages[2]
    for response in responses:
        assert response.status_code == 200
        assert WRONG not in response.text
        assert PASSWORD not in response.text


def test_section_6_6_locked_sign_in(client: Client, sign_in: SignIn, clock: FakeClock):
    for _ in range(4):
        assert "minute" not in sign_in(WRONG).text
    assert "15 minutes" in sign_in(WRONG).text
    clock.advance(1)
    assert "15 minutes" in sign_in().text
    clock.advance(14 * MINUTE - 1)
    assert "1 minute." in sign_in().text
    assert not is_signed_in(client)
    clock.advance(MINUTE)
    sign_in()
    assert is_signed_in(client)


def test_section_6_6_django_authenticate_cannot_bypass_the_lock(eva: ParentAccount):
    assert authenticate(sign_in_name="eva", password=PASSWORD) is None
    assert authenticate(username="eva", password=PASSWORD) is None


# Where the browser goes


@pytest.mark.parametrize("target", ["/profiles?sort=name", "/"])
def test_sign_in_returns_to_the_page_asked_for(sign_in: SignIn, target: str):
    assert sign_in(url=f"/sign-in?next={target}")["Location"] == target


@pytest.mark.parametrize(
    "target",
    [
        "https://example.org/",
        "//example.org",
        "/\\example.org",
        "///example.org",
        "/%09/example.org",
        "http://testserver/",
        "javascript:alert(1)",
        "profiles",
        "",
    ],
)
def test_sign_in_ignores_a_foreign_next(sign_in: SignIn, target: str):
    assert sign_in(url=f"/sign-in?next={target}")["Location"] == "/"


def test_sign_out_after_the_session_ended_does_not_come_back(client: Client, sign_in: SignIn):
    """`/sign-out` has no page to show, so signing in again must not lead there."""
    response: Any = client.post("/sign-out")
    assert sign_in(url=response["Location"])["Location"] == "/"


# CSRF


def test_nfr_2_3_sign_in_needs_a_csrf_token(sign_in: SignIn):
    client = Client(enforce_csrf_checks=True)
    refused = sign_in(url="/sign-in?next=/profiles", browser=client)
    assert refused.status_code == 403
    assert 'href="/sign-in?next=/profiles"' in refused.text
    assert "CSRF" not in refused.text
    assert not Session.objects.exists()

    client.get("/sign-in")
    accepted: Any = client.post(
        "/sign-in",
        {
            "sign_in_name": "eva",
            "password": PASSWORD,
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        },
    )
    assert accepted.status_code == 302


def test_nfr_2_3_refused_sign_out_links_to_the_home_page(sign_in: SignIn):
    client = Client(enforce_csrf_checks=True)
    refused: Any = client.post("/sign-out")
    assert refused.status_code == 403
    assert 'href="/"' in refused.text
