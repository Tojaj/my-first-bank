"""The deletion of the whole bank, in the background (SPR-032)."""

from dataclasses import dataclass
from enum import StrEnum

from django.conf import settings

from domain.clock import Clock
from domain.errors import (
    BackupOutdated,
    BankFilesNotDeleted,
    BankNotActivated,
    BankNotReady,
    DeletionNotConfirmed,
    InvalidRequestToken,
    SummaryChanged,
)
from domain.requests import FormKind
from mfb.exports import BankExport, BankExports
from mfb.imports import BankImports
from mfb.jobs import BackgroundJobs, Job, JobState
from persistence.gateway import DomainWriteGateway
from persistence.request_tokens import issue_token
from persistence.startup import StartupResult

DELETION_JOB = "delete"


class DeletionProblem(StrEnum):
    """Why the bank cannot be deleted, or why the last attempt did not delete it."""

    NOT_READY = "notReady"
    NOT_ACTIVATED = "notActivated"
    OUTDATED = "outdated"
    CHANGED = "changed"
    OLD_FORM = "oldForm"
    FILES_LEFT = "filesLeft"
    UNEXPECTED = "unexpected"


@dataclass(frozen=True)
class DeletionForm:
    """What the parent sees before the deletion, and what the form sends back."""

    token: str
    last_sequence: int
    operations: int
    children: tuple[str, ...]
    # The backup that the parent confirmed as saved, unless it is known to be outdated.
    backup: BankExport | None


@dataclass(frozen=True)
class DeletionStatus:
    # Kind of the job that is running now; it need not be a deletion.
    running_job: str | None
    # The last job deleted the bank, and there is no new one yet.
    deleted: bool = False
    problem: DeletionProblem | None = None
    # Only if the bank can be deleted now.
    form: DeletionForm | None = None


class BankDeletion:
    """Runs as a job, so that it never meets an export or an import.

    It remembers nothing itself: its outcome is that of the last job, until another one starts.
    """

    def __init__(
        self,
        clock: Clock,
        gateway: DomainWriteGateway,
        jobs: BackgroundJobs,
        exports: BankExports,
        imports: BankImports,
    ) -> None:
        self._clock = clock
        self._gateway = gateway
        self._jobs = jobs
        self._exports = exports
        self._imports = imports

    def start(
        self, token: str, *, backup_id: str | None, without_backup: bool, seen_sequence: int
    ) -> Job:
        """Start the deletion.

        `backup_id` is the export that the parent has. Raises `JobRunning`, `BankNotReady`,
        `BankNotActivated` or `DeletionNotConfirmed`; everything else is the outcome of the job.
        """
        self._gateway.require_bank()
        backup = self._saved_backup()
        if backup_id is not None and (backup is None or backup.id != backup_id):
            raise DeletionNotConfirmed
        if backup_id is None and not without_backup:
            raise DeletionNotConfirmed
        sha256 = backup.data_sha256 if backup is not None and backup_id is not None else None

        def run() -> StartupResult:
            result = self._gateway.delete_bank(
                token,
                saved_backup_sha256=sha256,
                without_backup=without_backup,
                seen_sequence=seen_sequence,
                work_dir=settings.WORK_DIR,
                snapshot_dir=settings.SNAPSHOT_DIR,
            )
            self._exports.forget()
            self._imports.forget()
            return result

        return self._jobs.start(DELETION_JOB, run)

    def status(self) -> DeletionStatus:
        job = self._jobs.current
        if job is not None and job.state is JobState.RUNNING:
            return DeletionStatus(running_job=job.kind)
        last = job if job is not None and job.kind == DELETION_JOB else None
        try:
            self._gateway.require_bank()
        except (BankNotReady, BankNotActivated) as error:
            deleted = last is not None and last.state is JobState.DONE
            if isinstance(error, BankNotReady):
                return DeletionStatus(None, deleted, DeletionProblem.NOT_READY)
            return DeletionStatus(None, deleted, None if deleted else DeletionProblem.NOT_ACTIVATED)
        problem = None if last is None else _problem(last)
        return DeletionStatus(
            running_job=None,
            problem=problem,
            form=DeletionForm(
                token=issue_token(FormKind.DELETE_BANK, self._clock),
                # First: an operation posted after this line makes the form outdated.
                last_sequence=self._gateway.last_sequence(),
                operations=self._gateway.operation_count(),
                children=tuple(self._gateway.profile_names()),
                backup=None if problem is DeletionProblem.OUTDATED else self._saved_backup(),
            ),
        )

    def _saved_backup(self) -> BankExport | None:
        export = self._exports.status().export
        return export if export is not None and export.saved else None


def _problem(job: Job) -> DeletionProblem | None:
    """Why the job ended without a deletion; None if a new bank was set up after it."""
    if job.state is JobState.DONE:
        return None
    match job.error:
        case BackupOutdated():
            return DeletionProblem.OUTDATED
        case SummaryChanged():
            return DeletionProblem.CHANGED
        case InvalidRequestToken():
            return DeletionProblem.OLD_FORM
        case BankFilesNotDeleted():
            return DeletionProblem.FILES_LEFT
        case BankNotReady() | BankNotActivated():
            # Such as it was then; now there is a bank again.
            return None
        case _:
            return DeletionProblem.UNEXPECTED
