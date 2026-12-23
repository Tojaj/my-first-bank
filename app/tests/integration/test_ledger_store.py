"""Ledger store: posting operations, balances and metrics (issue #38)."""

import uuid
from typing import Any

import pytest
from django.db import IntegrityError, transaction
from django.db.transaction import TransactionManagementError

from domain.errors import EnvelopeArchived, InsufficientFunds, UnknownId
from domain.ledger import (
    CorrectionCategory,
    EnvelopeState,
    ItemType,
    LedgerView,
    MatchingReason,
    Metrics,
    PlannedItem,
    PostedOperation,
)
from persistence.ledger import LedgerStore
from persistence.models import (
    CompletedCycle,
    Envelope,
    Item,
    MatchingRule,
    Operation,
    Profile,
)

pytestmark = pytest.mark.django_db

NOW = 1_800_000_000_000
BIG = 6_000_000_000

store = LedgerStore()
# Checked by pyright: the store is what the domain checks read from.
view: LedgerView = store


def new_id() -> str:
    return str(uuid.uuid4())


def make_profile(**fields: Any) -> Profile:
    return Profile.objects.create(id=new_id(), name="Eva", **fields)


def make_envelope(profile: Profile | None = None, name: str = "Lego", **fields: Any) -> str:
    profile = profile or make_profile()
    return Envelope.objects.create(id=new_id(), profile=profile, name=name, **fields).id


def post(*items: PlannedItem, now: int = NOW, operation_id: str | None = None) -> PostedOperation:
    with transaction.atomic():
        return store.post_operation(operation_id or new_id(), now, items)


def deposit(envelope_id: str, halers: int, note: str = "") -> PlannedItem:
    return PlannedItem(envelope_id, ItemType.CHILD_DEPOSIT, halers, note)


def withdrawal(envelope_id: str, halers: int) -> PlannedItem:
    return PlannedItem(envelope_id, ItemType.WITHDRAWAL, -halers)


def test_dat_001_balance_is_sum():
    profile = make_profile()
    lego, empty = make_envelope(profile), make_envelope(profile)
    post(deposit(lego, 50_000))
    post(PlannedItem(lego, ItemType.PARENT_BONUS, 1_000))
    post(withdrawal(lego, 20_000))
    post(deposit(make_envelope(), 7))  # another child

    assert store.envelope_balance(lego) == 31_000
    assert store.envelope_balance(empty) == 0
    assert store.child_balance(profile.id) == 31_000
    assert store.child_balance(make_profile().id) == 0


def test_dat_001_metrics_by_type_and_category():
    profile = make_profile()
    lego, bike = make_envelope(profile), make_envelope(profile, "Bike")
    post(deposit(lego, 1_000), deposit(bike, 500))
    post(PlannedItem(lego, ItemType.PARENT_BONUS, 200))
    post(withdrawal(lego, 300))
    post(
        PlannedItem(lego, ItemType.TRANSFER, -100),
        PlannedItem(bike, ItemType.TRANSFER, 100),
    )
    for category, halers in (
        (CorrectionCategory.OWN_DEPOSITS, 1),
        (CorrectionCategory.BONUSES, 2),
        (CorrectionCategory.INTERESTS, 4),
        (CorrectionCategory.WITHDRAWALS, 8),
        (CorrectionCategory.NONE, 16),
    ):
        post(PlannedItem(lego, ItemType.CORRECTION, halers, correction_category=category))

    assert store.envelope_metrics(lego) == Metrics(
        own_deposits=1_001,
        bonuses=202,
        interest=4,
        withdrawals=292,
        net_transfers=-100,
        unclassified_corrections=16,
    )
    assert store.child_metrics(profile.id) == Metrics(
        own_deposits=1_501,
        bonuses=202,
        interest=4,
        withdrawals=292,
        net_transfers=0,
        unclassified_corrections=16,
    )
    no_metrics = Metrics(0, 0, 0, 0, 0, 0)
    assert store.envelope_metrics(make_envelope()) == no_metrics
    assert store.child_metrics(make_profile().id) == no_metrics


def test_dat_004_history_keeps_old_name():
    lego = make_envelope(name="Lego")
    first = post(deposit(lego, 100))
    Envelope.objects.filter(id=lego).update(name="Bike")
    second = post(deposit(lego, 100))

    names = []
    for posted in (first, second):
        found = store.find_operation(posted.operation_id)
        assert found is not None
        names += [(item.envelope_id, item.envelope_name_at_time) for item in found.items]
    assert names == [(lego, "Lego"), (lego, "Bike")]


def test_dat_005_child_metrics_include_archived():
    profile = make_profile()
    lego, bike = make_envelope(profile), make_envelope(profile, "Bike")
    post(deposit(lego, 1_000), deposit(bike, 500))
    post(withdrawal(lego, 1_000))
    Envelope.objects.filter(id=lego).update(archived=True)

    metrics = store.child_metrics(profile.id)
    assert (metrics.own_deposits, metrics.withdrawals) == (1_500, 1_000)
    assert store.child_balance(profile.id) == 500
    assert store.envelope_metrics(lego).own_deposits == 1_000


