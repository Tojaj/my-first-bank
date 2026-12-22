"""What a ledger operation is, when it is allowed and how it counts in the metrics."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from domain.errors import (
    EmptyOperation,
    EnvelopeArchived,
    InsufficientFunds,
    InvalidTransfer,
    MoneyLimitExceeded,
    ProfileArchived,
)
from domain.money import MAX_MONEY_HALERS, require_positive_amount, require_signed_amount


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

    def __post_init__(self) -> None:
        # A mistake in the calling code, not in the parent's input, hence no DomainError.
        is_correction = self.type is ItemType.CORRECTION
        if is_correction != (self.correction_category is not None):
            raise ValueError("a correction, and only a correction, has a category")
        if self.correction_ref_item_id is not None and not is_correction:
            raise ValueError("only a correction may refer to another item")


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


# Balance changes counted by each metric (DAT-003).
_METRIC: dict[tuple[ItemType, CorrectionCategory | None], str] = {
    (ItemType.CHILD_DEPOSIT, None): "own_deposits",
    (ItemType.PARENT_BONUS, None): "bonuses",
    (ItemType.MATCHING, None): "bonuses",
    (ItemType.INTEREST, None): "interest",
    (ItemType.WITHDRAWAL, None): "withdrawals",
    (ItemType.TRANSFER, None): "net_transfers",
    (ItemType.CORRECTION, CorrectionCategory.OWN_DEPOSITS): "own_deposits",
    (ItemType.CORRECTION, CorrectionCategory.BONUSES): "bonuses",
    (ItemType.CORRECTION, CorrectionCategory.INTERESTS): "interest",
    (ItemType.CORRECTION, CorrectionCategory.WITHDRAWALS): "withdrawals",
    (ItemType.CORRECTION, CorrectionCategory.NONE): "unclassified_corrections",
}


def metrics_from_sums(
    rows: Iterable[tuple[ItemType, CorrectionCategory | None, int]],
) -> Metrics:
    """Metrics from sums of balance changes grouped by item type and correction category."""
    totals = dict.fromkeys(_METRIC.values(), 0)
    for item_type, category, delta_halers in rows:
        totals[_METRIC[item_type, category]] += delta_halers
    # The only metric that grows when the balance falls.
    totals["withdrawals"] = -totals["withdrawals"]
    return Metrics(**totals)


def check_operation(view: LedgerView, items: Sequence[PlannedItem]) -> None:
    """Raise a `DomainError` unless all items may be posted together as one operation."""
    if not items:
        raise EmptyOperation
    for item in items:
        _check_amount(item)
    # Keyed by ID, so an envelope with several items is checked once, for their sum.
    envelopes = {item.envelope_id: view.envelope(item.envelope_id) for item in items}
    if any(item.type is ItemType.TRANSFER for item in items):
        _check_transfer(items, envelopes)
    for envelope in envelopes.values():
        if envelope.profile_archived:
            raise ProfileArchived(profile_id=envelope.profile_id)
        if envelope.archived:
            raise EnvelopeArchived(envelope_id=envelope.id)
    for envelope_id, envelope in envelopes.items():
        change = sum(item.delta_halers for item in items if item.envelope_id == envelope_id)
        _check_balance(envelope, change)


def _check_amount(item: PlannedItem) -> None:
    match item.type:
        case ItemType.TRANSFER | ItemType.CORRECTION:
            require_signed_amount(item.delta_halers)
        case ItemType.WITHDRAWAL:
            require_positive_amount(-item.delta_halers)
        case _:
            require_positive_amount(item.delta_halers)


def _check_transfer(items: Sequence[PlannedItem], envelopes: dict[str, EnvelopeState]) -> None:
    if (
        len(items) != 2
        or any(item.type is not ItemType.TRANSFER for item in items)
        or sum(item.delta_halers for item in items) != 0
        or len(envelopes) != 2
        or len({envelope.profile_id for envelope in envelopes.values()}) != 1
    ):
        raise InvalidTransfer


def _check_balance(envelope: EnvelopeState, change_halers: int) -> None:
    balance = envelope.balance_halers + change_halers
    if balance < 0:
        raise InsufficientFunds(
            available_halers=envelope.balance_halers, requested_halers=-change_halers
        )
    if balance > MAX_MONEY_HALERS:
        raise MoneyLimitExceeded(envelope_id=envelope.id)
