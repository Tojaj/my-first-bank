"""Changing the global and individual interest rates in the database (issue #85)."""

from typing import Any

import pytest

from domain.clock import FakeClock
from domain.configuration import ConfigurationService
from domain.errors import (
    EnvelopeArchived,
    ProfileArchived,
    RateOutOfRange,
    SummaryChanged,
    UnknownId,
)
from domain.gateway import WriteGateway
from domain.requests import FormKind
from domain.schedule import NextCycle
from persistence.bank import BankStore
from persistence.models import BankConfiguration, Envelope, RequestResult
from tests.integration import test_settlement as settlement_tests
from tests.integration.test_settlement import DAY, MINUTE, SUNDAY, WEEK, balance, completed, rows

pytestmark = pytest.mark.django_db


class Bank(settlement_tests.Bank):
    """Eva's bank with 1 % per week, two minutes before its first cycle."""

    def __init__(self, gateway: WriteGateway, clock: FakeClock) -> None:
        super().__init__(gateway, clock)
        self.settings = ConfigurationService(gateway)

    def set_global(self, seen: int, units: int, confirmed: int = SUNDAY) -> None:
        token = self.token(FormKind.CHANGE_GLOBAL_RATE)
        self.settings.change_global_rate(token, seen, units, confirmed)

    def set_rate(
        self, envelope_id: str, seen: int | None, units: int | None, confirmed: int = SUNDAY
    ) -> None:
        """The parent sees the global rate as it is stored now."""
        seen_global = BankConfiguration.objects.get().global_rate_units
        token = self.token(FormKind.CHANGE_ENVELOPE_RATE)
        self.profiles.change_envelope_rate(
            token, envelope_id, seen, units, confirmed, seen_global_units=seen_global
        )


@pytest.fixture
def bank(activated_gateway: WriteGateway, activated_bank: FakeClock) -> Bank:
    return Bank(activated_gateway, activated_bank)


def stored() -> list[list[Any]]:
    models = (BankConfiguration, Envelope, RequestResult)
    return [list(model.objects.order_by("pk").values()) for model in models]


def rates(envelope_id: str) -> list[Any]:
    return rows(envelope_id, "rate_source_kind", "rate_units")


def test_tim_002_due_cycle_uses_the_old_rate(bank: Bank):
    bank.bonus(bank.savings, 100_000)
    bank.clock.set(SUNDAY + 2 * MINUTE)
    # The parent opened the form after the deadline and saw the next one.
    bank.set_global(100, 200, SUNDAY + WEEK)
    assert balance(bank.savings) == 101_000

    bank.settle(SUNDAY + WEEK)
    assert rows(bank.savings, "rate_units", "interest_halers") == [(100, 1_000), (200, 2_020)]


def test_tim_002_change_exactly_at_the_deadline(bank: Bank):
    lego = bank.create_envelope("Lego", 100_000)
    bank.bonus(bank.savings, 100_000)
    bank.clock.set(SUNDAY)
    bank.set_global(100, 200, SUNDAY + WEEK)
    bank.set_rate(lego, None, 300, SUNDAY + WEEK)
    assert rates(bank.savings) == rates(lego) == [("global", 100)]

    bank.settle(SUNDAY + WEEK)
    assert rates(bank.savings)[-1] == ("global", 200)
    assert rates(lego)[-1] == ("individual", 300)


def test_fr4_5_inherited_and_individual(bank: Bank):
    lego = bank.create_envelope("Lego")
    bike = bank.create_envelope("Bike")
    # A new envelope has no rate of its own.
    assert BankStore().envelope_rate(lego) is None
    bank.set_rate(lego, None, 200)
    bank.set_global(100, 150)
    assert (BankStore().envelope_rate(lego), BankStore().envelope_rate(bike)) == (200, None)
    bank.settle(SUNDAY)
    assert rates(lego) == [("individual", 200)]
    assert rates(bike) == rates(bank.savings) == [("global", 150)]

    bank.set_rate(lego, 200, None, SUNDAY + WEEK)
    bank.settle(SUNDAY + WEEK)
    assert rates(lego)[-1] == ("global", 150)


def test_tim_022_individual_zero_is_not_inherited(bank: Bank):
    bank.bonus(bank.savings, 100_000)
    bank.set_rate(bank.savings, None, 0)
    assert BankStore().envelope_rate(bank.savings) == 0
    bank.settle(SUNDAY)
    assert rates(bank.savings) == [("individual", 0)]
    assert balance(bank.savings) == 100_000


def test_opr_024_archived_envelope_rate_refused(bank: Bank):
    lego = bank.create_envelope("Lego")
    bank.profiles.archive_envelope(bank.token(FormKind.ARCHIVE_ENVELOPE), lego, frozenset())
    before = stored()
    with pytest.raises(EnvelopeArchived):
        bank.set_rate(lego, None, 200)
    assert stored() == before

    bank.set_global(100, 150)
    bank.profiles.restore_envelope(bank.token(FormKind.RESTORE_ENVELOPE), lego)
    bank.settle(SUNDAY)
    assert rates(lego) == [("global", 150)]


