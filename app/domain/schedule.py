"""Weekly settlement instants and local dates in the zone of the bank (TIM-001 to TIM-020).

A local time becomes an instant with `fold=0`, the default of `datetime`. That is exactly
TIM-005 (a missing time moves by the length of the gap) and TIM-006 (of a repeated time the
first occurrence counts).
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

from domain.clock import datetime_to_utc_ms, utc_ms_to_datetime
from domain.errors import InvalidDate, InvalidLocalTime, UnknownZone

_WEEK = timedelta(days=7)
_MIN_DATE = date(2000, 1, 1)
_MAX_DATE = date(2100, 12, 31)

# [0-9] and not \d, which also matches non-ASCII digits. fromisoformat() alone would accept
# other ISO 8601 forms, such as 20260203.
_LOCAL_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@dataclass(frozen=True)
class Schedule:
    """When interest falls due every week; `day` is 1 (Monday) to 7 (Sunday)."""

    zone_id: str
    day: int
    local_time: time

    def __post_init__(self) -> None:
        if not 1 <= self.day <= 7:
            raise ValueError("day must be 1 (Monday) to 7 (Sunday)")


@dataclass(frozen=True)
class NextCycle:
    """One weekly cycle: the local time that was asked for and its binding instant.

    `utc_offset_seconds` is the offset in force at the instant (SCH-005 point 14).
    """

    requested_local_date: date
    requested_local_time: time
    scheduled_for_utc_ms: int
    zone_id: str
    utc_offset_seconds: int

    @property
    def cycle_id(self) -> str:
        """The stable identity of the cycle (TIM-017)."""
        return str(self.scheduled_for_utc_ms)


def first_cycle_after(schedule: Schedule, after_utc_ms: int) -> NextCycle:
    """The first cycle strictly later than the instant (TIM-007).

    A caller that also has a boundary (TIM-010 point 5) passes the later of the two instants.
    """
    today = utc_ms_to_datetime(after_utc_ms).astimezone(ZoneInfo(schedule.zone_id)).date()
    # Start in the past: a gap can move the instant of an earlier date after `after_utc_ms`.
    requested = today - timedelta(days=(today.isoweekday() - schedule.day) % 7)
    cycle = _cycle(schedule, requested)
    while cycle.scheduled_for_utc_ms <= after_utc_ms:
        cycle = following_cycle(schedule, cycle)
    return cycle


def next_cycle_after_change(
    new: Schedule, now_utc_ms: int, latest_completed_utc_ms: int | None
) -> NextCycle:
    """The first cycle of a changed schedule (TIM-009, TIM-010 point 5).

    After a clock was set back, the latest completed cycle can be later than now.
    """
    if latest_completed_utc_ms is None:
        return first_cycle_after(new, now_utc_ms)
    return first_cycle_after(new, max(now_utc_ms, latest_completed_utc_ms))


def following_cycle(schedule: Schedule, cycle: NextCycle) -> NextCycle:
    """The cycle one calendar week later, whatever moved the instant of this one (TIM-017)."""
    return _cycle(schedule, cycle.requested_local_date + _WEEK)


def end_of_day(day: date, zone_id: str) -> int:
    """The first instant of the next local day, as UTC ms (OPR-013)."""
    return datetime_to_utc_ms(_to_instant(day + timedelta(days=1), time(), zone_id))


def require_zone(zone_id: str) -> str:
    """Return the zone if it is an `Area/Location` that the system knows (TIM-001)."""
    if "/" not in zone_id or zone_id not in _known_zones():
        raise UnknownZone(zone_id=zone_id)
    return zone_id


def parse_local_time(text: str) -> time:
    """Time typed as `HH:mm` (SCH-001)."""
    trimmed = text.strip()
    if _LOCAL_TIME.fullmatch(trimmed) is None:
        raise InvalidLocalTime
    return time.fromisoformat(trimmed)


def parse_date(text: str) -> date:
    """Date typed as `YYYY-MM-DD`, from 2000-01-01 to 2100-12-31 (SCH-001)."""
    trimmed = text.strip()
    if _DATE.fullmatch(trimmed) is None:
        raise InvalidDate
    try:
        parsed = date.fromisoformat(trimmed)
    except ValueError:
        raise InvalidDate from None
    if not _MIN_DATE <= parsed <= _MAX_DATE:
        raise InvalidDate
    return parsed


@cache
def _known_zones() -> frozenset[str]:
    # Reads the whole zone database, which is slow.
    return frozenset(available_timezones())


def _cycle(schedule: Schedule, requested: date) -> NextCycle:
    instant = _to_instant(requested, schedule.local_time, schedule.zone_id)
    scheduled_for_utc_ms = datetime_to_utc_ms(instant)
    # From the instant, not from the requested time: before a gap the offset is another one.
    zoned = utc_ms_to_datetime(scheduled_for_utc_ms).astimezone(ZoneInfo(schedule.zone_id))
    return NextCycle(
        requested_local_date=requested,
        requested_local_time=schedule.local_time,
        scheduled_for_utc_ms=scheduled_for_utc_ms,
        zone_id=schedule.zone_id,
        utc_offset_seconds=int((zoned.utcoffset() or timedelta()).total_seconds()),
    )


def _to_instant(day: date, local_time: time, zone_id: str) -> datetime:
    return datetime.combine(day, local_time, tzinfo=ZoneInfo(zone_id))
