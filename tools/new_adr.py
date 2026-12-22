"""Create the next numbered architecture decision record in docs/adr/.

Usage:
    make new-adr TITLE="Use X for Y"
    python3 tools/new_adr.py "Use X for Y"

Stdlib only. The number is one more than the highest existing NNNN-*.md file.
An existing file is never overwritten.
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ADR_DIR = REPO_ROOT / "docs" / "adr"

_NUMBERED = re.compile(r"^(\d{4})-.*\.md$")

TEMPLATE = """\
---
status: accepted
date: {today}
---

# {title}

<!-- Context and decision: what forces apply, what we decided and why. -->

## Considered Options

<!-- Each option with the reason it was rejected or chosen. -->

## Consequences

<!-- What becomes easier, harder or required. -->

## References

<!-- Optional links. Delete this section if it is unused. -->
"""


def next_number(adr_dir: Path) -> int:
    numbers = [
        int(match.group(1)) for entry in adr_dir.iterdir() if (match := _NUMBERED.match(entry.name))
    ]
    return max(numbers, default=0) + 1


def slugify(title: str) -> str:
    folded = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")


def create_adr(title: str, adr_dir: Path = DEFAULT_ADR_DIR, number: int | None = None) -> Path:
    heading = " ".join(title.split())
    slug = slugify(heading)
    if not slug:
        raise ValueError("TITLE must contain at least one letter or digit")
    adr_number = next_number(adr_dir) if number is None else number
    path = adr_dir / f"{adr_number:04d}-{slug}.md"
    # Mode "x" fails if the file exists, so an existing decision is never overwritten.
    with path.open("x", encoding="utf-8") as handle:
        handle.write(TEMPLATE.format(title=heading, today=date.today().isoformat()))
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create the next numbered ADR in docs/adr/.")
    parser.add_argument("title", nargs="?", default="", help='ADR title, e.g. "Use X for Y"')
    args = parser.parse_args(argv)
    try:
        path = create_adr(args.title)
    except ValueError as err:
        print(f'usage: make new-adr TITLE="Use X for Y" ({err})', file=sys.stderr)
        return 2
    except FileExistsError:
        print("new-adr: target file already exists, nothing written", file=sys.stderr)
        return 1
    print(path.relative_to(REPO_ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
