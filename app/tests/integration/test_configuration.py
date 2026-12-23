"""Activating the bank in the database (issue #81)."""

import json
from dataclasses import replace
from datetime import date, time
from typing import Any

import pytest
from django.db import IntegrityError, transaction

from domain.bank import BankService
from domain.bank_store import BankConfiguration
from domain.clock import FakeClock
from domain.configuration import ConfigurationService, NewBank
from domain.errors import (
    BankAlreadyActivated,
    BankNotActivated,
    RateOutOfRange,
    SummaryChanged,
    UnknownZone,
)
from domain.interest import RatePeriod
from domain.requests import FormKind
from domain.schedule import NextCycle, Schedule
from persistence import models, startup
from persistence.bank import BankStore
from persistence.gateway import DomainWriteGateway
from persistence.request_tokens import issue_token
from persistence.settlement import BlockingSettler
from tests.conftest import FIXTURES

pytestmark = pytest.mark.django_db

# Sunday 2026-07-12 at 17:58 and 18:00, and a week later, in Prague.
BEFORE_DEADLINE = 1_783_871_880_000
DEADLINE = 1_783_872_000_000
NEXT_DEADLINE = 1_784_476_800_000

SETTINGS = NewBank(Schedule("Europe/Prague", 7, time(18, 0)), RatePeriod.WEEK, 20)


class NewInstallation:
    """A server whose startup check passed and whose bank is not activated."""

    def __init__(self) -> None:
        self.clock = FakeClock(BEFORE_DEADLINE)
        gateway = DomainWriteGateway(self.clock, BlockingSettler())
        self.service = ConfigurationService(gateway)
        self.bank_service = BankService(gateway)

    def token(self, kind: FormKind = FormKind.ACTIVATE) -> str:
        return issue_token(kind, self.clock)

    def activate(self, settings: NewBank = SETTINGS, confirmed: int = DEADLINE) -> int:
        return self.service.activate(self.token(), settings, confirmed)


@pytest.fixture
def installation(monkeypatch: pytest.MonkeyPatch) -> NewInstallation:
    # Restores the flag after the test, so that no other test finds a passed check.
    monkeypatch.setattr(startup, "_passed_in_this_process", False)
    startup.run_startup_check()
    return NewInstallation()


def stored() -> list[dict[str, Any]]:
    return list(models.BankConfiguration.objects.values())


def assert_nothing_stored() -> None:
    assert stored() == []
    assert not models.RequestResult.objects.exists()


def test_spr_030_activation_matches_the_backup_format(installation: NewInstallation):
    installation.activate()

    row = models.BankConfiguration.objects.get()
    backup = json.loads((FIXTURES / "valid-active-min.json").read_text(encoding="utf-8"))
    assert backup["bankConfiguration"] == {
        "bankZoneId": row.bank_zone_id,
        "ratePeriod": row.rate_period,
        "globalRateUnits": row.global_rate_units,
        "activatedAt": row.activated_at,
        "schedule": {
            "scheduleDay": row.schedule_day,
            "scheduleLocalTime": row.schedule_local_time.isoformat("minutes"),
            "nextCycle": {
                "cycleId": str(row.next_cycle_scheduled_for),
                "requestedLocalDate": row.next_cycle_requested_local_date.isoformat(),
                "requestedLocalTime": row.next_cycle_requested_local_time.isoformat("minutes"),
                "scheduledFor": row.next_cycle_scheduled_for,
                "zoneId": row.next_cycle_zone_id,
                "utcOffsetSeconds": row.next_cycle_utc_offset_seconds,
            },
            "completedCycles": list(models.CompletedCycle.objects.values()),
        },
    }


def test_spr_030_store_returns_what_it_was_given(installation: NewInstallation):
    assert BankStore().configuration() is None
    installation.activate()
    assert BankStore().configuration() == BankConfiguration(
        schedule=SETTINGS.schedule,
        rate_period=RatePeriod.WEEK,
        global_rate_units=20,
        activated_at_utc_ms=BEFORE_DEADLINE,
        next_cycle=NextCycle(date(2026, 7, 12), time(18, 0), DEADLINE, "Europe/Prague", 7200),
    )


