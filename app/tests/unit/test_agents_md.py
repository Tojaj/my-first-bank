"""AGENTS.md must stay short and truthful (docs/engineering-environment.md section 6)."""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.docs

REPO_ROOT = Path(__file__).resolve().parents[3]
AGENTS = REPO_ROOT / "AGENTS.md"
APP_AGENTS = REPO_ROOT / "app" / "AGENTS.md"
CLAUDE = REPO_ROOT / "CLAUDE.md"
MAKEFILE = REPO_ROOT / "Makefile"


def _read(path: Path) -> str:
    assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}: create it as the issue requires"
    return path.read_text(encoding="utf-8")


def _line_count(path: Path) -> int:
    return len(_read(path).splitlines())


def test_agents_md_is_at_most_80_lines():
    assert _line_count(AGENTS) <= 80, (
        "AGENTS.md is over 80 lines: move detail to a nested file or skill"
    )


def test_app_agents_md_is_at_most_40_lines():
    assert _line_count(APP_AGENTS) <= 40, "app/AGENTS.md is over 40 lines: trim it"


def test_agents_md_states_the_assisted_by_rule():
    assert "Assisted-by:" in _read(AGENTS), "AGENTS.md must contain the Assisted-by rule"


def test_agents_md_loads_local_overrides():
    assert "AGENTS.local.md" in _read(AGENTS), "AGENTS.md must tell agents to load AGENTS.local.md"


def test_every_make_target_named_in_agents_md_exists():
    makefile_targets = set(re.findall(r"^([a-z][a-z-]*):", _read(MAKEFILE), flags=re.MULTILINE))
    named = set(re.findall(r"\bmake ([a-z][a-z-]*)", _read(AGENTS)))
    assert named, "AGENTS.md names no make targets"
    missing = named - makefile_targets
    assert not missing, f"AGENTS.md names make targets missing from the Makefile: {sorted(missing)}"


def test_every_tools_path_named_in_agents_md_exists():
    for rel in set(re.findall(r"\btools/[\w./-]+\w", _read(AGENTS))):
        assert (REPO_ROOT / rel).exists(), f"AGENTS.md names {rel}, which does not exist"


def test_claude_md_points_to_agents_md():
    text = _read(CLAUDE)
    assert "AGENTS.md" in text, "CLAUDE.md must point to AGENTS.md"
    assert len(text.splitlines()) <= 3, "CLAUDE.md must stay a one-line bridge"
