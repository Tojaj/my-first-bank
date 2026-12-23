"""Are the data of a whole bank consistent, from the first operation to the last? (DAT-013)

Runs on every backup before its import and on every export before it is offered. It must accept
every bank that the application can produce, or that bank could never be exported. It repairs
nothing and never calculates a stored bonus again (OPR-017 point 5).
"""

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta
from enum import StrEnum
from typing import NoReturn

from domain.backup import BackupRule, BankData, CompletedCycle
from domain.clock import utc_ms_to_datetime
from domain.errors import (
    DomainError,
    InconsistentBackup,
    InsufficientFunds,
    InvalidTransfer,
    MoneyLimitExceeded,
    UnknownId,
)
from domain.interest import credit_interest, require_rate_units
from domain.ledger import (
    EnvelopeState,
    ItemType,
    MatchingReason,
    PlannedItem,
    PostedItem,
    PostedOperation,
    check_operation,
    check_operation_id,
)
from domain.matching import TerminationReason
from domain.schedule import NextCycle, Schedule, require_zone
from domain.text import clean_name, clean_note


class BackupCheck(StrEnum):
    """The check that failed; for the log and the tests, not for the parent."""

    UNIQUE = "unique"
    LINK = "link"
    TEXT = "text"
    ZONE = "zone"
    RATE = "rate"
    CALENDAR = "calendar"
    DEFAULT_ENVELOPE = "defaultEnvelope"
    CHILD = "child"
    CYCLE_ROW = "cycleRow"
    INTEREST = "interest"
    OPERATION = "operation"
    TRANSFER = "transfer"
    BALANCE = "balance"
    REFERENCE = "reference"
    MATCHING = "matching"
    BUDGET = "budget"
    RULE = "rule"
    ARCHIVED = "archived"


# What the shared check of an operation found; anything else is `OPERATION`.
_LEDGER_CHECKS: dict[type[Exception], BackupCheck] = {
    InvalidTransfer: BackupCheck.TRANSFER,
    InsufficientFunds: BackupCheck.BALANCE,
    MoneyLimitExceeded: BackupCheck.BALANCE,
    UnknownId: BackupCheck.LINK,
}

# Operations with only one item; interest and transfers have their own rules in `domain.ledger`.
_SINGLE_ITEM_TYPES = {ItemType.PARENT_BONUS, ItemType.WITHDRAWAL, ItemType.CORRECTION}
_SHARED_CHECK_TYPES = {ItemType.INTEREST, ItemType.TRANSFER}

# How the rule must have ended if a deposit has this outcome; None: in any way.
_REQUIRED_END: dict[MatchingReason, TerminationReason | None] = {
    MatchingReason.INACTIVE: None,
    MatchingReason.EXPIRED: TerminationReason.EXPIRED,
    MatchingReason.EXHAUSTED: TerminationReason.EXHAUSTED,
    MatchingReason.CAPPED: TerminationReason.EXHAUSTED,
}

_DAY = timedelta(days=1)


def check_bank(bank: BankData) -> None:
    """Raise `InconsistentBackup` at the first problem."""
    _check_unique(bank)
    _check_configuration(bank)
    _check_envelopes(bank)
    _check_cycles(bank)
    ledger = _Ledger(bank)
    for operation in bank.operations:
        ledger.replay(operation)
    _check_interest_items(bank)
    _check_rules(bank, ledger.paid)
    _check_archived(bank, ledger.balances)


def _refuse(check: BackupCheck, *ids: str) -> NoReturn:
    # Without the cause, which may hold an amount or a text of the bank.
    raise InconsistentBackup(check=check, ids=ids) from None


def _check_unique(bank: BankData) -> None:
    kinds: tuple[Iterable[str], ...] = (
        (profile.id for profile in bank.profiles),
        (envelope.id for envelope in bank.envelopes),
        (rule.id for rule in bank.rules),
        (operation.operation_id for operation in bank.operations),
        (item.item_id for operation in bank.operations for item in operation.items),
    )
    for ids in kinds:
        _require_different(ids)
    sequences: dict[int, str] = {}
    for operation in bank.operations:
        other = sequences.setdefault(operation.sequence, operation.operation_id)
        if other != operation.operation_id:
            _refuse(BackupCheck.UNIQUE, other, operation.operation_id)


def _require_different(ids: Iterable[str]) -> None:
    seen: set[str] = set()
    for each in ids:
        if each in seen:
            _refuse(BackupCheck.UNIQUE, each)
        seen.add(each)


