"""Clock tests (TIM-010, SCH-001)."""

from datetime import UTC, datetime, tzinfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.clock import (
    FakeClock,
    SystemClock,
    datetime_to_utc_ms,
    utc_ms_to_datetime,
)


def test_tim_010_fake_clock_returns_start() -> None:
    assert FakeClock(1_700_000_000_000).now_utc_ms() == 1_700_000_000_000


def test_tim_010_fake_clock_advance() -> None:
    clock = FakeClock(1_700_000_000_000)
    clock.advance(60_000)
    assert clock.now_utc_ms() == 1_700_000_060_000
    with pytest.raises(ValueError, match="ms >= 0"):
        clock.advance(-1)


def test_tim_010_fake_clock_advance_by_zero_is_allowed() -> None:
    clock = FakeClock(1_700_000_000_000)
    clock.advance(0)
    assert clock.now_utc_ms() == 1_700_000_000_000


def test_tim_010_fake_clock_set_back() -> None:
    clock = FakeClock(1_700_000_000_000)
    clock.set(0)
    assert clock.now_utc_ms() == 0


def test_tim_010_system_clock_is_utc_ms() -> None:
    expected = int(datetime.now(UTC).timestamp() * 1000)
    assert abs(SystemClock().now_utc_ms() - expected) <= 5_000


def test_sch_001_system_clock_returns_whole_ms() -> None:
    assert type(SystemClock().now_utc_ms()) is int


def test_sch_001_instant_roundtrip() -> None:
    dt = datetime(2026, 3, 29, 1, 0, tzinfo=UTC)
    assert datetime_to_utc_ms(dt) == 1774746000000
    assert utc_ms_to_datetime(1774746000000) == dt


def test_sch_001_instant_rejects_naive() -> None:
    with pytest.raises(ValueError, match="naive"):
        datetime_to_utc_ms(datetime(2026, 3, 29, 1, 0))


class _NoOffset(tzinfo):
    def utcoffset(self, dt: datetime | None) -> None:
        return None


def test_sch_001_instant_rejects_time_zone_without_offset() -> None:
    with pytest.raises(ValueError, match="naive"):
        datetime_to_utc_ms(datetime(2026, 3, 29, 1, 0, tzinfo=_NoOffset()))


def test_sch_001_instant_floors_sub_ms() -> None:
    assert datetime_to_utc_ms(datetime(1970, 1, 1, 0, 0, 0, 999, tzinfo=UTC)) == 0


@given(st.integers(min_value=0, max_value=4_102_444_800_000))
def test_sch_001_instant_roundtrip_property(ms: int) -> None:
    assert datetime_to_utc_ms(utc_ms_to_datetime(ms)) == ms
