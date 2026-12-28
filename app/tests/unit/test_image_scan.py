"""Static checks for the scans of the container images (issue #258). Text only."""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
IMAGE = "ghcr.io/tojaj/my-first-bank"


def _scan_job(workflow: str) -> str:
    text = (REPO_ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    match = re.search(r"^  scan:\n(?:(?:    .*)?\n)+", text, re.M)
    assert match, f"{workflow} has no job 'scan'"
    return match.group(0)


@pytest.mark.parametrize("workflow", ["image.yaml", "nightly.yaml"])
def test_the_scan_fails_only_on_serious_vulnerabilities_with_a_fix(workflow: str):
    job = _scan_job(workflow)
    assert re.search(r"uses: anchore/scan-action@[0-9a-f]{40} # v\d+\.\d+\.\d+$", job, re.M)
    assert "only-fixed: true" in job
    assert "severity-cutoff: high" in job
    # A red run is how the owner learns of a finding, so nothing may turn the failure off.
    assert "fail-build" not in job
    assert "continue-on-error" not in job


@pytest.mark.parametrize("workflow", ["image.yaml", "nightly.yaml"])
def test_the_scan_has_no_rights_and_a_timeout(workflow: str):
    job = _scan_job(workflow)
    assert re.search(r"^    permissions: \{\}$", job, re.M)
    assert re.search(r"^    timeout-minutes: \d+$", job, re.M)


def test_every_new_image_is_scanned_by_digest():
    job = _scan_job("image.yaml")
    assert "image: registry:${{ env.IMAGE }}@${{ needs.build.outputs.amd64 }}" in job


def test_the_newest_release_is_scanned_every_night():
    assert f"image: registry:{IMAGE}:latest" in _scan_job("nightly.yaml")


def test_a_finding_does_not_hold_back_an_image_or_a_release():
    # The new image may be the one that fixes something else.
    text = (REPO_ROOT / ".github" / "workflows" / "image.yaml").read_text(encoding="utf-8")
    needs = re.findall(r"^    needs: (.+)$", text, re.M)
    assert len(needs) == len(re.findall(r"^    needs:", text, re.M)), "write needs on one line"
    assert not any("scan" in item for item in needs)
