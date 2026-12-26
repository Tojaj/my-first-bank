"""Static checks for the dependency review job in ci.yaml (issue #23). Text only, no YAML parser."""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
CI = REPO_ROOT / ".github" / "workflows" / "ci.yaml"
BLUEPRINT = REPO_ROOT / "docs" / "repository-blueprint.md"
ACTION_SHA = "bbc44d14a204704ccc493733616cd1e93a0321ec"  # v5.0.1, checked with git ls-remote


def _job(name: str) -> str:
    text = CI.read_text(encoding="utf-8")
    match = re.search(
        rf"^  {re.escape(name)}:\n(.*?)(?=^  \S|\Z)", text, flags=re.MULTILINE | re.DOTALL
    )
    assert match, f"ci.yaml has no {name!r} job"
    return match.group(0)


def test_dependency_review_runs_only_on_pull_request():
    assert re.search(
        r"^    if: github\.event_name == 'pull_request'\s*$", _job("dependency-review"), re.M
    )


def test_dependency_review_is_read_only_and_has_a_timeout():
    job = _job("dependency-review")
    assert re.search(r"^    permissions:\n      contents: read\s*$", job, re.M)
    assert re.search(r"^    timeout-minutes: \d+\s*$", job, re.M)


def test_dependency_review_action_is_pinned_by_sha_with_version_comment():
    assert f"actions/dependency-review-action@{ACTION_SHA} # v5.0.1" in _job("dependency-review")


def test_dependency_review_fails_on_moderate_or_higher():
    assert re.search(r"^\s+fail-on-severity: moderate\s*$", _job("dependency-review"), re.M)


def test_aggregate_ci_job_requires_dependency_review():
    ci_job = _job("ci")
    needs = re.search(r"^    needs: \[(.*)\]\s*$", ci_job, re.M)
    assert needs, "aggregate CI job has no needs list"
    assert "dependency-review" in [name.strip() for name in needs.group(1).split(",")]
    assert "DEPENDENCY_REVIEW: ${{ needs.dependency-review.result }}" in ci_job
    assert '"$DEPENDENCY_REVIEW"' in ci_job


@pytest.mark.docs
def test_blueprint_places_dependency_review_in_ci_and_codeql_in_default_setup():
    text = BLUEPRINT.read_text(encoding="utf-8")
    assert "`dependency-review.yaml`" not in text, "dependency review is a job in ci.yaml"
    assert "`codeql.yaml`" not in text, "CodeQL uses GitHub default setup, not a workflow file"
    assert "dependency review" in text.lower()
