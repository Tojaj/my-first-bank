"""Backups that move or copy a bank to another server (issue #135).

Parents export and import only through the browser, on a `FakeClock`. The bank itself is filled
through the domain services, because there are no bank screens yet.
"""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from django.db import connection
from django.test import Client
from pytest_django import Settings

from domain.clock import FakeClock
from mfb import services
from persistence.accounts import ParentAccounts
from persistence.bank_data import load_bank
from tests.e2e import test_export as export_page
from tests.e2e import test_import as import_page
from tests.e2e.conftest import start_server
from tests.integration.test_bank_data import bank_rows
from tests.scenarios.family_bank import FamilyBank, prague
from tests.scenarios.test_access_scenarios import set_up

# transaction=True: jobs have connections of their own, and a snapshot needs committed data.
pytestmark = pytest.mark.django_db(transaction=True)


class Installation:
    """A server with a database file, a data directory and a browser of its own.

    One process can run only one of them at a time, so going to another one restarts the server.
    """

    def __init__(self, start: Callable[[Path], None], directory: Path) -> None:
        self._start = start
        self._directory = directory
        self._browser = Client()
        self.switch_on()
        assert load_bank() is None
        set_up(self._browser)

    def switch_on(self) -> None:
        self._start(self._directory)

    def export(self) -> bytes:
        """Create a backup, download it and confirm that it is saved."""
        page = export_page.start(self._browser)
        content = export_page.download(self._browser, page)
        assert export_page.confirm(self._browser, page).status_code == 302
        return content

    def restore(self, backup: bytes) -> None:
        # Uploading also checks that the summary warns about two parallel histories.
        summary = import_page.upload(self._browser, backup)
        assert import_page.WARNING in summary.text
        page = import_page.confirm(self._browser, summary)
        assert import_page.REPLACED in page.text

    def balances_in_snapshots(self) -> list[int]:
        """The sum of all envelopes in each snapshot, the smallest first."""
        totals = []
        for path in (self._directory / "snapshots").iterdir():
            with closing(sqlite3.connect(path)) as db:
                totals += db.execute("SELECT sum(balance_delta_halers) FROM items").fetchone()
        return sorted(totals)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """The clock of both servers."""
    fake = FakeClock(prague("2026-07-12", "17:58"))
    monkeypatch.setattr(services, "clock", fake)
    monkeypatch.setattr(services, "accounts", ParentAccounts(fake))
    return fake


@pytest.fixture
def install(
    clock: FakeClock, settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[Callable[[str], Installation]]:
    """Set up an empty installation with its first parent, and switch it on."""
    settings.SETUP_CODE = ""
    empty = tmp_path / "empty.sqlite3"
    with connection.cursor() as cursor:
        cursor.execute("VACUUM INTO %s", [str(empty)])

    def start(directory: Path) -> None:
        connection.close()
        # New connections, also those of jobs, open this file.
        monkeypatch.setitem(connection.settings_dict, "NAME", str(directory / "db.sqlite3"))
        settings.WORK_DIR = directory / "mfb-work"
        settings.SNAPSHOT_DIR = directory / "snapshots"
        start_server(monkeypatch, clock)

    def install(name: str) -> Installation:
        directory = tmp_path / name
        directory.mkdir()
        (directory / "db.sqlite3").write_bytes(empty.read_bytes())
        return Installation(start, directory)

    yield install
    # The next test opens the usual test database again.
    connection.close()


def test_spr_001_move_to_a_new_server(clock: FakeClock, install: Callable[[str], Installation]):
    old = install("old")
    bank = FamilyBank(clock=clock)
    bank.deposit(bank.savings, 100_000)
    backup = old.export()
    before = bank_rows()

    new = install("new")
    new.restore(backup)
    assert bank_rows() == before
    bank.deposit(bank.savings, 50_000)
    assert bank.balance(bank.savings) == 150_000
    bank.tick_at("2026-07-12", "18:00")
    assert bank.items(bank.savings) == [
        ("CHILD_DEPOSIT", 100_000),
        ("CHILD_DEPOSIT", 50_000),
        ("INTEREST", 1_500),
    ]


def test_spr_001_fork_is_not_merged(clock: FakeClock, install: Callable[[str], Installation]):
    a = install("a")
    bank = FamilyBank(clock=clock)
    bank.deposit(bank.savings, 100_000)
    backup = a.export()
    a.restore(backup)
    b = install("b")
    b.restore(backup)

    # The same bank goes on differently in each of them.
    bank.withdraw(bank.savings, 30_000)
    history_b = bank_rows()
    backup_b = b.export()
    a.switch_on()
    bank.deposit(bank.savings, 20_000)
    assert bank.balance(bank.savings) == 120_000

    a.restore(backup_b)
    assert bank_rows() == history_b
    assert bank.items(bank.savings) == [("CHILD_DEPOSIT", 100_000), ("WITHDRAWAL", -30_000)]
    # The deposit on A remains only in the copy from just before the import.
    assert a.balances_in_snapshots() == [100_000, 120_000]


def test_spr_001_three_weeks_later(clock: FakeClock, install: Callable[[str], Installation]):
    old = install("old")
    bank = FamilyBank(clock=clock)
    bank.deposit(bank.savings, 100_000)
    backup = old.export()

    clock.set(prague("2026-07-27", "09:00"))
    install("new").restore(backup)
    # Settled in order, without another question to the parent.
    assert bank.cycles() == [
        prague(day, "18:00") for day in ("2026-07-12", "2026-07-19", "2026-07-26")
    ]
    assert bank.items(bank.savings) == [
        ("CHILD_DEPOSIT", 100_000),
        ("INTEREST", 1_000),
        ("INTEREST", 1_010),
        ("INTEREST", 1_020),
    ]
    assert bank.balance(bank.savings) == 103_030
