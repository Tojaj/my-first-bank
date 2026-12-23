"""Signed one-time request tokens (issue #37)."""

import logging
import re

import pytest

from domain.clock import FakeClock
from domain.errors import InvalidRequestToken
from domain.requests import FormKind
from persistence.app_state import ensure_app_state
from persistence.models import AppState
from persistence.request_tokens import issue_token, verify_token
from tests.integration.test_parent_accounts import in_threads

pytestmark = pytest.mark.django_db

# Not a whole second, so that rounding the issue time would show in the age limit.
NOW = 1_798_000_000_999
THIRTY_DAYS_S = 2_592_000
UUID_V4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW)


@pytest.mark.parametrize("kind", FormKind)
def test_tim_018_token_roundtrip(clock: FakeClock, kind: FormKind):
    first = issue_token(kind, clock)
    second = issue_token(kind, clock)
    first_id = verify_token(kind, first, clock)
    assert UUID_V4.fullmatch(first_id)
    assert verify_token(kind, first, clock) == first_id
    assert first != second
    assert verify_token(kind, second, clock) != first_id


def test_tim_018_token_age_limit(clock: FakeClock):
    token = issue_token(FormKind.DEPOSIT, clock)
    clock.advance(THIRTY_DAYS_S * 1000)
    assert verify_token(FormKind.DEPOSIT, token, clock)
    clock.advance(1)
    with pytest.raises(InvalidRequestToken):
        verify_token(FormKind.DEPOSIT, token, clock)
    clock.set(NOW + (THIRTY_DAYS_S + 1) * 1000)
    with pytest.raises(InvalidRequestToken):
        verify_token(FormKind.DEPOSIT, token, clock)


def test_tim_018_other_form_kind_rejected(clock: FakeClock):
    token = issue_token(FormKind.DEPOSIT, clock)
    with pytest.raises(InvalidRequestToken):
        verify_token(FormKind.BONUS, token, clock)


def test_tim_018_changed_token_key_rejected(clock: FakeClock):
    token = issue_token(FormKind.DEPOSIT, clock)
    AppState.objects.update(token_key="0" * 64)
    with pytest.raises(InvalidRequestToken):
        verify_token(FormKind.DEPOSIT, token, clock)


def test_tim_018_only_the_current_token_key_verifies(clock: FakeClock, settings):
    token = issue_token(FormKind.DEPOSIT, clock)
    settings.SECRET_KEY_FALLBACKS = [ensure_app_state().token_key]
    AppState.objects.update(token_key="0" * 64)
    with pytest.raises(InvalidRequestToken):
        verify_token(FormKind.DEPOSIT, token, clock)


def test_tim_018_tampered_or_empty_rejected(clock: FakeClock):
    token = issue_token(FormKind.DEPOSIT, clock)
    request_id, timestamp, signature = token.split(":")
    other_id = verify_token(FormKind.DEPOSIT, issue_token(FormKind.DEPOSIT, clock), clock)
    tampered = [
        "",
        ":",
        "::",
        request_id,
        f"{request_id}:{timestamp}",
        f"{request_id}:{timestamp}:",
        f"{other_id}:{timestamp}:{signature}",
        f"{request_id}:{timestamp}0:{signature}",
        f"{request_id}:{timestamp}:{signature[::-1]}",
        f"{token}x",
        f" {token}",
        "é:\x00:\ud800",
    ]
    for bad in tampered:
        with pytest.raises(InvalidRequestToken):
            verify_token(FormKind.DEPOSIT, bad, clock)


def test_tim_018_rejections_look_the_same_and_do_not_leak_the_token(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    token = issue_token(FormKind.DEPOSIT, clock)
    late = FakeClock(NOW + (THIRTY_DAYS_S + 1) * 1000)
    attempts = [
        (FormKind.DEPOSIT, token, late),
        (FormKind.BONUS, token, clock),
        (FormKind.DEPOSIT, f"{token}x", clock),
        (FormKind.DEPOSIT, "", clock),
    ]
    for kind, text, at in attempts:
        with pytest.raises(InvalidRequestToken) as caught:
            verify_token(kind, text, at)
        assert caught.value.args == ()
        # A chained BadSignature would put the signature in a logged traceback.
        assert caught.value.__cause__ is None
        assert caught.value.__context__ is None
    signature = token.rsplit(":", 1)[1]
    assert signature not in caplog.text


def test_tim_010_token_survives_clock_set_back(clock: FakeClock):
    token = issue_token(FormKind.DEPOSIT, clock)
    clock.set(NOW - 365 * 86_400_000)
    assert verify_token(FormKind.DEPOSIT, token, clock)


@pytest.mark.django_db(transaction=True)
def test_tim_018_first_tokens_at_once_use_one_key(clock: FakeClock):
    """Forms opened at once on a new server, before anything created the `app_state` row."""
    tokens = in_threads(8, lambda _: issue_token(FormKind.DEPOSIT, clock))
    assert AppState.objects.count() == 1
    ids = {verify_token(FormKind.DEPOSIT, str(token), clock) for token in tokens}
    assert len(ids) == 8
