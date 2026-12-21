"""Print one rule of the web specification (stub; implemented in the green commit)."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SPEC = (
    Path(__file__).resolve().parent.parent
    / "web-spec"
    / "product-specification-my-first-bank-web.md"
)


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    lines: tuple[str, ...]


def parse_rules(text: str) -> list[Rule]:
    raise NotImplementedError("parse_rules")


def find_rule(rules: list[Rule], rule_id: str) -> Rule | None:
    raise NotImplementedError("find_rule")


def main(argv: list[str] | None = None, spec_path: Path = DEFAULT_SPEC) -> int:
    raise NotImplementedError("main")


if __name__ == "__main__":
    sys.exit(main())
