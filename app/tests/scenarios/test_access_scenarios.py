"""The examples of spec section 6 from start to end (issue #112).

The parents act only through the browser and the operator only through the command, on a
`FakeClock`. The database is otherwise only read, except that the forgotten-password scenario
fills the bank through the domain services, because there are no bank screens yet.
"""

import getpass
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.db import connection
from django.test import Client
from pytest_django import Settings

from domain.clock import FakeClock
from persistence.accounts import ParentAccounts
from tests.scenarios.family_bank import FamilyBank

APP_DIR = Path(__file__).resolve().parents[2]

T = 1_783_871_880_000
MINUTE = 60_000
PASSWORD = "correct horse battery"  # noqa: S105 - test data
NEW_PASSWORD = "purple tractor lullaby"  # noqa: S105 - test data
WRONG = "wrong horse battery"
LOCKED = "Too many failed attempts. Try again in 15 minutes."


@pytest.fixture(autouse=True)
def without_setup_code(settings: Settings) -> None:
    settings.SETUP_CODE = ""


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Clock of the whole server process, also used by its accounts."""
    from mfb import services

    fake = FakeClock(T)
    monkeypatch.setattr(services, "clock", fake)
    monkeypatch.setattr(services, "accounts", ParentAccounts(fake))
    return fake


def new_account(sign_in_name: str, display_name: str) -> dict[str, str]:
    return {
        "sign_in_name": sign_in_name,
        "display_name": display_name,
        "new_password": PASSWORD,
        "confirmation": PASSWORD,
    }


def another_parent(sign_in_name: str, display_name: str) -> dict[str, str]:
    """With the password of the parent who adds them."""
    return new_account(sign_in_name, display_name) | {"own_password": PASSWORD}


def set_up(browser: Client) -> None:
    """Create the first parent, which also signs them in."""
    response: Any = browser.post("/setup", new_account("eva", "Eva Nová"))
    assert (response.status_code, response["Location"]) == (302, "/bank/setup")


def sign_in(browser: Client, password: str = PASSWORD) -> Any:
    return browser.post("/sign-in", {"sign_in_name": "eva", "password": password})


def is_signed_in(browser: Client) -> bool:
    return browser.get("/").status_code == 200


def lock_account() -> None:
    """Five wrong passwords from another browser."""
    stranger = Client()
    for _ in range(4):
        assert "is wrong" in sign_in(stranger, WRONG).text
    assert LOCKED in sign_in(stranger, WRONG).text


# Locking to child view


@pytest.mark.django_db
def test_section_6_child_view_after_15_minutes(clock: FakeClock):
    eva = Client()
    set_up(eva)
    assert eva.post("/accounts/new", another_parent("adam", "Adam Nový")).status_code == 302

    clock.advance(16 * MINUTE)

    home: Any = eva.get("/")
    assert home.status_code == 200
    assert 'action="/unlock"' in home.text
    assert eva.get("/accounts/new").status_code == 200

    third = another_parent("babi", "Babička")
    refused: Any = eva.post("/accounts/new", third)
    assert (refused.status_code, refused["Location"]) == (303, "/unlock?next=/accounts/new")
    unlocked: Any = eva.post(refused["Location"], {"password": PASSWORD})
    assert unlocked["Location"] == "/accounts/new"

    saved: Any = eva.post("/accounts/new", third, follow=True)
    # "already exists" would mean that the refused request had saved it.
    assert "Babička can sign in now." in saved.text


# Lock after failed sign-ins

# Run in a process of its own, as after a restart of the server: the steps below, each on the
# same database file.
_STEPS = """
import json, sys, django
django.setup()
from django.test import Client
from domain.clock import FakeClock, SystemClock
from mfb import services
from persistence.accounts import ParentAccounts
from tests.scenarios import test_access_scenarios as scenarios

step = sys.argv[1]
if step == "fail":
    browser = Client()
    scenarios.set_up(browser)
    browser.post("/sign-out")
    scenarios.lock_account()
    print(json.dumps(None))
