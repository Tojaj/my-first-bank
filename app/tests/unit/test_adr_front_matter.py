"""Tests for the ADR front matter check in tools/adr_front_matter.py (stdlib only)."""

import importlib
import sys
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[3] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

adr_front_matter = importlib.import_module("adr_front_matter")

REAL_ADR_DIR = Path(__file__).resolve().parents[3] / "docs" / "adr"
BODY = "# Use X for Y\n\n## Considered Options\n\n## Consequences\n"
VALID = "---\nstatus: accepted\ndate: 2026-12-21\n---\n" + BODY


def _errors(tmp_path, text, *, other_adrs=()):
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    for name in other_adrs:
        (adr_dir / name).write_text(BODY, encoding="utf-8")
    path = adr_dir / "0001-use-x-for-y.md"
    path.write_text(text, encoding="utf-8")
    return adr_front_matter.check_adr(path, adr_dir)


def test_valid_front_matter_has_no_errors(tmp_path):
    assert _errors(tmp_path, VALID) == []


def test_missing_block_is_reported(tmp_path):
    assert _errors(tmp_path, BODY) != []


def test_front_matter_must_be_first_thing_in_file(tmp_path):
    assert _errors(tmp_path, "# Title\n" + VALID) != []


def test_unclosed_block_is_reported(tmp_path):
    assert _errors(tmp_path, "---\nstatus: accepted\ndate: 2026-12-21\n" + BODY) != []


def test_missing_status_is_reported(tmp_path):
    errors = _errors(tmp_path, "---\ndate: 2026-12-21\n---\n" + BODY)
    assert any("status" in error for error in errors)


def test_missing_date_is_reported(tmp_path):
    errors = _errors(tmp_path, "---\nstatus: accepted\n---\n" + BODY)
    assert any("date" in error for error in errors)


@pytest.mark.parametrize("status", ["proposed", "accepted", "rejected", "deprecated"])
def test_plain_statuses_pass(tmp_path, status):
    text = f"---\nstatus: {status}\ndate: 2026-12-21\n---\n" + BODY
    assert _errors(tmp_path, text) == []


def test_unknown_status_is_reported(tmp_path):
    text = "---\nstatus: maybe\ndate: 2026-12-21\n---\n" + BODY
    assert _errors(tmp_path, text) != []


def test_impossible_calendar_date_is_reported(tmp_path):
    text = "---\nstatus: accepted\ndate: 2026-02-30\n---\n" + BODY
    assert _errors(tmp_path, text) != []


@pytest.mark.parametrize("value", ["21.12.2026", "20261221", "2026-12-1"])
def test_date_must_be_iso_yyyy_mm_dd(tmp_path, value):
    text = f"---\nstatus: accepted\ndate: {value}\n---\n" + BODY
    assert _errors(tmp_path, text) != []


def test_superseded_by_existing_adr_passes(tmp_path):
    text = "---\nstatus: superseded by ADR-0002\ndate: 2026-12-21\n---\n" + BODY
    assert _errors(tmp_path, text, other_adrs=("0002-newer.md",)) == []


def test_superseded_by_missing_adr_is_reported(tmp_path):
    text = "---\nstatus: superseded by ADR-9999\ndate: 2026-12-21\n---\n" + BODY
    assert _errors(tmp_path, text, other_adrs=("0002-newer.md",)) != []


@pytest.mark.docs
def test_every_real_adr_has_valid_front_matter():
    paths = sorted(REAL_ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md"))
    assert paths, "expected ADRs in docs/adr/"
    for path in paths:
        assert adr_front_matter.check_adr(path, REAL_ADR_DIR) == [], path.name
