"""The full check of a bank: one consistent bank, and single changes that break it (DAT-013)."""

import traceback
from collections.abc import Callable
from dataclasses import replace
from datetime import date, time
from typing import Any

import pytest

from domain.backup import (
    BackupEnvelope,
    BackupProfile,
    BackupRule,
    BankData,
    CompletedCycle,
    RuleEnd,
)
from domain.backup_check import BackupCheck, check_bank
from domain.bank_store import BankConfiguration, EnvelopeSettings
from domain.errors import BackupRefused, InconsistentBackup
from domain.interest import RatePeriod
from domain.ledger import (
    CorrectionCategory,
    ItemType,
    MatchingReason,
    PostedItem,
    PostedOperation,
)
from domain.matching import MatchingTerms, TerminationReason
from domain.money import MAX_MONEY_HALERS
from domain.schedule import NextCycle, Schedule
from domain.settlement import CycleRow, RateSource


def _id(number: int) -> str:
    return f"{number:08x}-0000-4000-8000-000000000000"


ANNA, BEN = _id(1), _id(2)
SAVINGS, BIKE, TOY, OLD, BEN_SAVINGS = (_id(0x11 + index) for index in range(5))
# SAVINGS: active with a budget. BIKE: exhausted. TOY, which was once archived: two ended ones.
ACTIVE, EXHAUSTED, ENDED, EXPIRED = (_id(0x21 + index) for index in range(4))
UNKNOWN = _id(0xFF)

HOUR = 3_600_000
WEEK = 7 * 24 * HOUR
ACTIVATED = 1_783_871_880_000
FIRST = 1_783_872_000_000  # Sunday 2026-07-12 18:00 in Prague
SECOND, NEXT = FIRST + WEEK, FIRST + 2 * WEEK
END = FIRST + 9 * 24 * HOUR

DEPOSIT, BEN_BONUS, BIKE_DEPOSIT, BIKE_BONUS = (_id(0x31 + index) for index in range(4))
SMALL_DEPOSIT, LAST_DEPOSIT, LAST_BONUS, LATE_DEPOSIT = (_id(0x41 + index) for index in range(4))
OUT, IN, FIX, PAID_OUT = (_id(0x51 + index) for index in range(4))
EXPIRED_DEPOSIT, INACTIVE_DEPOSIT, BIG_DEPOSIT, BIG_BONUS = (
    _id(0x61 + index) for index in range(4)
)


def _item(
    item_id: str, envelope: str, kind: ItemType, delta: int, child: str = ANNA, **fields: Any
) -> PostedItem:
    values: dict[str, Any] = {
        "envelope_name_at_time": "Old name",
        "note": "",
        "correction_category": None,
        "correction_ref_item_id": None,
    }
    return PostedItem(
        item_id=item_id,
        child_id=child,
        envelope_id=envelope,
        type=kind,
        delta_halers=delta,
        **values | fields,
    )


def _deposit(
    item_id: str, envelope: str, amount: int, rule: str, reason: MatchingReason
) -> PostedItem:
    return _item(
        item_id,
        envelope,
        ItemType.CHILD_DEPOSIT,
        amount,
        matching_id=rule,
        matching_reason=reason,
    )


def _matching(item_id: str, envelope: str, amount: int, rule: str, source: str) -> PostedItem:
    return _item(
        item_id,
        envelope,
        ItemType.MATCHING,
        amount,
        matching_id=rule,
        source_deposit_item_id=source,
    )


def _operation(sequence: int, *items: PostedItem) -> PostedOperation:
    # The same time for all: the check must not look at it.
    return PostedOperation(_id(0x1000 + sequence), sequence, ACTIVATED, items)


def _interest(sequence: int, cycle: int, *paid: tuple[str, str, int]) -> PostedOperation:
    items = tuple(
        _item(
            _id(sequence * 0x10000 + index),
            envelope,
            ItemType.INTEREST,
            amount,
            child,
            cycle_id=str(cycle),
        )
        for index, (child, envelope, amount) in enumerate(paid)
    )
    return PostedOperation(f"interest:{cycle}", sequence, ACTIVATED, items)


GLOBAL, INDIVIDUAL = RateSource.GLOBAL, RateSource.INDIVIDUAL

