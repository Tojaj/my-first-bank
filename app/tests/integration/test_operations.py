"""Operations of a parent posted to the database (issues #42 and #44)."""

from typing import Any

import pytest

from domain.bank import BankService, NewProfile
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.deposits import DepositLine, DepositPart
from domain.errors import (
    AllocationExceedsTotal,
    AmountOutOfRangeError,
    EnvelopeArchived,
    EnvelopeOfAnotherProfile,
    InsufficientFunds,
    InvalidTransfer,
    MoneyLimitExceeded,
    ReferenceToAnotherEnvelope,
    SummaryChanged,
    UnknownId,
    ZeroAmountError,
)
from domain.gateway import PlannedOperation, WriteGateway
from domain.ledger import CorrectionCategory, ItemType, Metrics, PlannedItem, PostedOperation
from domain.money import MAX_MONEY_HALERS
from domain.operations import LedgerService
from domain.requests import FormKind
from persistence.ledger import LedgerStore
from persistence.models import Item, Operation, RequestResult
from persistence.request_tokens import issue_token

pytestmark = pytest.mark.django_db


class Bank:
    """Eva with her default envelope and Lego; each call uses a new token."""

    def __init__(self, gateway: WriteGateway, clock: FakeClock) -> None:
        self.clock = clock
        self.bank = BankService(gateway)
        self.service = LedgerService(gateway)
        self.eva = self.create_profile("Eva")
        self.savings = self.eva.default_envelope_id
        self.lego = self.bank.create_envelope(
            self.token(FormKind.CREATE_ENVELOPE), self.eva.profile_id, EnvelopeSettings("Lego")
        )

    def token(self, kind: FormKind = FormKind.DEPOSIT) -> str:
        return issue_token(kind, self.clock)

    def create_profile(self, name: str) -> NewProfile:
        return self.bank.create_profile(self.token(FormKind.CREATE_PROFILE), name)

    def deposit(
        self, total: int, *parts: DepositPart, confirmed: list[DepositLine], note: str = ""
    ) -> PostedOperation:
        return self.service.deposit(
            self.token(), self.eva.profile_id, total, parts, note, confirmed
        )

    def deposit_to_savings(self, total: int) -> PostedOperation:
        return self.deposit(total, confirmed=[DepositLine(self.savings, total, total)])


@pytest.fixture
def bank(activated_gateway: WriteGateway, activated_bank: FakeClock) -> Bank:
    return Bank(activated_gateway, activated_bank)


def stored() -> tuple[list[Any], ...]:
    return tuple(list(model.objects.order_by("pk").values()) for model in (Operation, Item))


def own_deposits(halers: int) -> Metrics:
    return Metrics(halers, 0, 0, 0, 0, 0)


def test_dat_010_split_deposit_is_one_operation(bank: Bank):
    operation = bank.deposit(
        100_000,
        DepositPart(bank.lego, 30_000),
        confirmed=[DepositLine(bank.lego, 30_000), DepositLine(bank.savings, 70_000, 70_000)],
        note="Birthday",
    )

    assert Operation.objects.get().operation_id == operation.operation_id
    assert [
        (item.envelope_id, item.type, item.delta_halers, item.note) for item in operation.items
    ] == [
        (bank.lego, ItemType.CHILD_DEPOSIT, 30_000, "Birthday"),
        (bank.savings, ItemType.CHILD_DEPOSIT, 70_000, "Birthday"),
    ]
    ledger = LedgerStore()
    assert ledger.find_operation(operation.operation_id) == operation
    assert ledger.envelope_balance(bank.lego) == 30_000
    assert ledger.envelope_balance(bank.savings) == 70_000
    # The remainder is own money too, and is not counted twice (OPR-001 point 3).
    assert ledger.child_metrics(bank.eva.profile_id) == own_deposits(100_000)


def test_opr_022_remainder_follows_renamed_default(bank: Bank):
    bank.bank.edit_envelope(
        bank.token(FormKind.EDIT_ENVELOPE),
        bank.savings,
        seen=EnvelopeSettings("Savings"),
        settings=EnvelopeSettings("Piggy bank"),
    )
    # Now the only envelope with the original name.
    bank.bank.edit_envelope(
        bank.token(FormKind.EDIT_ENVELOPE),
        bank.lego,
        seen=EnvelopeSettings("Lego"),
        settings=EnvelopeSettings("Savings"),
    )

    operation = bank.deposit_to_savings(100)

    assert [(item.envelope_id, item.envelope_name_at_time) for item in operation.items] == [
        (bank.savings, "Piggy bank")
    ]


