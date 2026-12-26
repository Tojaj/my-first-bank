"""Store databases of the current tables, on which later versions test their update (SPR-031).

Run it once after a release that changed the tables, before the next migration is written:

    cd app && uv run python -m tests.store_databases

It writes `tests/fixtures/databases/<number of the last migration>/`: SQL text, so that a diff is
readable. It refuses to change a directory that exists. All names, passwords and instants are made
up, and the same code writes the same files.

`tests/integration/test_stored_databases.py` finds them by itself.
"""

import argparse
import itertools
import os
import sqlite3
import tempfile
import uuid
from collections.abc import Callable
from contextlib import closing
from datetime import date, time
from pathlib import Path
from unittest import mock

import django

import tests.dev_env  # noqa: F401 - sets the secret key that the settings need

# Before Django is set up: the database of the developer must stay out of this.
_directory = tempfile.TemporaryDirectory()
os.environ["MFB_DB_PATH"] = str(Path(_directory.name) / "db.sqlite3")
os.environ["DJANGO_SETTINGS_MODULE"] = "mfb.settings"
django.setup()

# After django.setup(), because models need a configured Django.
from django.contrib.auth.hashers import make_password  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.db import connection  # noqa: E402

from domain.bank_store import EnvelopeSettings  # noqa: E402
from domain.clock import FakeClock  # noqa: E402
from domain.deposits import DepositPart  # noqa: E402
from domain.ledger import CorrectionCategory  # noqa: E402
from domain.matching import MatchingTerms  # noqa: E402
from domain.requests import FormKind  # noqa: E402
from domain.schedule import Schedule  # noqa: E402
from persistence.bank import BankStore  # noqa: E402
from persistence.gateway import DomainWriteGateway  # noqa: E402
from persistence.models import AppState, ParentAccount  # noqa: E402
from persistence.settlement import InterestSettler  # noqa: E402
from persistence.startup import run_startup_check  # noqa: E402
from tests.scenarios.family_bank import ZONE, FamilyBank, prague  # noqa: E402

DATABASES = Path(__file__).parent / "fixtures" / "databases"
PASSWORD = "throwaway password"  # noqa: S105 - test data


def add_parent(sign_in_name: str, display_name: str, failed_attempts: int = 0) -> None:
    ParentAccount.objects.create(
        sign_in_name=sign_in_name,
        display_name=display_name,
        password=make_password(PASSWORD, salt="throwaway-salt"),
        failed_attempts=failed_attempts,
    )


def empty(clock: FakeClock) -> None:
    """A parent account, no bank."""
    clock.set(prague("2026-07-12", "17:00"))
    add_parent("jana", "Jana")