BANK = BankData(
    configuration=BankConfiguration(
        schedule=Schedule("Europe/Prague", 7, time(18, 0)),
        rate_period=RatePeriod.WEEK,
        global_rate_units=20,
        activated_at_utc_ms=ACTIVATED,
        next_cycle=NextCycle(date(2026, 7, 26), time(18, 0), NEXT, "Europe/Prague", 7200),
    ),
    completed_cycles=(
        CompletedCycle(
            FIRST,
            FIRST,
            (
                CycleRow(SAVINGS, ANNA, 20_050, 20, GLOBAL, 40, False, 1_000),
                CycleRow(BIKE, ANNA, 2_000, 10_000, INDIVIDUAL, 2_000, False, 0),
                CycleRow(TOY, ANNA, 0, 0, INDIVIDUAL, 0, False, 0),
                CycleRow(BEN_SAVINGS, BEN, MAX_MONEY_HALERS - 5, 20, GLOBAL, 5, True, 9_880),
            ),
        ),
        CompletedCycle(
            SECOND,
            SECOND + 30,
            (
                CycleRow(SAVINGS, ANNA, 20_240, 20, GLOBAL, 40, False, 5_800),
                CycleRow(BIKE, ANNA, 5_900, 10_000, INDIVIDUAL, 5_900, False, 0),
                CycleRow(BEN_SAVINGS, BEN, 999, 20, GLOBAL, 2, False, 9_860),
            ),
        ),
    ),
    profiles=(
        BackupProfile(ANNA, "Anna", False, SAVINGS),
        BackupProfile(BEN, "Ben", False, BEN_SAVINGS),
    ),
    envelopes=(
        BackupEnvelope(SAVINGS, ANNA, EnvelopeSettings("Savings"), None, False, True),
        BackupEnvelope(BIKE, ANNA, EnvelopeSettings("Bike", "Red", 500), 10_000, False, False),
        BackupEnvelope(TOY, ANNA, EnvelopeSettings("Toy"), 0, False, False),
        BackupEnvelope(OLD, ANNA, EnvelopeSettings("Old"), None, True, False),
        BackupEnvelope(BEN_SAVINGS, BEN, EnvelopeSettings("Savings"), None, False, True),
    ),
    rules=(
        BackupRule(ACTIVE, SAVINGS, MatchingTerms(10, 1_000, 1_000), None, None, ACTIVATED),
        BackupRule(
            EXHAUSTED,
            BIKE,
            MatchingTerms(100, 0, 1_500),
            None,
            RuleEnd(TerminationReason.EXHAUSTED, ACTIVATED),
            ACTIVATED,
        ),
        BackupRule(
            ENDED,
            TOY,
            MatchingTerms(100, 0, 700),
            None,
            RuleEnd(TerminationReason.ARCHIVED_ENVELOPE, ACTIVATED),
            ACTIVATED,
        ),
        BackupRule(
            EXPIRED,
            TOY,
            MatchingTerms(100, expires_date=date(2026, 7, 20)),
            END,
            RuleEnd(TerminationReason.EXPIRED, END),
            ACTIVATED,
        ),
    ),
    operations=(
        _operation(1, _item(DEPOSIT, SAVINGS, ItemType.CHILD_DEPOSIT, 20_050, note="Birthday")),
        _operation(
            2, _item(BEN_BONUS, BEN_SAVINGS, ItemType.PARENT_BONUS, MAX_MONEY_HALERS - 5, BEN)
        ),
        _operation(
            3,
            _deposit(BIKE_DEPOSIT, BIKE, 1_000, EXHAUSTED, MatchingReason.APPLIED),
            _matching(BIKE_BONUS, BIKE, 1_000, EXHAUSTED, BIKE_DEPOSIT),
        ),
        _interest(4, FIRST, (ANNA, SAVINGS, 40), (ANNA, BIKE, 2_000), (BEN, BEN_SAVINGS, 5)),
        _operation(
            5,
            _deposit(SMALL_DEPOSIT, SAVINGS, 500, ACTIVE, MatchingReason.BELOW_MINIMUM),
            _deposit(LAST_DEPOSIT, BIKE, 1_000, EXHAUSTED, MatchingReason.CAPPED),
            _matching(LAST_BONUS, BIKE, 500, EXHAUSTED, LAST_DEPOSIT),
        ),
        _operation(6, _deposit(LATE_DEPOSIT, BIKE, 100, EXHAUSTED, MatchingReason.INACTIVE)),
        _operation(
            7,
            _item(OUT, SAVINGS, ItemType.TRANSFER, -300),
            _item(IN, BIKE, ItemType.TRANSFER, 300),
        ),
        _operation(
            8,
            _item(
                FIX,
                SAVINGS,
                ItemType.CORRECTION,
                -50,
                correction_category=CorrectionCategory.OWN_DEPOSITS,
                correction_ref_item_id=DEPOSIT,
            ),
        ),
        _operation(
            9, _item(PAID_OUT, BEN_SAVINGS, ItemType.WITHDRAWAL, 999 - MAX_MONEY_HALERS, BEN)
        ),
        _interest(10, SECOND, (ANNA, SAVINGS, 40), (ANNA, BIKE, 5_900), (BEN, BEN_SAVINGS, 2)),
        # A gap in the sequence is allowed.
        _operation(20, _deposit(EXPIRED_DEPOSIT, TOY, 100, EXPIRED, MatchingReason.EXPIRED)),
        _operation(21, _deposit(INACTIVE_DEPOSIT, TOY, 100, EXPIRED, MatchingReason.INACTIVE)),
        _operation(
            22,
            _deposit(BIG_DEPOSIT, SAVINGS, 5_000, ACTIVE, MatchingReason.APPLIED),
            _matching(BIG_BONUS, SAVINGS, 500, ACTIVE, BIG_DEPOSIT),
        ),
    ),
)
# What the envelopes hold at the end.
SAVINGS_BALANCE, BIKE_BALANCE, TOY_BALANCE, BEN_BALANCE = 25_780, 11_800, 200, 1_001


# Each of these returns the bank with one change.


