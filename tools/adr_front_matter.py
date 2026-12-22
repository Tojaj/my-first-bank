"""Check the front matter of docs/adr/NNNN-*.md files (stdlib only)."""

from __future__ import annotations

from pathlib import Path


def check_adr(path: Path, adr_dir: Path) -> list[str]:
    raise NotImplementedError
