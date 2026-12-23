"""The server dies in the middle of a write (issue #46).

Each step runs in a new process on the same database file, as after a restart of the server.
"""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.db import connection, transaction

from domain.bank import BankService
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.operations import LedgerService
from domain.requests import FormKind
from persistence.gateway import DomainWriteGateway
from persistence.ledger import LedgerStore
from persistence.request_tokens import issue_token
from persistence.settlement import BlockingSettler
from persistence.startup import StartupStatus, run_startup_check
from tests.integration.test_models import make_configuration

APP_DIR = Path(__file__).resolve().parents[2]
NOW = 1_790_000_000_000
# Not used by Python itself, so that an error in a step does not look like the crash.
CRASHED = 42


# Steps, run by `_run` in a process of their own. Each prints one JSON value at its end.


def _start() -> tuple[FakeClock, DomainWriteGateway]:
    clock = FakeClock(NOW)
    assert run_startup_check().status is StartupStatus.PASSED
    return clock, DomainWriteGateway(clock, BlockingSettler())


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


def transfer_crashing_after_first_item(**request: str) -> None:
    def crash(transfer_items: int) -> None:
        print(json.dumps(transfer_items), flush=True)
        os._exit(CRASHED)

    connection.ensure_connection()
    connection.connection.create_function("crash", 1, crash)
    # SQLite runs it after each row, also inside one INSERT of several rows. Being temporary, it
    # belongs to this connection and is never written to the database file.
    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE TEMP TRIGGER crash_after_item AFTER INSERT ON main.items"
            " WHEN NEW.type = 'TRANSFER' BEGIN"
            " SELECT crash((SELECT count(*) FROM items WHERE type = 'TRANSFER')); END"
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


# Tests


def _run(db_path: Path, step: str, *, exit_code: int = 0, **arguments: str) -> Any:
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
            for table in ("operations", "items", "request_results", "envelopes", "profiles")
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
