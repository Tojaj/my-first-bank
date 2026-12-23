"""The summary of a bank before an import (SPR-001 point 3)."""

import dataclasses
from datetime import date

from domain.backup import BankData, summarize
from domain.backup_json import read_bank
from tests.conftest import FIXTURES

# 2026-07-12, 23:30 in Prague, where it is already the next day an hour later.
LATE = 1_783_891_800_000
HOUR = 3_600_000


def bank(name: str) -> BankData:
    return read_bank((FIXTURES / f"{name}.json").read_bytes())


def test_spr_001_summary_counts_the_bank():
    full = bank("valid-active-full")
    summary = summarize(full)
    assert (summary.envelope_count, summary.operation_count, summary.completed_week_count) == (
        len(full.envelopes),
        len(full.operations),
        len(full.completed_cycles),
    )
    assert summary.balance_halers == sum(
        item.delta_halers for operation in full.operations for item in operation.items
    )
    assert summary.balance_halers > 0


def test_spr_001_summary_names_archived_children_last():
    full = bank("valid-active-full")
    child = full.profiles[0]
    children = tuple(
        dataclasses.replace(child, id=str(number), name=name, archived=archived)
        for number, (name, archived) in enumerate([("Zoe", False), ("Adam", True), ("Eva", False)])
    )
    summary = summarize(dataclasses.replace(full, profiles=children))
    assert [(each.name, each.archived) for each in summary.children] == [
        ("Eva", False),
        ("Zoe", False),
        ("Adam", True),
    ]


def test_spr_001_summary_dates_the_last_entry_in_the_zone_of_the_bank():
    full = bank("valid-active-full")
    operation, cycle = full.operations[0], full.completed_cycles[0]

    def last(posted_at: int, processed_at: int) -> date | None:
        changed = dataclasses.replace(
            full,
            operations=(dataclasses.replace(operation, posted_at_utc_ms=posted_at),),
            completed_cycles=(dataclasses.replace(cycle, processed_at_utc_ms=processed_at),),
        )
        return summarize(changed).last_entry_on

    assert last(LATE, 0) == date(2026, 7, 12)
    assert last(LATE + HOUR, 0) == date(2026, 7, 13)
    assert last(0, LATE + HOUR) == date(2026, 7, 13)
    assert last(2**63 - 1, 0) == date.max
    assert summarize(bank("valid-active-min")).last_entry_on is None
