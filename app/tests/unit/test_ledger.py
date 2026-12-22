"""Ledger types, operation checks and metrics (issue #36)."""

import json
from dataclasses import astuple, replace
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.errors import (
    AmountOutOfRangeError,
    EmptyOperation,
    EnvelopeArchived,
    InsufficientFunds,
    InvalidTransfer,
    MoneyLimitExceeded,
    ProfileArchived,
    UnknownId,
    ZeroAmountError,
)
from domain.ledger import (
    CorrectionCategory,
    EnvelopeState,
    ItemType,
    Metrics,
    PlannedItem,
    check_operation,
    metrics_from_sums,
)
from domain.money import MAX_MONEY_HALERS

SCHEMA = Path(__file__).parents[3] / "web-spec/schema/mfb-backup.schema.json"
NO_METRICS = Metrics(0, 0, 0, 0, 0, 0)
INCOMING = [
    ItemType.CHILD_DEPOSIT,
    ItemType.PARENT_BONUS,
    ItemType.MATCHING,
    ItemType.INTEREST,
]


class FakeLedger:
    """`LedgerView` over given envelopes."""

    def __init__(self, *envelopes: EnvelopeState) -> None:
        self._envelopes = {envelope.id: envelope for envelope in envelopes}

    def envelope(self, envelope_id: str) -> EnvelopeState:
        if envelope_id not in self._envelopes:
            raise UnknownId(unknown_id=envelope_id)
        return self._envelopes[envelope_id]

    def default_envelope(self, profile_id: str) -> EnvelopeState:
        raise NotImplementedError

    def item_envelope_id(self, item_id: str) -> str:
        raise NotImplementedError


def envelope(id: str = "a", balance: int = 0, profile_id: str = "child") -> EnvelopeState:
    return EnvelopeState(
        id=id,
        profile_id=profile_id,
        name=id,
        is_default=False,
        archived=False,
        profile_archived=False,
        balance_halers=balance,
    )


def item(type: ItemType, delta: int, envelope_id: str = "a") -> PlannedItem:
    category = CorrectionCategory.NONE if type is ItemType.CORRECTION else None
    return PlannedItem(envelope_id, type, delta, correction_category=category)


def transfer(source_delta: int, target_delta: int, target_id: str = "b") -> list[PlannedItem]:
    return [
        item(ItemType.TRANSFER, source_delta),
        item(ItemType.TRANSFER, target_delta, target_id),
    ]


@pytest.mark.parametrize(
    ("enum", "definition"),
    [(ItemType, "ItemType"), (CorrectionCategory, "CorrectionCategory")],
)
def test_sch_005_enum_values_match_the_backup_schema(
    enum: type[ItemType] | type[CorrectionCategory], definition: str
):
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert [str(member) for member in enum] == schema["$defs"][definition]["enum"]


def test_sch_005_correction_fields_only_on_corrections():
    with pytest.raises(ValueError, match="category"):
        PlannedItem("a", ItemType.CORRECTION, 1)
    with pytest.raises(ValueError, match="category"):
        PlannedItem("a", ItemType.WITHDRAWAL, -1, correction_category=CorrectionCategory.NONE)
    with pytest.raises(ValueError, match="refer"):
        PlannedItem("a", ItemType.WITHDRAWAL, -1, correction_ref_item_id="item")


@pytest.mark.parametrize("d", [4000, -4000])
def test_dat_003_correction_direction(d: int):
    def metrics(category: CorrectionCategory) -> Metrics:
        return metrics_from_sums([(ItemType.CORRECTION, category, d)])

    assert metrics(CorrectionCategory.OWN_DEPOSITS) == replace(NO_METRICS, own_deposits=d)
    assert metrics(CorrectionCategory.BONUSES) == replace(NO_METRICS, bonuses=d)
    assert metrics(CorrectionCategory.INTERESTS) == replace(NO_METRICS, interest=d)
    assert metrics(CorrectionCategory.WITHDRAWALS) == replace(NO_METRICS, withdrawals=-d)
    assert metrics(CorrectionCategory.NONE) == replace(NO_METRICS, unclassified_corrections=d)


