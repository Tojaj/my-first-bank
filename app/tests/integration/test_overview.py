"""Everything the pages show, read in one place (issue #150)."""

import dataclasses
import uuid
from typing import Any

import pytest
from django.db import connection
from django.db.models import F, Max
from django.test.utils import CaptureQueriesContext

from domain.clock import FakeClock
from domain.deposits import DepositPart
from domain.errors import LedgerInconsistent, SummaryChanged, UnknownId
from domain.gateway import WriteGateway
from domain.ledger import CorrectionCategory, ItemType, MatchingReason
from domain.matching import MatchingTerms, TerminationReason
from domain.matching_rules import MatchingService
from domain.requests import FormKind
from persistence.bank import BankStore
from persistence.ledger import LedgerStore
from persistence.models import Envelope, Item, MatchingRule, Operation, Profile
from persistence.overview import (
    ActiveRule,
    BalancePoint,
    BankOverview,
    BankUnreadable,
    CorrectedItem,
    EnvelopeRow,
    InterestFacts,
)
from tests.integration.test_bank_data import fill
from tests.integration.test_settlement import SUNDAY, WEEK, Bank

pytestmark = pytest.mark.django_db

ledger = LedgerStore()


@pytest.fixture
def bank(activated_gateway: WriteGateway, activated_bank: FakeClock) -> Bank:
    return fill(activated_gateway, activated_bank)


@pytest.fixture
def small_bank(activated_gateway: WriteGateway, activated_bank: FakeClock) -> Bank:
    """Only Eva with her default envelope."""
    return Bank(activated_gateway, activated_bank)


@pytest.fixture
def overview(activated_bank: FakeClock) -> BankOverview:
    return BankOverview(activated_bank)


def envelope_id(name: str) -> str:
    return Envelope.objects.get(name=name).id


def add_rule(bank: Bank, gateway: WriteGateway, budget_halers: int | None) -> str:
    return MatchingService(gateway).create(
        bank.token(FormKind.CREATE_MATCHING),
        bank.savings,
        MatchingTerms(100, budget_halers=budget_halers),
    )


def rule_of(overview: BankOverview, envelope_id: str) -> ActiveRule | None:
    """The rule on the page of the envelope, which must equal the one on the page of its child."""
    page = overview.envelope(envelope_id)
    child = overview.child(page.child_id)
    rows = {row.id: row for row in (*child.envelopes, *child.archived_envelopes)}
    assert rows[envelope_id] == page.envelope
    return page.envelope.active_rule


def test_fr_2_3_totals_equal_the_ledger(bank: Bank, overview: BankOverview):
    children = overview.children()
    assert [(row.id, row.name) for row in children.active] == [(bank.eva.profile_id, "Eva")]
    assert [row.name for row in children.archived] == ["Jan"]
    assert children.active[0].balance_halers > 0

    seen = 0
    for row in (*children.active, *children.archived):
        child = overview.child(row.id)
        assert (child.id, child.name, child.archived) == (
            row.id,
            row.name,
            row in children.archived,
        )
        envelopes = (*child.envelopes, *child.archived_envelopes)
        assert row.balance_halers == child.balance_halers == ledger.child_balance(row.id)
        assert child.balance_halers == sum(envelope.balance_halers for envelope in envelopes)
        for envelope in envelopes:
            seen += 1
            assert envelope.balance_halers == ledger.envelope_balance(envelope.id)
            page = overview.envelope(envelope.id)
            assert page.envelope == envelope
            assert page.metrics == ledger.envelope_metrics(envelope.id)
            assert (page.child_id, page.child_name, page.child_archived) == (
                child.id,
                child.name,
                child.archived,
            )
    assert seen == Envelope.objects.count() == 5