def _settings(bank: BankData = BANK, /, **changes: Any) -> BankData:
    return replace(bank, configuration=replace(bank.configuration, **changes))


def _next(**changes: Any) -> BankData:
    return _settings(next_cycle=replace(BANK.configuration.next_cycle, **changes))


def _changed[Record](
    records: tuple[Record, ...], matches: Callable[[Record], bool], changes: dict[str, Any]
) -> tuple[Record, ...]:
    assert sum(map(matches, records)) == 1
    return tuple(
        replace(each, **changes) if matches(each) else each  # pyright: ignore[reportArgumentType]
        for each in records
    )


def _profile(profile_id: str, bank: BankData = BANK, /, **changes: Any) -> BankData:
    profiles = _changed(bank.profiles, lambda each: each.id == profile_id, changes)
    return replace(bank, profiles=profiles)


def _envelope(envelope_id: str, bank: BankData = BANK, /, **changes: Any) -> BankData:
    envelopes = _changed(bank.envelopes, lambda each: each.id == envelope_id, changes)
    return replace(bank, envelopes=envelopes)


def _rule(rule_id: str, bank: BankData = BANK, /, **changes: Any) -> BankData:
    return replace(bank, rules=_changed(bank.rules, lambda each: each.id == rule_id, changes))


def _terms(rule_id: str, **changes: Any) -> BankData:
    (rule,) = (each for each in BANK.rules if each.id == rule_id)
    return _rule(rule_id, terms=replace(rule.terms, **changes))


def _cycle(instant: int, bank: BankData = BANK, /, **changes: Any) -> BankData:
    cycles = _changed(
        bank.completed_cycles, lambda each: each.scheduled_for_utc_ms == instant, changes
    )
    return replace(bank, completed_cycles=cycles)


def _row(instant: int, envelope_id: str, bank: BankData = BANK, /, **changes: Any) -> BankData:
    (cycle,) = (each for each in bank.completed_cycles if each.scheduled_for_utc_ms == instant)
    rows = _changed(cycle.rows, lambda each: each.envelope_id == envelope_id, changes)
    return _cycle(instant, bank, rows=rows)


def _posted(item_id: str, bank: BankData = BANK, /, **changes: Any) -> BankData:
    """The bank with other values in one item."""
    (operation,) = (
        each for each in bank.operations if item_id in [item.item_id for item in each.items]
    )
    items = _changed(operation.items, lambda each: each.item_id == item_id, changes)
    return _with_items(operation.sequence, *items, bank=bank)


def _with_items(sequence: int, *items: PostedItem, bank: BankData = BANK) -> BankData:
    """The bank with other items in one operation."""
    operations = _changed(
        bank.operations, lambda each: each.sequence == sequence, {"items": tuple(items)}
    )
    return replace(bank, operations=operations)


def _add(*operations: PostedOperation, bank: BankData = BANK) -> BankData:
    return replace(bank, operations=(*bank.operations, *operations))


def _one(kind: ItemType, delta: int, envelope: str = SAVINGS, **fields: Any) -> BankData:
    """The bank with one more operation of one item."""
    return _add(_operation(30, _item(_id(0x99), envelope, kind, delta, **fields)))


def _refused(bank: BankData, check: BackupCheck, *ids: str) -> None:
    with pytest.raises(InconsistentBackup) as caught:
        check_bank(bank)
    assert (caught.value.check, caught.value.ids) == (check, ids)


def test_dat_013_consistent_bank_is_accepted() -> None:
    check_bank(BANK)


def test_spr_029_bank_without_children_is_accepted() -> None:
    check_bank(BankData(BANK.configuration, (), (), (), (), ()))


def test_spr_024_refusal_shows_nothing_of_the_bank() -> None:
    bank = _one(ItemType.WITHDRAWAL, -77_777)
    with pytest.raises(BackupRefused) as caught:
        check_bank(bank)
    shown = "".join(traceback.format_exception(caught.value))
    assert "InconsistentBackup" in shown
    assert "77777" not in shown
    assert str(SAVINGS_BALANCE) not in shown


# Settings and calendar


@pytest.mark.parametrize("zone_id", ["Europe/Nowhere", "UTC"])
def test_tim_001_unknown_zone(zone_id: str) -> None:
    schedule = replace(BANK.configuration.schedule, zone_id=zone_id)
    next_cycle = replace(BANK.configuration.next_cycle, zone_id=zone_id)
    _refused(_settings(schedule=schedule, next_cycle=next_cycle), BackupCheck.ZONE)


def test_tim_022_rate_above_the_maximum_of_the_period() -> None:
    check_bank(_settings(global_rate_units=10_000))
    _refused(_settings(global_rate_units=10_001), BackupCheck.RATE)
    _refused(_envelope(SAVINGS, individual_rate_units=10_001), BackupCheck.RATE, SAVINGS)
    # An envelope without money: only the rate itself is wrong.
    _refused(_row(FIRST, TOY, rate_units=10_001), BackupCheck.RATE, str(FIRST), TOY)


def test_sch_005_first_cycle_after_activation() -> None:
    empty = BankData(BANK.configuration, (), (), (), (), ())
    check_bank(_settings(empty, activated_at_utc_ms=NEXT - 1))
    _refused(_settings(empty, activated_at_utc_ms=NEXT), BackupCheck.CALENDAR, str(NEXT))


