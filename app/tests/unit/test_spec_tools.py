"""Tests for tools/spec_rule.py and tools/rule_coverage.py (stdlib-only helper scripts)."""

import importlib
import sys
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[3] / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

spec_rule = importlib.import_module("spec_rule")
rule_coverage = importlib.import_module("rule_coverage")

FIXTURE_SPEC = """\
# Part II — Normative rules

## Overview

### DAT-017 — Single write path

The gateway is the only writer.

Second paragraph of the rule.

### TIM-010 — Clock guard

Clock set back is refused.

### TIM-011 to TIM-016 — Removed

Removed (no identifier reuse).

### SPR-012 and SPR-013 — Removed

Removed as well.

## Locations

1. **LOC-001 (Specification language):** The normative language is English.
   Continuation of the rule.
2. **LOC-002 (Product name):** The name is fixed.

### 3.1 Profile

Not a rule.
"""


def _write_spec(tmp_path: Path, text: str = FIXTURE_SPEC) -> Path:
    path = tmp_path / "spec.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_heading_rule_is_found_with_its_text():
    rules = spec_rule.parse_rules(FIXTURE_SPEC)
    rule = spec_rule.find_rule(rules, "DAT-017")
    assert rule is not None
    assert rule.title == "Single write path"
    assert rule.lines[0] == "### DAT-017 — Single write path"
    assert "Second paragraph of the rule." in rule.lines


def test_bold_list_rule_is_found_with_continuation_lines():
    rules = spec_rule.parse_rules(FIXTURE_SPEC)
    rule = spec_rule.find_rule(rules, "LOC-001")
    assert rule is not None
    assert rule.title == "Specification language"
    assert rule.lines[-1] == "   Continuation of the rule."


def test_rule_text_stops_at_next_heading():
    rules = spec_rule.parse_rules(FIXTURE_SPEC)
    rule = spec_rule.find_rule(rules, "DAT-017")
    assert rule is not None
    assert not any("Clock set back" in line for line in rule.lines)
    assert not any("Not a rule." in line for line in rule.lines)


def test_bold_rule_text_stops_at_next_bold_rule():
    rules = spec_rule.parse_rules(FIXTURE_SPEC)
    rule = spec_rule.find_rule(rules, "LOC-001")
    assert rule is not None
    assert not any("LOC-002" in line for line in rule.lines)


def test_range_and_pair_headings_are_listed_as_removed():
    rules = spec_rule.parse_rules(FIXTURE_SPEC)
    removed = {rule.id for rule in rules if rule.title.lower().startswith("removed")}
    assert {"TIM-011", "SPR-012"} <= removed


def test_range_heading_records_every_id_in_the_range():
    rules = spec_rule.parse_rules(FIXTURE_SPEC)
    for rule_id in ("TIM-011", "TIM-013", "TIM-016", "SPR-012", "SPR-013"):
        rule = spec_rule.find_rule(rules, rule_id)
        assert rule is not None, f"{rule_id} missing from a range heading"
        assert rule.title == "Removed"


def test_find_rule_is_case_insensitive():
    rules = spec_rule.parse_rules(FIXTURE_SPEC)
    assert spec_rule.find_rule(rules, "dat-017") is not None
    assert spec_rule.find_rule(rules, "XXX-000") is None


def test_cli_prints_heading_and_text(tmp_path, capsys):
    code = spec_rule.main(["OPR-011"], spec_path=_write_spec(tmp_path))
    assert code == 1
    code = spec_rule.main(["tim-010"], spec_path=_write_spec(tmp_path))
    out = capsys.readouterr().out
    assert code == 0
    assert "### TIM-010 — Clock guard" in out
    assert "Clock set back is refused." in out


def test_cli_unknown_id_exits_1_with_message(tmp_path, capsys):
    code = spec_rule.main(["XXX-000"], spec_path=_write_spec(tmp_path))
    captured = capsys.readouterr()
    assert code == 1
    assert "Rule XXX-000 not found; try --list" in captured.err


def test_cli_list_prints_every_id_with_title(tmp_path, capsys):
    code = spec_rule.main(["--list"], spec_path=_write_spec(tmp_path))
    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert any(line.startswith("DAT-017") and "Single write path" in line for line in lines)
    assert any(line.startswith("LOC-002") for line in lines)
    assert not any("3.1" in line for line in lines)


def test_coverage_finds_test_named_with_rule_id():
    assert rule_coverage.covered_ids(["test_tim_010_x", "test_helper"]) == {"TIM-010"}


def test_coverage_reports_uncovered_rules_but_not_removed_ones(tmp_path, capsys):
    rules = spec_rule.parse_rules(FIXTURE_SPEC)
    uncovered = rule_coverage.uncovered_rules(rules, ["test_tim_010_x"])
    ids = {rule.id for rule in uncovered}
    assert "TIM-010" not in ids
    assert "DAT-017" in ids
    assert "TIM-011" not in ids
    assert "SPR-012" not in ids

    code = rule_coverage.main(
        spec_path=_write_spec(tmp_path),
        tests_dir=_write_test_dir(tmp_path, "def test_tim_010_x():\n    pass\n"),
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "DAT-017" in out
    assert "TIM-010" not in out


def test_coverage_exits_0_even_with_uncovered_rules(tmp_path):
    code = rule_coverage.main(
        spec_path=_write_spec(tmp_path),
        tests_dir=_write_test_dir(tmp_path, "def test_nothing():\n    pass\n"),
    )
    assert code == 0


def _write_test_dir(tmp_path: Path, source: str) -> Path:
    tests = tmp_path / "tests"
    tests.mkdir(exist_ok=True)
    (tests / "test_sample.py").write_text(source, encoding="utf-8")
    return tests


@pytest.mark.parametrize("rule_id", ["DAT-017", "dat-017"])
def test_real_spec_dat_017_is_found_and_names_gateway(rule_id):
    rules = spec_rule.parse_rules(spec_rule.DEFAULT_SPEC.read_text(encoding="utf-8"))
    rule = spec_rule.find_rule(rules, rule_id)
    assert rule is not None
    assert "DomainWriteGateway" in "\n".join(rule.lines)


def test_real_spec_coverage_runs_and_exits_0(capsys):
    assert rule_coverage.main() == 0
    assert "rules without tests" in capsys.readouterr().out.lower()


def test_cli_prints_range_heading_for_a_member_of_the_range(tmp_path, capsys):
    code = spec_rule.main(["TIM-013"], spec_path=_write_spec(tmp_path))
    out = capsys.readouterr().out
    assert code == 0
    assert "### TIM-011 to TIM-016 — Removed" in out
