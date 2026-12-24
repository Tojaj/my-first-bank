"""The startup check: may this process write to the ledger? (DAT-012 to DAT-014)"""

import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from django.db import Error, connection, transaction
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import Count, Q, Sum

from domain.money import MAX_MONEY_HALERS
from persistence.app_state import ensure_app_state
from persistence.models import AppState, CompletedCycle, Item

logger = logging.getLogger(__name__)


class StartupStatus(StrEnum):
    PASSED = "passed"
    # The ledger is damaged: read-only until it is repaired (DAT-014 point 1).
    INCONSISTENT = "inconsistent"
    # The check did not finish; that proves no damage (DAT-014 point 7).
    INCOMPLETE = "incomplete"


@dataclass(frozen=True)
class Finding:
    """One failed check and the IDs it concerns, never names or notes."""

    check: str
    ids: tuple[str, ...]


@dataclass(frozen=True)
class StartupResult:
    status: StartupStatus
    findings: tuple[Finding, ...] = ()


# Result of the last check in this process, or None before the first one and while one runs. Only
# ever replaced as a whole, so threads can read it without a lock. The stored `is_ready` does not
# replace it: it cannot tell damage from an unfinished check, and if the database refuses the write
# that withdraws it, it stays true from the previous run.
_last_result: StartupResult | None = None


def last_startup_result() -> StartupResult | None:
    """The result of the last startup check of this very process; None while a check runs."""
    return _last_result


def startup_check_passed() -> bool:
    """Whether the last startup check of this very process passed; writes require it."""
    result = _last_result
    return result is not None and result.status is StartupStatus.PASSED


def run_startup_check(settle: Callable[[], None] | None = None) -> StartupResult:
    """Check the ledger and set `is_ready` to the outcome; the check only reads bank data.

    `settle` settles due cycles. It runs only after a passed check and before `is_ready` is set
    (DAT-017 point 3). A database error is logged, not raised, so that the server can start and
    show the state.
    """
    global _last_result
    _last_result = None
    # Stays if an unexpected error ends the check: it must not look as if it were still running.
    result = StartupResult(StartupStatus.INCOMPLETE)
    try:
        result = _check_and_store(settle)
    finally:
        _last_result = result
    return result


def _check_and_store(settle: Callable[[], None] | None) -> StartupResult:
    findings: list[Finding] = []
    try:
        ensure_app_state()
        # Committed before the checks: if the process dies during them, writes stay blocked.
        AppState.objects.update(is_ready=False)
        AppState.objects.update(schema_version=_last_migration())
        # One transaction, so that all checks see the same data.
        with _reading():
            for name, find in _CHECKS:
                if ids := tuple(find()):
                    findings.append(Finding(name, ids))
        if not findings:
            # Outside that transaction, because each cycle is stored in one of its own.
            if settle is not None:
                _settle(settle)
            AppState.objects.update(is_ready=True)
    except Error:
        logger.exception("Startup check did not finish; writes stay blocked")
        # Damage found before the error stays proven.
        if not findings:
            return StartupResult(StartupStatus.INCOMPLETE)
    if not findings:
        return StartupResult(StartupStatus.PASSED)
    for finding in findings:
        logger.error("Startup check %s failed: %s", finding.check, ", ".join(finding.ids))
    return StartupResult(StartupStatus.INCONSISTENT, tuple(findings))


@contextmanager
def _reading() -> Iterator[None]:
    """A transaction that takes no write lock, unlike all others (`transaction_mode`).

    Every page stores its session, so the pages would otherwise wait for the end of the check
    instead of showing that it runs (DAT-012).
    """
    database: Any = connection  # the type of the proxy does not know the attribute of SQLite
    mode = database.transaction_mode
    database.transaction_mode = "DEFERRED"
    try:
        with transaction.atomic(durable=True):
            yield
    finally:
        database.transaction_mode = mode


def _settle(settle: Callable[[], None]) -> None:
    try:
        settle()
    except Exception:
        # The check passed, so writes are safe: each settles due cycles first, and the tick
        # tries again. Without `is_ready` both would be blocked until the next restart.
        logger.exception("Settlement at start failed; the next tick or write tries again")


def _last_migration() -> str:
    applied = MigrationRecorder(connection).migration_qs.filter(app="persistence")
    return applied.order_by("-id").values_list("name", flat=True).first() or ""


def _database_integrity() -> list[str]:
    """Messages of SQLite, which name tables and indexes; covers UNIQUE, CHECK and NOT NULL."""
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA integrity_check")
        return [message for (message,) in cursor.fetchall() if message != "ok"]


def _foreign_keys() -> list[str]:
    """`table:primary key` of every row that refers to a missing row."""
    broken: dict[str, None] = {}  # a row with two broken links is listed once
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA foreign_key_check")
        for table, rowid, _parent, _index in cursor.fetchall():
            quoted = connection.ops.quote_name(table)
            key = connection.introspection.get_primary_key_column(cursor, table)
            column = connection.ops.quote_name(key or "rowid")
            cursor.execute(
                f"SELECT {column} FROM {quoted} WHERE rowid = %s",  # noqa: S608 - names from the schema
                [rowid],
            )
            broken[f"{table}:{cursor.fetchone()[0]}"] = None
    return list(broken)


def _envelope_balance() -> Iterable[str]:
    return (
        Item.objects.values("envelope_id")
        .annotate(balance=Sum("balance_delta_halers"))
        .exclude(balance__range=(0, MAX_MONEY_HALERS))
        .order_by("envelope_id")
        .values_list("envelope_id", flat=True)
    )


def _transfer_sides() -> Iterable[str]:
    return (
        Item.objects.filter(type="TRANSFER")
        .values("operation_id")
        .annotate(sides=Count("item_id"), total=Sum("balance_delta_halers"))
        .exclude(sides=2, total=0)
        .order_by("operation_id")
        .values_list("operation_id", flat=True)
    )


def _interest_cycle() -> Iterable[str]:
    return (
        Item.objects.filter(type="INTEREST")
        .filter(Q(cycle__isnull=True) | ~Q(cycle_id__in=CompletedCycle.objects.values("cycle_id")))
        .order_by("item_id")
        .values_list("item_id", flat=True)
    )


def _interest_repeated() -> list[str]:
    repeated = (
        Item.objects.filter(type="INTEREST", cycle__isnull=False)
        .values("envelope_id", "cycle_id")
        .annotate(count=Count("item_id"))
        .filter(count__gt=1)
        .order_by("envelope_id", "cycle_id")
        .values_list("envelope_id", "cycle_id")
    )
    return [f"{envelope_id}:{cycle_id}" for envelope_id, cycle_id in repeated]


# The integrity check comes first: a value it refuses can make a later sum overflow.
_CHECKS: tuple[tuple[str, Callable[[], Iterable[str]]], ...] = (
    ("database_integrity", _database_integrity),
    ("foreign_keys", _foreign_keys),
    ("envelope_balance", _envelope_balance),
    ("transfer_sides", _transfer_sides),
    ("interest_cycle", _interest_cycle),
    ("interest_repeated", _interest_repeated),
)