def _check_configuration(bank: BankData) -> None:
    configuration = bank.configuration
    try:
        require_zone(configuration.schedule.zone_id)
    except DomainError:
        _refuse(BackupCheck.ZONE)
    _check_rate(bank, configuration.global_rate_units)

    # The cycles are sorted, so each one is compared with its latest predecessor.
    previous = configuration.activated_at_utc_ms
    for cycle in bank.completed_cycles:
        if not previous < cycle.scheduled_for_utc_ms <= cycle.processed_at_utc_ms:
            _refuse(BackupCheck.CALENDAR, cycle.cycle_id)
        previous = cycle.scheduled_for_utc_ms
    next_cycle = configuration.next_cycle
    if next_cycle.scheduled_for_utc_ms <= previous or not _fits_schedule(
        next_cycle, configuration.schedule
    ):
        _refuse(BackupCheck.CALENDAR, next_cycle.cycle_id)


def _fits_schedule(cycle: NextCycle, schedule: Schedule) -> bool:
    """Whether the cycle was planned for this schedule. Ignores today's zone rules (TIM-020)."""
    if (cycle.zone_id, cycle.requested_local_date.isoweekday(), cycle.requested_local_time) != (
        schedule.zone_id,
        schedule.day,
        schedule.local_time,
    ):
        return False
    # No zone can have a larger offset; also keeps timedelta() from failing.
    if abs(cycle.utc_offset_seconds) >= _DAY.total_seconds():
        return False
    offset = timedelta(seconds=cycle.utc_offset_seconds)
    try:
        local = (utc_ms_to_datetime(cycle.scheduled_for_utc_ms) + offset).replace(tzinfo=None)
    except OverflowError:
        return False
    requested = datetime.combine(cycle.requested_local_date, cycle.requested_local_time)
    # A skipped hour or a whole skipped day moves the instant later (TIM-005).
    return timedelta() <= local - requested <= _DAY


def _check_rate(bank: BankData, units: int, *ids: str) -> None:
    try:
        require_rate_units(units, bank.configuration.rate_period)
    except DomainError:
        _refuse(BackupCheck.RATE, *ids)


def _check_text(clean: Callable[[str], str], text: str, record_id: str) -> None:
    try:
        cleaned = clean(text)
    except DomainError:
        cleaned = None
    if cleaned != text:
        _refuse(BackupCheck.TEXT, record_id)


def _check_envelopes(bank: BankData) -> None:
    """Check children and envelopes, each on its own and their links (OPR-022)."""
    defaults: dict[str, list[str]] = {profile.id: [] for profile in bank.profiles}
    for envelope in bank.envelopes:
        if envelope.profile_id not in defaults:
            _refuse(BackupCheck.LINK, envelope.id, envelope.profile_id)
        _check_text(clean_name, envelope.settings.name, envelope.id)
        _check_text(clean_note, envelope.settings.description, envelope.id)
        if envelope.individual_rate_units is not None:
            _check_rate(bank, envelope.individual_rate_units, envelope.id)
        if envelope.is_default:
            if envelope.archived:
                _refuse(BackupCheck.DEFAULT_ENVELOPE, envelope.id)
            defaults[envelope.profile_id].append(envelope.id)
    for profile in bank.profiles:
        _check_text(clean_name, profile.name, profile.id)
        if defaults[profile.id] != [profile.default_envelope_id]:
            _refuse(BackupCheck.DEFAULT_ENVELOPE, profile.id)


def _check_cycles(bank: BankData) -> None:
    """Calculate every row again from its own values and the carry before it (TIM-024 point 4)."""
    owners = {envelope.id: envelope.profile_id for envelope in bank.envelopes}
    carries: dict[str, int] = {}
    for cycle in bank.completed_cycles:
        _check_cycle(bank, cycle, owners, carries)


