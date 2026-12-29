"""The runbook names only files, scripts, variables and messages that exist (issue #199)."""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.docs

REPO_ROOT = Path(__file__).resolve().parents[3]
APP = REPO_ROOT / "app"
DEPLOY = REPO_ROOT / "deploy"
RUNBOOK = REPO_ROOT / "docs" / "runbook.md"


def _read(path: Path) -> str:
    assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}"
    return path.read_text(encoding="utf-8")


@pytest.fixture
def runbook() -> str:
    return _read(RUNBOOK)


def _sources() -> str:
    """The code of the app and the container files, with split string literals joined."""
    folders = (APP / "domain", APP / "mfb", APP / "persistence", APP / "web")
    paths = [path for folder in folders for path in folder.rglob("*.py")]
    paths += [path for path in DEPLOY.iterdir() if path.is_file()]
    return re.sub(r'"\s*\n\s*f?"', "", "\n".join(_read(path) for path in paths))


def test_files_of_the_repository_that_it_names_exist(runbook: str):
    linked = re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", runbook)
    relative = [RUNBOOK.parent / link for link in linked if "://" not in link]
    downloaded = re.findall(r"raw\.githubusercontent\.com/[^\s]+?/v\$V/([\w./-]+)", runbook)
    assert set(downloaded) == {"deploy/compose.yaml", "deploy/env.example"}
    missing = [path for path in relative + [REPO_ROOT / d for d in downloaded] if not path.exists()]
    assert missing == []


def test_links_to_its_own_sections_exist(runbook: str):
    headings = re.findall(r"^#{2,} (.+)$", runbook, re.MULTILINE)
    anchors = {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in headings}
    used = set(re.findall(r"\]\(#([^)]+)\)", runbook))
    assert used, "the runbook links between its tasks"
    assert used - anchors == set()


def test_scripts_and_commands_that_it_runs_exist(runbook: str):
    assert "/srv/backup.sh" in runbook
    assert "COPY deploy/backup.sh /srv/backup.sh" in _read(DEPLOY / "Dockerfile")
    for command in ("changepassword", "removeparent"):
        assert f"manage.py {command}" in runbook
        assert (APP / f"persistence/management/commands/{command}.py").is_file()
    assert "from mfb.version import version_text" in runbook
    assert "def version_text(" in _read(APP / "mfb/version.py")


def test_variables_that_it_names_exist(runbook: str):
    named = set(re.findall(r"\bMFB_[A-Z_]+\b", runbook))
    assert "MFB_IMAGE" in named
    known = _read(DEPLOY / "env.example") + _read(DEPLOY / "compose.yaml")
    assert {name for name in named if name not in known} == set()


def test_names_in_the_volume_are_those_of_the_app(runbook: str):
    sources = _sources()
    for name in ("before-undo", "before-import-", "before-update-from-", "mfb-work", "snapshots"):
        assert name in runbook
        assert name in sources
    assert "name: ${MFB_VOLUME:-mfb-data}" in _read(DEPLOY / "compose.yaml")


def test_quoted_messages_of_the_log_are_in_the_code(runbook: str):
    """The first column of the table of errors. Messages of Django and SQLite are not ours."""
    theirs = {"Invalid HTTP_HOST header", "database or disk is full", "No space left on device"}
    theirs |= {"address already in use", "Control server error"}
    quoted = re.findall(r"^\| `([^`]+)` \|", runbook, re.MULTILINE)
    assert len(quoted) > 6
    sources = _sources()
    assert [text for text in quoted if text not in theirs and text not in sources] == []


def test_it_never_tells_to_delete_the_volume(runbook: str):
    commands = "\n".join(re.findall(r"```[a-z]*\n(.*?)```", runbook, re.DOTALL))
    forbidden = r"down[^\n]*(?: -v\b|--volumes)|volume (?:rm|prune)|--volumes|system reset"
    found = re.findall(forbidden, commands)
    # Only the last step of moving an old volume, which names the old one.
    assert found == ["volume rm"]
    assert "podman volume rm deploy_mfb-data\n" in commands


def test_readme_links_to_the_runbook():
    assert "(docs/runbook.md)" in _read(REPO_ROOT / "README.md")
