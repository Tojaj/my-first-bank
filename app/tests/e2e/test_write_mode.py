"""Write mode, child view and the fresh password check (issue #110, spec section 6)."""

import re
from collections import Counter
from typing import Any

import pytest
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.models import Session
from django.http import HttpRequest, HttpResponse
from django.test import Client
from django.urls import include, path

from domain.clock import FakeClock
from persistence.models import ParentAccount
from persistence.sessions import SessionStore
from tests.e2e.conftest import PASSWORD, SignIn, T
from web.decorators import fresh_password_required
from web.session import saved

pytestmark = [pytest.mark.django_db, pytest.mark.urls(__name__)]

MINUTE = 60_000
WRONG = "wrong horse battery"
NOTHING_SAVED = "Nothing was saved"

# Which of the views below ran, and how often.
calls: Counter[str] = Counter()


def deposit(request: HttpRequest) -> HttpResponse:
    """A form page like those of M5: GET shows it, a write is saved unless `invalid` is sent."""
    calls[f"{request.method} deposit"] += 1
    if request.method == "GET" or "invalid" in request.POST:
        return HttpResponse(b"the form")
    return saved(request, "/deposit")


@fresh_password_required
def export(request: HttpRequest) -> HttpResponse:
    calls[f"{request.method} export"] += 1
    return HttpResponse(b"the export")


urlpatterns = [
    path("deposit", deposit),
    # Before those of the app, which has a page at the same address.
    path("export", export),
    path("", include("mfb.urls")),
]


@pytest.fixture(autouse=True)
def no_calls() -> None:
    calls.clear()


def is_refused(response: Any, page: str) -> bool:
    if response.status_code != 303:
        return False
    assert response["Location"] == f"/unlock?next={page}"
    return True


def can_save(client: Client) -> bool:
    """Try to save a change, which restarts the 15 minutes if it succeeds."""
    before = calls["POST deposit"]
    refused = is_refused(client.post("/deposit"), "/deposit")
    assert calls["POST deposit"] == before + (not refused)
    return not refused


def can_submit(client: Client) -> bool:
    """Whether the view runs for a form that it then refuses."""
    return not is_refused(client.post("/deposit", {"invalid": "1"}), "/deposit")


def can_export(client: Client, method: str = "get") -> bool:
    before = calls.total()
    refused = is_refused(getattr(client, method)("/export"), "/export")
    assert calls.total() == before + (not refused)
    return not refused


def unlock(client: Client, password: str = PASSWORD, url: str = "/unlock") -> Any:
    return client.post(url, {"password": password})


# How long write mode lasts


