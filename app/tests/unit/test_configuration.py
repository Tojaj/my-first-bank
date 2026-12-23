"""Rules for the settings of the bank (issues #81 and #84), without a database."""

from dataclasses import replace
from datetime import date, time
from typing import Any

import pytest

from domain.bank_store import BankConfiguration
from domain.configuration import (
    DEFAULT_RATE_UNITS,
    DEFAULT_SCHEDULE_DAY,
    DEFAULT_SCHEDULE_TIME,
    ConfigurationService,
    NewBank,
)
from domain.errors import (
    BankAlreadyActivated,
    BankNotActivated,
    DomainError,
    RateOutOfRange,
    SummaryChanged,
    UnknownZone,
)
from domain.gateway import Change, WriteContext
from domain.interest import RatePeriod
from domain.requests import FormKind
from domain.schedule import NextCycle, Schedule
from tests.unit.test_bank import FakeBank

# Sunday 2026-07-12 at 17:58 and 18:00, and a week later, in Prague.
BEFORE_DEADLINE = 1_783_871_880_000
DEADLINE = 1_783_872_000_000
NEXT_DEADLINE = 1_784_476_800_000

SETTINGS = NewBank(Schedule("Europe/Prague", 7, time(18, 0)), RatePeriod.WEEK, 20)


class NewFakeBank(FakeBank):
    """A bank that is not activated yet, with a clock that the test can set."""

    def __init__(self) -> None:
        super().__init__()
        self.now = BEFORE_DEADLINE
        self.latest_completed: int | None = None

    def is_activated(self) -> bool:
        return self.stored is not None

    def add_configuration(self, configuration: BankConfiguration) -> None:
        self.stored = configuration

    def latest_completed_cycle_utc_ms(self) -> int | None:
        return self.latest_completed

    def update_schedule(self, schedule: Schedule, next_cycle: NextCycle) -> None:
        assert self.stored is not None
        self.stored = replace(self.stored, schedule=schedule, next_cycle=next_cycle)

    def execute_change(self, kind: FormKind, token: str, change: Change) -> dict[str, Any]:
        self.requests.append((kind, token))
        return change(WriteContext(now_utc_ms=self.now, ledger=self, bank=self))


@pytest.fixture
def bank() -> NewFakeBank:
    return NewFakeBank()


def cycle(day: date, scheduled_for_utc_ms: int) -> NextCycle:
    return NextCycle(day, time(18, 0), scheduled_for_utc_ms, "Europe/Prague", 7200)


def test_spr_030_whole_configuration_is_saved_at_once(bank: NewFakeBank):
    first = ConfigurationService(bank).activate("t", SETTINGS, DEADLINE)
    assert first == DEADLINE
    assert bank.requests == [(FormKind.ACTIVATE, "t")]
    assert bank.stored == BankConfiguration(
        schedule=SETTINGS.schedule,
        rate_period=RatePeriod.WEEK,
        global_rate_units=20,
        activated_at_utc_ms=BEFORE_DEADLINE,
        next_cycle=cycle(date(2026, 7, 12), DEADLINE),
    )


def test_tim_007_first_cycle_is_strictly_after_activation(bank: NewFakeBank):
    bank.now = DEADLINE
    assert ConfigurationService(bank).activate("t", SETTINGS, NEXT_DEADLINE) == NEXT_DEADLINE


@pytest.mark.parametrize("confirmed", [DEADLINE, NEXT_DEADLINE + 1])
def test_opr_029_another_first_cycle_needs_new_confirmation(bank: NewFakeBank, confirmed: int):
    bank.now = DEADLINE
    with pytest.raises(SummaryChanged) as raised:
        ConfigurationService(bank).activate("t", SETTINGS, confirmed)
    assert raised.value.current == cycle(date(2026, 7, 19), NEXT_DEADLINE)
    assert bank.stored is None


def test_spr_030_activated_bank_is_not_activated_again(bank: NewFakeBank):
    service = ConfigurationService(bank)
    service.activate("t", SETTINGS, DEADLINE)
    before = bank.stored
    # Said first, whatever else is wrong with the request.
    with pytest.raises(BankAlreadyActivated):
        service.activate("u", replace(SETTINGS, global_rate_units=-1), 1)
    assert bank.stored == before


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        (replace(SETTINGS, schedule=Schedule("Europe/Atlantis", 7, time(18, 0))), UnknownZone),
        (replace(SETTINGS, schedule=Schedule("UTC", 7, time(18, 0))), UnknownZone),
        (replace(SETTINGS, global_rate_units=-1), RateOutOfRange),
        (replace(SETTINGS, global_rate_units=10_001), RateOutOfRange),
        (NewBank(SETTINGS.schedule, RatePeriod.MONTH, 40_001), RateOutOfRange),
        (NewBank(SETTINGS.schedule, RatePeriod.YEAR, 520_001), RateOutOfRange),
    ],
)
def test_spr_030_invalid_values_are_refused(
    bank: NewFakeBank, settings: NewBank, error: type[DomainError]
):
    with pytest.raises(error):
        ConfigurationService(bank).activate("t", settings, DEADLINE)
    assert bank.stored is None


def test_tim_026_presets_of_the_wizard():
    assert (7, time(18, 0)) == (DEFAULT_SCHEDULE_DAY, DEFAULT_SCHEDULE_TIME)
    # Month and year start empty (SPR-030 point 3).
    assert DEFAULT_RATE_UNITS == {RatePeriod.WEEK: 20}


