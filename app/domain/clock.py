"""Injected time source: the only place domain code may read system time (TIM-010)."""

import time
from datetime import UTC, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class Clock(Protocol):
    """Source of the current instant as Unix UTC milliseconds (SCH-001)."""

    def now_utc_ms(self) -> int: ...


class SystemClock:
    """The server's system clock."""

    def now_utc_ms(self) -> int:
        return time.time_ns() // 1_000_000


class FakeClock:
    """Test clock driven explicitly, including setting it backwards."""

    def __init__(self, start_utc_ms: int) -> None:
        self._now = start_utc_ms

    def now_utc_ms(self) -> int:
        return self._now

    def advance(self, ms: int) -> None:
        if ms < 0:
            raise ValueError("advance requires ms >= 0; use set() to move backwards")
        self._now += ms

    def set(self, utc_ms: int) -> None:
        self._now = utc_ms


def utc_ms_to_datetime(ms: int) -> datetime:
    """Aware UTC datetime for Unix UTC milliseconds."""
    return _EPOCH + timedelta(milliseconds=ms)


def utc_ms_to_local(ms: int, zone_id: str) -> datetime:
    """The moment on the wall clock of this zone, to show it.

    Python has no year 10000, but a backup may hold such a moment: it becomes the last one of 9999.
    """
    zone = ZoneInfo(zone_id)
    try:
        return utc_ms_to_datetime(ms).astimezone(zone)
    except OverflowError:
        return datetime.max.replace(tzinfo=zone)


def datetime_to_utc_ms(dt: datetime) -> int:
    """Unix UTC milliseconds for an aware datetime, floored to whole ms."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("naive datetime is not allowed")
    delta = dt - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1000 + delta.microseconds // 1000
