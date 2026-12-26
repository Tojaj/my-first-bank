"""The version of the app and the commit it was built from (issue #202)."""

import importlib
import os
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from mfb import version

APP_DIR = Path(__file__).resolve().parents[2]
COMMIT = "3f2a9c1b7d04e5f60718293a4b5c6d7e8f901234"


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Lets a test start the module again with its own environment."""
    monkeypatch.delenv("MFB_COMMIT", raising=False)
    yield
    monkeypatch.undo()
    importlib.reload(version)


def test_version_is_the_one_in_pyproject():
    project = tomllib.loads((APP_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == version.VERSION


def test_version_with_commit(started: None, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MFB_COMMIT", COMMIT)
    importlib.reload(version)
    assert version.version_text("local build") == f"{version.VERSION} (3f2a9c1b7d04)"


@pytest.mark.parametrize("commit", [None, "", "  "])
def test_version_of_a_local_build(
    started: None, monkeypatch: pytest.MonkeyPatch, commit: str | None
):
    if commit is not None:
        monkeypatch.setenv("MFB_COMMIT", commit)
    importlib.reload(version)
    assert version.version_text("local build") == f"{version.VERSION} (local build)"


def test_commit_is_read_once_at_the_start(started: None, monkeypatch: pytest.MonkeyPatch):
    importlib.reload(version)
    monkeypatch.setenv("MFB_COMMIT", COMMIT)
    assert version.version_text("local build") == f"{version.VERSION} (local build)"


# In a process of its own, because pytest adds handlers and a level that would hide missing ones.
_START = """
import logging
import mfb.wsgi

logging.getLogger("mfb.elsewhere").info("another message")
"""


@pytest.mark.parametrize("database", ["empty", "damaged"])
def test_start_is_logged_with_the_version(tmp_path: Path, database: str):
    path = tmp_path / "db.sqlite3"
    if database == "damaged":
        path.write_bytes(b"this is not a database" * 100)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MFB_")}
    env |= {
        "DJANGO_SETTINGS_MODULE": "mfb.settings",
        "MFB_SECRET_KEY": "x",
        "MFB_DB_PATH": str(path),
        "MFB_TICK": "0",
        "MFB_COMMIT": COMMIT,
    }
    log = subprocess.run(  # noqa: S603
        [sys.executable, "-W", "ignore", "-c", _START],
        cwd=APP_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    ).stderr
    line = f"INFO mfb.version: My First Bank {version.VERSION} (3f2a9c1b7d04) starts"
    assert log.count(line) == 1
    assert log.count("My First Bank") == 1
    # Before whatever the startup check says about the database.
    assert line in log.splitlines()[0]
    # Only this logger became louder.
    assert "another message" not in log
