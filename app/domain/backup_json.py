"""`data.json` of a backup: strict reading (SPR-024) and canonical writing (SCH-004).

The reader refuses everything that is not exactly in the format and fills in nothing. It looks at
one record at a time: whether records fit together is not its question. The contract tests
compare it with `web-spec/schema/`, which the application does not read.
"""

import json
import re
from collections.abc import Callable, Iterable
from datetime import date, time
from enum import StrEnum
from typing import NoReturn, cast

from domain.backup import (
    BackupEnvelope,
    BackupLimit,
    BackupProfile,
    BackupRule,
    BankData,
    CompletedCycle,
    RuleEnd,
)
from domain.bank_store import BankConfiguration, EnvelopeSettings
from domain.errors import BackupTooLarge, InvalidBackupData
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
from domain.text import NAME_MAX_LENGTH, NOTE_MAX_LENGTH

type _Json = dict[str, object]

# Limits of SPR-026; the maximum itself is allowed.
MAX_DATA_BYTES = 64 * 1024 * 1024
_MAX_DEPTH = 32
_MAX_STRING_BYTES = 64 * 1024

_MAX_INT64 = 2**63 - 1
# SQLite must still be able to store the sequence number after it.
_MAX_SEQUENCE = _MAX_INT64 - 1
_MAX_RATE_UNITS = max(period.max_rate_units for period in RatePeriod)
_MAX_CARRY = max(period.divisor for period in RatePeriod) - 1

# Always used with fullmatch: `$` would also match before a line break at the end.
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_CYCLE_ID = re.compile(r"[1-9][0-9]*")
_OPERATION_ID = re.compile(f"{_UUID.pattern}|interest:{_CYCLE_ID.pattern}")
_ZONE_ID = re.compile(r"[A-Za-z_]+(?:/[A-Za-z_0-9+-]+)+")
_LOCAL_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_PRINTABLE = re.compile(r"[^\x00-\x1f]*")


def read_object(data: bytes, maximum_bytes: int) -> dict[str, object]:
    """Read one JSON object strictly, whatever its fields are.

    Raises `BackupTooLarge` or `InvalidBackupData`.
    """
    if len(data) > maximum_bytes:
        raise BackupTooLarge(limit=BackupLimit.FILE_BYTES, maximum=maximum_bytes)
    try:
        # A byte order mark stays in the text, where the parser refuses it.
        root: object = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_without_duplicates,
            parse_float=_refuse_number,
            parse_constant=_refuse_number,
        )
    except RecursionError:
        # Far above the limit, which `_check_limits` applies exactly.
        raise BackupTooLarge(limit=BackupLimit.DEPTH, maximum=_MAX_DEPTH) from None
    except ValueError:
        # Also invalid UTF-8 and a number with too many digits for int().
        _refuse("", "not JSON")
    if not isinstance(root, dict):
        _refuse("", "not an object")
    result = cast("_Json", root)
    _check_limits(result)
    return result


def read_bank(data: bytes) -> BankData:
    """Read the contents of `data.json`, or raise a `BackupRefused`."""
    root = _Object(read_object(data, MAX_DATA_BYTES), "")
    root.require("bankConfiguration", "profiles", "envelopes", "matchingRules", "operations")
    configuration = root.object("bankConfiguration")
    configuration.require("bankZoneId", "ratePeriod", "globalRateUnits", "activatedAt", "schedule")
    schedule = configuration.object("schedule")
    schedule.require("scheduleDay", "scheduleLocalTime", "nextCycle", "completedCycles")
    return BankData(
        configuration=BankConfiguration(
            schedule=Schedule(
                zone_id=configuration.match("bankZoneId", _ZONE_ID, "not a zone"),
                day=schedule.integer("scheduleDay", 1, 7),
                local_time=schedule.local_time("scheduleLocalTime"),
            ),
            rate_period=configuration.choice("ratePeriod", RatePeriod),
            global_rate_units=configuration.integer("globalRateUnits", 0, _MAX_RATE_UNITS),
            activated_at_utc_ms=configuration.instant("activatedAt"),
            next_cycle=_read_next_cycle(schedule.object("nextCycle")),
        ),
        completed_cycles=schedule.array("completedCycles", _read_completed_cycle),
        profiles=root.array("profiles", _read_profile),
        envelopes=root.array("envelopes", _read_envelope),
        rules=root.array("matchingRules", _read_rule),
        operations=root.array("operations", _read_operation),
    )


