"""Make a release when the version in app/pyproject.toml changes (issue #196).

The job `release` of .github/workflows/image.yaml runs this after the image of the commit
was published. It builds nothing: the release is that image under two more tags. A run that
broke off can be repeated; it finishes what is missing. Needs git, gh and docker buildx, a
checkout with the parent commit and the tags, and GITHUB_SHA, GITHUB_REPOSITORY, IMAGE.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path

PYPROJECT = "app/pyproject.toml"
MIGRATIONS = "app/persistence/migrations"
INSTALLER = "deploy/install.sh"
CI_CHECK = "CI"
CI_TIMEOUT = 30 * 60
CI_PAUSE = 30
_NUMBER = r"(0|[1-9][0-9]*)"
_VERSION = re.compile(rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}")

# What an operator has to know about a version, for the top of the text of its release. A paragraph
# is one line, because GitHub shows every line break in it.
NOTES = {
    "0.13.0": (
        "**The container is locked down.** The app can now write only to its volume and to `/tmp`. "
        "The installer replaces `compose.yaml` for you. If you update by hand, take `compose.yaml` "
        "from this version. This was tested with Podman and Docker on Ubuntu, but not yet with "
        'SELinux (Fedora) or on a Raspberry Pi. If the app does not start, see "If it does not '
        'start" and "Go back to the previous version" in the '
        "[runbook](https://github.com/Tojaj/my-first-bank/blob/v0.13.0/docs/runbook.md).\n\n"
        "**Adding a parent asks for your own password too.** The settings list all parents, and "
        'whoever runs the server can remove one, see "Remove a parent account" in the runbook.'
    ),
}

Run = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


class ReleaseError(Exception):
    """Why there is no release, for the log of the job."""


def parse_version(text: str) -> tuple[int, int, int]:
    match = _VERSION.fullmatch(text)
    if not match:
        raise ReleaseError(f"version {text!r} is not of the form X.Y.Z with plain numbers")
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, check=False)  # noqa: S603


def _output(run: Run, *args: str) -> str:
    result = run(list(args))
    if result.returncode != 0:
        raise ReleaseError(f"`{' '.join(args)}` failed: {result.stderr.strip()}")
    return result.stdout


def _output_if_present(run: Run, missing: str, *args: str) -> str | None:
    """None only if the command failed because the thing is not there."""
    result = run(list(args))
    if result.returncode != 0 and result.stderr.strip().endswith(missing):
        return None
    if result.returncode != 0:
        raise ReleaseError(f"`{' '.join(args)}` failed: {result.stderr.strip()}")
    return result.stdout


def _version_at(run: Run, commit: str) -> str:
    text = _output(run, "git", "show", f"{commit}:{PYPROJECT}")
    return tomllib.loads(text)["project"]["version"]


def _previous_release(run: Run, version: str, sha: str) -> str | None:
    """The tag of the last other release; refuses a version that does not come after it."""
    number = parse_version(version)
    released: dict[tuple[int, int, int], str] = {}
    for tag in _output(run, "git", "tag", "--list", "v*").split():
        if _VERSION.fullmatch(tag.removeprefix("v")):
            released[parse_version(tag.removeprefix("v"))] = tag
    own = released.pop(number, None)
    if own and _output(run, "git", "rev-list", "-n1", own).strip() != sha:
        raise ReleaseError(f"{version} was already released from another commit")
    if not released:
        return None
    last = max(released)
    if number < last:
        raise ReleaseError(f"{version} is not higher than the last release, {released[last]}")
    return released[last]


def _ci_state(run: Run, repository: str, sha: str) -> str:
    """'missing', 'running' or the conclusion of the newest run of the check."""
    path = f"repos/{repository}/commits/{sha}/check-runs?check_name={CI_CHECK}&per_page=100"
    checks = json.loads(_output(run, "gh", "api", path))["check_runs"]
    ours = [check for check in checks if check["app"]["slug"] == "github-actions"]
    if not ours:
        return "missing"
    newest = max(ours, key=lambda check: check["id"])
    return newest["conclusion"] if newest["status"] == "completed" else "running"


def _wait_for_ci(
    run: Run,
    repository: str,
    sha: str,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> None:
    end = clock() + CI_TIMEOUT
    while (state := _ci_state(run, repository, sha)) != "success":
        if state not in ("missing", "running"):
            raise ReleaseError(
                f"the check {CI_CHECK} of this commit ended with {state!r}. Once it succeeds, "
                "re-run the failed job."
            )
        if clock() >= end:
            raise ReleaseError(
                f"after {CI_TIMEOUT // 60} minutes the check {CI_CHECK} of this commit is still "
                f"{state}. See the CI run of the commit, then re-run the failed job."
            )
        print(f"Waiting for the check {CI_CHECK}: {state}", flush=True)
        sleep(CI_PAUSE)


def _digest(run: Run, reference: str) -> str | None:
    """The digest of a tag in the registry, None if there is no such tag."""
    manifest = _output_if_present(
        run,
        f"{reference}: not found",
        *("docker", "buildx", "imagetools", "inspect", reference),
        *("--format", "{{json .Manifest}}"),
    )
    return None if manifest is None else json.loads(manifest)["digest"]


def _tag(run: Run, image: str, name: str, digest: str) -> None:
    reference = f"{image}:{name}"
    # A single source is copied as it is, so both platforms keep the digest.
    _output(
        run,
        *("docker", "buildx", "imagetools", "create", "-t", reference),
        f"{image}@{digest}",
    )
    if (tagged := _digest(run, reference)) != digest:
        raise ReleaseError(f"{reference} got the digest {tagged}, not {digest}")


def _new_migrations(run: Run, since: str, sha: str) -> list[str]:
    # Only added files: a change of an old migration is not a change of the database.
    return _output(
        run,
        *("git", "diff", "--name-only", "--no-renames", "--diff-filter=A", since, sha),
        *("--", f"{MIGRATIONS}/[0-9]*.py"),
    ).split()


def release_text(version: str, env_line: str, previous: str | None, migrations: list[str]) -> str:
    """The start of the text of a release; GitHub adds the list of changes below."""
    if previous is None:
        database = "This is the first release, so there is no earlier one to go back to."
    elif migrations:
        database = "This version changes the database. To go back, see the runbook."
    else:
        database = "This version does not change the database."
    note = f"{NOTES[version]}\n\n" if version in NOTES else ""
    return f"{note}```\n{env_line}\n```\n\n{database}\n"


def installer(script: str, reference: str) -> str:
    """deploy/install.sh for one release: with the image that it installs."""
    if script.count("\nIMAGE=\n") != 1:
        raise ReleaseError(f"{INSTALLER} must have one empty line IMAGE=")
    return script.replace("\nIMAGE=\n", f"\nIMAGE={reference}\n")


def release(
    env: Mapping[str, str],
    run: Run = _run,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """Release the commit GITHUB_SHA if it changed the version. Returns what was done."""
    sha, repository, image = env["GITHUB_SHA"], env["GITHUB_REPOSITORY"], env["IMAGE"]
    version = _version_at(run, sha)
    if version == _version_at(run, f"{sha}^"):
        return f"The version {version} was not changed by this commit: nothing to release."

    # Everything is checked before the first change.
    previous = _previous_release(run, version, sha)
    migrations = _new_migrations(run, previous, sha) if previous else []
    _wait_for_ci(run, repository, sha, sleep, clock)
    built = f"{image}:sha-{sha[:12]}"
    digest = _digest(run, built)
    if digest is None:
        raise ReleaseError(f"there is no image {built}")
    # By digest, so that the verified image is the one that gets the tag.
    verified = run(
        [
            *("gh", "attestation", "verify", f"oci://{image}@{digest}", "--repo", repository),
            *("--signer-workflow", f"{repository}/.github/workflows/image.yaml"),
            *("--source-digest", sha, "--source-ref", "refs/heads/main"),
        ]
    )
    if verified.returncode != 0:
        raise ReleaseError(f"the attestation of {built} is not accepted: {verified.stderr.strip()}")
    tagged = _digest(run, f"{image}:{version}")
    if tagged not in (None, digest):
        raise ReleaseError(f"{image}:{version} already exists with another digest, {tagged}")
    reference = f"{image}:{version}@{digest}"
    script = installer(_output(run, "git", "show", f"{sha}:{INSTALLER}"), reference)
    tag = f"v{version}"
    published = _output_if_present(
        run,
        "release not found",
        *("gh", "release", "view", tag, "--repo", repository, "--json", "isDraft"),
    )
    if published is not None and json.loads(published)["isDraft"]:
        # gh uploads install.sh to a draft first; a job cut off then leaves the draft behind.
        raise ReleaseError(
            f"there is an unfinished draft of the release {tag}. Delete the draft on the page of "
            "releases, then re-run the failed job."
        )

    if tagged is None:
        _tag(run, image, version, digest)
    # For the one-line trial in README.md; servers use the exact version. A repeated run of an
    # older release does not get here, so it cannot move the tag back.
    if _digest(run, f"{image}:latest") != digest:
        _tag(run, image, "latest", digest)
    if published is not None:
        return f"{version} is already released."
    env_line = f"MFB_IMAGE={reference}"
    text = release_text(version, env_line, previous, migrations)
    since = ["--notes-start-tag", previous] if previous else []
    try:
        with tempfile.TemporaryDirectory() as directory:
            # The name of the file is its name in the release.
            attached = Path(directory, Path(INSTALLER).name)
            attached.write_text(script, encoding="utf-8")
            _output(
                run,
                *("gh", "release", "create", tag, str(attached)),
                *("--repo", repository, "--target", sha),
                *("--title", version, "--notes", text),
                "--generate-notes",
                *since,
            )
    except ReleaseError as error:
        # A run's token cannot get the right to workflows, which GitHub asks for to tag a
        # commit whose workflows are older than those of main.
        raise ReleaseError(
            f"{error}. If GitHub refused with 403 or 404 because a workflow changed on main "
            "since this commit, make the git tag yourself with `git fetch origin && git tag "
            f"{tag} {sha} && git push origin {tag}`, then re-run the failed job."
        ) from error
    return f"Released {version}: {env_line}"


def main() -> int:
    try:
        print(release(os.environ))
    except ReleaseError as error:
        # "::error::" puts the message on the page of the run.
        print(f"::error::{' '.join(str(error).split())}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
