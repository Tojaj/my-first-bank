"""Shared pytest fixtures."""

import datetime
import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from django.test import override_settings
from django.utils import translation

from domain.clock import FakeClock
from domain.gateway import WriteGateway

# Searched upwards: mutmut runs a copy of the tests from app/mutants/, one level deeper.
FIXTURES = next(
    spec / "schema/fixtures"
    for parent in Path(__file__).resolve().parents
    if (spec := parent / "web-spec").is_dir()
)
REPO_ROOT = FIXTURES.parents[2]

_opened_docs: set[str] = set()


def _note_opened_docs(event: str, args: tuple[object, ...]) -> None:
    if event == "open" and isinstance(args[0], str) and args[0].endswith(".md"):
        path = Path(args[0]).resolve()
        if path.is_relative_to(REPO_ROOT) and not path.is_relative_to(REPO_ROOT / "web-spec"):
            _opened_docs.add(str(path.relative_to(REPO_ROOT)))


sys.addaudithook(_note_opened_docs)


@pytest.fixture(autouse=True)
def tests_of_docs_are_marked(request: pytest.FixtureRequest) -> Iterator[None]:
    """CI runs only the tests marked `docs` when only documentation changed (issue #123)."""
    _opened_docs.clear()
    yield
    if _opened_docs and request.node.get_closest_marker("docs") is None:
        pytest.fail(f"add @pytest.mark.docs, the test reads {sorted(_opened_docs)}", pytrace=False)


@pytest.fixture(scope="session")
def django_db_modify_db_settings(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Give each test run its own database file.

    Django deletes an old test database at the start of a run. With one shared file, `make check`
    of the pre-push hook would replace the tables of a `make test` that is still running.
    """
    from django.db import connection

    file = tmp_path_factory.mktemp("database") / "test_db.sqlite3"
    connection.settings_dict["TEST"]["NAME"] = str(file)


@pytest.fixture(scope="session", autouse=True)
def work_files(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Keep working files and snapshots of the tests away from those of the developer."""
    directory = tmp_path_factory.mktemp("data")
    with override_settings(WORK_DIR=directory / "mfb-work", SNAPSHOT_DIR=directory / "snapshots"):
        yield


@pytest.fixture(scope="session", autouse=True)
def static_files() -> Iterator[None]:
    """Serve static files from the source, so that tests need no collectstatic."""
    with override_settings(STATIC_ROOT=None, WHITENOISE_USE_FINDERS=True):
        yield


@pytest.fixture(autouse=True)
def no_language_of_another_test() -> Iterator[None]:
    """A request leaves its language active in the thread, where only another request changes it."""
    yield
    translation.deactivate()


@pytest.fixture
def czech() -> Iterator[None]:
    """For a browser that asks for no language, as that of the tests; otherwise it is English."""
    with override_settings(LANGUAGE_CODE="cs"):
        yield


@pytest.fixture
def activated_bank(db: None) -> FakeClock:
    """Activate the bank without any profile; return a clock at the moment of activation.

    The first interest cycle is due two minutes later.
    """
    # Here, because the unit tests load this file too and need no models.
    from persistence.models import BankConfiguration

    backup = json.loads((FIXTURES / "valid-active-min.json").read_text(encoding="utf-8"))
    configuration = backup["bankConfiguration"]
    schedule = configuration["schedule"]
    cycle = schedule["nextCycle"]
    BankConfiguration.objects.create(
        bank_zone_id=configuration["bankZoneId"],
        rate_period=configuration["ratePeriod"],
        global_rate_units=configuration["globalRateUnits"],
        activated_at=configuration["activatedAt"],
        schedule_day=schedule["scheduleDay"],
        schedule_local_time=datetime.time.fromisoformat(schedule["scheduleLocalTime"]),
        next_cycle_requested_local_date=datetime.date.fromisoformat(cycle["requestedLocalDate"]),
        next_cycle_requested_local_time=datetime.time.fromisoformat(cycle["requestedLocalTime"]),
        next_cycle_scheduled_for=cycle["scheduledFor"],
        next_cycle_zone_id=cycle["zoneId"],
        next_cycle_utc_offset_seconds=cycle["utcOffsetSeconds"],
    )
    return FakeClock(configuration["activatedAt"])


@pytest.fixture
def activated_gateway(activated_bank: FakeClock, monkeypatch: pytest.MonkeyPatch) -> WriteGateway:
    """Write gateway of the activated bank, on its clock, with a passed startup check."""
    from persistence import startup
    from persistence.gateway import DomainWriteGateway
    from persistence.settlement import InterestSettler

    # Restores the flag after the test, so that no other test finds a passed check.
    monkeypatch.setattr(startup, "_last_result", None)
    startup.run_startup_check()
    return DomainWriteGateway(activated_bank, InterestSettler())
