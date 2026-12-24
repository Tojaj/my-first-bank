"""Rules for the operations of a parent (issues #42 and #44), without a database."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any, cast

import pytest

from domain.bank_store import BankStore
from domain.deposits import DepositLine, DepositPart
from domain.errors import (
    AllocationExceedsTotal,
    AmountOutOfRangeError,
    DomainError,
    EnvelopeArchived,
    EnvelopeOfAnotherProfile,
    InsufficientFunds,
    InvalidTransfer,
    MoneyLimitExceeded,
    ProfileArchived,
    ReferenceToAnotherEnvelope,
    SummaryChanged,
    TextLengthError,
    UnknownId,
    ZeroAmountError,
)
from domain.gateway import Change, EndedRule, Plan, WriteContext
from domain.ledger import (
    CorrectionCategory,
    EnvelopeState,
    ItemType,
    MatchingReason,
    PlannedItem,
    PostedOperation,
)
from domain.matching import MatchingRule, MatchingTerms, TerminationReason
from domain.money import MAX_MONEY_HALERS
from domain.operations import BalanceChange, LedgerService
from domain.requests import FormKind

NOW = 1_000
POSTED = PostedOperation("operation", 1, 0, ())
LEGO_AND_SAVINGS = [DepositLine("lego", 30), DepositLine("savings", 70, 70)]


class FakeLedger:
    """`LedgerView` and `WriteGateway` that only record what is planned."""

    def __init__(self, *envelopes: EnvelopeState) -> None:
        self.envelopes = {envelope.id: envelope for envelope in envelopes}
        self.item_envelopes: dict[str, str] = {}
        self.requests: list[tuple[FormKind, str]] = []
        self.planned: list[PlannedItem] = []
        self.rules: dict[str, MatchingRule] = {}
        self.ended: list[EndedRule] = []

    def change(self, envelope_id: str, **values: Any) -> None:
        self.envelopes[envelope_id] = replace(self.envelopes[envelope_id], **values)

    def envelope(self, envelope_id: str) -> EnvelopeState:
        if envelope_id not in self.envelopes:
            raise UnknownId(unknown_id=envelope_id)
        return self.envelopes[envelope_id]

    def default_envelope(self, profile_id: str) -> EnvelopeState:
        for envelope in self.envelopes.values():
            if envelope.profile_id == profile_id and envelope.is_default:
                return envelope
        raise UnknownId(unknown_id=profile_id)

    def current_rule(self, envelope_id: str) -> MatchingRule | None:
        return self.rules.get(envelope_id)

    def item_envelope_id(self, item_id: str) -> str:
        if item_id not in self.item_envelopes:
            raise UnknownId(unknown_id=item_id)
        return self.item_envelopes[item_id]

    def settle_due_cycles(self) -> None:
        raise NotImplementedError

    def context(self) -> WriteContext:
        # Of the bank store, the operations need only `current_rule`.
        return WriteContext(now_utc_ms=NOW, ledger=self, bank=cast(BankStore, self))

    def preview[Result](self, read: Callable[[WriteContext], Result]) -> Result:
        return read(self.context())

    def execute_operation(self, kind: FormKind, token: str, plan: Plan) -> PostedOperation:
        self.requests.append((kind, token))
        planned = plan(self.context())
        self.planned.extend(planned.items)
        self.ended.extend(planned.ended_rules)
        return POSTED

    def execute_change(self, kind: FormKind, token: str, change: Change) -> dict[str, Any]:
        raise NotImplementedError


def envelope(id: str, profile_id: str = "eva", *, is_default: bool = False) -> EnvelopeState:
    return EnvelopeState(id, profile_id, id, is_default, False, False, 0)


@pytest.fixture
def ledger() -> FakeLedger:
    """Eva has Lego and her default envelope; Jan has only his."""
    return FakeLedger(
        envelope("lego"),
        envelope("savings", is_default=True),
        envelope("jan's savings", "jan", is_default=True),
    )


def deposit(
    ledger: FakeLedger,
    total: int = 100,
    parts: Sequence[tuple[str, int]] = (("lego", 30),),
    note: str = "",
    confirmed: Sequence[DepositLine] = LEGO_AND_SAVINGS,
) -> PostedOperation:
    entered = [DepositPart(*part) for part in parts]
    return LedgerService(ledger).deposit("t", "eva", total, entered, note, confirmed)


def refuse(ledger: FakeLedger, error: type[DomainError], **values: Any) -> Any:
    """Check that the deposit raises `error` and plans nothing; return the error."""
    with pytest.raises(error) as raised:
        deposit(ledger, **values)
    assert ledger.planned == []
    return raised.value


def test_dat_010_deposit_plans_one_item_per_envelope(ledger: FakeLedger):
    assert deposit(ledger, note=" Birthday ") is POSTED
    assert ledger.requests == [(FormKind.DEPOSIT, "t")]
    assert ledger.planned == [
        PlannedItem("lego", ItemType.CHILD_DEPOSIT, 30, "Birthday"),
        PlannedItem("savings", ItemType.CHILD_DEPOSIT, 70, "Birthday"),
    ]


def test_opr_002_invalid_allocation_plans_nothing(ledger: FakeLedger):
    assert refuse(ledger, AllocationExceedsTotal, total=20).excess_halers == 10
    refuse(ledger, AmountOutOfRangeError, total=0, parts=())
    refuse(ledger, AmountOutOfRangeError, parts=[("lego", 40), ("lego", -10)])


def test_dat_010_envelope_of_another_child_is_refused(ledger: FakeLedger):
    parts = [("lego", 30), ("jan's savings", 1)]
    error = refuse(ledger, EnvelopeOfAnotherProfile, parts=parts)
    assert error.envelope_id == "jan's savings"


def test_dat_004_unknown_ids_are_refused(ledger: FakeLedger):
    refuse(ledger, UnknownId, parts=[("x", 1)])
    with pytest.raises(UnknownId):
        LedgerService(ledger).deposit("t", "x", 1, [], "", [])


def test_opr_003_zero_part_of_an_archived_envelope_is_ignored(ledger: FakeLedger):
    ledger.change("lego", archived=True)
    deposit(ledger, parts=[("lego", 0)], confirmed=[DepositLine("savings", 100, 100)])
    assert ledger.planned == [PlannedItem("savings", ItemType.CHILD_DEPOSIT, 100)]


def test_fr3_5_long_note_is_refused(ledger: FakeLedger):
    refuse(ledger, TextLengthError, note="x" * 201)


@pytest.mark.parametrize(
    "confirmed",
    [
        [],
        [DepositLine("savings", 100, 100)],
        [DepositLine("lego", 31), DepositLine("savings", 69, 69)],
        # The amounts agree, but not how much of them is automatic.
        [DepositLine("lego", 30), DepositLine("savings", 70)],
    ],
)
def test_dat_011_changed_summary_carries_the_current_one(
    ledger: FakeLedger, confirmed: list[DepositLine]
):
    error = refuse(ledger, SummaryChanged, confirmed=confirmed)
    assert error.current == tuple(LEGO_AND_SAVINGS)


def test_dat_011_changed_balance_needs_no_new_confirmation(ledger: FakeLedger):
    ledger.change("savings", balance_halers=5)
    deposit(ledger)
    assert len(ledger.planned) == 2


def test_dat_011_inadmissible_deposit_is_not_offered_for_confirmation(ledger: FakeLedger):
    ledger.change("lego", balance_halers=MAX_MONEY_HALERS)
    assert refuse(ledger, MoneyLimitExceeded, confirmed=[]).envelope_id == "lego"
    ledger.change("lego", archived=True)
    assert refuse(ledger, EnvelopeArchived, confirmed=[]).envelope_id == "lego"
    ledger.change("lego", profile_archived=True)
    assert refuse(ledger, ProfileArchived, confirmed=[]).profile_id == "eva"


# Matching (issue #87)


def add_rule(ledger: FakeLedger, envelope_id: str, *, drawn: int = 0, **terms: Any) -> None:
    """Match the deposits into the envelope 1:1, with a budget of 1000, until just after now."""
    entered = MatchingTerms(**{"coefficient_hundredths": 100, "budget_halers": 1_000, **terms})
    ledger.rules[envelope_id] = MatchingRule(
        f"{envelope_id} rule", envelope_id, entered, NOW + 1, drawn, None
    )


def test_opr_017_bonus_follows_its_deposit(ledger: FakeLedger):
    add_rule(ledger, "lego")
    add_rule(ledger, "savings", drawn=950)
    deposit(
        ledger,
        note="Birthday",
        confirmed=[DepositLine("lego", 30, 0, 30), DepositLine("savings", 70, 70, 50)],
    )
    own, bonus = ItemType.CHILD_DEPOSIT, ItemType.MATCHING
    applied, capped = MatchingReason.APPLIED, MatchingReason.CAPPED
    lego, savings = "lego rule", "savings rule"
    assert ledger.planned == [
        PlannedItem("lego", own, 30, "Birthday", matching_id=lego, matching_reason=applied),
        PlannedItem("lego", bonus, 30, matching_id=lego, source_position=1),
        PlannedItem("savings", own, 70, "Birthday", matching_id=savings, matching_reason=capped),
        PlannedItem("savings", bonus, 50, matching_id=savings, source_position=3),
    ]
    assert ledger.ended == [EndedRule(savings, TerminationReason.EXHAUSTED)]


def test_opr_015_deposit_without_a_bonus_keeps_the_reason(ledger: FakeLedger):
    add_rule(ledger, "lego", min_deposit_halers=31)
    deposit(ledger)
    assert ledger.planned == [
        PlannedItem(
            "lego",
            ItemType.CHILD_DEPOSIT,
            30,
            matching_id="lego rule",
            matching_reason=MatchingReason.BELOW_MINIMUM,
        ),
        PlannedItem("savings", ItemType.CHILD_DEPOSIT, 70),
    ]
    assert ledger.ended == []


def test_opr_013_deposit_ends_an_expired_rule(ledger: FakeLedger):
    add_rule(ledger, "lego")
    ledger.rules["lego"] = replace(ledger.rules["lego"], expires_at_utc_ms=NOW)
    deposit(ledger)
    assert ledger.planned[0].matching_reason is MatchingReason.EXPIRED
    assert ledger.ended == [EndedRule("lego rule", TerminationReason.EXPIRED)]


def test_dat_011_changed_bonus_carries_the_current_one(ledger: FakeLedger):
    add_rule(ledger, "lego", coefficient_hundredths=50)
    error = refuse(ledger, SummaryChanged)
    assert error.current == (DepositLine("lego", 30, 0, 15), DepositLine("savings", 70, 70))
    assert ledger.ended == []


def test_dat_015_bonus_over_the_limit_refuses_the_deposit(ledger: FakeLedger):
    add_rule(ledger, "lego", budget_halers=None)
    ledger.change("lego", balance_halers=MAX_MONEY_HALERS - 59)
    assert refuse(ledger, MoneyLimitExceeded).envelope_id == "lego"
    # A bonus that alone is above the maximum is not reported as an invalid input.
    add_rule(ledger, "lego", budget_halers=None, coefficient_hundredths=1_000)
    ledger.change("lego", balance_halers=0)
    error = refuse(
        ledger, MoneyLimitExceeded, total=MAX_MONEY_HALERS, parts=[("lego", MAX_MONEY_HALERS)]
    )
    assert error.envelope_id == "lego"


# Bonus, withdrawal and transfer (issue #43)


def test_opr_006_bonus_plans_one_item(ledger: FakeLedger):
    assert LedgerService(ledger).bonus("t", "lego", 50, " Good marks ") is POSTED
    assert ledger.requests == [(FormKind.BONUS, "t")]
    assert ledger.planned == [PlannedItem("lego", ItemType.PARENT_BONUS, 50, "Good marks")]


def test_opr_007_withdrawal_plans_one_negative_item(ledger: FakeLedger):
    assert LedgerService(ledger).withdraw("t", "lego", 50, " New set ") is POSTED
    assert ledger.requests == [(FormKind.WITHDRAWAL, "t")]
    assert ledger.planned == [PlannedItem("lego", ItemType.WITHDRAWAL, -50, "New set")]


def test_dat_010_transfer_plans_the_source_first(ledger: FakeLedger):
    assert LedgerService(ledger).transfer("t", "savings", "lego", 50) is POSTED
    assert ledger.requests == [(FormKind.TRANSFER, "t")]
    assert ledger.planned == [
        PlannedItem("savings", ItemType.TRANSFER, -50),
        PlannedItem("lego", ItemType.TRANSFER, 50),
    ]


@pytest.mark.parametrize("amount", [0, -1, MAX_MONEY_HALERS + 1])
def test_opr_007_amount_out_of_range_plans_nothing(ledger: FakeLedger, amount: int):
    service = LedgerService(ledger)
    for post in (
        lambda: service.bonus("t", "lego", amount, ""),
        lambda: service.withdraw("t", "lego", amount, ""),
        # A negative amount must not move the money the other way.
        lambda: service.transfer("t", "savings", "lego", amount),
    ):
        with pytest.raises(AmountOutOfRangeError) as raised:
            post()
        # As the parent entered it, not with the sign of the balance change.
        assert (raised.value.amount, raised.value.minimum) == (amount, 1)
    assert ledger.planned == []


def test_fr3_5_long_note_of_bonus_or_withdrawal_is_refused(ledger: FakeLedger):
    service = LedgerService(ledger)
    for post in (service.bonus, service.withdraw):
        with pytest.raises(TextLengthError):
            post("t", "lego", 1, "x" * 201)
    assert ledger.planned == []


# Corrections (issue #44)


def correct(
    ledger: FakeLedger,
    delta: int = 40,
    category: CorrectionCategory = CorrectionCategory.WITHDRAWALS,
    *,
    envelope_id: str = "lego",
    note: str = "",
    ref_item_id: str | None = None,
) -> PostedOperation:
    return LedgerService(ledger).correct("t", envelope_id, delta, category, note, ref_item_id)


def refuse_correction(ledger: FakeLedger, error: type[DomainError], **values: Any) -> Any:
    """Check that the correction raises `error` and plans nothing; return the error."""
    with pytest.raises(error) as raised:
        correct(ledger, **values)
    assert ledger.planned == []
    return raised.value


@pytest.mark.parametrize("category", CorrectionCategory)
@pytest.mark.parametrize("delta", [40, -40])
def test_opr_009_correction_plans_only_itself(
    ledger: FakeLedger, category: CorrectionCategory, delta: int
):
    ledger.change("lego", balance_halers=40)
    assert correct(ledger, delta, category, note=" Typo ") is POSTED
    assert ledger.requests == [(FormKind.CORRECTION, "t")]
    assert ledger.planned == [PlannedItem("lego", ItemType.CORRECTION, delta, "Typo", category)]


def test_dat_007_reference_is_stored_with_the_correction(ledger: FakeLedger):
    ledger.item_envelopes["item"] = "lego"
    correct(ledger, ref_item_id="item")
    assert [item.correction_ref_item_id for item in ledger.planned] == ["item"]


def test_dat_007_invalid_reference_is_refused(ledger: FakeLedger):
    ledger.item_envelopes["item"] = "savings"
    error = refuse_correction(ledger, ReferenceToAnotherEnvelope, ref_item_id="item")
    assert error.item_id == "item"
    assert refuse_correction(ledger, UnknownId, ref_item_id="x").unknown_id == "x"
    # Not the same as no reference.
    assert refuse_correction(ledger, UnknownId, ref_item_id="").unknown_id == ""


def test_opr_007_zero_correction_is_refused(ledger: FakeLedger):
    refuse_correction(ledger, ZeroAmountError, delta=0)


def test_dat_006_correction_below_zero_is_refused(ledger: FakeLedger):
    ledger.change("lego", balance_halers=39)
    error = refuse_correction(ledger, InsufficientFunds, delta=-40)
    assert (error.available_halers, error.requested_halers) == (39, 40)


def test_dat_015_correction_over_the_limit_is_refused(ledger: FakeLedger):
    refuse_correction(ledger, AmountOutOfRangeError, delta=MAX_MONEY_HALERS + 1)
    ledger.change("lego", balance_halers=MAX_MONEY_HALERS)
    assert refuse_correction(ledger, MoneyLimitExceeded, delta=1).envelope_id == "lego"


def test_opr_024_correction_in_a_read_only_envelope_is_refused(ledger: FakeLedger):
    ledger.change("lego", archived=True)
    refuse_correction(ledger, EnvelopeArchived)
    ledger.change("lego", profile_archived=True)
    refuse_correction(ledger, ProfileArchived)


def test_dat_002_long_correction_note_is_refused(ledger: FakeLedger):
    refuse_correction(ledger, TextLengthError, note="x" * 201)


# Previews of the operations with one amount (issue #157)


def test_section_7_9_preview_shows_the_change_of_each_balance(ledger: FakeLedger):
    ledger.change("lego", balance_halers=500)
    service = LedgerService(ledger)
    ledger.item_envelopes["item"] = "lego"
    taken = BalanceChange("lego", 500, 0)
    assert service.preview_bonus("lego", 20, "") == BalanceChange("lego", 500, 520)
    assert service.preview_withdrawal("lego", 500, "") == taken
    assert service.preview_transfer("lego", "savings", 500) == (
        taken,
        BalanceChange("savings", 0, 500),
    )
    none = CorrectionCategory.NONE
    assert service.preview_correction("lego", -500, none, "", "item") == taken
    assert (ledger.requests, ledger.planned) == ([], [])


def test_dat_011_preview_refuses_what_the_operation_would(ledger: FakeLedger):
    ledger.change("lego", balance_halers=500)
    service = LedgerService(ledger)
    none = CorrectionCategory.NONE
    ledger.item_envelopes["item"] = "savings"
    refused: list[tuple[type[DomainError], Callable[[], Any]]] = [
        (MoneyLimitExceeded, lambda: service.preview_bonus("lego", MAX_MONEY_HALERS, "")),
        (AmountOutOfRangeError, lambda: service.preview_bonus("lego", 0, "")),
        (InsufficientFunds, lambda: service.preview_withdrawal("lego", 501, "")),
        (InsufficientFunds, lambda: service.preview_transfer("lego", "savings", 501)),
        (InvalidTransfer, lambda: service.preview_transfer("lego", "jan's savings", 1)),
        (InvalidTransfer, lambda: service.preview_transfer("lego", "lego", 1)),
        (InsufficientFunds, lambda: service.preview_correction("lego", -501, none, "")),
        (
            ReferenceToAnotherEnvelope,
            lambda: service.preview_correction("lego", 1, none, "", "item"),
        ),
    ]
    for error, preview in refused:
        with pytest.raises(error):
            preview()