def test_fr_2_3_envelopes_of_a_child(bank: Bank, overview: BankOverview):
    Envelope.objects.filter(name="Hrad").update(target_amount_halers=250_000, description="Velký")
    child = overview.child(bank.eva.profile_id)
    # The default envelope is first although others precede it in the alphabet.
    assert [(row.name, row.is_default) for row in child.envelopes] == [
        (Envelope.objects.get(id=bank.savings).name, True),
        ("Hrad", False),
        ("Kolo", False),
    ]
    assert [row.goal_halers for row in child.envelopes] == [None, 250_000, None]
    assert [row.name for row in child.archived_envelopes] == ["Staré"]
    assert [row.archived for row in child.archived_envelopes] == [True]
    assert overview.envelope(envelope_id("Hrad")).description == "Velký"


def test_dat_005_metrics_include_archived_envelopes(bank: Bank, overview: BankOverview):
    child = overview.child(bank.eva.profile_id)
    assert child.metrics == ledger.child_metrics(bank.eva.profile_id)
    # The archived envelope had a deposit and its bonus, so leaving it out would show.
    archived = overview.envelope(envelope_id("Staré")).metrics
    assert archived.own_deposits > 0
    active = sum(overview.envelope(row.id).metrics.own_deposits for row in child.envelopes)
    assert child.metrics.own_deposits == active + archived.own_deposits


def test_dat_003_unclassified_corrections_are_separate(bank: Bank, overview: BankOverview):
    metrics = overview.envelope(envelope_id("Hrad")).metrics
    # Deposit 800 with a correction of -10; the other correction, 3, has no category.
    assert (metrics.own_deposits, metrics.unclassified_corrections) == (790, 3)
    assert overview.child(bank.eva.profile_id).metrics.unclassified_corrections == 3


def test_fr_7_1_own_and_global_rate(bank: Bank, overview: BankOverview):
    def rates() -> dict[str, tuple[int, bool]]:
        rows: tuple[EnvelopeRow, ...] = overview.child(bank.eva.profile_id).envelopes
        return {row.name: (row.rate_units, row.has_own_rate) for row in rows}

    Envelope.objects.filter(id=bank.savings).update(name="Spoření")
    assert rates() == {"Spoření": (100, False), "Hrad": (100, False), "Kolo": (0, True)}
    bank.configure(global_rate_units=70)
    # The same as the global one, but still its own.
    Envelope.objects.filter(name="Hrad").update(custom_rate_units=70)
    assert rates() == {"Spoření": (70, False), "Hrad": (70, True), "Kolo": (0, True)}


def test_opr_019_expired_rule_is_not_active(bank: Bank, overview: BankOverview):
    castle = envelope_id("Hrad")
    stored = MatchingRule.objects.get(envelope_id=castle, termination_reason=None)
    end = stored.expires_at_utc_ms
    assert end is not None

    bank.clock.set(end - 1)
    rule = rule_of(overview, castle)
    assert rule is not None
    assert (rule.id, rule.expires_at_utc_ms) == (stored.matching_id, end)
    assert rule.terms == BankStore().matching_rule(rule.id).terms

    bank.clock.set(end)
    assert rule_of(overview, castle) is None


def test_opr_019_ended_rule_is_not_active(bank: Bank, overview: BankOverview):
    # Ended when its envelope was archived.
    assert rule_of(overview, envelope_id("Staré")) is None


def test_opr_019_ended_rules(bank: Bank, overview: BankOverview):
    def ended(name: str) -> list[tuple[int | None, int, TerminationReason]]:
        rules = overview.envelope(envelope_id(name)).ended_rules
        return [(rule.terms.budget_halers, rule.drawn_halers, rule.reason) for rule in rules]

    assert ended("Kolo") == []
    assert ended("Staré") == [(None, 0, TerminationReason.ARCHIVED_ENVELOPE)]
    # Both were created in the same millisecond.
    earlier = {(500, 500, TerminationReason.EXHAUSTED), (None, 0, "disabledByParent")}
    assert set(ended("Hrad")) == earlier

    active = MatchingRule.objects.get(envelope_id=envelope_id("Hrad"), termination_reason=None)
    MatchingRule.objects.filter(pk=active.pk).update(created_at_utc_ms=F("created_at_utc_ms") + 1)
    assert active.expires_at_utc_ms is not None
    bank.clock.set(active.expires_at_utc_ms)
    # Not recorded yet; the newest first.
    assert ended("Hrad")[0] == (None, 0, TerminationReason.EXPIRED)
    assert set(ended("Hrad")[1:]) == earlier


