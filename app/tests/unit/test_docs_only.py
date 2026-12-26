"""Lighter CI for a pull request that changes only documentation (issue #123).

Git is real, in a repository made for the test. The workflow is read as text, no YAML parser.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "tools" / "docs_only.sh"
CI = REPO_ROOT / ".github" / "workflows" / "ci.yaml"
SKIPPED_FOR_DOCS = ("type-check", "browser", "spec", "container-smoke")
ALWAYS = ("lint", "tests", "dependency-review", "commit-messages", "pr-title")


def _run(cwd: Path, *argv: str) -> str:
    program = shutil.which(argv[0])
    assert program, f"install {argv[0]}"
    result = subprocess.run(  # noqa: S603 - fixed argv, only test-supplied values
        [program, *argv[1:]], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _commit(repo: Path) -> str:
    _run(repo, "git", "add", "--all")
    identity = ("-c", "user.name=T", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false")
    _run(repo, "git", *identity, "commit", "--quiet", "--allow-empty", "--message=x")
    return _run(repo, "git", "rev-parse", "HEAD")


def _write(repo: Path, *names: str, text: str = "first") -> None:
    for name in names:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{text}\n", encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _run(tmp_path, "git", "init", "--quiet", "--initial-branch=main")
    _write(tmp_path, "README.md", "app/code.py", "web-spec/rules.md")
    return tmp_path


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        (["README.md"], "true"),
        (["docs/new.md", "app/AGENTS.md", ".agents/skills/x/SKILL.md"], "true"),
        (["web-spec/rules.md"], "false"),
        (["app/code.py"], "false"),
        (["README.md", "app/code.py"], "false"),
        (["README.md", "web-spec/rules.md"], "false"),
        (["docs/picture.png"], "false"),
        (["docs/md"], "false"),
        ([], "false"),
    ],
)
def test_only_markdown_outside_the_spec_is_documentation(
    repo: Path, changed: list[str], expected: str
):
    base = _commit(repo)
    _write(repo, *changed, text="changed")
    assert _run(repo, str(SCRIPT), base, _commit(repo)) == expected


def test_code_renamed_to_markdown_is_not_documentation(repo: Path):
    base = _commit(repo)
    (repo / "app/code.py").rename(repo / "code.md")
    assert _run(repo, str(SCRIPT), base, _commit(repo)) == "false"


def test_changes_of_main_since_the_branch_do_not_count(repo: Path):
    _commit(repo)
    _run(repo, "git", "checkout", "--quiet", "-b", "docs")
    _write(repo, "docs/new.md")
    head = _commit(repo)
    _run(repo, "git", "checkout", "--quiet", "main")
    _write(repo, "app/other.py")
    assert _run(repo, str(SCRIPT), _commit(repo), head) == "true"


def test_unknown_commit_fails_instead_of_giving_an_answer(repo: Path):
    head = _commit(repo)
    with pytest.raises(subprocess.CalledProcessError) as error:
        _run(repo, str(SCRIPT), "0" * 40, head)
    assert error.value.stdout == ""


def _job(name: str) -> str:
    match = re.search(
        rf"^  {re.escape(name)}:\n(.*?)(?=^  \S|\Z)", CI.read_text(encoding="utf-8"), re.M | re.S
    )
    assert match, f"ci.yaml has no {name!r} job"
    return match.group(1)


@pytest.mark.parametrize("name", SKIPPED_FOR_DOCS)
def test_job_is_skipped_for_documentation_only(name: str):
    job = _job(name)
    assert "    needs: changes\n" in job
    assert "    if: needs.changes.outputs.docs_only != 'true'\n" in job


@pytest.mark.parametrize("name", ALWAYS)
def test_job_runs_for_documentation_too(name: str):
    assert not re.search(r"^    if: .*docs_only", _job(name), re.M)


def test_tests_job_runs_the_tests_of_documentation_or_all():
    job = _job("tests")
    assert re.search(r"if: needs\.changes\.outputs\.docs_only != 'true'\n\s+run: make test\n", job)
    assert re.search(
        r"if: needs\.changes\.outputs\.docs_only == 'true'\n\s+run: make docs-test\n", job
    )


def test_push_to_main_never_counts_as_documentation():
    job = _job("changes")
    assert not re.search(r"^    if:", job, re.M), "a skipped job would skip the others"
    assert "if: github.event_name == 'pull_request'\n" in job


def _aggregate(**results: str) -> int:
    """Exit code of the script of the job `CI` for the given results of the other jobs."""
    job = _job("ci")
    names = re.findall(r"^      ([A-Z_]+): \$\{\{ needs\.", job, re.M)
    script = re.search(r"^        run: \|\n((?:          .*\n?)+)", job, re.M)
    assert script
    assert set(results) <= set(names)
    bash = shutil.which("bash")
    assert bash
    return subprocess.run(  # noqa: S603 - the script of our own workflow
        [bash, "-e", "-c", script.group(1)],
        env=dict.fromkeys(names, "success") | results,
        capture_output=True,
        check=False,
    ).returncode


def test_ci_needs_every_other_job():
    jobs = re.findall(r"^  ([a-z-]+):\n    name:", CI.read_text(encoding="utf-8"), re.M)
    needs = re.search(r"^    needs: \[(.*)\]$", _job("ci"), re.M)
    assert needs
    assert set(needs.group(1).split(", ")) == set(jobs) - {"ci"}


def test_ci_passes_when_jobs_are_skipped():
    assert _aggregate() == 0
    assert (
        _aggregate(
            TYPE_CHECK="skipped", BROWSER="skipped", SPEC="skipped", CONTAINER_SMOKE="skipped"
        )
        == 0
    )


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_ci_fails_unless_changes_succeeded(result: str):
    assert _aggregate(CHANGES=result) != 0


def test_ci_fails_when_the_tests_fail():
    assert _aggregate(TESTS="failure") != 0