def test_dat_003_metric_of_each_item_type():
    metrics = metrics_from_sums(
        [
            (ItemType.CHILD_DEPOSIT, None, 1),
            (ItemType.PARENT_BONUS, None, 20),
            (ItemType.MATCHING, None, 300),
            (ItemType.INTEREST, None, 4000),
            (ItemType.WITHDRAWAL, None, -50000),
            (ItemType.TRANSFER, None, -600000),
        ]
    )
    assert metrics == Metrics(
        own_deposits=1,
        bonuses=320,
        interest=4000,
        withdrawals=50000,
        net_transfers=-600000,
        unclassified_corrections=0,
    )


def balance_from(metrics: Metrics) -> int:
    """The right side of the DAT-003 point 7 identity."""
    return (
        metrics.own_deposits
        + metrics.bonuses
        + metrics.interest
        - metrics.withdrawals
        + metrics.net_transfers
        + metrics.unclassified_corrections
    )


def test_dat_003_identity():
    metrics = metrics_from_sums(
        [
            (ItemType.CHILD_DEPOSIT, None, 100000),
            (ItemType.INTEREST, None, 1000),
            (ItemType.CORRECTION, CorrectionCategory.NONE, 5000),
        ]
    )
    assert astuple(metrics) == (100000, 0, 1000, 0, 0, 5000)
    assert balance_from(metrics) == 106000


deltas = st.integers(-MAX_MONEY_HALERS, MAX_MONEY_HALERS)
ledger_rows = st.one_of(
    st.tuples(
        st.sampled_from([t for t in ItemType if t is not ItemType.CORRECTION]), st.none(), deltas
    ),
    st.tuples(st.just(ItemType.CORRECTION), st.sampled_from(CorrectionCategory), deltas),
)


@given(st.lists(ledger_rows))
def test_dat_003_identity_holds_for_any_items(
    rows: list[tuple[ItemType, CorrectionCategory | None, int]],
):
    assert balance_from(metrics_from_sums(rows)) == sum(delta for _, _, delta in rows)


def test_dat_006_insufficient_funds():
    ledger = FakeLedger(envelope(balance=100000))
    check_operation(ledger, [item(ItemType.WITHDRAWAL, -100000)])
    with pytest.raises(InsufficientFunds) as caught:
        check_operation(ledger, [item(ItemType.WITHDRAWAL, -150000)])
    assert caught.value.available_halers == 100000
    assert caught.value.requested_halers == 150000


def test_dat_006_correction_below_zero_rejected():
    with pytest.raises(InsufficientFunds):
        check_operation(FakeLedger(envelope(balance=5)), [item(ItemType.CORRECTION, -6)])


def test_dat_006_metric_may_be_negative():
    category = CorrectionCategory.OWN_DEPOSITS
    correction = PlannedItem("a", ItemType.CORRECTION, -10000, correction_category=category)
    check_operation(FakeLedger(envelope(balance=100000)), [correction])
    metrics = metrics_from_sums(
        [(ItemType.PARENT_BONUS, None, 100000), (ItemType.CORRECTION, category, -10000)]
    )
    assert metrics == replace(NO_METRICS, own_deposits=-10000, bonuses=100000)


def test_dat_015_balance_limit():
    ledger = FakeLedger(envelope(balance=9_999_999_998))
    check_operation(ledger, [item(ItemType.CHILD_DEPOSIT, 1)])
    with pytest.raises(MoneyLimitExceeded) as caught:
        check_operation(ledger, [item(ItemType.CHILD_DEPOSIT, 2)])
    assert caught.value.envelope_id == "a"


def test_dat_015_balance_limit_uses_the_sum_of_the_items():
    ledger = FakeLedger(envelope(balance=9_999_999_998), envelope("b"))
    deposit_with_matching = [item(ItemType.CHILD_DEPOSIT, 1), item(ItemType.MATCHING, 1)]
    with pytest.raises(MoneyLimitExceeded):
        check_operation(ledger, deposit_with_matching)
    check_operation(ledger, [item(ItemType.CHILD_DEPOSIT, 1), item(ItemType.MATCHING, 1, "b")])


@pytest.mark.parametrize("type", INCOMING)
@pytest.mark.parametrize("delta", [0, -1, MAX_MONEY_HALERS + 1])
def test_opr_007_incoming_item_must_be_positive(type: ItemType, delta: int):
    ledger = FakeLedger(envelope(balance=100))
    with pytest.raises(AmountOutOfRangeError):
        check_operation(ledger, [item(type, delta)])


