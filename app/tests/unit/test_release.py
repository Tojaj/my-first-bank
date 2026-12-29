"""Tests for tools/release.py, which makes a release when the version changes (issue #196).

Git is real, in a repository made for the test; GitHub and the registry are faked.
"""

import importlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

release = importlib.import_module("release")

REPO = "Tojaj/my-first-bank"
IMAGE = "ghcr.io/tojaj/my-first-bank"
DIGEST = "sha256:" + "a" * 64
OTHER_DIGEST = "sha256:" + "b" * 64


def test_version_in_pyproject_has_the_form_of_a_release():
    project = tomllib.loads((REPO_ROOT / "app" / "pyproject.toml").read_text(encoding="utf-8"))
    release.parse_version(project["project"]["version"])


@pytest.mark.parametrize("bad", ["v1.0.0", "1.0", "01.0.0", "1.0.0-rc1", "1.0.0\n", ""])
def test_refused_forms_of_a_version(bad: str):
    with pytest.raises(release.ReleaseError, match=r"X\.Y\.Z"):
        release.parse_version(bad)


def completed(args: list[str], stdout: str = "", stderr: str = "", code: int = 0):
    return subprocess.CompletedProcess(args, code, stdout, stderr)


def check_run(status: str, conclusion: str | None, slug: str = "github-actions", number: int = 1):
    return {
        "id": number,
        "name": "CI",
        "status": status,
        "conclusion": conclusion,
        "app": {"slug": slug},
    }


GREEN = [check_run("completed", "success")]