def test_section_6_4_write_allowed_for_15_minutes(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    clock.set(T + 900_000)
    assert can_submit(client)
    clock.set(T + 900_001)
    assert not can_submit(client)


def test_section_6_4_browsing_does_not_extend(client: Client, sign_in: SignIn, clock: FakeClock):
    sign_in()
    for _ in range(15):
        clock.advance(MINUTE)
        assert client.get("/deposit").status_code == 200
        assert can_submit(client)
    clock.advance(1)
    assert not can_submit(client)


def test_section_6_4_saved_change_extends(client: Client, sign_in: SignIn, clock: FakeClock):
    sign_in()
    clock.set(T + 600_000)
    assert can_save(client)
    clock.set(T + 1_500_000)
    assert can_submit(client)
    clock.advance(1)
    assert not can_submit(client)


def test_section_6_4_one_hour_maximum(client: Client, sign_in: SignIn, clock: FakeClock):
    sign_in()
    for _ in range(6):
        clock.advance(10 * MINUTE)
        assert can_save(client)
    assert clock.now_utc_ms() == T + 3_600_000
    clock.advance(1)
    assert not can_save(client)
    unlock(client)
    assert can_save(client)


def test_section_6_4_unlock_starts_a_new_period(client: Client, sign_in: SignIn, clock: FakeClock):
    sign_in()
    clock.set(T + 40 * MINUTE)
    unlock(client)
    clock.advance(15 * MINUTE)
    assert can_save(client)
    clock.advance(15 * MINUTE)
    assert can_save(client)  # 70 minutes after signing in
    clock.advance(15 * MINUTE + 1)
    assert not can_save(client)


def test_section_6_4_unlock_forgets_the_last_saved_change(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    """A change saved before the clock was set back would otherwise look like the future."""
    sign_in()
    clock.advance(10 * MINUTE)
    assert can_save(client)
    clock.set(T)
    assert not can_save(client)
    unlock(client)
    assert can_save(client)


def test_section_6_4_clock_set_back_ends_write_mode(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    clock.set(T - MINUTE)
    assert not can_save(client)
    assert client.get("/deposit").status_code == 200


# Locking


def test_section_6_4_manual_lock(client: Client, sign_in: SignIn):
    sign_in()
    assert can_save(client)
    cookie = client.cookies["sessionid"].value
    response: Any = client.post("/lock")
    assert (response.status_code, response["Location"]) == (302, "/")
    assert not can_save(client)
    assert not can_export(client)
    assert client.get("/deposit").status_code == 200  # still signed in
    # Under a new key, see test_section_6_5_page_open_during_locking_does_not_undo_it.
    assert client.cookies["sessionid"].value != cookie
    assert not SessionStore(cookie).exists(cookie)


def test_section_6_4_lock_needs_a_post(client: Client, sign_in: SignIn):
    sign_in()
    assert client.get("/lock").status_code == 405
    assert can_save(client)


def test_section_6_5_sign_out_and_sign_in_work_in_child_view(client: Client, sign_in: SignIn):
    sign_in()
    client.post("/lock")
    assert client.post("/lock").status_code == 302
    assert client.post("/sign-out").status_code == 302
    sign_in()
    assert can_save(client)
    client.post("/lock")
    sign_in()
    assert can_save(client)


# What the guard covers


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_section_6_4_unmarked_view_is_protected(client: Client, sign_in: SignIn, method: str):
    sign_in()
    client.post("/lock")
    assert is_refused(getattr(client, method)("/deposit"), "/deposit")
    assert not calls
    unlock(client)
    assert not is_refused(getattr(client, method)("/deposit"), "/deposit")
    assert calls == {f"{method.upper()} deposit": 1}


def test_section_6_5_anonymous_write_leads_to_sign_in(client: Client, eva: ParentAccount):
    response: Any = client.post("/deposit")
    assert (response.status_code, response["Location"]) == (302, "/sign-in?next=/deposit")
    assert client.get("/unlock").status_code == 302
    assert client.post("/export").status_code == 302
    assert not calls


def test_section_6_4_fresh_password(client: Client, sign_in: SignIn, clock: FakeClock):
    sign_in()
    clock.set(T + 300_000)
    assert can_export(client)
    assert can_export(client, "post")
    clock.set(T + 300_001)
    assert can_save(client)
    assert not can_export(client)
    assert not can_export(client, "post")
    assert can_save(client)
    response = unlock(client, url="/unlock?next=/export")
    assert response["Location"] == "/export"
    assert can_export(client)


# Unlocking


def test_section_6_5_refused_write_is_not_repeated(client: Client, sign_in: SignIn):
    sign_in()
    client.post("/lock")
    page: Any = client.post("/deposit?child=1&from=home", {"amount": "100"}, follow=True)
    [(url, status)] = page.redirect_chain
    assert status == 303
    assert NOTHING_SAVED in page.text
    response = unlock(client, url=url)
    assert (response.status_code, response["Location"]) == (302, "/deposit?child=1&from=home")
    assert not calls
    client.get(response["Location"])
    assert calls == {"GET deposit": 1}


def test_section_6_4_unlock_page_asks_only_for_the_password(client: Client, sign_in: SignIn):
    sign_in()
    client.post("/lock")
    page: Any = client.get("/unlock")
    assert re.findall(r'<input[^>]* name="(\w+)"', page.text) == ["csrfmiddlewaretoken", "password"]
    assert NOTHING_SAVED not in page.text
    assert unlock(client)["Location"] == "/"


@pytest.mark.parametrize(
    "target",
    ["https://example.org/", "//example.org", "http://[", "/lock", "/sign-out", "/unlock", ""],
)
def test_section_6_4_unlock_ignores_an_unusable_next(client: Client, sign_in: SignIn, target: str):
    sign_in()
    assert unlock(client, url=f"/unlock?next={target}")["Location"] == "/"


def test_section_6_6_unlock_attempts_lock_the_account(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    client.post("/lock")
    for _ in range(4):
        page = unlock(client, WRONG)
        assert page.status_code == 200
        assert "The password is wrong." in page.text
        assert WRONG not in page.text
    assert "15 minutes" in unlock(client, WRONG).text
    assert "15 minutes" in unlock(client).text
    assert "15 minutes" in sign_in(browser=Client()).text
    assert client.get("/").status_code == 200
    assert not can_save(client)
    clock.advance(15 * MINUTE)
    unlock(client)
    assert can_save(client)


def test_section_6_4_wrong_password_keeps_write_mode(client: Client, sign_in: SignIn):
    sign_in()
    unlock(client, WRONG)
    assert can_save(client)


def test_section_6_4_unlock_survives_a_stronger_hash(
    client: Client, eva: ParentAccount, sign_in: SignIn, monkeypatch: pytest.MonkeyPatch
):
    """Django stores a new hash on verification when its Argon2 parameters have changed."""
    from django.contrib.auth.hashers import Argon2PasswordHasher

    sign_in()
    monkeypatch.setattr(Argon2PasswordHasher, "time_cost", Argon2PasswordHasher.time_cost + 1)
    unlock(client)
    assert can_save(client)
    assert client.get("/").status_code == 200


def test_nfr_2_3_lock_and_unlock_need_a_csrf_token(eva: ParentAccount, sign_in: SignIn):
    browser = Client(enforce_csrf_checks=True)
    browser.get("/sign-in")
    token = browser.cookies["csrftoken"].value
    browser.post(
        "/sign-in", {"sign_in_name": "eva", "password": PASSWORD, "csrfmiddlewaretoken": token}
    )
    refused: Any = browser.post("/lock")
    assert refused.status_code == 403
    assert 'href="/"' in refused.text
    assert unlock(browser).status_code == 403


# What the pages show


def test_section_6_4_settings_show_write_mode(client: Client, sign_in: SignIn, clock: FakeClock):
    sign_in()
    page: Any = client.get("/settings")
    assert "15 more minutes" in page.text
    assert 'action="/lock"' in page.text
    assert 'action="/unlock"' not in page.text
    clock.advance(1)
    assert "15 more minutes" in client.get("/settings").content.decode()
    clock.set(T + 14 * MINUTE)
    assert "1 more minute." in client.get("/settings").content.decode()
    clock.set(T + 15 * MINUTE)
    assert "1 more minute." in client.get("/settings").content.decode()
    clock.advance(1)
    page = client.get("/settings")
    assert "more minute" not in page.text
    assert 'action="/unlock"' in page.text
    assert 'action="/lock"' not in page.text


def test_section_6_4_remaining_minutes_respect_the_hour(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    for _ in range(5):
        clock.advance(10 * MINUTE)
        assert can_save(client)
    assert "10 more minutes" in client.get("/settings").content.decode()


def test_section_6_5_page_open_during_locking_does_not_undo_it(client: Client, sign_in: SignIn):
    """Requests run in parallel, and each stores the whole session at its end."""
    sign_in()
    slow = SessionStore(client.cookies["sessionid"].value)
    assert "password_authenticated_at" in slow  # read before the lock, stored after it
    client.post("/lock")
    with pytest.raises(UpdateError):
        slow.save()
    assert is_refused(client.post("/deposit"), "/deposit")
    assert client.get("/").status_code == 200  # still signed in


# The header, which a page left open asks for again


def next_check(header: str) -> int:
    """After how many seconds the page asks for the header; 0 if it does not."""
    found = re.findall(r'hx-trigger="every (\d+)s, ', header)
    assert ('hx-get="/header"' in header) == bool(found)
    return int(found[0]) if found else 0


def test_section_6_4_header_is_checked_when_write_mode_ends(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    page: Any = client.get("/settings")
    assert next_check(page.text) == 901
    # One minute before the end, a change is saved elsewhere.
    clock.set(T + 14 * MINUTE)
    assert next_check(client.get("/header").content.decode()) == 61
    assert can_save(client)
    clock.set(T + 15 * MINUTE + 1000)
    header = client.get("/header").content.decode()
    assert "Unlocked for parents" in header
    assert next_check(header) == 840
    clock.advance(840_000)
    header = client.get("/header").content.decode()
    assert header.lstrip().startswith('<header class="top">')
    assert 'action="/unlock"' in header
    assert next_check(header) == 0


def test_section_6_4_header_check_comes_after_the_last_moment(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    for left_ms in (0, 1, 999, 1000, 1001):
        clock.set(T + 15 * MINUTE - left_ms)
        seconds = next_check(client.get("/header").content.decode())
        assert left_ms < seconds * 1000 <= left_ms + 1000


def test_section_6_3_header_check_extends_nothing(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    before = Session.objects.values().get()
    clock.advance(10 * MINUTE)
    response = client.get("/header")
    assert "sessionid" not in response.cookies
    assert response["Cache-Control"] == "no-store"
    assert Session.objects.values().get() == before
    # An ordinary page does extend the session, so the comparison above means something.
    client.get("/settings")
    assert Session.objects.values().get() != before
    clock.advance(5 * MINUTE + 1)
    assert not can_save(client)


def test_section_6_5_header_after_signing_out_elsewhere(client: Client, sign_in: SignIn):
    """The page stays, so that nothing typed in it is lost, but it is no longer unlocked."""
    sign_in()
    client.post("/sign-out")
    response: Any = client.get("/header", headers={"HX-Request": "true"})
    assert response.status_code == 200
    assert '<a href="/">My First Bank</a>' in response.text
    assert "<button" not in response.text
