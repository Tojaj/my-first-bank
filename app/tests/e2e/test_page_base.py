"""Static files, the content policy, HTMX and the common parts of a page (issue #149)."""

import hashlib
import json
import re
from html import unescape
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db import OperationalError, connection
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.template import Context, Template
from django.test import Client
from django.urls import include, path

from domain.clock import FakeClock
from persistence.models import ParentAccount
from tests.e2e.conftest import PASSWORD, SignIn, T
from tests.e2e.test_access import paths_of_the_app
from tests.e2e.test_bank_pages import without_look
from tests.unit.test_site import build_site

WEB = Path(settings.APP_DIR) / "web"
TEMPLATES = sorted((WEB / "templates").rglob("*.html"))
HTMX = {"HX-Request": "true"}
POLICY = {
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self'",
    "font-src 'self'",
    "connect-src 'self'",
    "form-action 'self'",
    "base-uri 'none'",
    "frame-ancestors 'none'",
}


def forbidden(request: HttpRequest) -> HttpResponse:
    raise PermissionDenied


def moved(request: HttpRequest, status: int) -> HttpResponse:
    response = HttpResponseRedirect("/settings?a=1", status=status)
    response.set_cookie("kept", "yes")
    return response


# The app with two views more, for what no page of it does yet.
urlpatterns = [
    path("forbidden", forbidden),
    path("moved/<int:status>", moved),
    path("", include("mfb.urls")),
]


def policy(response: Any) -> set[str]:
    return set(response.headers["Content-Security-Policy"].split("; "))


# Static files


@pytest.mark.parametrize(
    ("name", "content_type"),
    [
        ("app.css", "text/css"),
        ("htmx.min.js", "text/javascript"),
        ("fonts/plus-jakarta-sans-latin-wght-normal.woff2", "font/woff2"),
        ("icons/select.svg", "image/svg+xml"),
    ],
)
def test_nfr_1_1_static_files_need_no_session(name: str, content_type: str):
    """This test may not use the database, so a query would fail it."""
    browser = Client()
    browser.cookies["sessionid"] = "x" * 32
    response: Any = browser.get(f"/static/web/{name}")
    assert response.status_code == 200
    assert response["Content-Type"].startswith(content_type)
    assert b"".join(response.streaming_content) == (WEB / "static/web" / name).read_bytes()
    assert "Access-Control-Allow-Origin" not in response
    assert not response.cookies


@pytest.mark.django_db
def test_nfr_1_1_static_files_store_no_session(client: Client):
    client.get("/static/web/app.css")
    client.get("/static/web/no-such-file.css")
    assert not Session.objects.exists()


def test_nfr_1_1_htmx_is_the_recorded_file():
    record = (WEB / "static/web/htmx.min.js.txt").read_text(encoding="utf-8")
    [recorded] = re.findall(r"^SHA-256: ([0-9a-f]{64})$", record, re.M)
    content = (WEB / "static/web/htmx.min.js").read_bytes()
    assert hashlib.sha256(content).hexdigest() == recorded
    [version] = re.findall(r"^Version: (\S+)$", record, re.M)
    assert f'version:"{version}"'.encode() in content


# Content policy


@pytest.mark.django_db
def test_nfr_1_1_policy_on_every_page(client: Client, sign_in: SignIn):
    sign_in()
    for url in [*paths_of_the_app(), "/no-such-page"]:
        for browser in (Client(), client):
            assert policy(browser.get(url)) == POLICY, url
            assert policy(browser.post(url)) == POLICY, url
        sign_in()  # some of the addresses end the session
    assert policy(client.get("/", headers={"host": "elsewhere.example"})) == POLICY


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.name)
def test_nfr_1_1_policy_blocks_nothing_in_a_template(template: Path):
    text = template.read_text(encoding="utf-8")
    inline = r"\bstyle=|<style|\son\w+=|hx-on|javascript:|<script(?![^>]*\ssrc=)"
    assert not re.findall(inline, text)
    # HTMX only reads; every write is an ordinary form.
    assert not re.findall(r"hx-(?:post|put|patch|delete)", text)
    # Nothing is loaded from the internet.
    assert not re.findall(r"""(?:src|href)=["'](?:https?:)?//""", text)


# HTMX


@pytest.mark.django_db
def test_nfr_1_1_htmx_keeps_no_page_in_the_browser(client: Client, sign_in: SignIn):
    sign_in()
    page = client.get("/").content.decode()
    [config] = re.findall(r"<meta name=\"htmx-config\" content='(.*?)'>", page)
    assert json.loads(unescape(config)) == {
        "historyCacheSize": 0,
        "refreshOnHistoryMiss": True,
        "includeIndicatorStyles": False,
        "allowEval": False,
        "selfRequestsOnly": True,
    }
    assert '<script src="/static/web/htmx.min.js" defer></script>' in page
    assert '<link rel="stylesheet" href="/static/web/app.css">' in page