def test_tim_010_next_cycle_after_every_completed_one() -> None:
    late = (*BANK.completed_cycles, CompletedCycle(NEXT, NEXT, ()))
    _refused(replace(BANK, completed_cycles=late), BackupCheck.CALENDAR, str(NEXT))
    late = (*BANK.completed_cycles, CompletedCycle(NEXT - 1, NEXT, ()))
    check_bank(replace(BANK, completed_cycles=late))


def test_tim_017_completed_cycles_are_different_and_after_activation() -> None:
    twice = (*BANK.completed_cycles, CompletedCycle(FIRST, FIRST, ()))
    _refused(replace(BANK, completed_cycles=twice), BackupCheck.CALENDAR, str(FIRST))
    _refused(_settings(activated_at_utc_ms=FIRST), BackupCheck.CALENDAR, str(FIRST))


def test_tim_004_cycle_processed_before_its_instant() -> None:
    bank = _cycle(SECOND, processed_at_utc_ms=SECOND - 1)
    _refused(bank, BackupCheck.CALENDAR, str(SECOND))


@pytest.mark.parametrize(
    "changes",
    [
        {"zone_id": "Europe/Bratislava"},
        {"requested_local_date": date(2026, 7, 25)},
        {"requested_local_time": time(17, 59)},
    ],
)
def test_tim_017_next_cycle_of_another_schedule(changes: dict[str, Any]) -> None:
    _refused(_next(**changes), BackupCheck.CALENDAR, str(NEXT))


@pytest.mark.parametrize(
    ("later_ms", "accepted"),
    [(-1, False), (0, True), (24 * HOUR, True), (24 * HOUR + 1, False)],
)
def test_sch_001_local_instant_near_the_requested_time(later_ms: int, accepted: bool) -> None:
    bank = _next(scheduled_for_utc_ms=NEXT + later_ms)
    if accepted:
        check_bank(bank)
    else:
        _refused(bank, BackupCheck.CALENDAR, str(NEXT + later_ms))


def test_tim_020_offset_of_older_zone_rules_is_accepted() -> None:
    check_bank(_next(scheduled_for_utc_ms=NEXT + HOUR, utc_offset_seconds=3600))


@pytest.mark.parametrize("seconds", [86_400, -86_400, 2**63 - 1, -(2**63)])
def test_sch_001_impossible_offset(seconds: int) -> None:
    # The local time would be right.
    instant = min(max(NEXT + (7200 - seconds) * 1000, NEXT - 3 * 24 * HOUR), NEXT + WEEK)
    _refused(
        _next(scheduled_for_utc_ms=instant, utc_offset_seconds=seconds),
        BackupCheck.CALENDAR,
        str(instant),
    )


@pytest.mark.parametrize("instant", [2**63 - 1, 253_402_300_799_999])
def test_sch_001_instant_that_is_no_date(instant: int) -> None:
    """The second one is the last date there is, before the offset moves it."""
    _refused(_next(scheduled_for_utc_ms=instant), BackupCheck.CALENDAR, str(instant))


def test_tim_005_requested_time_in_a_gap() -> None:
    schedule = Schedule("Europe/Prague", 7, time(2, 30))
    gap = NextCycle(date(2026, 3, 29), time(2, 30), 1_774_747_800_000, "Europe/Prague", 7200)
    configuration = replace(
        BANK.configuration, schedule=schedule, activated_at_utc_ms=0, next_cycle=gap
    )
    check_bank(BankData(configuration, (), (), (), (), ()))


# Children, envelopes and rules


def test_sch_003_ids_and_sequences_are_different() -> None:
    twice = replace(BANK, profiles=(*BANK.profiles, BANK.profiles[0]))
    _refused(twice, BackupCheck.UNIQUE, ANNA)
    twice = replace(BANK, envelopes=(*BANK.envelopes, BANK.envelopes[1]))
    _refused(twice, BackupCheck.UNIQUE, BIKE)
    twice = replace(BANK, rules=(*BANK.rules, BANK.rules[0]))
    _refused(twice, BackupCheck.UNIQUE, ACTIVE)
    _refused(_posted(IN, item_id=OUT), BackupCheck.UNIQUE, OUT)
    first = BANK.operations[0]
    bonus = _item(_id(0x99), SAVINGS, ItemType.PARENT_BONUS, 1)
    same_id = replace(first, sequence=30, items=(bonus,))
    _refused(_add(same_id), BackupCheck.UNIQUE, first.operation_id)
    same_sequence = replace(first, operation_id=UNKNOWN, items=(bonus,))
    _refused(_add(same_sequence), BackupCheck.UNIQUE, first.operation_id, UNKNOWN)


def test_dat_004_links_to_nothing() -> None:
    _refused(_envelope(OLD, profile_id=UNKNOWN), BackupCheck.LINK, OLD, UNKNOWN)
    _refused(_rule(ENDED, envelope_id=UNKNOWN), BackupCheck.LINK, ENDED, UNKNOWN)
    _refused(_row(FIRST, TOY, envelope_id=UNKNOWN), BackupCheck.LINK, str(FIRST), UNKNOWN)
    _refused(_posted(DEPOSIT, envelope_id=UNKNOWN), BackupCheck.LINK, _id(0x1001))
    _refused(_posted(LATE_DEPOSIT, matching_id=UNKNOWN), BackupCheck.LINK, LATE_DEPOSIT, UNKNOWN)


