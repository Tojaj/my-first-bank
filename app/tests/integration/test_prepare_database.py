"""prepare_database: what the start of the container does to the database (issue #192)."""

import errno
import importlib
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, migrations
from django.db.migrations.recorder import MigrationRecorder

from domain.clock import SystemClock
from persistence import snapshots
from persistence.snapshots import keep_latest, take_snapshot, take_update_copy
from tests.integration.test_entrypoint import start
from tests.integration.test_models import make_profile

COPY = "before-update-from-0005_token_key_length.sqlite3"
NOW = 1_798_039_550_123
SECOND = 1_000

# transaction=True: a copy cannot be made while a transaction is open.
in_test_database = pytest.mark.django_db(transaction=True)


@pytest.fixture
def directory(tmp_path: Path, settings: Any) -> Path:
    settings.SNAPSHOT_DIR = tmp_path / "snapshots"
    return settings.SNAPSHOT_DIR


@pytest.fixture
def at_0005(transactional_db: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    make_profile()
    call_command("migrate", "persistence", "0005", verbosity=0)
    yield
    # First, or a migration that a test made fail would fail here too.
    monkeypatch.undo()
    call_command("migrate", verbosity=0)


@pytest.fixture
def failing_0006(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    def fail(*_args: Any) -> None:
        raise RuntimeError("the migration is wrong")

    migration = importlib.import_module("persistence.migrations.0006_closed_cycle").Migration
    monkeypatch.setattr(
        migration, "operations", [*migration.operations, migrations.RunPython(fail)]
    )
    return monkeypatch


def prepare() -> None:
    call_command("prepare_database", verbosity=0)


def names(directory: Path) -> set[str]:
    return {path.name for path in directory.iterdir()}


def last_migration(database: Path) -> str:
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        (name,) = db.execute(
            "SELECT max(name) FROM django_migrations WHERE app = 'persistence'"
        ).fetchone()
    return name


def current_migration() -> str:
    return max(
        name
        for app, name in MigrationRecorder(connection).applied_migrations()
        if app == "persistence"
    )


def record_migration(database: Path, app: str, name: str) -> None:
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "INSERT INTO django_migrations (app, name, applied) VALUES (?, ?, '2027-01-01')",
            (app, name),
        )


def test_spr_031_unknown_migration_stops_the_start(tmp_path: Path):
    database = tmp_path / "db.sqlite3"
    assert start(database).returncode == 0
    # A pending one as well: the refusal comes before the copy.
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("DELETE FROM django_migrations WHERE name = '0006_closed_cycle'")
    record_migration(database, "persistence", "0099_from_the_future")
    before = database.read_bytes()
    result = start(database)
    assert result.returncode != 0
    assert "persistence.0099_from_the_future" in result.stderr
    assert "Traceback" not in result.stderr
    assert "server started" not in result.stdout
    assert database.read_bytes() == before
    assert names(tmp_path) == {"db.sqlite3"}


def test_spr_031_migration_of_a_removed_app_is_no_obstacle(tmp_path: Path):
    database = tmp_path / "db.sqlite3"
    assert start(database).returncode == 0
    record_migration(database, "removed_app", "0001_initial")
    assert start(database).returncode == 0


@in_test_database
def test_spr_031_migration_replaced_by_a_squashed_one_is_known(
    directory: Path, monkeypatch: pytest.MonkeyPatch
):
    migration = importlib.import_module("persistence.migrations.0006_closed_cycle").Migration
    monkeypatch.setattr(migration, "replaces", [("persistence", "0006_old_name")])
    recorder = MigrationRecorder(connection)
    recorder.record_applied("persistence", "0006_old_name")
    try:
        prepare()
    finally:
        recorder.record_unapplied("persistence", "0006_old_name")


def test_spr_031_copy_before_pending_migration(directory: Path, at_0005: None):
    prepare()
    assert names(directory) == {COPY}
    assert last_migration(directory / COPY) == "0005_token_key_length"
    with closing(sqlite3.connect(directory / COPY)) as db:
        assert db.execute("SELECT name FROM profiles").fetchall() == [("Eva",)]
    assert (directory.stat().st_mode & 0o777, (directory / COPY).stat().st_mode & 0o777) == (
        0o700,
        0o600,
    )
    assert current_migration() == "0006_closed_cycle"


def test_spr_031_no_copy_for_new_or_current_database(tmp_path: Path):
    for _ in range(2):
        assert start(tmp_path / "db.sqlite3").returncode == 0
        assert names(tmp_path) == {"db.sqlite3"}


def test_spr_031_interrupted_first_start_is_copied_too(tmp_path: Path):
    # Only tables of Django exist, so there is no migration of ours to name the copy after.
    database = tmp_path / "db.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        db.execute(
            "CREATE TABLE django_migrations (id integer PRIMARY KEY AUTOINCREMENT,"
            " app varchar(255) NOT NULL, name varchar(255) NOT NULL, applied datetime NOT NULL)"
        )
        db.execute(
            "CREATE TABLE django_content_type (id integer PRIMARY KEY AUTOINCREMENT,"
            " name varchar(100) NOT NULL, app_label varchar(100) NOT NULL,"
            " model varchar(100) NOT NULL, UNIQUE (app_label, model))"
        )
    record_migration(database, "contenttypes", "0001_initial")
    result = start(database)
    assert result.returncode == 0, result.stderr
    assert names(tmp_path / "snapshots") == {"before-update-from-zero.sqlite3"}


