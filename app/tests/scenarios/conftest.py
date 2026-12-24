"""Fixtures of the sample scenarios."""

import pytest

from persistence import startup


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> None:
    """A passed startup check, which every write requires."""
    # Restores the flag after the test, so that no other test finds a passed check.
    monkeypatch.setattr(startup, "_last_result", None)
    startup.run_startup_check()
