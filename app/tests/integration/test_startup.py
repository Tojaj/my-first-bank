"""The startup check on healthy and damaged ledgers (issue #39)."""

import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from django.db import OperationalError, connection

from persistence import startup
from persistence.app_state import ensure_app_state
from persistence.models import AppState, Envelope
from persistence.startup import Finding, StartupResult, StartupStatus, run_startup_check
from tests.integration.test_models import (
    BANK_TABLES,
    CYCLE_MS,
    MAX,
    make_cycle,
    make_cycle_row,
    make_envelope,
    make_item,
    make_operation,
)

APP_DIR = Path(__file__).resolve().parents[2]
HOUR_MS = 3_600_000

pytestmark = pytest.mark.django_db

# For damage that the test case itself would refuse at its end: broken foreign keys.
real_commits = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def _ready_from_the_previous_run(db: None) -> None:
    """Start from `is_ready = true`, so that every test also proves it is withdrawn."""
    ensure_app_state()
    AppState.objects.update(is_ready=True)


def is_ready() -> bool:
    return AppState.objects.get().is_ready


def sql(statement: str, *params: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute(statement, params)


@contextmanager
def checks_off() -> Iterator[None]:
    """Let raw SQL store what the CHECK constraints refuse."""
    sql("PRAGMA ignore_check_constraints = ON")
    try:
        yield
    finally:
        sql("PRAGMA ignore_check_constraints = OFF")


def make_transfer(sequence: int, source: Envelope, target: Envelope, halers: int) -> str:
    operation = make_operation(sequence)
    make_item(operation, source, type="TRANSFER", balance_delta_halers=-halers)
    make_item(operation, target, type="TRANSFER", balance_delta_halers=halers)
    return operation.operation_id


def bank_rows() -> list[list[tuple[object, ...]]]:
    return [list(model.objects.order_by("pk").values_list()) for model in BANK_TABLES]


def assert_inconsistent(*findings: Finding) -> None:
    before = bank_rows()
    assert run_startup_check() == StartupResult(StartupStatus.INCONSISTENT, findings)
    assert is_ready() is False
    assert bank_rows() == before


def assert_passes() -> None:
    before = bank_rows()
    assert run_startup_check() == StartupResult(StartupStatus.PASSED)
    assert is_ready() is True
    assert bank_rows() == before


def test_dat_012_empty_bank_passes():
    AppState.objects.all().delete()  # the very first start
    assert_passes()


def test_dat_012_healthy_ledger_passes():
    source = make_envelope()
    target = make_envelope(source.profile)
    make_item(make_operation(1), source, balance_delta_halers=MAX)
    make_transfer(2, source, target, MAX)  # leaves exactly 0 and exactly the maximum
    cycle = make_cycle()
    make_cycle_row(cycle, source)
    interest = make_operation(3, operation_id=f"interest:{cycle.cycle_id}")
    other = make_envelope(source.profile)
    for envelope in (source, other):
        make_item(interest, envelope, type="INTEREST", cycle=cycle)
    next_cycle = make_cycle(CYCLE_MS + 1)
    make_item(make_operation(4), source, type="INTEREST", cycle=next_cycle)
    assert_passes()


def test_spr_031_schema_version_is_the_last_persistence_migration():
    run_startup_check()
    names = sorted(path.stem for path in (APP_DIR / "persistence/migrations").glob("0*.py"))
    assert AppState.objects.get().schema_version == names[-1]


def test_dat_013_missing_transfer_side():
    source, target = make_envelope(), make_envelope()
    make_item(make_operation(1), source, balance_delta_halers=500)
    operation_id = make_transfer(2, source, target, 100)
    sql("DELETE FROM items WHERE operation_id = %s AND balance_delta_halers > 0", operation_id)
    assert_inconsistent(Finding("transfer_sides", (operation_id,)))


def test_dat_013_transfer_sides_are_not_opposite():
    source, target = make_envelope(), make_envelope()
    make_item(make_operation(1), source, balance_delta_halers=500)
    operation_id = make_transfer(2, source, target, 100)
    sql(
        "UPDATE items SET balance_delta_halers = 99"
        " WHERE operation_id = %s AND balance_delta_halers > 0",
        operation_id,
    )
    assert_inconsistent(Finding("transfer_sides", (operation_id,)))


def test_dat_013_transfer_with_three_sides():
    source, target = make_envelope(), make_envelope()
    make_item(make_operation(1), source, balance_delta_halers=500)
    operation = make_operation(2)
    for envelope, delta in ((source, -100), (target, 60), (target, 40)):
        make_item(operation, envelope, type="TRANSFER", balance_delta_halers=delta)
    assert_inconsistent(Finding("transfer_sides", (operation.operation_id,)))


def test_dat_013_negative_balance():
    envelope = make_envelope()
    make_item(make_operation(1), envelope, balance_delta_halers=100)
    make_item(make_operation(2), envelope, type="WITHDRAWAL", balance_delta_halers=-101)
    assert_inconsistent(Finding("envelope_balance", (envelope.id,)))


def test_dat_013_balance_above_limit():
    envelope = make_envelope()
    make_item(make_operation(1), envelope, balance_delta_halers=MAX)
    make_item(make_operation(2), envelope, balance_delta_halers=1)
    assert_inconsistent(Finding("envelope_balance", (envelope.id,)))


def test_dat_013_sum_overflow_is_damage():
    # The sum fails with a database error, but the refused values are already proof (point 5).
    envelope = make_envelope()
    with checks_off():
        for sequence in (1, 2):
            make_item(make_operation(sequence), envelope, balance_delta_halers=2**63 - 1)
    result = run_startup_check()
    assert result.status == StartupStatus.INCONSISTENT
    assert [finding.check for finding in result.findings] == ["database_integrity"]
    assert is_ready() is False


@real_commits
def test_dat_013_orphan_item():
    item = make_item(make_operation(1), make_envelope())
    with connection.constraint_checks_disabled():
        sql("DELETE FROM operations")
    assert_inconsistent(Finding("foreign_keys", (f"items:{item.item_id}",)))


@real_commits
def test_dat_013_interest_of_an_unknown_cycle():
    cycle = make_cycle()
    item = make_item(make_operation(1), make_envelope(), type="INTEREST", cycle=cycle)
    with connection.constraint_checks_disabled():
        sql("DELETE FROM completed_cycles")
    assert_inconsistent(
        Finding("foreign_keys", (f"items:{item.item_id}",)),
        Finding("interest_cycle", (item.item_id,)),
    )


def test_dat_013_interest_without_a_cycle():
    with checks_off():
        item = make_item(make_operation(1), make_envelope(), type="INTEREST")
        result = run_startup_check()
    assert result.status == StartupStatus.INCONSISTENT
    assert Finding("interest_cycle", (item.item_id,)) in result.findings


def test_dat_013_interest_paid_twice_in_a_cycle():
    envelope, cycle = make_envelope(), make_cycle()
    # The test's rollback brings the index back.
    sql("DROP INDEX item_single_interest_per_cycle")
    for sequence in (1, 2):
        make_item(make_operation(sequence), envelope, type="INTEREST", cycle=cycle)
    assert_inconsistent(Finding("interest_repeated", (f"{envelope.id}:{cycle.cycle_id}",)))


def test_dat_013_findings_carry_no_texts(caplog: pytest.LogCaptureFixture):
    envelope = make_envelope(name="Secret name")
    with checks_off():
        make_item(make_operation(1), envelope, note="Secret note" * 50, balance_delta_halers=-1)
    result = run_startup_check()
    assert [finding.check for finding in result.findings] == [
        "database_integrity",
        "envelope_balance",
    ]
    assert envelope.id in caplog.text
    assert "Secret" not in f"{result} {caplog.text}"


def test_dat_013_sequence_gap_passes():
    envelope = make_envelope()
    make_item(make_operation(10), envelope)
    make_item(make_operation(12), envelope)
    assert_passes()


def test_dat_013_timestamps_out_of_order_pass():
    envelope = make_envelope()
    make_item(make_operation(10, posted_at_utc_ms=CYCLE_MS), envelope)
    make_item(make_operation(11, posted_at_utc_ms=CYCLE_MS - HOUR_MS), envelope)
    assert_passes()


def test_dat_014_incomplete_check_is_not_damage(caplog: pytest.LogCaptureFixture):
    # The test's rollback brings the table back.
    sql("ALTER TABLE items RENAME TO items_elsewhere")
    assert run_startup_check() == StartupResult(StartupStatus.INCOMPLETE)
    assert is_ready() is False
    assert [record.levelno for record in caplog.records] == [logging.ERROR]
    assert "no such table: items" in caplog.text


def test_dat_014_ready_after_repair():
    envelope = make_envelope()
    make_item(make_operation(1), envelope, type="WITHDRAWAL", balance_delta_halers=-100)
    assert run_startup_check().status == StartupStatus.INCONSISTENT
    assert is_ready() is False
    make_item(make_operation(2), envelope, balance_delta_halers=100)
    assert_passes()


def test_dat_012_last_result_is_kept(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(startup, "_last_result", None)
    during: list[StartupResult | None] = []

    def settle() -> None:
        during.append(startup.last_startup_result())

    for _ in range(2):
        passed = run_startup_check(settle)
        assert startup.last_startup_result() == passed
    # While a check runs, the result of the previous one says nothing.
    assert during == [None, None]

    make_item(make_operation(1), make_envelope(), type="WITHDRAWAL", balance_delta_halers=-1)
    damaged = run_startup_check()
    assert startup.last_startup_result() == damaged
    assert damaged.status is StartupStatus.INCONSISTENT


def test_dat_012_unexpected_error_leaves_an_unfinished_check(monkeypatch: pytest.MonkeyPatch):
    def fail() -> list[str]:
        raise RuntimeError

    monkeypatch.setattr(startup, "_last_result", None)
    monkeypatch.setattr(startup, "_CHECKS", (("broken", fail),))
    with pytest.raises(RuntimeError):
        run_startup_check()
    assert startup.last_startup_result() == StartupResult(StartupStatus.INCOMPLETE)


def test_dat_016_check_leaves_later_writes_immediate(monkeypatch: pytest.MonkeyPatch):
    database: Any = connection
    during: list[str] = []

    def passes() -> list[str]:
        during.append(database.transaction_mode)
        return []

    def fails() -> list[str]:
        during.append(database.transaction_mode)
        raise OperationalError("database is locked")

    for check, status in ((passes, StartupStatus.PASSED), (fails, StartupStatus.INCOMPLETE)):
        monkeypatch.setattr(startup, "_CHECKS", (("check", check),))
        assert run_startup_check().status is status
        assert database.transaction_mode == "IMMEDIATE"
    # The check itself lets pages store their sessions meanwhile.
    assert during == ["DEFERRED", "DEFERRED"]


def _start_and_get_healthz(db_path: Path) -> subprocess.CompletedProcess[str]:
    """Load `mfb.wsgi` in a new process, as gunicorn does, and request /healthz."""
    code = (
        "from mfb.wsgi import application\n"
        "from django.test import Client\n"
        "from persistence.models import AppState\n"
        "print(Client().get('/healthz', headers={'host': 'localhost'}).content.decode())\n"
        "try:\n    print(AppState.objects.get().is_ready)\n"
        "except Exception as error:\n    print(type(error).__name__)\n"
    )
    return subprocess.run(  # noqa: S603 - fixed code from this test
        [sys.executable, "-c", code],
        cwd=APP_DIR,
        env={**os.environ, "MFB_DB_PATH": str(db_path), "MFB_ALLOWED_HOSTS": "localhost"},
        capture_output=True,
        text=True,
        check=False,
    )


def test_dat_012_server_start_runs_the_check(tmp_path: Path):
    db_path = tmp_path / "db.sqlite3"
    env = {**os.environ, "MFB_DB_PATH": str(db_path)}
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--verbosity=0"], cwd=APP_DIR, env=env, check=True
    )
    result = _start_and_get_healthz(db_path)
    assert (result.returncode, result.stdout) == (0, "ok\nTrue\n"), result.stderr


def test_dat_014_server_starts_without_any_table(tmp_path: Path):
    result = _start_and_get_healthz(tmp_path / "db.sqlite3")
    assert (result.returncode, result.stdout) == (0, "ok\nOperationalError\n"), result.stderr
    assert "no such table: app_state" in result.stderr