def test_opr_027_rate_in_an_archived_profile_refused(bank: Bank):
    token = bank.token(FormKind.ARCHIVE_PROFILE)
    bank.profiles.archive_profile(token, bank.eva.profile_id, frozenset())
    before = stored()
    with pytest.raises(ProfileArchived):
        bank.set_rate(bank.savings, None, 200)
    assert stored() == before


def test_opr_029_rate_changed_meanwhile(bank: Bank):
    bank.set_global(100, 150)
    bank.set_rate(bank.savings, None, 200)
    before = stored()
    with pytest.raises(SummaryChanged) as raised:
        bank.set_global(100, 300)
    assert raised.value.current == 150
    with pytest.raises(SummaryChanged) as raised:
        bank.set_rate(bank.savings, None, 300)
    assert raised.value.current == 200
    assert stored() == before


def test_opr_029_global_rate_changed_before_an_envelope_uses_it(bank: Bank):
    bank.set_rate(bank.savings, None, 200)
    token = bank.token(FormKind.CHANGE_ENVELOPE_RATE)
    bank.set_global(100, 500)
    before = stored()
    with pytest.raises(SummaryChanged) as raised:
        bank.profiles.change_envelope_rate(
            token, bank.savings, 200, None, SUNDAY, seen_global_units=100
        )
    assert raised.value.current == BankStore().configuration()
    assert stored() == before


def test_opr_029_first_date_has_passed(bank: Bank):
    bank.clock.set(SUNDAY - 1)
    bank.set_rate(bank.savings, None, 200)
    bank.clock.set(SUNDAY)
    actions = (
        lambda: bank.set_global(100, 300),
        lambda: bank.set_rate(bank.savings, 200, 300),
    )
    for action in actions:
        with pytest.raises(SummaryChanged) as raised:
            action()
        assert isinstance(raised.value.current, NextCycle)
        assert raised.value.current.scheduled_for_utc_ms == SUNDAY + WEEK
    # The due cycle is settled all the same (TIM-002); neither rate is stored.
    assert completed() == [SUNDAY]
    assert BankConfiguration.objects.get().global_rate_units == 100
    assert BankStore().envelope_rate(bank.savings) == 200


def test_tim_022_rate_range_of_the_period(bank: Bank):
    before = stored()
    with pytest.raises(RateOutOfRange):
        bank.set_global(100, 10_001)
    with pytest.raises(RateOutOfRange):
        bank.set_rate(bank.savings, None, 10_001)
    assert stored() == before

    bank.configure(rate_period="year")
    bank.set_global(100, 10_001)
    bank.set_rate(bank.savings, None, 10_001)
    assert BankConfiguration.objects.get().global_rate_units == 10_001
    assert BankStore().envelope_rate(bank.savings) == 10_001


def test_tim_022_unusual_and_late_increases_are_not_blocked(bank: Bank):
    bank.clock.set(SUNDAY - 2 * DAY)
    # Several changes in a row: there is no cooldown either.
    for seen, units in [(100, 500), (500, 10_000), (10_000, 0)]:
        bank.set_global(seen, units)
    assert BankConfiguration.objects.get().global_rate_units == 0


def test_tim_022_rate_must_be_an_integer(bank: Bank):
    before = stored()
    # Django would store 1.
    units: Any = 1.5
    with pytest.raises(TypeError, match="integer"):
        bank.set_global(100, units)
    with pytest.raises(TypeError, match="integer"):
        bank.set_rate(bank.savings, None, units)
    assert stored() == before


def test_dat_004_rate_of_an_unknown_envelope(bank: Bank):
    before = stored()
    with pytest.raises(UnknownId):
        bank.set_rate("x", None, 200)
    with pytest.raises(UnknownId):
        BankStore().envelope_rate("x")
    with pytest.raises(UnknownId):
        BankStore().set_envelope_rate("x", 200)
    assert stored() == before


def test_tim_018_repeated_change_keeps_a_newer_rate(bank: Bank):
    global_token = bank.token(FormKind.CHANGE_GLOBAL_RATE)
    token = bank.token(FormKind.CHANGE_ENVELOPE_RATE)
    for _ in range(2):
        bank.settings.change_global_rate(global_token, 100, 200, SUNDAY)
        bank.profiles.change_envelope_rate(
            token, bank.savings, None, 300, SUNDAY, seen_global_units=200
        )
        if BankStore().envelope_rate(bank.savings) == 300:
            bank.set_global(200, 250)
            bank.set_rate(bank.savings, 300, 350)
    assert BankConfiguration.objects.get().global_rate_units == 250
    assert BankStore().envelope_rate(bank.savings) == 350
