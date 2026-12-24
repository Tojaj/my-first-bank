"""Matching bonuses of a child's deposit in the database (issue #87)."""

from typing import Any

import pytest

from domain.bank_store import EnvelopeSettings
from domain.deposits import DepositLine, DepositPart
from domain.errors import (
    AllocationExceedsTotal,
    AmountOutOfRangeError,
    DomainError,
    EnvelopeArchived,
    EnvelopeOfAnotherProfile,
    MoneyLimitExceeded,
    SummaryChanged,
    TextLengthError,
    UnknownId,
)
from domain.ledger import CorrectionCategory, ItemType, MatchingReason, PostedOperation
from domain.matching import MatchingTerms, TerminationReason
from domain.money import MAX_MONEY_HALERS
from domain.operations import DepositPreviewLine, LedgerService
from domain.requests import FormKind
from persistence import startup
from persistence.bank import BankStore
from persistence.ledger import LedgerStore
from persistence.models import Item, Operation
from tests.integration.test_matching_rules import END_OF_TODAY, TODAY, Bank

pytestmark = pytest.mark.django_db

SAMPLE = MatchingTerms(100, min_deposit_halers=10_000, budget_halers=100_000)


class MatchedBank(Bank):
    """Also has Lego. A deposit is confirmed with the summary that is current, if none is given."""

    def __init__(self) -> None:
        super().__init__()
        self.ledger_service = LedgerService(self.gateway)
        self.savings = self.envelope_id
        self.lego = self.bank_service.create_envelope(
            self.token(FormKind.CREATE_ENVELOPE), self.profile_id, EnvelopeSettings("Lego")
        )

    def add_rule(self, envelope_id: str, terms: MatchingTerms = SAMPLE) -> str:
        return self.service.create(self.token(FormKind.CREATE_MATCHING), envelope_id, terms)

    def summary(self, total: int, *parts: tuple[str, int]) -> Any:
        """The lines that a parent would be asked to confirm now."""
        with pytest.raises(SummaryChanged) as raised:
            self.deposit(total, *parts, confirmed=())
        return raised.value.current

    def preview(
        self, total: int, *parts: tuple[str, int], note: str = ""
    ) -> tuple[DepositPreviewLine, ...]:
        return self.ledger_service.preview_deposit(
            self.profile_id, total, [DepositPart(*part) for part in parts], note
        )

    def deposit(
        self,
        total: int,
        *parts: tuple[str, int],
        confirmed: tuple[DepositLine, ...] | None = None,
        token: str | None = None,
    ) -> PostedOperation:
        return self.ledger_service.deposit(
            token or self.token(FormKind.DEPOSIT),
            self.profile_id,
            total,
            [DepositPart(*part) for part in parts],
            "Birthday",
            self.summary(total, *parts) if confirmed is None else confirmed,
        )

    def deposit_to_lego(self, halers: int) -> PostedOperation:
        return self.deposit(halers, (self.lego, halers))


@pytest.fixture
def bank(monkeypatch: pytest.MonkeyPatch) -> MatchedBank:
    # Restores the flag after the test, so that no other test finds a passed check.
    monkeypatch.setattr(startup, "_passed_in_this_process", False)
    startup.run_startup_check()
    return MatchedBank()


def items(operation: PostedOperation) -> list[tuple[Any, ...]]:
    assert LedgerStore().find_operation(operation.operation_id) == operation
    return [
        (item.envelope_id, item.type, item.delta_halers, item.matching_reason)
        for item in operation.items
    ]


def reasons(operation: PostedOperation) -> list[MatchingReason | None]:
    return [item.matching_reason for item in operation.items if item.type is not ItemType.MATCHING]


def balance(envelope_id: str) -> int:
    return LedgerStore().envelope_balance(envelope_id)


def state(matching_id: str) -> tuple[int, TerminationReason | None]:
    """What the rule has paid and how it ended."""
    rule = BankStore().matching_rule(matching_id)
    return rule.drawn_halers, rule.termination_reason


def test_opr_017_sample_matching_1(bank: MatchedBank):
    rule = bank.add_rule(bank.lego)
    operation = bank.deposit_to_lego(60_000)

    assert items(operation) == [
        (bank.lego, ItemType.CHILD_DEPOSIT, 60_000, MatchingReason.APPLIED),
        (bank.lego, ItemType.MATCHING, 60_000, None),
    ]
    assert [item.note for item in operation.items] == ["Birthday", ""]
    assert balance(bank.lego) == 120_000
    assert state(rule) == (60_000, None)


