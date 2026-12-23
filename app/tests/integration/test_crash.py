"""The server dies in the middle of a write (issues #46 and #88).

Each step runs in a new process on the same database file, as after a restart of the server.
"""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.db import connection, transaction

from domain.bank import BankService
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.deposits import DepositLine, DepositPart
from domain.matching import MatchingTerms
from domain.matching_rules import MatchingService
from domain.operations import LedgerService
from domain.requests import FormKind
from persistence.gateway import DomainWriteGateway
from persistence.ledger import LedgerStore
from persistence.request_tokens import issue_token
from persistence.settlement import InterestSettler
from persistence.startup import StartupStatus, run_startup_check
from tests.integration.test_models import make_configuration

APP_DIR = Path(__file__).resolve().parents[2]
NOW = 1_790_000_000_000
WEEK = 7 * 24 * 60 * 60_000
# Sunday 2027-01-17 18:00 in Prague.
FIRST_CYCLE = 1_800_205_200_000
# Not used by Python itself, so that an error in a step does not look like the crash.
CRASHED = 42


# Steps, run by `_run` in a process of their own. Each prints one JSON value at its end.


def _start() -> tuple[FakeClock, DomainWriteGateway]:
    clock = FakeClock(NOW)
    assert run_startup_check().status is StartupStatus.PASSED
    return clock, DomainWriteGateway(clock, InterestSettler())


def prepare() -> None:
    """Give Eva 1000 halers and issue the token of a transfer to Lego."""
    make_configuration()
    clock, gateway = _start()
    bank = BankService(gateway)
    eva = bank.create_profile(issue_token(FormKind.CREATE_PROFILE, clock), "Eva")
    lego = bank.create_envelope(
        issue_token(FormKind.CREATE_ENVELOPE, clock), eva.profile_id, EnvelopeSettings("Lego")
    )
    savings = eva.default_envelope_id
    LedgerService(gateway).bonus(issue_token(FormKind.BONUS, clock), savings, 1_000, "")
    token = issue_token(FormKind.TRANSFER, clock)
    print(json.dumps({"token": token, "source_id": savings, "target_id": lego}))


def transfer(token: str, source_id: str, target_id: str) -> None:
    _, gateway = _start()
    operation = LedgerService(gateway).transfer(token, source_id, target_id, 300)
    items = [[item.item_id, item.envelope_id, item.delta_halers] for item in operation.items]
    print(json.dumps([operation.operation_id, operation.sequence, items]))


def _crash_when(event: str, counted: str) -> None:
    """Kill this process at an event of a trigger; print the number of `counted` rows first."""

    def crash(count: int) -> None:
        print(json.dumps(count), flush=True)
        os._exit(CRASHED)

    connection.ensure_connection()
    connection.connection.create_function("crash", 1, crash)
    # SQLite runs it for each row, also inside one INSERT of several rows. Being temporary, it
    # belongs to this connection and is never written to the database file.
    with connection.cursor() as cursor:
        cursor.execute(
            f"CREATE TEMP TRIGGER crash {event} BEGIN"  # noqa: S608 - fixed text
            f" SELECT crash((SELECT count(*) FROM {counted})); END"
        )


def transfer_crashing_after_first_item(**request: str) -> None:
    _crash_when(
        "AFTER INSERT ON main.items WHEN NEW.type = 'TRANSFER'", "items WHERE type = 'TRANSFER'"
    )
    transfer(**request)


def transfer_crashing_after_commit(**request: str) -> None:
    post_operation = LedgerStore.post_operation

    def post_and_crash_after_commit(*args: Any) -> Any:
        # Django calls it right after COMMIT, before the gateway can return anything.
        transaction.on_commit(lambda: os._exit(CRASHED))
        return post_operation(*args)

    with patch.object(LedgerStore, "post_operation", post_and_crash_after_commit):
        transfer(**request)


