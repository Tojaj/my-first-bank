"""The setup page and the account pages (issue #111, spec sections 5 and 6)."""

import re
from typing import Any

import pytest
from django.test import Client
from pytest_django import Settings

from domain.clock import FakeClock
from domain.errors import AccountsExist
from persistence.accounts import ParentAccounts
from persistence.models import BankConfiguration, ParentAccount
from tests.e2e.conftest import PASSWORD, SignIn, T
from tests.e2e.test_children_and_envelopes import submit as submit_form

pytestmark = pytest.mark.django_db

MINUTE = 60_000
DAY = 24 * 60 * MINUTE
CODE = "k3-long-random-code"
WRONG = "wrong horse battery"
NEW_PASSWORD = "purple tractor lullaby"  # noqa: S105 - test data
NOTHING_SAVED = "Nothing was saved."
NOT_CHANGED = "The password was not changed."


@pytest.fixture(autouse=True)
def without_setup_code(settings: Settings) -> None:
    settings.SETUP_CODE = ""


def set_up(client: Client, **changed: str) -> Any:
    """Submit the setup page, by default correctly for an installation without a code."""
    return client.post("/setup", new_account("eva", "Eva Nová", **changed))


def add_parent(client: Client, **changed: str) -> Any:
    """Submit the page of another parent, by default correctly for Eva."""
    data = new_account("adam", "Adam Nový", own_password=PASSWORD) | changed
    return client.post("/accounts/new", data)


def new_account(sign_in_name: str, display_name: str, /, **changed: str) -> dict[str, str]:
    return {
        "sign_in_name": sign_in_name,
        "display_name": display_name,
        "new_password": PASSWORD,
        "confirmation": PASSWORD,
        **changed,
    }


def change_password(client: Client, **changed: str) -> Any:
    data = {
        "current_password": PASSWORD,
        "new_password": NEW_PASSWORD,
        "confirmation": NEW_PASSWORD,
        **changed,
    }
    return client.post("/account/password", data)


def is_signed_in(client: Client) -> bool:
    return client.get("/").status_code == 200


def in_write_mode(client: Client) -> bool:
    page: Any = client.get("/")
    return 'action="/lock"' in page.text


def goes_to(response: Any, url: str) -> bool:
    return (response.status_code, response.headers.get("Location")) == (302, url)


def field_errors(page: Any) -> dict[str, str]:
    """The text of each error by the name of its field, as the browser shows it."""
    assert page.status_code == 200
    return dict(
        re.findall(r'<ul class="errorlist" id="id_(\w+)_error"><li>(.*?)</li></ul>', page.text)
    )


# First parent


def test_section_6_10_first_parent_without_a_code(client: Client, clock: FakeClock):
    page: Any = client.get("/", follow=True)
    assert [url for url, _ in page.redirect_chain] == ["/sign-in?next=/", "/setup"]
    # Below the heading; the form that chooses the language is above it.
    form = page.text.split("<h1>")[1]
    assert re.findall(r'<input[^>]* name="(\w+)"', form) == [
        "csrfmiddlewaretoken",
        "sign_in_name",
        "display_name",
        "new_password",
        "confirmation",
    ]
    assert goes_to(set_up(client), "/bank/setup")
    settings_page: Any = client.get("/settings")
    assert "Eva Nová" in settings_page.text
    assert goes_to(add_parent(client), "/")
    assert ParentAccount.objects.count() == 2


def test_section_6_10_setup_code(client: Client, clock: FakeClock, settings: Settings):
    settings.SETUP_CODE = CODE
    page: Any = client.get("/setup")
    assert 'name="setup_code"' in page.text
    assert CODE not in page.text
    # The other fields are wrong too, but a stranger learns only about the code.
    for changed in ({}, {"setup_code": ""}, {"setup_code": "wrong"}, {"setup_code": "kód"}):
        page = set_up(client, confirmation=WRONG, display_name="", **changed)
        assert list(field_errors(page)) == ["setup_code"]
        assert NOTHING_SAVED in page.text
        assert 'value="eva"' in page.text
        assert PASSWORD not in page.text
        assert not goes_to(set_up(client, **changed), "/bank/setup")
    assert not ParentAccount.objects.exists()

    page = set_up(client, setup_code=CODE, confirmation=WRONG)
    assert list(field_errors(page)) == ["confirmation"]
    assert f'value="{CODE}"' in page.text, "typed on a phone, so not twice"
    assert goes_to(set_up(client, setup_code=CODE), "/bank/setup")
    assert in_write_mode(client)


