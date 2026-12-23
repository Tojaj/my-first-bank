"""The reader and the writer of `data.json` against the schema and fixtures of the spec."""

import copy
import json
from collections.abc import Iterator
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from domain.backup_json import read_bank, write_bank
from domain.errors import BackupRefused, InvalidBackupData
from tests.conftest import FIXTURES

SCHEMA: dict[str, Any] = json.loads(
    (FIXTURES.parent / "mfb-backup.schema.json").read_text(encoding="utf-8")
)
VALIDATOR = Draft202012Validator(SCHEMA)

# The last one is a valid ID, but not the one that is repeated elsewhere.
VALUES = (None, True, "", "x", 0, -1, 10**11, [], {}, "10000000-0000-4000-8000-0000000000ff")
REMOVED = object()


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _all_variants() -> Any:
    """The full fixture with the variants that no fixture has."""
    document = _load("valid-active-full.json")
    envelope = document["envelopes"][0]
    envelope["targetAmountHalers"] = 500
    envelope["rateSource"] = {"type": "custom", "rateUnits": 0}
    rule = document["matchingRules"][0]
    rule["budget"] = {"budgetType": "uncapped"}
    rule["expiresDate"], rule["expiresAtUtcMs"] = "2026-07-31", 1785535200000
    rule["status"] = {
        "state": "terminated",
        "terminationReason": "expired",
        "recognizedAtUtcMs": 1785535200000,
    }
    correction = document["operations"][-1]["items"][0]
    correction["correctionRefItemId"] = document["operations"][0]["items"][0]["itemId"]
    assert VALIDATOR.is_valid(document)
    return document


DOCUMENTS = {
    "full": _load("valid-active-full.json"),
    "two cycles": _load("valid-active-carry-two-cycles.json"),
    "all variants": _all_variants(),
}


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("valid-*.json")), ids=lambda path: path.stem)
def test_sch_005_valid_fixtures(path: Any) -> None:
    bank = read_bank(path.read_bytes())
    written = write_bank(bank)
    assert VALIDATOR.is_valid(json.loads(written))
    assert read_bank(written) == bank
    assert write_bank(read_bank(written)) == written


def _changes(document: Any) -> Iterator[tuple[str, Any]]:
    """Each change of one place, as its description and the whole changed document."""
    for value in VALUES:
        yield f"root = {value!r}", value
    for path in _places(document):
        for value in (REMOVED, *VALUES):
            changed = copy.deepcopy(document)
            target = changed
            for step in path[:-1]:
                target = target[step]
            if value is REMOVED:
                del target[path[-1]]
            else:
                target[path[-1]] = value
            yield f"{path} = {'removed' if value is REMOVED else repr(value)}", changed
    for path in ((), *_places(document)):
        changed = copy.deepcopy(document)
        target = changed
        for step in path:
            target = target[step]
        if isinstance(target, dict):
            target["unknown"] = 1
            yield f"{path} with an unknown field", changed


def _places(value: Any, path: tuple[str | int, ...] = ()) -> Iterator[tuple[str | int, ...]]:
    if isinstance(value, dict | list):
        for key in value if isinstance(value, dict) else range(len(value)):
            yield (*path, key)
            yield from _places(value[key], (*path, key))


def _reason_beyond_the_schema(document: Any) -> str | None:
    """Why the reader may refuse a document that the schema accepts, if it may."""
    schedule = document["bankConfiguration"]["schedule"]
    if any(
        cycle["cycleId"] != str(cycle["scheduledFor"])
        for cycle in (schedule["nextCycle"], *schedule["completedCycles"])
    ):
        return "cycleId repeats scheduledFor (SCH-003 point 6)"
    items = [
        (operation, item) for operation in document["operations"] for item in operation["items"]
    ]
    if any(item["operationId"] != operation["operationId"] for operation, item in items):
        return "operationId of an item repeats that of its operation (SCH-005 point 19)"
    if any(item["balanceDeltaHalers"] == 0 for _, item in items):
        return "no item without a change of the balance (OPR-007)"
    if any(
        (rule["expiresDate"] is None) != (rule["expiresAtUtcMs"] is None)
        for rule in document["matchingRules"]
    ):
        return "both parts of the end of a rule or none (SCH-005 point 18)"
    return None


def test_sch_005_reader_agrees_with_the_schema() -> None:
    differences: list[str] = []
    used_reasons: set[str] = set()
    for name, document in DOCUMENTS.items():
        for description, changed in _changes(document):
            try:
                read_bank(json.dumps(changed).encode())
                accepted = True
            except BackupRefused:
                accepted = False
            expected = VALIDATOR.is_valid(changed)
            if expected and (reason := _reason_beyond_the_schema(changed)) is not None:
                used_reasons.add(reason)
                expected = False
            if accepted != expected:
                differences.append(f"{name}: {description}: accepted={accepted}")
    assert differences == []
    assert len(used_reasons) == 4


@pytest.mark.parametrize(
    ("name", "path", "problem"),
    [
        ("unknown-field", "envelopes[0]", "unknown field"),
        ("bad-uuid", "profiles[0].id", "not a UUID"),
        ("zero-target", "envelopes[0].targetAmountHalers", "out of range"),
        ("capped-zero", "matchingRules[0].budget.totalBudgetHalers", "out of range"),
        ("null-root", "", "not an object"),
        ("date-range", "matchingRules[0].expiresDate", "not a date"),
        ("text-time", "bankConfiguration.activatedAt", "not a whole number"),
        ("dup-key", "", "duplicate key"),
        ("nan", "", "not a whole number"),
        ("zero-delta", "operations[3].items[0].balanceDeltaHalers", "zero"),
    ],
)
def test_sch_005_structural_fixtures_are_refused(name: str, path: str, problem: str) -> None:
    with pytest.raises(InvalidBackupData) as caught:
        read_bank((FIXTURES / f"invalid-{name}.json").read_bytes())
    assert (caught.value.path, caught.value.problem) == (path, problem)


def _assert_key_order(value: Any, schema: Any) -> None:
    """Compare every object with the order of `properties` in the variant that it satisfies."""
    if "$ref" in schema:
        schema = SCHEMA["$defs"][schema["$ref"].removeprefix("#/$defs/")]
    for variant in schema.get("oneOf", ()):
        if set(variant["required"]) == set(value):
            schema = variant
    if isinstance(value, dict):
        assert list(value) == [name for name in schema["properties"] if name in value]
        for name, inner in value.items():
            _assert_key_order(inner, schema["properties"][name])
    elif isinstance(value, list):
        for inner in value:
            _assert_key_order(inner, schema["items"])


@pytest.mark.parametrize("name", DOCUMENTS)
def test_sch_004_key_order_follows_the_schema(name: str) -> None:
    bank = read_bank(json.dumps(DOCUMENTS[name], sort_keys=True).encode())
    _assert_key_order(json.loads(write_bank(bank)), {"$ref": "#/$defs/Root"})
