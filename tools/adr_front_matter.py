"""Check the front matter of docs/adr/NNNN-*.md files (stdlib only).

Front matter is a block at the very top of the file, reduced to two fields
(MADR 4.0 style):

    ---
    status: accepted
    date: 2026-12-21
    ---

Usage: python3 tools/adr_front_matter.py   (exit 1 if any ADR is invalid)
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ADR_DIR = REPO_ROOT / "docs" / "adr"

PLAIN_STATUSES = frozenset({"proposed", "accepted", "rejected", "deprecated"})
_SUPERSEDED = re.compile(r"superseded by ADR-(\d{4})")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_FENCE = "---"


def _read_fields(lines: list[str]) -> tuple[dict[str, str], list[str]]:
    """Return the front matter fields, or errors if the block is absent or unclosed."""
    if not lines or lines[0] != _FENCE:
        return {}, ["front matter missing: file must start with '---'"]
    for end in range(1, len(lines)):
        if lines[end] == _FENCE:
            fields: dict[str, str] = {}
            for line in lines[1:end]:
                key, sep, value = line.partition(":")
                if sep:
                    fields[key.strip()] = value.strip()
            return fields, []
    return {}, ["front matter not closed: missing second '---'"]


def _status_error(status: str, adr_dir: Path) -> str | None:
    if status in PLAIN_STATUSES:
        return None
    superseded = _SUPERSEDED.fullmatch(status)
    if superseded is None:
        return f"unknown status {status!r}"
    number = superseded.group(1)
    if not any(adr_dir.glob(f"{number}-*.md")):
        return f"superseded by ADR-{number}, but no such ADR exists"
    return None


def _date_error(value: str) -> str | None:
    if _ISO_DATE.fullmatch(value) is None:
        return f"date {value!r} is not YYYY-MM-DD"
    try:
        date.fromisoformat(value)
    except ValueError:
        return f"date {value!r} is not a real calendar date"
    return None


def check_adr(path: Path, adr_dir: Path) -> list[str]:
    """Return a list of problems with the ADR's front matter; empty means valid."""
    lines = path.read_text(encoding="utf-8").splitlines()
    fields, errors = _read_fields(lines)
    if errors:
        return [f"{path.name}: {error}" for error in errors]

    checks = (
        ("status", _status_error, (adr_dir,)),
        ("date", _date_error, ()),
    )
    for key, check, extra_args in checks:
        if key not in fields:
            errors.append(f"{path.name}: missing '{key}'")
            continue
        problem = check(fields[key], *extra_args)
        if problem is not None:
            errors.append(f"{path.name}: {problem}")
    return errors


def main(argv: list[str] | None = None) -> int:
    adr_dir = Path(argv[0]) if argv else DEFAULT_ADR_DIR
    paths = sorted(adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md"))
    errors = [error for path in paths for error in check_adr(path, adr_dir)]
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
