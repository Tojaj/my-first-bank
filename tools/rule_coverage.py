"""List spec rules that no test function references, as an informational report.

A rule is covered when a test function name under app/tests/ contains its ID in
lowercase with underscores, for example `test_opr_011_refuses_overdraft`.
Removed rules are not counted. Always exits 0: the report informs, it does not gate.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from spec_rule import DEFAULT_SPEC, Rule, parse_rules

DEFAULT_TESTS = Path(__file__).resolve().parent.parent / "app" / "tests"

_TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(test\w*)", re.MULTILINE)
_RULE_IN_NAME = re.compile(r"(?<![a-z])([a-z]{3})_(\d{3})(?!\d)")


def covered_ids(test_names: list[str]) -> set[str]:
    found: set[str] = set()
    for name in test_names:
        for prefix, number in _RULE_IN_NAME.findall(name.lower()):
            found.add(f"{prefix.upper()}-{number}")
    return found


def collect_test_names(tests_dir: Path) -> list[str]:
    names: list[str] = []
    for path in sorted(tests_dir.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        names.extend(_TEST_DEF.findall(source))
    return names


def uncovered_rules(rules: list[Rule], test_names: list[str]) -> list[Rule]:
    covered = covered_ids(test_names)
    return [
        rule
        for rule in rules
        if not rule.title.lower().startswith("removed") and rule.id not in covered
    ]


def main(
    argv: list[str] | None = None,
    spec_path: Path = DEFAULT_SPEC,
    tests_dir: Path = DEFAULT_TESTS,
) -> int:
    rules = parse_rules(spec_path.read_text(encoding="utf-8"))
    counted = [rule for rule in rules if not rule.title.lower().startswith("removed")]
    uncovered = uncovered_rules(rules, collect_test_names(tests_dir))
    for rule in uncovered:
        print(f"{rule.id} {rule.title}")
    print(f"{len(uncovered)} of {len(counted)} rules without tests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
