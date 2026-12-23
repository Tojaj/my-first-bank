"""Due interest cycles in the database (issue #82)."""

import datetime
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from domain.bank import BankService, NewProfile
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.errors import InsufficientFunds, LedgerInconsistent
from domain.gateway import WriteGateway
from domain.ledger import PostedOperation, interest_operation_id
from domain.operations import LedgerService
from domain.requests import FormKind
from persistence import settlement
from persistence.ledger import LedgerStore
from persistence.models import (
    BankConfiguration,
    CompletedCycle,
    CompletedCycleRow,
    Envelope,
    Item,
    Operation,
)
from persistence.request_tokens import issue_token
from persistence.settlement import InterestSettler
from persistence.startup import StartupStatus, run_startup_check

pytestmark = pytest.mark.django_db

MINUTE = 60_000
DAY = 24 * 60 * MINUTE
WEEK = 7 * DAY
# The first cycle of `activated_bank`: Sunday 2026-07-12 18:00 in Prague.
SUNDAY = 1_783_872_000_000


class Bank:
    """A bank with 1 % per week and Eva, two minutes before its first cycle."""

    def __init__(self, gateway: WriteGateway, clock: FakeClock) -> None:
        self.clock = clock
        self.profiles = BankService(gateway)
        self.ledger = LedgerService(gateway)
        self.configure(global_rate_units=100)
        self.eva = self.create_profile("Eva")
        self.savings = self.eva.default_envelope_id

    def configure(self, **fields: Any) -> None:
        BankConfiguration.objects.update(**fields)

    def create_profile(self, name: str) -> NewProfile:
        return self.profiles.create_profile(self.token(FormKind.CREATE_PROFILE), name)

    def create_envelope(self, name: str, halers: int = 0, rate_units: int | None = None) -> str:
        envelope_id = self.profiles.create_envelope(
            self.token(FormKind.CREATE_ENVELOPE), self.eva.profile_id, EnvelopeSettings(name)
        )
        Envelope.objects.filter(id=envelope_id).update(custom_rate_units=rate_units)
        if halers:
            self.bonus(envelope_id, halers)
        return envelope_id

    def token(self, kind: FormKind) -> str:
        return issue_token(kind, self.clock)

    def bonus(self, envelope_id: str, halers: int) -> PostedOperation:
        return self.ledger.bonus(self.token(FormKind.BONUS), envelope_id, halers, "")

    def withdraw(self, envelope_id: str, halers: int) -> PostedOperation:
        return self.ledger.withdraw(self.token(FormKind.WITHDRAWAL), envelope_id, halers, "")

    def settle(self, now_utc_ms: int) -> None:
        self.clock.set(now_utc_ms)
        InterestSettler().settle_due(now_utc_ms)


@pytest.fixture
def bank(activated_gateway: WriteGateway, activated_bank: FakeClock) -> Bank:
    return Bank(activated_gateway, activated_bank)


def balance(envelope_id: str) -> int:
    return LedgerStore().envelope_balance(envelope_id)


def completed() -> list[int]:
    cycles = CompletedCycle.objects.order_by("scheduled_for")
    return list(cycles.values_list("scheduled_for", flat=True))


def rows(envelope_id: str, *fields: str) -> list[Any]:
    """The given fields of the envelope's rows, oldest cycle first."""
    found = CompletedCycleRow.objects.filter(envelope_id=envelope_id)
    return list(found.order_by("cycle__scheduled_for").values_list(*fields, flat=len(fields) == 1))


def next_cycle() -> int:
    return BankConfiguration.objects.get().next_cycle_scheduled_for


def stored() -> list[list[Any]]:
    models = (BankConfiguration, CompletedCycle, CompletedCycleRow, Operation, Item)
    return [list(model.objects.order_by("pk").values()) for model in models]


