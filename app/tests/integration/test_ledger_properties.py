"""Random sequences of actions never lose, create or repeat money (issue #46)."""

from collections.abc import Callable
from typing import Any, cast

import pytest
from django.db import transaction
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.extra.django import TestCase
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from domain.bank import BankService
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.deposits import DepositLine, DepositPart
from domain.errors import (
    AllocationExceedsTotal,
    AmountOutOfRangeError,
    BalanceNotZero,
    DefaultEnvelopeProtected,
    DomainError,
    EnvelopeArchived,
    InsufficientFunds,
    InvalidTransfer,
    MoneyLimitExceeded,
    NotArchived,
    ProfileArchived,
    ReferenceToAnotherEnvelope,
    SummaryChanged,
    ZeroAmountError,
)
from domain.gateway import WriteGateway
from domain.ledger import CorrectionCategory, Metrics, PostedOperation
from domain.money import MAX_MONEY_HALERS
from domain.operations import LedgerService
from domain.requests import FormKind
from persistence.ledger import LedgerStore
from persistence.models import Envelope, Item, Operation, Profile, RequestResult
from persistence.request_tokens import issue_token
from persistence.startup import StartupResult, StartupStatus, run_startup_check

type Refusals = set[type[DomainError]]
# Envelope, metric and balance change of one expected item.
type Change = tuple[str, str, int]

METRICS = (
    "own_deposits",
    "bonuses",
    "interest",
    "withdrawals",
    "net_transfers",
    "unclassified_corrections",
)
CORRECTED_METRIC = {
    CorrectionCategory.OWN_DEPOSITS: "own_deposits",
    CorrectionCategory.BONUSES: "bonuses",
    CorrectionCategory.INTERESTS: "interest",
    CorrectionCategory.WITHDRAWALS: "withdrawals",
    CorrectionCategory.NONE: "unclassified_corrections",
}
TABLES = (Profile, Envelope, Operation, Item, RequestResult)

SMALL_AMOUNTS = st.integers(1, 1_000)
VALID_AMOUNTS = SMALL_AMOUNTS | st.integers(MAX_MONEY_HALERS - 1_000, MAX_MONEY_HALERS)
INVALID_AMOUNTS = st.sampled_from([0, -1, -MAX_MONEY_HALERS, MAX_MONEY_HALERS + 1])
# Small ones are listed more than once because only they can follow each other for long.
AMOUNTS = SMALL_AMOUNTS | SMALL_AMOUNTS | VALID_AMOUNTS | INVALID_AMOUNTS
SIGNED_AMOUNTS = AMOUNTS | VALID_AMOUNTS.map(lambda amount: -amount)


def _known(attribute: str) -> st.SearchStrategy[Any]:
    """One of the values that the running machine has collected in a list or dictionary."""
    return st.runner().flatmap(lambda machine: st.sampled_from(list(getattr(machine, attribute))))


ENVELOPES = _known("envelopes")
# Mostly envelopes with money, or few withdrawals and transfers would succeed.
SOURCES = _known("funded") | ENVELOPES
# Mostly envelopes that can be archived or restored, for the same reason.
TO_ARCHIVE = _known("empty") | ENVELOPES
TO_RESTORE = _known("put_away") | ENVELOPES
# Divides the balance to get the amount. A drawn amount, used for None and when there is nothing to
# divide, would almost never take the whole balance.
SHARES = st.sampled_from([None, 1, 2, 3])


def _row_counts() -> dict[Any, int]:
    return {model: model.objects.count() for model in TABLES}


