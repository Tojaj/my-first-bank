"""The import of a whole bank: check a file, show what it would replace, then replace it."""

import dataclasses
import hashlib
import logging
import threading
import uuid
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from django.conf import settings
from django.db import OperationalError

from domain.backup import BankSummary, summarize
from domain.clock import Clock
from domain.errors import (
    BackupDamaged,
    BackupRefused,
    BankNotActivated,
    BankNotReady,
    InvalidRequestToken,
    SummaryChanged,
)
from domain.requests import FormKind
from mfb.jobs import BackgroundJobs, Job, JobRunning, JobState
from persistence.backup_file import read_backup
from persistence.gateway import DomainWriteGateway
from persistence.request_tokens import issue_token
from persistence.startup import StartupStatus

logger = logging.getLogger(__name__)

IMPORT_JOB = "import"


class ImportProblem(StrEnum):
    """Why nothing was replaced, if it was not the file."""

    SUMMARY_CHANGED = "summaryChanged"
    FORM_EXPIRED = "formExpired"
    # Most often a full disk.
    NOT_STORED = "notStored"
    UNEXPECTED = "unexpected"


class UnknownCandidate(Exception):
    """There is no checked file with this ID (any more)."""


@dataclass(frozen=True)
class CurrentBank:
    """The bank that an import would replace."""

    last_sequence: int
    # The startup check passed (DAT-014).
    verified: bool
    # False: too damaged to be shown.
    readable: bool
    # None: not readable, or there is no bank yet.
    summary: BankSummary | None


@dataclass(frozen=True)
class Candidate:
    """A checked file and what the parent has to confirm."""

    id: str
    file_sha256: str
    summary: BankSummary
    current: CurrentBank


@dataclass(frozen=True)
class ImportStatus:
    # Kind of the job that is running now; it need not be an import.
    running_job: str | None
    problem: ImportProblem | BackupRefused | None
    candidate: Candidate | None
    # Result of the check after the last import, or None if there was none.
    imported: StartupStatus | None