def test_tim_002_interest_before_a_late_deposit(bank: Bank):
    bank.bonus(bank.savings, 100_000)
    now = SUNDAY + 2 * MINUTE
    bank.clock.set(now)
    deposit = bank.bonus(bank.savings, 50_000)

    interest = LedgerStore().find_operation(interest_operation_id(str(SUNDAY)))
    assert interest is not None
    assert [item.delta_halers for item in interest.items] == [1_000]
    assert (interest.sequence, deposit.sequence) == (2, 3)
    assert balance(bank.savings) == 151_000

    row = CompletedCycleRow.objects.get()
    assert (row.cycle_id, row.child_id, row.envelope_id) == (
        str(SUNDAY),
        bank.eva.profile_id,
        bank.savings,
    )
    assert (row.base_halers, row.rate_units, row.rate_source_kind) == (100_000, 100, "global")
    assert (row.interest_halers, row.capped, row.carry_after) == (1_000, False, 0)


def test_tim_003_three_missed_weeks(bank: Bank):
    bank.bonus(bank.savings, 100_000)
    now = SUNDAY + 2 * WEEK + 5
    bank.settle(now)

    planned = [SUNDAY, SUNDAY + WEEK, SUNDAY + 2 * WEEK]
    assert completed() == planned
    assert rows(bank.savings, "interest_halers") == [1_000, 1_010, 1_020]
    assert rows(bank.savings, "carry_after")[-1] == 1_000
    assert balance(bank.savings) == 103_030
    assert set(CompletedCycle.objects.values_list("actual_processed_at_utc_ms", flat=True)) == {now}
    operations = Operation.objects.filter(operation_sequence__gt=1).order_by("operation_sequence")
    assert list(operations.values_list("operation_id", "posted_at_utc_ms")) == [
        (f"interest:{instant}", now) for instant in planned
    ]


def test_tim_010_eight_weeks_off(bank: Bank):
    bank.bonus(bank.savings, 100_000)
    bank.settle(SUNDAY + 7 * WEEK)
    assert rows(bank.savings, "interest_halers") == [
        1_000, 1_010, 1_020, 1_030, 1_041, 1_051, 1_061, 1_072,
    ]  # fmt: skip
    assert balance(bank.savings) == 108_285


def test_tim_003_zero_cycle(bank: Bank):
    bank.bonus(bank.savings, 49)
    bank.settle(SUNDAY + WEEK)
    assert completed() == [SUNDAY, SUNDAY + WEEK]
    assert Operation.objects.count() == 1

    bank.settle(SUNDAY + 2 * WEEK)
    assert rows(bank.savings, "interest_halers", "carry_after") == [
        (0, 4_900),
        (0, 9_800),
        (1, 4_700),
    ]
    interest = Operation.objects.get(operation_id=f"interest:{SUNDAY + 2 * WEEK}")
    assert interest.operation_sequence == 2


def test_tim_003_cycle_without_envelopes(activated_bank: FakeClock):
    InterestSettler().settle_due(SUNDAY)
    assert completed() == [SUNDAY]
    assert not CompletedCycleRow.objects.exists()
    assert not Operation.objects.exists()
    assert next_cycle() == SUNDAY + WEEK


@pytest.mark.django_db
def test_spr_029_nothing_to_settle_before_activation():
    InterestSettler().settle_due(SUNDAY)
    assert completed() == []


def test_tim_022_individual_rate(bank: Bank):
    bank.bonus(bank.savings, 100_000)
    none = bank.create_envelope("None", 100_000, rate_units=0)
    double = bank.create_envelope("Double", 100_000, rate_units=200)
    bank.settle(SUNDAY)

    fields = ("rate_source_kind", "rate_units", "interest_halers")
    assert rows(bank.savings, *fields) == [("global", 100, 1_000)]
    assert rows(none, *fields) == [("individual", 0, 0)]
    assert rows(double, *fields) == [("individual", 200, 2_000)]
    # One operation for all the interest of the cycle.
    assert Operation.objects.filter(operation_id__startswith="interest:").count() == 1
    assert set(
        Item.objects.filter(type="INTEREST").values_list("envelope_id", "balance_delta_halers")
    ) == {(bank.savings, 1_000), (double, 2_000)}


