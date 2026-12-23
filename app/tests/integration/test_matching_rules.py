"""Creating, editing and ending matching rules in the database (issue #86)."""

from dataclasses import replace
from datetime import date, time
from typing import Any

import pytest
from django.db import IntegrityError, transaction

from domain.bank import BankService
from domain.clock import FakeClock
from domain.configuration import ConfigurationService, NewBank
from domain.errors import (
    BudgetBelowDrawdown,
    EndNotInFuture,
    EnvelopeArchived,
    MatchingAlreadyActive,
    MatchingEnded,
    ProfileArchived,
    SummaryChanged,
    UnknownId,
)
from domain.gateway import PlannedOperation
from domain.interest import RatePeriod
from domain.ledger import CorrectionCategory, ItemType, MatchingReason, PlannedItem
from domain.matching import MatchingRule, MatchingTerms, TerminationReason
from domain.matching_rules import MatchingService
from domain.operations import LedgerService
from domain.requests import FormKind
from domain.schedule import Schedule, first_cycle_after
from persistence import models, startup
from persistence.bank import BankStore
from persistence.gateway import DomainWriteGateway
from persistence.ledger import LedgerStore
from persistence.request_tokens import issue_token

pytestmark = pytest.mark.django_db

# In Prague: Sunday 2026-10-18 at 15:00, and the ends of that day and of 2026-10-31.
NOW = 1_792_328_400_000
END_OF_TODAY = 1_792_360_800_000
END_OF_OCTOBER = 1_793_487_600_000

TODAY = date(2026, 10, 18)
OCTOBER = date(2026, 10, 31)
TERMS = MatchingTerms(50, 1_000, 100_000, OCTOBER)


class NothingDue:
    """The first cycle is a week away and no test here reaches it."""

    def settle_due(self, now_utc_ms: int) -> None:
        assert now_utc_ms < models.BankConfiguration.objects.get().next_cycle_scheduled_for


class NotActivated:
    def settle_due(self, now_utc_ms: int) -> None:
        pass


class Bank:
    """An activated bank with one child; calls the service with a new token each time."""

    def __init__(self) -> None:
        self.clock = FakeClock(NOW)
        schedule = Schedule("Europe/Prague", 7, time(12, 0))
        ConfigurationService(DomainWriteGateway(self.clock, NotActivated())).activate(
            self.token(FormKind.ACTIVATE),
            NewBank(schedule, RatePeriod.WEEK, 20),
            first_cycle_after(schedule, NOW).scheduled_for_utc_ms,
        )
        self.gateway = DomainWriteGateway(self.clock, NothingDue())
        self.service = MatchingService(self.gateway)
        self.bank_service = BankService(self.gateway)
        eva = self.bank_service.create_profile(self.token(FormKind.CREATE_PROFILE), "Eva")
        self.profile_id, self.envelope_id = eva.profile_id, eva.default_envelope_id

    def token(self, kind: FormKind) -> str:
        return issue_token(kind, self.clock)

    def create(self, terms: MatchingTerms = TERMS) -> str:
        return self.service.create(self.token(FormKind.CREATE_MATCHING), self.envelope_id, terms)

    def edit(self, matching_id: str, terms: MatchingTerms) -> None:
        """Edit the rule as it is stored now."""
        seen = BankStore().matching_rule(matching_id)
        token = self.token(FormKind.EDIT_MATCHING)
        self.service.edit(token, matching_id, seen.terms, seen.drawn_halers, terms)

    def end(self, matching_id: str) -> None:
        self.service.end(self.token(FormKind.END_MATCHING), matching_id)

    def draw(self, matching_id: str, halers: int) -> None:
        """Deposit twice the bonus and pay the bonus from the rule."""
        source = PlannedItem(
            self.envelope_id,
            ItemType.CHILD_DEPOSIT,
            2 * halers,
            matching_id=matching_id,
            matching_reason=MatchingReason.APPLIED,
        )
        bonus = PlannedItem(
            self.envelope_id,
            ItemType.MATCHING,
            halers,
            matching_id=matching_id,
            source_position=1,
        )
        self.gateway.execute_operation(
            FormKind.DEPOSIT,
            self.token(FormKind.DEPOSIT),
            lambda _: PlannedOperation([source, bonus]),
        )


@pytest.fixture
def bank(monkeypatch: pytest.MonkeyPatch) -> Bank:
    # Restores the flag after the test, so that no other test finds a passed check.
    monkeypatch.setattr(startup, "_passed_in_this_process", False)
    startup.run_startup_check()
    return Bank()


def stored() -> tuple[list[Any], ...]:
    tables = (models.MatchingRule, models.Operation, models.Item, models.RequestResult)
    return tuple(list(model.objects.order_by("pk").values()) for model in tables)


def rule(matching_id: str) -> MatchingRule:
    return BankStore().matching_rule(matching_id)


def set_zone(zone_id: str) -> None:
    models.BankConfiguration.objects.update(bank_zone_id=zone_id)


