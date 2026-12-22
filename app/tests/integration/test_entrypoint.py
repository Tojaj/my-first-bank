"""deploy/entrypoint.sh: migrate first, then run the container command (issue #33)."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
ENTRYPOINT = APP_DIR.parent / "deploy" / "entrypoint.sh"


def _start(db_path: Path) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "MFB_DB_PATH": str(db_path),
        "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
    }
    return subprocess.run(  # noqa: S603 - fixed script from this repository
        [str(ENTRYPOINT), "echo", "server started"],
        cwd=APP_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_spr_031_entrypoint_migrates_then_runs_the_command(tmp_path: Path):
    db_path = tmp_path / "db.sqlite3"
    for _ in range(2):  # the second start finds an up-to-date database
        result = _start(db_path)
        assert result.returncode == 0, result.stderr
        assert result.stdout.endswith("server started\n")
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT count(*) FROM app_state").fetchone() == (0,)


def test_spr_031_failed_migration_stops_the_start_and_keeps_the_file(tmp_path: Path):
    db_path = tmp_path / "db.sqlite3"
    damaged = b"not a database, but maybe the only copy" * 100
    db_path.write_bytes(damaged)
    result = _start(db_path)
    assert result.returncode != 0
    assert "file is not a database" in result.stderr
    assert "server started" not in result.stdout
    assert db_path.read_bytes() == damaged
