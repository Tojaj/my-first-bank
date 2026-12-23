"""Creating parent accounts and checking, changing and resetting their passwords (issue #107)."""

import logging
import threading
from collections.abc import Callable
from typing import Any

import pytest
from django.apps import apps
from django.contrib.auth.hashers import Argon2PasswordHasher
from django.db import connection, transaction

from domain.clock import FakeClock
from domain.errors import (
    AccountsExist,
    CommonPassword,
    ControlCharacterError,
    DomainError,
    PasswordMismatch,
    PasswordTooShort,
    SignInLocked,
    SignInNameTaken,
    TextLengthError,
    UnknownAccount,
    WrongCredentials,
)
from persistence.accounts import ParentAccounts
from persistence.app_state import ensure_app_state
from persistence.models import AppState, ParentAccount
from tests.integration.test_models import make_configuration

pytestmark = pytest.mark.django_db

T = 1_783_871_880_000
MINUTE = 60_000
PASSWORD = "correct horse battery"  # noqa: S105 - test data
NEW_PASSWORD = "purple tractor lullaby"  # noqa: S105 - test data
WRONG = "wrong horse battery"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(T)


@pytest.fixture
def accounts(clock: FakeClock) -> ParentAccounts:
    return ParentAccounts(clock)


@pytest.fixture
def eva(accounts: ParentAccounts) -> ParentAccount:
    return accounts.create("eva", "Eva", PASSWORD, PASSWORD)