class BankImports:
    """The one import of the server, kept in memory only: a restart forgets it (SPR-022).

    Its file is in WORK_DIR, which the start of the server empties.
    """

    def __init__(self, clock: Clock, gateway: DomainWriteGateway, jobs: BackgroundJobs) -> None:
        self._clock = clock
        self._gateway = gateway
        self._jobs = jobs
        # For every change of the three below, by the job and by requests.
        self._lock = threading.Lock()
        self._candidate: Candidate | None = None
        self._problem: ImportProblem | BackupRefused | None = None
        self._imported: StartupStatus | None = None

    def issue_token(self) -> str:
        """For one rendering of the confirmation."""
        return issue_token(FormKind.IMPORT_BANK, self._clock)

    def check(self, upload: Path) -> Job:
        """Take over the file and check it in the background, or raise `JobRunning`."""
        if (running := self._running_job()) is not None:
            raise JobRunning(kind=running)
        candidate_id = str(uuid.uuid4())
        path = _path(candidate_id)
        upload.rename(path)
        try:
            return self._jobs.start(IMPORT_JOB, lambda: self._run_check(candidate_id))
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def confirm(self, token: str, candidate_id: str, seen_sequence: int) -> Job:
        """Replace the bank in the background. Raises `JobRunning` or `UnknownCandidate`."""
        if (running := self._running_job()) is not None:
            raise JobRunning(kind=running)
        self._find(candidate_id)
        return self._jobs.start(
            IMPORT_JOB, lambda: self._run_replacement(token, candidate_id, seen_sequence)
        )

    def cancel(self, candidate_id: str) -> None:
        """Delete the file, unless it is gone already or an import is running."""
        if self._running_job() == IMPORT_JOB:
            return
        with self._lock:
            if self._candidate is not None and self._candidate.id == candidate_id:
                self._discard()
                self._problem = None

    def forget(self) -> None:
        """Forget the checked file and the last result, because the bank was deleted."""
        with self._lock:
            self._discard()
            self._problem = self._imported = None

    def status(self) -> ImportStatus:
        # The job first: it stores its outcome before it ends.
        running = self._running_job()
        with self._lock:
            return ImportStatus(running, self._problem, self._candidate, self._imported)

    def _running_job(self) -> str | None:
        job = self._jobs.current
        return job.kind if job is not None and job.state is JobState.RUNNING else None

    def _find(self, candidate_id: str) -> Candidate:
        candidate = self._candidate
        if candidate is None or candidate.id != candidate_id:
            raise UnknownCandidate
        return candidate

    def _discard(self) -> None:
        """Only with the lock."""
        if self._candidate is not None:
            _delete(_path(self._candidate.id))
            self._candidate = None

    def _run_check(self, candidate_id: str) -> None:
        with self._lock:
            self._discard()
            self._problem = self._imported = None
        path = _path(candidate_id)
        try:
            file_sha256 = _sha256(path)
            candidate = Candidate(
                id=candidate_id,
                file_sha256=file_sha256,
                summary=summarize(read_backup(path)),
                current=self._describe_current(),
            )
        except Exception as error:
            _delete(path)
            self._store_problem(error)
            raise
        with self._lock:
            self._candidate = candidate

    def _run_replacement(self, token: str, candidate_id: str, seen_sequence: int) -> None:
        with self._lock:
            self._problem = self._imported = None
        try:
            candidate = self._find(candidate_id)
            status = self._replace(token, candidate, seen_sequence)
        except Exception as error:
            if isinstance(error, SummaryChanged):
                self._refresh_summary(candidate_id)
            with self._lock:
                # Without its file, or with another one, it can never be confirmed.
                if isinstance(error, BackupRefused | FileNotFoundError):
                    self._discard()
            self._store_problem(error)
            raise
        with self._lock:
            self._discard()
            self._imported = status

    def _replace(self, token: str, candidate: Candidate, seen_sequence: int) -> StartupStatus:
        # Also notices a change without an operation, such as a new child. The gateway checks the
        # sequence again under its lock.
        current = self._describe_current()
        if current != candidate.current:
            raise SummaryChanged(current=current.last_sequence)
        path = _path(candidate.id)
        if _sha256(path) != candidate.file_sha256:
            raise BackupDamaged(problem="changed after the check")
        result = self._gateway.replace_bank(
            token,
            read_backup(path),
            seen_sequence=seen_sequence,
            snapshot_dir=settings.SNAPSHOT_DIR,
        )
        return result.status

    def _refresh_summary(self, candidate_id: str) -> None:
        current = self._describe_current()
        with self._lock:
            if self._candidate is not None and self._candidate.id == candidate_id:
                self._candidate = dataclasses.replace(self._candidate, current=current)

    def _describe_current(self) -> CurrentBank:
        # Before the data: an operation posted in between then makes the summary outdated.
        last_sequence = self._gateway.last_sequence()
        verified = True
        try:
            try:
                bank = self._gateway.capture_bank()
            except BankNotActivated:
                bank = None
            except BankNotReady:
                verified = False
                bank = self._gateway.read_unverified_bank()
            summary = None if bank is None else summarize(bank)
        except Exception:
            # An import must be able to repair any damage (DAT-014 point 4).
            logger.exception("The current bank cannot be shown before an import")
            return CurrentBank(last_sequence, verified=False, readable=False, summary=None)
        return CurrentBank(last_sequence, verified=verified, readable=True, summary=summary)

    def _store_problem(self, error: Exception) -> None:
        if isinstance(error, BackupRefused):
            # It carries only IDs and places in the file.
            logger.warning("An uploaded backup was refused: %r", error)
        with self._lock:
            self._problem = _problem(error)


def _path(candidate_id: str) -> Path:
    """Only for an ID made here, never for one from a request."""
    return settings.WORK_DIR / f"import-{candidate_id}.zip"


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _delete(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        # Must not hide how the import ended. The next start of the server deletes it.
        logger.exception("A file of an import could not be deleted")


def _problem(error: Exception) -> ImportProblem | BackupRefused:
    match error:
        case BackupRefused():
            return error
        case SummaryChanged():
            return ImportProblem.SUMMARY_CHANGED
        case InvalidRequestToken():
            return ImportProblem.FORM_EXPIRED
        # The second is how SQLite reports a full disk or a database that stays locked.
        case OSError() | OperationalError():
            return ImportProblem.NOT_STORED
        case _:
            return ImportProblem.UNEXPECTED
