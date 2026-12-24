"""Everything that the pages show about the bank, read in one place (section 7, FR2.3 to FR2.5)."""

import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import astuple, dataclass
from enum import StrEnum
from functools import wraps
from typing import Any

from django.db import Error as DatabaseError
from django.db.models import Max, Q, QuerySet, Subquery, Sum
from django.db.models.functions import Coalesce

from domain.bank_store import BankConfiguration
from domain.clock import Clock
from domain.errors import LedgerInconsistent, UnknownId
from domain.ledger import CorrectionCategory, ItemType, MatchingReason, Metrics, metrics_from_sums
from domain.matching import MatchingTerms, TerminationReason, has_expired
from persistence import models
from persistence.bank import BankStore
from persistence.models import (
    AppState,
    CompletedCycle,
    CompletedCycleRow,
    Envelope,
    Item,
    MatchingRule,
    Operation,
    Profile,
)
from persistence.startup import StartupStatus, last_startup_result


@dataclass(frozen=True)
class ChildRow:
    """A child in the list of children."""

    id: str
    name: str
    balance_halers: int


@dataclass(frozen=True)
class Children:
    """All children, each list sorted by name."""

    active: tuple[ChildRow, ...]
    archived: tuple[ChildRow, ...]


@dataclass(frozen=True)
class ActiveRule:
    """A matching rule that would add a bonus to a deposit made now."""

    id: str
    terms: MatchingTerms
    # None: no end. The rule holds only before this instant (OPR-013).
    expires_at_utc_ms: int | None
    # Sum of the bonuses the rule has paid (OPR-016 point 7).
    drawn_halers: int
    # None: no budget.
    remaining_halers: int | None


@dataclass(frozen=True)
class PastRule:
    """A matching rule that adds nothing any more."""

    id: str
    terms: MatchingTerms
    # Sum of the bonuses the rule has paid (OPR-016 point 7).
    drawn_halers: int
    reason: TerminationReason


@dataclass(frozen=True)
class EnvelopeRow:
    """An envelope in the list of a child's envelopes."""

    id: str
    name: str
    is_default: bool
    archived: bool
    balance_halers: int
    # None: no goal (OPR-023).
    goal_halers: int | None
    # The effective rate, and whether it is the envelope's own; 0 can be its own too (TIM-022).
    rate_units: int
    has_own_rate: bool
    active_rule: ActiveRule | None


@dataclass(frozen=True)
class ChildOverview:
    """A child with all its envelopes: the default one first, the others sorted by name."""

    id: str
    name: str
    archived: bool
    balance_halers: int
    # Of all envelopes, archived ones included (DAT-005).
    metrics: Metrics
    envelopes: tuple[EnvelopeRow, ...]
    archived_envelopes: tuple[EnvelopeRow, ...]


@dataclass(frozen=True)
class EnvelopeOverview:
    """An envelope with its child."""

    envelope: EnvelopeRow
    description: str
    metrics: Metrics
    child_id: str
    child_name: str
    child_archived: bool
    # The newest first.
    ended_rules: tuple[PastRule, ...]


@dataclass(frozen=True)
class CorrectedItem:
    """The posted item that a correction refers to."""

    type: ItemType
    delta_halers: int
    posted_at_utc_ms: int


@dataclass(frozen=True)
class InterestFacts:
    """How interest was calculated (TIM-024), and for when it was planned (TIM-004)."""

    scheduled_for_utc_ms: int
    base_halers: int
    rate_units: int
    # Reduced by the balance limit (TIM-023).
    capped: bool


@dataclass(frozen=True)
class HistoryItem:
    """A posted item with what explains it."""

    id: str
    posted_at_utc_ms: int
    type: ItemType
    delta_halers: int
    # Names at the time of posting (DAT-004).
    envelope_name: str
    # Only for a transfer.
    other_envelope_name: str | None
    note: str
    # None: not a deposit, or its envelope never had a matching rule (OPR-017).
    matching_reason: MatchingReason | None
    # What the parent added to this deposit.
    bonus_halers: int
    correction_category: CorrectionCategory | None
    corrected: CorrectedItem | None
    interest: InterestFacts | None


@dataclass(frozen=True)
class HistoryPage:
    """Items from the newest one (DAT-013), at most `HISTORY_PAGE_SIZE` of them."""

    items: tuple[HistoryItem, ...]
    has_older: bool


@dataclass(frozen=True)
class BalancePoint:
    """The balance of an envelope after an operation."""

    at_utc_ms: int
    balance_halers: int


