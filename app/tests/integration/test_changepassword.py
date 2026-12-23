"""The operator's command for a forgotten password (issue #108)."""

import getpass
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command, get_commands

from domain.clock import FakeClock
from domain.errors import SignInLocked, WrongCredentials
from persistence.accounts import ParentAccounts
from persistence.app_state import ensure_app_state
from persistence.models import AppState, ParentAccount
from tests.integration.test_models import make_configuration, make_envelope, make_profile
from tests.integration.test_parent_accounts import (
    NEW_PASSWORD,
    PASSWORD,
    T,
    everything_but_accounts,
    fail,
    fail_and_lock,
)

pytestmark = pytest.mark.django_db

APP_DIR = Path(__file__).resolve().parents[2]

Typing = Callable[..., None]


@pytest.fixture
def accounts() -> ParentAccounts:
    return ParentAccounts(FakeClock(T))


@pytest.fixture
def eva(accounts: ParentAccounts) -> ParentAccount:
    return accounts.create("eva", "Eva", PASSWORD, PASSWORD)


@pytest.fixture
def operator_types(monkeypatch: pytest.MonkeyPatch) -> Typing:
    """Set what the operator enters at the prompts; an exception is raised there."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)

    def types(*entries: str | BaseException) -> None:
        remaining: Iterator[str | BaseException] = iter(entries)

        def prompt(text: str) -> str:
            entry = next(remaining)
            if isinstance(entry, BaseException):
                raise entry
            return entry

        monkeypatch.setattr(getpass, "getpass", prompt)

    return types


def refusal(name: str = "eva") -> str:
    """Run the command and return the one sentence with which it fails."""
    with pytest.raises(CommandError) as caught:
        call_command("changepassword", name)
    assert caught.value.returncode == 1
    assert "\n" not in str(caught.value)
    return str(caught.value)


def test_section_6_8_operator_sets_a_new_password(
    accounts: ParentAccounts,
    eva: ParentAccount,
    operator_types: Typing,
    capsys: pytest.CaptureFixture[str],
):
    ensure_app_state()
    make_configuration()
    make_envelope(make_profile())
    before = everything_but_accounts()
    fail(accounts, 4)
    fail_and_lock(accounts)
    with pytest.raises(SignInLocked):
        accounts.verify_password("eva", PASSWORD)

    operator_types(NEW_PASSWORD, NEW_PASSWORD)
    call_command("changepassword", "EVA")

    output = capsys.readouterr()
    assert "is changed" in output.out
    assert NEW_PASSWORD not in output.out + output.err
    assert everything_but_accounts() == before
    assert not AppState.objects.get().is_ready  # the startup check did not run
    assert accounts.verify_password("eva", NEW_PASSWORD) == eva
    with pytest.raises(WrongCredentials):
        accounts.verify_password("eva", PASSWORD)


def test_section_6_8_unknown_name_lists_accounts(
    accounts: ParentAccounts, eva: ParentAccount, operator_types: Typing
):
    accounts.create("petr", "Petr", PASSWORD, PASSWORD)
    operator_types(NEW_PASSWORD, NEW_PASSWORD)
    assert "eva, petr" in refusal("tom")


def test_section_6_8_no_account_yet(operator_types: Typing):
    operator_types(NEW_PASSWORD, NEW_PASSWORD)
    assert "no parent account yet" in refusal()


def test_section_6_1_mismatch_in_the_command(eva: ParentAccount, operator_types: Typing):
    operator_types(NEW_PASSWORD, PASSWORD)
    assert "differ" in refusal()
    assert ParentAccount.objects.get().password == eva.password


@pytest.mark.parametrize(
    ("password", "sentence"),
    [
        ("tiny pass", "at least 10 characters"),
        ("password123", "too common"),
        (PASSWORD + "\t", "control character"),
        (PASSWORD + "\udcc5", "UTF-8"),
    ],
)
def test_section_5_refused_password_in_the_command(
    eva: ParentAccount, operator_types: Typing, password: str, sentence: str
):
    operator_types(password, password)
    message = refusal()
    assert sentence in message
    assert password not in message
    assert ParentAccount.objects.get().password == eva.password


@pytest.mark.parametrize(
    ("raised", "sentence"),
    [
        (KeyboardInterrupt(), "Cancelled"),
        (EOFError(), "Cancelled"),
        # Half of a two-byte letter, left over by Backspace in some terminals.
        (UnicodeDecodeError("utf-8", b"\xc5", 0, 1, "unexpected end of data"), "UTF-8"),
    ],
)
def test_section_6_8_interrupted_prompt_changes_nothing(
    eva: ParentAccount, operator_types: Typing, raised: BaseException, sentence: str
):
    operator_types(NEW_PASSWORD, raised)
    assert sentence in refusal()
    assert ParentAccount.objects.get().password == eva.password


@pytest.mark.parametrize("extra", ["--password=x", "x"])
def test_password_is_not_an_argument(eva: ParentAccount, operator_types: Typing, extra: str):
    operator_types(NEW_PASSWORD, NEW_PASSWORD)
    with pytest.raises(CommandError, match="unrecognized arguments"):
        call_command("changepassword", "eva", extra)
    assert ParentAccount.objects.get().password == eva.password


def test_password_is_not_read_without_a_terminal(tmp_path: Path):
    """In a process of its own, to see the exit status and that no traceback is printed."""
    result = subprocess.run(
        [sys.executable, "manage.py", "changepassword", "eva"],
        cwd=APP_DIR,
        env={**os.environ, "MFB_DB_PATH": str(tmp_path / "db.sqlite3")},
        input=f"{NEW_PASSWORD}\n{NEW_PASSWORD}\n",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert "needs a terminal" in result.stderr
    assert "Traceback" not in result.stderr


def test_our_changepassword_wins():
    assert get_commands()["changepassword"] == "persistence"


@pytest.mark.parametrize("arguments", [[], ["--noinput", "--sign_in_name=eva"]])
def test_section_6_10_createsuperuser_creates_no_account(
    arguments: list[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PASSWORD)
    with pytest.raises(CommandError, match="setup page"):
        call_command("createsuperuser", *arguments)
    assert not ParentAccount.objects.exists()