def test_opr_016_remaining_budget(
    small_bank: Bank, overview: BankOverview, activated_gateway: WriteGateway
):
    bank = small_bank
    assert rule_of(overview, bank.savings) is None

    def drawn_and_remaining() -> tuple[int, int | None]:
        rule = rule_of(overview, bank.savings)
        assert rule is not None
        assert rule.drawn_halers == BankStore().matching_rule(rule.id).drawn_halers
        return rule.drawn_halers, rule.remaining_halers

    def deposit(halers: int) -> None:
        token = bank.token(FormKind.DEPOSIT)
        parts = (DepositPart(bank.savings, halers),)
        with pytest.raises(SummaryChanged) as summary:
            bank.ledger.deposit(token, bank.eva.profile_id, halers, parts, "", ())
        confirmed: Any = summary.value.current
        bank.ledger.deposit(token, bank.eva.profile_id, halers, parts, "", confirmed)

    unlimited = add_rule(bank, activated_gateway, None)
    deposit(300)
    # A parent bonus draws nothing.
    bank.bonus(bank.savings, 1_000)
    assert drawn_and_remaining() == (300, None)
    MatchingService(activated_gateway).end(bank.token(FormKind.END_MATCHING), unlimited)

    limited = add_rule(bank, activated_gateway, 500)
    assert drawn_and_remaining() == (0, 500)
    deposit(120)
    assert drawn_and_remaining() == (120, 380)

    # Damaged data: it paid out more than its budget.
    MatchingRule.objects.filter(matching_id=limited).update(total_budget_halers=119)
    for read in (
        lambda: overview.envelope(bank.savings),
        lambda: overview.child(bank.eva.profile_id),
    ):
        with pytest.raises(BankUnreadable) as error:
            read()
        cause = error.value.__cause__
        assert isinstance(cause, LedgerInconsistent)
        assert cause.matching_id == limited


@pytest.mark.django_db(transaction=True)
def test_fr_2_3_queries_do_not_grow(small_bank: Bank, overview: BankOverview):
    def queries() -> list[int]:
        counts = []
        for read in (
            overview.children,
            lambda: overview.child(small_bank.eva.profile_id),
            lambda: overview.envelope(small_bank.savings),
        ):
            with CaptureQueriesContext(connection) as captured:
                read()
            # No BEGIN either: a page must not wait for a running write.
            assert all(query["sql"].startswith("SELECT") for query in captured.captured_queries)
            counts.append(len(captured))
        return counts

    before = queries()
    for number in range(4):
        small_bank.create_envelope(f"E{number}", halers=100)
    for number in range(9):
        small_bank.eva = small_bank.create_profile(f"D{number}")
        for envelope in range(4):
            small_bank.create_envelope(f"E{envelope}", halers=100)
    assert (Profile.objects.count(), Envelope.objects.count()) == (10, 50)
    assert Item.objects.count() == 40
    assert queries() == before


def test_fr_2_3_czech_order(small_bank: Bank, overview: BankOverview):
    names = ["Adam", "Cyril", "Čeněk", "Dana", "Hana", "Chrudoš", "Šárka"]
    Profile.objects.filter(id=small_bank.eva.profile_id).update(name=names[-1])
    for name in reversed(names[:-1]):
        small_bank.create_profile(name)
    assert [row.name for row in overview.children().active] == names


