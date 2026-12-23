"""Weekly schedule, cycle instants and local dates (TIM-001 to TIM-020, OPR-013)."""

from datetime import date, time
from zoneinfo import available_timezones

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.clock import utc_ms_to_datetime
from domain.errors import InvalidDate, InvalidLocalTime, UnknownZone
from domain.schedule import (
    NextCycle,
    Schedule,
    end_of_day,
    first_cycle_after,
    following_cycle,
    next_cycle_after_change,
    parse_date,
    parse_local_time,
    require_zone,
)

PRAGUE = "Europe/Prague"
WEDNESDAY, FRIDAY, SATURDAY, SUNDAY = 3, 5, 6, 7
HOUR_MS = 3_600_000
DAY_MS = 24 * HOUR_MS
SUNDAY_EVENING = Schedule(PRAGUE, SUNDAY, time(18, 0))


def _cycle_on(zone_id: str, requested_date: date, requested_time: time) -> NextCycle:
    """The cycle of that date, found from two and a half days before it."""
    schedule = Schedule(zone_id, requested_date.isoweekday(), requested_time)
    midnight_utc_ms = (requested_date - date(1970, 1, 1)).days * DAY_MS
    cycle = first_cycle_after(schedule, midnight_utc_ms - 5 * DAY_MS // 2)
    assert cycle.requested_local_date == requested_date
    assert cycle.requested_local_time == requested_time
    return cycle


@pytest.mark.parametrize(
    ("day", "after_utc_ms", "requested_date", "scheduled_for_utc_ms"),
    [
        pytest.param(
            SUNDAY, 1783871880000, date(2026, 7, 12), 1783872000000, id="later-the-same-day"
        ),
        pytest.param(
            SUNDAY, 1783872000000, date(2026, 7, 19), 1784476800000, id="exactly-at-the-instant"
        ),
        pytest.param(
            WEDNESDAY, 1783926000000, date(2026, 7, 15), 1784131200000, id="later-in-the-week"
        ),
        pytest.param(
            SATURDAY, 1792947600000, date(2026, 10, 31), 1793466000000, id="after-a-boundary"
        ),
    ],
)
def test_tim_007_first_cycle(
    day: int, after_utc_ms: int, requested_date: date, scheduled_for_utc_ms: int
) -> None:
    cycle = first_cycle_after(Schedule(PRAGUE, day, time(18, 0)), after_utc_ms)
    assert cycle.requested_local_date == requested_date
    assert cycle.scheduled_for_utc_ms == scheduled_for_utc_ms


def test_tim_007_first_cycle_one_ms_before_the_instant() -> None:
    cycle = first_cycle_after(SUNDAY_EVENING, 1783872000000 - 1)
    assert cycle.scheduled_for_utc_ms == 1783872000000


def test_tim_007_first_cycle_uses_the_local_day_of_the_bank() -> None:
    # Sunday 23:30 UTC is already Monday 01:30 in Prague.
    cycle = first_cycle_after(Schedule(PRAGUE, 1, time(1, 0)), 1783899000000)
    assert cycle.requested_local_date == date(2026, 7, 20)


@pytest.mark.parametrize(
    ("latest_completed_utc_ms", "scheduled_for_utc_ms"),
    [
        pytest.param(None, 1792857600000, id="nothing-completed"),
        pytest.param(1792339200000, 1792857600000, id="completed-before-now"),
        pytest.param(1792947600000, 1793466000000, id="clock-set-back"),
        pytest.param(1792857600000, 1793466000000, id="completed-at-the-new-instant"),
    ],
)
def test_tim_010_change_starts_after_now_and_the_boundary(
    latest_completed_utc_ms: int | None, scheduled_for_utc_ms: int
) -> None:
    # Friday 2026-10-23 at 12:00 in Prague.
    cycle = next_cycle_after_change(
        Schedule(PRAGUE, SATURDAY, time(18, 0)), 1792749600000, latest_completed_utc_ms
    )
    assert cycle.scheduled_for_utc_ms == scheduled_for_utc_ms


def test_tim_007_week_is_not_168_hours() -> None:
    cycle = _cycle_on(PRAGUE, date(2026, 10, 18), time(18, 0))
    assert cycle.scheduled_for_utc_ms == 1792339200000
    following = following_cycle(SUNDAY_EVENING, cycle)
    assert following.scheduled_for_utc_ms == 1792947600000
    assert following.scheduled_for_utc_ms - cycle.scheduled_for_utc_ms == 169 * HOUR_MS


@pytest.mark.parametrize(
    ("zone_id", "requested_date", "requested_time", "scheduled_for_utc_ms", "offset_seconds"),
    [
        pytest.param(PRAGUE, date(2026, 3, 29), time(2, 30), 1774747800000, 7200, id="hour"),
        pytest.param(
            "Australia/Lord_Howe",
            date(2026, 10, 4),
            time(2, 15),
            1791042300000,
            39600,
            id="half-an-hour",
        ),
        pytest.param(
            "America/New_York", date(2026, 7, 14), time(7, 5), 1784027100000, -14400, id="no-gap"
        ),
    ],
)
def test_tim_005_missing_time_moves_by_the_gap(
    zone_id: str,
    requested_date: date,
    requested_time: time,
    scheduled_for_utc_ms: int,
    offset_seconds: int,
) -> None:
    cycle = _cycle_on(zone_id, requested_date, requested_time)
    assert cycle.scheduled_for_utc_ms == scheduled_for_utc_ms
    assert cycle.utc_offset_seconds == offset_seconds


def test_tim_005_next_week_returns_to_the_requested_time() -> None:
    cycle = _cycle_on(PRAGUE, date(2026, 3, 29), time(2, 30))
    assert following_cycle(Schedule(PRAGUE, SUNDAY, time(2, 30)), cycle) == NextCycle(
        date(2026, 4, 5), time(2, 30), 1775349000000, PRAGUE, 7200
    )


def test_tim_005_cycle_moved_to_the_next_day_is_still_the_first() -> None:
    # Samoa skipped Friday 2011-12-30, so its cycle falls on Saturday 18:00 local time.
    schedule = Schedule("Pacific/Apia", FRIDAY, time(18, 0))
    saturday_start = 1325239200000
    assert first_cycle_after(schedule, saturday_start) == NextCycle(
        date(2011, 12, 30), time(18, 0), saturday_start + 18 * HOUR_MS, "Pacific/Apia", 50400
    )


def test_tim_006_repeated_time_uses_the_first_occurrence() -> None:
    cycle = _cycle_on(PRAGUE, date(2026, 10, 25), time(2, 30))
    assert cycle.scheduled_for_utc_ms == 1792888200000
    assert cycle.utc_offset_seconds == 7200


def test_tim_006_second_occurrence_is_not_another_cycle() -> None:
    schedule = Schedule(PRAGUE, SUNDAY, time(2, 30))
    cycle = first_cycle_after(schedule, 1792888200000)
    assert cycle == NextCycle(date(2026, 11, 1), time(2, 30), 1793496600000, PRAGUE, 3600)
    first = _cycle_on(PRAGUE, date(2026, 10, 25), time(2, 30))
    assert following_cycle(schedule, first) == cycle


def test_tim_017_cycle_id_is_the_decimal_instant() -> None:
    assert first_cycle_after(SUNDAY_EVENING, 1783871880000).cycle_id == "1783872000000"


def test_tim_020_frozen_instant() -> None:
    # Stored under older rules: today's rules put 18:00 one hour later.
    stored = NextCycle(date(2026, 11, 1), time(18, 0), 1793548800000, PRAGUE, 7200)
    assert following_cycle(SUNDAY_EVENING, stored) == NextCycle(
        date(2026, 11, 8), time(18, 0), 1794157200000, PRAGUE, 3600
    )


@pytest.mark.parametrize("day", [0, 8])
def test_tim_026_day_is_monday_to_sunday(day: int) -> None:
    with pytest.raises(ValueError, match="day"):
        Schedule(PRAGUE, day, time(18, 0))


@pytest.mark.parametrize(
    ("day", "zone_id", "expected"),
    [
        pytest.param(date(2026, 10, 31), PRAGUE, 1793487600000, id="winter"),
        pytest.param(date(2026, 10, 18), PRAGUE, 1792360800000, id="summer"),
        pytest.param(date(2017, 10, 14), "America/Sao_Paulo", 1508036400000, id="midnight-skipped"),
        pytest.param(date(2011, 12, 29), "Pacific/Apia", 1325239200000, id="next-day-skipped"),
        pytest.param(date(2026, 10, 31), "America/Havana", 1793505600000, id="midnight-twice"),
    ],
)
def test_opr_013_end_of_day(day: date, zone_id: str, expected: int) -> None:
    assert end_of_day(day, zone_id) == expected


@pytest.mark.parametrize("zone_id", [PRAGUE, "America/Argentina/Buenos_Aires", "Etc/UTC"])
def test_tim_001_zone(zone_id: str) -> None:
    assert require_zone(zone_id) == zone_id


@pytest.mark.parametrize(
    "zone_id",
    ["UTC", "Europe/Praha", "europe/prague", "posix/Europe/Prague", "../etc/passwd", ""],
)
def test_tim_001_zone_refused(zone_id: str) -> None:
    with pytest.raises(UnknownZone) as error:
        require_zone(zone_id)
    assert error.value.zone_id == zone_id


@pytest.mark.parametrize(
    ("text", "expected"),
    [(" 18:00 ", time(18, 0)), ("00:00", time(0, 0)), ("23:59", time(23, 59))],
)
def test_sch_001_local_time(text: str, expected: time) -> None:
    assert parse_local_time(text) == expected


@pytest.mark.parametrize(
    "text",
    ["8:00", "24:00", "18:60", "18:00:00", "18.00", "18: 00", "١٨:٠٠", "１８:００", ""],  # noqa: RUF001 -- non-ASCII digits are the case under test
)
def test_sch_001_local_time_refused(text: str) -> None:
    with pytest.raises(InvalidLocalTime):
        parse_local_time(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2000-01-01", date(2000, 1, 1)),
        ("2100-12-31", date(2100, 12, 31)),
        (" 2028-02-29 ", date(2028, 2, 29)),
    ],
)
def test_sch_001_date(text: str, expected: date) -> None:
    assert parse_date(text) == expected


