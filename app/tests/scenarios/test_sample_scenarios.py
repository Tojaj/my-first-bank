"""The sample scenarios of the specification, from activation to the final balance (#89)."""

import pytest

from domain.ledger import MatchingReason, interest_operation_id
from domain.matching import TerminationReason
from persistence.ledger import LedgerStore
from tests.scenarios.family_bank import FamilyBank, metrics, prague

# Real commits: the tick closes its connection, and with it a transaction around the test.
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("started")]


def test_section_6_balance():
    bank = FamilyBank()
    bank.deposit(bank.savings, 100_000)
    bank.bonus(bank.savings, 50_000)

    assert bank.balance(bank.savings) == 150_000
    assert bank.metrics(bank.savings) == metrics(own_deposits=100_000, bonuses=50_000)
    assert bank.items(bank.savings) == [("CHILD_DEPOSIT", 100_000), ("PARENT_BONUS", 50_000)]


def test_section_6_matching_1():
    bank = FamilyBank()
    rule = bank.add_rule(bank.savings)
    operation = bank.deposit(bank.savings, 60_000)

    assert bank.balance(bank.savings) == 120_000
    assert bank.metrics(bank.savings) == metrics(own_deposits=60_000, bonuses=60_000)
    assert bank.items(bank.savings) == [("CHILD_DEPOSIT", 60_000), ("MATCHING", 60_000)]
    assert [item.matching_reason for item in operation.items] == [MatchingReason.APPLIED, None]
    state = bank.rule(rule)
    assert (state.terms.budget_halers, state.drawn_halers) == (100_000, 60_000)
    assert state.termination_reason is None


def test_section_6_matching_2():
    bank = FamilyBank()
    rule = bank.add_rule(bank.savings)
    operation = bank.deposit(bank.savings, 150_000)

    assert bank.balance(bank.savings) == 250_000
    assert bank.metrics(bank.savings) == metrics(own_deposits=150_000, bonuses=100_000)
    assert bank.items(bank.savings) == [("CHILD_DEPOSIT", 150_000), ("MATCHING", 100_000)]
    assert [item.matching_reason for item in operation.items] == [MatchingReason.CAPPED, None]
    state = bank.rule(rule)
    assert state.drawn_halers == 100_000
    assert state.termination_reason is TerminationReason.EXHAUSTED


def test_section_6_transfer():
    bank = FamilyBank()
    lego = bank.create_envelope("Lego")
    bank.deposit(bank.savings, 100_000)
    rule = bank.add_rule(lego)
    operation = bank.transfer(bank.savings, lego, 30_000)

    assert (bank.balance(bank.savings), bank.balance(lego)) == (70_000, 30_000)
    assert bank.metrics(bank.savings) == metrics(own_deposits=100_000, net_transfers=-30_000)
    assert bank.metrics(lego) == metrics(net_transfers=30_000)
    assert bank.items(bank.savings) == [("CHILD_DEPOSIT", 100_000), ("TRANSFER", -30_000)]
    assert bank.items(lego) == [("TRANSFER", 30_000)]
    assert [item.envelope_id for item in operation.items] == [bank.savings, lego]
    assert bank.rule(rule).drawn_halers == 0


def test_section_6_interest():
    bank = FamilyBank()
    bank.deposit(bank.savings, 100_000)
    bank.tick_at("2026-07-12", "18:00")

    assert bank.balance(bank.savings) == 101_000
    assert bank.metrics(bank.savings) == metrics(own_deposits=100_000, interest=1_000)
    assert bank.items(bank.savings) == [("CHILD_DEPOSIT", 100_000), ("INTEREST", 1_000)]
    operation = LedgerStore().find_operation(interest_operation_id(str(bank.first_cycle)))
    assert operation is not None
    assert [item.cycle_id for item in operation.items] == [str(bank.first_cycle)]
    fields = ("base_halers", "rate_units", "rate_source_kind", "interest_halers", "capped")
    assert bank.cycle_rows(bank.savings, *fields) == [(100_000, 100, "global", 1_000, False)]


def test_section_6_missing_settlements():
    bank = FamilyBank()
    bank.deposit(bank.savings, 100_000)
    # Off for three weeks; the first tick after the start settles them all.
    bank.tick_at("2026-07-27", "09:00")

    sundays = [prague(day, "18:00") for day in ("2026-07-12", "2026-07-19", "2026-07-26")]
    assert bank.cycles() == sundays
    assert bank.balance(bank.savings) == 103_030
    assert bank.metrics(bank.savings) == metrics(own_deposits=100_000, interest=3_030)
    assert bank.items(bank.savings) == [
        ("CHILD_DEPOSIT", 100_000),
        ("INTEREST", 1_000),
        ("INTEREST", 1_010),
        ("INTEREST", 1_020),
    ]


def test_opr_009_correction_keeps_the_drawdown():
    bank = FamilyBank()
    rule = bank.add_rule(bank.savings)
    bank.deposit(bank.savings, 50_000)
    bank.correct_own_deposits(bank.savings, -40_000)

    assert bank.balance(bank.savings) == 60_000
    assert bank.metrics(bank.savings) == metrics(own_deposits=10_000, bonuses=50_000)
    assert bank.items(bank.savings) == [
        ("CHILD_DEPOSIT", 50_000),
        ("MATCHING", 50_000),
        ("CORRECTION", -40_000),
    ]
    state = bank.rule(rule)
    assert (state.terms.budget_halers, state.drawn_halers) == (100_000, 50_000)
    assert state.termination_reason is None