class Repository:
    """A git repository with one commit per merge, and fakes for `gh` and `docker`."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.git("init", "-q", "-b", "main")
        self.tags: dict[str, str] = {f"{IMAGE}:1": DIGEST}  # image tag -> digest
        self.releases: dict[str, str] = {}  # git tag -> text
        self.checks: list[list[dict]] = [GREEN]  # one answer per question, the last repeats
        self.attested = True
        self.calls: list[list[str]] = []
        self.slept = 0.0
        self.commits = 0
        self.fail: str = ""
        self.drafts: set[str] = set()
        self.attached: dict[str, str] = {}  # name of a file in a release -> its text
        (path / "deploy").mkdir()
        (path / "deploy/install.sh").write_text("#!/bin/sh\nIMAGE=\nmain\n", encoding="utf-8")

    def git(self, *args: str) -> str:
        return subprocess.run(  # noqa: S603
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args],  # noqa: S607
            cwd=self.path,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def commit(self, version: str, *files: str) -> str:
        self.commits += 1
        for name in files:
            (self.path / name).parent.mkdir(parents=True, exist_ok=True)
            # New content each time, so that a file written again is a changed file.
            (self.path / name).write_text(f"# {name} {self.commits}\n", encoding="utf-8")
        (self.path / "app").mkdir(exist_ok=True)
        (self.path / "app/pyproject.toml").write_text(
            f'[project]\nname = "x"\nversion = "{version}"\n', encoding="utf-8"
        )
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", version)
        sha = self.git("rev-parse", "HEAD")
        self.tags[f"{IMAGE}:sha-{sha[:12]}"] = DIGEST
        return sha

    def released(self, version: str) -> None:
        """The commit at HEAD was released before."""
        self.git("tag", f"v{version}")
        self.releases[f"v{version}"] = "text"

    def run(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        if args[0] == "git":
            return subprocess.run(  # noqa: S603
                args, cwd=self.path, capture_output=True, text=True, check=False
            )
        self.calls.append(args)
        line = " ".join(args)
        if self.fail and self.fail in line:
            return completed(args, stderr="HTTP 500: server error", code=1)
        if args[:2] == ["gh", "api"]:
            answer = self.checks.pop(0) if len(self.checks) > 1 else self.checks[0]
            return completed(args, json.dumps({"check_runs": answer}))
        if args[:3] == ["gh", "attestation", "verify"]:
            return completed(args, code=0 if self.attested else 1, stderr="no attestations")
        if args[:3] == ["gh", "release", "view"]:
            if args[3] in self.releases:
                return completed(args, json.dumps({"isDraft": args[3] in self.drafts}))
            return completed(args, stderr="release not found", code=1)
        if args[:3] == ["gh", "release", "create"]:
            self.releases[args[3]] = args[args.index("--notes") + 1]
            self.attached[Path(args[4]).name] = Path(args[4]).read_text(encoding="utf-8")
            self.git("tag", "-f", args[3], args[args.index("--target") + 1])
            return completed(args)
        if args[:4] == ["docker", "buildx", "imagetools", "inspect"]:
            if args[4] not in self.tags:
                return completed(args, stderr=f"ERROR: {args[4]}: not found", code=1)
            return completed(args, json.dumps({"digest": self.tags[args[4]]}))
        if args[:4] == ["docker", "buildx", "imagetools", "create"]:
            self.tags[args[5]] = args[6].split("@")[1]
            return completed(args)
        raise AssertionError(f"unexpected command: {line}")

    def sleep(self, seconds: float) -> None:
        self.slept += seconds

    def release(self, sha: str) -> str:
        env = {"GITHUB_SHA": sha, "GITHUB_REPOSITORY": REPO, "IMAGE": IMAGE}
        return release.release(env, run=self.run, sleep=self.sleep, clock=lambda: self.slept)

    def changes(self) -> list[list[str]]:
        """The commands that changed something outside the job."""
        return [c for c in self.calls if "create" in c]


@pytest.fixture
def repo(tmp_path: Path) -> Repository:
    return Repository(tmp_path)


def test_unchanged_version_does_nothing(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.1.0", "other.txt")
    assert "not changed" in repo.release(sha)
    assert repo.calls == []


def test_first_release(repo: Repository):
    repo.commit("0.1.0", "app/persistence/migrations/0001_first.py")
    sha = repo.commit("0.9.0")
    repo.release(sha)

    assert repo.tags[f"{IMAGE}:0.9.0"] == DIGEST
    text = repo.releases["v0.9.0"]
    assert text.startswith(f"```\nMFB_IMAGE={IMAGE}:0.9.0@{DIGEST}\n```\n")
    assert "This is the first release" in text
    assert "changes the database" not in text
    (create,) = [c for c in repo.calls if c[:3] == ["gh", "release", "create"]]
    assert create[create.index("--target") + 1] == sha
    assert create[create.index("--title") + 1] == "0.9.0"
    assert "--generate-notes" in create
    assert "--notes-start-tag" not in create


def test_note_of_a_version_is_at_the_top_of_its_release_only(
    repo: Repository, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(release, "NOTES", {"0.9.0": "**Read this first.**"})
    repo.commit("0.1.0")
    repo.release(repo.commit("0.9.0"))
    repo.release(repo.commit("0.9.1"))
    env_line = "```\nMFB_IMAGE="
    assert repo.releases["v0.9.0"].startswith(f"**Read this first.**\n\n{env_line}")
    assert repo.releases["v0.9.1"].startswith(env_line)


def test_release_has_the_installer_of_its_image(repo: Repository):
    repo.commit("0.1.0")
    repo.release(repo.commit("0.9.0"))
    assert repo.attached == {
        "install.sh": f"#!/bin/sh\nIMAGE={IMAGE}:0.9.0@{DIGEST}\nmain\n",
    }


def test_installer_without_a_place_for_the_image_stops_the_release(repo: Repository):
    repo.commit("0.1.0")
    (repo.path / "deploy/install.sh").write_text("#!/bin/sh\nmain\n", encoding="utf-8")
    sha = repo.commit("0.9.0")
    with pytest.raises(release.ReleaseError, match=r"install\.sh"):
        repo.release(sha)
    assert repo.changes() == []


def test_release_after_release_without_a_database_change(repo: Repository):
    repo.commit("1.0.0", "app/persistence/migrations/0001_first.py")
    repo.released("1.0.0")
    # A new comment in an old migration and a new helper module change no database.
    sha = repo.commit(
        "1.0.1",
        "app/persistence/migrations/0001_first.py",
        "app/persistence/migrations/helpers.py",
    )
    repo.release(sha)

    text = repo.releases["v1.0.1"]
    assert "This version does not change the database." in text
    (create,) = [c for c in repo.calls if c[:3] == ["gh", "release", "create"]]
    assert create[create.index("--notes-start-tag") + 1] == "v1.0.0"


def test_release_with_a_new_migration_since_the_last_release(repo: Repository):
    repo.commit("1.0.0")
    repo.released("1.0.0")
    repo.commit("1.0.0", "app/persistence/migrations/0002_second.py")
    sha = repo.commit("1.1.0")
    repo.release(sha)

    assert (
        "This version changes the database. To go back, see the runbook."
        in (repo.releases["v1.1.0"])
    )


@pytest.mark.parametrize("version", ["v1.0.0", "1.0", "01.0.0", "1.0.0-rc1"])
def test_release_of_a_badly_formed_version_is_refused(repo: Repository, version: str):
    repo.commit("0.1.0")
    sha = repo.commit(version)
    with pytest.raises(release.ReleaseError, match=r"X\.Y\.Z"):
        repo.release(sha)
    assert repo.calls == []


def test_version_released_from_another_commit_is_refused(repo: Repository):
    repo.commit("1.0.0")
    repo.released("1.0.0")
    repo.commit("0.9.9")
    sha = repo.commit("1.0.0")
    with pytest.raises(release.ReleaseError, match="another commit"):
        repo.release(sha)
    assert repo.calls == []


def test_version_lower_than_the_last_release_is_refused(repo: Repository):
    repo.commit("1.2.0")
    repo.released("1.2.0")
    repo.commit("1.10.0")
    repo.released("1.10.0")
    sha = repo.commit("1.9.0")
    with pytest.raises(release.ReleaseError, match=r"1\.10\.0"):
        repo.release(sha)
    assert repo.calls == []


def test_ci_is_waited_for(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.checks = [[], [check_run("queued", None)], [check_run("in_progress", None)], GREEN]
    repo.release(sha)
    assert "v0.9.0" in repo.releases
    assert repo.slept > 0
    (api, *_) = repo.calls
    assert f"repos/{REPO}/commits/{sha}/check-runs?check_name=CI" in api[2]


def test_only_the_latest_ci_run_of_github_actions_counts(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.checks = [
        [
            check_run("completed", "failure", number=1),
            check_run("completed", "success", number=2),
            check_run("completed", "failure", slug="someone-else", number=3),
        ]
    ]
    repo.release(sha)
    assert "v0.9.0" in repo.releases


@pytest.mark.parametrize(
    ("checks", "message"),
    [
        ([check_run("completed", "failure")], "failure"),
        ([check_run("completed", "cancelled")], "cancelled"),
        ([], "after 30 minutes.*missing"),
        ([check_run("in_progress", None)], "after 30 minutes.*running"),
    ],
)
def test_no_release_without_a_successful_ci(repo: Repository, checks: list, message: str):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.checks = [checks]
    with pytest.raises(release.ReleaseError, match=message):
        repo.release(sha)
    assert repo.changes() == []
    assert repo.slept <= 30 * 60


def test_image_is_verified_by_its_digest_before_anything_changes(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.release(sha)

    (verify,) = [c for c in repo.calls if c[:3] == ["gh", "attestation", "verify"]]
    assert verify[3] == f"oci://{IMAGE}@{DIGEST}"
    assert verify[verify.index("--repo") + 1] == REPO
    assert verify[verify.index("--signer-workflow") + 1] == f"{REPO}/.github/workflows/image.yaml"
    assert verify[verify.index("--source-digest") + 1] == sha
    assert verify[verify.index("--source-ref") + 1] == "refs/heads/main"
    assert repo.calls.index(verify) < repo.calls.index(repo.changes()[0])


def test_unverified_image_is_not_released(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.attested = False
    with pytest.raises(release.ReleaseError, match="attestation"):
        repo.release(sha)
    assert repo.changes() == []


def test_commit_without_an_image_is_not_released(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    del repo.tags[f"{IMAGE}:sha-{sha[:12]}"]
    with pytest.raises(release.ReleaseError, match=f"sha-{sha[:12]}"):
        repo.release(sha)
    assert repo.changes() == []


def test_run_that_broke_off_after_the_image_tag_is_finished(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.fail = "release create"
    with pytest.raises(release.ReleaseError, match="HTTP 500"):
        repo.release(sha)
    repo.fail = ""
    repo.calls.clear()

    repo.release(sha)

    assert "v0.9.0" in repo.releases
    assert [c[:3] for c in repo.changes()] == [["gh", "release", "create"]]


def test_draft_left_by_a_broken_run_is_not_taken_for_a_release(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.releases["v0.9.0"] = "text"
    repo.drafts.add("v0.9.0")
    with pytest.raises(release.ReleaseError, match="draft"):
        repo.release(sha)
    assert repo.changes() == []


def test_release_moves_latest_to_its_image(repo: Repository):
    repo.commit("1.0.0")
    repo.released("1.0.0")
    repo.tags[f"{IMAGE}:latest"] = OTHER_DIGEST
    sha = repo.commit("1.1.0")
    repo.release(sha)
    assert repo.tags[f"{IMAGE}:latest"] == DIGEST


def test_run_that_broke_off_before_latest_is_finished(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.fail = f"create -t {IMAGE}:latest"
    with pytest.raises(release.ReleaseError, match="HTTP 500"):
        repo.release(sha)
    assert "v0.9.0" not in repo.releases
    repo.fail = ""

    repo.release(sha)

    assert repo.tags[f"{IMAGE}:latest"] == DIGEST
    assert "v0.9.0" in repo.releases


def test_repeated_run_of_an_older_release_leaves_latest_alone(repo: Repository):
    repo.commit("1.0.0")
    old = repo.commit("1.1.0")
    repo.released("1.1.0")
    repo.commit("1.2.0")
    repo.released("1.2.0")
    repo.tags[f"{IMAGE}:latest"] = OTHER_DIGEST
    with pytest.raises(release.ReleaseError, match=r"1\.2\.0"):
        repo.release(old)
    assert repo.tags[f"{IMAGE}:latest"] == OTHER_DIGEST


def test_run_of_a_finished_release_changes_nothing(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.release(sha)
    repo.calls.clear()
    repo.release(sha)
    assert repo.changes() == []


def test_git_tag_made_by_hand_is_released(repo: Repository):
    repo.commit("1.0.0")
    repo.released("1.0.0")
    sha = repo.commit("1.1.0", "app/persistence/migrations/0002_second.py")
    repo.git("tag", "v1.1.0")

    repo.release(sha)

    assert "This version changes the database." in repo.releases["v1.1.0"]
    (create,) = [c for c in repo.calls if c[:3] == ["gh", "release", "create"]]
    assert create[create.index("--notes-start-tag") + 1] == "v1.0.0"


def test_refused_release_says_how_to_make_the_git_tag_by_hand(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.fail = "release create"
    by_hand = f"git fetch origin && git tag v0.9.0 {sha} && git push origin v0.9.0"
    with pytest.raises(release.ReleaseError, match=re.escape(by_hand)):
        repo.release(sha)


def test_main_fails_the_job_with_the_reason_in_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    def refuse(env: object) -> str:
        raise release.ReleaseError("first line\nsecond line")

    monkeypatch.setattr(release, "release", refuse)
    assert release.main() == 1
    assert capsys.readouterr().out == "::error::first line second line\n"


def test_image_tag_with_another_digest_stops_the_release(repo: Repository):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.tags[f"{IMAGE}:0.9.0"] = OTHER_DIGEST
    with pytest.raises(release.ReleaseError, match=OTHER_DIGEST):
        repo.release(sha)
    assert repo.changes() == []


@pytest.mark.parametrize(
    "command", ["imagetools inspect ghcr.io/tojaj/my-first-bank:0.9.0", "release view"]
)
def test_error_is_not_taken_for_an_absent_tag_or_release(repo: Repository, command: str):
    repo.commit("0.1.0")
    sha = repo.commit("0.9.0")
    repo.fail = command
    with pytest.raises(release.ReleaseError, match="HTTP 500"):
        repo.release(sha)
    assert not [c for c in repo.changes() if command.split()[-1] in c]
    assert "v0.9.0" not in repo.releases


def test_workflow_calls_the_script_after_publish():
    workflow = (REPO_ROOT / ".github" / "workflows" / "image.yaml").read_text(encoding="utf-8")
    job = workflow.split("\n  release:\n")[1]
    assert re.search(r"^    needs: publish$", job, re.MULTILINE)
    assert re.search(r"^\s+fetch-depth: 0$", job, re.MULTILINE)
    assert re.search(r"^\s+run: python3 tools/release\.py$", job, re.MULTILINE)
    assert "GH_TOKEN: ${{ github.token }}" in job
    permissions = re.search(r"^    permissions:\n((?:      .*\n)+)", job, re.MULTILINE)
    assert permissions
    assert set(permissions[1].split("\n")[:-1]) == {
        "      contents: write",
        "      packages: write",
        "      checks: read",
        "      attestations: read",
    }