def prepare_savings() -> None:
    """Give Eva 100 000 halers at 1 % per week, long before the first cycle."""
    make_configuration(
        next_cycle_requested_local_date=date(2027, 1, 17), next_cycle_scheduled_for=FIRST_CYCLE
    )
    clock, gateway = _start()
    eva = BankService(gateway).create_profile(issue_token(FormKind.CREATE_PROFILE, clock), "Eva")
    LedgerService(gateway).bonus(
        issue_token(FormKind.BONUS, clock), eva.default_envelope_id, 100_000, ""
    )
    print(json.dumps(eva.default_envelope_id))


def start_after_cycles(due: int) -> None:
    """Start the server when `due` cycles are due; it settles them before it is ready."""
    gateway = DomainWriteGateway(FakeClock(FIRST_CYCLE + (due - 1) * WEEK), InterestSettler())
    assert run_startup_check(gateway.settle_at_start).status is StartupStatus.PASSED


def start_crashing_before_next_cycle_moves(due: int) -> None:
    _crash_when("BEFORE UPDATE ON main.bank_configuration", "items WHERE type = 'INTEREST'")
    start_after_cycles(due)


def start_crashing_before_second_cycle(due: int) -> None:
    _crash_when(
        "BEFORE INSERT ON main.completed_cycles WHEN EXISTS (SELECT 1 FROM main.completed_cycles)",
        "completed_cycles",
    )
    start_after_cycles(due)


def prepare_matching() -> None:
    """Give Eva a rule that adds 100 % up to 500 halers; issue the token of a deposit."""
    make_configuration()
    clock, gateway = _start()
    eva = BankService(gateway).create_profile(issue_token(FormKind.CREATE_PROFILE, clock), "Eva")
    MatchingService(gateway).create(
        issue_token(FormKind.CREATE_MATCHING, clock),
        eva.default_envelope_id,
        MatchingTerms(100, budget_halers=500),
    )
    token = issue_token(FormKind.DEPOSIT, clock)
    print(
        json.dumps(
            {"token": token, "profile_id": eva.profile_id, "envelope_id": eva.default_envelope_id}
        )
    )


def deposit(token: str, profile_id: str, envelope_id: str) -> None:
    """Deposit 800 halers, which uses up the budget and ends the rule."""
    _, gateway = _start()
    LedgerService(gateway).deposit(
        token,
        profile_id,
        800,
        [DepositPart(envelope_id, 800)],
        "",
        [DepositLine(envelope_id, 800, bonus_halers=500)],
    )


def deposit_crashing_before_bonus(**request: str) -> None:
    _crash_when("AFTER INSERT ON main.items WHEN NEW.type = 'CHILD_DEPOSIT'", "items")
    deposit(**request)


# Tests


