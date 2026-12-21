"""Print one rule of the web specification without loading the whole file.

Usage:
    python3 tools/spec_rule.py OPR-011     print the heading and text of one rule
    python3 tools/spec_rule.py --list      print every rule ID with its title

Stdlib only. Heading rules (`### DAT-017 — Title`) run to the next heading;
bold list rules (`1. **LOC-001 (Title):** ...`) run to the next bold rule or heading.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SPEC = (
    Path(__file__).resolve().parent.parent
    / "web-spec"
    / "product-specification-my-first-bank-web.md"
)

# `### DAT-017 — Title`, `### TIM-011 to TIM-016 — Removed`, `### SPR-012 and SPR-013 — Removed`
_HEADING_RULE = re.compile(
    r"^#{2,3}\s+(?P<id>[A-Z]{3}-\d{3})"
    r"(?:\s+(?P<joiner>to|and)\s+(?P<end>[A-Z]{3}-\d{3}))?"
    r"\s+[\u2014\u2013-]\s+(?P<title>.+?)\s*$"
)
_ANY_HEADING = re.compile(r"^#{1,3}\s")
# `1. **LOC-001 (Specification language):** text`
_BOLD_RULE = re.compile(r"^\d+\.\s+\*\*(?P<id>[A-Z]{3}-\d{3})\s*(?:\((?P<title>[^)]*)\))?:?\s*\*\*")


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    lines: tuple[str, ...]


def _heading_ids(match: re.Match[str]) -> list[str]:
    """Every ID a heading covers: `TIM-011 to TIM-013` gives three, `SPR-012 and SPR-013` two."""
    start = match["id"]
    end = match["end"]
    if end is None:
        return [start]
    start_prefix, start_number = start.split("-")
    end_prefix, end_number = end.split("-")
    if match["joiner"] == "to" and start_prefix == end_prefix:
        return [f"{start_prefix}-{n:03d}" for n in range(int(start_number), int(end_number) + 1)]
    return [start, end]


def parse_rules(text: str) -> list[Rule]:
    rules: list[Rule] = []
    current: tuple[list[str], str, list[str]] | None = None

    def close() -> None:
        nonlocal current
        if current is not None:
            ids, title, body = current
            while body and not body[-1].strip():
                body.pop()
            rules.extend(Rule(rule_id, title, tuple(body)) for rule_id in ids)
            current = None

    for line in text.splitlines():
        if _ANY_HEADING.match(line):
            close()
            match = _HEADING_RULE.match(line)
            if match:
                current = (_heading_ids(match), match["title"], [line])
            continue
        match = _BOLD_RULE.match(line)
        if match:
            close()
            current = ([match["id"]], (match["title"] or "").strip(), [line])
            continue
        if current is not None:
            current[2].append(line)
    close()
    return rules


def find_rule(rules: list[Rule], rule_id: str) -> Rule | None:
    wanted = rule_id.strip().upper()
    for rule in rules:
        if rule.id == wanted:
            return rule
    return None


def main(argv: list[str] | None = None, spec_path: Path = DEFAULT_SPEC) -> int:
    parser = argparse.ArgumentParser(description="Print one rule of the web specification.")
    parser.add_argument(
        "rule_id", nargs="?", help="rule ID, for example OPR-011 (case-insensitive)"
    )
    parser.add_argument("--list", action="store_true", help="list every rule ID with its title")
    args = parser.parse_args(argv)

    rules = parse_rules(spec_path.read_text(encoding="utf-8"))
    if args.list:
        for rule in rules:
            print(f"{rule.id} {rule.title}")
        return 0
    if not args.rule_id:
        parser.print_usage(sys.stderr)
        return 2
    rule = find_rule(rules, args.rule_id)
    if rule is None:
        print(
            f"Rule {args.rule_id.strip().upper()} not found; try --list",
            file=sys.stderr,
        )
        return 1
    print("\n".join(rule.lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
