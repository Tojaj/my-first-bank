"""Limits of sign-in, sessions and write mode, and the parent's name and password.

Spec sections 5 and 6. Instants are UTC milliseconds that the caller passes in.
"""

import unicodedata
from dataclasses import dataclass

from domain.errors import ControlCharacterError, PasswordMismatch, PasswordTooShort
from domain.text import clean_name

_MINUTE_MS = 60_000
_DAY_MS = 24 * 60 * _MINUTE_MS

WRITE_MODE_IDLE_MS = 15 * _MINUTE_MS
WRITE_MODE_MAX_MS = 60 * _MINUTE_MS
FRESH_PASSWORD_MS = 5 * _MINUTE_MS
SESSION_MAX_MS = 90 * _DAY_MS

FAILURES_PER_LOCK = 5
FIRST_LOCK_MS = 15 * _MINUTE_MS
LATER_LOCK_MS = 60 * _MINUTE_MS

PASSWORD_MIN_LENGTH = 10


def is_write_mode(password_verified_at: int | None, last_write_at: int | None, now: int) -> bool:
    """Whether a parent may write (section 6 point 4).

    `password_verified_at` is `None` once locked by hand, `last_write_at` before the first saved
    change. A moment in the future means the clock was set back; the password is asked again.
    """
    if password_verified_at is None:
        return False
    latest = max(password_verified_at, last_write_at or password_verified_at)
    return (
        latest <= now <= latest + WRITE_MODE_IDLE_MS
        and now <= password_verified_at + WRITE_MODE_MAX_MS
    )


def is_password_fresh(password_verified_at: int | None, now: int) -> bool:
    """Whether export, import and deletion of the bank are allowed (section 6 point 4)."""
    if password_verified_at is None:
        return False
    return password_verified_at <= now <= password_verified_at + FRESH_PASSWORD_MS


def is_session_over(signed_in_at: int | None, now: int) -> bool:
    """Whether the absolute maximum since sign-in has passed (section 6 point 3)."""
    return signed_in_at is None or now >= signed_in_at + SESSION_MAX_MS


@dataclass(frozen=True)
class SignInLock:
    """Consecutive failed sign-ins of one account and the lock they caused (section 6 point 6)."""

    failed_attempts: int
    locked_until_utc_ms: int | None

    def is_locked(self, now: int) -> bool:
        return self.locked_until_utc_ms is not None and now < self.locked_until_utc_ms

    def after_failure(self, now: int) -> "SignInLock":
        """The count goes on after a lock ends, so only the very first lock is short."""
        failures = self.failed_attempts + 1
        if failures % FAILURES_PER_LOCK != 0:
            return SignInLock(failures, self.locked_until_utc_ms)
        duration = FIRST_LOCK_MS if failures == FAILURES_PER_LOCK else LATER_LOCK_MS
        return SignInLock(failures, now + duration)


def clean_sign_in_name(text: str) -> str:
    """The sign-in name as stored and compared, so that names are unique regardless of case."""
    folded = unicodedata.normalize("NFKC", clean_name(text)).casefold()
    # Again, because folding can lengthen the name and NFKC can put a space at its start.
    return clean_name(unicodedata.normalize("NFKC", folded))


def check_new_password(password: str, confirmation: str) -> None:
    """Refuse a new password as it was typed, without trimming it (section 5 point 5).

    Common passwords are not checked here: their list comes with Django.
    """
    if password != confirmation:
        raise PasswordMismatch
    for position, character in enumerate(password):
        if character <= "\x1f":
            raise ControlCharacterError(position=position)
    if len(password) < PASSWORD_MIN_LENGTH:
        raise PasswordTooShort(length=len(password), minimum=PASSWORD_MIN_LENGTH)
