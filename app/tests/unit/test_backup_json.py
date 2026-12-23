"""Strict reading and canonical writing of `data.json` (SPR-024, SPR-026, SCH-001 to SCH-005)."""

import copy
import json
import random
import re
import traceback
from collections.abc import Callable
from datetime import date, time
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.backup import (
    BackupEnvelope,
    BackupLimit,
    BackupProfile,
    BackupRule,
    BankData,
    CompletedCycle,
    RuleEnd,
)
from domain.backup_json import MAX_DATA_BYTES, read_bank, read_object, write_bank
from domain.bank_store import BankConfiguration, EnvelopeSettings
from domain.errors import BackupRefused, BackupTooLarge, InvalidBackupData
from domain.interest import RatePeriod
from domain.ledger import (
    CorrectionCategory,
    ItemType,
    MatchingReason,
    PostedItem,
    PostedOperation,
)
from domain.matching import MatchingTerms, TerminationReason
from domain.schedule import NextCycle, Schedule
from domain.settlement import CycleRow, RateSource

MANIFEST_BYTES = 64 * 1024


def _id(number: int) -> str:
    return f"{number:08x}-0000-4000-8000-000000000000"


ANNA, BEN = _id(1), _id(2)
SAVINGS, BIKE, BEN_SAVINGS = _id(0x11), _id(0x12), _id(0x13)
OLD_RULE, RULE = _id(0x21), _id(0x22)
DEPOSIT, BONUS, INTEREST, OUT, IN, FIX = (_id(0x31 + index) for index in range(6))
FIRST, SECOND, NEXT = 1783872000000, 1784476800000, 1785081600000

# Every variant of the format once, in the order of the export.
BANK = BankData(
    configuration=BankConfiguration(
        schedule=Schedule("Europe/Prague", 7, time(18, 5)),
        rate_period=RatePeriod.YEAR,
        global_rate_units=1040,
        activated_at_utc_ms=1783871880000,
        next_cycle=NextCycle(date(2026, 7, 26), time(18, 5), NEXT, "Europe/London", -7200),
    ),
    completed_cycles=(
        CompletedCycle(
            FIRST,
            FIRST + 30,
            (
                CycleRow(SAVINGS, ANNA, 20_000, 1040, RateSource.GLOBAL, 40, False, 7),
                CycleRow(BIKE, ANNA, 0, 0, RateSource.INDIVIDUAL, 0, True, 519_999),
            ),
        ),
        CompletedCycle(SECOND, SECOND + 1, ()),
    ),
    profiles=(BackupProfile(ANNA, "Anna", False, SAVINGS), BackupProfile(BEN, "B", True, _id(9))),
    envelopes=(
        BackupEnvelope(SAVINGS, ANNA, EnvelopeSettings("Savings"), None, False, True),
        BackupEnvelope(BIKE, ANNA, EnvelopeSettings("Bike", "Red", 500), 0, False, False),
        BackupEnvelope(BEN_SAVINGS, BEN, EnvelopeSettings("Savings"), 520_000, True, True),
    ),
    rules=(
        BackupRule(
            OLD_RULE,
            BIKE,
            MatchingTerms(1000, 5, 700, date(2026, 7, 31)),
            1785535200000,
            RuleEnd(TerminationReason.EXPIRED, 1785535200001),
            1783872000001,
        ),
        BackupRule(RULE, SAVINGS, MatchingTerms(1), None, None, 0),
    ),
    operations=(
        PostedOperation(
            _id(0x41),
            1,
            1783871950000,
            (
                PostedItem(
                    DEPOSIT, ANNA, SAVINGS, "Old name", ItemType.CHILD_DEPOSIT, 9_999_999_999,
                    "Birthday", None, None,
                    matching_id=RULE, matching_reason=MatchingReason.APPLIED,
                ),
                PostedItem(
                    BONUS, ANNA, SAVINGS, "Old name", ItemType.MATCHING, 1, "", None, None,
                    matching_id=RULE, source_deposit_item_id=DEPOSIT,
                ),
            ),
        ),
        PostedOperation(
            f"interest:{FIRST}",
            2,
            FIRST + 30,
            (
                PostedItem(
                    INTEREST, ANNA, SAVINGS, "Savings", ItemType.INTEREST, 40, "", None, None,
                    cycle_id=str(FIRST),
                ),
            ),
        ),
        # The later ID first: the order of items is that of posting.
        PostedOperation(
            _id(0x42),
            5,
            1783872100000,
            (
                PostedItem(IN, ANNA, BIKE, "Bike", ItemType.TRANSFER, 30, "", None, None),
                PostedItem(OUT, ANNA, SAVINGS, "Savings", ItemType.TRANSFER, -30, "", None, None),
            ),
        ),
        PostedOperation(
            _id(0x40),
            2**63 - 2,
            2**63 - 1,
            (
                PostedItem(
                    FIX, ANNA, SAVINGS, "Savings", ItemType.CORRECTION, -9_999_999_999, "typo",
                    CorrectionCategory.OWN_DEPOSITS, DEPOSIT,
                ),
            ),
        ),
    ),
)  # fmt: skip