def test_dat_011_changed_summary_posts_nothing(bank: Bank):
    before = stored()
    with pytest.raises(SummaryChanged) as raised:
        bank.deposit(
            100, DepositPart(bank.lego, 30), confirmed=[DepositLine(bank.savings, 100, 100)]
        )
    assert raised.value.current == (
        DepositLine(bank.lego, 30),
        DepositLine(bank.savings, 70, 70),
    )
    assert stored() == before == ([], [])


def test_dat_010_two_equal_deposits_are_two_operations(bank: Bank):
    first, second = bank.deposit_to_savings(100), bank.deposit_to_savings(100)
    assert first.operation_id != second.operation_id
    assert Operation.objects.count() == 2
    assert LedgerStore().envelope_balance(bank.savings) == 200


def test_tim_018_repeated_deposit_returns_the_first_result(bank: Bank):
    token = bank.token()
    confirmed = [DepositLine(bank.savings, 100, 100)]
    first = bank.service.deposit(token, bank.eva.profile_id, 100, [], "", confirmed)
    # Even an invalid total: the new input of a repeated request is not looked at.
    assert bank.service.deposit(token, bank.eva.profile_id, 0, [], "", []) == first
    assert LedgerStore().envelope_balance(bank.savings) == 100


def test_dat_015_deposit_over_limit_rejected_whole(bank: Bank):
    bank.deposit_to_savings(MAX_MONEY_HALERS)
    before = stored()
    with pytest.raises(MoneyLimitExceeded) as raised:
        bank.deposit(
            31,
            DepositPart(bank.lego, 30),
            confirmed=[DepositLine(bank.lego, 30), DepositLine(bank.savings, 1, 1)],
        )
    assert raised.value.envelope_id == bank.savings
    assert stored() == before
    assert LedgerStore().envelope_balance(bank.lego) == 0


def test_opr_002_refused_deposit_stores_nothing(bank: Bank):
    other = bank.create_profile("Jan").default_envelope_id
    requests = RequestResult.objects.count()
    with pytest.raises(AllocationExceedsTotal):
        bank.deposit(100, DepositPart(bank.lego, 101), confirmed=[])
    with pytest.raises(EnvelopeOfAnotherProfile):
        bank.deposit(100, DepositPart(other, 100), confirmed=[DepositLine(other, 100)])
    assert stored() == ([], [])
    assert RequestResult.objects.count() == requests


# Bonus, withdrawal and transfer (issue #43)


def bonus(bank: Bank, envelope_id: str, amount: int, note: str = "") -> PostedOperation:
    return bank.service.bonus(bank.token(FormKind.BONUS), envelope_id, amount, note)


def withdraw(bank: Bank, envelope_id: str, amount: int, note: str = "") -> PostedOperation:
    return bank.service.withdraw(bank.token(FormKind.WITHDRAWAL), envelope_id, amount, note)


def transfer(bank: Bank, source_id: str, target_id: str, amount: int) -> PostedOperation:
    return bank.service.transfer(bank.token(FormKind.TRANSFER), source_id, target_id, amount)


def summary(operation: PostedOperation) -> list[tuple[str, ItemType, int, str]]:
    return [(item.envelope_id, item.type, item.delta_halers, item.note) for item in operation.items]


def test_opr_006_bonus(bank: Bank):
    bank.deposit_to_savings(100_000)
    operation = bonus(bank, bank.savings, 50_000, "Good marks")

    assert summary(operation) == [(bank.savings, ItemType.PARENT_BONUS, 50_000, "Good marks")]
    ledger = LedgerStore()
    assert ledger.find_operation(operation.operation_id) == operation
    assert ledger.envelope_balance(bank.savings) == 150_000
    assert ledger.envelope_metrics(bank.savings) == Metrics(100_000, 50_000, 0, 0, 0, 0)


def test_opr_007_withdrawal(bank: Bank):
    bank.deposit_to_savings(100_000)
    operation = withdraw(bank, bank.savings, 30_000, "New set")

    assert summary(operation) == [(bank.savings, ItemType.WITHDRAWAL, -30_000, "New set")]
    ledger = LedgerStore()
    assert ledger.find_operation(operation.operation_id) == operation
    assert ledger.envelope_balance(bank.savings) == 70_000
    assert ledger.envelope_metrics(bank.savings) == Metrics(100_000, 0, 0, 30_000, 0, 0)


def test_opr_007_withdraw_whole_balance(bank: Bank):
    bank.deposit_to_savings(100_000)
    withdraw(bank, bank.savings, 100_000)
    assert LedgerStore().envelope_balance(bank.savings) == 0


def test_dat_006_withdrawal_over_balance(bank: Bank):
    bank.deposit_to_savings(100_000)
    before = stored()
    with pytest.raises(InsufficientFunds) as raised:
        withdraw(bank, bank.savings, 150_000)
    assert (raised.value.available_halers, raised.value.requested_halers) == (100_000, 150_000)
    assert stored() == before


