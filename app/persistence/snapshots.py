"""Copies of the database file from just before an import (SPR-001 points 4 and 5).

They are for the operator, who can put one back by hand if an import was a mistake.
"""

import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from django.db import connection
from django.db.transaction import TransactionManagementError

from domain.clock import utc_ms_to_datetime

# The directory is beside the database, which can be anywhere, so other files may be in it.
_NAME = re.compile(r"before-import-[0-9]{8}T[0-9]{6}Z(?:-[0-9]+)?\.sqlite3")
_UNFINISHED = "before-import.tmp"
_SECOND_NS = 1_000_000_000


def take_snapshot(directory: Path, now_utc_ms: int) -> Path:
    """Copy the database into a new file and return it.

    It copies pages and reads no data, so it also works on a damaged bank. Only for the write
    gateway, which makes sure that there is one at a time. After an error no file is left.
    """
    if connection.in_atomic_block:
        # SQLite would wait for the end of our own transaction for ever.
        raise TransactionManagementError("a snapshot cannot be taken inside a transaction")
    directory.mkdir(mode=0o700, exist_ok=True)
    unfinished = directory / _UNFINISHED
    # Left behind if the server died while it was copying.
    unfinished.unlink(missing_ok=True)
    path = _free_name(directory, now_utc_ms)
    try:
        _copy_database(unfinished)
        _make_latest(unfinished, directory, now_utc_ms)
        unfinished.rename(path)
        sync_path(directory)
    except BaseException:
        unfinished.unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        raise
    return path


def keep_latest(directory: Path, count: int = 3) -> None:
    """Delete all snapshots but the last `count` that were taken, and nothing else."""
    for path in sorted(_snapshots(directory), key=_modified_ns, reverse=True)[count:]:
        path.unlink()


def delete_snapshots(directory: Path) -> None:
    """Delete every snapshot, also an unfinished one, and nothing else."""
    (directory / _UNFINISHED).unlink(missing_ok=True)
    for path in _snapshots(directory):
        path.unlink()


def _snapshots(directory: Path) -> list[Path]:
    return [path for path in directory.iterdir() if _NAME.fullmatch(path.name) and path.is_file()]


def _modified_ns(path: Path) -> int:
    return path.stat().st_mtime_ns


def _free_name(directory: Path, now_utc_ms: int) -> Path:
    stem = f"before-import-{utc_ms_to_datetime(now_utc_ms):%Y%m%dT%H%M%SZ}"
    path = directory / f"{stem}.sqlite3"
    number = 2
    while path.exists():
        path = directory / f"{stem}-{number}.sqlite3"
        number += 1
    return path


def _copy_database(path: Path) -> None:
    # Created here, because SQLite would let others read it.
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    connection.ensure_connection()
    with closing(sqlite3.connect(path)) as target:
        # An unfinished copy is worthless, so it needs no journal, which would be a second file.
        target.execute("PRAGMA journal_mode=OFF")
        connection.connection.backup(target)
    sync_path(path)


def _make_latest(path: Path, directory: Path, now_utc_ms: int) -> None:
    """Give the file a later time than every snapshot has, even if the clock was set back.

    `keep_latest` relies on that order; the time in the name is that of the clock.
    """
    latest = max(map(_modified_ns, _snapshots(directory)), default=0)
    # A whole second, because some file systems store no less.
    modified = max(now_utc_ms * 1_000_000, latest + _SECOND_NS)
    os.utime(path, ns=(modified, modified))


def sync_path(path: Path) -> None:
    """Wait until a file, or what a directory lists, is safely on the disk."""
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
