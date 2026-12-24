"""The server tick and the settlement at start (issue #83)."""

import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from django.db import OperationalError, connection

from domain.clock import FakeClock
from domain.errors import LedgerInconsistent
from domain.gateway import WriteGateway
from domain.operations import LedgerService
from mfb.tick import Tick
from persistence import startup
from persistence.gateway import DomainWriteGateway
from persistence.models import AppState, Operation
from persistence.settlement import InterestSettler
from persistence.startup import StartupResult, StartupStatus, run_startup_check
from tests.integration.test_models import make_envelope, make_item, make_operation
from tests.integration.test_settlement import SUNDAY, WEEK, Bank, balance, completed, stored

APP_DIR = Path(__file__).resolve().parents[2]

# Real commits: the tick closes its connection, and with it a transaction around the test.
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def bank(activated_gateway: WriteGateway, activated_bank: FakeClock) -> Bank:
    bank = Bank(activated_gateway, activated_bank)
    bank.bonus(bank.savings, 100_000)
    return bank


class FailingOnce(InterestSettler):
    """Raises the given error the first time, then settles."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self._error: Exception | None = error

    def settle_due(self, now_utc_ms: int) -> None:
        if self._error is not None:
            error, self._error = self._error, None
            raise error
        super().settle_due(now_utc_ms)


def levels(caplog: pytest.LogCaptureFixture) -> list[int]:
    return [record.levelno for record in caplog.records]


def test_tim_021_tick_settles_a_due_cycle(
    bank: Bank, activated_gateway: WriteGateway, caplog: pytest.LogCaptureFixture
):
    tick = Tick(activated_gateway)
    tick.run_once()
    assert completed() == []

    bank.clock.set(SUNDAY)
    tick.run_once()
    assert connection.connection is None  # closed
    assert completed() == [SUNDAY]
    assert balance(bank.savings) == 101_000

    before = stored()
    tick.run_once()
    assert stored() == before
    assert caplog.records == []


def test_tim_021_error_is_logged_and_retried(bank: Bank, caplog: pytest.LogCaptureFixture):
    bank.clock.set(SUNDAY)
    error = OperationalError("database is locked")
    tick = Tick(DomainWriteGateway(bank.clock, FailingOnce(error)))
    tick.run_once()
    assert completed() == []
    assert levels(caplog) == [logging.ERROR]
    assert "Traceback" in caplog.text
    assert "database is locked" in caplog.text

    tick.run_once()
    assert completed() == [SUNDAY]
    assert len(caplog.records) == 1


def test_tim_021_every_transient_error_is_logged(caplog: pytest.LogCaptureFixture):
    class Locked:
        def settle_due_cycles(self) -> None:
            raise OperationalError("database is locked")

    gateway: Any = Locked()
    tick = Tick(gateway)
    tick.run_once()
    tick.run_once()
    assert levels(caplog) == [logging.ERROR] * 2


def test_tim_021_not_ready_writes_nothing(
    bank: Bank, activated_gateway: WriteGateway, caplog: pytest.LogCaptureFixture
):
    bank.clock.set(SUNDAY)
    tick = Tick(activated_gateway)
    before = stored()
    AppState.objects.update(is_ready=False)
    for _ in range(10):
        tick.run_once()
    assert stored() == before
    assert levels(caplog) == [logging.WARNING]

    AppState.objects.update(is_ready=True)
    tick.run_once()
    assert completed() == [SUNDAY]
    assert len(caplog.records) == 1

    AppState.objects.update(is_ready=False)
    tick.run_once()
    tick.run_once()
    assert levels(caplog) == [logging.WARNING] * 2


def test_tim_021_inconsistent_ledger_is_logged_once(
    bank: Bank, activated_gateway: WriteGateway, caplog: pytest.LogCaptureFixture
):
    bank.settle(SUNDAY)
    bank.configure(next_cycle_scheduled_for=SUNDAY)
    before = stored()
    tick = Tick(activated_gateway)
    for _ in range(10):
        tick.run_once()
    assert stored() == before
    assert levels(caplog) == [logging.ERROR]
    assert str(SUNDAY) in caplog.text


def test_tim_021_thread_runs_repeatedly():
    third = threading.Event()
    runs = 0

    class Counting:
        def settle_due_cycles(self) -> None:
            nonlocal runs
            runs += 1
            if runs == 1:
                raise RuntimeError("the thread survives it")
            if runs == 3:
                third.set()
                threading.Event().wait()  # no more runs; the daemon thread ends with pytest

    gateway: Any = Counting()
    thread = Tick(gateway, interval_seconds=0.01).start()
    assert thread.daemon
    assert third.wait(timeout=10)


def test_tim_002_tick_and_write_settle_once(
    bank: Bank, activated_gateway: WriteGateway, caplog: pytest.LogCaptureFixture
):
    bank.clock.set(SUNDAY)
    start = threading.Barrier(5)
    errors: list[Exception] = []

    def work(run: Any) -> None:
        try:
            start.wait(timeout=10)
            run()
        except Exception as error:
            errors.append(error)
        finally:
            connection.close()

    runs = [Tick(activated_gateway).run_once] + 4 * [lambda: bank.bonus(bank.savings, 100)]
    threads = [threading.Thread(target=work, args=(run,)) for run in runs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert caplog.records == []
    assert completed() == [SUNDAY]
    # The interest came before every deposit, whoever was first.
    assert Operation.objects.get(operation_id=f"interest:{SUNDAY}").operation_sequence == 2
    assert balance(bank.savings) == 101_400


def test_dat_017_settled_before_ready(bank: Bank, activated_gateway: DomainWriteGateway):
    bank.clock.set(SUNDAY + WEEK)
    seen: list[tuple[bool, bool]] = []

    def settle() -> None:
        activated_gateway.settle_at_start()
        seen.append((AppState.objects.get().is_ready, startup.startup_check_passed()))

    assert run_startup_check(settle).status is StartupStatus.PASSED
    assert completed() == [SUNDAY, SUNDAY + WEEK]
    assert seen == [(False, False)]
    assert AppState.objects.get().is_ready is True
    assert startup.startup_check_passed()


def test_dat_017_failed_settlement_does_not_block_writes(
    bank: Bank, caplog: pytest.LogCaptureFixture
):
    bank.clock.set(SUNDAY)
    error = OperationalError("database is locked")
    gateway = DomainWriteGateway(bank.clock, FailingOnce(error))

    assert run_startup_check(gateway.settle_at_start).status is StartupStatus.PASSED
    assert completed() == []
    assert AppState.objects.get().is_ready is True
    assert levels(caplog) == [logging.ERROR]
    assert "database is locked" in caplog.text

    bank.ledger = LedgerService(gateway)
    bank.bonus(bank.savings, 100)
    assert completed() == [SUNDAY]
    assert balance(bank.savings) == 101_100


def test_dat_017_inconsistent_next_cycle_at_start_blocks_each_write(bank: Bank):
    bank.settle(SUNDAY)
    bank.configure(next_cycle_scheduled_for=SUNDAY)
    gateway = DomainWriteGateway(bank.clock, InterestSettler())
    assert run_startup_check(gateway.settle_at_start).status is StartupStatus.PASSED
    before = stored()
    with pytest.raises(LedgerInconsistent):
        bank.bonus(bank.savings, 100)
    assert stored() == before


def test_dat_012_no_settlement_after_a_failed_check(monkeypatch: pytest.MonkeyPatch):
    make_item(make_operation(1), make_envelope(), type="WITHDRAWAL", balance_delta_halers=-1)

    def never() -> None:
        pytest.fail("a failed check must not settle anything")

    assert run_startup_check(never).status is StartupStatus.INCONSISTENT

    def locked() -> None:
        raise OperationalError("database is locked")

    monkeypatch.setattr(startup, "ensure_app_state", locked)
    assert run_startup_check(never).status is StartupStatus.INCOMPLETE


def test_dat_012_tick_repeats_an_unfinished_check(
    bank: Bank, activated_gateway: DomainWriteGateway, monkeypatch: pytest.MonkeyPatch
):
    def locked() -> list[str]:
        raise OperationalError("database is locked")

    tick = Tick(activated_gateway, repeat_check=activated_gateway.repeat_unfinished_check)
    bank.clock.set(SUNDAY)
    with monkeypatch.context() as patch:
        patch.setattr(startup, "_CHECKS", (("database_integrity", locked),))
        run_startup_check()
        tick.run_once()
        assert startup.last_startup_result() == StartupResult(StartupStatus.INCOMPLETE)
        assert completed() == []

    tick.run_once()
    assert startup.startup_check_passed()
    assert AppState.objects.get().is_ready is True
    assert completed() == [SUNDAY]


def test_dat_014_tick_does_not_repeat_a_failed_one(
    activated_gateway: DomainWriteGateway, monkeypatch: pytest.MonkeyPatch
):
    item = make_item(make_operation(1), make_envelope(), type="WITHDRAWAL", balance_delta_halers=-1)
    tick = Tick(activated_gateway, repeat_check=activated_gateway.repeat_unfinished_check)
    failed = run_startup_check()
    assert failed.status is StartupStatus.INCONSISTENT
    # Even if a new check would pass.
    make_item(make_operation(2), item.envelope, balance_delta_halers=1)
    tick.run_once()
    assert startup.last_startup_result() is failed
    assert AppState.objects.get().is_ready is False


def _python(db_path: Path, code: str, **env: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed code from this test
        [sys.executable, "-c", code],
        cwd=APP_DIR,
        env={
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "mfb.settings",
            "MFB_DB_PATH": str(db_path),
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize(("tick", "threads"), [("0", 0), ("1", 1)])
def test_tim_021_server_start_catches_up(tmp_path: Path, tick: str, threads: int):
    db_path = tmp_path / "db.sqlite3"
    due = 1_767_546_000_000  # Sunday 2026-01-04 18:00 in Prague
    _python(
        db_path,
        "import datetime, django\n"
        "django.setup()\n"
        "from django.core.management import call_command\n"
        "from tests.integration.test_models import make_configuration\n"
        "call_command('migrate', verbosity=0)\n"
        "make_configuration(\n"
        "    next_cycle_requested_local_date=datetime.date(2026, 1, 4),\n"
        f"    next_cycle_scheduled_for={due},\n"
        ")\n",
    )
    before = time.time_ns() // 1_000_000

    output = _python(
        db_path,
        "import threading, mfb.wsgi\n"
        "print(sum(thread.name == 'tick' for thread in threading.enumerate()))\n",
        MFB_TICK=tick,
    )

    assert output == f"{threads}\n"
    with closing(sqlite3.connect(db_path)) as db:
        first = db.execute("SELECT min(scheduled_for) FROM completed_cycles").fetchone()
        following = db.execute("SELECT next_cycle_scheduled_for FROM bank_configuration").fetchone()
        assert db.execute("SELECT is_ready FROM app_state").fetchone() == (1,)
    assert first == (due,)
    assert following[0] > before


def test_dat_012_server_repeats_an_unfinished_check(tmp_path: Path):
    output = _python(
        tmp_path / "db.sqlite3",
        "from mfb.tick import Tick\n"
        "ticks = []\n"
        "Tick.start = lambda tick: ticks.append(tick)\n"
        # Without its tables the first check cannot finish.
        "import mfb.wsgi\n"
        "from django.core.management import call_command\n"
        "from persistence import startup\n"
        "print(startup.last_startup_result().status)\n"
        "call_command('migrate', verbosity=0)\n"
        "[tick] = ticks\n"
        "tick.run_once()\n"
        "print(startup.last_startup_result().status)\n",
        MFB_TICK="1",
    )
    assert output == "incomplete\npassed\n"