class BankCondition(StrEnum):
    """What the pages must say about the bank, the most important first (section 7 point 2)."""

    # A check runs, for example after an import (DAT-012).
    CHECKING = "checking"
    # The check found damage (DAT-014).
    DAMAGED = "damaged"
    # The check did not finish; the tick repeats it (DAT-014 point 7).
    UNFINISHED = "unfinished"
    # The clock is behind the last entry, so interest waits (TIM-010 point 3).
    CLOCK_BEHIND = "clockBehind"
    # The last cycle paid less interest because of the balance limit (TIM-023).
    INTEREST_LIMITED = "interestLimited"


@dataclass(frozen=True)
class BankState:
    condition: BankCondition
    # Only for damage: the names of the checks that failed.
    failed_checks: tuple[str, ...] = ()
    # Only for limited interest: the name of the child and of the envelope.
    limited: tuple[tuple[str, str], ...] = ()

    @property
    def is_unverified(self) -> bool:
        """Nothing may be written or backed up, and no amount is certain."""
        return self.condition in (
            BankCondition.CHECKING,
            BankCondition.DAMAGED,
            BankCondition.UNFINISHED,
        )


@dataclass(frozen=True)
class NewInterest:
    """The interest that nobody has confirmed yet, for one banner (section 7 point 3)."""

    halers: int
    # Weeks that paid interest; the others are not worth a mention.
    weeks: int
    # Planned instant of the last cycle included here; closing the banner sends it back.
    last_cycle_utc_ms: int
    # Some of it was reduced by the balance limit (TIM-023).
    limited: bool
    # The ID and name of each child that got some of it, sorted by name.
    children: tuple[tuple[str, str], ...]


class BankUnreadable(Exception):
    """The stored data are so damaged that they cannot be shown (DAT-014 point 6).

    The cause is in `__cause__`; its text may quote data of the bank.
    """


# What reading damaged data raises: SQLite itself, a contradiction, or a value of a wrong kind.
# Any other error is a mistake in the code.
_READING_ERRORS = (DatabaseError, LedgerInconsistent, ValueError, TypeError, OverflowError)


