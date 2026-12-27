"""Allocation of a child's deposit and its matching (issues #42 and #87)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.deposits import (
    DepositLine,
    DepositPart,
    MatchedLine,
    allocate_deposit,
    match_deposit,
    split_evenly,
)
from domain.errors import AllocationExceedsTotal, AmountOutOfRangeError
from domain.ledger import MatchingReason
from domain.matching import MatchingOutcome, MatchingRule, MatchingTerms
from domain.money import MAX_MONEY_HALERS


def allocate(total: int, *parts: tuple[str, int]) -> list[tuple[str, int, int]]:
    """Allocate with the default envelope "savings"; return the lines as tuples."""
    lines = allocate_deposit(total, [DepositPart(*part) for part in parts], "savings")
    return [(line.envelope_id, line.amount_halers, line.remainder_halers) for line in lines]


def test_opr_001_remainder_goes_to_the_default_envelope():
    assert allocate(100_000, ("lego", 30_000), ("bike", 20_000)) == [
        ("lego", 30_000, 0),
        ("bike", 20_000, 0),
        ("savings", 50_000, 50_000),
    ]


@pytest.mark.parametrize("total", [1, 100_000, MAX_MONEY_HALERS])
def test_opr_001_unallocated_deposit_goes_to_the_default_envelope(total: int):
    assert allocate(total) == [("savings", total, total)]


def test_opr_001_fully_allocated_deposit_has_no_remainder():
    assert allocate(50_000, ("lego", 30_000), ("bike", 20_000)) == [
        ("lego", 30_000, 0),
        ("bike", 20_000, 0),
    ]
    assert allocate(100, ("savings", 100)) == [("savings", 100, 0)]


@pytest.mark.parametrize(
    ("total", "share"),
    [
        (10_000, 3_300),
        (30_000, 10_000),
        (10_050, 3_300),
        # Exactly 1 Kč for each, and one haler less.
        (300, 100),
        (299, 99),
        (2, 0),
    ],
)
def test_opr_001_even_split(total: int, share: int):
    parts = split_evenly(total, ["savings", "lego", "bike"])
    assert parts == [DepositPart(name, share) for name in ("savings", "lego", "bike")]


@given(st.integers(1, MAX_MONEY_HALERS), st.integers(1, 30))
def test_opr_001_even_split_leaves_little_for_the_default_envelope(total: int, count: int):
    parts = split_evenly(total, [str(number) for number in range(count)])
    unit = 100 if total >= 100 * count else 1
    assert 0 <= total - sum(part.amount_halers for part in parts) < unit * count


def test_opr_002_excessive_allocation_is_refused():
    with pytest.raises(AllocationExceedsTotal) as raised:
        allocate(100_000, ("lego", 70_000), ("bike", 50_000))
    assert raised.value.excess_halers == 20_000
    with pytest.raises(AllocationExceedsTotal) as raised:
        allocate(100, ("lego", 101))
    assert raised.value.excess_halers == 1


def test_opr_003_zero_part_creates_no_line():
    assert allocate(100_000, ("lego", 30_000), ("bike", 0)) == [
        ("lego", 30_000, 0),
        ("savings", 70_000, 70_000),
    ]
    assert allocate(100, ("lego", 0), ("savings", 0)) == [("savings", 100, 100)]
    assert allocate(100, ("savings", 0), ("lego", 100)) == [("lego", 100, 0)]


def test_opr_004_repeated_envelope_is_merged():
    assert allocate(100_000, ("lego", 30_000), ("lego", 20_000)) == [
        ("lego", 50_000, 0),
        ("savings", 50_000, 50_000),
    ]


def test_opr_004_remainder_is_added_to_the_manual_part():
    assert allocate(100_000, ("savings", 20_000), ("lego", 30_000)) == [
        ("savings", 70_000, 50_000),
        ("lego", 30_000, 0),
    ]


@pytest.mark.parametrize("total", [0, -1, MAX_MONEY_HALERS + 1])
def test_opr_005_total_must_be_positive_and_in_range(total: int):
    with pytest.raises(AmountOutOfRangeError) as raised:
        allocate(total)
    assert (raised.value.amount, raised.value.minimum) == (total, 1)


@pytest.mark.parametrize("invalid", [-10_000, MAX_MONEY_HALERS + 1])
def test_opr_005_parts_are_checked_before_they_are_summed(invalid: int):
    # Two parts of one envelope, whose sum would hide the negative one.
    with pytest.raises(AmountOutOfRangeError) as raised:
        allocate(50_000, ("lego", 60_000), ("lego", invalid))
    assert (raised.value.amount, raised.value.minimum) == (invalid, 0)


AMOUNTS = st.one_of(st.integers(0, 3), st.integers(0, MAX_MONEY_HALERS))


@given(
    parts=st.lists(st.tuples(st.sampled_from(["savings", "lego", "bike"]), AMOUNTS), max_size=6),
    remainder=AMOUNTS,
)
def test_opr_004_lines_sum_to_the_total_and_are_positive_property(
    parts: list[tuple[str, int]], remainder: int
):
    entered = sum(amount for _, amount in parts)
    total = min(max(entered + remainder, 1), MAX_MONEY_HALERS)
    if entered > total:
        with pytest.raises(AllocationExceedsTotal):
            allocate(total, *parts)
        return

    lines = allocate(total, *parts)

    assert sum(amount for _, amount, _ in lines) == total
    assert all(amount > 0 for _, amount, _ in lines)
    assert len({envelope_id for envelope_id, _, _ in lines}) == len(lines)
    for envelope_id, amount, automatic in lines:
        manual = sum(part for id, part in parts if id == envelope_id)
        assert amount == manual + automatic
        assert automatic == (total - entered if envelope_id == "savings" else 0)


def test_opr_010_each_line_is_matched_by_its_own_rule():
    lines = (DepositLine("lego", 30), DepositLine("bike", 40), DepositLine("savings", 70, 50))
    lego = MatchingRule("a", "lego", MatchingTerms(50), None, 0, None)
    savings = MatchingRule("b", "savings", MatchingTerms(100, 71, 500), None, 100, None)

    # The rule of an envelope that gets nothing plays no part.
    rules = {"lego": lego, "bike": None, "savings": savings, "other": lego}
    assert match_deposit(lines, rules, 0) == (
        MatchedLine(
            DepositLine("lego", 30, 0, 15),
            MatchingOutcome("a", MatchingReason.APPLIED, 15, None, None),
        ),
        MatchedLine(DepositLine("bike", 40), None),
        MatchedLine(
            DepositLine("savings", 70, 50, 0),
            MatchingOutcome("b", MatchingReason.BELOW_MINIMUM, 0, 400, None),
        ),
    )


def test_opr_013_line_is_matched_only_before_the_end():
    rules = {"lego": MatchingRule("a", "lego", MatchingTerms(100), 1_000, 0, None)}
    lines = (DepositLine("lego", 30),)
    assert [match_deposit(lines, rules, now)[0].line.bonus_halers for now in (999, 1_000)] == [
        30,
        0,
    ]
