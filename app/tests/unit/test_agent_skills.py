"""Agent skills under .agents/skills must exist, be plain Markdown and name real make targets.

See docs/engineering-environment.md section 5 and ADR 0005.
"""

import os
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.docs

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILLS_DIR = REPO_ROOT / ".agents" / "skills"
CLAUDE_SKILLS_LINK = REPO_ROOT / ".claude" / "skills"
AGENTS = REPO_ROOT / "AGENTS.md"
MAKEFILE = REPO_ROOT / "Makefile"
REQUIRED_SKILLS = ("tdd-slice", "open-pr", "add-ui-string", "release")


def _skill_path(name: str) -> Path:
    return SKILLS_DIR / name / "SKILL.md"


def _front_matter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    assert lines[:1] == ["---"], "SKILL.md must start with YAML front matter"
    assert "---" in lines[1:], "SKILL.md front matter is not closed with ---"
    end = lines.index("---", 1)
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def test_required_skills_exist():
    for name in REQUIRED_SKILLS:
        assert _skill_path(name).is_file(), f"missing .agents/skills/{name}/SKILL.md"


def test_skill_front_matter_has_name_equal_to_directory_and_description():
    for name in REQUIRED_SKILLS:
        fields = _front_matter(_skill_path(name).read_text(encoding="utf-8"))
        assert fields.get("name") == name, f"{name}: front matter name must equal its directory"
        assert fields.get("description"), f"{name}: front matter needs a description"


def test_skills_are_numbered_procedures():
    for name in REQUIRED_SKILLS:
        text = _skill_path(name).read_text(encoding="utf-8")
        assert re.search(r"^1\. ", text, flags=re.MULTILINE), f"{name}: needs a numbered procedure"


def test_skills_point_to_contributing_for_rules():
    for name in REQUIRED_SKILLS:
        text = _skill_path(name).read_text(encoding="utf-8")
        assert "CONTRIBUTING.md" in text, f"{name}: must point to CONTRIBUTING.md"


def test_tdd_slice_asks_for_red_evidence_and_open_pr_asks_for_closes_and_trailer():
    tdd = _skill_path("tdd-slice").read_text(encoding="utf-8").lower()
    for word in ("red", "green", "refactor"):
        assert word in tdd, f"tdd-slice must describe the {word} step"
    assert "evidence" in tdd, "tdd-slice must require red-test evidence for the PR"

    pr = _skill_path("open-pr").read_text(encoding="utf-8")
    assert "Closes #" in pr, "open-pr must require Closes #n"
    assert "Assisted-by:" in pr, "open-pr must require the Assisted-by trailer"
    assert "pull_request_template.md" in pr, "open-pr must use the PR template"


def test_claude_skills_is_relative_symlink_to_agents_skills():
    assert CLAUDE_SKILLS_LINK.is_symlink(), ".claude/skills must be a symlink"
    assert os.readlink(CLAUDE_SKILLS_LINK) == "../.agents/skills"
    assert CLAUDE_SKILLS_LINK.resolve() == SKILLS_DIR.resolve()
    assert _skill_path("tdd-slice").is_file(), "the symlink must resolve to the skills"


def test_every_make_target_named_in_a_skill_exists():
    makefile_targets = set(
        re.findall(r"^([a-z][a-z-]*):", MAKEFILE.read_text(encoding="utf-8"), re.M)
    )
    for name in REQUIRED_SKILLS:
        text = _skill_path(name).read_text(encoding="utf-8")
        named = set(re.findall(r"`make ([a-z][a-z-]*)", text))
        assert named, f"{name}: names no make target"
        missing = named - makefile_targets
        assert not missing, (
            f"{name} names make targets missing from the Makefile: {sorted(missing)}"
        )


def test_agents_md_points_to_the_skills():
    text = AGENTS.read_text(encoding="utf-8")
    assert ".agents/skills" in text, "AGENTS.md must point to .agents/skills"
    for name in REQUIRED_SKILLS:
        assert name in text, f"AGENTS.md must name the {name} skill"