def _reports_unreadable[T](cls: type[T]) -> type[T]:
    """Make every public method of the class raise `BankUnreadable` instead of these errors."""

    def reporting(read: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(read)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return read(*args, **kwargs)
            except _READING_ERRORS as error:
                raise BankUnreadable from error

        return wrapper

    for name, member in list(vars(cls).items()):
        if callable(member) and not name.startswith("_"):
            setattr(cls, name, reporting(member))
    return cls


CLOCK_TOLERANCE_MS = 5 * 60_000

HISTORY_PAGE_SIZE = 50
MAX_BALANCE_POINTS = 200


@_reports_unreadable
class BankOverview:
    """Reads the bank for the pages and never writes. Keeps no state, so threads can share it.

    It opens no transaction: with `BEGIN IMMEDIATE` every page would wait for a running import.
    So each total comes from the same query as its parts, but a write between two queries can
    show, for example, a new balance beside an old name until the page is loaded again.

    `child` and `envelope` raise `UnknownId` for an unknown ID; `history` and `balance_points` find
    nothing. Every method raises `BankUnreadable` if the stored data cannot be read.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def settings(self) -> BankConfiguration | None:
        """The settings, or None before activation."""
        return BankStore().configuration()

    def state(self) -> BankState | None:
        """The one thing to say about the state of the bank, or None if all is well."""
        result = last_startup_result()
        if result is not None:
            if result.status is StartupStatus.INCONSISTENT:
                checks = tuple(finding.check for finding in result.findings)
                return BankState(BankCondition.DAMAGED, failed_checks=checks)
            if result.status is StartupStatus.INCOMPLETE:
                return BankState(BankCondition.UNFINISHED)
        # A new bank is stored as not ready just before its check starts.
        if result is None or not AppState.objects.filter(is_ready=True).exists():
            return BankState(BankCondition.CHECKING)
        if self._is_clock_behind():
            return BankState(BankCondition.CLOCK_BEHIND)
        if limited := _limited_envelopes():
            return BankState(BankCondition.INTEREST_LIMITED, limited=limited)
        return None

    def new_interest(self, child_id: str | None = None) -> NewInterest | None:
        """The interest since the last closed banner, of one child or of all; None if there is none.

        One query, so that closing the banner covers exactly what it showed.
        """
        closed = AppState.objects.values("closed_cycle_utc_ms")[:1]
        found = CompletedCycleRow.objects.filter(
            cycle__scheduled_for__gt=Coalesce(Subquery(closed), 0)
        )
        if child_id is not None:
            found = found.filter(child_id=child_id)
        rows = list(
            found.values_list("cycle__scheduled_for", "child_id", "child__name").annotate(
                Sum("interest_halers"), Max("capped")
            )
        )
        paid = [row for row in rows if row[3] > 0]
        if not paid:
            return None
        children = {(row[1], row[2]) for row in paid}
        return NewInterest(
            halers=sum(row[3] for row in paid),
            weeks=len({row[0] for row in paid}),
            last_cycle_utc_ms=max(row[0] for row in rows),
            limited=any(row[4] for row in rows),
            children=tuple(sorted(children, key=lambda child: (_czech_key(child[1]), child[0]))),
        )

    def _is_clock_behind(self) -> bool:
        posted = Operation.objects.aggregate(last=Max("posted_at_utc_ms", default=0))["last"]
        processed = CompletedCycle.objects.aggregate(
            last=Max("actual_processed_at_utc_ms", default=0)
        )["last"]
        return max(posted, processed) - self._clock.now_utc_ms() > CLOCK_TOLERANCE_MS

    def children(self) -> Children:
        found = Profile.objects.values_list("id", "name", "archived").annotate(
            Sum("items__balance_delta_halers", default=0)
        )
        # The ID keeps the order of children with the same name.
        rows = sorted(found, key=lambda row: (_czech_key(row[1]), row[0]))

        def group(*, archived: bool) -> tuple[ChildRow, ...]:
            return tuple(
                ChildRow(id=profile_id, name=name, balance_halers=balance)
                for profile_id, name, is_archived, balance in rows
                if is_archived == archived
            )

        return Children(active=group(archived=False), archived=group(archived=True))

    def child(self, profile_id: str) -> ChildOverview:
        pages = self._envelopes("profile_id", profile_id)
        if not pages:
            # Every child has at least its default envelope (OPR-022).
            raise UnknownId(unknown_id=profile_id)
        rows = [page.envelope for page in pages]
        return ChildOverview(
            id=profile_id,
            name=pages[0].child_name,
            archived=pages[0].child_archived,
            balance_halers=sum(row.balance_halers for row in rows),
            metrics=_total(page.metrics for page in pages),
            envelopes=tuple(row for row in rows if not row.archived),
            archived_envelopes=tuple(row for row in rows if row.archived),
        )

    def envelope(self, envelope_id: str) -> EnvelopeOverview:
        pages = self._envelopes("id", envelope_id)
        if not pages:
            raise UnknownId(unknown_id=envelope_id)
        return pages[0]

    def history(
        self,
        *,
        child_id: str | None = None,
        envelope_id: str | None = None,
        item_type: ItemType | None = None,
        text: str = "",
        page: int = 1,
    ) -> HistoryPage:
        """One page of the items that match everything given; `page` counts from 1."""
        found = Item.objects.order_by("-operation__operation_sequence", "-position")
        if child_id is not None:
            found = found.filter(child_id=child_id)
        if envelope_id is not None:
            found = found.filter(envelope_id=envelope_id)
        if item_type is not None:
            found = found.filter(type=item_type.value)
        if wanted := _search_key(text):
            # SQLite ignores the case only of English letters.
            notes = found.exclude(note="").values_list("item_id", "note")
            matching = [item_id for item_id, note in notes if wanted in _search_key(note)]
            count = len(matching)
        else:
            matching = None
            count = found.count()
        start = (page - 1) * HISTORY_PAGE_SIZE
        end = start + HISTORY_PAGE_SIZE
        if start >= count:
            return HistoryPage((), has_older=False)
        shown = found[start:end] if matching is None else found.filter(pk__in=matching[start:end])
        return HistoryPage(_history_items(shown), has_older=end < count)

    def balance_points(self, envelope_id: str) -> tuple[BalancePoint, ...]:
        """The balance after each operation, in the order of the ledger.

        With more than `MAX_BALANCE_POINTS` operations only the first one, and the last one of
        each of equal parts of the time. The time never goes back, even if the clock was set back.
        """
        found = (
            Item.objects.filter(envelope_id=envelope_id)
            .values_list("operation__operation_sequence", "operation__posted_at_utc_ms")
            .annotate(Sum("balance_delta_halers"))
            .order_by("operation__operation_sequence")
        )
        points: list[BalancePoint] = []
        at_utc_ms = balance = 0
        for _, posted_at_utc_ms, change in found:
            at_utc_ms = max(at_utc_ms, posted_at_utc_ms)
            balance += change
            points.append(BalancePoint(at_utc_ms, balance))
        if len(points) <= MAX_BALANCE_POINTS:
            return tuple(points)
        start = points[0].at_utc_ms
        length = points[-1].at_utc_ms - start + 1
        parts = MAX_BALANCE_POINTS - 1
        # A later operation replaces an earlier one of the same part.
        last = {(point.at_utc_ms - start) * parts // length: point for point in points[1:]}
        return (points[0], *last.values())

    def _envelopes(self, field: str, value: str) -> list[EnvelopeOverview]:
        """The envelopes whose `field` has the value, the default one first, then by name."""
        # In one query with the envelope, so there is a global rate whenever there is an envelope.
        global_rate = models.BankConfiguration.objects.values("global_rate_units")[:1]
        found: list[Any] = list(
            Envelope.objects.filter(**{field: value})
            .annotate(global_rate_units=Subquery(global_rate))
            .values_list(
                "id",
                "name",
                "description",
                "is_default",
                "archived",
                "target_amount_halers",
                "custom_rate_units",
                "global_rate_units",
                "profile_id",
                "profile__name",
                "profile__archived",
                named=True,
            )
        )
        found.sort(key=lambda row: (not row.is_default, _czech_key(row.name), row.id))
        sums = _sums(field, value)
        active_rules, ended_rules = self._rules(field, value)
        return [
            EnvelopeOverview(
                envelope=EnvelopeRow(
                    id=row.id,
                    name=row.name,
                    is_default=row.is_default,
                    archived=row.archived,
                    balance_halers=sum(halers for _, _, halers in sums[row.id]),
                    goal_halers=row.target_amount_halers,
                    rate_units=(
                        row.global_rate_units
                        if row.custom_rate_units is None
                        else row.custom_rate_units
                    ),
                    has_own_rate=row.custom_rate_units is not None,
                    active_rule=active_rules.get(row.id),
                ),
                description=row.description,
                metrics=metrics_from_sums(sums[row.id]),
                child_id=row.profile_id,
                child_name=row.profile__name,
                child_archived=row.profile__archived,
                ended_rules=tuple(ended_rules[row.id]),
            )
            for row in found
        ]

    def _rules(
        self, field: str, value: str
    ) -> tuple[dict[str, ActiveRule], dict[str, list[PastRule]]]:
        """The rules that hold now, and those that have ended, by the ID of their envelope."""
        now_utc_ms = self._clock.now_utc_ms()
        found = (
            MatchingRule.objects.filter(**{f"envelope__{field}": value})
            .annotate(
                drawn=Sum(
                    "items__balance_delta_halers",
                    filter=Q(items__type=ItemType.MATCHING.value),
                    default=0,
                )
            )
            .order_by("-created_at_utc_ms", "matching_id")
        )
        # At most one for each envelope: the database has a unique constraint for it.
        active: dict[str, ActiveRule] = {}
        ended: dict[str, list[PastRule]] = defaultdict(list)
        for row in found:
            drawn: int = row.drawn  # type: ignore[attr-defined] - annotated above
            terms = MatchingTerms(
                coefficient_hundredths=row.coefficient_hundredths,
                min_deposit_halers=row.min_deposit_halers,
                budget_halers=row.total_budget_halers,
                expires_date=row.expires_date,
            )
            if row.termination_reason is not None:
                reason = TerminationReason(row.termination_reason)
            elif has_expired(row.expires_at_utc_ms, now_utc_ms):
                # The end may have passed without a record of it (OPR-019 point 4).
                reason = TerminationReason.EXPIRED
            else:
                active[row.envelope_id] = ActiveRule(
                    id=row.matching_id,
                    terms=terms,
                    expires_at_utc_ms=row.expires_at_utc_ms,
                    drawn_halers=drawn,
                    remaining_halers=_remaining(row.matching_id, row.total_budget_halers, drawn),
                )
                continue
            ended[row.envelope_id].append(PastRule(row.matching_id, terms, drawn, reason))
        return active, ended


def _limited_envelopes() -> tuple[tuple[str, str], ...]:
    """The child and the envelope of each interest that the last cycle limited."""
    last = CompletedCycle.objects.order_by("-scheduled_for").values("cycle_id")[:1]
    names = CompletedCycleRow.objects.filter(cycle__in=last, capped=True).values_list(
        "child__name", "envelope__name"
    )
    return tuple(sorted(names, key=lambda row: (_czech_key(row[0]), _czech_key(row[1]))))


def _search_key(text: str) -> str:
    """Trimmed text for a comparison without case, however its accents are stored."""
    return unicodedata.normalize("NFC", text.strip()).casefold()


def _history_items(shown: QuerySet[Item]) -> tuple[HistoryItem, ...]:
    """The items with what other rows say about them, in one more query for each kind of row."""
    items = list(shown.select_related("operation", "correction_ref_item__operation"))
    bonuses: dict[str | None, int] = {}
    transfers: dict[str, list[Item]] = defaultdict(list)
    for item in Item.objects.filter(
        operation__in={item.operation_id for item in items},
        type__in=(ItemType.MATCHING.value, ItemType.TRANSFER.value),
    ):
        if item.type == ItemType.MATCHING.value:
            bonuses[item.source_deposit_item_id] = item.balance_delta_halers
        else:
            transfers[item.operation_id].append(item)
    cycle_ids = {item.cycle_id for item in items if item.cycle_id is not None}
    interest = {
        (row.cycle_id, row.envelope_id): InterestFacts(
            scheduled_for_utc_ms=row.cycle.scheduled_for,
            base_halers=row.base_halers,
            rate_units=row.rate_units,
            capped=row.capped,
        )
        for row in CompletedCycleRow.objects.filter(
            cycle__in=cycle_ids, envelope__in={item.envelope_id for item in items}
        ).select_related("cycle")
    }

    def other_name(item: Item) -> str | None:
        others = (other for other in transfers[item.operation_id] if other.pk != item.pk)
        return next((other.envelope_name_at_time for other in others), None)

    return tuple(
        HistoryItem(
            id=item.item_id,
            posted_at_utc_ms=item.operation.posted_at_utc_ms,
            type=ItemType(item.type),
            delta_halers=item.balance_delta_halers,
            envelope_name=item.envelope_name_at_time,
            other_envelope_name=(
                other_name(item) if item.type == ItemType.TRANSFER.value else None
            ),
            note=item.note,
            matching_reason=(
                None if item.matching_reason is None else MatchingReason(item.matching_reason)
            ),
            bonus_halers=bonuses.get(item.item_id, 0),
            correction_category=(
                None
                if item.correction_category is None
                else CorrectionCategory(item.correction_category)
            ),
            corrected=_corrected(item.correction_ref_item),
            interest=interest.get((item.cycle_id or "", item.envelope_id)),
        )
        for item in items
    )


def _corrected(item: Item | None) -> CorrectedItem | None:
    if item is None:
        return None
    return CorrectedItem(
        type=ItemType(item.type),
        delta_halers=item.balance_delta_halers,
        posted_at_utc_ms=item.operation.posted_at_utc_ms,
    )


type _Sum = tuple[ItemType, CorrectionCategory | None, int]


def _sums(field: str, value: str) -> dict[str, list[_Sum]]:
    """Sums of balance changes by type and category, for each envelope that has any."""
    found = (
        Item.objects.filter(**{f"envelope__{field}": value})
        .values_list("envelope_id", "type", "correction_category")
        .annotate(Sum("balance_delta_halers"))
    )
    sums: dict[str, list[_Sum]] = defaultdict(list)
    for envelope_id, item_type, category, halers in found:
        sums[envelope_id].append(
            (
                ItemType(item_type),
                None if category is None else CorrectionCategory(category),
                halers,
            )
        )
    return sums


def _total(metrics: Iterable[Metrics]) -> Metrics:
    return Metrics(*(sum(column) for column in zip(*map(astuple, metrics), strict=True)))


def _remaining(matching_id: str, budget_halers: int | None, drawn_halers: int) -> int | None:
    if budget_halers is None:
        return None
    remaining = budget_halers - drawn_halers
    if remaining < 0:
        raise LedgerInconsistent(matching_id=matching_id)
    return remaining


# Czech sorts these as letters of their own, each right after its first character here.
_AFTER = "\U0010ffff"
_OWN_LETTERS = {"ch": "h", "č": "c", "ř": "r", "š": "s", "ž": "z"}


def _czech_key(name: str) -> tuple[str, str]:
    """Sort key of a name in the Czech alphabet, ignoring case.

    Other accents, such as in `á` or `ů`, decide only between names that are otherwise the same.
    """
    folded = unicodedata.normalize("NFC", name.casefold())
    letters = folded
    for letter, previous in _OWN_LETTERS.items():
        letters = letters.replace(letter, previous + _AFTER)
    plain = "".join(
        char for char in unicodedata.normalize("NFD", letters) if not unicodedata.combining(char)
    )
    return plain, folded
