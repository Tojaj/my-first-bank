"""The running app on a fake clock, with one parent account."""

from collections.abc import Callable
from typing import Any

import pytest
from django.test import Client

from domain.clock import FakeClock
from persistence.accounts import ParentAccounts
from persistence.models import ParentAccount

T = 1_783_871_880_000
PASSWORD = "correct horse battery"  # noqa: S105 - test data

type SignIn = Callable[..., Any]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Clock of the whole server process, also used by its accounts."""
    from mfb import services

    fake = FakeClock(T)
    monkeypatch.setattr(services, "clock", fake)
    monkeypatch.setattr(services, "accounts", ParentAccounts(fake))
    return fake


@pytest.fixture
def eva(db: None, clock: FakeClock) -> ParentAccount:
    return ParentAccounts(clock).create("eva", "Eva Nová", PASSWORD, PASSWORD)


@pytest.fixture
def sign_in(client: Client, eva: ParentAccount) -> SignIn:
    """Submit the sign-in form, by default correctly and in the browser of `client`."""

    def submit(
        password: str = PASSWORD,
        *,
        name: str = "eva",
        url: str = "/sign-in",
        browser: Client = client,
    ) -> Any:
        return browser.post(url, {"sign_in_name": name, "password": password})

    return submit
