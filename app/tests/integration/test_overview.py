"""Everything the pages show, read in one place (issue #150)."""

import dataclasses
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from domain.clock import FakeClock
from domain.deposits import DepositPart
from domain.errors import LedgerInconsistent, SummaryChanged, UnknownId
from domain.gateway import WriteGateway
from domain.matching import MatchingTerms
from domain.matching_rules import MatchingService
from domain.requests import FormKind
from persistence.bank import BankStore
from persistence.ledger import LedgerStore
from persistence.models import Envelope, Item, MatchingRule, Profile
from persistence.overview import ActiveRule, BankOverview, EnvelopeRow
from tests.integration.test_bank_data import fill
from tests.integration.test_settlement import Bank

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
        with pytest.raises(LedgerInconsistent) as error:
            read()
        assert error.value.matching_id == limited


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
