"""Operations of a parent posted to the database (issue #42)."""

from typing import Any

import pytest

from domain.bank import BankService, NewProfile
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.deposits import DepositLine, DepositPart
from domain.errors import (
    AllocationExceedsTotal,
    EnvelopeOfAnotherProfile,
    MoneyLimitExceeded,
    SummaryChanged,
)
from domain.gateway import WriteGateway
from domain.ledger import ItemType, Metrics, PostedOperation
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