@pytest.mark.parametrize(
    "names",
    [
        pytest.param(["adam", "Bára", "cyril", "Dana"], id="case"),
        pytest.param(
            ["Rybka", "Řehoř", "Syn", "Šimon", "Tom", "Zora", "Žofie"], id="letters-of-their-own"
        ),
        pytest.param(["Rudolf", "Růžena", "Rybka"], id="accent-does-not-separate"),
        pytest.param(["Dana", "Dána", "Dano"], id="accent-decides-last"),
        pytest.param(["Cyril", "C\u030cene\u030ck", "Dana"], id="decomposed"),
        pytest.param(["CHYTRÝ", "Ivan"], id="capital-ch"),
    ],
)
def test_fr_2_3_order_of_envelopes(small_bank: Bank, overview: BankOverview, names: list[str]):
    for name in reversed(names):
        small_bank.create_envelope(name)
    envelopes = overview.child(small_bank.eva.profile_id).envelopes
    assert [row.name for row in envelopes[1:]] == names


def test_spr_030_settings(small_bank: Bank, overview: BankOverview):
    settings = overview.settings()
    assert settings is not None
    assert settings.global_rate_units == 100


@pytest.mark.usefixtures("db")
def test_spr_030_nothing_before_activation():
    overview = BankOverview(FakeClock(0))
    assert overview.settings() is None
    assert dataclasses.astuple(overview.children()) == ((), ())


def test_fr_2_3_unknown_ids(small_bank: Bank, overview: BankOverview):
    with pytest.raises(UnknownId) as error:
        overview.child(small_bank.savings)
    assert error.value.unknown_id == small_bank.savings
    with pytest.raises(UnknownId) as error:
        overview.envelope(small_bank.eva.profile_id)
    assert error.value.unknown_id == small_bank.eva.profile_id


def test_section_7_1_the_server_shares_one_overview():
    from mfb import services

    assert isinstance(services.overview, BankOverview)


# History and chart (#152)

DEPOSIT, BONUS, INTEREST = ItemType.CHILD_DEPOSIT, ItemType.PARENT_BONUS, ItemType.INTEREST


def post_many(bank: Bank, envelope_id: str, halers: list[int], step_ms: int = 1_000) -> None:
    """One bonus for each amount, `step_ms` apart; stored directly, because it is much faster."""
    first = (Operation.objects.aggregate(last=Max("operation_sequence"))["last"] or 0) + 1
    operations = [
        Operation(
            operation_id=str(uuid.uuid4()),
            operation_sequence=first + index,
            posted_at_utc_ms=bank.clock.now_utc_ms() + index * step_ms,
        )
        for index in range(len(halers))
    ]
    Operation.objects.bulk_create(operations)
    Item.objects.bulk_create(
        Item(
            item_id=str(uuid.uuid4()),
            operation=operation,
            position=1,
            child_id=bank.eva.profile_id,
            envelope_id=envelope_id,
            envelope_name_at_time="Spoření",
            type=BONUS.value,
            balance_delta_halers=amount,
        )
        for operation, amount in zip(operations, halers, strict=True)
    )


def test_section_7_1_history_from_the_newest(bank: Bank, overview: BankOverview):
    page = overview.history(child_id=bank.eva.profile_id)
    stored = Item.objects.filter(child_id=bank.eva.profile_id).order_by(
        "-operation__operation_sequence", "-position"
    )
    assert [item.id for item in page.items] == [item.item_id for item in stored]
    assert not page.has_older
    castle = envelope_id("Hrad")
    shown = overview.history(envelope_id=castle).items
    assert [item.id for item in shown] == [
        item.item_id for item in stored if item.envelope_id == castle
    ]


def test_section_7_1_type_filter(bank: Bank, overview: BankOverview):
    for item_type in ItemType:
        found = overview.history(child_id=bank.eva.profile_id, item_type=item_type).items
        expected = Item.objects.filter(child_id=bank.eva.profile_id, type=item_type.value)
        assert {item.id for item in found} == {item.item_id for item in expected}
        assert {item.type for item in found} == {item_type}


