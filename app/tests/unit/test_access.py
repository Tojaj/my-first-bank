"""Access rules: write mode, sessions, the sign-in lock and passwords (spec sections 5 and 6)."""

import pytest

from domain.access import (
    SignInLock,
    check_new_password,
    clean_sign_in_name,
    is_password_fresh,
    is_session_over,
    is_write_mode,
)
from domain.errors import (
    ControlCharacterError,
    PasswordMismatch,
    PasswordTooShort,
    TextLengthError,
)

T = 1_783_871_880_000


@pytest.mark.parametrize(
    ("verified_at", "last_write_at", "now", "expected"),
    [
        (T, None, T, True),
        (T, None, T + 900_000, True),
        (T, None, T + 900_001, False),
        # A saved change restarts the 15 minutes.
        (T, T + 600_000, T + 1_500_000, True),
        (T, T + 600_000, T + 1_500_001, False),
        # But never past 60 minutes after the password.
        (T, T + 3_500_000, T + 3_600_000, True),
        (T, T + 3_500_000, T + 3_600_001, False),
        # A change saved before the password was entered again does not shorten the period.
        (T, T - 600_000, T + 900_000, True),
        # Locked by hand, also with a recent saved change.
        (None, None, T, False),
        (None, T, T, False),
        # The clock was set back.
        (T, None, T - 1, False),
        (T, T + 1_001, T + 1_000, False),
    ],
)
def test_section_6_4_write_mode_period(
    verified_at: int | None, last_write_at: int | None, now: int, expected: bool
) -> None:
    assert is_write_mode(verified_at, last_write_at, now) is expected


@pytest.mark.parametrize(
    ("verified_at", "now", "expected"),
    [
        (T, T, True),
        (T, T + 300_000, True),
        (T, T + 300_001, False),
        (T, T - 1, False),
        (None, T, False),
    ],
)
def test_section_6_4_fresh_password_period(
    verified_at: int | None, now: int, expected: bool
) -> None:
    assert is_password_fresh(verified_at, now) is expected


@pytest.mark.parametrize(
    ("signed_in_at", "now", "expected"),
    [
        (T, T + 7_775_999_999, False),
        (T, T + 7_776_000_000, True),
        (T, T - 1, False),
        (None, T, True),
    ],
)
def test_section_6_3_session_maximum(signed_in_at: int | None, now: int, expected: bool) -> None:
    assert is_session_over(signed_in_at, now) is expected


def _fail(lock: SignInLock, times: int, now: int) -> SignInLock:
    """Failures of which none may lock."""
    for _ in range(times):
        lock = lock.after_failure(now)
        assert not lock.is_locked(now)
    return lock


def test_section_6_6_first_lock() -> None:
    lock = _fail(SignInLock(0, None), 4, T).after_failure(T)
    assert lock == SignInLock(5, T + 900_000)
    assert lock.is_locked(T)


def test_section_6_6_later_locks() -> None:
    lock = SignInLock(5, T + 900_000)
    for expected_failures in (10, 15):
        assert lock.locked_until_utc_ms is not None
        now = lock.locked_until_utc_ms + 1_000
        lock = _fail(lock, 4, now).after_failure(now)
        assert lock == SignInLock(expected_failures, now + 3_600_000)


def test_section_6_6_lock_ends() -> None:
    lock = SignInLock(5, T)
    assert lock.is_locked(T - 1)
    assert not lock.is_locked(T)


def test_section_6_6_failure_during_a_lock_keeps_it() -> None:
    lock = SignInLock(5, T + 900_000).after_failure(T)
    assert lock == SignInLock(6, T + 900_000)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (" Tomáš ", "tomáš"),
        ("TOMA\u0301S\u030c", "tomáš"),
        ("straße", "strasse"),
        ("STRASSE", "strasse"),
        # Folding splits this letter into three code points; NFKC joins them again.
        ("\u0390", "\u0390"),
        ("\u0399\u0308\u0301", "\u0390"),
        ("\uff34om", "tom"),  # full-width T
        ("\u00a8a", "\u0308a"),  # NFKC turns the diaeresis into a space and a combining mark
    ],
)
def test_section_6_1_sign_in_name(text: str, expected: str) -> None:
    assert clean_sign_in_name(text) == expected


def test_section_6_1_sign_in_name_length_after_folding() -> None:
    with pytest.raises(TextLengthError) as caught:
        clean_sign_in_name("ß" * 16)
    assert caught.value.length == 32


@pytest.mark.parametrize("password", ["a" * 10, "\U0001f6b2" * 10, " " * 10])
def test_section_5_password_accepted(password: str) -> None:
    check_new_password(password, password)


def test_section_5_password_too_short() -> None:
    with pytest.raises(PasswordTooShort) as caught:
        check_new_password("a" * 9, "a" * 9)
    assert (caught.value.length, caught.value.minimum) == (9, 10)


@pytest.mark.parametrize(
    ("password", "position"),
    [("abcdefghi\t", 9), ("\x00bcdefghij", 0), ("abc\x1f", 3)],
)
def test_section_5_password_control_character(password: str, position: int) -> None:
    with pytest.raises(ControlCharacterError) as caught:
        check_new_password(password, password)
    assert caught.value.position == position


@pytest.mark.parametrize(
    ("password", "confirmation"),
    [("abcdefghij", "abcdefghij "), ("\u00e1" * 10, "a\u0301" * 10), ("a\t", "b")],
)
def test_section_5_password_mismatch(password: str, confirmation: str) -> None:
    with pytest.raises(PasswordMismatch) as caught:
        check_new_password(password, confirmation)
    # The error may end up in a log.
    assert caught.value.args == ()