def _item(
    item_id: str, operation_id: str, envelope: str, name: str, kind: str, delta: int, note: str
) -> dict[str, Any]:
    return {
        "itemId": item_id,
        "operationId": operation_id,
        "childId": ANNA,
        "envelopeId": envelope,
        "envelopeNameAtTime": name,
        "type": kind,
        "balanceDeltaHalers": delta,
        "note": note,
    }


# The same bank as the file must have it, with the keys in the order of the schema.
DOCUMENT: dict[str, Any] = {
    "bankConfiguration": {
        "bankZoneId": "Europe/Prague",
        "ratePeriod": "year",
        "globalRateUnits": 1040,
        "activatedAt": 1783871880000,
        "schedule": {
            "scheduleDay": 7,
            "scheduleLocalTime": "18:05",
            "nextCycle": {
                "cycleId": str(NEXT),
                "requestedLocalDate": "2026-07-26",
                "requestedLocalTime": "18:05",
                "scheduledFor": NEXT,
                "zoneId": "Europe/London",
                "utcOffsetSeconds": -7200,
            },
            "completedCycles": [
                {
                    "cycleId": str(FIRST),
                    "scheduledFor": FIRST,
                    "actualProcessedAtUtcMs": FIRST + 30,
                    "rows": [
                        {
                            "childId": ANNA,
                            "envelopeId": SAVINGS,
                            "baseHalers": 20_000,
                            "rateUnits": 1040,
                            "rateSourceKind": "global",
                            "interestHalers": 40,
                            "capped": False,
                            "carryAfter": 7,
                        },
                        {
                            "childId": ANNA,
                            "envelopeId": BIKE,
                            "baseHalers": 0,
                            "rateUnits": 0,
                            "rateSourceKind": "individual",
                            "interestHalers": 0,
                            "capped": True,
                            "carryAfter": 519_999,
                        },
                    ],
                },
                {
                    "cycleId": str(SECOND),
                    "scheduledFor": SECOND,
                    "actualProcessedAtUtcMs": SECOND + 1,
                    "rows": [],
                },
            ],
        },
    },
    "profiles": [
        {"id": ANNA, "name": "Anna", "archived": False, "defaultEnvelopeId": SAVINGS},
        {"id": BEN, "name": "B", "archived": True, "defaultEnvelopeId": _id(9)},
    ],
    "envelopes": [
        {
            "id": SAVINGS,
            "profileId": ANNA,
            "name": "Savings",
            "description": "",
            "targetAmountHalers": None,
            "rateSource": {"type": "inherited"},
            "archived": False,
            "isDefault": True,
        },
        {
            "id": BIKE,
            "profileId": ANNA,
            "name": "Bike",
            "description": "Red",
            "targetAmountHalers": 500,
            "rateSource": {"type": "custom", "rateUnits": 0},
            "archived": False,
            "isDefault": False,
        },
        {
            "id": BEN_SAVINGS,
            "profileId": BEN,
            "name": "Savings",
            "description": "",
            "targetAmountHalers": None,
            "rateSource": {"type": "custom", "rateUnits": 520_000},
            "archived": True,
            "isDefault": True,
        },
    ],
    "matchingRules": [
        {
            "matchingId": OLD_RULE,
            "envelopeId": BIKE,
            "coefficientHundredths": 1000,
            "minDepositHalers": 5,
            "budget": {"budgetType": "capped", "totalBudgetHalers": 700},
            "expiresDate": "2026-07-31",
            "expiresAtUtcMs": 1785535200000,
            "status": {
                "state": "terminated",
                "terminationReason": "expired",
                "recognizedAtUtcMs": 1785535200001,
            },
            "createdAtUtcMs": 1783872000001,
        },
        {
            "matchingId": RULE,
            "envelopeId": SAVINGS,
            "coefficientHundredths": 1,
            "minDepositHalers": 0,
            "budget": {"budgetType": "uncapped"},
            "expiresDate": None,
            "expiresAtUtcMs": None,
            "status": {"state": "active"},
            "createdAtUtcMs": 0,
        },
    ],
    "operations": [
        {
            "operationId": _id(0x41),
            "operationSequence": 1,
            "postedAtUtcMs": 1783871950000,
            "items": [
                _item(
                    DEPOSIT,
                    _id(0x41),
                    SAVINGS,
                    "Old name",
                    "CHILD_DEPOSIT",
                    9_999_999_999,
                    "Birthday",
                )
                | {"matchingId": RULE, "matchingReason": "applied"},
                _item(BONUS, _id(0x41), SAVINGS, "Old name", "MATCHING", 1, "")
                | {"matchingId": RULE, "sourceDepositItemId": DEPOSIT},
            ],
        },
        {
            "operationId": f"interest:{FIRST}",
            "operationSequence": 2,
            "postedAtUtcMs": FIRST + 30,
            "items": [
                _item(INTEREST, f"interest:{FIRST}", SAVINGS, "Savings", "INTEREST", 40, "")
                | {"cycleId": str(FIRST)},
            ],
        },
        {
            "operationId": _id(0x42),
            "operationSequence": 5,
            "postedAtUtcMs": 1783872100000,
            "items": [
                _item(IN, _id(0x42), BIKE, "Bike", "TRANSFER", 30, ""),
                _item(OUT, _id(0x42), SAVINGS, "Savings", "TRANSFER", -30, ""),
            ],
        },
        {
            "operationId": _id(0x40),
            "operationSequence": 2**63 - 2,
            "postedAtUtcMs": 2**63 - 1,
            "items": [
                _item(FIX, _id(0x40), SAVINGS, "Savings", "CORRECTION", -9_999_999_999, "typo")
                | {"correctionCategory": "ownDeposits", "correctionRefItemId": DEPOSIT},
            ],
        },
    ],
}


