"""Everything that the pages show about the bank, read in one place (section 7, FR2.3 to FR2.5)."""

import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import astuple, dataclass
from typing import Any

from django.db.models import Q, Subquery, Sum

from domain.bank_store import BankConfiguration
from domain.clock import Clock
from domain.errors import LedgerInconsistent, UnknownId
from domain.ledger import CorrectionCategory, ItemType, Metrics, metrics_from_sums
from domain.matching import MatchingTerms, has_expired
from persistence import models
from persistence.bank import BankStore
from persistence.models import Envelope, Item, MatchingRule, Profile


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


class BankOverview:
    """Reads the bank for the pages and never writes. Keeps no state, so threads can share it.

    It opens no transaction: with `BEGIN IMMEDIATE` every page would wait for a running import.
    So each total comes from the same query as its parts, but a write between two queries can
    show, for example, a new balance beside an old name until the page is loaded again.

    Every method that takes an ID raises `UnknownId` if there is none.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def settings(self) -> BankConfiguration | None:
        """The settings, or None before activation."""
        return BankStore().configuration()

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
        rules = self._active_rules(field, value)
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
                    active_rule=rules.get(row.id),
                ),
                description=row.description,
                metrics=metrics_from_sums(sums[row.id]),
                child_id=row.profile_id,
                child_name=row.profile__name,
                child_archived=row.profile__archived,
            )
            for row in found
        ]

    def _active_rules(self, field: str, value: str) -> dict[str, ActiveRule]:
        """The rules that hold now, by the ID of their envelope."""
        now_utc_ms = self._clock.now_utc_ms()
        # At most one for each envelope: the database has a unique constraint for it.
        found = (
            MatchingRule.objects.filter(
                **{f"envelope__{field}": value}, termination_reason__isnull=True
            )
            .annotate(
                drawn=Sum(
                    "items__balance_delta_halers",
                    filter=Q(items__type=ItemType.MATCHING.value),
                    default=0,
                )
            )
            .values_list(
                "envelope_id",
                "matching_id",
                "coefficient_hundredths",
                "min_deposit_halers",
                "total_budget_halers",
                "expires_date",
                "expires_at_utc_ms",
                "drawn",
            )
        )
        return {
            envelope_id: ActiveRule(
                id=matching_id,
                terms=MatchingTerms(
                    coefficient_hundredths=coefficient,
                    min_deposit_halers=minimum,
                    budget_halers=budget,
                    expires_date=expires_date,
                ),
                expires_at_utc_ms=expires_at,
                drawn_halers=drawn,
                remaining_halers=_remaining(matching_id, budget, drawn),
            )
            for (
                envelope_id,
                matching_id,
                coefficient,
                minimum,
                budget,
                expires_date,
                expires_at,
                drawn,
            ) in found
            # The end may have passed without a record of it (OPR-019 point 4).
            if not has_expired(expires_at, now_utc_ms)
        }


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