def test_dat_010_transfer(bank: Bank):
    bank.deposit_to_savings(100_000)
    operation = transfer(bank, bank.savings, bank.lego, 30_000)

    assert summary(operation) == [
        (bank.savings, ItemType.TRANSFER, -30_000, ""),
        (bank.lego, ItemType.TRANSFER, 30_000, ""),
    ]
    ledger = LedgerStore()
    assert ledger.find_operation(operation.operation_id) == operation
    assert ledger.envelope_balance(bank.savings) == 70_000
    assert ledger.envelope_balance(bank.lego) == 30_000
    assert ledger.envelope_metrics(bank.savings) == Metrics(100_000, 0, 0, 0, -30_000, 0)
    assert ledger.envelope_metrics(bank.lego) == Metrics(0, 0, 0, 0, 30_000, 0)
    assert ledger.child_balance(bank.eva.profile_id) == 100_000
    assert ledger.child_metrics(bank.eva.profile_id) == own_deposits(100_000)


def test_dat_010_transfer_rejections(bank: Bank):
    other = bank.create_profile("Jan").default_envelope_id
    bank.deposit_to_savings(100_000)
    before = stored()

    with pytest.raises(InvalidTransfer):
        transfer(bank, bank.savings, bank.savings, 1)
    with pytest.raises(InvalidTransfer):
        transfer(bank, bank.savings, other, 1)
    with pytest.raises(InsufficientFunds) as over_balance:
        transfer(bank, bank.savings, bank.lego, 100_001)
    assert over_balance.value.available_halers == 100_000
    assert over_balance.value.requested_halers == 100_001
    bank.bank.archive_envelope(bank.token(FormKind.ARCHIVE_ENVELOPE), bank.lego, frozenset())
    with pytest.raises(EnvelopeArchived) as archived:
        transfer(bank, bank.savings, bank.lego, 1)
    assert archived.value.envelope_id == bank.lego

    assert stored() == before


def test_dat_015_transfer_target_over_limit(bank: Bank):
    bank.deposit_to_savings(100)
    bonus(bank, bank.lego, MAX_MONEY_HALERS)
    before = stored()
    with pytest.raises(MoneyLimitExceeded) as raised:
        transfer(bank, bank.savings, bank.lego, 1)
    assert raised.value.envelope_id == bank.lego
    assert stored() == before


@pytest.mark.parametrize("amount", [0, -1])
def test_opr_007_zero_and_negative_rejected(bank: Bank, amount: int):
    # Both have money, so only the amount can be the reason.
    bank.deposit_to_savings(100)
    bonus(bank, bank.lego, 100)
    before = stored()
    with pytest.raises(AmountOutOfRangeError):
        bonus(bank, bank.savings, amount)
    with pytest.raises(AmountOutOfRangeError):
        withdraw(bank, bank.savings, amount)
    with pytest.raises(AmountOutOfRangeError):
        transfer(bank, bank.savings, bank.lego, amount)
    assert stored() == before


def test_tim_018_repeated_operation_returns_the_first_result(bank: Bank):
    bank.deposit_to_savings(100)
    service, token = bank.service, bank.token(FormKind.BONUS)
    first = service.bonus(token, bank.savings, 10, "")
    assert service.bonus(token, bank.savings, 0, "") == first
    token = bank.token(FormKind.WITHDRAWAL)
    # Repeated when the balance is no longer enough.
    first = service.withdraw(token, bank.savings, 60, "")
    assert service.withdraw(token, bank.savings, 60, "") == first
    token = bank.token(FormKind.TRANSFER)
    first = service.transfer(token, bank.savings, bank.lego, 50)
    assert service.transfer(token, bank.savings, bank.lego, 0) == first
    assert LedgerStore().envelope_balance(bank.savings) == 0
    assert LedgerStore().envelope_balance(bank.lego) == 50


# Corrections (issue #44)


class CorrectedBank(Bank):
    """Posts to Lego, in Kč, and corrects what was posted."""

    def __init__(self, gateway: WriteGateway, clock: FakeClock) -> None:
        super().__init__(gateway, clock)
        self.gateway = gateway

    def post(self, item_type: ItemType, kc: int) -> str:
        """Post one item and return its ID."""
        operation = self.gateway.execute_operation(
            FormKind.DEPOSIT,
            self.token(),
            lambda _: PlannedOperation([PlannedItem(self.lego, item_type, kc * 100)]),
        )
        return operation.items[0].item_id

    def correct(
        self, kc: int, category: CorrectionCategory, ref_item_id: str | None = None
    ) -> PostedOperation:
        token = self.token(FormKind.CORRECTION)
        return self.service.correct(token, self.lego, kc * 100, category, "Typo", ref_item_id)

    def lego_state(self) -> tuple[int, Metrics]:
        ledger = LedgerStore()
        return ledger.envelope_balance(self.lego), ledger.envelope_metrics(self.lego)


