"""What a ledger operation is, when it is allowed and how it counts in the metrics."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class ItemType(StrEnum):
    """Type of a ledger item, with the values of the backup schema."""

    CHILD_DEPOSIT = "CHILD_DEPOSIT"
    PARENT_BONUS = "PARENT_BONUS"
    MATCHING = "MATCHING"
    INTEREST = "INTEREST"
    WITHDRAWAL = "WITHDRAWAL"
    TRANSFER = "TRANSFER"
    CORRECTION = "CORRECTION"


class CorrectionCategory(StrEnum):
    """Metric changed by a correction, with the values of the backup schema (DAT-003)."""

    OWN_DEPOSITS = "ownDeposits"
    BONUSES = "bonuses"
    INTERESTS = "interests"
    WITHDRAWALS = "withdrawals"
    NONE = "none"


@dataclass(frozen=True)
class PlannedItem:
    """An item to be posted."""

    envelope_id: str
    type: ItemType
    delta_halers: int
    note: str = ""
    correction_category: CorrectionCategory | None = None
    correction_ref_item_id: str | None = None


@dataclass(frozen=True)
class EnvelopeState:
    """Current state of an envelope, as far as operations depend on it."""

    id: str
    profile_id: str
    name: str
    is_default: bool
    archived: bool
    profile_archived: bool
    balance_halers: int


@dataclass(frozen=True)
class PostedItem:
    """An item stored in the ledger."""

    item_id: str
    child_id: str
    envelope_id: str
    envelope_name_at_time: str
    type: ItemType
    delta_halers: int
    note: str
    correction_category: CorrectionCategory | None
    correction_ref_item_id: str | None


@dataclass(frozen=True)
class PostedOperation:
    """An operation stored in the ledger; `sequence` gives the ledger order (DAT-013)."""

    operation_id: str
    sequence: int
    posted_at_utc_ms: int
    items: tuple[PostedItem, ...]


class LedgerView(Protocol):
    """Current state read by the checks. Every method raises `UnknownId` for an unknown ID."""

    def envelope(self, envelope_id: str) -> EnvelopeState: ...

    def default_envelope(self, profile_id: str) -> EnvelopeState: ...

    def item_envelope_id(self, item_id: str) -> str: ...


@dataclass(frozen=True)
class Metrics:
    """Lifetime totals in halers; any of them may be negative (DAT-006)."""

    own_deposits: int
    bonuses: int
    interest: int
    withdrawals: int
    net_transfers: int
    unclassified_corrections: int


def metrics_from_sums(
    rows: Iterable[tuple[ItemType, CorrectionCategory | None, int]],
) -> Metrics:
    """Metrics from sums of balance changes grouped by item type and correction category."""
    raise NotImplementedError


def check_operation(view: LedgerView, items: Sequence[PlannedItem]) -> None:
    """Raise a `DomainError` unless all items may be posted together as one operation."""
    raise NotImplementedError