def _encode(document: object) -> bytes:
    return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()


def _with(path: str, value: object) -> bytes:
    """The document with another value at a path such as `operations.0.items`."""
    document = copy.deepcopy(DOCUMENT)
    *parents, last = (int(step) if step.isdigit() else step for step in path.split("."))
    target: Any = document
    for step in parents:
        target = target[step]
    target[last] = value
    return _encode(document)


def _refusal(data: bytes) -> InvalidBackupData:
    with pytest.raises(InvalidBackupData) as caught:
        read_bank(data)
    return caught.value


def _assert_refused(path: str, value: object) -> None:
    """The reader refuses this value and names its place."""
    assert _refusal(_with(path, value)).path == re.sub(r"\.([0-9]+)", r"[\1]", path)


def _limit(read: Callable[[], object]) -> tuple[BackupLimit, int]:
    with pytest.raises(BackupTooLarge) as caught:
        read()
    return caught.value.limit, caught.value.maximum


def test_sch_005_every_variant_is_read_and_written() -> None:
    data = _encode(DOCUMENT)
    assert read_bank(data) == BANK
    assert write_bank(BANK) == data


def test_sch_005_cycle_id_follows_from_the_instant() -> None:
    assert BANK.completed_cycles[0].cycle_id == str(FIRST)


@pytest.mark.parametrize(
    "text",
    [
        '{"amount":100,"\\u0061mount":200}',
        '{"a":[{"b":{"amount":100,"\\u0061mount":100}}]}',
    ],
)
def test_spr_024_duplicate_key(text: str) -> None:
    with pytest.raises(InvalidBackupData, match="duplicate key"):
        read_object(text.encode(), MANIFEST_BYTES)