@pytest.mark.parametrize("text", [" a", "a\u00a0", "a\nb", "a" * 201])
def test_dat_004_texts_are_clean(text: str) -> None:
    _refused(_profile(ANNA, name=text), BackupCheck.TEXT, ANNA)
    _refused(_envelope(OLD, settings=EnvelopeSettings(text)), BackupCheck.TEXT, OLD)
    _refused(_envelope(OLD, settings=EnvelopeSettings("Old", text)), BackupCheck.TEXT, OLD)
    _refused(_posted(DEPOSIT, envelope_name_at_time=text), BackupCheck.TEXT, DEPOSIT)
    _refused(_posted(DEPOSIT, note=text), BackupCheck.TEXT, DEPOSIT)


def test_dat_004_limits_of_names_and_notes_differ() -> None:
    _refused(_posted(DEPOSIT, envelope_name_at_time="a" * 31), BackupCheck.TEXT, DEPOSIT)
    _refused(_posted(DEPOSIT, envelope_name_at_time=""), BackupCheck.TEXT, DEPOSIT)
    check_bank(_posted(DEPOSIT, note="a" * 200))
    check_bank(_envelope(OLD, settings=EnvelopeSettings("a" * 30, "a" * 200)))
    _refused(_envelope(OLD, settings=EnvelopeSettings("a" * 31)), BackupCheck.TEXT, OLD)
    _refused(_profile(BEN, name="a" * 31), BackupCheck.TEXT, BEN)


def test_opr_022_two_default_envelopes() -> None:
    _refused(_envelope(TOY, is_default=True), BackupCheck.DEFAULT_ENVELOPE, ANNA)


def test_opr_022_no_default_envelope() -> None:
    _refused(_envelope(BEN_SAVINGS, is_default=False), BackupCheck.DEFAULT_ENVELOPE, BEN)


@pytest.mark.parametrize("envelope_id", [BIKE, SAVINGS, UNKNOWN])
def test_opr_022_child_names_another_default_envelope(envelope_id: str) -> None:
    bank = _profile(BEN, default_envelope_id=envelope_id)
    _refused(bank, BackupCheck.DEFAULT_ENVELOPE, BEN)


def test_opr_022_default_envelope_archived_by_itself() -> None:
    _refused(_envelope(BEN_SAVINGS, archived=True), BackupCheck.DEFAULT_ENVELOPE, BEN_SAVINGS)


def test_opr_024_archived_envelope_with_money() -> None:
    _refused(_envelope(TOY, archived=True), BackupCheck.ARCHIVED, TOY)


def test_opr_025_archived_envelope_with_an_active_rule() -> None:
    rule = BackupRule(UNKNOWN, OLD, MatchingTerms(100), None, None, ACTIVATED)
    _refused(replace(BANK, rules=(*BANK.rules, rule)), BackupCheck.ARCHIVED, OLD)


def test_opr_026_archived_child() -> None:
    _refused(_profile(BEN, archived=True), BackupCheck.ARCHIVED, BEN_SAVINGS)
    withdrawal = _item(_id(0x99), BEN_SAVINGS, ItemType.WITHDRAWAL, -BEN_BALANCE, BEN)
    emptied = _profile(BEN, _add(_operation(30, withdrawal)), archived=True)
    check_bank(emptied)
    rule = BackupRule(UNKNOWN, BEN_SAVINGS, MatchingTerms(100), None, None, ACTIVATED)
    _refused(replace(emptied, rules=(*BANK.rules, rule)), BackupCheck.ARCHIVED, BEN_SAVINGS)


def test_opr_019_two_active_rules() -> None:
    rule = BackupRule(UNKNOWN, SAVINGS, MatchingTerms(100), None, None, ACTIVATED)
    bank = replace(BANK, rules=(*BANK.rules, rule))
    _refused(bank, BackupCheck.RULE, ACTIVE, UNKNOWN)


def test_opr_016_paid_more_than_the_budget() -> None:
    _refused(_terms(EXHAUSTED, budget_halers=1_499), BackupCheck.BUDGET, EXHAUSTED)


def test_opr_016_exhausted_with_budget_left() -> None:
    _refused(_terms(EXHAUSTED, budget_halers=1_501), BackupCheck.BUDGET, EXHAUSTED)
    _refused(_terms(EXHAUSTED, budget_halers=None), BackupCheck.BUDGET, EXHAUSTED)


def test_opr_016_active_rule_has_budget_left() -> None:
    check_bank(_terms(ACTIVE, budget_halers=501))
    check_bank(_terms(ACTIVE, budget_halers=None))
    _refused(_terms(ACTIVE, budget_halers=500), BackupCheck.BUDGET, ACTIVE)