class LedgerMachine(RuleBasedStateMachine):
    """Drives the real services and compares them with `envelopes`, a plain dictionary.

    Each example has a child of its own and removes its rows at the end.
    """

    def __init__(self, gateway: WriteGateway, clock: FakeClock) -> None:
        super().__init__()
        # Not atomic(), inside which the gateway refuses to open its durable transaction.
        self.savepoint = transaction.savepoint_create()
        self.clock = clock
        self.bank = BankService(gateway)
        self.service = LedgerService(gateway)
        self.ledger = LedgerStore()
        self.envelopes: dict[str, dict[str, int]] = {}
        self.archived: set[str] = set()
        self.profile_archived = False
        # Every accepted request with its first result.
        self.requests: list[tuple[Callable[[], object], object]] = []
        self.operations: list[PostedOperation] = []
        self.last_sequence = 0

    @initialize()
    def create_child(self) -> None:
        token = issue_token(FormKind.CREATE_PROFILE, self.clock)
        child = self.bank.create_profile(token, "Eva")
        self.profile_id, self.default = child.profile_id, child.default_envelope_id
        self.envelopes[self.default] = dict.fromkeys(("balance", *METRICS), 0)
        self.requests.append((lambda: self.bank.create_profile(token, "Eva"), child))
        # Three envelopes, one of them with money. From an empty bank most sequences would end
        # before a transfer could succeed.
        self.create_envelope()
        self.create_envelope()
        self.bonus(self.default, 1_000)

    @property
    def funded(self) -> list[str]:
        """Envelopes with money, or all of them if there is no money at all."""
        funded = [key for key, envelope in self.envelopes.items() if envelope["balance"]]
        return funded or list(self.envelopes)

    @property
    def empty(self) -> list[str]:
        """Envelopes that can be archived, or all envelopes if there is none."""
        empty = [
            key
            for key, envelope in self.envelopes.items()
            if not envelope["balance"] and key != self.default and key not in self.archived
        ]
        return empty or list(self.envelopes)

    @property
    def put_away(self) -> list[str]:
        """Archived envelopes in order of creation, or all envelopes if none is archived."""
        return [key for key in self.envelopes if key in self.archived] or list(self.envelopes)

    def share_of(self, envelope_id: str, share: int | None) -> int:
        return self.envelopes[envelope_id]["balance"] // share if share else 0

    # What an action must do

    def attempt[Result](
        self,
        kind: FormKind,
        run: Callable[[str], Result],
        refusals: Refusals,
        new_rows: dict[Any, int],
    ) -> Result | None:
        """Run a new request; it must fail for one of `refusals`, or succeed if there are none.

        Returns None if it was refused.
        """
        token = issue_token(kind, self.clock)
        before = _row_counts()
        refused: DomainError | None = None
        result: Result | None = None
        try:
            result = run(token)
        except DomainError as error:
            refused = error
        if refused is not None:
            assert type(refused) in refusals, f"{refused!r}, expected {refusals}"
            assert _row_counts() == before
            return None
        assert not refusals, f"accepted, expected {refusals}"
        assert _row_counts() == {model: before[model] + new_rows.get(model, 0) for model in TABLES}
        self.requests.append((lambda: run(token), result))
        return result

    def post(
        self,
        kind: FormKind,
        run: Callable[[str], PostedOperation],
        refusals: Refusals,
        changes: list[Change],
    ) -> None:
        totals: dict[str, int] = {}
        for envelope_id, _metric, delta in changes:
            totals[envelope_id] = totals.get(envelope_id, 0) + delta
        balances = [self.envelopes[key]["balance"] + total for key, total in totals.items()]
        refusals = refusals | self.read_only(*totals)
        if any(balance < 0 for balance in balances):
            refusals.add(InsufficientFunds)
        if any(balance > MAX_MONEY_HALERS for balance in balances):
            refusals.add(MoneyLimitExceeded)

        operation = self.attempt(kind, run, refusals, {Operation: 1, Item: len(changes)})
        if operation is None:
            return
        assert [(item.envelope_id, item.delta_halers) for item in operation.items] == [
            (envelope_id, delta) for envelope_id, _metric, delta in changes
        ]
        assert operation.sequence > self.last_sequence
        self.last_sequence = operation.sequence
        self.operations.append(operation)
        for envelope_id, metric, delta in changes:
            envelope = self.envelopes[envelope_id]
            envelope["balance"] += delta
            # Withdrawals are shown as a positive number.
            envelope[metric] += -delta if metric == "withdrawals" else delta

    def read_only(self, *envelope_ids: str) -> Refusals:
        refusals: Refusals = set()
        if self.profile_archived:
            refusals.add(ProfileArchived)
        if self.archived.intersection(envelope_ids):
            refusals.add(EnvelopeArchived)
        return refusals

    # Actions

    # More of them would only thin out the actions on each.
    @precondition(lambda self: len(self.envelopes) < 6)
    @rule()
    def create_envelope(self) -> None:
        envelope_id = self.attempt(
            FormKind.CREATE_ENVELOPE,
            lambda token: self.bank.create_envelope(
                token, self.profile_id, EnvelopeSettings("Lego")
            ),
            self.read_only(),
            {Envelope: 1, RequestResult: 1},
        )
        if envelope_id is not None:
            self.envelopes[envelope_id] = dict.fromkeys(("balance", *METRICS), 0)

    @rule(
        parts=st.lists(st.tuples(ENVELOPES, AMOUNTS | st.just(0)), max_size=3),
        rest=AMOUNTS | st.just(0),
        outdated=st.sampled_from([False, False, False, True]),
    )
    def deposit(self, parts: list[tuple[str, int]], rest: int, outdated: bool) -> None:
        """`rest` is what the total has above the parts; it goes to the default envelope."""
        total = sum(amount for _, amount in parts) + rest
        amounts: dict[str, int] = {}
        for envelope_id, amount in [*parts, (self.default, rest)]:
            if amount:
                amounts[envelope_id] = amounts.get(envelope_id, 0) + amount
        confirmed = [
            DepositLine(envelope_id, amount, rest if envelope_id == self.default else 0)
            for envelope_id, amount in amounts.items()
        ]

        refusals: Refusals = set()
        if not 1 <= total <= MAX_MONEY_HALERS or any(
            not 0 <= amount <= MAX_MONEY_HALERS for _, amount in parts
        ):
            refusals.add(AmountOutOfRangeError)
        if rest < 0:
            refusals.add(AllocationExceedsTotal)
        if outdated:
            confirmed = []
            refusals.add(SummaryChanged)
        self.post(
            FormKind.DEPOSIT,
            lambda token: self.service.deposit(
                token,
                self.profile_id,
                total,
                [DepositPart(envelope_id, amount) for envelope_id, amount in parts],
                "",
                confirmed,
            ),
            refusals,
            [(envelope_id, "own_deposits", amount) for envelope_id, amount in amounts.items()],
        )

    @rule(
        parts=st.lists(st.tuples(ENVELOPES, SMALL_AMOUNTS), max_size=3),
        rest=SMALL_AMOUNTS | st.just(0),
    )
    def deposit_small_amounts(self, parts: list[tuple[str, int]], rest: int) -> None:
        """With several amounts to draw, one is often invalid, so few of the above succeed."""
        self.deposit(parts, rest, outdated=False)

    @rule(envelope_id=ENVELOPES, amount=AMOUNTS)
    def bonus(self, envelope_id: str, amount: int) -> None:
        self.post(
            FormKind.BONUS,
            lambda token: self.service.bonus(token, envelope_id, amount, ""),
            _positive(amount),
            [(envelope_id, "bonuses", amount)],
        )

    @rule(envelope_id=SOURCES, amount=AMOUNTS, share=SHARES)
    def withdraw(self, envelope_id: str, amount: int, share: int | None) -> None:
        amount = self.share_of(envelope_id, share) or amount
        self.post(
            FormKind.WITHDRAWAL,
            lambda token: self.service.withdraw(token, envelope_id, amount, ""),
            _positive(amount),
            [(envelope_id, "withdrawals", -amount)],
        )

    @rule(source_id=SOURCES, target_id=ENVELOPES, amount=AMOUNTS, share=SHARES)
    def transfer(self, source_id: str, target_id: str, amount: int, share: int | None) -> None:
        amount = self.share_of(source_id, share) or amount
        refusals = _positive(amount)
        if source_id == target_id:
            refusals.add(InvalidTransfer)
        self.post(
            FormKind.TRANSFER,
            lambda token: self.service.transfer(token, source_id, target_id, amount),
            refusals,
            [(source_id, "net_transfers", -amount), (target_id, "net_transfers", amount)],
        )

    @rule(
        envelope_id=SOURCES,
        delta=SIGNED_AMOUNTS,
        share=SHARES,
        category=st.sampled_from(CorrectionCategory),
    )
    def correct(
        self, envelope_id: str, delta: int, share: int | None, category: CorrectionCategory
    ) -> None:
        delta = -self.share_of(envelope_id, share) or delta
        self.post_correction(envelope_id, delta, category, None, set())

    @precondition(lambda self: self.operations)
    @rule(
        operation=_known("operations"),
        envelope_id=ENVELOPES,
        delta=SIGNED_AMOUNTS,
        category=st.sampled_from(CorrectionCategory),
    )
    def correct_item(
        self,
        operation: PostedOperation,
        envelope_id: str,
        delta: int,
        category: CorrectionCategory,
    ) -> None:
        item = operation.items[0]
        refusals: Refusals = (
            set() if item.envelope_id == envelope_id else {ReferenceToAnotherEnvelope}
        )
        self.post_correction(envelope_id, delta, category, item.item_id, refusals)

    def post_correction(
        self,
        envelope_id: str,
        delta: int,
        category: CorrectionCategory,
        ref_item_id: str | None,
        refusals: Refusals,
    ) -> None:
        if delta == 0:
            refusals.add(ZeroAmountError)
        if abs(delta) > MAX_MONEY_HALERS:
            refusals.add(AmountOutOfRangeError)
        self.post(
            FormKind.CORRECTION,
            lambda token: self.service.correct(
                token, envelope_id, delta, category, "", ref_item_id
            ),
            refusals,
            [(envelope_id, CORRECTED_METRIC[category], delta)],
        )

    @rule(envelope_id=TO_ARCHIVE)
    def archive_envelope(self, envelope_id: str) -> None:
        refusals = self.read_only(envelope_id)
        if envelope_id == self.default:
            refusals.add(DefaultEnvelopeProtected)
        if self.envelopes[envelope_id]["balance"]:
            refusals.add(BalanceNotZero)
        self.change(
            FormKind.ARCHIVE_ENVELOPE,
            lambda token: self.bank.archive_envelope(token, envelope_id, frozenset()),
            refusals,
        )
        if not refusals:
            self.archived.add(envelope_id)

    @precondition(lambda self: self.archived or len(self.operations) >= 5)
    @rule(envelope_id=TO_RESTORE)
    def restore_envelope(self, envelope_id: str) -> None:
        refusals = self.read_only()
        if envelope_id not in self.archived:
            refusals.add(NotArchived)
        self.change(
            FormKind.RESTORE_ENVELOPE,
            lambda token: self.bank.restore_envelope(token, envelope_id),
            refusals,
        )
        if not refusals:
            self.archived.remove(envelope_id)

    # Not from the start: most sequences would spend their steps on a profile that refuses
    # everything, or on refused restores.
    @precondition(lambda self: self.profile_archived or len(self.operations) >= 5)
    @rule()
    def archive_profile(self) -> None:
        refusals = self.read_only()
        if any(envelope["balance"] for envelope in self.envelopes.values()):
            refusals.add(BalanceNotZero)
        self.change(
            FormKind.ARCHIVE_PROFILE,
            lambda token: self.bank.archive_profile(token, self.profile_id, frozenset()),
            refusals,
        )
        if not refusals:
            self.profile_archived = True

    @precondition(lambda self: self.profile_archived or len(self.operations) >= 5)
    @rule()
    def restore_profile(self) -> None:
        refusals: Refusals = set() if self.profile_archived else {NotArchived}
        self.change(
            FormKind.RESTORE_PROFILE,
            lambda token: self.bank.restore_profile(token, self.profile_id),
            refusals,
        )
        if not refusals:
            self.profile_archived = False

    @precondition(lambda self: len(self.operations) >= 5)
    @rule()
    def empty_archive_and_restore_profile(self) -> None:
        """The single rules rarely empty every envelope, archive and restore in one sequence."""
        for envelope_id, envelope in self.envelopes.items():
            if envelope["balance"]:
                self.withdraw(envelope_id, amount=1, share=1)
        self.archive_profile()
        self.restore_profile()

    def change(self, kind: FormKind, run: Callable[[str], None], refusals: Refusals) -> None:
        self.attempt(kind, run, refusals, {RequestResult: 1})

    @rule(request=_known("requests"))
    def repeat(self, request: tuple[Callable[[], object], object]) -> None:
        """Whatever has changed since, a used token gives its first result (TIM-018)."""
        run, result = request
        before = _row_counts()
        assert run() == result
        assert _row_counts() == before

    # What holds after every action

    @invariant()
    def ledger_matches_the_model(self) -> None:
        for envelope_id, expected in self.envelopes.items():
            state = self.ledger.envelope(envelope_id)
            assert state.balance_halers == self.ledger.envelope_balance(envelope_id)
            assert state.balance_halers == expected["balance"]
            assert 0 <= state.balance_halers <= MAX_MONEY_HALERS
            assert state.archived == (envelope_id in self.archived)
            assert state.profile_archived == self.profile_archived
            metrics = self.ledger.envelope_metrics(envelope_id)
            assert metrics == Metrics(**{name: expected[name] for name in METRICS})
            assert _balance_from(metrics) == state.balance_halers

        metrics = self.ledger.child_metrics(self.profile_id)
        balance = self.ledger.child_balance(self.profile_id)
        assert balance == sum(expected["balance"] for expected in self.envelopes.values())
        assert _balance_from(metrics) == balance
        assert metrics.net_transfers == 0

    def teardown(self) -> None:
        result = run_startup_check()
        # A ledger damaged by a defect would block the writes of the next example, and Hypothesis
        # would report that instead of the defect.
        transaction.savepoint_rollback(self.savepoint)
        run_startup_check()
        assert result == StartupResult(StartupStatus.PASSED)


def _positive(amount: int) -> Refusals:
    return set() if 1 <= amount <= MAX_MONEY_HALERS else {AmountOutOfRangeError}


def _balance_from(metrics: Metrics) -> int:
    """The check identity of DAT-003 point 7."""
    return (
        metrics.own_deposits
        + metrics.bonuses
        + metrics.interest
        - metrics.withdrawals
        + metrics.net_transfers
        + metrics.unclassified_corrections
    )


class LedgerPropertiesTest(TestCase):
    @pytest.fixture(autouse=True)
    def _keep_request(self, request: pytest.FixtureRequest) -> None:
        self.request = request

    def test_dat_003_dat_006_dat_010_random_actions_keep_the_ledger_right(self) -> None:
        # Requested here and not as arguments of the fixture above, which runs before Django
        # opens the transaction of this test: their rows would stay in the database.
        gateway = cast(WriteGateway, self.request.getfixturevalue("activated_gateway"))
        clock = cast(FakeClock, self.request.getfixturevalue("activated_bank"))

        class Machine(LedgerMachine):
            def __init__(self) -> None:
                super().__init__(gateway, clock)

        run_state_machine_as_test(
            Machine,
            settings=settings(max_examples=50, stateful_step_count=30, deadline=None),
        )
