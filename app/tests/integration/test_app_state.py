"""Server-local tables: app_state and request_results (issue #33)."""

import re
import uuid

import pytest
from django.db import IntegrityError

from persistence.app_state import ensure_app_state
from persistence.models import AppState, RequestResult

# transaction=True: a refused INSERT must not break the queries that follow it.
pytestmark = pytest.mark.django_db(transaction=True)


def test_dat_017_app_state_single_row():
    ensure_app_state()
    with pytest.raises(IntegrityError):
        AppState.objects.create(id=2, token_key="x")  # noqa: S106 - not a real key
    assert AppState.objects.count() == 1


def test_dat_017_ensure_app_state_keeps_token_key():
    first = ensure_app_state()
    second = ensure_app_state()
    assert re.fullmatch(r"[0-9a-f]{64}", first.token_key)
    assert second.token_key == first.token_key
    assert second.is_ready is False


def test_dat_017_ensure_app_state_uses_a_new_random_key_per_database():
    first_key = ensure_app_state().token_key
    AppState.objects.all().delete()
    assert ensure_app_state().token_key != first_key


def test_dat_017_token_key_is_not_in_the_text_form():
    state = ensure_app_state()
    assert state.token_key not in f"{state} {state!r}"


def test_tim_018_request_id_unique():
    request_id = str(uuid.uuid4())
    row = {"form_kind": "deposit", "result": {"ok": True}, "created_at_utc_ms": 1}
    RequestResult.objects.create(request_id=request_id, **row)
    with pytest.raises(IntegrityError):
        RequestResult.objects.create(request_id=request_id, **row)
    assert RequestResult.objects.get(request_id=request_id).result == {"ok": True}