def test_opr_016_ended_rule_paid_at_most_the_budget() -> None:
    end = RuleEnd(TerminationReason.DISABLED_BY_PARENT, ACTIVATED)
    for budget, accepted in ((500, True), (499, False)):
        terms = MatchingTerms(10, 1_000, budget)
        bank = _rule(ACTIVE, terms=terms, end=end)
        if accepted:
            check_bank(bank)
        else:
            _refused(bank, BackupCheck.BUDGET, ACTIVE)


def test_opr_019_expired_rule_without_an_end_or_before_it() -> None:
    _refused(_rule(EXPIRED, expires_at_utc_ms=None), BackupCheck.RULE, EXPIRED)
    early = RuleEnd(TerminationReason.EXPIRED, END - 1)
    _refused(_rule(EXPIRED, end=early), BackupCheck.RULE, EXPIRED)


def test_opr_020_end_before_creation_is_accepted() -> None:
    check_bank(_rule(EXPIRED, created_at_utc_ms=END + WEEK))


# Cycles


def test_tim_022_wrong_carry() -> None:
    bank = _row(FIRST, SAVINGS, carry_after=1_001)
    _refused(bank, BackupCheck.CYCLE_ROW, str(FIRST), SAVINGS)


def test_tim_022_carry_of_the_previous_cycle_is_used() -> None:
    # What the row would be if the remainder before it were lost.
    bank = _row(SECOND, SAVINGS, carry_after=4_800)
    _refused(bank, BackupCheck.CYCLE_ROW, str(SECOND), SAVINGS)


def test_tim_022_carry_skips_a_cycle_without_the_envelope() -> None:
    """An archived envelope is in no cycle, but keeps its remainder until it is restored."""
    row = CycleRow(TOY, ANNA, 1, 5_000, INDIVIDUAL, 0, False, 5_000)
    bank = _row(FIRST, TOY, base_halers=1, rate_units=5_000, carry_after=5_000)
    third = CompletedCycle(NEXT - 1, NEXT, (replace(row, base_halers=0),))
    check_bank(replace(bank, completed_cycles=(*bank.completed_cycles, third)))


def test_tim_022_wrong_interest() -> None:
    bank = _row(FIRST, BIKE, interest_halers=1_999)
    _refused(bank, BackupCheck.CYCLE_ROW, str(FIRST), BIKE)


def test_tim_023_capped_but_not_the_headroom() -> None:
    _refused(
        _row(FIRST, BEN_SAVINGS, interest_halers=4),
        BackupCheck.CYCLE_ROW,
        str(FIRST),
        BEN_SAVINGS,
    )
    _refused(_row(FIRST, BEN_SAVINGS, capped=False), BackupCheck.CYCLE_ROW, str(FIRST), BEN_SAVINGS)
    _refused(_row(FIRST, SAVINGS, capped=True), BackupCheck.CYCLE_ROW, str(FIRST), SAVINGS)


def test_dat_015_base_above_the_maximum() -> None:
    bank = _row(FIRST, TOY, base_halers=MAX_MONEY_HALERS + 1)
    _refused(bank, BackupCheck.CYCLE_ROW, str(FIRST), TOY)


def test_tim_024_envelope_twice_in_a_cycle() -> None:
    row = CycleRow(TOY, ANNA, 0, 0, INDIVIDUAL, 0, False, 0)
    bank = _cycle(SECOND, rows=(*BANK.completed_cycles[1].rows, row, row))
    _refused(bank, BackupCheck.CYCLE_ROW, str(SECOND), TOY)


def test_tim_024_row_of_another_child() -> None:
    _refused(_row(FIRST, TOY, child_id=BEN), BackupCheck.CHILD, str(FIRST), TOY)


def test_tim_024_row_without_item() -> None:
    items = BANK.operations[9].items
    # The missing two halers of Ben matter nowhere else.
    _refused(_with_items(10, *items[:2]), BackupCheck.INTEREST, str(SECOND), BEN_SAVINGS)


def test_tim_024_item_without_row() -> None:
    rows = BANK.completed_cycles[1].rows
    without = tuple(row for row in rows if row.envelope_id != BEN_SAVINGS)
    _refused(_cycle(SECOND, rows=without), BackupCheck.INTEREST, str(SECOND), BEN_SAVINGS)


def test_tim_024_item_of_an_unknown_cycle() -> None:
    bank = _add(_interest(30, NEXT, (ANNA, SAVINGS, 1)))
    _refused(bank, BackupCheck.INTEREST, str(NEXT), SAVINGS)


def test_tim_024_item_with_another_amount() -> None:
    item = BANK.operations[9].items[0]
    bank = _posted(item.item_id, delta_halers=41)
    _refused(bank, BackupCheck.INTEREST, str(SECOND), SAVINGS)


def test_tim_024_base_is_not_compared_with_the_balance() -> None:
    # Ben had 999 halers; 1 000 give the same interest, with another remainder.
    check_bank(_row(SECOND, BEN_SAVINGS, base_halers=1_000, carry_after=9_880))


# Ledger


def test_dat_013_overdraft_in_the_middle() -> None:
    withdrawal = _item(_id(0x98), SAVINGS, ItemType.WITHDRAWAL, -SAVINGS_BALANCE - 1)
    bonus = _item(_id(0x99), SAVINGS, ItemType.PARENT_BONUS, 1)
    check_bank(_add(_operation(30, bonus), _operation(31, withdrawal)))
    bank = _add(_operation(30, withdrawal), _operation(31, bonus))
    _refused(bank, BackupCheck.BALANCE, _id(0x1000 + 30))