def test_opr_017_sample_matching_2(bank: MatchedBank):
    rule = bank.add_rule(bank.lego)
    operation = bank.deposit_to_lego(150_000)

    assert items(operation) == [
        (bank.lego, ItemType.CHILD_DEPOSIT, 150_000, MatchingReason.CAPPED),
        (bank.lego, ItemType.MATCHING, 100_000, None),
    ]
    assert balance(bank.lego) == 250_000
    assert state(rule) == (100_000, TerminationReason.EXHAUSTED)


def test_opr_017_envelope_without_a_rule_stores_no_matching(bank: MatchedBank):
    [item] = bank.deposit_to_lego(100).items
    assert (item.matching_id, item.matching_reason) == (None, None)


def test_opr_010_minimum_per_envelope(bank: MatchedBank):
    rule = bank.add_rule(bank.lego, MatchingTerms(100, min_deposit_halers=50_000))
    operation = bank.deposit(100_000, (bank.lego, 20_000))
    assert items(operation) == [
        (bank.lego, ItemType.CHILD_DEPOSIT, 20_000, MatchingReason.BELOW_MINIMUM),
        (bank.savings, ItemType.CHILD_DEPOSIT, 80_000, None),
    ]
    assert state(rule) == (0, None)


def test_opr_010_merged_parts(bank: MatchedBank):
    bank.add_rule(bank.lego, MatchingTerms(100, min_deposit_halers=50_000))
    for halers in (30_000, 20_000):
        assert reasons(bank.deposit_to_lego(halers)) == [MatchingReason.BELOW_MINIMUM]
    assert balance(bank.lego) == 50_000

    bank.deposit(50_000, (bank.lego, 30_000), (bank.lego, 20_000))
    assert balance(bank.lego) == 150_000


def test_opr_012_merged_before_rounding(bank: MatchedBank):
    bank.add_rule(bank.lego, MatchingTerms(50))
    bank.deposit(2, (bank.lego, 1), (bank.lego, 1))
    assert balance(bank.lego) == 3


def test_opr_001_remainder_is_matched(bank: MatchedBank):
    bank.add_rule(bank.savings, MatchingTerms(100, min_deposit_halers=70_000))
    bank.deposit(100_000, (bank.savings, 20_000), (bank.lego, 30_000))
    assert balance(bank.savings) == 140_000


def test_opr_013_expired_since_the_summary(bank: MatchedBank):
    rule = bank.add_rule(bank.lego, MatchingTerms(100, expires_date=TODAY))
    with_bonus = bank.summary(100, (bank.lego, 100))
    assert with_bonus == (DepositLine(bank.lego, 100, bonus_halers=100),)

    bank.clock.advance(END_OF_TODAY - bank.clock.now_utc_ms())
    with pytest.raises(SummaryChanged) as raised:
        bank.deposit(100, (bank.lego, 100), confirmed=with_bonus)
    without_bonus = (DepositLine(bank.lego, 100),)
    assert raised.value.current == without_bonus
    assert not Item.objects.exists()
    assert state(rule) == (0, None)

    operation = bank.deposit(100, (bank.lego, 100), confirmed=without_bonus)
    assert items(operation) == [
        (bank.lego, ItemType.CHILD_DEPOSIT, 100, MatchingReason.EXPIRED),
    ]
    assert state(rule) == (0, TerminationReason.EXPIRED)
    assert reasons(bank.deposit_to_lego(100)) == [MatchingReason.INACTIVE]


def test_dat_011_reason_alone_needs_no_confirmation(bank: MatchedBank):
    rule = bank.add_rule(bank.lego)
    seen = bank.summary(100, (bank.lego, 100))
    bank.end(rule)
    operation = bank.deposit(100, (bank.lego, 100), confirmed=seen)
    assert reasons(operation) == [MatchingReason.INACTIVE]