def test_opr_013_end_instant(bank: Bank):
    matching_id = bank.create()
    assert models.MatchingRule.objects.values().get() == {
        "matching_id": matching_id,
        "envelope_id": bank.envelope_id,
        "coefficient_hundredths": 50,
        "min_deposit_halers": 1_000,
        "total_budget_halers": 100_000,
        "expires_date": OCTOBER,
        "expires_at_utc_ms": 1_793_487_600_000,
        "termination_reason": None,
        "recognized_at_utc_ms": None,
        "created_at_utc_ms": NOW,
    }
    expected = MatchingRule(matching_id, bank.envelope_id, TERMS, END_OF_OCTOBER, 0, None)
    assert rule(matching_id) == expected
    assert BankStore().current_rule(bank.envelope_id) == expected


def test_opr_020_future_end(bank: Bank):
    today = replace(TERMS, expires_date=TODAY)
    before = stored()
    with pytest.raises(EndNotInFuture):
        bank.create(replace(TERMS, expires_date=date(2026, 10, 17)))
    bank.clock.set(END_OF_TODAY)
    with pytest.raises(EndNotInFuture):
        bank.create(today)
    assert stored() == before
    bank.clock.set(NOW)
    assert rule(bank.create(today)).expires_at_utc_ms == 1_792_360_800_000


def test_opr_014_no_limits(bank: Bank):
    matching_id = bank.create(MatchingTerms(50))
    row = models.MatchingRule.objects.get()
    assert (row.min_deposit_halers, row.total_budget_halers) == (0, None)
    assert (row.expires_date, row.expires_at_utc_ms) == (None, None)
    assert rule(matching_id).terms == MatchingTerms(50, 0, None, None)


def test_opr_021_active_rule_is_not_replaced(bank: Bank):
    first = bank.create()
    before = stored()
    with pytest.raises(MatchingAlreadyActive) as raised:
        bank.create(MatchingTerms(10))
    assert raised.value.matching_id == first
    assert stored() == before


def test_opr_021_expired_rule_does_not_block_a_new_one(bank: Bank):
    first = bank.create(replace(TERMS, expires_date=TODAY))
    bank.draw(first, 50_000)
    bank.clock.set(END_OF_TODAY)
    second = bank.create()

    assert second != first
    assert rule(second).drawn_halers == 0
    assert rule(first).drawn_halers == 50_000
    old = models.MatchingRule.objects.get(matching_id=first)
    assert (old.termination_reason, old.recognized_at_utc_ms) == ("expired", END_OF_TODAY)
    assert BankStore().current_rule(bank.envelope_id) == rule(second)


def test_opr_018_budget(bank: Bank):
    matching_id = bank.create()
    bank.draw(matching_id, 50_000)
    ledger = stored()[1:3]

    bank.edit(matching_id, replace(TERMS, budget_halers=150_000))
    edited = rule(matching_id)
    assert (edited.terms.budget_halers, edited.drawn_halers) == (150_000, 50_000)

    bank.edit(matching_id, replace(TERMS, budget_halers=None))
    assert rule(matching_id).terms.budget_halers is None

    # What was paid while there was no budget counts too.
    before = stored()
    with pytest.raises(BudgetBelowDrawdown) as raised:
        bank.edit(matching_id, replace(TERMS, budget_halers=40_000))
    assert raised.value.drawn_halers == 50_000
    assert stored() == before

    bank.edit(matching_id, replace(TERMS, budget_halers=50_000))
    row = models.MatchingRule.objects.get()
    assert (row.total_budget_halers, row.termination_reason) == (50_000, "exhausted")
    assert row.recognized_at_utc_ms == NOW
    assert stored()[1:3] == ledger


def test_opr_018_edit_keeps_the_end(bank: Bank):
    matching_id = bank.create()
    set_zone("America/New_York")
    edited = replace(TERMS, coefficient_hundredths=70)
    bank.edit(matching_id, edited)
    assert rule(matching_id).terms == edited
    assert rule(matching_id).expires_at_utc_ms == END_OF_OCTOBER

    bank.edit(matching_id, replace(edited, expires_date=TODAY))
    # Midnight in New York is 04:00 UTC.
    assert rule(matching_id).expires_at_utc_ms == 1_792_382_400_000

    bank.edit(matching_id, replace(edited, expires_date=None))
    assert rule(matching_id).expires_at_utc_ms is None


def test_opr_029_drawdown_changed_meanwhile(bank: Bank):
    matching_id = bank.create()
    token = bank.token(FormKind.EDIT_MATCHING)
    bank.draw(matching_id, 50_000)
    before = stored()
    with pytest.raises(SummaryChanged) as raised:
        bank.service.edit(token, matching_id, TERMS, 0, replace(TERMS, budget_halers=60_000))
    assert raised.value.current == rule(matching_id)
    assert rule(matching_id).drawn_halers == 50_000
    assert stored() == before