else:
    if step == "later":
        services.clock = FakeClock(SystemClock().now_utc_ms() + 15 * scenarios.MINUTE)
        services.accounts = ParentAccounts(services.clock)
    browser = Client()
    response = scenarios.sign_in(browser)
    refused = "Too many failed attempts" in response.content.decode()
    print(json.dumps([response.status_code, refused, scenarios.is_signed_in(browser)]))
"""


def _run(db_path: Path, *command: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed code from this test
        [sys.executable, *command],
        cwd=APP_DIR,
        env={
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "mfb.settings",
            "MFB_DB_PATH": str(db_path),
            "MFB_ALLOWED_HOSTS": "testserver",
            "MFB_SETUP_CODE": "",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _stored_lock(db_path: Path) -> tuple[int, int | None]:
    with closing(sqlite3.connect(db_path)) as db:
        return db.execute(
            "SELECT failed_attempts, locked_until_utc_ms FROM parent_accounts"
        ).fetchone()


def test_section_6_lock_survives_a_restart(tmp_path: Path):
    db_path = tmp_path / "db.sqlite3"
    _run(db_path, "manage.py", "migrate", "--verbosity=0")

    _run(db_path, "-c", _STEPS, "fail")

    assert json.loads(_run(db_path, "-c", _STEPS, "now")) == [200, True, False]
    assert _stored_lock(db_path)[0] == 5

    assert json.loads(_run(db_path, "-c", _STEPS, "later")) == [302, False, True]
    assert _stored_lock(db_path) == (0, None)


# Forgotten password


def _bank_tables() -> dict[str, list[Any]]:
    """Every row of every table but those of accounts, sessions and migrations."""
    others = {"parent_accounts", "django_session", "django_migrations", "sqlite_sequence"}
    with connection.cursor() as cursor:
        tables = set(connection.introspection.table_names(cursor)) - others
        rows = {}
        for table in sorted(tables):
            cursor.execute(f"SELECT * FROM {table} ORDER BY 1, 2")  # noqa: S608 - from the schema
            rows[table] = cursor.fetchall()
    return rows


# The tick closes its connection, so the test cannot run inside one transaction.
@pytest.mark.django_db(transaction=True)
def test_section_6_forgotten_password(
    clock: FakeClock, started: None, monkeypatch: pytest.MonkeyPatch
):
    # There are no bank screens yet, so the services fill the bank.
    bank = FamilyBank()
    bank.add_rule(bank.savings)
    bank.deposit(bank.savings, 20_000)
    bank.tick_at("2026-07-12", "18:00")
    eva = Client()
    set_up(eva)
    lock_account()
    before = _bank_tables()
    assert all(before[name] for name in ("items", "completed_cycles", "matching_rules"))

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr(getpass, "getpass", lambda prompt: NEW_PASSWORD)
    call_command("changepassword", "eva")

    assert _bank_tables() == before
    ended: Any = eva.get("/")
    assert (ended.status_code, ended["Location"]) == (302, "/sign-in?next=/")
    assert "is wrong" in sign_in(eva).text
    assert sign_in(eva, NEW_PASSWORD).status_code == 302
    assert is_signed_in(eva)


# Copied database


# Committed for real, so that the values would be in the files.
@pytest.mark.django_db(transaction=True)
def test_section_6_copied_database(clock: FakeClock, settings: Settings):
    browser = Client()
    set_up(browser)
    browser.post("/sign-out")
    assert sign_in(browser).status_code == 302
    cookies = [browser.cookies["sessionid"].value]
    changed: Any = browser.post(
        "/account/password",
        {
            "current_password": PASSWORD,
            "new_password": NEW_PASSWORD,
            "confirmation": NEW_PASSWORD,
        },
    )
    assert changed.status_code == 302
    cookies.append(browser.cookies["sessionid"].value)
    assert is_signed_in(browser)
    assert len(set(cookies)) == 2

    database = Path(connection.settings_dict["NAME"])
    wal = database.with_name(f"{database.name}-wal")
    stored = database.read_bytes() + wal.read_bytes()

    # The account and the session are in these bytes.
    assert b"Eva Nov" in stored
    assert b"$argon2id$" in stored
    for secret in (PASSWORD, NEW_PASSWORD, settings.SECRET_KEY, *cookies):
        assert secret.encode() not in stored
