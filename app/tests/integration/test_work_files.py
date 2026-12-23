"""Leftover working files are deleted when the server starts (issue #127)."""

import logging
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from pytest_django import Settings

from mfb.work_files import clear_work_dir

APP_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture
def work_dir(settings: Settings, tmp_path: Path) -> Path:
    settings.WORK_DIR = tmp_path / "mfb-work"
    settings.SNAPSHOT_DIR = tmp_path / "snapshots"
    return settings.WORK_DIR


def leave_files(data_dir: Path) -> Path:
    """Put leftovers into the work directory and return a snapshot that must stay."""
    (data_dir / "mfb-work" / "upload").mkdir(parents=True)
    (data_dir / "mfb-work" / "export.zip").write_bytes(b"x")
    (data_dir / "mfb-work" / "upload" / "data.json").write_bytes(b"x")
    (data_dir / "snapshots").mkdir()
    snapshot = data_dir / "snapshots" / "before-import.zip"
    snapshot.write_bytes(b"x")
    return snapshot


def test_spr_022_leftovers_are_removed_and_snapshots_stay(work_dir: Path, tmp_path: Path):
    snapshot = leave_files(tmp_path)
    (work_dir / "link").symlink_to(snapshot.parent, target_is_directory=True)
    clear_work_dir()
    assert list(work_dir.iterdir()) == []
    assert snapshot.read_bytes() == b"x"


def test_spr_022_missing_work_dir_is_created_private(work_dir: Path):
    clear_work_dir()
    assert stat.S_IMODE(work_dir.stat().st_mode) == 0o700


def test_spr_022_failure_is_logged_not_raised(work_dir: Path, caplog: pytest.LogCaptureFixture):
    work_dir.write_bytes(b"a file, not a directory")
    clear_work_dir()
    assert [record.levelno for record in caplog.records] == [logging.ERROR]
    assert "Traceback" in caplog.text


def _run(db_path: Path, *args: str) -> None:
    env = {**os.environ, "MFB_DB_PATH": str(db_path)}
    subprocess.run([sys.executable, *args], cwd=APP_DIR, env=env, check=True)  # noqa: S603 - fixed code


def test_spr_022_only_the_server_start_clears_the_work_dir(tmp_path: Path):
    db_path = tmp_path / "db.sqlite3"
    snapshot = leave_files(tmp_path)
    _run(db_path, "manage.py", "migrate", "--verbosity=0")
    assert len(list((tmp_path / "mfb-work").iterdir())) == 2

    _run(db_path, "-c", "import mfb.wsgi")
    assert list((tmp_path / "mfb-work").iterdir()) == []
    assert snapshot.exists()