def history(clock: FakeClock) -> None:
    """Three weeks of a bank with every kind of item, rule and cycle; the next is in two days."""
    add_parent("jana", "Jana")
    add_parent("petr", "Petr", failed_attempts=2)
    bank = FamilyBank(clock=clock)  # Eva; Sunday 18:00, 1 % per week

    def envelope(child_id: str, name: str, description: str = "", goal: int | None = None) -> str:
        settings = EnvelopeSettings(name, description, goal)
        return bank.profiles.create_envelope(
            bank.token(FormKind.CREATE_ENVELOPE), child_id, settings
        )

    def child(name: str) -> tuple[str, str]:
        new = bank.profiles.create_profile(bank.token(FormKind.CREATE_PROFILE), name)
        return new.profile_id, new.default_envelope_id

    def rule(
        envelope_id: str,
        coefficient: int,
        minimum: int = 0,
        budget: int | None = None,
        expires: date | None = None,
    ) -> str:
        terms = MatchingTerms(coefficient, minimum, budget, expires)
        return bank.matching.create(bank.token(FormKind.CREATE_MATCHING), envelope_id, terms)

    def deposit(child_id: str, total: int, parts: dict[str, int], note: str = "") -> str:
        """Returns the ID of the first item."""
        split = [DepositPart(envelope_id, halers) for envelope_id, halers in parts.items()]
        summary = bank.ledger.preview_deposit(child_id, total, split, note)
        confirmed = [line.line for line in summary]
        token = bank.token(FormKind.DEPOSIT)
        return bank.ledger.deposit(token, child_id, total, split, note, confirmed).items[0].item_id

    def set_rate(envelope_id: str, units: int, next_cycle: int) -> None:
        bank.profiles.change_envelope_rate(
            bank.token(FormKind.CHANGE_ENVELOPE_RATE),
            envelope_id,
            None,
            units,
            next_cycle,
            seen_global_units=100,
        )

    # First week.
    eva = bank.profile_id
    bike = envelope(eva, "Kolo", "Červené, s košíkem", 800_000)
    trip = envelope(eva, "Výlet 'k moři'")
    gifts = envelope(eva, "Dárky")
    old = envelope(eva, "Stará obálka")
    adam, adam_savings = child("Adam")
    ota, ota_savings = child("Ota")

    set_rate(bike, 250, bank.first_cycle)
    set_rate(gifts, 0, bank.first_cycle)
    bike_rule = rule(bike, 50, minimum=10_000, budget=100_000)
    trip_rule = rule(trip, 1)
    rule(gifts, 100, expires=date(2026, 7, 15))
    rule(old, 100)
    rule(ota_savings, 100)
    # applied, zeroNoItem, applied, and the rest without a rule
    first = deposit(eva, 150_033, {bike: 60_000, trip: 33, gifts: 5_000}, "Od babičky; k svátku")
    deposit(adam, 12_345, {})
    deposit(eva, 5_000, {bike: 5_000})  # belowMinimum
    bank.tick_at("2026-07-12", "18:00")

    # Second week.
    clock.set(prague("2026-07-16", "09:30"))
    deposit(eva, 2_000, {gifts: 2_000})  # expired
    deposit(eva, 200_000, {bike: 200_000})  # capped, and exhausts the rule
    deposit(eva, 10_000, {bike: 10_000})  # inactive, because the rule has ended
    bank.matching.end(bank.token(FormKind.END_MATCHING), trip_rule)
    deposit(eva, 3_000, {trip: 3_000})  # inactive
    rule(gifts, 100)  # records that the one before it expired
    bank.bonus(adam_savings, 7_700)
    bank.withdraw(bank.savings, 20_000)
    bank.transfer(bank.savings, old, 1_500)
    bank.transfer(old, trip, 1_500)
    for category, delta in (
        (CorrectionCategory.OWN_DEPOSITS, -100),
        (CorrectionCategory.BONUSES, 200),
        (CorrectionCategory.INTERESTS, -3),
        (CorrectionCategory.WITHDRAWALS, 400),
        (CorrectionCategory.NONE, 50),
    ):
        bank.ledger.correct(
            bank.token(FormKind.CORRECTION),
            bike,
            delta,
            category,
            "Překlep",
            first if category is CorrectionCategory.OWN_DEPOSITS else None,
        )
    bank.tick_at("2026-07-19", "18:00")

    # Third week: put away what has no money, change the settings of the bank.
    clock.set(prague("2026-07-22", "20:15"))
    old_rule = open_rules(old)
    bank.profiles.archive_envelope(bank.token(FormKind.ARCHIVE_ENVELOPE), old, old_rule)
    ota_rule = open_rules(ota_savings)
    bank.profiles.archive_profile(bank.token(FormKind.ARCHIVE_PROFILE), ota, ota_rule)
    bank.configuration.change_global_rate(
        bank.token(FormKind.CHANGE_GLOBAL_RATE), 100, 75, prague("2026-07-26", "18:00")
    )
    bank.tick_at("2026-07-26", "18:01")
    DomainWriteGateway(clock, InterestSettler()).close_interest_banner(
        prague("2026-07-19", "18:00")
    )
    saturday = Schedule(ZONE, 6, time(9, 0))
    bank.configuration.change_schedule(
        bank.token(FormKind.CHANGE_SCHEDULE), bank.schedule, saturday, prague("2026-08-01", "09:00")
    )
    clock.set(prague("2026-07-30", "12:00"))
    assert bank.rule(bike_rule).termination_reason is not None


def due(clock: FakeClock) -> None:
    """The bank of `history` after the server was off for the cycles of 1 and 8 August."""
    history(clock)
    clock.set(prague("2026-08-10", "12:00"))


def open_rules(envelope_id: str) -> frozenset[str]:
    rule = BankStore().open_rule(envelope_id)
    return frozenset() if rule is None else frozenset({rule.id})


def as_sql(build: Callable[[FakeClock], None]) -> str:
    """Fill a new database and return it as SQL."""
    database = Path(_directory.name) / f"{build.__name__}.sqlite3"
    connection.close()
    connection.settings_dict["NAME"] = str(database)
    call_command("migrate", verbosity=0)
    AppState.objects.create(id=1, token_key="throwaway-token-key")  # noqa: S106 - test data
    run_startup_check()
    clock = FakeClock(0)
    # IDs that count from 1 instead of random ones.
    ids = (uuid.UUID(int=number, version=4) for number in itertools.count(1))
    with mock.patch("uuid.uuid4", side_effect=ids):
        build(clock)
    with connection.cursor() as cursor:
        cursor.execute("UPDATE django_migrations SET applied = '2026-07-12 15:00:00'")
    connection.close()
    with closing(sqlite3.connect(database)) as db:
        lines = [f"-- clock: {clock.now_utc_ms()}", *db.iterdump()]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Store databases of the current tables.")
    migrations = Path(__file__).parents[1] / "persistence" / "migrations"
    last = max(path.stem for path in migrations.glob("[0-9]*.py"))
    parser.add_argument("directory", nargs="?", type=Path, default=DATABASES / last[:4])
    directory: Path = parser.parse_args().directory
    if directory.exists():
        parser.error(f"{directory} exists, and stored databases are never changed")
    # All of them before the first file: a failure must not leave a part of the directory.
    texts = {build.__name__: as_sql(build) for build in (empty, history, due)}
    directory.mkdir(parents=True)
    for name, text in texts.items():
        (directory / f"{name}.sql").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