def test_tim_022_carry_across_cycles(bank: Bank):
    bank.configure(rate_period="year")
    bank.bonus(bank.savings, 40_000)
    bank.settle(SUNDAY)
    bank.settle(SUNDAY + WEEK)
    assert rows(bank.savings, "interest_halers") == [7, 8]


def test_tim_023_capped(bank: Bank):
    bank.bonus(bank.savings, 9_999_999_900)
    lego = bank.create_envelope("Lego", 100_000)
    bank.settle(SUNDAY)
    assert rows(bank.savings, "interest_halers", "capped") == [(99, True)]
    assert rows(lego, "interest_halers", "capped") == [(1_000, False)]

    # Full: the cycle is still completed, with no item for this envelope.
    bank.settle(SUNDAY + WEEK)
    assert rows(bank.savings, "interest_halers", "capped")[-1] == (0, True)
    assert rows(lego, "interest_halers")[-1] == 1_010


def test_opr_024_archived_gets_no_row(bank: Bank):
    lego = bank.create_envelope("Lego", 49)
    jan = bank.create_profile("Jan")
    bank.bonus(jan.default_envelope_id, 49)
    bank.settle(SUNDAY)

    bank.withdraw(lego, 49)
    bank.withdraw(jan.default_envelope_id, 49)
    bank.profiles.archive_envelope(bank.token(FormKind.ARCHIVE_ENVELOPE), lego, frozenset())
    bank.profiles.archive_profile(bank.token(FormKind.ARCHIVE_PROFILE), jan.profile_id, frozenset())
    bank.settle(SUNDAY + WEEK)
    assert CompletedCycleRow.objects.filter(cycle_id=str(SUNDAY + WEEK)).count() == 1

    bank.profiles.restore_envelope(bank.token(FormKind.RESTORE_ENVELOPE), lego)
    bank.profiles.restore_profile(bank.token(FormKind.RESTORE_PROFILE), jan.profile_id)
    bank.settle(SUNDAY + 2 * WEEK)
    for envelope_id in (lego, jan.default_envelope_id):
        assert rows(envelope_id, "cycle_id", "carry_after") == [
            (str(SUNDAY), 4_900),
            (str(SUNDAY + 2 * WEEK), 4_900),
        ]


def test_tim_002_due_exactly_now(bank: Bank):
    bank.settle(SUNDAY - 1)
    assert completed() == []
    bank.settle(SUNDAY)
    assert completed() == [SUNDAY]


def test_tim_007_envelope_created_at_the_due_instant(bank: Bank):
    bank.clock.set(SUNDAY)
    lego = bank.create_envelope("Lego", 100_000)
    assert rows(lego, "cycle_id") == []
    bank.settle(SUNDAY + WEEK)
    assert rows(lego, "interest_halers") == [1_000]


def test_tim_010_clock_set_back(bank: Bank):
    bank.settle(SUNDAY)
    bank.clock.set(SUNDAY - 2 * DAY)
    bank.bonus(bank.savings, 100_000)
    assert balance(bank.savings) == 100_000

    bank.settle(SUNDAY)
    assert completed() == [SUNDAY]
    assert next_cycle() == SUNDAY + WEEK
    bank.settle(SUNDAY + WEEK)
    assert completed() == [SUNDAY, SUNDAY + WEEK]


@pytest.mark.parametrize("weeks_back", [0, 1])
def test_tim_010_next_cycle_must_follow_the_latest_completed(bank: Bank, weeks_back: int):
    bank.settle(SUNDAY + WEEK)
    bank.configure(next_cycle_scheduled_for=SUNDAY + WEEK - weeks_back * WEEK)
    before = stored()
    with pytest.raises(LedgerInconsistent) as caught:
        bank.bonus(bank.savings, 100)
    assert caught.value.cycle_id == str(next_cycle())
    assert stored() == before


def test_tim_010_wrong_next_cycle_is_refused_before_it_is_due(bank: Bank):
    bank.settle(SUNDAY)
    bank.configure(next_cycle_scheduled_for=SUNDAY)
    bank.clock.set(SUNDAY - 2 * DAY)
    before = stored()
    with pytest.raises(LedgerInconsistent) as caught:
        bank.bonus(bank.savings, 100)
    assert caught.value.cycle_id == str(next_cycle())
    assert stored() == before