def test_dat_013_sequence_grows_by_ledger_order():
    lego = make_envelope()
    first = post(deposit(lego, 100), now=NOW)
    second = post(deposit(lego, 100), now=NOW - 1_000)
    assert [(o.sequence, o.posted_at_utc_ms) for o in (first, second)] == [
        (1, NOW),
        (2, NOW - 1_000),
    ]


def test_dat_013_sequence_continues_after_a_gap():
    Operation.objects.create(operation_id=new_id(), operation_sequence=7, posted_at_utc_ms=NOW)
    assert post(deposit(make_envelope(), 100)).sequence == 8


def test_dat_010_found_operation_equals_the_posted_one():
    profile = make_profile()
    envelopes = [make_envelope(profile, name) for name in ("Lego", "Bike", "Trip", "Cat", "Dog")]
    operation_id = new_id()
    posted = post(
        *(deposit(envelope, 100 + i, f"note {i}") for i, envelope in enumerate(envelopes)),
        operation_id=operation_id,
    )
    assert (posted.operation_id, posted.sequence, posted.posted_at_utc_ms) == (operation_id, 1, NOW)
    # The order given by the caller, also when the operation is read later.
    assert [
        (item.child_id, item.envelope_id, item.envelope_name_at_time, item.delta_halers, item.note)
        for item in posted.items
    ] == [
        (profile.id, envelopes[0], "Lego", 100, "note 0"),
        (profile.id, envelopes[1], "Bike", 101, "note 1"),
        (profile.id, envelopes[2], "Trip", 102, "note 2"),
        (profile.id, envelopes[3], "Cat", 103, "note 3"),
        (profile.id, envelopes[4], "Dog", 104, "note 4"),
    ]
    item_ids = {item.item_id for item in posted.items}
    assert len(item_ids) == 5
    assert all(str(uuid.UUID(item_id, version=4)) == item_id for item_id in item_ids)
    assert store.find_operation(operation_id) == posted
    assert store.find_operation(new_id()) is None


def test_sch_003_item_ids_do_not_follow_the_item_order(monkeypatch: pytest.MonkeyPatch):
    profile = make_profile()
    envelopes = [make_envelope(profile) for _ in range(3)]
    operation_id = new_id()
    # Descending: IDs are used as generated and the order of the items does not depend on them.
    generated = sorted((uuid.uuid4() for _ in envelopes), reverse=True)
    ids = iter(generated)
    monkeypatch.setattr(uuid, "uuid4", lambda: next(ids))
    posted = post(*(deposit(envelope, 100) for envelope in envelopes), operation_id=operation_id)

    assert [(item.item_id, item.envelope_id) for item in posted.items] == [
        (str(item_id), envelope) for item_id, envelope in zip(generated, envelopes, strict=True)
    ]
    assert store.find_operation(operation_id) == posted


def test_dat_007_correction_keeps_category_and_reference():
    lego = make_envelope()
    original = post(deposit(lego, 100)).items[0]
    posted = post(
        PlannedItem(
            lego,
            ItemType.CORRECTION,
            -40,
            correction_category=CorrectionCategory.NONE,
            correction_ref_item_id=original.item_id,
        )
    )
    assert posted.items[0].correction_category is CorrectionCategory.NONE
    assert posted.items[0].correction_ref_item_id == original.item_id
    assert store.find_operation(posted.operation_id) == posted
    assert store.item_envelope_id(original.item_id) == lego


def test_opr_017_bonus_is_stored_with_its_deposit():
    lego = make_envelope()
    bike = make_envelope()
    rule = MatchingRule.objects.create(
        matching_id=new_id(),
        envelope_id=lego,
        coefficient_hundredths=100,
        min_deposit_halers=0,
        created_at_utc_ms=1,
    ).matching_id
    # The matched deposit is the second item, so a link to the first one would be wrong.
    posted = post(
        deposit(bike, 500),
        PlannedItem(
            lego,
            ItemType.CHILD_DEPOSIT,
            60_000,
            matching_id=rule,
            matching_reason=MatchingReason.APPLIED,
        ),
        PlannedItem(lego, ItemType.MATCHING, 60_000, matching_id=rule, source_position=2),
    )

    plain, source, bonus = posted.items
    assert (plain.matching_id, plain.matching_reason, plain.source_deposit_item_id) == (None,) * 3
    assert (source.matching_id, source.matching_reason) == (rule, MatchingReason.APPLIED)
    assert source.source_deposit_item_id is None
    assert (bonus.matching_id, bonus.matching_reason) == (rule, None)
    assert bonus.source_deposit_item_id == source.item_id
    assert store.find_operation(posted.operation_id) == posted
    assert store.envelope_balance(lego) == 120_000
    assert store.envelope_metrics(lego) == Metrics(60_000, 60_000, 0, 0, 0, 0)