def write_bank(bank: BankData) -> bytes:
    """Write the bank as canonical `data.json`; equal banks give equal bytes.

    Raises `BackupTooLarge` for a bank that could not be read back (SPR-027 point 2).
    """
    document = _bank_document(bank)
    _check_limits(document)
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
    data = text.encode("utf-8")
    if len(data) > MAX_DATA_BYTES:
        raise BackupTooLarge(limit=BackupLimit.FILE_BYTES, maximum=MAX_DATA_BYTES)
    return data


def _refuse(path: str, problem: str) -> NoReturn:
    # Without the cause, whose message or attributes may hold a part of the file.
    raise InvalidBackupData(path=path, problem=problem) from None


def _without_duplicates(pairs: list[tuple[str, object]]) -> _Json:
    result = dict(pairs)
    if len(result) != len(pairs):
        _refuse("", "duplicate key")
    return result


def _refuse_number(_token: str) -> NoReturn:
    _refuse("", "not a whole number")


def _check_limits(root: _Json) -> None:
    """Check the depth and every string of a JSON tree (SPR-026 points 2 and 3)."""
    level: list[_Json | list[object]] = [root]
    for _ in range(_MAX_DEPTH):
        inner: list[_Json | list[object]] = []
        for container in level:
            if isinstance(container, dict):
                for key in container:
                    _check_string(key)
                values: Iterable[object] = container.values()
            else:
                values = container
            for value in values:
                if isinstance(value, str):
                    _check_string(value)
                elif isinstance(value, dict | list):
                    inner.append(cast("_Json | list[object]", value))
        if not inner:
            return
        level = inner
    raise BackupTooLarge(limit=BackupLimit.DEPTH, maximum=_MAX_DEPTH)


def _check_string(text: str) -> None:
    try:
        size = len(text) if text.isascii() else len(text.encode("utf-8"))
    except UnicodeEncodeError:
        _refuse("", "half of a surrogate pair")
    if size > _MAX_STRING_BYTES:
        raise BackupTooLarge(limit=BackupLimit.STRING_BYTES, maximum=_MAX_STRING_BYTES)


