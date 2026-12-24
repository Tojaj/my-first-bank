"""The time zone of the machine, which the setup of a bank offers first (TIM-001)."""

import os
from pathlib import Path

from domain.errors import UnknownZone
from domain.schedule import require_zone

FALLBACK = "Etc/UTC"


def detect_zone(tz: str | None, localtime: Path = Path("/etc/localtime")) -> str:
    """The zone of the `TZ` variable, otherwise the one that `localtime` links to."""
    zone = tz or os.path.realpath(localtime).partition("/zoneinfo/")[2]
    try:
        return require_zone(zone)
    except UnknownZone:
        return FALLBACK