def make_cycle() -> str:
    return CompletedCycle.objects.create(
        cycle_id=str(NOW), scheduled_for=NOW, actual_processed_at_utc_ms=NOW + 5
    ).cycle_id


def interest(envelope_id: str, halers: int, cycle_id: str) -> PlannedItem:
    return PlannedItem(envelope_id, ItemType.INTEREST, halers, cycle_id=cycle_id)


def test_tim_003_interest_is_stored_with_its_cycle():
    lego, bike = make_envelope(), make_envelope()
    cycle = make_cycle()
    posted = post(
        interest(lego, 400, cycle), interest(bike, 7, cycle), operation_id=f"interest:{cycle}"
    )
    assert [(item.envelope_id, item.delta_halers, item.cycle_id) for item in posted.items] == [
        (lego, 400, cycle),
        (bike, 7, cycle),
    ]
    assert store.find_operation(f"interest:{cycle}") == posted
    assert store.envelope_metrics(lego) == Metrics(0, 0, 400, 0, 0, 0)


def test_tim_017_interest_operation_id():
    lego = make_envelope()
    cycle = make_cycle()
    with transaction.atomic():
        # Caught inside the transaction, so a partial write would be committed.
        for operation_id, item in (
            (new_id(), interest(lego, 400, cycle)),
            ("interest:1", interest(lego, 400, cycle)),
            ("interest:1", deposit(lego, 100)),
        ):
            with pytest.raises(ValueError, match="interest"):
                store.post_operation(operation_id, NOW, [item])
    assert not Operation.objects.exists()
    assert not Item.objects.exists()

    posted = post(interest(lego, 400, cycle), operation_id=f"interest:{cycle}")
    assert posted.operation_id == f"interest:{cycle}"


def test_dat_010_rejected_operation_writes_nothing():
    profile = make_profile()
    lego, bike = make_envelope(profile), make_envelope(profile, "Bike", archived=True)
    with transaction.atomic():
        # Caught inside the transaction, so a partial write would be committed.
        with pytest.raises(EnvelopeArchived):
            store.post_operation(new_id(), NOW, [deposit(lego, 100), deposit(bike, 100)])
        with pytest.raises(InsufficientFunds):
            store.post_operation(new_id(), NOW, [withdrawal(lego, 1)])
    assert not Operation.objects.exists()
    assert not Item.objects.exists()


def test_dat_010_used_operation_id_changes_nothing():
    lego = make_envelope()
    posted = post(deposit(lego, 100))
    with pytest.raises(IntegrityError):
        post(deposit(lego, 900), operation_id=posted.operation_id)
    assert store.find_operation(posted.operation_id) == posted
    assert store.envelope_balance(lego) == 100


@pytest.mark.django_db(transaction=True)
def test_dat_010_posting_needs_an_open_transaction():
    lego = make_envelope()
    with pytest.raises(TransactionManagementError):
        store.post_operation(new_id(), NOW, [deposit(lego, 100)])
    assert not Operation.objects.exists()


def test_dat_015_family_total_has_no_limit():
    children = [make_profile(), make_profile()]
    for child in children:
        post(deposit(make_envelope(child), BIG))
    assert [store.child_balance(child.id) for child in children] == [BIG, BIG]

    # Nor has the total of one child.
    post(deposit(make_envelope(children[0]), BIG))
    assert store.child_balance(children[0].id) == 2 * BIG
    assert store.child_metrics(children[0].id).own_deposits == 2 * BIG


def test_dat_015_only_integers_are_posted():
    # Django would cut 1.5 to 1 without an error.
    lego = make_envelope()
    fraction: Any = 1.5
    with pytest.raises(TypeError):
        post(deposit(lego, fraction))
    with pytest.raises(TypeError):
        post(deposit(lego, 100), now=fraction)
    assert not Operation.objects.exists()


def test_opr_022_default_envelope():
    profile = make_profile(archived=True)
    make_envelope(profile, "Bike")
    default = make_envelope(profile, "Lego", is_default=True, archived=True)
    make_envelope(name="Other child", is_default=True)
    expected = EnvelopeState(
        id=default,
        profile_id=profile.id,
        name="Lego",
        is_default=True,
        archived=True,
        profile_archived=True,
        balance_halers=0,
    )
    assert store.default_envelope(profile.id) == expected
    assert store.envelope(default) == expected


def test_dat_006_envelope_state_has_the_current_balance():
    lego = make_envelope()
    post(deposit(lego, 100))
    state = store.envelope(lego)
    assert (state.balance_halers, state.archived, state.profile_archived) == (100, False, False)
    assert not state.is_default


@pytest.mark.parametrize(
    "method",
    [
        store.envelope,
        store.default_envelope,
        store.item_envelope_id,
        store.envelope_balance,
        store.child_balance,
        store.envelope_metrics,
        store.child_metrics,
    ],
)
def test_dat_004_unknown_id(method: Any):
    unknown = new_id()
    with pytest.raises(UnknownId) as error:
        method(unknown)
    assert error.value.unknown_id == unknown