class _Object:
    """A JSON object that gives out its fields only with the exact type and range.

    `require` or `variant` must come first: the methods that read a field expect it to be there.
    """

    __slots__ = ("_fields", "_path")

    def __init__(self, value: object, path: str) -> None:
        if not isinstance(value, dict):
            _refuse(path, "not an object")
        self._fields = cast("_Json", value)
        self._path = path

    def require(self, *names: str) -> None:
        """Refuse the object unless it has exactly these fields."""
        for name in names:
            if name not in self._fields:
                _refuse(self._place(name), "missing field")
        if len(self._fields) != len(names):
            # The name of the unknown field could be anything, so it is not repeated.
            _refuse(self._path, "unknown field")

    def variant(self, discriminator: str, variants: dict[str, tuple[str, ...]]) -> str:
        """Return the variant, whose other fields must be exactly the listed ones (SCH-002)."""
        if discriminator not in self._fields:
            self.refuse_field(discriminator, "missing field")
        name = self._fields[discriminator]
        if not isinstance(name, str) or name not in variants:
            self.refuse_field(discriminator, "unknown value")
        self.require(discriminator, *variants[name])
        return name

    def has(self, name: str) -> bool:
        return name in self._fields

    def is_null(self, name: str) -> bool:
        return self._fields[name] is None

    def refuse(self, problem: str) -> NoReturn:
        """Refuse the object as a whole."""
        _refuse(self._path, problem)

    def refuse_field(self, name: str, problem: str) -> NoReturn:
        _refuse(self._place(name), problem)

    def integer(self, name: str, minimum: int, maximum: int) -> int:
        value = self._fields[name]
        # bool is a subclass of int.
        if not isinstance(value, int) or isinstance(value, bool):
            self.refuse_field(name, "not a whole number")
        if not minimum <= value <= maximum:
            self.refuse_field(name, "out of range")
        return value

    def instant(self, name: str) -> int:
        """Unix UTC milliseconds (SCH-001 point 2)."""
        return self.integer(name, 0, _MAX_INT64)

    def boolean(self, name: str) -> bool:
        value = self._fields[name]
        if not isinstance(value, bool):
            self.refuse_field(name, "not true or false")
        return value

    def match(self, name: str, pattern: re.Pattern[str], problem: str) -> str:
        value = self._fields[name]
        if not isinstance(value, str) or pattern.fullmatch(value) is None:
            self.refuse_field(name, problem)
        return value

    def uuid(self, name: str) -> str:
        return self.match(name, _UUID, "not a UUID")

    def text(self, name: str, minimum: int, maximum: int) -> str:
        """Text without control characters, with its length in code points."""
        value = self.match(name, _PRINTABLE, "not a text without control characters")
        if not minimum <= len(value) <= maximum:
            self.refuse_field(name, "wrong length")
        return value

    def choice[Choice: StrEnum](self, name: str, choices: type[Choice]) -> Choice:
        try:
            return choices(self._fields[name])
        except ValueError:
            self.refuse_field(name, "unknown value")

    def local_time(self, name: str) -> time:
        return time.fromisoformat(self.match(name, _LOCAL_TIME, "not a time"))

    def date(self, name: str) -> date:
        try:
            return date.fromisoformat(self.match(name, _DATE, "not a date"))
        except ValueError:
            # Right form, but not in the calendar.
            self.refuse_field(name, "not a date")

    def object(self, name: str) -> "_Object":
        return _Object(self._fields[name], self._place(name))

    def array[Value](self, name: str, read: "Callable[[_Object], Value]") -> tuple[Value, ...]:
        value = self._fields[name]
        if not isinstance(value, list):
            self.refuse_field(name, "not an array")
        place = self._place(name)
        elements = cast("list[object]", value)
        return tuple(
            read(_Object(element, f"{place}[{index}]")) for index, element in enumerate(elements)
        )

    def _place(self, name: str) -> str:
        return f"{self._path}.{name}" if self._path else name


def _read_cycle_instant(cycle: _Object) -> int:
    scheduled_for = cycle.instant("scheduledFor")
    if cycle.match("cycleId", _CYCLE_ID, "not a cycle ID") != str(scheduled_for):
        cycle.refuse_field("cycleId", "differs from scheduledFor")
    return scheduled_for


def _read_next_cycle(cycle: _Object) -> NextCycle:
    cycle.require(
        "cycleId",
        "requestedLocalDate",
        "requestedLocalTime",
        "scheduledFor",
        "zoneId",
        "utcOffsetSeconds",
    )
    return NextCycle(
        requested_local_date=cycle.date("requestedLocalDate"),
        requested_local_time=cycle.local_time("requestedLocalTime"),
        scheduled_for_utc_ms=_read_cycle_instant(cycle),
        zone_id=cycle.match("zoneId", _ZONE_ID, "not a zone"),
        utc_offset_seconds=cycle.integer("utcOffsetSeconds", -_MAX_INT64, _MAX_INT64),
    )


def _read_completed_cycle(cycle: _Object) -> CompletedCycle:
    cycle.require("cycleId", "scheduledFor", "actualProcessedAtUtcMs", "rows")
    return CompletedCycle(
        scheduled_for_utc_ms=_read_cycle_instant(cycle),
        processed_at_utc_ms=cycle.instant("actualProcessedAtUtcMs"),
        rows=cycle.array("rows", _read_cycle_row),
    )