WEDNESDAYS = replace(SETTINGS.schedule, day=3)
# Wednesday 2026-07-15 at 18:00 in Prague.
WEDNESDAY = 1_784_131_200_000


@pytest.fixture
def activated(bank: NewFakeBank) -> NewFakeBank:
    ConfigurationService(bank).activate("t", SETTINGS, DEADLINE)
    bank.requests.clear()
    return bank


def test_tim_009_schedule_and_next_cycle_change_together(activated: NewFakeBank):
    before = activated.stored
    assert before is not None
    service = ConfigurationService(activated)
    assert service.change_schedule("u", SETTINGS.schedule, WEDNESDAYS, WEDNESDAY) == WEDNESDAY
    assert activated.requests == [(FormKind.CHANGE_SCHEDULE, "u")]
    assert activated.stored == replace(
        before, schedule=WEDNESDAYS, next_cycle=cycle(date(2026, 7, 15), WEDNESDAY)
    )


def test_tim_010_new_schedule_starts_after_the_boundary(activated: NewFakeBank):
    activated.latest_completed = WEDNESDAY
    with pytest.raises(SummaryChanged) as raised:
        ConfigurationService(activated).change_schedule(
            "u", SETTINGS.schedule, WEDNESDAYS, WEDNESDAY
        )
    assert raised.value.current == cycle(date(2026, 7, 22), WEDNESDAY + 7 * 86_400_000)
    assert activated.stored is not None
    assert activated.stored.schedule == SETTINGS.schedule


def test_sch_005_new_schedule_starts_after_activation(activated: NewFakeBank):
    """Also if the clock was set back before the first cycle: 7 days, to the Sunday before."""
    activated.now -= 7 * 86_400_000
    ConfigurationService(activated).change_schedule("u", SETTINGS.schedule, WEDNESDAYS, WEDNESDAY)
    assert activated.stored is not None
    assert activated.stored.next_cycle == cycle(date(2026, 7, 15), WEDNESDAY)


def test_opr_029_unseen_schedule_is_reported_first(activated: NewFakeBank):
    # Even if the request asks for what is stored already.
    with pytest.raises(SummaryChanged) as raised:
        ConfigurationService(activated).change_schedule("u", WEDNESDAYS, SETTINGS.schedule, 1)
    assert raised.value.current == SETTINGS.schedule


def test_tim_009_same_schedule_keeps_the_next_cycle(activated: NewFakeBank):
    before = activated.stored
    service = ConfigurationService(activated)
    assert service.change_schedule("u", SETTINGS.schedule, SETTINGS.schedule, 1) == DEADLINE
    assert activated.stored is before


def test_tim_001_new_zone_must_be_known(activated: NewFakeBank):
    before = activated.stored
    unknown = replace(SETTINGS.schedule, zone_id="Europe/Atlantis")
    with pytest.raises(UnknownZone):
        ConfigurationService(activated).change_schedule("u", SETTINGS.schedule, unknown, DEADLINE)
    assert activated.stored is before


def test_spr_029_schedule_change_needs_an_activated_bank(bank: NewFakeBank):
    with pytest.raises(BankNotActivated):
        ConfigurationService(bank).change_schedule("u", SETTINGS.schedule, WEDNESDAYS, WEDNESDAY)


@pytest.mark.parametrize("units", [0, 20, 10_000])
def test_fr4_5_only_the_global_rate_changes(activated: NewFakeBank, units: int):
    before = activated.stored
    assert before is not None
    ConfigurationService(activated).change_global_rate("t", 20, units, DEADLINE)
    assert activated.stored == replace(before, global_rate_units=units)
    assert activated.requests == [(FormKind.CHANGE_GLOBAL_RATE, "t")]


@pytest.mark.parametrize("period", list(RatePeriod))
def test_tim_022_rate_range_of_the_period(bank: NewFakeBank, period: RatePeriod):
    service = ConfigurationService(bank)
    service.activate("a", replace(SETTINGS, rate_period=period), DEADLINE)
    before = bank.stored
    for units in (-1, period.max_rate_units + 1):
        # Said before the changed summary, which would be confirmed in vain.
        with pytest.raises(RateOutOfRange) as raised:
            service.change_global_rate("t", 5, units, 1)
        assert (raised.value.units, raised.value.maximum) == (units, period.max_rate_units)
        assert bank.stored == before
    service.change_global_rate("t", 20, period.max_rate_units, DEADLINE)
    assert bank.stored is not None
    assert bank.stored.global_rate_units == period.max_rate_units


def test_opr_029_global_rate_changed_meanwhile(activated: NewFakeBank):
    before = activated.stored
    with pytest.raises(SummaryChanged) as raised:
        ConfigurationService(activated).change_global_rate("t", 19, 30, DEADLINE)
    assert raised.value.current == 20
    assert activated.stored == before


@pytest.mark.parametrize("confirmed", [DEADLINE - 1, DEADLINE + 1])
def test_opr_029_another_first_date_of_the_global_rate(activated: NewFakeBank, confirmed: int):
    before = activated.stored
    with pytest.raises(SummaryChanged) as raised:
        ConfigurationService(activated).change_global_rate("t", 20, 30, confirmed)
    assert raised.value.current == cycle(date(2026, 7, 12), DEADLINE)
    assert activated.stored == before


def test_spr_029_no_global_rate_before_activation(bank: NewFakeBank):
    with pytest.raises(BankNotActivated):
        ConfigurationService(bank).change_global_rate("t", 20, 30, DEADLINE)
    assert bank.stored is None