def test_tim_002_settled_cycles_survive_a_refused_write(bank: Bank):
    bank.bonus(bank.savings, 100_000)
    bank.clock.set(SUNDAY)
    with pytest.raises(InsufficientFunds):
        bank.withdraw(bank.savings, 101_001)
    assert completed() == [SUNDAY]
    assert balance(bank.savings) == 101_000


def test_tim_017_failure_leaves_no_trace(bank: Bank, monkeypatch: pytest.MonkeyPatch):
    bank.bonus(bank.savings, 100_000)

    def failing(schedule: Any, cycle: Any) -> Any:
        if cycle.scheduled_for_utc_ms == SUNDAY + WEEK:
            # The interest of the second cycle is posted, but not committed.
            assert balance(bank.savings) == 102_010
            raise RuntimeError("crash")
        return following(schedule, cycle)

    following = settlement.following_cycle
    with monkeypatch.context() as patch:
        patch.setattr(settlement, "following_cycle", failing)
        with pytest.raises(RuntimeError, match="crash"):
            bank.settle(SUNDAY + 2 * WEEK)
    assert completed() == [SUNDAY]
    assert next_cycle() == SUNDAY + WEEK
    assert balance(bank.savings) == 101_000
    assert CompletedCycleRow.objects.count() == 1

    bank.settle(SUNDAY + 2 * WEEK)
    assert completed() == [SUNDAY, SUNDAY + WEEK, SUNDAY + 2 * WEEK]
    assert balance(bank.savings) == 103_030


def test_tim_017_settling_again_does_nothing(bank: Bank):
    bank.bonus(bank.savings, 100_000)
    bank.settle(SUNDAY)
    before = stored()
    bank.settle(SUNDAY)
    bank.settle(SUNDAY + WEEK - 1)
    assert stored() == before


def test_tim_017_next_cycle_is_stored_completely(bank: Bank):
    # 2026-10-25 is the Sunday on which Prague returns to winter time.
    bank.settle(SUNDAY + 14 * WEEK)
    configuration = BankConfiguration.objects.get()
    assert (
        configuration.next_cycle_requested_local_date,
        configuration.next_cycle_requested_local_time,
        configuration.next_cycle_scheduled_for,
        configuration.next_cycle_zone_id,
        configuration.next_cycle_utc_offset_seconds,
    ) == (
        datetime.date(2026, 10, 25),
        datetime.time(18, 0),
        SUNDAY + 15 * WEEK + 60 * MINUTE,
        "Europe/Prague",
        3_600,
    )


def test_tim_020_stored_instant_is_binding(bank: Bank):
    # Stored under older zone rules, an hour later than today's rules would give.
    frozen = SUNDAY + 60 * MINUTE
    bank.configure(next_cycle_scheduled_for=frozen)
    bank.settle(frozen - 1)
    assert completed() == []
    bank.settle(frozen)
    assert completed() == [frozen]
    assert next_cycle() == SUNDAY + WEEK


def test_dat_012_startup_check_passes_after_settlement(bank: Bank):
    bank.bonus(bank.savings, 100_000)
    bank.create_envelope("Zero", 49)
    bank.settle(SUNDAY + 2 * WEEK)
    assert run_startup_check().status is StartupStatus.PASSED


def test_tim_024_reads_do_not_grow_with_envelopes(bank: Bank):
    """Zero interest, because posting an operation reads each of its envelopes."""

    def queries(now_utc_ms: int) -> int:
        with CaptureQueriesContext(connection) as captured:
            bank.settle(now_utc_ms)
        return len(captured)

    one = queries(SUNDAY)
    for name in ("Lego", "Bike", "Trip"):
        bank.create_envelope(name)
    assert queries(SUNDAY + WEEK) == one
    assert CompletedCycleRow.objects.count() == 1 + 4