@pytest.mark.parametrize("token", ["100.0", "1e2", "1E2", "NaN", "Infinity", "-Infinity"])
def test_spr_024_numbers(token: str) -> None:
    with pytest.raises(InvalidBackupData, match="not a whole number"):
        read_object(f'{{"a":[{token}]}}'.encode(), MANIFEST_BYTES)


def test_spr_024_number_as_text() -> None:
    refusal = _refusal(_with("envelopes.1.targetAmountHalers", "100"))
    assert refusal.path == "envelopes[1].targetAmountHalers"


def test_spr_024_number_with_5000_digits() -> None:
    data = _encode(DOCUMENT).replace(
        b'"targetAmountHalers":500', b'"targetAmountHalers":' + b"9" * 5000
    )
    _refusal(data)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b" ",
        b"{",
        b"{} {}",
        b"{'a':1}",
        b'{"a":1,}',
        b'{"a":01}',
        b'{"a":+1}',
        b'{"a":1}//',
        b'{"a":"\n"}',
        b"\xef\xbb\xbf{}",
        b'{"a":"\xff"}',
        b'{"a":"\xed\xa0\x80"}',
        '{"a":1}'.encode("utf-16"),
        b'{"a":"\\ud800"}',
        b'{"\\udc00":1}',
        b"null",
        b"[]",
        b'"text"',
    ],
)
def test_spr_024_not_strict_json(data: bytes) -> None:
    with pytest.raises(InvalidBackupData) as caught:
        read_object(data, MANIFEST_BYTES)
    assert caught.value.path == ""


def test_spr_024_whitespace_and_escapes_are_allowed() -> None:
    data = b' {\t"a" :\r\n[1, -0, "\\ud83d\\ude00\\/"] } '
    assert read_object(data, MANIFEST_BYTES) == {"a": [1, 0, "\U0001f600/"]}


def _nested(depth: int) -> bytes:
    return b'{"a":' + b"[" * (depth - 1) + b"]" * (depth - 1) + b"}"


def test_spr_026_depth() -> None:
    read_object(_nested(32), MANIFEST_BYTES)
    objects = b'{"a":' * 32 + b"1" + b"}" * 32
    read_object(objects, MANIFEST_BYTES)
    for data in (_nested(33), b'{"a":' + objects + b"}", b"[" * 1_000_000, b'{"a":' * 1_000_000):
        assert _limit(lambda data=data: read_object(data, MAX_DATA_BYTES)) == (
            BackupLimit.DEPTH,
            32,
        )


