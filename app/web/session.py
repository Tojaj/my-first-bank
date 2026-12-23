"""The parent's session: its start, and the instants stored in it (spec section 6)."""

from django.contrib.auth import login
from django.contrib.auth.base_user import AbstractBaseUser
from django.http import HttpRequest

from mfb import services

# UTC milliseconds from the application clock.
SIGNED_IN_AT = "signed_in_at"
PASSWORD_AUTHENTICATED_AT = "password_authenticated_at"  # noqa: S105 - a key, not a password


def start_session(request: HttpRequest, account: AbstractBaseUser) -> None:
    """Sign in a parent whose password was just verified."""
    # login() alone keeps the session key when the same parent signs in again.
    request.session.flush()
    login(request, account)
    now = services.clock.now_utc_ms()
    request.session[SIGNED_IN_AT] = now
    request.session[PASSWORD_AUTHENTICATED_AT] = now
    request.session.clear_expired()
