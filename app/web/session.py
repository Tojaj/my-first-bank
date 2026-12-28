"""The parent's session: its start, write mode, and what is stored in it (spec section 6)."""

import json
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.base_user import AbstractBaseUser
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext

from domain.access import (
    WRITE_MODE_IDLE_MS,
    WRITE_MODE_MAX_MS,
    is_password_fresh,
    is_write_mode,
)
from mfb import services

# Requests with other methods want to change something.
READING_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# UTC milliseconds from the application clock.
SIGNED_IN_AT = "signed_in_at"
PASSWORD_AUTHENTICATED_AT = "password_authenticated_at"  # noqa: S105 - a key, not a password
LAST_PARENT_WRITE_AT = "last_parent_write_at"

# What the parent typed into the last refused form, with the address of the form.
TYPED_VALUES = "typed_values"
TYPED_VALUES_MAX_BYTES = 10_000


def start_session(request: HttpRequest, account: AbstractBaseUser) -> None:
    """Sign in a parent whose password was just verified."""
    # login() alone keeps the session key when the same parent signs in again.
    request.session.flush()
    login(request, account)
    now = services.clock.now_utc_ms()
    request.session[SIGNED_IN_AT] = now
    request.session[PASSWORD_AUTHENTICATED_AT] = now
    request.session.clear_expired()


def unlock(request: HttpRequest, account: AbstractBaseUser) -> None:
    """Start write mode again after the password of the signed-in parent was just verified."""
    # Also gives the session a new key. Without this, the session would end if the verification
    # stored a stronger hash of the same password.
    update_session_auth_hash(request, account)
    request.session[PASSWORD_AUTHENTICATED_AT] = services.clock.now_utc_ms()
    request.session.pop(LAST_PARENT_WRITE_AT, None)


def lock(request: HttpRequest) -> None:
    """Switch to child view; the parent stays signed in."""
    request.session.pop(PASSWORD_AUTHENTICATED_AT, None)
    request.session.pop(LAST_PARENT_WRITE_AT, None)
    # A new key. A page still in progress stores the whole session as it read it before; under
    # the same key that would bring write mode back.
    request.session.cycle_key()


def saved(request: HttpRequest, url: str) -> HttpResponse:
    """The response of every view after a successful write; it restarts the 15 minutes."""
    request.session[LAST_PARENT_WRITE_AT] = services.clock.now_utc_ms()
    request.session.pop(TYPED_VALUES, None)
    return redirect(url)


def keep_typed_values(request: HttpRequest, values: dict[str, list[str]]) -> bool:
    """Keep the values of one refused form until it is opened again; False if they are too long."""
    request.session.pop(TYPED_VALUES, None)
    if (
        len(json.dumps(values, ensure_ascii=False).encode(errors="replace"))
        > TYPED_VALUES_MAX_BYTES
    ):
        return False
    request.session[TYPED_VALUES] = {"path": request.get_full_path(), "values": values}
    return True


def take_typed_values(request: HttpRequest) -> dict[str, list[str]] | None:
    """Return the values kept for the form at this address, and forget them.

    With its query, on which the meaning of the values may depend.
    """
    kept = request.session.get(TYPED_VALUES)
    if kept is None or kept["path"] != request.get_full_path():
        return None
    del request.session[TYPED_VALUES]
    return kept["values"]


def entries_kept_message() -> str:
    return gettext("Nothing was saved yet. What you entered is still in the form.")


def has_write_mode(request: HttpRequest) -> bool:
    return is_write_mode(
        request.session.get(PASSWORD_AUTHENTICATED_AT),
        request.session.get(LAST_PARENT_WRITE_AT),
        services.clock.now_utc_ms(),
    )


def write_mode_ends_at(request: HttpRequest) -> int | None:
    """The last moment of write mode without another saved change; None in child view."""
    if not has_write_mode(request):
        return None
    verified_at = request.session[PASSWORD_AUTHENTICATED_AT]
    latest = max(verified_at, request.session.get(LAST_PARENT_WRITE_AT, verified_at))
    return min(latest + WRITE_MODE_IDLE_MS, verified_at + WRITE_MODE_MAX_MS)


def write_mode_minutes(request: HttpRequest) -> int:
    """Minutes left until write mode ends without another saved change; 0 in child view."""
    end = write_mode_ends_at(request)
    return 0 if end is None else minutes_until(end)


def write_mode_seconds(request: HttpRequest) -> int:
    """After how many whole seconds write mode will be over; 0 in child view."""
    end = write_mode_ends_at(request)
    return 0 if end is None else max(0, end - services.clock.now_utc_ms()) // 1000 + 1


def has_fresh_password(request: HttpRequest) -> bool:
    return is_password_fresh(
        request.session.get(PASSWORD_AUTHENTICATED_AT), services.clock.now_utc_ms()
    )


def ask_for_password(
    request: HttpRequest, typed_values: dict[str, list[str]] | None = None
) -> HttpResponse:
    """Refuse the request; after unlocking, the browser opens its page but does not repeat it.

    `typed_values` are what that page can then show in its form again.
    """
    if request.method not in READING_METHODS:
        if typed_values is not None and keep_typed_values(request, typed_values):
            messages.warning(request, entries_kept_message())
        else:
            messages.warning(request, gettext("Nothing was saved. Unlock, then repeat the step."))
    query = urlencode({"next": request.get_full_path()}, safe="/")
    # 303 makes the browser use GET whatever the refused method was.
    return HttpResponseRedirect(f"{reverse('unlock')}?{query}", status=303)


def minutes_until(end_utc_ms: int) -> int:
    """Rounded up, and at least 1 even if the end has just passed."""
    return max(1, -(-(end_utc_ms - services.clock.now_utc_ms()) // 60_000))