@pytest.mark.parametrize(
    ("note", "text", "found"),
    [
        ("saving for a bike", "BIKE", True),
        ("Na nové kolo", "  KOLO ", True),
        ("Šetřím si", "ŠETŘÍM", True),
        ("šetřím", "setrim", False),
        ("Kolo", "\u0160", False),
        ("Do\u030cma", "Ďo", False),
        ("s\u030cetr\u030ci\u0301m", "šetřím", True),
        ("100 % z vysvědčení", "0 %", True),
        ("100", "%", False),
    ],
)
def test_section_7_1_search_ignores_case(
    small_bank: Bank, overview: BankOverview, note: str, text: str, found: bool
):
    small_bank.bonus(small_bank.savings, 100)
    token = small_bank.token(FormKind.BONUS)
    posted = small_bank.ledger.bonus(token, small_bank.savings, 100, note)
    items = overview.history(envelope_id=small_bank.savings, text=text).items
    assert [item.id for item in items] == [posted.items[0].item_id] * found


def test_section_7_1_envelope_filter(bank: Bank, overview: BankOverview):
    castle = envelope_id("Hrad")
    eva = bank.eva.profile_id
    found = overview.history(child_id=eva, envelope_id=castle)
    assert found.items == overview.history(envelope_id=castle).items
    both = overview.history(child_id=eva, envelope_id=castle, item_type=DEPOSIT, text="kapes")
    assert [item.delta_halers for item in both.items] == [800]
    # An envelope of another child finds nothing.
    jan = Profile.objects.get(name="Jan").id
    assert overview.history(child_id=jan, envelope_id=castle).items == ()


@pytest.mark.django_db(transaction=True)
def test_section_7_1_pages_have_every_item_once(small_bank: Bank, overview: BankOverview):
    post_many(small_bank, small_bank.savings, list(range(1, 121)))
    for text in ("", "x"):
        Item.objects.update(note=text)
        pages = [
            overview.history(envelope_id=small_bank.savings, text=text, page=page)
            for page in (1, 2, 3, 4, 10**30)
        ]
        assert [len(page.items) for page in pages] == [50, 50, 20, 0, 0]
        assert [page.has_older for page in pages] == [True, True, False, False, False]
        amounts = [item.delta_halers for page in pages for item in page.items]
        assert amounts == list(range(120, 0, -1))
    with CaptureQueriesContext(connection) as captured:
        overview.history(envelope_id=small_bank.savings)
    # No BEGIN, and not a query for each item.
    assert len(captured) <= 5
    assert all(query["sql"].startswith("SELECT") for query in captured.captured_queries)


def test_section_7_1_full_last_page_has_nothing_older(small_bank: Bank, overview: BankOverview):
    post_many(small_bank, small_bank.savings, [1] * 100)
    assert not overview.history(envelope_id=small_bank.savings, page=2).has_older


def test_section_7_1_empty_filter_and_empty_history(bank: Bank, overview: BankOverview):
    assert overview.history(child_id=bank.eva.profile_id, text="nothing like it").items == ()
    assert overview.history(child_id=Profile.objects.get(name="Jan").id).items == ()


def test_dat_004_historical_name(bank: Bank, overview: BankOverview):
    names = [item.envelope_name for item in overview.history(envelope_id=envelope_id("Hrad")).items]
    assert set(names) == {"Lego"}
    bank.bonus(envelope_id("Hrad"), 100)
    newest = overview.history(envelope_id=envelope_id("Hrad")).items[0]
    assert newest.envelope_name == "Hrad"


def test_opr_017_bonus_of_a_deposit(bank: Bank, overview: BankOverview):
    [deposit] = overview.history(envelope_id=envelope_id("Hrad"), item_type=DEPOSIT).items
    assert (deposit.delta_halers, deposit.note) == (800, "Kapesné")
    assert (deposit.matching_reason, deposit.bonus_halers) == (MatchingReason.CAPPED, 500)
    # An envelope that never had a rule.
    [deposit] = overview.history(envelope_id=envelope_id("Kolo"), item_type=DEPOSIT).items
    assert (deposit.matching_reason, deposit.bonus_halers) == (None, 0)


def test_dat_010_other_side_of_a_transfer(bank: Bank, overview: BankOverview):
    transfers = overview.history(child_id=bank.eva.profile_id, item_type=ItemType.TRANSFER).items
    savings = Envelope.objects.get(id=bank.savings).name
    assert [(item.delta_halers, item.other_envelope_name) for item in transfers] == [
        (700, savings),
        (-700, "Kolo"),
    ]