def test_tim_007_activation_at_the_deadline(installation: NewInstallation):
    installation.clock.advance(DEADLINE - BEFORE_DEADLINE)
    assert installation.activate(confirmed=NEXT_DEADLINE) == NEXT_DEADLINE
    row = models.BankConfiguration.objects.get()
    assert (row.activated_at, row.next_cycle_scheduled_for) == (DEADLINE, NEXT_DEADLINE)


def test_opr_029_first_cycle_passed_before_confirmation(installation: NewInstallation):
    token = installation.token()
    installation.clock.advance(DEADLINE - BEFORE_DEADLINE)
    with pytest.raises(SummaryChanged) as raised:
        installation.service.activate(token, SETTINGS, DEADLINE)
    assert isinstance(raised.value.current, NextCycle)
    assert raised.value.current.scheduled_for_utc_ms == NEXT_DEADLINE
    assert_nothing_stored()


def test_spr_030_second_activation_refused(installation: NewInstallation):
    installation.activate()
    before = stored()
    with pytest.raises(BankAlreadyActivated):
        installation.activate(replace(SETTINGS, global_rate_units=30))
    assert stored() == before
    assert models.RequestResult.objects.count() == 1


def test_tim_018_activation_replay(installation: NewInstallation):
    token = installation.token()
    first = installation.service.activate(token, SETTINGS, DEADLINE)
    before = stored()
    # Even after the first cycle fell due, and whatever the repeated request says.
    installation.clock.advance(DEADLINE - BEFORE_DEADLINE)
    changed = replace(SETTINGS, global_rate_units=30)
    assert installation.service.activate(token, changed, NEXT_DEADLINE) == first == DEADLINE
    assert stored() == before


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        (replace(SETTINGS, schedule=Schedule("Europe/Atlantis", 7, time(18, 0))), UnknownZone),
        (replace(SETTINGS, global_rate_units=-1), RateOutOfRange),
        (replace(SETTINGS, global_rate_units=10_001), RateOutOfRange),
        (NewBank(SETTINGS.schedule, RatePeriod.MONTH, 40_001), RateOutOfRange),
        # Django would store 1.
        (replace(SETTINGS, global_rate_units=1.5), TypeError),
    ],
)
def test_spr_030_invalid_settings_store_nothing(
    installation: NewInstallation, settings: NewBank, error: type[Exception]
):
    with pytest.raises(error):
        installation.activate(settings)
    assert_nothing_stored()


@pytest.mark.parametrize("day", [0, 8])
def test_spr_030_invalid_day_stores_nothing(installation: NewInstallation, day: int):
    # Refused by `Schedule` itself, so no request with it can be made.
    with pytest.raises(ValueError, match="day must be"):
        installation.activate(replace(SETTINGS, schedule=replace(SETTINGS.schedule, day=day)))
    assert_nothing_stored()


def test_tim_022_zero_rate_is_valid(installation: NewInstallation):
    installation.activate(replace(SETTINGS, global_rate_units=0))
    assert models.BankConfiguration.objects.get().global_rate_units == 0


def test_tim_026_full_choice(installation: NewInstallation):
    # Monday 2026-07-13 at 09:00 in Prague.
    installation.clock.advance(1_783_926_000_000 - BEFORE_DEADLINE)
    schedule = Schedule("America/New_York", 2, time(7, 5))
    first = 1_784_027_100_000
    assert installation.activate(replace(SETTINGS, schedule=schedule), first) == first
    configuration = BankStore().configuration()
    assert configuration is not None
    assert configuration.schedule == schedule
    assert configuration.next_cycle == NextCycle(
        date(2026, 7, 14), time(7, 5), first, "America/New_York", -14_400
    )


def test_spr_029_profile_after_activation(installation: NewInstallation):
    token = installation.token(FormKind.CREATE_PROFILE)
    with pytest.raises(BankNotActivated):
        installation.bank_service.create_profile(token, "Eva")
    assert not models.Profile.objects.exists()
    assert_nothing_stored()

    installation.activate()
    installation.bank_service.create_profile(token, "Eva")
    assert models.Profile.objects.get().name == "Eva"


def test_spr_030_store_refuses_a_second_configuration(installation: NewInstallation):
    installation.activate()
    before = stored()
    configuration = BankStore().configuration()
    assert configuration is not None
    with pytest.raises(IntegrityError), transaction.atomic():
        BankStore().add_configuration(replace(configuration, global_rate_units=30))
    assert stored() == before