def _run(db_path: Path, step: str, *, exit_code: int = 0, **arguments: str | int) -> Any:
    """Run a step in a new process and return what it printed, or None."""
    code = (
        "import json, sys, django\n"
        "django.setup()\n"
        "from tests.integration import test_crash\n"
        "getattr(test_crash, sys.argv[1])(**json.loads(sys.argv[2]))\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed code from this test
        [sys.executable, "-c", code, step, json.dumps(arguments)],
        cwd=APP_DIR,
        env={
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "mfb.settings",
            "MFB_DB_PATH": str(db_path),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == exit_code, result.stderr
    return json.loads(result.stdout) if result.stdout else None


def _stored(db_path: Path) -> dict[str, list[Any]]:
    """Every row of the tables that a write may change."""
    with closing(sqlite3.connect(db_path)) as db:
        return {
            table: db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()  # noqa: S608 - fixed names
            for table in (
                "operations",
                "items",
                "request_results",
                "envelopes",
                "profiles",
                "completed_cycles",
                "completed_cycle_rows",
                "matching_rules",
                "bank_configuration",
            )
        }


def _balances(db_path: Path) -> dict[str, int]:
    with closing(sqlite3.connect(db_path)) as db:
        return dict(
            db.execute("SELECT envelope_id, sum(balance_delta_halers) FROM items GROUP BY 1")
        )


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "db.sqlite3"
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--verbosity=0"],
        cwd=APP_DIR,
        env={**os.environ, "MFB_DB_PATH": str(path)},
        check=True,
    )
    return path


def test_dat_010_crash_between_transfer_items_leaves_no_trace(db_path: Path):
    request = _run(db_path, "prepare")
    before = _stored(db_path)

    written = _run(db_path, "transfer_crashing_after_first_item", exit_code=CRASHED, **request)

    assert written == 1  # of the two items
    assert _stored(db_path) == before
    # The token was not used up: the parent can send the same form again.
    _run(db_path, "transfer", **request)
    assert _balances(db_path) == {request["source_id"]: 700, request["target_id"]: 300}


def test_dat_010_crash_after_commit_repeats_the_first_result(db_path: Path):
    request = _run(db_path, "prepare")

    answer = _run(db_path, "transfer_crashing_after_commit", exit_code=CRASHED, **request)

    assert answer is None
    assert _balances(db_path) == {request["source_id"]: 700, request["target_id"]: 300}
    posted = _stored(db_path)
    operation_id, sequence, items = _run(db_path, "transfer", **request)
    assert _stored(db_path) == posted
    assert (operation_id, sequence) == (request["token"].split(":")[0], 2)
    assert {item_id for item_id, _, _ in items} < {row[0] for row in posted["items"]}
    assert [item[1:] for item in items] == [
        [request["source_id"], -300],
        [request["target_id"], 300],
    ]


def _cycles(db_path: Path) -> tuple[list[int], int]:
    """The instants of the completed cycles and of the next one."""
    with closing(sqlite3.connect(db_path)) as db:
        completed = db.execute("SELECT scheduled_for FROM completed_cycles ORDER BY 1").fetchall()
        (next_cycle,) = db.execute(
            "SELECT next_cycle_scheduled_for FROM bank_configuration"
        ).fetchone()
    return [instant for (instant,) in completed], next_cycle


def test_tim_017_crash_before_next_cycle_moves_leaves_no_trace(db_path: Path):
    savings = _run(db_path, "prepare_savings")
    before = _stored(db_path)

    interest_items = _run(
        db_path, "start_crashing_before_next_cycle_moves", exit_code=CRASHED, due=1
    )

    assert interest_items == 1
    assert _stored(db_path) == before
    _run(db_path, "start_after_cycles", due=1)
    settled = _stored(db_path)
    assert _balances(db_path) == {savings: 101_000}
    assert _cycles(db_path) == ([FIRST_CYCLE], FIRST_CYCLE + WEEK)
    # One more start finds nothing due.
    _run(db_path, "start_after_cycles", due=1)
    assert _stored(db_path) == settled


def test_tim_002_crash_after_first_of_three_cycles_settles_the_other_two(db_path: Path):
    savings = _run(db_path, "prepare_savings")

    completed = _run(db_path, "start_crashing_before_second_cycle", exit_code=CRASHED, due=3)

    assert completed == 1
    assert _balances(db_path) == {savings: 101_000}
    assert _cycles(db_path) == ([FIRST_CYCLE], FIRST_CYCLE + WEEK)
    _run(db_path, "start_after_cycles", due=3)
    # The same as without the crash: 101 000, 102 010 and 103 030.1.
    assert _balances(db_path) == {savings: 103_030}
    assert _cycles(db_path) == (
        [FIRST_CYCLE, FIRST_CYCLE + WEEK, FIRST_CYCLE + 2 * WEEK],
        FIRST_CYCLE + 3 * WEEK,
    )


def test_opr_016_crash_between_deposit_and_bonus_leaves_no_trace(db_path: Path):
    request = _run(db_path, "prepare_matching")
    before = _stored(db_path)

    items = _run(db_path, "deposit_crashing_before_bonus", exit_code=CRASHED, **request)

    assert items == 1  # the deposit without its bonus
    assert _stored(db_path) == before
    # The token was not used up, and the whole budget is still there.
    _run(db_path, "deposit", **request)
    assert _balances(db_path) == {request["envelope_id"]: 1_300}
    with closing(sqlite3.connect(db_path)) as db:
        rules = db.execute("SELECT termination_reason FROM matching_rules").fetchall()
    assert rules == [("exhausted",)]