def _read_cycle_row(row: _Object) -> CycleRow:
    row.require(
        "childId",
        "envelopeId",
        "baseHalers",
        "rateUnits",
        "rateSourceKind",
        "interestHalers",
        "capped",
        "carryAfter",
    )
    return CycleRow(
        envelope_id=row.uuid("envelopeId"),
        child_id=row.uuid("childId"),
        base_halers=row.integer("baseHalers", 0, MAX_MONEY_HALERS),
        rate_units=row.integer("rateUnits", 0, _MAX_RATE_UNITS),
        rate_source=row.choice("rateSourceKind", RateSource),
        interest_halers=row.integer("interestHalers", 0, MAX_MONEY_HALERS),
        capped=row.boolean("capped"),
        carry_after=row.integer("carryAfter", 0, _MAX_CARRY),
    )


def _read_profile(profile: _Object) -> BackupProfile:
    profile.require("id", "name", "archived", "defaultEnvelopeId")
    return BackupProfile(
        id=profile.uuid("id"),
        name=profile.text("name", 1, NAME_MAX_LENGTH),
        archived=profile.boolean("archived"),
        default_envelope_id=profile.uuid("defaultEnvelopeId"),
    )


def _read_envelope(envelope: _Object) -> BackupEnvelope:
    envelope.require(
        "id",
        "profileId",
        "name",
        "description",
        "targetAmountHalers",
        "rateSource",
        "archived",
        "isDefault",
    )
    goal = None
    if not envelope.is_null("targetAmountHalers"):
        goal = envelope.integer("targetAmountHalers", 1, MAX_MONEY_HALERS)
    return BackupEnvelope(
        id=envelope.uuid("id"),
        profile_id=envelope.uuid("profileId"),
        settings=EnvelopeSettings(
            name=envelope.text("name", 1, NAME_MAX_LENGTH),
            description=envelope.text("description", 0, NOTE_MAX_LENGTH),
            goal_halers=goal,
        ),
        individual_rate_units=_read_individual_rate(envelope.object("rateSource")),
        archived=envelope.boolean("archived"),
        is_default=envelope.boolean("isDefault"),
    )


def _read_individual_rate(source: _Object) -> int | None:
    if source.variant("type", {"inherited": (), "custom": ("rateUnits",)}) == "inherited":
        return None
    return source.integer("rateUnits", 0, _MAX_RATE_UNITS)


def _read_budget(budget: _Object) -> int | None:
    variants = {"uncapped": (), "capped": ("totalBudgetHalers",)}
    if budget.variant("budgetType", variants) == "uncapped":
        return None
    return budget.integer("totalBudgetHalers", 1, MAX_MONEY_HALERS)


def _read_end(status: _Object) -> RuleEnd | None:
    variants = {"active": (), "terminated": ("terminationReason", "recognizedAtUtcMs")}
    if status.variant("state", variants) == "active":
        return None
    return RuleEnd(
        reason=status.choice("terminationReason", TerminationReason),
        recognized_at_utc_ms=status.instant("recognizedAtUtcMs"),
    )


def _read_rule(rule: _Object) -> BackupRule:
    rule.require(
        "matchingId",
        "envelopeId",
        "coefficientHundredths",
        "minDepositHalers",
        "budget",
        "expiresDate",
        "expiresAtUtcMs",
        "status",
        "createdAtUtcMs",
    )
    if rule.is_null("expiresDate") != rule.is_null("expiresAtUtcMs"):
        rule.refuse("only one part of the end")
    expires_date = expires_at = None
    if not rule.is_null("expiresDate"):
        expires_date = rule.date("expiresDate")
        if not 2000 <= expires_date.year <= 2100:
            rule.refuse_field("expiresDate", "not a date")
        expires_at = rule.instant("expiresAtUtcMs")
    return BackupRule(
        id=rule.uuid("matchingId"),
        envelope_id=rule.uuid("envelopeId"),
        terms=MatchingTerms(
            coefficient_hundredths=rule.integer("coefficientHundredths", 1, 1000),
            min_deposit_halers=rule.integer("minDepositHalers", 0, MAX_MONEY_HALERS),
            budget_halers=_read_budget(rule.object("budget")),
            expires_date=expires_date,
        ),
        expires_at_utc_ms=expires_at,
        end=_read_end(rule.object("status")),
        created_at_utc_ms=rule.instant("createdAtUtcMs"),
    )


