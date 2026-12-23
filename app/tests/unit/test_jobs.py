"""The one slot for background jobs (issue #127)."""

import logging
import threading

import pytest

from domain.errors import BankNotReady
from mfb.jobs import BackgroundJobs, Job, JobRunning, JobState

SECONDS = 10


def finished(job: Job) -> Job:
    assert job.wait(SECONDS)
    return job


def test_nfr3_2_job_gives_its_result():
    jobs = BackgroundJobs()
    assert jobs.current is None
    release = threading.Event()

    def work() -> tuple[bool, str]:
        assert release.wait(SECONDS)
        thread = threading.current_thread()
        return thread.daemon, thread.name

    job = jobs.start("export", work)
    assert jobs.current is job
    assert (job.kind, job.state, job.result, job.error) == ("export", JobState.RUNNING, None, None)

    release.set()
    finished(job)
    assert jobs.current is job
    assert (job.state, job.result, job.error) == (JobState.DONE, (True, "job export"), None)


def test_nfr3_2_domain_error_refuses_the_job(caplog: pytest.LogCaptureFixture):
    error = BankNotReady()

    def work() -> None:
        raise error

    job = finished(BackgroundJobs().start("export", work))
    assert (job.state, job.result, job.error) == (JobState.REFUSED, None, error)
    assert caplog.records == []


def test_nfr3_2_refusal_does_not_keep_the_data_of_the_job():
    # The frames of the traceback would hold a whole refused backup until the next job.
    def work() -> None:
        try:
            raise ValueError
        except ValueError:
            raise BankNotReady from None

    error = finished(BackgroundJobs().start("import", work)).error
    assert error is not None
    assert (error.__traceback__, error.__context__, error.__cause__) == (None, None, None)


def test_nfr3_2_failure_is_logged_without_details_in_the_job(caplog: pytest.LogCaptureFixture):
    def work() -> None:
        raise OSError("no space left on /data/work")

    job = finished(BackgroundJobs().start("export", work))
    assert (job.state, job.result, job.error) == (JobState.FAILED, None, None)
    (record,) = caplog.records
    assert record.levelno == logging.ERROR
    assert "export" in record.getMessage()
    assert "Traceback" in caplog.text
    assert "no space left" in caplog.text


def test_nfr3_2_second_start_is_refused_while_one_runs():
    jobs = BackgroundJobs()
    release = threading.Event()
    first = jobs.start("export", lambda: release.wait(SECONDS))

    with pytest.raises(JobRunning) as caught:
        jobs.start("import", lambda: pytest.fail("must not run"))
    assert caught.value.kind == "export"
    assert jobs.current is first
    release.set()
    assert finished(first).result is True


@pytest.mark.parametrize("error", [None, BankNotReady(), OSError()])
def test_nfr3_2_new_start_after_the_end(error: Exception | None):
    jobs = BackgroundJobs()

    def first() -> None:
        if error is not None:
            raise error

    finished(jobs.start("export", first))
    second = finished(jobs.start("import", lambda: 2))
    assert jobs.current is second
    assert (second.kind, second.result) == ("import", 2)


def test_nfr3_2_starts_at_once_give_one_job(monkeypatch: pytest.MonkeyPatch):
    """The second start comes after the first found the slot free and before it took it."""
    jobs = BackgroundJobs()
    release = threading.Event()
    outcomes: list[Job | JobRunning] = []

    def start_second() -> None:
        try:
            outcomes.append(jobs.start("second", lambda: None))
        except JobRunning as error:
            outcomes.append(error)

    second = threading.Thread(target=start_second)
    start_thread = threading.Thread.start

    def start_in_the_middle(thread: threading.Thread) -> None:
        if thread.name == "job first":
            start_thread(second)
            # Without a lock it ends here; with one it waits for the first start to finish.
            second.join(0.2)
        start_thread(thread)

    monkeypatch.setattr(threading.Thread, "start", start_in_the_middle)
    first = jobs.start("first", lambda: release.wait(SECONDS))
    second.join(SECONDS)
    release.set()

    (refused,) = outcomes
    assert isinstance(refused, JobRunning)
    assert refused.kind == "first"
    assert jobs.current is finished(first)


def test_nfr3_2_slot_stays_free_if_no_thread_can_start(monkeypatch: pytest.MonkeyPatch):
    jobs = BackgroundJobs()

    def no_thread(_: threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", no_thread)
        with pytest.raises(RuntimeError, match="new thread"):
            jobs.start("export", lambda: 1)
    assert jobs.current is None
    assert finished(jobs.start("export", lambda: 1)).result == 1
