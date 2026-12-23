"""Reading and storing the whole bank (issue #131)."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from django.db import connection, transaction
from django.db.transaction import TransactionManagementError

from domain.backup import BankData
from domain.backup_json import read_bank
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.deposits import DepositLine, DepositPart
from domain.errors import SummaryChanged
from domain.gateway import WriteGateway
from domain.ledger import CorrectionCategory, ItemType
from domain.matching import MatchingTerms, TerminationReason
from domain.matching_rules import MatchingService
from domain.requests import FormKind
from persistence.bank_data import clear_bank, load_bank, store_bank
from persistence.startup import StartupStatus, run_startup_check
from tests.conftest import FIXTURES
from tests.integration.test_models import BANK_TABLES
from tests.integration.test_settlement import SUNDAY, WEEK, Bank

# transaction=True: SQLite checks the links between rows only at a real commit.
pytestmark = pytest.mark.django_db(transaction=True)


def bank_rows() -> dict[str, list[tuple[Any, ...]]]:
    """Every column of every bank table, read without the code under test."""
    rows = {}
    with connection.cursor() as cursor:
        for model in BANK_TABLES:
            table = model._meta.db_table
            cursor.execute(f"SELECT * FROM {table}")  # noqa: S608 - our own tables
            names = [column[0] for column in cursor.description]
            # The automatic number of a breakdown row means nothing and is not exported.
            keep = [
                i for i, name in enumerate(names) if (table, name) != ("completed_cycle_rows", "id")
            ]
            rows[table] = sorted(
                (tuple(row[i] for i in keep) for row in cursor.fetchall()), key=repr
            )
    return rows


def fill(gateway: WriteGateway, clock: FakeClock) -> Bank:
    """A bank with archived records, every type of item and rules that ended in several ways."""
    bank = Bank(gateway, clock)
    matching = MatchingService(gateway)

    def add_rule(envelope_id: str, **terms: Any) -> str:
        token = bank.token(FormKind.CREATE_MATCHING)
        return matching.create(token, envelope_id, MatchingTerms(100, **terms))

    def deposit(*parts: DepositPart) -> str:
        token = bank.token(FormKind.DEPOSIT)
        total = sum(part.amount_halers for part in parts)
        confirmed: Any = ()
        for _ in range(2):
            try:
                posted = bank.ledger.deposit(
                    token, bank.eva.profile_id, total, parts, "Kapesné", confirmed
                )
                return posted.items[0].item_id
            except SummaryChanged as summary:
                confirmed = summary.current
                assert all(isinstance(line, DepositLine) for line in confirmed)
        raise AssertionError("the summary changed twice")

    lego = bank.profiles.create_envelope(
        bank.token(FormKind.CREATE_ENVELOPE),
        bank.eva.profile_id,
        EnvelopeSettings("Lego", "Velký hrad", 250_000),
    )
    bike = bank.create_envelope("Kolo", rate_units=0)
    old = bank.create_envelope("Staré")

    add_rule(lego, budget_halers=500)
    # The bonus follows its deposit, so the items have an order that their IDs do not give.
    first_item = deposit(DepositPart(lego, 800), DepositPart(bike, 300), DepositPart(old, 1))
    stopped = add_rule(lego)
    matching.end(bank.token(FormKind.END_MATCHING), stopped)
    add_rule(lego, min_deposit_halers=5, expires_date=date(2027, 7, 11))
    archived_rule = add_rule(old)

    bank.bonus(bank.savings, 100_000)
    bank.withdraw(bank.savings, 10_000)
    bank.ledger.transfer(bank.token(FormKind.TRANSFER), bank.savings, bike, 700)
    bank.ledger.correct(
        bank.token(FormKind.CORRECTION), lego, -10, CorrectionCategory.OWN_DEPOSITS, "", first_item
    )
    bank.ledger.correct(bank.token(FormKind.CORRECTION), lego, 3, CorrectionCategory.NONE, "Nález")
    bank.withdraw(old, 1)
    bank.profiles.archive_envelope(
        bank.token(FormKind.ARCHIVE_ENVELOPE), old, frozenset({archived_rule})
    )
    jan = bank.create_profile("Jan")
    bank.profiles.archive_profile(bank.token(FormKind.ARCHIVE_PROFILE), jan.profile_id, frozenset())
    bank.settle(SUNDAY + WEEK + 5)
    # Renamed afterwards: the items keep the earlier name.
    bank.profiles.edit_envelope(
        bank.token(FormKind.EDIT_ENVELOPE),
        lego,
        seen=EnvelopeSettings("Lego", "Velký hrad", 250_000),
        settings=EnvelopeSettings("Hrad", "", None),
    )
    return bank


def fixture(name: str) -> BankData:
    return read_bank((FIXTURES / f"{name}.json").read_bytes())


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("valid-*.json")), ids=lambda path: path.stem)
def test_spr_021_round_trip(path: Path):
    candidate = read_bank(path.read_bytes())
    with transaction.atomic():
        store_bank(candidate)
    assert load_bank() == candidate


def test_spr_021_round_trip_of_a_used_bank(
    activated_gateway: WriteGateway, activated_bank: FakeClock
):
    fill(activated_gateway, activated_bank)
    before = bank_rows()
    bank = load_bank()
    assert bank is not None

    items = [item for operation in bank.operations for item in operation.items]
    assert {item.type for item in items} == set(ItemType)
    assert {rule.end and rule.end.reason for rule in bank.rules} == {
        None,
        TerminationReason.EXHAUSTED,
        TerminationReason.DISABLED_BY_PARENT,
        TerminationReason.ARCHIVED_ENVELOPE,
    }
    assert [len(bank.completed_cycles), len(bank.profiles), len(bank.envelopes)] == [2, 2, 5]

    with transaction.atomic():
        clear_bank()
        assert load_bank() is None
        assert not any(bank_rows().values())
        store_bank(bank)
    assert bank_rows() == before
    assert load_bank() == bank
    assert run_startup_check().status is StartupStatus.PASSED


def test_spr_021_nothing_to_load_before_activation():
    assert load_bank() is None


def test_spr_021_few_queries(
    activated_gateway: WriteGateway, activated_bank: FakeClock, django_assert_num_queries: Any
):
    fill(activated_gateway, activated_bank)
    with django_assert_num_queries(8):
        load_bank()


def test_dat_016_changes_need_a_transaction():
    with pytest.raises(TransactionManagementError):
        clear_bank()
    with pytest.raises(TransactionManagementError):
        store_bank(fixture("valid-active-min"))
    assert load_bank() is None