def test_spr_031_failing_copy_migrates_nothing(
    directory: Path, at_0005: None, monkeypatch: pytest.MonkeyPatch
):
    directory.mkdir()
    (directory / COPY).write_text("the copy of an earlier try")

    def full(_descriptor: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(CommandError, match="No space left"):
        prepare()
    assert current_migration() == "0005_token_key_length"
    assert names(directory) == {COPY}
    assert (directory / COPY).read_text() == "the copy of an earlier try"


def test_spr_031_failing_migration_keeps_one_copy(
    directory: Path, at_0005: None, failing_0006: pytest.MonkeyPatch
):
    older = [
        take_update_copy(directory, f"000{i}_older", NOW + i * SECOND).name for i in range(1, 4)
    ]
    for _ in range(3):
        with pytest.raises(RuntimeError, match="is wrong"):
            prepare()
        assert names(directory) == {COPY, *older}
        assert last_migration(directory / COPY) == "0005_token_key_length"
    assert current_migration() == "0005_token_key_length"
    failing_0006.undo()
    prepare()
    assert names(directory) == {COPY, *older[1:]}


def test_spr_031_undeletable_old_copy_does_not_stop_the_start(
    directory: Path,
    at_0005: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    def refuse(_directory: Path) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(
        "persistence.management.commands.prepare_database.keep_latest_update_copies", refuse
    )
    prepare()
    assert current_migration() == "0006_closed_cycle"
    assert "Could not delete old copies" in caplog.text


@in_test_database
def test_spr_031_keeps_three_of_each_kind(directory: Path):
    # Taken in turn, so that each kind has files older and newer than all of the other.
    imports, updates = [], []
    for i in range(5):
        updates.append(take_update_copy(directory, f"000{i}_step", NOW + 2 * i * SECOND).name)
        imports.append(take_snapshot(directory, NOW + (2 * i + 1) * SECOND).name)
    keep_latest(directory)
    assert names(directory) == {*updates, *imports[-3:]}
    snapshots.keep_latest_update_copies(directory)
    assert names(directory) == {*updates[-3:], *imports[-3:]}


@in_test_database
def test_spr_031_copy_replaces_the_one_of_the_same_name(directory: Path):
    now = SystemClock().now_utc_ms()
    path = take_update_copy(directory, "0005_step", now)
    make_profile()
    assert take_update_copy(directory, "0005_step", now) == path
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM profiles").fetchone() == (1,)
    assert names(directory) == {path.name}


def test_spr_032_every_migration_gives_a_name_that_is_deleted_again(tmp_path: Path):
    # A copy with a name that the app does not know as its own would outlive the bank.
    folder = Path(snapshots.__file__).parent / "migrations"
    for migration in ("zero", *(path.stem for path in folder.glob("[!_]*.py"))):
        (tmp_path / f"before-update-from-{migration}.sqlite3").touch()
    snapshots.delete_snapshots(tmp_path)
    assert names(tmp_path) == set()