def test_dat_015_balance_above_the_maximum_in_the_middle() -> None:
    room = MAX_MONEY_HALERS - SAVINGS_BALANCE
    check_bank(_one(ItemType.PARENT_BONUS, room))
    bonus = _item(_id(0x98), SAVINGS, ItemType.PARENT_BONUS, room + 1)
    withdrawal = _item(_id(0x99), SAVINGS, ItemType.WITHDRAWAL, -1)
    bank = _add(_operation(30, bonus), _operation(31, withdrawal))
    _refused(bank, BackupCheck.BALANCE, _id(0x1000 + 30))


def test_dat_010_transfer_without_counterpart() -> None:
    _refused(_with_items(7, BANK.operations[6].items[0]), BackupCheck.TRANSFER, _id(0x1007))
    _refused(_posted(IN, delta_halers=299), BackupCheck.TRANSFER, _id(0x1007))
    to_ben = _posted(IN, envelope_id=BEN_SAVINGS, child_id=BEN)
    _refused(to_ben, BackupCheck.TRANSFER, _id(0x1007))


def test_opr_005_amounts_and_signs() -> None:
    operation_id = _id(0x1000 + 30)
    _refused(_one(ItemType.PARENT_BONUS, -1), BackupCheck.OPERATION, operation_id)
    _refused(_one(ItemType.WITHDRAWAL, 1), BackupCheck.OPERATION, operation_id)
    correction = _one(ItemType.CORRECTION, 0, correction_category=CorrectionCategory.NONE)
    _refused(correction, BackupCheck.OPERATION, operation_id)


def test_sch_005_item_with_fields_of_another_type() -> None:
    bank = _one(ItemType.PARENT_BONUS, 1, correction_category=CorrectionCategory.NONE)
    _refused(bank, BackupCheck.OPERATION, _id(0x1000 + 30))
    bank = _one(ItemType.PARENT_BONUS, 1, correction_ref_item_id=DEPOSIT)
    _refused(bank, BackupCheck.OPERATION, _id(0x1000 + 30))
    bank = _one(ItemType.PARENT_BONUS, 1, source_deposit_item_id=DEPOSIT)
    _refused(bank, BackupCheck.OPERATION, _id(0x1000 + 30))


def test_tim_017_operation_id_of_interest() -> None:
    interest = replace(BANK.operations[3], operation_id=UNKNOWN)
    bank = replace(BANK, operations=(*BANK.operations[:3], interest, *BANK.operations[4:]))
    _refused(bank, BackupCheck.OPERATION, UNKNOWN)
    bonus = replace(BANK.operations[1], operation_id=f"interest:{NEXT}")
    bank = replace(BANK, operations=(BANK.operations[0], bonus, *BANK.operations[2:]))
    _refused(bank, BackupCheck.OPERATION, f"interest:{NEXT}")


def test_dat_010_operations_that_no_form_posts() -> None:
    def posted(*items: PostedItem) -> BankData:
        return _add(_operation(30, *items))

    def item(number: int, kind: ItemType, delta: int, envelope: str = OLD) -> PostedItem:
        child = BEN if envelope == BEN_SAVINGS else ANNA
        category = CorrectionCategory.NONE if kind is ItemType.CORRECTION else None
        return _item(_id(0x90 + number), envelope, kind, delta, child, correction_category=category)

    deposit = item(0, ItemType.CHILD_DEPOSIT, 5)
    for others in (
        [item(1, ItemType.PARENT_BONUS, 5)],
        [item(1, ItemType.WITHDRAWAL, -5)],
        [item(1, ItemType.CORRECTION, 5)],
        # The same envelope twice, and envelopes of two children.
        [item(1, ItemType.CHILD_DEPOSIT, 5)],
        [item(1, ItemType.CHILD_DEPOSIT, 5, BEN_SAVINGS)],
    ):
        _refused(posted(deposit, *others), BackupCheck.OPERATION, _id(0x1000 + 30))
    for kind, delta in (
        (ItemType.PARENT_BONUS, 5),
        (ItemType.WITHDRAWAL, -5),
        (ItemType.CORRECTION, 5),
    ):
        twice = posted(item(0, kind, delta, BIKE), item(1, kind, delta, BIKE))
        _refused(twice, BackupCheck.OPERATION, _id(0x1000 + 30))
    _refused(posted(), BackupCheck.OPERATION, _id(0x1000 + 30))


def test_dat_004_item_of_another_child() -> None:
    _refused(_posted(DEPOSIT, child_id=BEN), BackupCheck.CHILD, DEPOSIT)


def _correction(reference: str, number: int = 0x99) -> PostedItem:
    return _item(
        _id(number),
        SAVINGS,
        ItemType.CORRECTION,
        1,
        correction_category=CorrectionCategory.NONE,
        correction_ref_item_id=reference,
    )