@pytest.mark.django_db
def test_nfr_1_1_expired_session_leaves_the_fragment(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    clock.set(T + 90 * 24 * 60 * 60_000)
    response: Any = client.get("/settings", headers=HTMX)
    assert (response.status_code, response.content) == (204, b"")
    assert response["HX-Redirect"] == "/sign-in?next=/settings"
    assert "Location" not in response
    # Without HTMX it stays an ordinary redirect.
    response = client.get("/settings")
    assert (response.status_code, response["Location"]) == (302, "/sign-in?next=/settings")
    assert "HX-Redirect" not in response


@pytest.mark.django_db
@pytest.mark.urls(__name__)
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_nfr_1_1_every_redirect_leaves_the_fragment(client: Client, sign_in: SignIn, status: int):
    sign_in()
    response: Any = client.get(f"/moved/{status}", headers=HTMX)
    assert (response.status_code, response["HX-Redirect"]) == (204, "/settings?a=1")
    assert response.cookies["kept"].value == "yes"
    assert response["Cache-Control"] == "no-store"


@pytest.mark.django_db
def test_nfr_1_1_htmx_request_without_a_redirect_is_unchanged(client: Client, sign_in: SignIn):
    sign_in()
    response = client.get("/settings", headers=HTMX)
    assert response.status_code == 200
    assert "HX-Redirect" not in response


# Header and settings


def header(response: Any) -> str:
    [found] = re.findall(r'<header class="top[ "].*?</header>', response.content.decode(), re.S)
    return found


def is_unlocked(shown: str) -> bool:
    """Whether it is the dark bar, which has always the text and the button too."""
    dark = '<header class="top unlocked"' in shown
    assert ("Unlocked for parents" in shown) == dark
    assert not dark or 'action="/lock"' in shown
    return dark


@pytest.mark.django_db
def test_section_7_header_locks_and_unlocks(client: Client, sign_in: SignIn):
    sign_in()
    for url in ("/", "/settings", "/accounts/new"):
        shown = header(client.get(url))
        assert is_unlocked(shown), url
        assert "My First Bank" not in shown
    client.post("/lock")
    for url in ("/", "/settings", "/accounts/new"):
        shown = header(client.get(url))
        assert not is_unlocked(shown), url
        assert '<a href="/">My First Bank</a>' in shown
        assert 'action="/unlock"' in shown
        assert 'action="/lock"' not in shown


@pytest.mark.django_db
def test_section_7_unlocked_header_says_where_its_link_leads(client: Client, sign_in: SignIn):
    sign_in()
    [link] = re.findall(r'<a href="/"[^>]*>.*?</a>', header(client.get("/settings")), re.S)
    assert "Unlocked for parents" in link
    assert '<span class="sr">, home page</span>' in link


@pytest.mark.django_db
def test_section_7_error_page_keeps_its_header(client: Client, sign_in: SignIn):
    sign_in()
    shown = header(client.get("/no-such-page"))
    assert '<a href="/">My First Bank</a>' in shown
    assert 'action="/lock"' in shown
    assert not is_unlocked(shown)


@pytest.mark.django_db
def test_section_7_no_header_buttons_on_the_setup_page(client: Client, clock: FakeClock):
    assert "<button" not in header(client.get("/setup"))


@pytest.mark.django_db
def test_section_7_no_header_buttons_where_a_password_is_asked(client: Client, sign_in: SignIn):
    sign_in()
    for locked in (False, True):
        if locked:
            client.post("/lock")
        for url in ("/sign-in", "/unlock"):
            assert "<button" not in header(client.get(url))
    assert "<button" not in header(Client().get("/no-such-page"))


@pytest.mark.django_db
def test_section_7_settings_page(server: None, client: Client, sign_in: SignIn, clock: FakeClock):
    sign_in()
    assert 'href="/settings"' in client.get("/").content.decode()
    clock.advance(4 * 60_000)
    page = client.get("/settings").content.decode()
    assert "<h1>Settings</h1>" in page
    assert "Signed in as Eva Nová." in page
    assert "11 more minutes" in page
    assert 'action="/sign-out"' in page
    assert re.findall(r'<li><a href="([^"]*)"', page) == [
        "https://tojaj.github.io/my-first-bank/en/parents-guide/",
        "/export",
        "/import",
        "/accounts/new",
        "/account/password",
        "/delete-bank",
    ]
    client.post("/lock")
    page = client.get("/settings").content.decode()
    assert "Child view" in page
    assert "more minute" not in page


@pytest.mark.parametrize("locked", [False, True], ids=["unlocked", "locked"])
@pytest.mark.parametrize(
    ("language", "source", "text", "warning"),
    [
        (
            "en",
            "docs/parents-guide.md",
            "Guide for parents",
            "Opens on the internet, in a new tab.",
        ),
        (
            "cs",
            "docs/pruvodce.md",
            "Průvodce pro rodiče",
            "Otevře se na internetu v nové kartě.",
        ),
    ],
)
@pytest.mark.django_db
def test_loc_003_settings_link_to_the_guide(
    client: Client,
    sign_in: SignIn,
    settings: Any,
    language: str,
    source: str,
    text: str,
    warning: str,
    locked: bool,
):
    settings.LANGUAGE_CODE = language
    sign_in()
    if locked:
        client.post("/lock")
    page = client.get("/settings").content.decode()
    [(attributes, shown)] = re.findall(r'<a (href="https:[^>]*)>(.*?)</a>', page, re.S)
    # The address that `make site` gives to the guide of this language.
    address = build_site.SITE_URL + build_site.BY_SOURCE[source].address
    assert f'href="{address}"' in attributes
    assert 'target="_blank"' in attributes
    assert 'rel="noopener noreferrer"' in attributes
    assert text in shown
    assert warning in shown


# Form fields


@pytest.mark.django_db
def test_section_7_7_field_names_its_help_and_error(client: Client, sign_in: SignIn):
    sign_in()
    page = client.post("/accounts/new", {"sign_in_name": "adam"}).content.decode()
    assert '<label for="id_new_password">' in page
    [field] = re.findall(r'<input[^>]* name="new_password"[^>]*>', page)
    assert 'aria-describedby="id_new_password_helptext id_new_password_error"' in field
    assert 'aria-invalid="true"' in field
    for part in ("helptext", "error"):
        assert page.count(f'id="id_new_password_{part}"') == 1


# Shared parts


@pytest.mark.django_db
def test_section_7_text_inside_a_part_is_escaped(client: Client, sign_in: SignIn):
    sign_in()
    new = {"sign_in_name": "adam", "display_name": "<b>Adam</b>"}
    passwords = dict.fromkeys(("new_password", "confirmation", "own_password"), PASSWORD)
    page = client.post("/accounts/new", new | passwords, follow=True).content.decode()
    assert (
        '<div class="banner ok" role="status"><p>&lt;b&gt;Adam&lt;/b&gt; can sign in now.</p></div>'
        in without_look(page)
    )


@pytest.mark.django_db
def test_section_7_refused_step_is_a_warning(client: Client, sign_in: SignIn):
    sign_in()
    client.post("/lock")
    page = client.post("/accounts/new", follow=True).content.decode()
    assert '<div class="banner error" role="alert"><p>Nothing was saved. Unlock' in without_look(
        page
    )


@pytest.mark.parametrize("name", ["card", "message", "warning", "buttons"])
def test_section_7_every_part_escapes_a_value(name: str):
    source = f"{{% load parts %}}{{% {name} %}}{{{{ typed }}}}{{% end{name} %}}"
    page = Template(source).render(Context({"typed": "<b>Lego</b>"}))
    assert "&lt;b&gt;Lego&lt;/b&gt;" in page
    assert "<b>" not in page


def test_section_7_card_escapes_its_heading():
    source = "{% load parts %}{% card typed %}content{% endcard %}"
    page = Template(source).render(Context({"typed": "<b>Lego</b>"}))
    assert "<h2>&lt;b&gt;Lego&lt;/b&gt;</h2>" in page


# Error pages


@pytest.mark.django_db
@pytest.mark.urls(__name__)
@pytest.mark.parametrize(
    ("url", "status", "text"),
    [
        ("/no-such-page", 404, "This page does not exist."),
        ("/forbidden", 403, "This is not allowed."),
    ],
)
def test_section_7_8_error_pages(client: Client, sign_in: SignIn, url: str, status: int, text: str):
    sign_in()
    response = client.get(url)
    assert response.status_code == status
    assert text in response.content.decode()
    assert '<a href="/">My First Bank</a>' in header(response)


@pytest.mark.django_db
def test_section_7_8_error_page_of_a_request_that_makes_no_sense(client: Client, sign_in: SignIn):
    sign_in()
    responses = [
        client.post("/export", {"action": "other"}),
        client.get("/", headers={"host": "elsewhere.example"}),
    ]
    for response in responses:
        assert response.status_code == 400
        assert "Nothing was saved." in response.content.decode()
        assert '<a href="/">My First Bank</a>' in header(response)


def test_section_7_8_error_page_with_a_broken_database(
    monkeypatch: pytest.MonkeyPatch,
):
    def broken() -> None:
        raise OperationalError("disk I/O error")

    monkeypatch.setattr(connection, "ensure_connection", broken)
    browser = Client(raise_request_exception=False)
    browser.cookies["sessionid"] = "x" * 32
    response = browser.get("/")
    assert response.status_code == 500
    page = response.content.decode()
    assert "Something went wrong" in page
    assert "disk I/O" not in page
    assert '<a href="/">My First Bank</a>' in header(response)


def test_section_7_8_error_pages_in_czech(
    czech: None, monkeypatch: pytest.MonkeyPatch, eva: ParentAccount
):
    page = Client().get("/no-such-page").content.decode()
    assert '<html lang="cs">' in page
    assert "Tato stránka neexistuje." in page
