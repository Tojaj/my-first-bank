"""deploy/backup.sh: copy the running database to standard output (issue #198).

The script needs only the database file, so these tests use a small table of their own.
"""

import os
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[2]
BACKUP = APP_DIR.parent / "deploy" / "backup.sh"


def backup(db_path: Path, work: Path) -> subprocess.CompletedProcess[bytes]:
    work.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "MFB_DB_PATH": str(db_path),
        # mktemp puts the working directory here; in the container it is /tmp.
        "TMPDIR": str(work),
        "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
    }
    return subprocess.run(  # noqa: S603 - fixed script from this repository
        [str(BACKUP)], cwd=APP_DIR, env=env, capture_output=True, check=False, timeout=60
    )


def database(path: Path) -> sqlite3.Connection:
    """A database in WAL mode, as the app keeps it, with one saved row."""
    db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE entry (amount INTEGER CHECK (amount <> 0))")
    db.execute("INSERT INTO entry VALUES (100)")
    return db


def amounts(copy: bytes, directory: Path) -> list[int]:
    path = directory / "copy.sqlite3"
    path.write_bytes(copy)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        return [amount for (amount,) in db.execute("SELECT amount FROM entry ORDER BY rowid")]


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    directory = tmp_path / "data"
    directory.mkdir()
    return directory / "db.sqlite3"


@pytest.fixture
def db(db_path: Path) -> Iterator[sqlite3.Connection]:
    with closing(database(db_path)) as connection:
        yield connection


def test_spr_011_copy_contains_the_newest_change(
    db: sqlite3.Connection, db_path: Path, tmp_path: Path
):
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.execute("PRAGMA wal_autocheckpoint=0")
    db.execute("INSERT INTO entry VALUES (200)")
    # The new row is only in the WAL file, so a plain copy of the database file misses it.
    assert amounts(db_path.read_bytes(), tmp_path) == [100]

    result = backup(db_path, tmp_path / "work")

    assert result.returncode == 0, result.stderr
    assert amounts(result.stdout, tmp_path) == [100, 200]
    assert list(db.execute("SELECT amount FROM entry")) == [(100,), (200,)]


def test_spr_011_copy_leaves_out_an_unfinished_change(
    db: sqlite3.Connection, db_path: Path, tmp_path: Path
):
    db.execute("BEGIN IMMEDIATE")
    db.execute("INSERT INTO entry VALUES (200)")

    result = backup(db_path, tmp_path / "work")

    db.execute("COMMIT")
    assert result.returncode == 0, result.stderr
    assert amounts(result.stdout, tmp_path) == [100]


def test_spr_011_copy_while_another_connection_writes(
    db: sqlite3.Connection, db_path: Path, tmp_path: Path
):
    stop = threading.Event()
    written = threading.Event()
    errors: list[Exception] = []

    def write() -> None:
        try:
            while not stop.is_set():
                # Both rows or neither: a consistent copy always sums to the first row.
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT INTO entry VALUES (5)")
                db.execute("INSERT INTO entry VALUES (-5)")
                db.execute("COMMIT")
                written.set()
        except sqlite3.Error as error:
            errors.append(error)

    writer = threading.Thread(target=write)
    writer.start()
    try:
        assert written.wait(timeout=30)
        results = [backup(db_path, tmp_path / "work") for _ in range(3)]
    finally:
        stop.set()
        writer.join()

    assert errors == []
    for result in results:
        assert result.returncode == 0, result.stderr
        assert sum(amounts(result.stdout, tmp_path)) == 100


def test_spr_011_missing_database_is_an_error(db_path: Path, tmp_path: Path):
    result = backup(db_path, tmp_path / "work")

    assert result.returncode != 0
    assert result.stdout == b""
    assert b"backup failed" in result.stderr
    assert list(db_path.parent.iterdir()) == []
    assert list((tmp_path / "work").iterdir()) == []


def test_spr_011_damaged_database_is_an_error(db_path: Path, tmp_path: Path):
    damaged = b"not a database, but maybe the only copy" * 100
    db_path.write_bytes(damaged)

    result = backup(db_path, tmp_path / "work")

    assert result.returncode != 0
    assert result.stdout == b""
    assert b"file is not a database" in result.stderr
    assert db_path.read_bytes() == damaged
    assert list((tmp_path / "work").iterdir()) == []


def test_spr_011_copy_that_fails_the_integrity_check_is_not_written(
    db: sqlite3.Connection, db_path: Path, tmp_path: Path
):
    # SQLite copies such a row without complaint; only the check finds it.
    db.execute("PRAGMA ignore_check_constraints=ON")
    db.execute("INSERT INTO entry VALUES (0)")

    result = backup(db_path, tmp_path / "work")

    assert result.returncode != 0
    assert result.stdout == b""
    assert b"CHECK constraint failed" in result.stderr
    assert list((tmp_path / "work").iterdir()) == []


def test_spr_011_nothing_is_left_behind(db: sqlite3.Connection, db_path: Path, tmp_path: Path):
    before = list(db.iterdump())

    result = backup(db_path, tmp_path / "work")

    assert result.returncode == 0, result.stderr
    assert result.stderr == b""
    assert list((tmp_path / "work").iterdir()) == []
    assert {path.name for path in db_path.parent.iterdir()} <= {
        "db.sqlite3",
        "db.sqlite3-wal",
        "db.sqlite3-shm",
    }
    assert list(db.iterdump()) == before
