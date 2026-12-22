"""Access to the single `app_state` row."""

import secrets

from persistence.models import AppState


def ensure_app_state() -> AppState:
    """Return the `app_state` row; create it, not ready and with a new token key, if missing.

    A migration must not create the row: flushing the test database would remove it.
    """
    state, _created = AppState.objects.get_or_create(
        id=1, defaults={"token_key": secrets.token_hex(32)}
    )
    return state
