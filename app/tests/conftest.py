"""Shared pytest fixtures."""

import datetime
import json
from pathlib import Path

import pytest

from domain.clock import FakeClock
from domain.gateway import WriteGateway

FIXTURES = Path(__file__).parents[2] / "web-spec/schema/fixtures"


@pytest.fixture
def activated_bank(db: None) -> FakeClock:
    """Activate the bank without any profile; return a clock at the moment of activation.

    The first interest cycle is due two minutes later.
    """
    # Here, because the unit tests load this file too and need no models.
    from persistence.models import BankConfiguration

    backup = json.loads((FIXTURES / "valid-active-min.json").read_text(encoding="utf-8"))
    configuration = backup["bankConfiguration"]
    schedule = configuration["schedule"]
    cycle = schedule["nextCycle"]
    BankConfiguration.objects.create(
        bank_zone_id=configuration["bankZoneId"],
        rate_period=configuration["ratePeriod"],
        global_rate_units=configuration["globalRateUnits"],
        activated_at=configuration["activatedAt"],
        schedule_day=schedule["scheduleDay"],
        schedule_local_time=datetime.time.fromisoformat(schedule["scheduleLocalTime"]),
        next_cycle_requested_local_date=datetime.date.fromisoformat(cycle["requestedLocalDate"]),
        next_cycle_requested_local_time=datetime.time.fromisoformat(cycle["requestedLocalTime"]),
        next_cycle_scheduled_for=cycle["scheduledFor"],
        next_cycle_zone_id=cycle["zoneId"],
        next_cycle_utc_offset_seconds=cycle["utcOffsetSeconds"],
    )
    return FakeClock(configuration["activatedAt"])


@pytest.fixture
def activated_gateway(activated_bank: FakeClock, monkeypatch: pytest.MonkeyPatch) -> WriteGateway:
    """Write gateway of the activated bank, on its clock, with a passed startup check."""
    from persistence import startup
    from persistence.gateway import DomainWriteGateway
    from persistence.settlement import BlockingSettler

    # Restores the flag after the test, so that no other test finds a passed check.
    monkeypatch.setattr(startup, "_passed_in_this_process", False)
    startup.run_startup_check()
    return DomainWriteGateway(activated_bank, BlockingSettler())