def test_opr_008_correction_and_its_item(bank: Bank, overview: BankOverview):
    castle = envelope_id("Hrad")
    corrections = overview.history(envelope_id=castle, item_type=ItemType.CORRECTION).items
    assert [(item.delta_halers, item.correction_category) for item in corrections] == [
        (3, CorrectionCategory.NONE),
        (-10, CorrectionCategory.OWN_DEPOSITS),
    ]
    [deposit] = overview.history(envelope_id=castle, item_type=DEPOSIT).items
    assert corrections[0].corrected is None
    assert corrections[1].corrected == CorrectedItem(DEPOSIT, 800, deposit.posted_at_utc_ms)


def test_fr_3_6_interest_shows_its_calculation(small_bank: Bank, overview: BankOverview):
    bank = small_bank
    other = bank.create_envelope("Kolo", halers=5_000, rate_units=300)
    bank.bonus(bank.savings, 100_000)
    bank.settle(SUNDAY + WEEK)
    second, first = overview.history(envelope_id=bank.savings, item_type=INTEREST).items
    assert (first.delta_halers, second.delta_halers) == (1_000, 1_010)
    assert first.interest == InterestFacts(SUNDAY, 100_000, 100, capped=False)
    assert second.interest == InterestFacts(SUNDAY + WEEK, 101_000, 100, capped=False)
    assert first.posted_at_utc_ms == SUNDAY + WEEK
    [_, first] = overview.history(envelope_id=other, item_type=INTEREST).items
    assert first.interest == InterestFacts(SUNDAY, 5_000, 300, capped=False)
    # Together, each keeps the numbers of its own envelope.
    together = overview.history(child_id=bank.eva.profile_id, item_type=INTEREST).items
    bases = {(item.envelope_name, item.interest and item.interest.base_halers) for item in together}
    savings = Envelope.objects.get(id=bank.savings).name
    assert bases == {(savings, 100_000), (savings, 101_000), ("Kolo", 5_000), ("Kolo", 5_150)}


def test_section_7_1_last_point_equals_the_balance(bank: Bank, overview: BankOverview):
    for envelope in Envelope.objects.all():
        points = overview.balance_points(envelope.id)
        operations = Operation.objects.filter(items__envelope=envelope).distinct().count()
        assert len(points) == operations
        if points:
            assert points[-1].balance_halers == ledger.envelope_balance(envelope.id)
    # The deposit and its bonus are one operation.
    assert overview.balance_points(envelope_id("Hrad"))[0].balance_halers == 1_300


@pytest.mark.parametrize("step_ms", [0, 1, 60_000])
def test_section_7_1_at_most_200_points(small_bank: Bank, overview: BankOverview, step_ms: int):
    post_many(small_bank, small_bank.savings, [5] * 1_000, step_ms)
    points = overview.balance_points(small_bank.savings)
    start = small_bank.clock.now_utc_ms()
    assert points[0] == BalancePoint(start, 5)
    assert points[-1] == BalancePoint(start + 999 * step_ms, 5_000)
    assert len(points) == (200 if step_ms else 2)
    assert list(points) == sorted(points, key=lambda point: point.balance_halers)


def test_section_7_1_200_operations_are_all_points(small_bank: Bank, overview: BankOverview):
    post_many(small_bank, small_bank.savings, [5] * 200, step_ms=0)
    assert len(overview.balance_points(small_bank.savings)) == 200


def test_dat_013_points_follow_the_ledger_when_the_clock_was_set_back(
    small_bank: Bank, overview: BankOverview
):
    post_many(small_bank, small_bank.savings, [5, 5, 5], step_ms=-1_000)
    start = small_bank.clock.now_utc_ms()
    assert overview.balance_points(small_bank.savings) == tuple(
        BalancePoint(start, halers) for halers in (5, 10, 15)
    )
