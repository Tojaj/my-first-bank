"""Changing the settlement schedule in the database (issue #84)."""

import datetime
from dataclasses import replace
from typing import Any

import pytest

from domain.bank_store import BankConfiguration
from domain.clock import FakeClock
from domain.configuration import ConfigurationService
from domain.errors import BankNotActivated, SummaryChanged, UnknownZone
from domain.gateway import WriteGateway
from domain.requests import FormKind
from domain.schedule import NextCycle, Schedule, end_of_day
from persistence import models, startup
from persistence.bank import BankStore
from persistence.gateway import DomainWriteGateway
from persistence.request_tokens import issue_token
from persistence.settlement import InterestSettler
from tests.integration.test_settlement import (
    DAY,
    MINUTE,
    SUNDAY,
    WEEK,
    Bank,
    balance,
    completed,
    next_cycle,
    stored,
)

pytestmark = pytest.mark.django_db

HOUR = 60 * MINUTE
# Monday 2026-07-13 at 09:00 and Wednesday 2026-07-15 at 18:00, in Prague.
MONDAY_MORNING = SUNDAY + 15 * HOUR
WEDNESDAY = 1_784_131_200_000

OLD = Schedule("Europe/Prague", 7, datetime.time(18, 0))
WEDNESDAYS = replace(OLD, day=3)
FRIDAYS = replace(OLD, day=5)


class ScheduledBank(Bank):
    """A bank whose parent can change the schedule."""

    def __init__(self, gateway: WriteGateway, clock: FakeClock) -> None:
        super().__init__(gateway, clock)
        self.configuration = ConfigurationService(gateway)

    def change(self, new: Schedule, confirmed: int, seen: Schedule = OLD) -> int:
        token = self.token(FormKind.CHANGE_SCHEDULE)
        return self.configuration.change_schedule(token, seen, new, confirmed)


@pytest.fixture
def bank(activated_gateway: WriteGateway, activated_bank: FakeClock) -> ScheduledBank:
    return ScheduledBank(activated_gateway, activated_bank)


def configuration() -> BankConfiguration:
    found = BankStore().configuration()
    assert found is not None
    return found


def history() -> list[list[Any]]:
    """Everything stored about the past: `stored()` without the configuration."""
    return stored()[1:]


def test_tim_009_new_day_applies_at_once(bank: ScheduledBank):
    bank.bonus(bank.savings, 100_000)
    bank.settle(SUNDAY)
    bank.clock.set(MONDAY_MORNING)
    before = configuration()
    assert bank.change(WEDNESDAYS, WEDNESDAY) == WEDNESDAY
    assert configuration() == replace(
        before,
        schedule=WEDNESDAYS,
        next_cycle=NextCycle(
            datetime.date(2026, 7, 15), datetime.time(18, 0), WEDNESDAY, "Europe/Prague", 7200
        ),
    )

    # The full rate after three days, and nothing on the replaced Sunday.
    bank.settle(WEDNESDAY)
    assert balance(bank.savings) == 102_010
    bank.settle(SUNDAY + WEEK)
    assert completed() == [SUNDAY, WEDNESDAY]
    assert next_cycle() == WEDNESDAY + WEEK


def test_tim_009_todays_instant_has_passed(bank: ScheduledBank):
    bank.clock.set(WEDNESDAY)
    assert bank.change(WEDNESDAYS, 1_784_736_000_000) == 1_784_736_000_000
    assert next_cycle() == 1_784_736_000_000
    assert completed() == [SUNDAY]


def test_tim_010_boundary_after_change(bank: ScheduledBank):
    # 2026-10-25, when Prague is back on winter time.
    boundary = SUNDAY + 15 * WEEK + HOUR
    bank.settle(boundary)
    assert completed()[-1] == boundary
    # Friday 2026-10-23 at 12:00, still in summer time.
    bank.clock.set(boundary - 2 * DAY - 7 * HOUR)
    saturdays = replace(OLD, day=6)

    with pytest.raises(SummaryChanged):
        bank.change(saturdays, 1_792_857_600_000)
    assert bank.change(saturdays, 1_793_466_000_000) == 1_793_466_000_000
    bank.settle(1_793_466_000_000)
    assert completed()[-2:] == [boundary, 1_793_466_000_000]


def test_tim_002_due_cycle_uses_the_old_schedule(bank: ScheduledBank):
    bank.bonus(bank.savings, 100_000)
    bank.clock.set(SUNDAY + 2 * MINUTE)
    bank.change(WEDNESDAYS, WEDNESDAY)
    assert completed() == [SUNDAY]
    assert balance(bank.savings) == 101_000
    assert next_cycle() == WEDNESDAY