@pytest.mark.parametrize("reason", TerminationReason)
def test_opr_019_ended_rule_is_final(bank: Bank, reason: TerminationReason):
    matching_id = bank.create()
    BankStore().end_rule(matching_id, reason, NOW)
    before = stored()
    with pytest.raises(MatchingEnded) as raised:
        bank.edit(matching_id, MatchingTerms(10))
    assert raised.value.reason is reason
    with pytest.raises(MatchingEnded) as raised:
        bank.end(matching_id)
    assert raised.value.reason is reason
    assert stored() == before


def test_opr_019_clock_set_back_does_not_revive(bank: Bank):
    matching_id = bank.create(replace(TERMS, expires_date=TODAY))
    bank.clock.set(END_OF_TODAY)
    bank.end(matching_id)
    bank.clock.set(NOW)
    with pytest.raises(MatchingEnded) as raised:
        bank.edit(matching_id, TERMS)
    assert raised.value.reason is TerminationReason.EXPIRED
    row = models.MatchingRule.objects.get()
    assert (row.termination_reason, row.recognized_at_utc_ms) == ("expired", END_OF_TODAY)
    assert row.expires_at_utc_ms == END_OF_TODAY


def test_opr_019_end_by_parent(bank: Bank):
    matching_id = bank.create()
    bank.end(matching_id)
    row = models.MatchingRule.objects.get()
    assert (row.termination_reason, row.recognized_at_utc_ms) == ("disabledByParent", NOW)
    assert not models.Operation.objects.exists()


def test_opr_016_correction_does_not_return_budget(bank: Bank):
    matching_id = bank.create()
    bank.draw(matching_id, 50_000)
    LedgerService(bank.gateway).correct(
        bank.token(FormKind.CORRECTION),
        bank.envelope_id,
        -40_000,
        CorrectionCategory.BONUSES,
        "",
    )
    assert LedgerStore().envelope_metrics(bank.envelope_id).bonuses == 10_000
    assert rule(matching_id).drawn_halers == 50_000


def test_tim_018_create_matching_replay(bank: Bank):
    token = bank.token(FormKind.CREATE_MATCHING)
    first = bank.service.create(token, bank.envelope_id, TERMS)
    before = stored()
    # Whatever the repeated request says.
    assert bank.service.create(token, bank.envelope_id, MatchingTerms(0)) == first
    assert stored() == before
    assert models.MatchingRule.objects.count() == 1


def test_opr_024_no_matching_in_the_archive(bank: Bank):
    lego = bank.bank_service.create_envelope(
        bank.token(FormKind.CREATE_ENVELOPE),
        bank.profile_id,
        BankStore().envelope_settings(bank.envelope_id),
    )
    bank.bank_service.archive_envelope(bank.token(FormKind.ARCHIVE_ENVELOPE), lego, frozenset())
    with pytest.raises(EnvelopeArchived):
        bank.service.create(bank.token(FormKind.CREATE_MATCHING), lego, TERMS)
    bank.bank_service.archive_profile(
        bank.token(FormKind.ARCHIVE_PROFILE), bank.profile_id, frozenset()
    )
    with pytest.raises(ProfileArchived):
        bank.create()
    assert not models.MatchingRule.objects.exists()


def test_opr_019_current_rule_is_the_open_one_or_the_last(bank: Bank):
    store = BankStore()
    assert store.current_rule(bank.envelope_id) is None
    first = bank.create()
    bank.end(first)
    assert store.current_rule(bank.envelope_id) == rule(first)
    bank.clock.advance(1)
    second = bank.create()
    bank.end(second)
    assert store.current_rule(bank.envelope_id) == rule(second)
    # The open rule goes first even if the clock was set back before it was created.
    bank.clock.set(NOW - 1)
    third = bank.create()
    assert store.current_rule(bank.envelope_id) == rule(third)


def test_dat_010_store_refuses_unknown_and_ended_rules(bank: Bank):
    store = BankStore()
    ended = bank.create()
    bank.end(ended)
    for call in (
        lambda: store.matching_rule("x"),
        lambda: store.current_rule("x"),
        lambda: store.add_rule("x", TERMS, END_OF_OCTOBER, NOW),
        lambda: store.update_rule("x", TERMS, END_OF_OCTOBER),
        lambda: store.update_rule(ended, TERMS, END_OF_OCTOBER),
    ):
        with pytest.raises(UnknownId):
            call()


def test_opr_021_database_allows_one_open_rule(bank: Bank):
    bank.create()
    with pytest.raises(IntegrityError), transaction.atomic():
        BankStore().add_rule(bank.envelope_id, TERMS, END_OF_OCTOBER, NOW)


def test_dat_001_store_refuses_floats(bank: Bank):
    bad: Any = 1.5
    matching_id = bank.create()
    for terms in (
        replace(TERMS, coefficient_hundredths=bad),
        replace(TERMS, min_deposit_halers=bad),
        replace(TERMS, budget_halers=bad),
    ):
        with pytest.raises(TypeError):
            BankStore().update_rule(matching_id, terms, END_OF_OCTOBER)
    with pytest.raises(TypeError):
        BankStore().update_rule(matching_id, TERMS, bad)
    assert rule(matching_id).terms == TERMS