def _read_operation(operation: _Object) -> PostedOperation:
    operation.require("operationId", "operationSequence", "postedAtUtcMs", "items")
    operation_id = operation.match("operationId", _OPERATION_ID, "not an operation ID")
    items = operation.array("items", lambda item: _read_item(item, operation_id))
    if not items:
        operation.refuse_field("items", "empty")
    return PostedOperation(
        operation_id=operation_id,
        sequence=operation.integer("operationSequence", 1, _MAX_SEQUENCE),
        posted_at_utc_ms=operation.instant("postedAtUtcMs"),
        items=items,
    )


def _read_item(item: _Object, operation_id: str) -> PostedItem:
    if not item.has("type"):
        item.refuse_field("type", "missing field")
    item_type = item.choice("type", ItemType)
    has_outcome = item_type is ItemType.CHILD_DEPOSIT and (
        item.has("matchingId") or item.has("matchingReason")
    )
    has_reference = item_type is ItemType.CORRECTION and item.has("correctionRefItemId")
    is_correction = item_type is ItemType.CORRECTION
    is_bonus = item_type is ItemType.MATCHING
    is_interest = item_type is ItemType.INTEREST
    # The order is that of the schema (SCH-004), as in `_item_document`.
    item.require(
        "itemId",
        "operationId",
        "childId",
        "envelopeId",
        "envelopeNameAtTime",
        "type",
        "balanceDeltaHalers",
        "note",
        *(("correctionCategory",) if is_correction else ()),
        *(("correctionRefItemId",) if has_reference else ()),
        *(("matchingId",) if has_outcome or is_bonus else ()),
        *(("matchingReason",) if has_outcome else ()),
        *(("sourceDepositItemId",) if is_bonus else ()),
        *(("cycleId",) if is_interest else ()),
    )
    if item.match("operationId", _OPERATION_ID, "not an operation ID") != operation_id:
        item.refuse_field("operationId", "differs from the operation")
    delta = item.integer("balanceDeltaHalers", -MAX_MONEY_HALERS, MAX_MONEY_HALERS)
    if delta == 0:
        # OPR-007; the schema leaves this to its reader.
        item.refuse_field("balanceDeltaHalers", "zero")
    return PostedItem(
        item_id=item.uuid("itemId"),
        child_id=item.uuid("childId"),
        envelope_id=item.uuid("envelopeId"),
        envelope_name_at_time=item.text("envelopeNameAtTime", 1, NAME_MAX_LENGTH),
        type=item_type,
        delta_halers=delta,
        note=item.text("note", 0, NOTE_MAX_LENGTH),
        correction_category=(
            item.choice("correctionCategory", CorrectionCategory) if is_correction else None
        ),
        correction_ref_item_id=item.uuid("correctionRefItemId") if has_reference else None,
        cycle_id=item.match("cycleId", _CYCLE_ID, "not a cycle ID") if is_interest else None,
        matching_id=item.uuid("matchingId") if has_outcome or is_bonus else None,
        matching_reason=item.choice("matchingReason", MatchingReason) if has_outcome else None,
        source_deposit_item_id=item.uuid("sourceDepositItemId") if is_bonus else None,
    )


# Below, the order of the keys is the order in the file: that of the schema (SCH-004 point 2).


def _bank_document(bank: BankData) -> _Json:
    configuration = bank.configuration
    return {
        "bankConfiguration": {
            "bankZoneId": configuration.schedule.zone_id,
            "ratePeriod": configuration.rate_period,
            "globalRateUnits": configuration.global_rate_units,
            "activatedAt": configuration.activated_at_utc_ms,
            "schedule": {
                "scheduleDay": configuration.schedule.day,
                "scheduleLocalTime": _time_text(configuration.schedule.local_time),
                "nextCycle": _next_cycle_document(configuration.next_cycle),
                "completedCycles": [
                    _completed_cycle_document(cycle) for cycle in bank.completed_cycles
                ],
            },
        },
        "profiles": [_profile_document(profile) for profile in bank.profiles],
        "envelopes": [_envelope_document(envelope) for envelope in bank.envelopes],
        "matchingRules": [_rule_document(rule) for rule in bank.rules],
        "operations": [_operation_document(operation) for operation in bank.operations],
    }


