"""Work that takes longer than a page may take, such as an export (NFR3.2)."""

import logging
import threading
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from django.db import connection

from domain.errors import DomainError

logger = logging.getLogger(__name__)


class JobState(StrEnum):
    RUNNING = "running"
    DONE = "done"
    # A domain rule refused it; `error` says why.
    REFUSED = "refused"
    # Anything else went wrong; the details are only in the log.
    FAILED = "failed"


class JobRunning(Exception):
    """A job is still running, so nothing was started; `kind` is that of the running one."""

    def __init__(self, *, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class Job:
    """One run of some work. `result` and `error` are set before `state` leaves `running`."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.state = JobState.RUNNING
        self.result: Any = None
        self.error: DomainError | None = None
        self._ended = threading.Event()

    def wait(self, timeout_seconds: float) -> bool:
        """Wait for the end; return whether it came in time. Not for pages, which must not wait."""
        return self._ended.wait(timeout_seconds)

    def run(self, work: Callable[[], object]) -> None:
        """Only for `BackgroundJobs`."""
        state = JobState.FAILED
        try:
            try:
                self.result = work()
            finally:
                # Django closes connections only at the end of a web request.
                connection.close()
            state = JobState.DONE
        except DomainError as error:
            # Without the frames that raised it: they would keep the data of the job in memory,
            # such as a whole refused backup, until the next one.
            error.__traceback__ = error.__context__ = error.__cause__ = None
            self.error = error
            state = JobState.REFUSED
        except Exception:
            logger.exception("The job %s failed", self.kind)
        finally:
            # Last, because it frees the slot and pages then read the rest.
            self.state = state
            self._ended.set()


class BackgroundJobs:
    """The one slot for jobs of the whole server.

    It is kept in memory only: a restart forgets the job, and nothing continues by itself
    (SPR-022 point 2).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: Job | None = None

    @property
    def current(self) -> Job | None:
        """The running job or the last finished one."""
        return self._current

    def start(self, kind: str, work: Callable[[], object]) -> Job:
        """Run `work` in a new thread, or raise `JobRunning`. A restart may end it anywhere."""
        with self._lock:
            if self._current is not None and self._current.state is JobState.RUNNING:
                raise JobRunning(kind=self._current.kind)
            job = Job(kind)
            thread = threading.Thread(target=job.run, args=(work,), name=f"job {kind}", daemon=True)
            # Before the slot is taken: if no thread can start, it stays free.
            thread.start()
            self._current = job
            return job
