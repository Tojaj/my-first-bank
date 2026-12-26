"""What is left of the bank outside its tables, for its deletion (SPR-032 point 3).

Only the write gateway may call `delete_copies` and `erase_deleted_rows`, under its lock.
"""

import logging
import shutil
from contextlib import suppress
from pathlib import Path

from django.db import Error, OperationalError, connection
from django.db.transaction import TransactionManagementError

from persistence.snapshots import delete_snapshots, sync_path

logger = logging.getLogger(__name__)

_ATTEMPTS = 5
# Short, because no page can store its session while SQLite waits for the end of a reading.
_WAIT_MS = 2_000


def delete_copies(work_dir: Path, snapshot_dir: Path) -> None:
    """Delete working files, snapshots and the database that "Undo an import" put aside.

    Raises OSError at the first file that cannot be deleted. After a normal end the files do not
    come back, even if the power fails.
    """
    if work_dir.exists():
        empty_work_dir(work_dir)
        sync_path(work_dir)
    if snapshot_dir.exists():
        delete_snapshots(snapshot_dir)
        sync_path(snapshot_dir)
    # Both are beside the database. docs/runbook.md tells the operator to use this name.
    _delete_replaced_database(snapshot_dir.with_name("before-undo"))


def empty_work_dir(directory: Path) -> None:
    """Delete everything in the directory, which only the app uses; links are not followed."""
    for path in directory.iterdir():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()


def erase_deleted_rows() -> None:
    """Remove from the database file what was deleted from its tables.

    SQLite only marks deleted rows as free space, so names would stay readable in the file. A page
    that is reading can prevent this for a moment. If it lasts, that is logged, not raised: the
    rows themselves are gone.
    """
    if connection.in_atomic_block:
        raise TransactionManagementError("VACUUM cannot run inside a transaction")
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA busy_timeout")
        (usual_ms,) = cursor.fetchone()
        cursor.execute(f"PRAGMA busy_timeout = {_WAIT_MS}")
    failure: Error | None = None
    try:
        for _attempt in range(_ATTEMPTS):
            try:
                _clean()
            except Error as error:
                failure = error
            else:
                return
    finally:
        with connection.cursor() as cursor:
            cursor.execute(f"PRAGMA busy_timeout = {usual_ms:d}")
    logger.error(
        "The database file could not be cleaned and may still hold data of the deleted bank",
        exc_info=failure,
    )


def _clean() -> None:
    with connection.cursor() as cursor:
        # Writes the database anew without its free space, but at first only into the WAL file.
        cursor.execute("VACUUM")
        cursor.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        busy, _pages, _moved = cursor.fetchone()
    if busy:
        raise OperationalError("the WAL file is in use")


def _delete_replaced_database(directory: Path) -> None:
    if not directory.is_dir():
        return
    name = Path(connection.settings_dict["NAME"]).name
    for ending in ("", "-wal", "-shm"):
        (directory / f"{name}{ending}").unlink(missing_ok=True)
    sync_path(directory)
    # Other files of the operator may be in it.
    if not any(directory.iterdir()):
        with suppress(OSError):
            directory.rmdir()
