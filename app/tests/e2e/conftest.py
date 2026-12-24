"""The running app on a fake clock, with one parent account."""

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.test import Client

from domain.bank import BankService
from domain.clock import FakeClock
from domain.configuration import ConfigurationService
from domain.matching_rules import MatchingService
from domain.operations import LedgerService
from mfb import services
from mfb.deletion import BankDeletion
from mfb.exports import BankExports
from mfb.imports import BankImports
from mfb.jobs import BackgroundJobs, Job
from persistence import startup
from persistence.accounts import ParentAccounts
from persistence.gateway import DomainWriteGateway
from persistence.models import ParentAccount
from persistence.overview import BankOverview
from persistence.settlement import InterestSettler
from tests.integration.test_bank_data import fill
from tests.integration.test_settlement import Bank

T = 1_783_871_880_000
PASSWORD = "correct horse battery"  # noqa: S105 - test data

type SignIn = Callable[..., Any]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Clock of the whole server process, also used by its accounts."""
    fake = FakeClock(T)
    monkeypatch.setattr(services, "clock", fake)
    monkeypatch.setattr(services, "accounts", ParentAccounts(fake))
    monkeypatch.setattr(services, "overview", BankOverview(fake))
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


@pytest.fixture
def server(db: None, monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> Iterator[None]:
    """The shared objects of a server that has just started, without a bank.

    For tests with jobs, which need `transaction=True`.
    """
    shutil.rmtree(settings.WORK_DIR, ignore_errors=True)
    shutil.rmtree(settings.SNAPSHOT_DIR, ignore_errors=True)
    start_server(monkeypatch, clock)
    yield
    if (job := services.jobs.current) is not None:
        assert job.wait(10)


def start_server(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    """Give the process new shared objects, as a start of the server does."""
    monkeypatch.setattr(startup, "_passed_in_this_process", False)
    startup.run_startup_check()
    gateway = DomainWriteGateway(clock, InterestSettler())
    jobs = BackgroundJobs()
    monkeypatch.setattr(services, "gateway", gateway)
    monkeypatch.setattr(services, "bank", BankService(gateway))
    monkeypatch.setattr(services, "configuration", ConfigurationService(gateway))
    monkeypatch.setattr(services, "ledger", LedgerService(gateway))
    monkeypatch.setattr(services, "matching", MatchingService(gateway))
    monkeypatch.setattr(services, "jobs", jobs)
    monkeypatch.setattr(services, "overview", BankOverview(clock))
    exports, imports = BankExports(clock, gateway, jobs), BankImports(clock, gateway, jobs)
    deletion = BankDeletion(clock, gateway, jobs, exports, imports)
    monkeypatch.setattr(services, "exports", exports)
    monkeypatch.setattr(services, "imports", imports)
    monkeypatch.setattr(services, "deletion", deletion)


@pytest.fixture
def bank(server: None, activated_bank: FakeClock, clock: FakeClock) -> Bank:
    """A bank with every kind of row, on the clock of the server."""
    return fill(services.gateway, clock)


@pytest.fixture
def parent(client: Client, bank: Bank, eva: ParentAccount, sign_in: SignIn) -> Client:
    """The browser of a parent who has just entered the password."""
    sign_in()
    return client


def current_job() -> Job:
    job = services.jobs.current
    assert job is not None
    return job


def work_files() -> list[Path]:
    return list(settings.WORK_DIR.iterdir()) if settings.WORK_DIR.exists() else []