@pytest.mark.parametrize(
    "text",
    ["1999-12-31", "2101-01-01", "2026-02-30", "2026-2-3", "20260203", "2026-W06-2", ""],
)
def test_sch_001_date_refused(text: str) -> None:
    with pytest.raises(InvalidDate):
        parse_date(text)


schedules = st.builds(
    Schedule,
    st.sampled_from(sorted(zone for zone in available_timezones() if "/" in zone)),
    st.integers(1, 7),
    st.builds(time, st.integers(0, 23), st.integers(0, 59)),
)
# 2000-01-01 to 2100-01-01
instants = st.integers(946_684_800_000, 4_102_444_800_000)


@given(schedules, instants)
def test_tim_007_first_cycle_is_the_nearest_strictly_later(
    schedule: Schedule, after_utc_ms: int
) -> None:
    cycle = first_cycle_after(schedule, after_utc_ms)
    assert cycle.scheduled_for_utc_ms > after_utc_ms
    assert cycle.requested_local_date.isoweekday() == schedule.day
    # A week and at most one skipped day.
    assert cycle.scheduled_for_utc_ms - after_utc_ms <= 8 * DAY_MS


@given(schedules, instants)
def test_tim_017_cycles_strictly_increase(schedule: Schedule, after_utc_ms: int) -> None:
    cycle = first_cycle_after(schedule, after_utc_ms)
    for _ in range(60):
        following = following_cycle(schedule, cycle)
        assert following.scheduled_for_utc_ms > cycle.scheduled_for_utc_ms
        assert (following.requested_local_date - cycle.requested_local_date).days == 7
        assert first_cycle_after(schedule, cycle.scheduled_for_utc_ms) == following
        cycle = following


@given(schedules, instants)
def test_sch_001_offset_gives_the_local_time_of_the_instant(
    schedule: Schedule, after_utc_ms: int
) -> None:
    cycle = first_cycle_after(schedule, after_utc_ms)
    local = utc_ms_to_datetime(cycle.scheduled_for_utc_ms + cycle.utc_offset_seconds * 1000)
    requested = (cycle.requested_local_date, cycle.requested_local_time)
    # Equal, or later by a gap (TIM-005).
    assert (local.date(), local.time()) >= requested