def _time_text(value: time) -> str:
    return value.isoformat(timespec="minutes")


def _next_cycle_document(cycle: NextCycle) -> _Json:
    return {
        "cycleId": cycle.cycle_id,
        "requestedLocalDate": cycle.requested_local_date.isoformat(),
        "requestedLocalTime": _time_text(cycle.requested_local_time),
        "scheduledFor": cycle.scheduled_for_utc_ms,
        "zoneId": cycle.zone_id,
        "utcOffsetSeconds": cycle.utc_offset_seconds,
    }


def _completed_cycle_document(cycle: CompletedCycle) -> _Json:
    return {
        "cycleId": cycle.cycle_id,
        "scheduledFor": cycle.scheduled_for_utc_ms,
        "actualProcessedAtUtcMs": cycle.processed_at_utc_ms,
        "rows": [
            {
                "childId": row.child_id,
                "envelopeId": row.envelope_id,
                "baseHalers": row.base_halers,
                "rateUnits": row.rate_units,
                "rateSourceKind": row.rate_source,
                "interestHalers": row.interest_halers,
                "capped": row.capped,
                "carryAfter": row.carry_after,
            }
            for row in cycle.rows
        ],
    }


def _profile_document(profile: BackupProfile) -> _Json:
    return {
        "id": profile.id,
        "name": profile.name,
        "archived": profile.archived,
        "defaultEnvelopeId": profile.default_envelope_id,
    }


def _envelope_document(envelope: BackupEnvelope) -> _Json:
    units = envelope.individual_rate_units
    return {
        "id": envelope.id,
        "profileId": envelope.profile_id,
        "name": envelope.settings.name,
        "description": envelope.settings.description,
        "targetAmountHalers": envelope.settings.goal_halers,
        "rateSource": (
            {"type": "inherited"} if units is None else {"type": "custom", "rateUnits": units}
        ),
        "archived": envelope.archived,
        "isDefault": envelope.is_default,
    }


def _rule_document(rule: BackupRule) -> _Json:
    terms = rule.terms
    return {
        "matchingId": rule.id,
        "envelopeId": rule.envelope_id,
        "coefficientHundredths": terms.coefficient_hundredths,
        "minDepositHalers": terms.min_deposit_halers,
        "budget": (
            {"budgetType": "uncapped"}
            if terms.budget_halers is None
            else {"budgetType": "capped", "totalBudgetHalers": terms.budget_halers}
        ),
        "expiresDate": None if terms.expires_date is None else terms.expires_date.isoformat(),
        "expiresAtUtcMs": rule.expires_at_utc_ms,
        "status": (
            {"state": "active"}
            if rule.end is None
            else {
                "state": "terminated",
                "terminationReason": rule.end.reason,
                "recognizedAtUtcMs": rule.end.recognized_at_utc_ms,
            }
        ),
        "createdAtUtcMs": rule.created_at_utc_ms,
    }


def _operation_document(operation: PostedOperation) -> _Json:
    return {
        "operationId": operation.operation_id,
        "operationSequence": operation.sequence,
        "postedAtUtcMs": operation.posted_at_utc_ms,
        "items": [_item_document(item, operation.operation_id) for item in operation.items],
    }


def _item_document(item: PostedItem, operation_id: str) -> _Json:
    document: _Json = {
        "itemId": item.item_id,
        "operationId": operation_id,
        "childId": item.child_id,
        "envelopeId": item.envelope_id,
        "envelopeNameAtTime": item.envelope_name_at_time,
        "type": item.type,
        "balanceDeltaHalers": item.delta_halers,
        "note": item.note,
    }
    # Which of these an item has follows from its type; a missing one is left out, never null.
    optional: _Json = {
        "correctionCategory": item.correction_category,
        "correctionRefItemId": item.correction_ref_item_id,
        "matchingId": item.matching_id,
        "matchingReason": item.matching_reason,
        "sourceDepositItemId": item.source_deposit_item_id,
        "cycleId": item.cycle_id,
    }
    document.update((name, value) for name, value in optional.items() if value is not None)
    return document