@pytest.mark.parametrize(
    ("code", "typed"),
    [
        ("k7mp-4xwd", "K7MP4XWD"),
        ("k7mp-4xwd", " k7mp 4xwd "),
        ("k7mp4xwd", "K7mp\u20134xwd"),
        ("Long_by-hand Code", "long_byhandcode"),
        ("---", "---"),
    ],
)
def test_section_6_10_setup_code_typed_on_a_phone(
    client: Client, clock: FakeClock, settings: Settings, code: str, typed: str
):
    settings.SETUP_CODE = code
    assert goes_to(set_up(client, setup_code=typed), "/bank/setup")


def test_section_6_10_code_of_dashes_is_not_met_by_other_dashes(
    client: Client, clock: FakeClock, settings: Settings
):
    settings.SETUP_CODE = "---"
    assert list(field_errors(set_up(client, setup_code="-"))) == ["setup_code"]


def test_setup_code_is_visible_and_not_changed_by_the_keyboard(
    client: Client, clock: FakeClock, settings: Settings
):
    settings.SETUP_CODE = CODE
    page: Any = client.get("/setup")
    (field,) = re.findall(r'<input[^>]* name="setup_code"[^>]*>', page.text)
    assert 'type="text"' in field
    assert 'autocapitalize="none"' in field
    assert 'autocorrect="off"' in field
    assert 'spellcheck="false"' in field


@pytest.mark.parametrize("code", ["", CODE])
def test_section_6_10_setup_closes_after_the_first_account(
    client: Client, eva: ParentAccount, settings: Settings, code: str
):
    settings.SETUP_CODE = code
    for changed in ({}, {"setup_code": CODE}, {"setup_code": "wrong"}):
        assert goes_to(client.get("/setup"), "/sign-in")
        assert goes_to(set_up(client, sign_in_name="mallory", **changed), "/sign-in")
    assert ParentAccount.objects.count() == 1
    assert client.get("/sign-in").status_code == 200
    assert not is_signed_in(client)


def test_section_6_10_setup_that_loses_a_race_leads_to_sign_in(
    client: Client, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
):
    """Another browser creates the first account just after this request looked for one."""

    def too_late(*_: Any) -> None:
        raise AccountsExist

    monkeypatch.setattr(ParentAccounts, "create_first", too_late)
    assert goes_to(set_up(client), "/sign-in")


def test_section_6_10_setup_does_not_activate_the_bank(client: Client, clock: FakeClock):
    set_up(client)
    assert ParentAccount.objects.exists()
    assert not BankConfiguration.objects.exists()


def test_nfr_2_3_setup_needs_a_csrf_token(clock: FakeClock):
    refused = set_up(Client(enforce_csrf_checks=True))
    assert refused.status_code == 403
    assert 'href="/setup"' in refused.text
    assert not ParentAccount.objects.exists()


# Another parent


def test_nfr_2_2_parent_adds_a_parent(client: Client, sign_in: SignIn):
    sign_in()
    page: Any = client.get("/settings")
    assert 'href="/accounts/new"' in page.text
    assert 'href="/account/password"' in page.text
    assert goes_to(add_parent(client), "/")
    page = client.get("/")
    assert "Adam Nový can sign in now." in page.text
    page = client.get("/settings")
    assert "Eva Nová" in page.text
    assert "can sign in now" not in page.text

    other = Client()
    sign_in(name="adam", browser=other)
    assert goes_to(add_parent(other, sign_in_name="jana"), "/")


def test_section_6_1_new_account_needs_the_own_password(client: Client, sign_in: SignIn):
    """An account outlasts the session, so write mode is not enough."""
    sign_in()
    page: Any = client.get("/accounts/new")
    assert re.findall(r'<input[^>]* name="(\w+)"', page.text.split("<h1>")[1]) == [
        "csrfmiddlewaretoken",
        "sign_in_name",
        "display_name",
        "new_password",
        "confirmation",
        "own_password",
    ]
    for own_password, message in ((WRONG, "Your own password is wrong."), ("", "required")):
        page = add_parent(client, own_password=own_password)
        errors = field_errors(page)
        assert list(errors) == ["own_password"]
        assert message in errors["own_password"]
        assert NOTHING_SAVED in page.text
        assert WRONG not in page.text
    assert ParentAccount.objects.count() == 1


def test_section_6_3_new_account_gives_the_session_a_new_key(client: Client, sign_in: SignIn):
    sign_in()
    old_cookie = client.cookies["sessionid"].value
    add_parent(client)
    assert client.cookies["sessionid"].value != old_cookie
    assert is_signed_in(client)


