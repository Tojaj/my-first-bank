"""Tests for tools/new_adr.py (stdlib-only helper behind `make new-adr`)."""

import importlib
import sys
from datetime import date
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[3] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

new_adr = importlib.import_module("new_adr")


def _adr_dir(tmp_path: Path, *names: str) -> Path:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    for name in names:
        (adr_dir / name).write_text("# old\n", encoding="utf-8")
    return adr_dir


def test_next_number_follows_highest_existing_adr(tmp_path):
    adr_dir = _adr_dir(tmp_path, "0001-a.md", "0005-b.md")
    path = new_adr.create_adr("Use X for Y!", adr_dir)
    assert path.name == "0006-use-x-for-y.md"


def test_empty_directory_starts_at_0001(tmp_path):
    adr_dir = _adr_dir(tmp_path)
    path = new_adr.create_adr("Use X for Y", adr_dir)
    assert path.name == "0001-use-x-for-y.md"


def test_slug_drops_punctuation_and_folds_accents(tmp_path):
    assert new_adr.slugify("Use X for Y!") == "use-x-for-y"
    assert new_adr.slugify("Použít X pro Y") == "pouzit-x-pro-y"
    assert new_adr.slugify("  --Mixed__Case 42 -- ") == "mixed-case-42"


def test_file_has_front_matter_then_title_and_adr_sections(tmp_path):
    adr_dir = _adr_dir(tmp_path)
    path = new_adr.create_adr("Use X for Y", adr_dir)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert text.splitlines()[4] == "# Use X for Y"
    assert "## Considered Options" in text
    assert "## Consequences" in text


def test_new_adr_front_matter_is_accepted_and_dated_today(tmp_path):
    adr_dir = _adr_dir(tmp_path)
    path = new_adr.create_adr("Use X for Y", adr_dir)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[:4] == [
        "---",
        "status: accepted",
        f"date: {date.today().isoformat()}",
        "---",
    ]


def test_new_adr_has_optional_references_section_after_consequences(tmp_path):
    adr_dir = _adr_dir(tmp_path)
    text = new_adr.create_adr("Use X for Y", adr_dir).read_text(encoding="utf-8")
    assert "## References" in text
    assert text.index("## Consequences") < text.index("## References")
    references_comment = text[text.index("## References") :]
    assert "delete" in references_comment


def test_title_whitespace_is_collapsed_in_heading(tmp_path):
    adr_dir = _adr_dir(tmp_path)
    path = new_adr.create_adr("  Use   X\tfor Y  ", adr_dir)
    assert path.read_text(encoding="utf-8").splitlines()[4] == "# Use X for Y"


def test_existing_file_is_never_overwritten(tmp_path):
    adr_dir = _adr_dir(tmp_path, "0001-use-x-for-y.md")
    with pytest.raises(FileExistsError):
        new_adr.create_adr("Use X for Y", adr_dir, number=1)
    assert (adr_dir / "0001-use-x-for-y.md").read_text(encoding="utf-8") == "# old\n"


def test_title_without_letters_or_digits_is_rejected(tmp_path):
    adr_dir = _adr_dir(tmp_path)
    with pytest.raises(ValueError, match="TITLE"):
        new_adr.create_adr("   ", adr_dir)
    with pytest.raises(ValueError, match="TITLE"):
        new_adr.create_adr("!!!", adr_dir)
    assert list(adr_dir.iterdir()) == []


def test_main_without_title_exits_2_with_usage(capsys):
    assert new_adr.main([""]) == 2
    err = capsys.readouterr().err
    assert "usage: make new-adr" in err
