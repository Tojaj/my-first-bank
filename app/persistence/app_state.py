"""Access to the single `app_state` row."""

import secrets

from django.db.models import Max, Q

from persistence.models import AppState, CompletedCycle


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


def close_past_cycles() -> None:
    """Announce only the interest of cycles that come after those stored now (section 7 point 3).

    For the transaction that replaces or deletes the bank.
    """
    latest = CompletedCycle.objects.aggregate(latest=Max("scheduled_for"))["latest"]
    AppState.objects.update(closed_cycle_utc_ms=latest)


def close_cycle(scheduled_for_utc_ms: int) -> None:
    """Remember that the interest up to this cycle was seen; never goes back to an older one."""
    AppState.objects.filter(
        Q(closed_cycle_utc_ms=None) | Q(closed_cycle_utc_ms__lt=scheduled_for_utc_ms)
    ).update(closed_cycle_utc_ms=scheduled_for_utc_ms)


def _new_token_key() -> str:
    return secrets.token_hex(32)
