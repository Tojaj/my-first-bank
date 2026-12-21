"""List spec rules that no test function references (stub; implemented in the green commit)."""

from __future__ import annotations

import sys
from pathlib import Path

from spec_rule import DEFAULT_SPEC, Rule

DEFAULT_TESTS = Path(__file__).resolve().parent.parent / "app" / "tests"


def covered_ids(test_names: list[str]) -> set[str]:
    raise NotImplementedError("covered_ids")


def collect_test_names(tests_dir: Path) -> list[str]:
    raise NotImplementedError("collect_test_names")


def uncovered_rules(rules: list[Rule], test_names: list[str]) -> list[Rule]:
    raise NotImplementedError("uncovered_rules")


def main(
    argv: list[str] | None = None,
    spec_path: Path = DEFAULT_SPEC,
    tests_dir: Path = DEFAULT_TESTS,
) -> int:
    raise NotImplementedError("main")


if __name__ == "__main__":
    sys.exit(main())
