"""Access to the single `app_state` row."""

import secrets

from persistence.models import AppState


def ensure_app_state() -> AppState:
    """Return the `app_state` row; create it, not ready and with a new token key, if missing.

    A migration must not create the row: flushing the test database would remove it.
    """
    state, _created = AppState.objects.get_or_create(id=1, defaults={"token_key": _new_token_key()})
    return state


def withdraw_all_tokens() -> None:
    """Make every issued request token invalid and the bank not ready (TIM-018 point 6).

    For the transaction that replaces the bank; a passed startup check makes it ready again.
    """
    ensure_app_state()
    AppState.objects.update(is_ready=False, token_key=_new_token_key())


def _new_token_key() -> str:
    return secrets.token_hex(32)