def _check_cycle(
    bank: BankData, cycle: CompletedCycle, owners: dict[str, str], carries: dict[str, int]
) -> None:
    """Check one cycle; `carries` holds the latest carry of each envelope and is updated."""
    seen: set[str] = set()
    for row in cycle.rows:
        ids = (cycle.cycle_id, row.envelope_id)
        if row.envelope_id not in owners:
            _refuse(BackupCheck.LINK, *ids)
        if row.child_id != owners[row.envelope_id]:
            _refuse(BackupCheck.CHILD, *ids)
        if row.envelope_id in seen:
            _refuse(BackupCheck.CYCLE_ROW, *ids)
        seen.add(row.envelope_id)
        _check_rate(bank, row.rate_units, *ids)
        try:
            # The base is not compared with a balance (TIM-024 point 4).
            interest = credit_interest(
                row.base_halers,
                row.rate_units,
                bank.configuration.rate_period,
                carries.get(row.envelope_id, 0),
            )
        except DomainError:
            _refuse(BackupCheck.CYCLE_ROW, *ids)
        if (row.interest_halers, row.capped, row.carry_after) != (
            interest.interest_halers,
            interest.capped,
            interest.carry_after,
        ):
            _refuse(BackupCheck.CYCLE_ROW, *ids)
        carries[row.envelope_id] = row.carry_after


def _check_interest_items(bank: BankData) -> None:
    """Compare the rows that paid something with the items, one to one (TIM-024 point 3).

    An envelope is at most once in a cycle on either side, and names its own child: the rows and
    the ledger were checked before.
    """
    rows = {
        (cycle.cycle_id, row.envelope_id): row.interest_halers
        for cycle in bank.completed_cycles
        for row in cycle.rows
        if row.interest_halers
    }
    items = {
        (item.cycle_id, item.envelope_id): item.delta_halers
        for operation in bank.operations
        for item in operation.items
        if item.cycle_id is not None
    }
    for key in (*rows, *items):
        if rows.get(key) != items.get(key):
            _refuse(BackupCheck.INTEREST, *key)


def _check_rules(bank: BankData, paid: Counter[str]) -> None:
    """Check the final state of every matching rule (OPR-016, OPR-019)."""
    active: dict[str, str] = {}
    for rule in bank.rules:
        if rule.end is None:
            other = active.setdefault(rule.envelope_id, rule.id)
            if other != rule.id:
                _refuse(BackupCheck.RULE, other, rule.id)
        elif rule.end.reason is TerminationReason.EXPIRED and (
            rule.expires_at_utc_ms is None or rule.end.recognized_at_utc_ms < rule.expires_at_utc_ms
        ):
            _refuse(BackupCheck.RULE, rule.id)
        if not _budget_fits(rule, paid[rule.id]):
            _refuse(BackupCheck.BUDGET, rule.id)


def _budget_fits(rule: BackupRule, paid_halers: int) -> bool:
    budget = rule.terms.budget_halers
    exhausted = rule.end is not None and rule.end.reason is TerminationReason.EXHAUSTED
    if budget is None:
        return not exhausted
    if exhausted:
        return paid_halers == budget
    # An active rule ends as soon as its budget is used up (OPR-016 point 5).
    return paid_halers < budget if rule.end is None else paid_halers <= budget


def _check_archived(bank: BankData, balances: dict[str, int]) -> None:
    """Whatever is archived holds no money and no active rule (OPR-024 to OPR-027)."""
    archived_profiles = {profile.id for profile in bank.profiles if profile.archived}
    with_active_rule = {rule.envelope_id for rule in bank.rules if rule.end is None}
    for envelope in bank.envelopes:
        if (envelope.archived or envelope.profile_id in archived_profiles) and (
            balances[envelope.id] or envelope.id in with_active_rule
        ):
            _refuse(BackupCheck.ARCHIVED, envelope.id)