def test_dat_007_reference_to_a_later_item() -> None:
    later = _item(_id(0x98), SAVINGS, ItemType.PARENT_BONUS, 1)
    check_bank(_add(_operation(30, later), _operation(31, _correction(_id(0x98)))))
    bank = _add(_operation(30, _correction(_id(0x98))), _operation(31, later))
    _refused(bank, BackupCheck.REFERENCE, _id(0x99), _id(0x98))


@pytest.mark.parametrize("reference", [BIKE_DEPOSIT, UNKNOWN, _id(0x99)])
def test_dat_007_reference_to_another_envelope_nothing_or_itself(reference: str) -> None:
    bank = _add(_operation(30, _correction(reference)))
    _refused(bank, BackupCheck.REFERENCE, _id(0x99), reference)


def test_opr_017_rule_of_another_envelope() -> None:
    bank = _posted(LATE_DEPOSIT, matching_id=ENDED)
    _refused(bank, BackupCheck.MATCHING, LATE_DEPOSIT, ENDED)


def test_opr_017_bonus_without_its_deposit() -> None:
    deposit, bonus = BANK.operations[2].items
    operation_id = _id(0x1003)
    _refused(_with_items(3, deposit), BackupCheck.OPERATION, operation_id)
    _refused(_with_items(3, bonus), BackupCheck.OPERATION, operation_id)
    bank = _posted(BIKE_BONUS, source_deposit_item_id=DEPOSIT)
    _refused(bank, BackupCheck.OPERATION, operation_id)
    bank = _posted(BIKE_BONUS, matching_id=ACTIVE)
    _refused(bank, BackupCheck.OPERATION, operation_id)


@pytest.mark.parametrize(
    "reason", [MatchingReason.INACTIVE, MatchingReason.EXPIRED, MatchingReason.EXHAUSTED]
)
def test_opr_017_outcome_that_needs_an_ended_rule(reason: MatchingReason) -> None:
    bank = _posted(SMALL_DEPOSIT, matching_reason=reason)
    _refused(bank, BackupCheck.MATCHING, SMALL_DEPOSIT, ACTIVE)


def test_opr_017_capped_needs_an_exhausted_rule() -> None:
    bank = _posted(BIG_DEPOSIT, matching_reason=MatchingReason.CAPPED)
    _refused(bank, BackupCheck.MATCHING, BIG_DEPOSIT, ACTIVE)
    end = RuleEnd(TerminationReason.DISABLED_BY_PARENT, ACTIVATED)
    _refused(_rule(EXHAUSTED, end=end), BackupCheck.MATCHING, LAST_DEPOSIT, EXHAUSTED)


def test_opr_017_expired_needs_an_expired_rule() -> None:
    end = RuleEnd(TerminationReason.DISABLED_BY_PARENT, ACTIVATED)
    _refused(_rule(EXPIRED, end=end), BackupCheck.MATCHING, EXPIRED_DEPOSIT, EXPIRED)


def test_opr_017_exhausted_needs_an_exhausted_rule() -> None:
    check_bank(_posted(LATE_DEPOSIT, _without_cap(), matching_reason=MatchingReason.EXHAUSTED))
    bank = _posted(EXPIRED_DEPOSIT, matching_reason=MatchingReason.EXHAUSTED)
    _refused(bank, BackupCheck.MATCHING, EXPIRED_DEPOSIT, EXPIRED)


def _without_cap() -> BankData:
    """The bonus that used up the budget was exactly what was left of it."""
    return _posted(LAST_DEPOSIT, matching_reason=MatchingReason.APPLIED)


def test_opr_017_bonus_after_exhaustion() -> None:
    bank = _add(
        _operation(
            30,
            _deposit(_id(0x98), BIKE, 1, EXHAUSTED, MatchingReason.APPLIED),
            _matching(_id(0x99), BIKE, 1, EXHAUSTED, _id(0x98)),
        )
    )
    _refused(bank, BackupCheck.MATCHING, _id(0x98), EXHAUSTED)


@pytest.mark.parametrize(
    "reason",
    [
        MatchingReason.EXPIRED,
        MatchingReason.BELOW_MINIMUM,
        MatchingReason.ZERO_NO_ITEM,
    ],
)
def test_opr_017_only_inactive_after_the_end(reason: MatchingReason) -> None:
    """The first deposit found the rule expired, so it had ended before the second one."""
    bank = _posted(INACTIVE_DEPOSIT, matching_reason=reason)
    _refused(bank, BackupCheck.MATCHING, INACTIVE_DEPOSIT, EXPIRED)
    # The same after a deposit that already found the rule ended.
    bank = _posted(EXPIRED_DEPOSIT, bank, matching_reason=MatchingReason.INACTIVE)
    _refused(bank, BackupCheck.MATCHING, INACTIVE_DEPOSIT, EXPIRED)


def test_opr_017_every_deposit_after_a_rule_has_an_outcome() -> None:
    bank = _posted(INACTIVE_DEPOSIT, matching_id=None, matching_reason=None)
    _refused(bank, BackupCheck.MATCHING, INACTIVE_DEPOSIT)


def test_opr_017_old_bonus_is_not_calculated_again() -> None:
    check_bank(_terms(ACTIVE, coefficient_hundredths=1_000, min_deposit_halers=6_000))
