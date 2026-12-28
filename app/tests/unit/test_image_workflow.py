"""Static checks for image.yaml, which publishes the container image (issue #195). Text only."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"


def _read(path: Path) -> str:
    assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}: create it as the issue requires"
    return path.read_text(encoding="utf-8")


def _workflow() -> str:
    """image.yaml without its comment lines."""
    text = _read(WORKFLOWS / "image.yaml")
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _block(text: str, name: str, indent: int) -> str:
    """The key at this indentation with everything nested under it."""
    pad = " " * indent
    match = re.search(
        rf"^{pad}{re.escape(name)}:[^\n]*(?:\n(?:{pad} [^\n]*)?)*", text, flags=re.MULTILINE
    )
    assert match, f"no {name!r} at indentation {indent}"
    return match.group(0).rstrip()


def _job(name: str) -> str:
    return _block(_block(_workflow(), "jobs", 0), name, 2)


def _permissions(job: str) -> set[str]:
    lines = _block(_job(job), "permissions", 4).splitlines()[1:]
    return {line.strip() for line in lines}


def test_runs_only_on_push_to_main_and_for_every_commit():
    on = _block(_workflow(), "on", 0)
    assert on.split() == ["on:", "push:", "branches:", "[main]"]


def test_runs_are_never_dropped_because_each_commit_has_its_own_group():
    concurrency = _block(_workflow(), "concurrency", 0)
    assert "group: ${{ github.workflow }}-${{ github.sha }}" in concurrency
    assert "cancel-in-progress: false" in concurrency


def test_nfr_1_1_builds_arm64_and_amd64_on_native_runners():
    build = _job("build")
    assert "ubuntu-latest" in build
    assert "ubuntu-24.04-arm" in build
    assert "setup-qemu" not in _workflow()


def test_build_pushes_by_digest_without_a_tag():
    build = _job("build")
    assert "push-by-digest=true" in build
    assert not re.search(r"^\s+tags:", build, flags=re.MULTILINE)
    assert "imagetools create" not in build
    assert re.search(r"^\s+sbom: true$", build, flags=re.MULTILINE)


def test_the_build_gets_its_commit():
    assert re.search(
        r"^\s+build-args: MFB_COMMIT=\$\{\{ github\.sha \}\}$", _job("build"), re.MULTILINE
    )


def test_the_published_digest_is_smoke_tested():
    build = _job("build")
    assert "MFB_SMOKE_IMAGE: ${{ env.IMAGE }}@${{ steps.build.outputs.digest }}" in build
    push = build.index("push-by-digest=true")
    pull = build.index('docker pull "$MFB_SMOKE_IMAGE"')
    smoke = build.index("make container-smoke CONTAINER=docker")
    assert push < pull < smoke


def test_no_build_cache_from_other_runs():
    text = _workflow()
    assert "cache-from" not in text
    assert "cache-to" not in text
    assert "actions/cache" not in text
    assert re.search(r"^\s+cache-binary: false$", text, flags=re.MULTILINE)


def test_the_tag_is_made_only_after_both_builds_passed():
    publish = _job("publish")
    assert re.search(r"^    needs: build$", publish, flags=re.MULTILINE)
    # No "if:" that could run the job although a build failed.
    assert not re.search(r"^    if:", publish, flags=re.MULTILINE)
    merge = re.search(r"^.*imagetools create.*$", publish, flags=re.MULTILINE)
    assert merge, "no command joins the platforms"
    assert '"$IMAGE@${AMD64:?}" "$IMAGE@${ARM64:?}"' in merge.group(0)
    assert "sha-${GITHUB_SHA::12}" in publish
    for arch in ("amd64", "arm64"):
        assert f"needs.build.outputs.{arch}" in publish
        assert f"{arch}: ${{{{ steps.digest.outputs.{arch} }}}}" in _job("build")
    assert not re.search(r":(latest|main)\b", _workflow())


def test_the_merged_image_is_signed_and_reported():
    publish = _job("publish")
    assert "actions/attest@" in publish
    assert "subject-digest: ${{ steps.merge.outputs.digest }}" in publish
    assert "push-to-registry: true" in publish
    assert "GITHUB_STEP_SUMMARY" in publish


def test_permissions_are_given_per_job():
    assert re.search(r"^permissions: \{\}$", _workflow(), flags=re.MULTILINE)
    assert _permissions("build") == {"contents: read", "packages: write"}
    assert _permissions("publish") == {
        "packages: write",
        "id-token: write",
        "attestations: write",
    }


def test_the_only_secret_is_the_token_of_the_run():
    text = _workflow()
    assert "secrets." not in text
    assert "github.token" in text
    assert "persist-credentials: false" in text


def test_every_action_is_pinned_by_sha_with_a_version_comment():
    lines = [
        line.strip()
        for line in _read(WORKFLOWS / "image.yaml").splitlines()
        if re.match(r"\s*(- )?uses:", line)
    ]
    assert lines
    for line in lines:
        assert re.search(r"uses: [\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$", line), line


def test_every_job_has_a_timeout():
    for job in ("build", "publish", "scan", "release"):
        assert re.search(r"^    timeout-minutes: \d+$", _job(job), flags=re.MULTILINE)


def test_image_carries_its_source_description_and_license():
    runtime = _read(REPO_ROOT / "deploy" / "Dockerfile").split(" AS runtime")[1]
    for label in (
        'org.opencontainers.image.source="https://github.com/Tojaj/my-first-bank"',
        "org.opencontainers.image.description=",
        'org.opencontainers.image.licenses="GPL-3.0"',
    ):
        assert label in runtime
    assert "org.opencontainers.image.revision=${{ github.sha }}" in _job("build")


def test_image_does_not_hold_the_tests():
    lines = _read(REPO_ROOT / ".dockerignore").splitlines()
    assert "app/tests" in lines


def test_ci_smoke_tests_the_image_on_arm64_with_podman():
    job = _block(_block(_read(WORKFLOWS / "ci.yaml"), "jobs", 0), "container-smoke", 2)
    assert re.search(r"include:\n\s+- engine: podman\n\s+runner: ubuntu-24\.04-arm\n", job), (
        "one more matrix entry: Podman on arm64"
    )
    assert "runs-on: ${{ matrix.runner }}" in job
    assert "verified on the Pi" not in job
