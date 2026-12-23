"""The whole bank as one value: what an export writes and an import replaces (SPR-021).

Nothing here is checked against anything else. A value may come from a file, so only
`domain.backup_json` says what a single field can hold.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from zoneinfo import ZoneInfo

from domain.bank_store import BankConfiguration, EnvelopeSettings
from domain.clock import utc_ms_to_datetime
from domain.ledger import PostedOperation
from domain.matching import MatchingTerms, TerminationReason
from domain.settlement import CycleRow


class BackupLimit(StrEnum):
    """What a technical limit of a backup measures (SPR-026)."""

    FILE_BYTES = "fileBytes"
    DEPTH = "depth"
    STRING_BYTES = "stringBytes"


@dataclass(frozen=True, slots=True)
class CompletedCycle:
    """A settled cycle with its rows, ordered by envelope (TIM-024)."""

    scheduled_for_utc_ms: int
    processed_at_utc_ms: int
    rows: tuple[CycleRow, ...]

    def __post_init__(self) -> None:
        rows = tuple(sorted(self.rows, key=lambda row: row.envelope_id))
        object.__setattr__(self, "rows", rows)

    @property
    def cycle_id(self) -> str:
        """The stable identity of the cycle (TIM-017)."""
        return str(self.scheduled_for_utc_ms)


@dataclass(frozen=True, slots=True)
class BackupProfile:
    """A child."""

    id: str
    name: str
    archived: bool
    default_envelope_id: str


@dataclass(frozen=True, slots=True)
class BackupEnvelope:
    """An envelope. `archived` is its own state, whatever that of the child is (OPR-027)."""

    id: str
    profile_id: str
    settings: EnvelopeSettings
    # None: the global rate applies. 0 is a rate of its own (TIM-022 point 2).
    individual_rate_units: int | None
    archived: bool
    is_default: bool


@dataclass(frozen=True, slots=True)
class RuleEnd:
    """The recorded final end of a matching rule (OPR-019)."""

    reason: TerminationReason
    recognized_at_utc_ms: int


@dataclass(frozen=True, slots=True)
class BackupRule:
    """A matching rule. What it has paid follows from the items, so it is not here."""

    id: str
    envelope_id: str
    terms: MatchingTerms
    # None exactly when the terms have no last day (OPR-013).
    expires_at_utc_ms: int | None
    # None: active, although the rule may have expired already (OPR-019 point 4).
    end: RuleEnd | None
    created_at_utc_ms: int


@dataclass(frozen=True, slots=True)
class BankData:
    """All data of an activated bank.

    The parts are put into the order of the export here (SCH-004 point 5), so equal content
    makes equal values. The items of an operation keep the order they were posted in.
    """

    configuration: BankConfiguration
    completed_cycles: tuple[CompletedCycle, ...]
    profiles: tuple[BackupProfile, ...]
    envelopes: tuple[BackupEnvelope, ...]
    rules: tuple[BackupRule, ...]
    operations: tuple[PostedOperation, ...]

    def __post_init__(self) -> None:
        ordered = {
            "completed_cycles": sorted(
                self.completed_cycles, key=lambda cycle: cycle.scheduled_for_utc_ms
            ),
            "profiles": sorted(self.profiles, key=lambda profile: profile.id),
            "envelopes": sorted(self.envelopes, key=lambda envelope: envelope.id),
            "rules": sorted(self.rules, key=lambda rule: rule.id),
            "operations": sorted(self.operations, key=lambda operation: operation.sequence),
        }
        for name, values in ordered.items():
            object.__setattr__(self, name, tuple(values))


@dataclass(frozen=True, slots=True)
class BankSummary:
    """What a parent sees of a whole bank before an import replaces it (SPR-001 point 3)."""

    # By name, the archived ones last.
    children: tuple[BackupProfile, ...]
    envelope_count: int
    operation_count: int
    completed_week_count: int
    balance_halers: int
    # In the zone of the bank; None: nothing was posted and no week completed yet.
    last_entry_on: date | None


def summarize(bank: BankData) -> BankSummary:
    entries = [operation.posted_at_utc_ms for operation in bank.operations]
    entries += [cycle.processed_at_utc_ms for cycle in bank.completed_cycles]
    zone_id = bank.configuration.schedule.zone_id
    return BankSummary(
        children=tuple(sorted(bank.profiles, key=lambda child: (child.archived, child.name))),
        envelope_count=len(bank.envelopes),
        operation_count=len(bank.operations),
        completed_week_count=len(bank.completed_cycles),
        balance_halers=sum(
            item.delta_halers for operation in bank.operations for item in operation.items
        ),
        last_entry_on=_date_in(zone_id, max(entries)) if entries else None,
    )


def _date_in(zone_id: str, utc_ms: int) -> date:
    try:
        return utc_ms_to_datetime(utc_ms).astimezone(ZoneInfo(zone_id)).date()
    except OverflowError:
        # The format allows instants after the year 9999.
        return date.max
