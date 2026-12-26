"""Which build of the app runs, for reports of errors (#202)."""

import logging
import os
import tomllib
from pathlib import Path

_PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"
VERSION: str = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))["project"]["version"]
# The image sets it (deploy/Dockerfile); all builds between two releases have the same version.
COMMIT = os.environ.get("MFB_COMMIT", "").strip()[:12]


def version_text(local_build: str) -> str:
    """For example "1.0.0 (3f2a9c1b7d04)". `local_build` stands in for a missing commit."""
    return f"{VERSION} ({COMMIT or local_build})"


def log_start() -> None:
    logging.getLogger(__name__).info("My First Bank %s starts", version_text("local build"))
