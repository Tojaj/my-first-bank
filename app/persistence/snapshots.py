"""Copies of the database file from just before a change that the operator may want to undo.

One kind is made before an import (SPR-001 points 4 and 5), the other before an update of the app
changes the tables (SPR-031 point 7). The operator can put one back by hand. Each kind is counted
separately, so that imports never push out the copies from before an update, or the reverse.
"""

import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from django.db import connection
from django.db.transaction import TransactionManagementError

from domain.clock import utc_ms_to_datetime


@dataclass(frozen=True)
class _Kind:
    # The directory is beside the database, which can be anywhere, so other files may be in it.
    name: re.Pattern[str]
    unfinished: str


_IMPORT = _Kind(
    re.compile(r"before-import-[0-9]{8}T[0-9]{6}Z(?:-[0-9]+)?\.sqlite3"), "before-import.tmp"
)
_UPDATE = _Kind(
    re.compile(r"before-update-from-(?:zero|[0-9]{4}_[0-9A-Za-z_]+)\.sqlite3"), "before-update.tmp"
)
_SECOND_NS = 1_000_000_000


def take_snapshot(directory: Path, now_utc_ms: int) -> Path:
    """Copy the database into a new file before an import and return it.

    It copies pages and reads no data, so it also works on a damaged bank. Only for the write
    gateway, which makes sure that there is one at a time. After an error no file is left.
    """
    path = _free_name(directory, now_utc_ms)
    try:
        _take(_IMPORT, path, now_utc_ms)
    except BaseException:
        # Not `missing_ok`, which would hide the error if the directory is a file.
        if path.exists():
            path.unlink()
        raise
    return path


def take_update_copy(directory: Path, migration: str, now_utc_ms: int) -> Path:
    """Copy the database before an update migrates it from `migration`, or from `zero`.

    It replaces a copy of the same name, but only once the new one is finished. There is no time
    in the name, because a container that fails to start is started again and again: every try
    would add a copy and push out the useful ones.
    """
    path = directory / f"before-update-from-{migration}.sqlite3"
    _take(_UPDATE, path, now_utc_ms)
    return path


def keep_latest(directory: Path, count: int = 3) -> None:
    """Delete all copies from before an import but the last `count`, and nothing else."""
    _keep_latest(_IMPORT, directory, count)


def keep_latest_update_copies(directory: Path, count: int = 3) -> None:
    """Delete all copies from before an update but the last `count`, and nothing else."""
    _keep_latest(_UPDATE, directory, count)


def delete_snapshots(directory: Path) -> None:
    """Delete every copy of both kinds, also an unfinished one, and nothing else."""
    for kind in (_IMPORT, _UPDATE):
        (directory / kind.unfinished).unlink(missing_ok=True)
        for path in _copies(kind, directory):
            path.unlink()


def _take(kind: _Kind, path: Path, now_utc_ms: int) -> None:
    if connection.in_atomic_block:
        # SQLite would wait for the end of our own transaction for ever.
        raise TransactionManagementError("a snapshot cannot be taken inside a transaction")
    directory = path.parent
    directory.mkdir(mode=0o700, exist_ok=True)
    unfinished = directory / kind.unfinished
    # Left behind if the server died while it was copying.
    unfinished.unlink(missing_ok=True)
    try:
        _copy_database(unfinished)
        _make_latest(kind, unfinished, now_utc_ms)
        unfinished.rename(path)
        sync_path(directory)
    except BaseException:
        unfinished.unlink(missing_ok=True)
        raise


def _keep_latest(kind: _Kind, directory: Path, count: int) -> None:
    for path in sorted(_copies(kind, directory), key=_modified_ns, reverse=True)[count:]:
        path.unlink()


def _copies(kind: _Kind, directory: Path) -> list[Path]:
    return [
        path for path in directory.iterdir() if kind.name.fullmatch(path.name) and path.is_file()
    ]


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


def _make_latest(kind: _Kind, path: Path, now_utc_ms: int) -> None:
    """Give the file a later time than every copy of its kind, even if the clock was set back.

    `_keep_latest` relies on that order; the time in the name is that of the clock.
    """
    latest = max(map(_modified_ns, _copies(kind, path.parent)), default=0)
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
