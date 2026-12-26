"""The coverage limits of docs/development-strategy.md section 3 (issue #47)."""

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
PYPROJECT = REPO_ROOT / "app" / "pyproject.toml"
DOMAIN_CHECK = 'coverage report --include="domain/*" --fail-under=95'


def _coverage_config() -> dict:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]["coverage"]


def _planned_commands(*args: str) -> str:
    """What `make test` would run, without running it."""
    # The suite itself runs under make, which passes its variables down to a nested make.
    inherited = {"ARGS", "MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"}
    env = {key: value for key, value in os.environ.items() if key not in inherited}
    make = shutil.which("make")
    assert make, "install make"
    result = subprocess.run(  # noqa: S603 - fixed argv, only test-supplied variables
        [make, "--no-print-directory", "-n", "test", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def test_branch_coverage_is_measured():
    assert _coverage_config()["run"].get("branch") is True


def test_overall_limit_is_85_percent():
    assert _coverage_config()["report"]["fail_under"] == 85


def test_limits_are_not_met_by_rounding_up():
    assert _coverage_config()["report"].get("precision", 0) >= 2


def test_full_run_checks_the_domain_core_limit():
    assert DOMAIN_CHECK in _planned_commands()


def test_run_with_args_skips_the_domain_core_limit():
    planned = _planned_commands("ARGS=tests/unit/test_clock.py -x -q")
    assert "pytest tests/unit/test_clock.py" in planned
    assert DOMAIN_CHECK not in planned


def test_ci_tests_job_uses_make_test():
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yaml").read_text(encoding="utf-8")
    assert "run: make test\n" in workflow


@pytest.mark.docs
def test_agents_md_states_the_domain_core_limit():
    assert "95%" in (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
