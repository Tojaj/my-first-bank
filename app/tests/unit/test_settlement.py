"""Rows and items of one interest cycle (issue #82)."""

import pytest

from domain.interest import RatePeriod
from domain.ledger import ItemType, PlannedItem
from domain.settlement import (
    AssessedEnvelope,
    CycleRow,
    RateSource,
    assess_envelope,
    interest_items,
)


def assess(balance: int, individual: int | None = None, carry: int = 0) -> CycleRow:
    envelope = AssessedEnvelope("lego", "eva", balance, individual, carry)
    return assess_envelope(envelope, 100, RatePeriod.WEEK)


def test_tim_024_row_has_the_whole_calculation():
    assert assess(100_050, carry=9_999) == CycleRow(
        envelope_id="lego",
        child_id="eva",
        base_halers=100_050,
        rate_units=100,
        rate_source=RateSource.GLOBAL,
        interest_halers=1_001,
        capped=False,
        carry_after=4_999,
    )


@pytest.mark.parametrize(
    ("individual", "expected"),
    [
        (None, (100, RateSource.GLOBAL, 1_000)),
        (0, (0, RateSource.INDIVIDUAL, 0)),
        (100, (100, RateSource.INDIVIDUAL, 1_000)),
        (200, (200, RateSource.INDIVIDUAL, 2_000)),
    ],
)
def test_tim_022_individual_rate_goes_first(
    individual: int | None, expected: tuple[int, RateSource, int]
):
    row = assess(100_000, individual)
    assert (row.rate_units, row.rate_source, row.interest_halers) == expected


def test_tim_022_rate_period_of_the_bank():
    envelope = AssessedEnvelope("lego", "eva", 40_000, None, 360_000)
    row = assess_envelope(envelope, 100, RatePeriod.YEAR)
    assert (row.interest_halers, row.carry_after) == (8, 200_000)


def test_tim_023_capped_row():
    row = assess(9_999_999_900)
    assert (row.interest_halers, row.capped, row.carry_after) == (99, True, 0)


def test_tim_003_only_positive_interest_has_an_item():
    rows = [
        CycleRow(envelope_id, "eva", 1, 100, RateSource.GLOBAL, interest, False, 0)
        for envelope_id, interest in (("lego", 1), ("bike", 0), ("trip", 20))
    ]
    assert interest_items("123", rows) == [
        PlannedItem("lego", ItemType.INTEREST, 1, cycle_id="123"),
        PlannedItem("trip", ItemType.INTEREST, 20, cycle_id="123"),
    ]
    assert interest_items("123", rows[1:2]) == []