class _Ledger:
    """The state of the bank after the operations replayed so far.

    Nothing is archived here: the backup does not say when an envelope was.
    """

    def __init__(self, bank: BankData) -> None:
        self.balances = {envelope.id: 0 for envelope in bank.envelopes}
        # Bonuses by rule (OPR-016 point 2).
        self.paid: Counter[str] = Counter()
        self._envelopes = {envelope.id: envelope for envelope in bank.envelopes}
        self._rules = {rule.id: rule for rule in bank.rules}
        for rule in bank.rules:
            if rule.envelope_id not in self._envelopes:
                _refuse(BackupCheck.LINK, rule.id, rule.envelope_id)
        # Envelope of every item posted so far.
        self._item_envelopes: dict[str, str] = {}
        # Rules known to have ended by now, and envelopes known to have had a rule.
        self._ended: set[str] = set()
        self._matched: set[str] = set()

    def envelope(self, envelope_id: str) -> EnvelopeState:
        """Implements `domain.ledger.EnvelopeView`."""
        envelope = self._envelopes.get(envelope_id)
        if envelope is None:
            raise UnknownId(unknown_id=envelope_id)
        return EnvelopeState(
            id=envelope.id,
            profile_id=envelope.profile_id,
            name=envelope.settings.name,
            is_default=envelope.is_default,
            archived=False,
            profile_archived=False,
            balance_halers=self.balances[envelope_id],
        )

    def replay(self, operation: PostedOperation) -> None:
        """Check the operation as if it were posted now, then post it."""
        try:
            planned = _planned_items(operation)
            check_operation(self, planned)
            check_operation_id(operation.operation_id, planned)
        except (DomainError, ValueError) as error:
            _refuse(_LEDGER_CHECKS.get(type(error), BackupCheck.OPERATION), operation.operation_id)
        if not self._has_known_shape(operation.items):
            _refuse(BackupCheck.OPERATION, operation.operation_id)
        for item in operation.items:
            self._check_item(item)
        for item in operation.items:
            self.balances[item.envelope_id] += item.delta_halers
            self._item_envelopes[item.item_id] = item.envelope_id
            if item.type is ItemType.MATCHING and item.matching_id is not None:
                self.paid[item.matching_id] += item.delta_halers

    def _has_known_shape(self, items: Sequence[PostedItem]) -> bool:
        """Whether some form of the application posts such an operation."""
        first = items[0].type
        if first in _SHARED_CHECK_TYPES:
            return True
        if first in _SINGLE_ITEM_TYPES:
            return len(items) == 1
        # `check_operation` has paired every bonus with a deposit.
        deposits = [item.envelope_id for item in items if item.type is ItemType.CHILD_DEPOSIT]
        return (
            all(item.type in (ItemType.CHILD_DEPOSIT, ItemType.MATCHING) for item in items)
            and len(set(deposits)) == len(deposits)
            and len({self._envelopes[envelope_id].profile_id for envelope_id in deposits}) == 1
        )

    def _check_item(self, item: PostedItem) -> None:
        if item.child_id != self._envelopes[item.envelope_id].profile_id:
            _refuse(BackupCheck.CHILD, item.item_id)
        _check_text(clean_name, item.envelope_name_at_time, item.item_id)
        _check_text(clean_note, item.note, item.item_id)
        reference = item.correction_ref_item_id
        # Only items of earlier operations are known here (DAT-007).
        if reference is not None and self._item_envelopes.get(reference) != item.envelope_id:
            _refuse(BackupCheck.REFERENCE, item.item_id, reference)
        if item.type is ItemType.CHILD_DEPOSIT:
            self._check_outcome(item)

    def _check_outcome(self, item: PostedItem) -> None:
        """Check the matching outcome of a deposit; its bonus has the same rule (OPR-017)."""
        if item.matching_id is None or item.matching_reason is None:
            # Once an envelope has had a rule, every deposit says what the rule did.
            if item.envelope_id in self._matched:
                _refuse(BackupCheck.MATCHING, item.item_id)
            return
        self._matched.add(item.envelope_id)
        rule = self._rules.get(item.matching_id)
        if rule is None:
            _refuse(BackupCheck.LINK, item.item_id, item.matching_id)
        ids = (item.item_id, rule.id)
        if rule.envelope_id != item.envelope_id:
            _refuse(BackupCheck.MATCHING, *ids)
        if rule.id in self._ended and item.matching_reason is not MatchingReason.INACTIVE:
            _refuse(BackupCheck.MATCHING, *ids)
        if item.matching_reason in _REQUIRED_END:
            required = _REQUIRED_END[item.matching_reason]
            if rule.end is None or required not in (None, rule.end.reason):
                _refuse(BackupCheck.MATCHING, *ids)
            self._ended.add(rule.id)


def _planned_items(operation: PostedOperation) -> list[PlannedItem]:
    """The items as they were before posting. Raises a `ValueError` if they never could be."""
    positions = {item.item_id: position for position, item in enumerate(operation.items, start=1)}

    def plan(item: PostedItem) -> PlannedItem:
        source = item.source_deposit_item_id
        if source is not None and source not in positions:
            raise ValueError("a bonus needs a deposit of the same operation")
        return PlannedItem(
            envelope_id=item.envelope_id,
            type=item.type,
            delta_halers=item.delta_halers,
            correction_category=item.correction_category,
            correction_ref_item_id=item.correction_ref_item_id,
            cycle_id=item.cycle_id,
            matching_id=item.matching_id,
            matching_reason=item.matching_reason,
            source_position=None if source is None else positions[source],
        )

    return [plan(item) for item in operation.items]