@pytest.mark.parametrize("form", ['{{"a":["{}"]}}', '{{"{}":1}}'])
@pytest.mark.parametrize(("character", "size"), [("\\u0061", 1), ("ř", 2), ("\\u0159", 2)])
def test_spr_026_string(form: str, character: str, size: int) -> None:
    longest = character * (65_536 // size)
    read_object(form.format(longest).encode(), MAX_DATA_BYTES)
    too_long = form.format(longest + "a").encode()
    assert _limit(lambda: read_object(too_long, MAX_DATA_BYTES)) == (
        BackupLimit.STRING_BYTES,
        65_536,
    )


def test_spr_026_file_size() -> None:
    data = _encode(DOCUMENT).ljust(67_108_864)
    assert read_bank(data) == BANK
    assert _limit(lambda: read_bank(data + b" ")) == (BackupLimit.FILE_BYTES, 67_108_864)


def test_spr_026_the_caller_sets_the_file_size() -> None:
    read_object(b"{}".ljust(MANIFEST_BYTES), MANIFEST_BYTES)
    assert _limit(lambda: read_object(b"{}".ljust(MANIFEST_BYTES + 1), MANIFEST_BYTES)) == (
        BackupLimit.FILE_BYTES,
        MANIFEST_BYTES,
    )


def _with_note(note: str) -> BankData:
    item = PostedItem(FIX, ANNA, BIKE, "Bike", ItemType.WITHDRAWAL, -1, note, None, None)
    return BankData(BANK.configuration, (), (), (), (), (PostedOperation(_id(5), 1, 0, (item,)),))


@pytest.mark.parametrize(
    ("text", "written"),
    [
        ("Příliš žluťoučký kůň", "Příliš žluťoučký kůň"),
        ("https://example.test", "https://example.test"),
        ('"\\', '\\"\\\\'),
        ("\u2028\u2029\u007f\U0001f600", "\u2028\u2029\u007f\U0001f600"),
        # Never normalized to one form, nor trimmed.
        (" e\u0301 \u00e9 ", " e\u0301 \u00e9 "),
        ("\b\t\n\f\r\x00\x1f", "\\b\\t\\n\\f\\r\\u0000\\u001f"),
    ],
)
def test_sch_004_canonical_text(text: str, written: str) -> None:
    assert f'"note":"{written}"'.encode() in write_bank(_with_note(text))


def test_sch_004_lone_surrogate_is_an_error() -> None:
    with pytest.raises(InvalidBackupData):
        write_bank(_with_note("\ud800"))


def test_spr_027_too_large_bank_is_not_written() -> None:
    assert _limit(lambda: write_bank(_with_note("a" * 65_537))) == (
        BackupLimit.STRING_BYTES,
        65_536,
    )
    note = "a" * 65_536
    item = PostedItem(FIX, ANNA, BIKE, "Bike", ItemType.WITHDRAWAL, -1, note, None, None)
    operation = PostedOperation(_id(5), 1, 0, (item,) * 1024)
    bank = BankData(BANK.configuration, (), (), (), (), (operation,))
    assert _limit(lambda: write_bank(bank)) == (BackupLimit.FILE_BYTES, 67_108_864)


def test_sch_005_order_does_not_matter() -> None:
    document = copy.deepcopy(DOCUMENT)
    shuffler = random.Random(1)  # noqa: S311 - only the order of a test
    cycles = document["bankConfiguration"]["schedule"]["completedCycles"]
    arrays = [document[name] for name in ("profiles", "envelopes", "matchingRules", "operations")]
    for array in (*arrays, cycles, cycles[0]["rows"]):
        before = list(array)
        while array == before:
            shuffler.shuffle(array)
    keys_reversed = dict(reversed(document.items()))
    assert read_bank(_encode(keys_reversed)) == BANK

    document["operations"].sort(key=lambda operation: operation["operationSequence"])
    document["operations"][2]["items"].reverse()
    items = read_bank(_encode(document)).operations[2].items
    assert [item.item_id for item in items] == [OUT, IN]


CYCLES = "bankConfiguration.schedule.completedCycles"
NEXT_CYCLE = "bankConfiguration.schedule.nextCycle"
MAX_MONEY = 9_999_999_999
MAX_INSTANT = 2**63 - 1


@pytest.mark.parametrize(
    ("path", "minimum", "maximum"),
    [
        ("bankConfiguration.globalRateUnits", 0, 520_000),
        ("bankConfiguration.activatedAt", 0, MAX_INSTANT),
        ("bankConfiguration.schedule.scheduleDay", 1, 7),
        (f"{NEXT_CYCLE}.utcOffsetSeconds", -MAX_INSTANT, MAX_INSTANT),
        (f"{CYCLES}.0.actualProcessedAtUtcMs", 0, MAX_INSTANT),
        (f"{CYCLES}.0.rows.0.baseHalers", 0, MAX_MONEY),
        (f"{CYCLES}.0.rows.0.rateUnits", 0, 520_000),
        (f"{CYCLES}.0.rows.0.interestHalers", 0, MAX_MONEY),
        (f"{CYCLES}.0.rows.0.carryAfter", 0, 519_999),
        ("envelopes.1.targetAmountHalers", 1, MAX_MONEY),
        ("envelopes.1.rateSource.rateUnits", 0, 520_000),
        ("matchingRules.0.coefficientHundredths", 1, 1000),
        ("matchingRules.0.minDepositHalers", 0, MAX_MONEY),
        ("matchingRules.0.budget.totalBudgetHalers", 1, MAX_MONEY),
        ("matchingRules.0.expiresAtUtcMs", 0, MAX_INSTANT),
        ("matchingRules.0.status.recognizedAtUtcMs", 0, MAX_INSTANT),
        ("matchingRules.0.createdAtUtcMs", 0, MAX_INSTANT),
        # One below the largest integer of SQLite, which must be able to store the next one.
        ("operations.0.operationSequence", 1, 2**63 - 2),
        ("operations.0.postedAtUtcMs", 0, MAX_INSTANT),
        ("operations.0.items.0.balanceDeltaHalers", -MAX_MONEY, MAX_MONEY),
    ],
)
def test_sch_005_ranges(path: str, minimum: int, maximum: int) -> None:
    for value in (minimum, maximum):
        read_bank(_with(path, value))
    for value in (minimum - 1, maximum + 1, True, str(minimum), []):
        _assert_refused(path, value)


@pytest.mark.parametrize(
    ("path", "minimum", "maximum"),
    [
        ("profiles.0.name", 1, 30),
        ("envelopes.0.name", 1, 30),
        ("envelopes.0.description", 0, 200),
        ("operations.0.items.0.envelopeNameAtTime", 1, 30),
        ("operations.0.items.0.note", 0, 200),
    ],
)
def test_sch_005_text_lengths(path: str, minimum: int, maximum: int) -> None:
    # Code points, not bytes or UTF-16 units.
    for length in (minimum, maximum):
        read_bank(_with(path, "\U0001f600" * length))
    _assert_refused(path, "a" * (maximum + 1))
    if minimum:
        _assert_refused(path, "")
    # A line break at the end is what `$` of a regular expression would let through.
    for text in ("a\n", "\x00", "a\x1fb"):
        _assert_refused(path, text)
    read_bank(_with(path, "a\x20\x7f"))


@pytest.mark.parametrize(
    ("path", "values"),
    [
        (
            "profiles.0.id",
            [
                ANNA + "\n",
                "0000000A-0000-4000-8000-000000000000",
                "00000001-0000-1000-8000-000000000000",
                "00000001-0000-4000-7000-000000000000",
                "00000000-0000-0000-0000-000000000000",
                f"{{{ANNA}}}",
                f"urn:uuid:{ANNA}",
                ANNA.replace("-", ""),
            ],
        ),
        ("bankConfiguration.bankZoneId", ["Prague", "+02:00", "Europe/", "Europe/Prague\n", "É/a"]),
        ("bankConfiguration.schedule.scheduleLocalTime", ["8:00", "24:00", "18:00:00", "١٨:00"]),
        (f"{NEXT_CYCLE}.requestedLocalDate", ["2026-02-30", "20260203", "0000-01-01", "2026-2-3"]),
        (f"{NEXT_CYCLE}.cycleId", [str(FIRST), f"0{NEXT}", NEXT]),
        (f"{CYCLES}.0.cycleId", [str(SECOND), f"{FIRST}\n"]),
        ("matchingRules.0.expiresDate", ["1999-12-31", "2101-01-01", "2026-02-29"]),
        (
            "operations.1.operationId",
            ["interest:0", "interest:01", "interest:", f"interest:{ANNA}"],
        ),
        ("operations.0.items.0.operationId", [_id(0x42)]),
        ("operations.1.items.0.cycleId", ["0", "01", "", "x", FIRST]),
        ("operations.0.items.0.balanceDeltaHalers", [0]),
        ("operations.0.items", [[]]),
    ],
)
def test_sch_003_form_of_values(path: str, values: list[object]) -> None:
    for value in values:
        _assert_refused(path, value)


@pytest.mark.parametrize("text", ["0001-01-01", "9999-12-31"])
def test_sch_001_any_calendar_date_of_a_cycle(text: str) -> None:
    data = _with(f"{NEXT_CYCLE}.requestedLocalDate", text)
    assert write_bank(read_bank(data)) == data


@pytest.mark.parametrize("text", ["2000-01-01", "2100-12-31"])
def test_sch_005_last_day_of_a_rule(text: str) -> None:
    data = _with("matchingRules.0.expiresDate", text)
    assert write_bank(read_bank(data)) == data


def test_sch_005_end_of_a_rule_needs_date_and_instant() -> None:
    for name in ("expiresDate", "expiresAtUtcMs"):
        assert _refusal(_with(f"matchingRules.0.{name}", None)).path == "matchingRules[0]"


@pytest.mark.parametrize(
    ("path", "value", "expected_path"),
    [
        ("operations.0.items.1.note", 5, "operations[0].items[1].note"),
        ("operations.0.items.1.note", "\x07", "operations[0].items[1].note"),
        ("operations.0.items.1", None, "operations[0].items[1]"),
        ("operations.0.items", {}, "operations[0].items"),
        ("profiles.1.Secret name", 1, "profiles[1]"),
        ("bankConfiguration.schedule", [], "bankConfiguration.schedule"),
        ("Secret name", 1, ""),
        (f"{CYCLES}.0.rows.1.capped", 1, f"{CYCLES}[0].rows[1].capped"),
        ("matchingRules.0.status.state", "paused", "matchingRules[0].status.state"),
    ],
)
def test_spr_024_error_names_the_place(path: str, value: object, expected_path: str) -> None:
    refusal = _refusal(_with(path, value))
    assert refusal.path == expected_path
    assert "Secret" not in str(refusal)


@pytest.mark.parametrize(
    "path", ["matchingRules.0.status.terminationReason", "operations.0.items.0.type"]
)
def test_spr_024_traceback_shows_no_value(path: str) -> None:
    """The error behind these refusals names the value, so it must not be shown with them."""
    shown = "".join(traceback.format_exception(_refusal(_with(path, "Secret"))))
    assert "InvalidBackupData" in shown
    assert "Secret" not in shown


@pytest.mark.parametrize(
    ("removed", "path"),
    [
        ('"note":"typo",', "operations[3].items[0].note"),
        ('"type":"INTEREST",', "operations[1].items[0].type"),
        ('"type":"custom",', "envelopes[1].rateSource.type"),
        (',"totalBudgetHalers":700', "matchingRules[0].budget.totalBudgetHalers"),
        # A deposit has both of these or neither (OPR-017).
        (f',"matchingId":"{RULE}"', "operations[0].items[0].matchingId"),
        (',"matchingReason":"applied"', "operations[0].items[0].matchingReason"),
    ],
)
def test_sch_002_missing_field(removed: str, path: str) -> None:
    # Only the first place in the file; the bonus has the rule as well.
    data = _encode(DOCUMENT).replace(removed.encode(), b"", 1)
    refusal = _refusal(data)
    assert (refusal.path, refusal.problem) == (path, "missing field")


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("operations.0.items.0", "sourceDepositItemId"),
        ("operations.0.items.1", "cycleId"),
        ("operations.1.items.0", "matchingId"),
        ("operations.2.items.0", "correctionRefItemId"),
        ("operations.3.items.0", "matchingId"),
        ("envelopes.0.rateSource", "rateUnits"),
        ("matchingRules.1.status", "recognizedAtUtcMs"),
    ],
)
def test_sch_002_field_of_another_variant(path: str, name: str) -> None:
    refusal = _refusal(_with(f"{path}.{name}", None))
    assert refusal.problem == "unknown field"


JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(),
    lambda inner: st.lists(inner) | st.dictionaries(st.text(), inner),
    max_leaves=5,
)


def _bank_or_refusal(data: bytes) -> None:
    try:
        bank = read_bank(data)
    except BackupRefused:
        return
    assert read_bank(write_bank(bank)) == bank


@given(st.binary() | JSON_VALUES.map(lambda value: json.dumps(value).encode()))
def test_spr_024_any_bytes_give_a_bank_or_a_refusal(data: bytes) -> None:
    _bank_or_refusal(data)


@given(st.data())
def test_spr_024_any_change_gives_a_bank_or_a_refusal(data: st.DataObject) -> None:
    encoded = _encode(DOCUMENT)
    start = data.draw(st.integers(0, len(encoded)))
    end = data.draw(st.integers(start, min(len(encoded), start + 40)))
    _bank_or_refusal(encoded[:start] + data.draw(st.binary(max_size=8)) + encoded[end:])


@given(st.data(), JSON_VALUES)
def test_spr_024_any_value_gives_a_bank_or_a_refusal(data: st.DataObject, value: object) -> None:
    document = copy.deepcopy(DOCUMENT)
    target: Any = document
    while True:
        keys = list(target) if isinstance(target, dict) else list(range(len(target)))
        key = data.draw(st.sampled_from(keys))
        inner = target[key]
        if not isinstance(inner, dict | list) or not inner or data.draw(st.booleans()):
            break
        target = inner
    target[key] = value
    _bank_or_refusal(_encode(document))