def test_opr_016_refused_deposit_draws_nothing(bank: MatchedBank):
    # The bonus would also exhaust the budget.
    rule = bank.add_rule(bank.lego, MatchingTerms(100, budget_halers=100))
    bank.ledger_service.bonus(
        bank.token(FormKind.BONUS), bank.lego, MAX_MONEY_HALERS - 199, "almost full"
    )
    confirmed = (DepositLine(bank.lego, 100, bonus_halers=100),)
    with pytest.raises(MoneyLimitExceeded):
        bank.deposit(100, (bank.lego, 100), confirmed=confirmed)
    assert Operation.objects.count() == 1
    assert state(rule) == (0, None)

    # One haler less fits.
    bank.deposit(99, (bank.lego, 99))
    assert balance(bank.lego) == MAX_MONEY_HALERS - 1


def test_opr_016_replay_draws_once(bank: MatchedBank):
    rule = bank.add_rule(bank.lego)
    token = bank.token(FormKind.DEPOSIT)
    confirmed = bank.summary(150_000, (bank.lego, 150_000))
    # The first one ends the rule, which the second must not try again.
    first, second = (
        bank.deposit(150_000, (bank.lego, 150_000), confirmed=confirmed, token=token)
        for _ in range(2)
    )
    assert first == second
    assert balance(bank.lego) == 250_000
    assert state(rule) == (100_000, TerminationReason.EXHAUSTED)


def test_opr_017_two_envelopes_with_rules(bank: MatchedBank):
    lego_rule = bank.add_rule(bank.lego, MatchingTerms(100))
    savings_rule = bank.add_rule(bank.savings, MatchingTerms(50))
    lego, lego_bonus, savings, savings_bonus = bank.deposit(100, (bank.lego, 40)).items

    assert (lego_bonus.envelope_id, lego_bonus.delta_halers) == (bank.lego, 40)
    assert (savings_bonus.envelope_id, savings_bonus.delta_halers) == (bank.savings, 30)
    assert lego_bonus.source_deposit_item_id == lego.item_id
    assert savings_bonus.source_deposit_item_id == savings.item_id
    assert lego.matching_id == lego_bonus.matching_id == lego_rule
    assert savings.matching_id == savings_bonus.matching_id == savings_rule


def test_opr_006_other_operations_are_not_matched(bank: MatchedBank):
    rule = bank.add_rule(bank.lego, MatchingTerms(100))
    service, token = bank.ledger_service, bank.token
    service.bonus(token(FormKind.BONUS), bank.savings, 100, "")
    service.bonus(token(FormKind.BONUS), bank.lego, 100, "")
    service.transfer(token(FormKind.TRANSFER), bank.savings, bank.lego, 100)
    service.correct(token(FormKind.CORRECTION), bank.lego, 100, CorrectionCategory.OWN_DEPOSITS, "")
    assert balance(bank.lego) == 300
    assert not Item.objects.filter(matching_id__isnull=False).exists()
    assert state(rule) == (0, None)


def test_opr_025_restored_envelope(bank: MatchedBank):
    rule = bank.add_rule(bank.lego)
    bank.bank_service.archive_envelope(
        bank.token(FormKind.ARCHIVE_ENVELOPE), bank.lego, frozenset({rule})
    )
    bank.bank_service.restore_envelope(bank.token(FormKind.RESTORE_ENVELOPE), bank.lego)

    assert reasons(bank.deposit_to_lego(60_000)) == [MatchingReason.INACTIVE]
    assert balance(bank.lego) == 60_000
    assert state(rule) == (0, TerminationReason.ARCHIVED_ENVELOPE)


def test_opr_017_new_rule_after_an_ended_one(bank: MatchedBank):
    first = bank.add_rule(bank.lego)
    bank.end(first)
    second = bank.add_rule(bank.lego)
    operation = bank.deposit_to_lego(60_000)
    assert {item.matching_id for item in operation.items} == {second}
    assert (state(first)[0], state(second)[0]) == (0, 60_000)


# The summary before saving


def impact(operation: PostedOperation) -> dict[str, tuple[Any, ...]]:
    """For each envelope the deposit, its bonus, the rule and its reason."""
    bonuses = {
        item.source_deposit_item_id: item.delta_halers
        for item in operation.items
        if item.type is ItemType.MATCHING
    }
    return {
        item.envelope_id: (
            item.delta_halers,
            bonuses.get(item.item_id, 0),
            item.matching_id,
            item.matching_reason,
        )
        for item in operation.items
        if item.type is ItemType.CHILD_DEPOSIT
    }


