"""Nightly mutation tests of the domain core (issue #48). Text and TOML only."""

import ast
import re
import runpy
import shutil
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
APP = REPO_ROOT / "app"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "nightly.yaml"


def _pyproject() -> dict:
    return tomllib.loads((APP / "pyproject.toml").read_text(encoding="utf-8"))


def _imports_domain(path: Path) -> bool:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        else:
            continue
        if any(module.split(".")[0] == "domain" for module in modules):
            return True
    return False


def test_mutmut_is_an_exactly_pinned_dev_dependency():
    dev = _pyproject()["dependency-groups"]["dev"]
    assert any(re.fullmatch(r"mutmut==\d+\.\d+\.\d+", item) for item in dev)


def test_only_the_domain_core_is_mutated():
    assert _pyproject()["tool"]["mutmut"]["source_paths"] == ["domain/"]


def test_every_unit_test_of_the_domain_is_selected_for_mutation_runs():
    selected = _pyproject()["tool"]["mutmut"]["pytest_add_cli_args_test_selection"]
    domain_tests = [
        path.relative_to(APP).as_posix()
        for path in sorted((APP / "tests" / "unit").rglob("test_*.py"))
        if _imports_domain(path)
    ]
    assert domain_tests
    assert sorted(selected) == domain_tests


def test_the_spec_fixtures_are_found_from_the_copy_that_mutmut_makes(tmp_path: Path):
    """mutmut runs the tests from app/mutants/, one level deeper than app/."""
    fixtures = tmp_path / "web-spec" / "schema" / "fixtures"
    fixtures.mkdir(parents=True)
    conftest = tmp_path / "app" / "mutants" / "tests" / "conftest.py"
    conftest.parent.mkdir(parents=True)
    shutil.copy(APP / "tests" / "conftest.py", conftest)

    assert runpy.run_path(str(conftest))["FIXTURES"] == fixtures


def test_mutation_output_is_ignored_by_git():
    assert "app/mutants/" in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_nightly_runs_on_a_schedule_and_by_hand():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^  schedule:\n    - cron: ", text, re.M)
    assert re.search(r"^  workflow_dispatch:", text, re.M)


def test_nightly_is_read_only_with_a_timeout_and_a_concurrency_group():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^permissions: \{\}$", text, re.M)
    assert re.search(r"^    permissions:\n      contents: read$", text, re.M)
    assert re.search(r"^    timeout-minutes: \d+$", text, re.M)
    assert re.search(r"^concurrency:\n  group: ", text, re.M)


def test_nightly_actions_are_pinned_by_sha():
    uses = re.findall(r"uses: (\S+)", WORKFLOW.read_text(encoding="utf-8"))
    assert uses
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", item) for item in uses)


def test_nightly_runs_the_mutation_target_and_the_rule_coverage_report():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "make mutation" in text
    assert "tools/rule_coverage.py" in text
    assert "GITHUB_STEP_SUMMARY" in text