@pytest.fixture
def hashed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every password hashed since, whether to check it or to store it."""
    seen: list[str] = []

    def record(method: str) -> None:
        original = getattr(Argon2PasswordHasher, method)

        def recording(self: Argon2PasswordHasher, password: str, *args: Any) -> Any:
            seen.append(password)
            return original(self, password, *args)

        monkeypatch.setattr(Argon2PasswordHasher, method, recording)

    record("encode")
    record("verify")
    return seen


def fail(accounts: ParentAccounts, times: int, name: str = "eva") -> None:
    """Fail without causing a lock."""
    for _ in range(times):
        with pytest.raises(WrongCredentials):
            accounts.verify_password(name, WRONG)


def fail_and_lock(accounts: ParentAccounts, name: str = "eva") -> int:
    """Fail once more and return the end of the lock this caused."""
    with pytest.raises(SignInLocked) as caught:
        accounts.verify_password(name, WRONG)
    return caught.value.until_utc_ms


def lock_of(account: ParentAccount) -> tuple[int, int | None]:
    account.refresh_from_db()
    return account.failed_attempts, account.locked_until_utc_ms


def everything_but_accounts() -> dict[str, list[dict[str, Any]]]:
    """All rows of all our tables except the accounts."""
    models = apps.get_app_config("persistence").get_models()
    return {
        model.__name__: list(model.objects.order_by("pk").values())
        for model in models
        if model is not ParentAccount
    }


def in_threads(count: int, work: Callable[[int], object]) -> list[object]:
    """What `work` returned or raised in each of `count` threads that start together."""
    start = threading.Barrier(count)
    results: list[object] = [None] * count

    def run(index: int) -> None:
        try:
            start.wait(timeout=10)
            results[index] = work(index)
        except Exception as error:
            results[index] = error
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(index,)) for index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


# Sign-in and the lock


def test_section_6_6_correct_password_returns_the_account(
    accounts: ParentAccounts, eva: ParentAccount
):
    assert accounts.verify_password("  EVA ", PASSWORD) == eva


def test_section_6_6_locks_after_five_failures(
    accounts: ParentAccounts, eva: ParentAccount, clock: FakeClock, hashed: list[str]
):
    fail(accounts, 4)
    assert fail_and_lock(accounts) == T + 15 * MINUTE == 1_783_872_780_000
    assert lock_of(eva) == (5, 1_783_872_780_000)

    clock.set(1_783_872_779_999)
    hashed.clear()
    with pytest.raises(SignInLocked) as caught:
        accounts.verify_password("eva", PASSWORD)
    assert caught.value.until_utc_ms == 1_783_872_780_000
    assert hashed == []  # the password is not checked
    assert lock_of(eva) == (5, 1_783_872_780_000)  # nor the attempt counted

    clock.set(1_783_872_780_000)
    accounts.verify_password("eva", PASSWORD)
    assert lock_of(eva) == (0, None)


def test_section_6_6_second_lock_lasts_an_hour(
    accounts: ParentAccounts, eva: ParentAccount, clock: FakeClock
):
    fail(accounts, 4)
    first_end = fail_and_lock(accounts)
    clock.set(first_end)
    fail(accounts, 4)
    assert fail_and_lock(accounts) == first_end + 60 * MINUTE
    assert lock_of(eva) == (10, first_end + 60 * MINUTE)


def test_section_6_6_success_resets_the_count(accounts: ParentAccounts, eva: ParentAccount):
    fail(accounts, 4)
    accounts.verify_password("eva", PASSWORD)
    fail(accounts, 4)
    assert lock_of(eva) == (4, None)


def test_section_6_6_lock_survives_a_restart(
    accounts: ParentAccounts, eva: ParentAccount, clock: FakeClock
):
    fail(accounts, 4)
    end = fail_and_lock(accounts)
    with pytest.raises(SignInLocked) as caught:
        ParentAccounts(clock).verify_password("eva", PASSWORD)
    assert caught.value.until_utc_ms == end


def test_section_6_6_accounts_lock_separately(accounts: ParentAccounts, eva: ParentAccount):
    petr = accounts.create("petr", "Petr", PASSWORD, PASSWORD)
    fail(accounts, 4)
    fail_and_lock(accounts)
    assert accounts.verify_password("petr", PASSWORD) == petr
    assert lock_of(eva)[0] == 5


@pytest.mark.parametrize("name", ["petr", "", "e" * 31, "eva\n"])
def test_section_6_6_unknown_name_stores_nothing(
    accounts: ParentAccounts, eva: ParentAccount, hashed: list[str], name: str
):
    fail(accounts, 10, name)
    assert hashed == [WRONG] * 10  # takes about as long as a wrong password
    assert ParentAccount.objects.get() == eva
    assert lock_of(eva) == (0, None)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("shared", [True, False], ids=["as in the server", "one per thread"])
def test_section_6_6_parallel_wrong_passwords(clock: FakeClock, hashed: list[str], shared: bool):
    server = ParentAccounts(clock)
    eva = server.create("eva", "Eva", PASSWORD, PASSWORD)
    hashed.clear()
    results = in_threads(
        8,
        lambda _: (server if shared else ParentAccounts(clock)).verify_password("eva", WRONG),
    )
    assert sorted(type(result).__name__ for result in results) == (
        ["SignInLocked"] * 4 + ["WrongCredentials"] * 4
    )
    assert hashed == [WRONG] * 5
    assert lock_of(eva) == (5, T + 15 * MINUTE)


@pytest.mark.django_db(transaction=True)
def test_section_6_6_outer_transaction_cannot_lose_the_count(clock: FakeClock):
    accounts = ParentAccounts(clock)
    accounts.create("eva", "Eva", PASSWORD, PASSWORD)
    with pytest.raises(RuntimeError, match="durable"), transaction.atomic():
        accounts.verify_password("eva", WRONG)


# New accounts


def test_section_6_1_create_stores_the_cleaned_names(accounts: ParentAccounts):
    assert not accounts.has_accounts()
    created = accounts.create(" Tomáš ", " Tomáš N. ", PASSWORD, PASSWORD)
    stored = ParentAccount.objects.get()
    assert stored == created
    assert (stored.sign_in_name, stored.display_name) == ("tomáš", "Tomáš N.")
    assert stored.password.startswith("argon2$argon2id$")
    assert accounts.has_accounts()


@pytest.mark.parametrize("method", ["create", "create_first"])
def test_section_6_1_mismatch_creates_nothing(accounts: ParentAccounts, method: str):
    with pytest.raises(PasswordMismatch):
        getattr(accounts, method)("eva", "Eva", PASSWORD, PASSWORD + " ")
    assert not accounts.has_accounts()


@pytest.mark.parametrize(
    ("sign_in_name", "display_name", "password", "error"),
    [
        ("", "Eva", PASSWORD, TextLengthError),
        ("eva", " ", PASSWORD, TextLengthError),
        ("eva", "Eva", "tiny pass", PasswordTooShort),
        ("eva", "Eva", PASSWORD + "\n", ControlCharacterError),
    ],
)
def test_section_6_1_invalid_input_creates_nothing(
    accounts: ParentAccounts,
    sign_in_name: str,
    display_name: str,
    password: str,
    error: type[DomainError],
):
    with pytest.raises(error):
        accounts.create(sign_in_name, display_name, password, password)
    assert not accounts.has_accounts()


def test_section_6_1_same_name_in_another_case(accounts: ParentAccounts):
    accounts.create("Tomáš", "Tomáš", PASSWORD, PASSWORD)
    with pytest.raises(SignInNameTaken):
        accounts.create("TOMÁŠ", "Another", NEW_PASSWORD, NEW_PASSWORD)
    assert ParentAccount.objects.get().display_name == "Tomáš"


@pytest.mark.django_db(transaction=True)
def test_section_6_1_same_name_at_once(clock: FakeClock):
    results = in_threads(
        2, lambda _: ParentAccounts(clock).create("eva", "Eva", PASSWORD, PASSWORD)
    )
    assert sorted(type(result).__name__ for result in results) == [
        "ParentAccount",
        "SignInNameTaken",
    ]
    assert ParentAccount.objects.count() == 1


def test_section_6_10_only_one_first_account(accounts: ParentAccounts):
    first = accounts.create_first("eva", "Eva", PASSWORD, PASSWORD)
    for name in ("petr", "eva"):
        with pytest.raises(AccountsExist):
            accounts.create_first(name, "Petr", PASSWORD, PASSWORD)
    assert ParentAccount.objects.get() == first


@pytest.mark.django_db(transaction=True)
def test_section_6_10_only_one_first_account_at_once(clock: FakeClock):
    results = in_threads(
        2,
        lambda index: ParentAccounts(clock).create_first(
            f"parent {index}", "Parent", PASSWORD, PASSWORD
        ),
    )
    assert sorted(type(result).__name__ for result in results) == [
        "AccountsExist",
        "ParentAccount",
    ]
    assert ParentAccount.objects.count() == 1


@pytest.mark.parametrize("password", ["password123", "1234567890"])
def test_section_5_common_password_refused(
    accounts: ParentAccounts, eva: ParentAccount, password: str
):
    with pytest.raises(CommonPassword):
        accounts.create("petr", "Petr", password, password)
    with pytest.raises(CommonPassword):
        accounts.change_password(eva.pk, PASSWORD, password, password)
    with pytest.raises(CommonPassword):
        accounts.reset_password("eva", password, password)
    assert ParentAccount.objects.get().password == eva.password


# Changing and resetting


def test_section_6_1_change_replaces_the_password(accounts: ParentAccounts, eva: ParentAccount):
    fail(accounts, 2)
    changed = accounts.change_password(eva.pk, PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
    assert lock_of(eva) == (0, None)
    # The caller needs the new hash to keep the session of this parent.
    assert changed == eva
    assert changed.password == eva.password
    fail(accounts, 1)
    with pytest.raises(WrongCredentials):
        accounts.verify_password("eva", PASSWORD)
    accounts.verify_password("eva", NEW_PASSWORD)


def test_section_6_1_change_needs_the_current_password(
    accounts: ParentAccounts, eva: ParentAccount
):
    old_hash = eva.password
    for _ in range(4):
        with pytest.raises(WrongCredentials):
            accounts.change_password(eva.pk, WRONG, NEW_PASSWORD, NEW_PASSWORD)
    assert lock_of(eva) == (4, None)
    with pytest.raises(SignInLocked):
        accounts.change_password(eva.pk, WRONG, NEW_PASSWORD, NEW_PASSWORD)
    with pytest.raises(SignInLocked):
        accounts.change_password(eva.pk, PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
    assert lock_of(eva) == (5, T + 15 * MINUTE)
    assert eva.password == old_hash


def test_section_6_1_change_checks_the_new_password_first(
    accounts: ParentAccounts, eva: ParentAccount
):
    old_hash = eva.password
    with pytest.raises(PasswordMismatch):
        accounts.change_password(eva.pk, WRONG, NEW_PASSWORD, PASSWORD)
    with pytest.raises(PasswordTooShort):
        accounts.change_password(eva.pk, WRONG, "short", "short")
    assert lock_of(eva) == (0, None)
    assert eva.password == old_hash


def test_section_6_8_reset_unlocks_the_account(accounts: ParentAccounts, eva: ParentAccount):
    fail(accounts, 4)
    fail_and_lock(accounts)
    accounts.reset_password(" EVA ", NEW_PASSWORD, NEW_PASSWORD)
    assert lock_of(eva) == (0, None)
    assert accounts.verify_password("eva", NEW_PASSWORD) == eva


@pytest.mark.parametrize("name", ["tom", ""])
def test_section_6_8_reset_of_an_unknown_name(accounts: ParentAccounts, name: str):
    accounts.create("petr", "Petr", PASSWORD, PASSWORD)
    accounts.create("eva", "Eva", PASSWORD, PASSWORD)
    with pytest.raises(UnknownAccount) as caught:
        accounts.reset_password(name, NEW_PASSWORD, NEW_PASSWORD)
    assert caught.value.sign_in_names == ("eva", "petr")


def test_section_6_8_refused_reset_keeps_the_lock(accounts: ParentAccounts, eva: ParentAccount):
    old_hash = eva.password
    fail(accounts, 4)
    end = fail_and_lock(accounts)
    with pytest.raises(PasswordMismatch):
        accounts.reset_password("eva", NEW_PASSWORD, PASSWORD)
    assert lock_of(eva) == (5, end)
    assert eva.password == old_hash


# What accounts leave alone


def test_section_6_1_accounts_do_not_touch_the_bank(accounts: ParentAccounts):
    ensure_app_state()
    make_configuration()
    assert not AppState.objects.get().is_ready

    before = everything_but_accounts()
    assert before["AppState"]
    assert before["BankConfiguration"]
    eva = accounts.create_first("eva", "Eva", PASSWORD, PASSWORD)
    accounts.create("petr", "Petr", PASSWORD, PASSWORD)
    accounts.change_password(eva.pk, PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
    accounts.reset_password("petr", NEW_PASSWORD, NEW_PASSWORD)
    fail(accounts, 1)
    assert everything_but_accounts() == before


def test_section_6_2_passwords_stay_out_of_errors_and_logs(
    accounts: ParentAccounts, eva: ParentAccount, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    common = "password123"
    attempts: list[Callable[[], object]] = [
        lambda: accounts.verify_password("eva", WRONG),
        lambda: accounts.verify_password("nobody", WRONG),
        lambda: accounts.create("petr", "Petr", common, common),
        lambda: accounts.create("eva", "Eva", PASSWORD, PASSWORD),
        lambda: accounts.change_password(eva.pk, WRONG, NEW_PASSWORD, NEW_PASSWORD),
        lambda: accounts.reset_password("nobody", NEW_PASSWORD, NEW_PASSWORD),
    ]
    texts = [caplog.text]
    for attempt in attempts:
        with pytest.raises(DomainError) as caught:
            attempt()
        texts.append(f"{caught.value!r} {caught.value.__cause__!r}")
    texts.append(caplog.text)
    for secret in (WRONG, common, PASSWORD, NEW_PASSWORD, "argon2"):
        assert all(secret not in text for text in texts)


def test_section_6_6_server_shares_one_instance():
    from mfb import services

    assert isinstance(services.accounts, ParentAccounts)