def test_dat_011_preview_equals_the_posting(bank: MatchedBank):
    """One deposit after another through every outcome; each preview is what is then posted."""
    lego, savings = bank.lego, bank.savings

    def check(total: int, *parts: tuple[str, int]) -> MatchingReason | None:
        """Return the reason of the first line."""
        before = Operation.objects.count()
        preview = bank.preview(total, *parts)
        assert Operation.objects.count() == before
        assert [each.old_balance_halers for each in preview] == [
            balance(each.line.envelope_id) for each in preview
        ]
        posted = bank.deposit(total, *parts, confirmed=tuple(each.line for each in preview))
        assert {
            each.line.envelope_id: (
                each.line.amount_halers,
                each.line.bonus_halers,
                each.outcome and each.outcome.matching_id,
                each.outcome and each.outcome.reason,
            )
            for each in preview
        } == impact(posted)
        assert [each.new_balance_halers for each in preview] == [
            balance(each.line.envelope_id) for each in preview
        ]
        return preview[0].outcome and preview[0].outcome.reason

    assert check(100) is None
    assert check(100_000, (lego, 30_000), (savings, 20_000), (lego, 10_000)) is None
    rule = bank.add_rule(lego)
    assert check(100_000, (lego, 9_999)) is MatchingReason.BELOW_MINIMUM
    assert check(60_000, (lego, 60_000)) is MatchingReason.APPLIED
    assert check(60_000, (lego, 50_000), (savings, 0)) is MatchingReason.CAPPED
    assert state(rule) == (100_000, TerminationReason.EXHAUSTED)
    assert check(60_000, (lego, 60_000)) is MatchingReason.INACTIVE
    bank.add_rule(lego, MatchingTerms(1, expires_date=TODAY))
    assert check(1, (lego, 1)) is MatchingReason.ZERO_NO_ITEM
    bank.clock.advance(END_OF_TODAY - bank.clock.now_utc_ms())
    assert check(100, (lego, 100)) is MatchingReason.EXPIRED
    assert check(100, (lego, 100)) is MatchingReason.INACTIVE


def test_opr_001_preview_shows_the_remainder_and_the_rule(bank: MatchedBank):
    bank.add_rule(bank.lego)
    lego, savings = bank.preview(100_000, (bank.lego, 30_000), (bank.savings, 20_000))
    assert lego.rule is not None
    assert lego.rule.terms == SAMPLE
    assert lego.line == DepositLine(bank.lego, 30_000, bonus_halers=30_000)
    assert savings.line == DepositLine(bank.savings, 70_000, remainder_halers=50_000)
    assert (savings.rule, savings.outcome) == (None, None)


def test_dat_011_preview_refuses_what_the_deposit_refuses(bank: MatchedBank):
    other = bank.bank_service.create_profile(bank.token(FormKind.CREATE_PROFILE), "Jan")
    old = bank.bank_service.create_envelope(
        bank.token(FormKind.CREATE_ENVELOPE), bank.profile_id, EnvelopeSettings("Old")
    )
    bank.bank_service.archive_envelope(bank.token(FormKind.ARCHIVE_ENVELOPE), old, frozenset())
    bank.ledger_service.bonus(bank.token(FormKind.BONUS), bank.lego, MAX_MONEY_HALERS - 199, "")
    bank.add_rule(bank.lego, MatchingTerms(100))
    before = Operation.objects.count()

    refused: list[tuple[type[DomainError], int, list[tuple[str, int]]]] = [
        (AllocationExceedsTotal, 100, [(bank.savings, 60), (bank.lego, 50)]),
        (AmountOutOfRangeError, 0, []),
        (AmountOutOfRangeError, 100, [(bank.lego, -1)]),
        (EnvelopeOfAnotherProfile, 100, [(other.default_envelope_id, 100)]),
        (EnvelopeArchived, 100, [(old, 100)]),
        # Only together with its bonus.
        (MoneyLimitExceeded, 100, [(bank.lego, 100)]),
        (UnknownId, 100, [("unknown", 100)]),
    ]
    for error, total, parts in refused:
        with pytest.raises(error):
            bank.preview(total, *parts)
        with pytest.raises(error):
            bank.deposit(total, *parts, confirmed=())
    with pytest.raises(TextLengthError):
        bank.preview(100, note="x" * 10_000)
    assert Operation.objects.count() == before
