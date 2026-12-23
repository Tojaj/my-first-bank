"""The export of the whole bank: a file made in the background and offered once it is checked."""

import dataclasses
import hashlib
import logging
import threading
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO

from django.conf import settings

from domain.backup import BankData
from domain.backup_json import write_bank
from domain.clock import Clock
from domain.errors import (
    BackupDamaged,
    BackupRefused,
    BackupTooLarge,
    BankNotActivated,
    BankNotReady,
)
from mfb.jobs import BackgroundJobs, Job, JobState
from persistence.backup_file import read_backup
from persistence.backup_zip import pack
from persistence.gateway import DomainWriteGateway

logger = logging.getLogger(__name__)

EXPORT_JOB = "export"


class ExportProblem(StrEnum):
    """Why there is no new file."""

    NOT_READY = "notReady"
    NOT_ACTIVATED = "notActivated"
    TOO_LARGE = "tooLarge"
    CHECK_FAILED = "checkFailed"
    # Most often a full disk.
    NOT_STORED = "notStored"
    UNEXPECTED = "unexpected"


class UnknownExport(Exception):
    """There is no file with this ID (any more)."""


class ExportNotSent(Exception):
    """The file has not been downloaded completely yet, so it cannot be on a device."""


@dataclass(frozen=True)
class BankExport:
    """A checked backup file. The record stays after the file was deleted."""

    id: str
    size: int
    captured_at_utc_ms: int
    zone_id: str
    data_sha256: str
    # The server handed over the last byte.
    sent: bool = False
    # The parent confirmed that the file is on their device; it is deleted here (SPR-003).
    saved: bool = False


@dataclass(frozen=True)
class ExportStatus:
    # Kind of the job that is running now; it need not be an export.
    running_job: str | None
    # Whether a new export can start.
    can_start: bool
    problem: ExportProblem | None
    export: BankExport | None


class ExportFile:
    """The contents in blocks. `on_sent` is called once the reader comes back after the last one."""

    block_bytes = 64 * 1024

    def __init__(self, file: BinaryIO, size: int, on_sent: Callable[[], None]) -> None:
        self._file = file
        self._size = size
        self._on_sent = on_sent

    def __iter__(self) -> Iterator[bytes]:
        handed_over = 0
        while block := self._file.read(self.block_bytes):
            yield block
            # Only here, not before: an interrupted download never asks for the next block.
            handed_over += len(block)
        if handed_over == self._size:
            self._on_sent()

    def close(self) -> None:
        self._file.close()


class BankExports:
    """The one export of the server, kept in memory only: a restart forgets it (SPR-022).

    Its file is in WORK_DIR, which the start of the server empties.
    """

    def __init__(self, clock: Clock, gateway: DomainWriteGateway, jobs: BackgroundJobs) -> None:
        self._clock = clock
        self._gateway = gateway
        self._jobs = jobs
        # For every change of the two below, by the job and by requests.
        self._lock = threading.Lock()
        self._export: BankExport | None = None
        self._problem: ExportProblem | None = None

    def start(self) -> Job:
        """Make a new file in the background, or raise `JobRunning`."""
        return self._jobs.start(EXPORT_JOB, self._run)

    def status(self) -> ExportStatus:
        # The job first: it stores its outcome before it ends.
        job = self._jobs.current
        running = job.kind if job is not None and job.state is JobState.RUNNING else None
        with self._lock:
            export, problem = self._export, self._problem
        blocked = self._blocked()
        return ExportStatus(
            running_job=running,
            can_start=running is None and blocked is None,
            problem=blocked or problem,
            export=export,
        )

    def open(self, export_id: str) -> ExportFile:
        """Open the file for a download, or raise `UnknownExport`. The caller closes it."""
        export = self._find(export_id)
        try:
            file = _path(export.id).open("rb")
        except FileNotFoundError:
            raise UnknownExport from None
        return ExportFile(file, export.size, lambda: self._mark_sent(export.id))

    def confirm_saved(self, export_id: str) -> None:
        """The parent has the file, so delete it here; its record stays for SPR-032.

        Raises `UnknownExport` or `ExportNotSent`.
        """
        with self._lock:
            export = self._find(export_id)
            if not export.sent:
                raise ExportNotSent
            _path(export.id).unlink(missing_ok=True)
            self._export = dataclasses.replace(export, saved=True)

    def forget(self) -> None:
        """Forget the export of a bank that was deleted together with its file."""
        with self._lock:
            self._export = self._problem = None

    def find_file(self, export_id: str) -> BankExport:
        """The export whose file can be downloaded, or raise `UnknownExport`."""
        export = self._find(export_id)
        if not _path(export.id).is_file():
            raise UnknownExport
        return export

    def _find(self, export_id: str) -> BankExport:
        export = self._export
        if export is None or export.id != export_id:
            raise UnknownExport
        return export

    def _mark_sent(self, export_id: str) -> None:
        with self._lock:
            # A new export may have replaced it during the download.
            if self._export is not None and self._export.id == export_id:
                self._export = dataclasses.replace(self._export, sent=True)

    def _blocked(self) -> ExportProblem | None:
        try:
            self._gateway.require_bank()
        except BankNotReady:
            return ExportProblem.NOT_READY
        except BankNotActivated:
            return ExportProblem.NOT_ACTIVATED
        return None

    def _run(self) -> None:
        try:
            export = self._create()
        except Exception as error:
            with self._lock:
                self._problem = _problem(error)
            if isinstance(error, BackupRefused):
                # It carries only IDs and places in the data. The bank stays in use: its own
                # check at the start decides about that (DAT-014).
                logger.error("The export did not pass its check: %r", error)
            raise
        with self._lock:
            self._export, self._problem = export, None

    def _create(self) -> BankExport:
        # Before the capture, so that the file surely holds everything up to this time.
        now = self._clock.now_utc_ms()
        bank = self._gateway.capture_bank()
        self._discard()
        data = write_bank(bank)
        export_id = str(uuid.uuid4())
        path = _path(export_id)
        unfinished = path.with_suffix(".tmp")
        # Normally there since the start of the server, unless that failed.
        settings.WORK_DIR.mkdir(mode=0o700, exist_ok=True)
        try:
            pack(unfinished, data)
            _check(unfinished, bank)
            size = unfinished.stat().st_size
            unfinished.rename(path)
        except BaseException:
            unfinished.unlink(missing_ok=True)
            raise
        return BankExport(
            id=export_id,
            size=size,
            captured_at_utc_ms=now,
            zone_id=bank.configuration.schedule.zone_id,
            data_sha256=hashlib.sha256(data).hexdigest(),
        )

    def _discard(self) -> None:
        """Forget the previous export first, because the disk may not have space for two files."""
        with self._lock:
            if self._export is not None:
                _path(self._export.id).unlink(missing_ok=True)
                self._export = None


def _path(export_id: str) -> Path:
    """Only for an ID made here, never for one from a request."""
    return settings.WORK_DIR / f"export-{export_id}.zip"


def _check(path: Path, bank: BankData) -> None:
    if read_backup(path) != bank:
        raise BackupDamaged(problem="differs from the bank")


def _problem(error: Exception) -> ExportProblem | None:
    match error:
        case BankNotReady() | BankNotActivated():
            # `status` asks for these each time, because they end without a new export.
            return None
        case BackupTooLarge():
            return ExportProblem.TOO_LARGE
        case BackupRefused():
            return ExportProblem.CHECK_FAILED
        case OSError():
            return ExportProblem.NOT_STORED
        case _:
            return ExportProblem.UNEXPECTED