def test_tim_008_zone_change(bank: ScheduledBank):
    bank.bonus(bank.savings, 100_000)
    bank.settle(SUNDAY)
    bank.clock.set(MONDAY_MORNING)
    before = history()
    new = replace(OLD, zone_id="America/New_York")
    assert bank.change(new, 1_784_498_400_000) == 1_784_498_400_000
    assert history() == before
    assert configuration().schedule == new
    assert configuration().next_cycle == NextCycle(
        datetime.date(2026, 7, 19),
        datetime.time(18, 0),
        1_784_498_400_000,
        "America/New_York",
        -14_400,
    )


def test_opr_013_zone_change_keeps_matching_end(bank: ScheduledBank):
    last_day = datetime.date(2026, 8, 31)
    models.MatchingRule.objects.create(
        matching_id="7d5bb7a4-52a4-4a0c-9c2e-0d6a3f7f2f10",
        envelope_id=bank.savings,
        coefficient_hundredths=50,
        min_deposit_halers=0,
        total_budget_halers=10_000,
        created_at_utc_ms=1,
        expires_date=last_day,
        expires_at_utc_ms=end_of_day(last_day, OLD.zone_id),
    )
    before = list(models.MatchingRule.objects.values())
    bank.clock.set(MONDAY_MORNING)
    bank.change(replace(OLD, zone_id="America/New_York"), 1_784_498_400_000)
    assert list(models.MatchingRule.objects.values()) == before


def test_tim_009_same_schedule_changes_nothing(bank: ScheduledBank):
    # Stored under older zone rules, an hour later than today's rules would give.
    frozen = SUNDAY + HOUR
    bank.configure(next_cycle_scheduled_for=frozen)
    before = stored()
    # The confirmed instant plays no part, because no date changes.
    assert bank.change(OLD, 1) == frozen
    assert stored() == before


def test_tim_009_same_schedule_still_settles_due_cycles(bank: ScheduledBank):
    bank.clock.set(SUNDAY)
    assert bank.change(OLD, SUNDAY) == SUNDAY + WEEK
    assert completed() == [SUNDAY]


def test_tim_009_confirmed_date_has_passed(bank: ScheduledBank):
    bank.settle(SUNDAY)
    before = stored()
    bank.clock.set(WEDNESDAY)
    with pytest.raises(SummaryChanged) as raised:
        bank.change(WEDNESDAYS, WEDNESDAY)
    assert raised.value.current == NextCycle(
        datetime.date(2026, 7, 22),
        datetime.time(18, 0),
        WEDNESDAY + WEEK,
        "Europe/Prague",
        7200,
    )
    assert stored() == before


def test_opr_029_schedule_changed_meanwhile(bank: ScheduledBank):
    bank.settle(SUNDAY)
    bank.change(WEDNESDAYS, WEDNESDAY)
    before = stored()
    with pytest.raises(SummaryChanged) as raised:
        bank.change(FRIDAYS, WEDNESDAY + 2 * DAY, seen=OLD)
    assert raised.value.current == WEDNESDAYS
    assert stored() == before


def test_tim_018_old_request_does_not_undo_a_newer_change(bank: ScheduledBank):
    bank.settle(SUNDAY)
    token = bank.token(FormKind.CHANGE_SCHEDULE)
    change = bank.configuration.change_schedule
    assert change(token, OLD, WEDNESDAYS, WEDNESDAY) == WEDNESDAY
    bank.change(FRIDAYS, WEDNESDAY + 2 * DAY, seen=WEDNESDAYS)
    before = stored()

    assert change(token, OLD, WEDNESDAYS, WEDNESDAY) == WEDNESDAY
    assert stored() == before
    assert configuration().schedule == FRIDAYS


def test_tim_001_unknown_zone_changes_nothing(bank: ScheduledBank):
    before = stored()
    with pytest.raises(UnknownZone):
        bank.change(replace(OLD, zone_id="Europe/Atlantis"), WEDNESDAY)
    assert stored() == before


def test_spr_029_no_schedule_to_change_before_activation(monkeypatch: pytest.MonkeyPatch):
    # Restores the flag after the test, so that no other test finds a passed check.
    monkeypatch.setattr(startup, "_passed_in_this_process", False)
    startup.run_startup_check()
    clock = FakeClock(MONDAY_MORNING)
    service = ConfigurationService(DomainWriteGateway(clock, InterestSettler()))
    token = issue_token(FormKind.CHANGE_SCHEDULE, clock)
    with pytest.raises(BankNotActivated):
        service.change_schedule(token, OLD, WEDNESDAYS, WEDNESDAY)
    assert not models.BankConfiguration.objects.exists()
    assert not models.RequestResult.objects.exists()


def test_tim_010_latest_completed_cycle(bank: ScheduledBank):
    assert BankStore().latest_completed_cycle_utc_ms() is None
    bank.settle(SUNDAY + WEEK)
    assert BankStore().latest_completed_cycle_utc_ms() == SUNDAY + WEEK
