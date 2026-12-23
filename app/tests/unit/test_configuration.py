"""Rules for the first activation of the bank (issue #81), without a database."""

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
        self.stored: BankConfiguration | None = None

    def is_activated(self) -> bool:
        return self.stored is not None

    def configuration(self) -> BankConfiguration | None:
        return self.stored

    def add_configuration(self, configuration: BankConfiguration) -> None:
        self.stored = configuration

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