def test_section_6_6_wrong_own_passwords_lock_the_account(client: Client, sign_in: SignIn):
    sign_in()
    for _ in range(4):
        add_parent(client, own_password=WRONG)
    alert = "Nothing was saved. Too many failed attempts. Try again in 15 minutes."
    for page in (add_parent(client, own_password=WRONG), add_parent(client)):
        assert alert in page.text
    assert ParentAccount.objects.count() == 1
    assert is_signed_in(client)


def test_section_6_1_settings_list_the_parents(client: Client, sign_in: SignIn):
    sign_in()
    add_parent(client, display_name="<b>Adam</b>")
    client.post("/lock")
    page: Any = client.get("/settings")
    names = re.findall(r'<li class="setting">.*?<span>(.*?)</span></li>', page.text)
    assert names == [
        "&lt;b&gt;Adam&lt;/b&gt; (sign-in name adam)",
        "Eva Nová (sign-in name eva)",
    ]


def test_section_6_4_new_account_extends_write_mode(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    clock.advance(10 * MINUTE)
    for refused in ({"confirmation": WRONG}, {"own_password": WRONG}):
        add_parent(client, **refused)
        page: Any = client.get("/settings")
        assert "5 more minutes" in page.text
    add_parent(client)
    page = client.get("/settings")
    assert "15 more minutes" in page.text


@pytest.mark.parametrize(
    ("changed", "field", "message"),
    [
        ({"confirmation": WRONG}, "confirmation", "differ"),
        ({"new_password": "a" * 9, "confirmation": "a" * 9}, "new_password", "10 characters"),
        ({"new_password": "1234567890", "confirmation": "1234567890"}, "new_password", "common"),
        (
            {"new_password": f"{PASSWORD}\t", "confirmation": f"{PASSWORD}\t"},
            "new_password",
            "tab",
        ),
        ({"sign_in_name": "EVA"}, "sign_in_name", "already"),
        ({"sign_in_name": "  "}, "sign_in_name", "1 to 30"),
        ({"sign_in_name": "a\tb"}, "sign_in_name", "tab"),
        ({"display_name": "x" * 31}, "display_name", "1 to 30"),
        ({"display_name": "Adam\n"}, "display_name", "line break"),
    ],
)
def test_section_6_1_mismatch_creates_no_account(
    client: Client, sign_in: SignIn, changed: dict[str, str], field: str, message: str
):
    """The same for every other refused value; each has its own message at its own field."""
    sign_in()
    page = add_parent(client, **changed)
    errors = field_errors(page)
    assert list(errors) == [field]
    assert message in errors[field]
    assert NOTHING_SAVED in page.text
    if field != "display_name":
        assert 'value="Adam Nový"' in page.text
    if field != "sign_in_name":
        assert 'value="adam"' in page.text
    assert not re.search(r'<input type="password"[^>]* value=', page.text)
    assert ParentAccount.objects.count() == 1


def test_section_6_1_setup_reports_the_same_errors(client: Client, clock: FakeClock):
    page = set_up(client, confirmation=WRONG)
    assert list(field_errors(page)) == ["confirmation"]
    assert NOTHING_SAVED in page.text
    assert not ParentAccount.objects.exists()
    assert not is_signed_in(client)


def test_section_6_1_form_sent_twice_creates_one_account(client: Client, sign_in: SignIn):
    sign_in()
    assert goes_to(add_parent(client), "/")
    assert "already" in field_errors(add_parent(client))["sign_in_name"]
    assert ParentAccount.objects.filter(sign_in_name="adam").count() == 1


# Changing the password


def test_section_6_1_password_change_ends_other_sessions(client: Client, sign_in: SignIn):
    other = Client()
    sign_in()
    sign_in(browser=other)
    old_cookie = client.cookies["sessionid"].value
    assert goes_to(change_password(client), "/")
    page: Any = client.get("/")
    assert "The password was changed." in page.text
    assert client.cookies["sessionid"].value != old_cookie
    assert not is_signed_in(other)
    sign_in(browser=other)
    assert not is_signed_in(other)
    sign_in(NEW_PASSWORD, browser=other)
    assert is_signed_in(other)


def test_section_6_1_password_change_is_only_for_the_signed_in_account(
    client: Client, eva: ParentAccount, clock: FakeClock, sign_in: SignIn
):
    adam = ParentAccounts(clock).create("adam", "Adam", PASSWORD, PASSWORD)
    sign_in()
    change_password(client, sign_in_name="adam", account_id=str(adam.pk))
    before = adam.password
    adam.refresh_from_db()
    assert adam.password == before
    eva.refresh_from_db()
    assert eva.check_password(NEW_PASSWORD)


def test_section_6_1_wrong_current_password(client: Client, eva: ParentAccount, sign_in: SignIn):
    sign_in()
    before = eva.password
    page = change_password(client, current_password=WRONG)
    assert "wrong" in field_errors(page)["current_password"]
    assert NOT_CHANGED in page.text
    assert WRONG not in page.text
    assert NEW_PASSWORD not in page.text
    eva.refresh_from_db()
    assert eva.password == before
    assert eva.failed_attempts == 1


def test_section_6_1_refused_new_password_is_not_a_failed_attempt(
    client: Client, eva: ParentAccount, sign_in: SignIn
):
    sign_in()
    page = change_password(client, current_password=WRONG, confirmation=PASSWORD)
    assert list(field_errors(page)) == ["confirmation"]
    assert NOT_CHANGED in page.text
    eva.refresh_from_db()
    assert eva.failed_attempts == 0
    assert eva.check_password(PASSWORD)


def test_section_6_6_wrong_current_passwords_lock_the_account(client: Client, sign_in: SignIn):
    sign_in()
    for _ in range(4):
        change_password(client, current_password=WRONG)
    alert = "Too many failed attempts. Try again in 15 minutes."
    for page in (change_password(client, current_password=WRONG), change_password(client)):
        assert alert in page.text
        assert NOT_CHANGED in page.text
    assert alert in sign_in(browser=Client()).text
    assert is_signed_in(client)


@pytest.mark.parametrize("submit_page", [change_password, add_parent])
def test_section_6_4_entered_password_restarts_write_mode(
    parent: Client, clock: FakeClock, submit_page: Any
):
    """Also its 60 minutes, which no saved change extends."""

    def add_child() -> Any:
        return submit_form(parent, "/children/new", name=f"child {clock.now_utc_ms()}")

    for _ in range(5):
        clock.advance(10 * MINUTE)
        assert add_child().status_code == 302
    clock.advance(9 * MINUTE)
    assert goes_to(submit_page(parent), "/")
    for _ in range(4):
        clock.advance(14 * MINUTE)
        assert add_child().status_code == 302
    clock.advance(4 * MINUTE)
    assert in_write_mode(parent)
    clock.advance(1)
    assert not in_write_mode(parent)


def test_section_6_3_password_change_does_not_extend_the_session(
    client: Client, sign_in: SignIn, clock: FakeClock
):
    sign_in()
    clock.set(T + 89 * DAY)
    client.post("/unlock", {"password": PASSWORD})
    assert goes_to(change_password(client), "/")
    clock.set(T + 90 * DAY)
    assert not is_signed_in(client)


def test_section_6_4_account_forms_need_write_mode(
    client: Client, eva: ParentAccount, sign_in: SignIn
):
    sign_in()
    client.post("/lock")
    before = eva.password
    for submit, page in ((add_parent, "/accounts/new"), (change_password, "/account/password")):
        response = submit(client)
        assert (response.status_code, response["Location"]) == (303, f"/unlock?next={page}")
        assert client.get(page).status_code == 200
    eva.refresh_from_db()
    assert eva.password == before
    assert ParentAccount.objects.count() == 1


def test_section_6_5_account_pages_need_a_signed_in_parent(client: Client, eva: ParentAccount):
    for submit, page in ((add_parent, "/accounts/new"), (change_password, "/account/password")):
        assert goes_to(client.get(page), f"/sign-in?next={page}")
        assert goes_to(submit(client), f"/sign-in?next={page}")
    assert ParentAccount.objects.count() == 1


def test_section_5_password_is_not_trimmed(client: Client, sign_in: SignIn):
    spaced = f" {NEW_PASSWORD} "
    sign_in()
    add_parent(client, new_password=spaced, confirmation=spaced)
    assert goes_to(change_password(client, new_password=spaced, confirmation=spaced), "/")
    for name in ("adam", "eva"):
        browser = Client()
        sign_in(NEW_PASSWORD, name=name, browser=browser)
        assert not is_signed_in(browser)
        sign_in(spaced, name=name, browser=browser)
        assert is_signed_in(browser)
    page = change_password(client, current_password=NEW_PASSWORD)
    assert list(field_errors(page)) == ["current_password"]
    assert goes_to(change_password(client, current_password=spaced), "/")
