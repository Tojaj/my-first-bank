"""SQLite connection settings and migrations (issues #33 and #106)."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from domain.clock import FakeClock
from domain.gateway import WriteGateway
from persistence.models import AppState, RequestResult
from persistence.startup import StartupStatus, run_startup_check
from tests.integration.test_models import BANK_TABLES
from tests.integration.test_settlement import SUNDAY, WEEK, Bank, completed

pytestmark = pytest.mark.django_db


def _pragma(name: str) -> object:
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA {name}")
        return cursor.fetchone()[0]


def test_each_test_run_has_its_own_database(tmp_path_factory: pytest.TempPathFactory):
    # Two runs with one file replace each other's tables (issue #180).
    (_, _, file), *_ = connection.cursor().execute("PRAGMA database_list").fetchall()
    assert Path(file).is_relative_to(tmp_path_factory.getbasetemp().resolve())


def test_dat_016_foreign_keys_and_wal():
    assert _pragma("foreign_keys") == 1
    assert _pragma("journal_mode") == "wal"


def test_dat_017_requests_wait_30_seconds_for_a_long_write():
    assert _pragma("busy_timeout") == 120_000


@pytest.mark.django_db(transaction=True)
def test_dat_016_transactions_take_the_write_lock_at_start():
    with CaptureQueriesContext(connection) as queries, transaction.atomic():
        pass
    assert queries.captured_queries[0]["sql"] == "BEGIN IMMEDIATE"


def test_spr_031_no_missing_migrations():
    # Exits with status 1 (SystemExit) when a model change has no migration.
    call_command("makemigrations", check=True, dry_run=True, verbosity=0)


def test_no_default_user_table():
    tables = set(connection.introspection.table_names())
    assert {"app_state", "request_results", "django_session", "parent_accounts"} <= tables
    assert "auth_user" not in tables


def _all_rows() -> dict[str, list[tuple[Any, ...]]]:
    """Every row of the bank and of the server-local tables, read without the models.

    Without the marker of the interest banner, which migration 0006 adds; it has its own test.
    """
    rows = {}
    with connection.cursor() as cursor:
        for model in (*BANK_TABLES, AppState, RequestResult):
            table = model._meta.db_table
            cursor.execute(f"SELECT * FROM {table} ORDER BY 1")  # noqa: S608 - our own tables
            keep = [
                i
                for i, column in enumerate(cursor.description)
                if column[0] != "closed_cycle_utc_ms"
            ]
            rows[table] = [tuple(row[i] for i in keep) for row in cursor.fetchall()]
    return rows


@pytest.fixture
def migrate_back_to_0003(transactional_db: None) -> Iterator[Callable[[], None]]:
    """Take the schema back to the one before accounts; the latest returns after the test."""

    def migrate_back() -> None:
        call_command("migrate", "persistence", "0003", verbosity=0)
        # A server of that version has none of Django's account tables either.
        call_command("migrate", "auth", "zero", verbosity=0)
        call_command("migrate", "contenttypes", "zero", verbosity=0)

    yield migrate_back
    call_command("migrate", verbosity=0)


def _upgrade_keeps_rows(migrate_back: Callable[[], None]) -> dict[str, list[tuple[Any, ...]]]:
    migrate_back()
    tables = connection.introspection.table_names()
    assert not {t for t in tables if t.startswith(("parent_", "auth_", "django_content_type"))}
    before = _all_rows()
    call_command("migrate", verbosity=0)
    assert _all_rows() == before
    return before


@pytest.mark.django_db(transaction=True)
def test_spr_031_accounts_migration_keeps_an_empty_bank(
    migrate_back_to_0003: Callable[[], None],
):
    rows = _upgrade_keeps_rows(migrate_back_to_0003)
    assert not any(rows.values())
    assert run_startup_check().status is StartupStatus.PASSED


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("cycles", ["none", "completed and due"])
def test_spr_031_accounts_migration_keeps_the_bank(
    cycles: str,
    migrate_back_to_0003: Callable[[], None],
    activated_gateway: WriteGateway,
    activated_bank: FakeClock,
):
    bank = Bank(activated_gateway, activated_bank)
    bank.bonus(bank.savings, 100_000)
    bank.withdraw(bank.savings, 10_000)
    if cycles == "completed and due":
        bank.settle(SUNDAY)
        assert completed() == [SUNDAY]

    rows = _upgrade_keeps_rows(migrate_back_to_0003)
    assert rows["items"]
    assert rows["request_results"]

    assert run_startup_check().status is StartupStatus.PASSED
    if cycles == "completed and due":
        # The cycle that became due during the upgrade is settled afterwards.
        bank.settle(SUNDAY + WEEK)
        assert completed() == [SUNDAY, SUNDAY + WEEK]


@pytest.fixture
def migrate_back_to_0004(transactional_db: None) -> Iterator[Callable[[], None]]:
    def migrate_back() -> None:
        call_command("migrate", "persistence", "0004", verbosity=0)

    yield migrate_back
    call_command("migrate", verbosity=0)


@pytest.mark.django_db(transaction=True)
def test_dat_017_token_key_migration_keeps_the_bank(
    migrate_back_to_0004: Callable[[], None],
    activated_gateway: WriteGateway,
    activated_bank: FakeClock,
):
    bank = Bank(activated_gateway, activated_bank)
    bank.bonus(bank.savings, 100_000)
    migrate_back_to_0004()
    before = _all_rows()
    call_command("migrate", verbosity=0)
    assert _all_rows() == before
    assert before["app_state"]
    assert run_startup_check().status is StartupStatus.PASSED
    bank.bonus(bank.savings, 1)


@pytest.fixture
def migrate_back_to_0005(transactional_db: None) -> Iterator[Callable[[], None]]:
    def migrate_back() -> None:
        call_command("migrate", "persistence", "0005", verbosity=0)

    yield migrate_back
    call_command("migrate", verbosity=0)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("weeks", [0, 2])
def test_section_7_3_migration_of_an_existing_bank(
    weeks: int,
    migrate_back_to_0005: Callable[[], None],
    activated_gateway: WriteGateway,
    activated_bank: FakeClock,
):
    bank = Bank(activated_gateway, activated_bank)
    bank.bonus(bank.savings, 100_000)
    if weeks:
        bank.settle(SUNDAY + (weeks - 1) * WEEK)
    migrate_back_to_0005()
    before = _all_rows()
    call_command("migrate", verbosity=0)
    assert _all_rows() == before
    latest = SUNDAY + (weeks - 1) * WEEK if weeks else None
    assert AppState.objects.get().closed_cycle_utc_ms == latest
