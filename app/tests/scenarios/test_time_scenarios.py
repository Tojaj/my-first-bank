"""The acceptance examples of the specification about time (#89)."""

from datetime import time

import pytest

from domain.requests import FormKind
from domain.schedule import Schedule
from tests.scenarios.family_bank import ZONE, FamilyBank, metrics, prague

# Real commits: the tick closes its connection, and with it a transaction around the test.
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("started")]


def test_tim_002_late_tick():
    bank = FamilyBank()
    bank.deposit(bank.savings, 100_000)
    bank.clock.set(prague("2026-07-12", "18:02"))
    bank.deposit(bank.savings, 50_000)
    bank.tick_at("2026-07-12", "18:03")

    assert bank.balance(bank.savings) == 151_000
    assert bank.metrics(bank.savings) == metrics(own_deposits=150_000, interest=1_000)
    assert bank.items(bank.savings) == [
        ("CHILD_DEPOSIT", 100_000),
        ("INTEREST", 1_000),
        ("CHILD_DEPOSIT", 50_000),
    ]
    assert bank.cycles() == [bank.first_cycle]


def test_tim_007_short_first_period():
    bank = FamilyBank()
    bank.clock.set(prague("2026-07-12", "17:59"))
    lego = bank.create_envelope("Lego")
    bank.deposit(lego, 100_000)
    bank.tick_at("2026-07-12", "18:00")

    assert bank.balance(lego) == 101_000
    assert bank.metrics(lego) == metrics(own_deposits=100_000, interest=1_000)
    assert bank.items(lego) == [("CHILD_DEPOSIT", 100_000), ("INTEREST", 1_000)]


def test_tim_002_rate_change_after_the_deadline():
    bank = FamilyBank()
    bank.deposit(bank.savings, 100_000)
    bank.clock.set(prague("2026-07-12", "18:02"))
    bank.configuration.change_global_rate(
        bank.token(FormKind.CHANGE_GLOBAL_RATE), 100, 200, prague("2026-07-19", "18:00")
    )
    assert bank.balance(bank.savings) == 101_000
    bank.tick_at("2026-07-19", "18:00")

    assert bank.balance(bank.savings) == 103_020
    assert bank.metrics(bank.savings) == metrics(own_deposits=100_000, interest=3_020)
    assert bank.items(bank.savings) == [
        ("CHILD_DEPOSIT", 100_000),
        ("INTEREST", 1_000),
        ("INTEREST", 2_020),
    ]
    assert bank.cycle_rows(bank.savings, "rate_units") == [(100,), (200,)]


def test_tim_009_sunday_to_wednesday():
    bank = FamilyBank()
    bank.deposit(bank.savings, 100_000)
    bank.tick_at("2026-07-12", "18:00")
    bank.clock.set(prague("2026-07-13", "09:00"))
    bank.configuration.change_schedule(
        bank.token(FormKind.CHANGE_SCHEDULE),
        bank.schedule,
        Schedule(ZONE, 3, time(18, 0)),
        prague("2026-07-15", "18:00"),
    )
    for day in ("2026-07-15", "2026-07-19", "2026-07-22"):
        bank.tick_at(day, "18:00")

    assert bank.cycles() == [
        prague(day, "18:00") for day in ("2026-07-12", "2026-07-15", "2026-07-22")
    ]
    assert bank.balance(bank.savings) == 103_030
    assert bank.metrics(bank.savings) == metrics(own_deposits=100_000, interest=3_030)
    assert bank.items(bank.savings) == [
        ("CHILD_DEPOSIT", 100_000),
        ("INTEREST", 1_000),
        ("INTEREST", 1_010),
        ("INTEREST", 1_020),
    ]


def test_tim_010_eight_weeks_off():
    bank = FamilyBank()
    bank.deposit(bank.savings, 100_000)
    bank.tick_at("2026-08-31", "09:00")

    assert len(bank.cycles()) == 8
    assert bank.cycles()[-1] == prague("2026-08-30", "18:00")
    assert bank.balance(bank.savings) == 108_285
    assert bank.metrics(bank.savings) == metrics(own_deposits=100_000, interest=8_285)
    # Without the carried remainder, the fifth would be 1 040.
    interests = [1_000, 1_010, 1_020, 1_030, 1_041, 1_051, 1_061, 1_072]
    assert bank.items(bank.savings) == [
        ("CHILD_DEPOSIT", 100_000),
        *(("INTEREST", halers) for halers in interests),
    ]


def test_tim_001_autumn_clock_change():
    bank = FamilyBank("2026-10-18")
    bank.deposit(bank.savings, 100_000)
    bank.tick_at("2026-10-18", "18:00")
    # 17:00 by the summer offset; the clocks went back an hour that morning.
    bank.tick_at("2026-10-25", "17:00")
    assert bank.cycles() == [1_792_339_200_000]
    bank.tick_at("2026-10-25", "18:00")

    assert bank.cycles() == [1_792_339_200_000, 1_792_947_600_000]
    assert bank.balance(bank.savings) == 102_010
    assert bank.metrics(bank.savings) == metrics(own_deposits=100_000, interest=2_010)
    assert bank.items(bank.savings) == [
        ("CHILD_DEPOSIT", 100_000),
        ("INTEREST", 1_000),
        ("INTEREST", 1_010),
    ]
