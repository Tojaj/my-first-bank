"""An update of the app keeps the bank of a family (SPR-031, issue #193).

Every file in `tests/fixtures/databases/` is a database as an older version left it.
`tests/store_databases.py` makes them. The first line of each has the time on the clock of the
server when it was stored.
"""

import re
import sqlite3
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.db import connection
from pytest_django import Settings

import persistence.migrations
from domain.clock import FakeClock
from domain.ledger import ItemType, MatchingReason
from domain.matching import TerminationReason
from persistence import startup
from persistence.bank import BankStore
from persistence.gateway import DomainWriteGateway
from persistence.models import CompletedCycle, Item
from persistence.settlement import InterestSettler
from persistence.startup import StartupStatus, run_startup_check

APP_DIR = Path(__file__).resolve().parents[2]
STORED = sorted((APP_DIR / "tests/fixtures/databases").glob("*/*.sql"))
# Without files pytest would only skip the tests below.
assert STORED, "no stored databases found"

FILES = {"empty.sql", "history.sql", "due.sql"}
# How many cycles are due at the time in the file.
DUE_CYCLES = {"due.sql": 2}

# Django describes our models in these, so a migration that adds one adds rows.
MAY_GAIN_ROWS = {"django_migrations", "django_content_type", "auth_permission"}
# The startup check sets them again after every update.
MAY_CHANGE = {("app_state", "schema_version"), ("app_state", "is_ready")}

type Tables = dict[str, tuple[list[str], list[tuple[Any, ...]]]]

each_stored_database = pytest.mark.parametrize(
    "stored", STORED, ids=[f"{path.parent.name}-{path.stem}" for path in STORED]
)
# transaction=True: a copy cannot be made while a transaction is open.
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def restore(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, tmp_path: Path
) -> Iterator[Callable[[Path], Path]]:
    """Make a database file from a stored one and let the app use it."""

    def restore(stored: Path) -> Path:
        database = tmp_path / "db.sqlite3"
        load(stored, database)
        settings.SNAPSHOT_DIR = tmp_path / "snapshots"
        connection.close()
        monkeypatch.setitem(connection.settings_dict, "NAME", str(database))
        return database

    yield restore
    # The next test opens the usual test database again.
    connection.close()


def load(stored: Path, database: Path) -> None:
    with closing(sqlite3.connect(database)) as db:
        db.executescript(stored.read_text(encoding="utf-8"))


def update() -> None:
    """What deploy/entrypoint.sh runs before the server."""
    call_command("prepare_database", verbosity=0)


def read(database: Path) -> Tables:
    """Every column and row of every table, read without the code under test."""
    tables = {}
    with closing(sqlite3.connect(database)) as db:
        names = db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for (name,) in names:
            cursor = db.execute(f'SELECT * FROM "{name}"')  # noqa: S608 - names from the schema
            tables[name] = ([column[0] for column in cursor.description], cursor.fetchall())
    return tables


def differences(before: Tables, after: Tables) -> list[str]:
    """What an update lost, changed or added in the tables and columns that were there before."""
    found = []
    for table, (columns, old_rows) in before.items():
        new_columns, new_rows = after.get(table, ([], []))
        if missing := set(columns) - set(new_columns):
            found.append(f"{table}: no {', '.join(sorted(missing))}")
            continue
        compared = [column for column in columns if (table, column) not in MAY_CHANGE]
        old = _rows(columns, old_rows, compared)
        new = _rows(new_columns, new_rows, compared)
        found += [f"{table}: lost {row}" for row in (old - new).elements()]
        if table not in MAY_GAIN_ROWS:
            found += [f"{table}: added {row}" for row in (new - old).elements()]
    return found


def _rows(columns: list[str], rows: list[tuple[Any, ...]], compared: list[str]) -> Counter[str]:
    positions = [columns.index(column) for column in compared]
    # As text, because 1 == 1.0 in Python, but money is never a float.
    return Counter(repr(tuple(row[i] for i in positions)) for row in rows)


def test_spr_031_every_version_has_all_stored_databases():
    for version in {path.parent for path in STORED}:
        assert {path.name for path in version.iterdir()} >= FILES, version


@each_stored_database
def test_spr_031_migration_keeps_the_bank(stored: Path, restore: Callable[[Path], Path]):
    database = restore(stored)
    before = read(database)
    update()
    # Covers new items, cycles and operation numbers too: their tables gain no row.
    assert differences(before, read(database)) == []


