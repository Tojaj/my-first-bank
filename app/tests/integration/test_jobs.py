"""Background jobs and the database (issue #127)."""

from typing import Any

import pytest
from django.db import connections

from domain.errors import BankNotReady
from mfb.jobs import BackgroundJobs, JobState


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("error", "state"),
    [(None, JobState.DONE), (BankNotReady(), JobState.REFUSED), (OSError(), JobState.FAILED)],
)
def test_jobs_close_their_connection(error: Exception | None, state: JobState):
    used: list[Any] = []

    def work() -> None:
        connection = connections["default"]  # the one of this thread
        connection.ensure_connection()
        used.append(connection)
        if error is not None:
            raise error

    job = BackgroundJobs().start("export", work)
    assert job.wait(10)
    assert job.state is state
    (connection,) = used
    assert connection is not connections["default"]
    assert connection.connection is None
