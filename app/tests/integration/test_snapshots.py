"""Copies of the database file (issue #131)."""

import errno
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from django.db import transaction
from django.db.transaction import TransactionManagementError

from persistence.snapshots import keep_latest, take_snapshot
from tests.integration.test_models import make_profile

# transaction=True: a copy cannot be made while a transaction is open.
pytestmark = pytest.mark.django_db(transaction=True)

# 2026-12-23 15:25:50.123 UTC
NOW = 1_798_039_550_123
SECOND = 1_000


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    return tmp_path / "snapshots"


def files(directory: Path) -> set[str]:
    return {path.name for path in directory.iterdir()}


def profiles_in(snapshot: Path) -> list[str]:
    with closing(sqlite3.connect(snapshot)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        return [name for (name,) in db.execute("SELECT name FROM profiles")]


def test_spr_001_snapshot_is_a_private_copy(directory: Path):
    make_profile()
    path = take_snapshot(directory, NOW)
    assert path == directory / "before-import-20261223T152550Z.sqlite3"
    # Nothing beside it, such as an unfinished copy or a journal.
    assert files(directory) == {path.name}
    assert (directory.stat().st_mode & 0o777, path.stat().st_mode & 0o777) == (0o700, 0o600)
    assert profiles_in(path) == ["Eva"]


def test_spr_001_snapshot_never_overwrites(directory: Path):
    first = take_snapshot(directory, NOW)
    make_profile()
    second = take_snapshot(directory, NOW)
    third = take_snapshot(directory, NOW)
    assert len({first, second, third}) == 3
    assert (profiles_in(first), profiles_in(second)) == ([], ["Eva"])
    keep_latest(directory, 1)
    assert files(directory) == {third.name}


def test_spr_001_failed_snapshot_leaves_no_file(directory: Path, monkeypatch: pytest.MonkeyPatch):
    def full(_descriptor: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError, match="No space"):
        take_snapshot(directory, NOW)
    assert files(directory) == set()


def test_spr_001_unfinished_copy_of_a_crash_is_replaced(directory: Path):
    directory.mkdir()
    (directory / "before-import.tmp").write_bytes(b"half of a database")
    path = take_snapshot(directory, NOW)
    assert files(directory) == {path.name}
    assert profiles_in(path) == []


def test_dat_016_no_snapshot_inside_a_transaction(directory: Path):
    # SQLite would wait for the end of our own transaction for ever.
    with pytest.raises(TransactionManagementError), transaction.atomic():
        take_snapshot(directory, NOW)


def test_spr_001_keeps_the_latest_three(directory: Path):
    taken = [take_snapshot(directory, NOW + i * SECOND) for i in range(5)]
    keep_latest(directory)
    assert files(directory) == {path.name for path in taken[-3:]}


def test_spr_001_latest_means_taken_last_not_the_clock(directory: Path):
    # The clock is set back before the fourth snapshot and stays there.
    times = [NOW, NOW + SECOND, NOW + 2 * SECOND, NOW - 9 * SECOND, NOW - 8 * SECOND]
    taken = [take_snapshot(directory, time) for time in times]
    keep_latest(directory)
    assert files(directory) == {path.name for path in taken[-3:]}


@pytest.mark.parametrize("name", ["db.sqlite3", "before-import-mine.sqlite3", "holiday.jpg"])
def test_spr_001_files_of_others_stay(directory: Path, name: str):
    directory.mkdir()
    (directory / name).write_text("mine")
    os.utime(directory / name, (0, 0))
    folder: Any = directory / "before-import-20200101T000000Z.sqlite3"
    folder.mkdir()
    for i in range(2):
        take_snapshot(directory, NOW + i * SECOND)
    keep_latest(directory, 1)
    assert files(directory) == {name, folder.name, "before-import-20261223T152551Z.sqlite3"}