@pytest.mark.parametrize("delta", [0, 1, -MAX_MONEY_HALERS - 1])
def test_opr_007_withdrawal_must_be_negative(delta: int):
    with pytest.raises(AmountOutOfRangeError):
        check_operation(FakeLedger(envelope(balance=100)), [item(ItemType.WITHDRAWAL, delta)])


def test_opr_007_correction_and_transfer_amounts():
    ledger = FakeLedger(envelope(), envelope("b"))
    with pytest.raises(ZeroAmountError):
        check_operation(ledger, [item(ItemType.CORRECTION, 0)])
    with pytest.raises(ZeroAmountError):
        check_operation(ledger, transfer(0, 0))
    with pytest.raises(AmountOutOfRangeError):
        check_operation(ledger, [item(ItemType.CORRECTION, MAX_MONEY_HALERS + 1)])


def test_opr_007_range_limits_are_inclusive():
    empty, full = FakeLedger(envelope()), FakeLedger(envelope(balance=MAX_MONEY_HALERS))
    for type in [*INCOMING, ItemType.CORRECTION]:
        check_operation(empty, [item(type, 1)])
        check_operation(empty, [item(type, MAX_MONEY_HALERS)])
    for type in [ItemType.WITHDRAWAL, ItemType.CORRECTION]:
        check_operation(full, [item(type, -1)])
        check_operation(full, [item(type, -MAX_MONEY_HALERS)])


def test_dat_010_empty_operation_rejected():
    with pytest.raises(EmptyOperation):
        check_operation(FakeLedger(), [])


def test_dat_010_unknown_envelope_rejected():
    with pytest.raises(UnknownId):
        check_operation(FakeLedger(), [item(ItemType.CHILD_DEPOSIT, 1)])


def test_dat_010_unknown_id_error_carries_the_id():
    assert UnknownId(unknown_id="missing").unknown_id == "missing"


def test_dat_010_transfer_accepted():
    check_operation(FakeLedger(envelope(balance=300), envelope("b")), transfer(-300, 300))


@pytest.mark.parametrize(
    "items",
    [
        pytest.param([item(ItemType.TRANSFER, -300)], id="one side"),
        pytest.param(transfer(-300, 200), id="unequal sides"),
        pytest.param(transfer(-300, 300, "a"), id="same envelope twice"),
        pytest.param(transfer(-300, 300, "other"), id="two children"),
        pytest.param([*transfer(-300, 200), item(ItemType.TRANSFER, 100, "c")], id="three sides"),
        pytest.param(
            [item(ItemType.TRANSFER, -300), item(ItemType.CHILD_DEPOSIT, 300, "b")],
            id="mixed with another type",
        ),
        pytest.param(
            [*transfer(-300, 200), item(ItemType.TRANSFER, 100, "b")],
            id="three sides in two envelopes",
        ),
        pytest.param(
            [item(ItemType.CHILD_DEPOSIT, 300, "b"), item(ItemType.TRANSFER, -300)],
            id="mixed with the transfer last",
        ),
    ],
)
def test_dat_010_transfer_shape(items: list[PlannedItem]):
    ledger = FakeLedger(
        envelope(balance=1000),
        envelope("b"),
        envelope("c"),
        envelope("other", profile_id="sibling"),
    )
    with pytest.raises(InvalidTransfer):
        check_operation(ledger, items)


@pytest.mark.parametrize("type", ItemType)
def test_opr_024_archived_envelope_rejected(type: ItemType):
    ledger = FakeLedger(envelope(balance=100), replace(envelope("b", 100), archived=True))
    if type is ItemType.TRANSFER:
        items = transfer(-1, 1)
    else:
        items = [item(type, -1 if type is ItemType.WITHDRAWAL else 1, "b")]
    with pytest.raises(EnvelopeArchived) as caught:
        check_operation(ledger, items)
    assert caught.value.envelope_id == "b"


@pytest.mark.parametrize("envelope_archived", [False, True])
def test_opr_027_archived_profile_rejected(envelope_archived: bool):
    state = replace(envelope(), archived=envelope_archived, profile_archived=True)
    with pytest.raises(ProfileArchived) as caught:
        check_operation(FakeLedger(state), [item(ItemType.CHILD_DEPOSIT, 1)])
    assert caught.value.profile_id == "child"