@each_stored_database
def test_spr_031_migration_then_startup_check(
    stored: Path, restore: Callable[[Path], Path], monkeypatch: pytest.MonkeyPatch
):
    restore(stored)
    header = re.match(r"-- clock: (\d+)\n", stored.read_text(encoding="utf-8"))
    assert header is not None
    clock = FakeClock(int(header[1]))
    update()

    configuration = BankStore().configuration()
    completed = set(CompletedCycle.objects.values_list("scheduled_for", flat=True))
    items = set(Item.objects.values_list("item_id", flat=True))
    # Restores the flag after the test, so that no other test finds a passed check.
    monkeypatch.setattr(startup, "_last_result", None)
    result = run_startup_check(DomainWriteGateway(clock, InterestSettler()).settle_at_start)

    assert result.status is StartupStatus.PASSED, result.findings
    settled = CompletedCycle.objects.exclude(scheduled_for__in=completed)
    instants = sorted(settled.values_list("scheduled_for", flat=True))
    assert len(instants) == DUE_CYCLES.get(stored.name, 0)
    new_items = Item.objects.exclude(item_id__in=items)
    assert set(new_items.values_list("cycle_id", flat=True)) == {str(i) for i in instants}
    if configuration is not None:
        after = BankStore().configuration()
        assert after is not None
        planned = configuration.next_cycle.scheduled_for_utc_ms
        assert (instants or [after.next_cycle.scheduled_for_utc_ms])[0] == planned
        assert after.next_cycle.scheduled_for_utc_ms > clock.now_utc_ms()


HARMLESS = "ALTER TABLE items ADD COLUMN made_up integer NOT NULL DEFAULT 0"
ONE_AMOUNT = (
    "UPDATE items SET balance_delta_halers = balance_delta_halers + 1"
    " WHERE item_id = (SELECT min(item_id) FROM items)"
)


@pytest.mark.parametrize(
    ("sql", "changed"), [(HARMLESS, []), (ONE_AMOUNT, ["items: lost", "items: added"])]
)
def test_spr_031_comparison_notices_a_change(
    sql: str,
    changed: list[str],
    restore: Callable[[Path], Path],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    # A package with our migrations and one more after the last of them.
    ours = Path(next(iter(persistence.migrations.__path__)))
    last = max(path.stem for path in ours.glob("[0-9]*.py"))
    package = tmp_path / "made_up_migrations"
    package.mkdir()
    (package / "__init__.py").write_text(f"__path__.append({str(ours)!r})\n")
    (package / "9999_made_up.py").write_text(
        "from django.db import migrations\n\n\n"
        "class Migration(migrations.Migration):\n"
        f"    dependencies = [('persistence', {last!r})]\n"
        f"    operations = [migrations.RunSQL({sql!r})]\n"
    )
    monkeypatch.syspath_prepend(tmp_path)
    settings.MIGRATION_MODULES = {"persistence": package.name}

    database = restore(next(path for path in STORED if path.name == "history.sql"))
    before = read(database)
    try:
        update()
    finally:
        # The next case has a package of the same name.
        for name in [name for name in sys.modules if name.split(".")[0] == package.name]:
            del sys.modules[name]
    after = read(database)
    assert "9999_made_up" in str(after["django_migrations"])
    found = differences(before, after)
    assert [" ".join(line.split()[:2]) for line in found] == changed


def test_spr_031_stored_databases_can_be_made_for_the_next_version(tmp_path: Path):
    directory = tmp_path / "databases"

    def store() -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed script from this repository
            [sys.executable, "-m", "tests.store_databases", str(directory)],
            cwd=APP_DIR,
            capture_output=True,
            text=True,
            check=False,
        )

    result = store()
    assert result.returncode == 0, result.stderr
    assert {path.name for path in directory.iterdir()} == FILES
    load(directory / "history.sql", tmp_path / "history.sqlite3")
    with closing(sqlite3.connect(tmp_path / "history.sqlite3")) as db:

        def values(sql: str) -> set[Any]:
            return {value for (value,) in db.execute(sql)}

        assert values("SELECT type FROM items") == set(ItemType)
        # Only an imported bank can have `exhausted`: here the rule ends with its budget.
        reasons = {None, *MatchingReason} - {MatchingReason.EXHAUSTED}
        assert values("SELECT matching_reason FROM items") == reasons
        assert values("SELECT termination_reason FROM matching_rules") == {
            None,
            *TerminationReason,
        }
        assert values("SELECT rate_source_kind FROM completed_cycle_rows") == {
            "global",
            "individual",
        }
        assert values("SELECT archived FROM envelopes") == {0, 1}

    # A stored database is never changed.
    again = store()
    assert again.returncode != 0
    assert "never changed" in again.stderr