@pytest.fixture
def corrected(activated_gateway: WriteGateway, activated_bank: FakeClock) -> CorrectedBank:
    return CorrectedBank(activated_gateway, activated_bank)


def test_dat_003_fix_withdrawal(corrected: CorrectedBank):
    corrected.post(ItemType.CHILD_DEPOSIT, 500)
    withdrawal = corrected.post(ItemType.WITHDRAWAL, -100)
    corrected.correct(40, CorrectionCategory.WITHDRAWALS, withdrawal)
    assert corrected.lego_state() == (44_000, Metrics(50_000, 0, 0, 6_000, 0, 0))


def test_dat_003_reduce_bonus(corrected: CorrectedBank):
    corrected.post(ItemType.PARENT_BONUS, 500)
    corrected.correct(-100, CorrectionCategory.BONUSES)
    assert corrected.lego_state() == (40_000, Metrics(0, 40_000, 0, 0, 0, 0))


def test_dat_003_unclassified(corrected: CorrectedBank):
    corrected.correct(50, CorrectionCategory.NONE)
    assert corrected.lego_state() == (5_000, Metrics(0, 0, 0, 0, 0, 5_000))


def test_opr_008_amount_may_exceed_referenced_item(corrected: CorrectedBank):
    first = corrected.post(ItemType.CHILD_DEPOSIT, 100)
    corrected.post(ItemType.CHILD_DEPOSIT, 500)
    corrected.correct(-200, CorrectionCategory.OWN_DEPOSITS, first)
    assert corrected.lego_state() == (40_000, Metrics(40_000, 0, 0, 0, 0, 0))


def test_opr_008_two_corrections_of_one_item(corrected: CorrectedBank):
    deposit = corrected.post(ItemType.CHILD_DEPOSIT, 100)
    first = corrected.correct(-10, CorrectionCategory.OWN_DEPOSITS, deposit)
    # The category need not fit the type of the referenced item.
    second = corrected.correct(5, CorrectionCategory.BONUSES, deposit)
    assert {operation.items[0].correction_ref_item_id for operation in (first, second)} == {deposit}
    assert corrected.lego_state() == (9_500, Metrics(9_000, 500, 0, 0, 0, 0))


def test_opr_008_correction_of_a_correction(corrected: CorrectedBank):
    first = corrected.correct(50, CorrectionCategory.NONE).items[0].item_id
    second = corrected.correct(-50, CorrectionCategory.NONE, first)
    assert second.items[0].correction_ref_item_id == first
    assert corrected.lego_state() == (0, Metrics(0, 0, 0, 0, 0, 0))


def test_dat_002_correction_only_adds_one_item(corrected: CorrectedBank):
    deposit = corrected.post(ItemType.CHILD_DEPOSIT, 100)
    operations, items = stored()
    operation = corrected.correct(-10, CorrectionCategory.OWN_DEPOSITS, deposit)
    assert LedgerStore().find_operation(operation.operation_id) == operation
    [item] = operation.items
    assert (item.type, item.note) == (ItemType.CORRECTION, "Typo")

    operations_after, items_after = stored()
    assert [row for row in items_after if row["item_id"] != item.item_id] == items
    assert [
        row for row in operations_after if row["operation_id"] != operation.operation_id
    ] == operations


def test_dat_007_reference_must_match(corrected: CorrectedBank):
    other = corrected.deposit_to_savings(100).items[0].item_id
    before = stored()
    with pytest.raises(ReferenceToAnotherEnvelope):
        corrected.correct(1, CorrectionCategory.NONE, other)
    with pytest.raises(UnknownId):
        corrected.correct(1, CorrectionCategory.NONE, "unknown")
    assert stored() == before


def test_dat_006_correction_below_zero_rejected(corrected: CorrectedBank):
    corrected.post(ItemType.CHILD_DEPOSIT, 100)
    before = stored()
    with pytest.raises(InsufficientFunds):
        corrected.correct(-101, CorrectionCategory.NONE)
    assert stored() == before


def test_opr_007_zero_correction_rejected(corrected: CorrectedBank):
    with pytest.raises(ZeroAmountError):
        corrected.correct(0, CorrectionCategory.NONE)
    assert stored() == ([], [])


def test_tim_018_repeated_correction_returns_the_first_result(corrected: CorrectedBank):
    token = corrected.token(FormKind.CORRECTION)
    args = (CorrectionCategory.NONE, "")
    first = corrected.service.correct(token, corrected.lego, 100, *args)
    # Even an invalid amount and reference: the new input of a repeated request is not looked at.
    assert corrected.service.correct(token, corrected.lego, 0, *args, "unknown") == first
    assert corrected.lego_state()[0] == 100
