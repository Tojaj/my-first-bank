"""Capturing the bank for an export and replacing it by an import (issue #131)."""

import dataclasses
import logging
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from django.db import IntegrityError, connection

from domain.backup import BankData
from domain.backup_json import write_bank
from domain.clock import FakeClock
from domain.errors import BankNotActivated, BankNotReady, InvalidRequestToken, SummaryChanged
from domain.requests import FormKind
from persistence import gateway as gateway_module
from persistence import startup
from persistence.bank_data import load_bank
from persistence.gateway import DomainWriteGateway
from persistence.models import (
    AppState,
    CompletedCycle,
    CompletedCycleRow,
    Item,
    ParentAccount,
    RequestResult,
)
from persistence.overview import BankOverview
from persistence.request_tokens import issue_token
from persistence.settlement import InterestSettler
from persistence.startup import StartupStatus
from tests.integration.test_bank_data import bank_rows, fill, fixture
from tests.integration.test_settlement import SUNDAY, WEEK, Bank

# transaction=True: a snapshot cannot be taken inside the transaction of a test case.
pytestmark = pytest.mark.django_db(transaction=True)

# Its last completed cycle is SUNDAY, the next one SUNDAY + WEEK.
CANDIDATE = fixture("valid-active-full")


@pytest.fixture
def snapshots(tmp_path: Path) -> Path:
    return tmp_path / "snapshots"


@pytest.fixture
def clock(activated_bank: FakeClock) -> FakeClock:
    return activated_bank


@pytest.fixture
def gateway(activated_gateway: Any) -> DomainWriteGateway:
    return activated_gateway


@pytest.fixture
def bank(gateway: DomainWriteGateway, clock: FakeClock) -> Bank:
    """The bank before the import, with every kind of row; its clock is after two cycles."""
    return fill(gateway, clock)


@pytest.fixture
def replace(
    gateway: DomainWriteGateway, clock: FakeClock, snapshots: Path
) -> Callable[..., startup.StartupResult]:
    def run(candidate: BankData = CANDIDATE, **changed: Any) -> startup.StartupResult:
        arguments = {
            "token": issue_token(FormKind.IMPORT_BANK, clock),
            "seen_sequence": gateway.last_sequence(),
            "snapshot_dir": snapshots,
        } | changed
        return gateway.replace_bank(arguments.pop("token"), candidate, **arguments)

    return run


def snapshot_files(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir()) if directory.is_dir() else []


def query(snapshot: Path, sql: str) -> list[Any]:
    with closing(sqlite3.connect(snapshot)) as db:
        return db.execute(sql).fetchall()


def token_key() -> str:
    return AppState.objects.get().token_key


def test_spr_014_capture_settles_nothing(gateway: DomainWriteGateway, bank: Bank):
    bank.clock.advance(3 * WEEK)
    before = bank_rows()
    captured = gateway.capture_bank()
    assert captured == load_bank()
    assert captured.configuration.next_cycle.scheduled_for_utc_ms < bank.clock.now_utc_ms()
    assert bank_rows() == before


def test_spr_029_capture_needs_an_activated_bank(db: None, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(startup, "_last_result", None)
    gateway = DomainWriteGateway(FakeClock(SUNDAY), InterestSettler())
    with pytest.raises(BankNotReady):
        gateway.capture_bank()
    startup.run_startup_check()
    with pytest.raises(BankNotActivated):
        gateway.capture_bank()


def test_dat_014_capture_needs_a_ready_bank(gateway: DomainWriteGateway):
    AppState.objects.update(is_ready=False)
    with pytest.raises(BankNotReady):
        gateway.capture_bank()


def test_spr_001_last_sequence(gateway: DomainWriteGateway, clock: FakeClock):
    assert gateway.last_sequence() == 0
    bank = Bank(gateway, clock)
    for expected in (1, 2):
        assert bank.bonus(bank.savings, 100).sequence == expected
        assert gateway.last_sequence() == expected


def test_spr_001_replaces_everything(bank: Bank, replace: Any, snapshots: Path, client: Any):
    account = ParentAccount.objects.create(
        sign_in_name="eva",
        display_name="Eva",
        password="argon2$argon2id$x",  # noqa: S106 - no real hash
    )
    client.force_login(account)
    local = "SELECT * FROM parent_accounts", "SELECT * FROM django_session"

    def local_rows() -> list[Any]:
        with connection.cursor() as cursor:
            return [cursor.execute(sql).fetchall() for sql in local]

    accounts, before, old_key = local_rows(), bank_rows(), token_key()
    assert all(accounts)
    bank.clock.set(SUNDAY + 5)

    assert replace().status is StartupStatus.PASSED

    assert load_bank() == CANDIDATE
    old_ids = {row[0] for rows in before.values() for row in rows if isinstance(row[0], str)}
    # Both banks have settled the same Sunday.
    assert old_ids & {row[0] for rows in bank_rows().values() for row in rows} == {
        str(SUNDAY),
        f"interest:{SUNDAY}",
    }
    assert not RequestResult.objects.exists()
    assert local_rows() == accounts
    assert token_key() != old_key
    assert AppState.objects.get().is_ready
    (name,) = snapshot_files(snapshots)
    assert len(query(snapshots / name, "SELECT * FROM items")) == len(before["items"])


def test_section_7_3_import_announces_only_later_interest(bank: Bank, replace: Any):
    AppState.objects.update(closed_cycle_utc_ms=SUNDAY + WEEK)
    bank.clock.set(SUNDAY + WEEK + 5)
    replace()
    # The cycle that was due is settled right after the import, so it is still announced.
    assert CompletedCycle.objects.filter(scheduled_for=SUNDAY + WEEK).exists()
    assert AppState.objects.get().closed_cycle_utc_ms == SUNDAY
    news = BankOverview(bank.clock).new_interest()
    assert news is not None
    assert (news.weeks, news.last_cycle_utc_ms) == (1, SUNDAY + WEEK)


def test_section_7_3_failed_import_keeps_the_marker(
    bank: Bank, replace: Any, monkeypatch: pytest.MonkeyPatch
):
    AppState.objects.update(closed_cycle_utc_ms=SUNDAY + WEEK)

    def fail() -> None:
        raise IntegrityError

    monkeypatch.setattr(gateway_module, "withdraw_all_tokens", fail)
    with pytest.raises(IntegrityError):
        replace()
    assert AppState.objects.get().closed_cycle_utc_ms == SUNDAY + WEEK


def test_spr_022_marker_is_not_in_the_backup(gateway: DomainWriteGateway, bank: Bank):
    before = write_bank(gateway.capture_bank())
    gateway.close_interest_banner(SUNDAY + WEEK)
    assert AppState.objects.get().closed_cycle_utc_ms == SUNDAY + WEEK
    assert write_bank(gateway.capture_bank()) == before


def test_spr_001_writes_work_after_the_import(bank: Bank, replace: Any):
    bank.clock.set(SUNDAY + 5)
    replace()
    envelope_id = CANDIDATE.envelopes[0].id
    posted = bank.bonus(envelope_id, 100)
    assert posted.sequence == CANDIDATE.operations[-1].sequence + 1


def test_spr_001_old_token_is_refused(bank: Bank, replace: Any, snapshots: Path):
    deposit = bank.token(FormKind.BONUS)
    first, second = bank.token(FormKind.IMPORT_BANK), bank.token(FormKind.IMPORT_BANK)
    bank.clock.set(SUNDAY + 5)
    replace(token=first)
    after, kept = bank_rows(), snapshot_files(snapshots)

    with pytest.raises(InvalidRequestToken):
        bank.ledger.bonus(deposit, CANDIDATE.envelopes[0].id, 100, "")
    for token in (first, second):
        with pytest.raises(InvalidRequestToken):
            replace(token=token)
    assert (bank_rows(), snapshot_files(snapshots)) == (after, kept)


def test_tim_018_token_of_another_form_is_refused(bank: Bank, replace: Any, snapshots: Path):
    before = bank_rows()
    with pytest.raises(InvalidRequestToken):
        replace(token=bank.token(FormKind.BONUS))
    assert (bank_rows(), snapshot_files(snapshots)) == (before, [])


def test_spr_001_changed_bank_needs_a_new_summary(
    gateway: DomainWriteGateway, bank: Bank, replace: Any, snapshots: Path
):
    seen, token = gateway.last_sequence(), bank.token(FormKind.IMPORT_BANK)
    bank.bonus(bank.savings, 100)
    # Due, but an import settles nothing in the bank that it replaces.
    bank.clock.advance(3 * WEEK)
    before = bank_rows()
    with pytest.raises(SummaryChanged) as changed:
        replace(token=token, seen_sequence=seen)
    assert changed.value.current == seen + 1
    assert (bank_rows(), snapshot_files(snapshots)) == (before, [])

    replace(token=token, seen_sequence=seen + 1)
    after = load_bank()
    assert after is not None
    assert after.profiles == CANDIDATE.profiles


def test_spr_001_checks_again_after_the_snapshot(
    bank: Bank, replace: Any, snapshots: Path, monkeypatch: pytest.MonkeyPatch
):
    take_snapshot = gateway_module.take_snapshot

    def take_and_change(*args: Any) -> Path:
        path = take_snapshot(*args)
        bank.bonus(bank.savings, 100)
        return path

    monkeypatch.setattr(gateway_module, "take_snapshot", take_and_change)
    with pytest.raises(SummaryChanged):
        replace()
    assert load_bank() != CANDIDATE
    assert snapshot_files(snapshots) == []


def test_spr_001_three_due_cycles_are_settled(bank: Bank, replace: Any):
    now = SUNDAY + 3 * WEEK + 7
    bank.clock.set(now)
    assert replace().status is StartupStatus.PASSED

    due = [SUNDAY + week * WEEK for week in (1, 2, 3)]
    settled = CompletedCycle.objects.filter(scheduled_for__gt=SUNDAY).order_by("scheduled_for")
    assert list(settled.values_list("scheduled_for", "actual_processed_at_utc_ms")) == [
        (instant, now) for instant in due
    ]
    assert CompletedCycleRow.objects.filter(cycle__in=settled).count() == 3
    after = load_bank()
    assert after is not None
    assert after.configuration.schedule == CANDIDATE.configuration.schedule
    assert after.configuration.activated_at_utc_ms == CANDIDATE.configuration.activated_at_utc_ms
    assert after.configuration.next_cycle.scheduled_for_utc_ms == SUNDAY + 4 * WEEK
    assert after.operations[: len(CANDIDATE.operations)] == CANDIDATE.operations


def test_spr_001_clock_behind_the_backup(bank: Bank, replace: Any):
    bank.clock.set(SUNDAY - WEEK)
    assert replace().status is StartupStatus.PASSED
    assert load_bank() == CANDIDATE
    assert AppState.objects.get().is_ready


def test_spr_001_into_an_inconsistent_bank(bank: Bank, replace: Any, snapshots: Path):
    half = Item.objects.filter(type="TRANSFER", balance_delta_halers__gt=0)
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM items WHERE item_id = %s", [half.get().item_id])
    assert startup.run_startup_check().status is StartupStatus.INCONSISTENT
    bank.clock.set(SUNDAY + 5)

    assert replace().status is StartupStatus.PASSED

    bank.bonus(CANDIDATE.envelopes[0].id, 100)
    (name,) = snapshot_files(snapshots)
    sides = query(snapshots / name, "SELECT count(*) FROM items WHERE type = 'TRANSFER'")
    assert sides == [(1,)]


def test_spr_001_into_a_bank_with_broken_links(bank: Bank, replace: Any):
    with connection.constraint_checks_disabled(), connection.cursor() as cursor:
        cursor.execute("DELETE FROM operations")
        cursor.execute("DELETE FROM profiles")
    assert startup.run_startup_check().status is StartupStatus.INCONSISTENT
    bank.clock.set(SUNDAY + 5)
    assert replace().status is StartupStatus.PASSED
    assert load_bank() == CANDIDATE


def test_spr_001_into_an_empty_installation(
    db: None, monkeypatch: pytest.MonkeyPatch, snapshots: Path
):
    monkeypatch.setattr(startup, "_last_result", None)
    startup.run_startup_check()
    clock = FakeClock(SUNDAY + 5)
    gateway = DomainWriteGateway(clock, InterestSettler())
    token = issue_token(FormKind.IMPORT_BANK, clock)
    result = gateway.replace_bank(token, CANDIDATE, seen_sequence=0, snapshot_dir=snapshots)
    assert result.status is StartupStatus.PASSED
    assert gateway.capture_bank() == CANDIDATE


def _repeated_item() -> BankData:
    operation = CANDIDATE.operations[-1]
    broken = dataclasses.replace(operation, items=operation.items * 2)
    return dataclasses.replace(CANDIDATE, operations=(*CANDIDATE.operations[:-1], broken))


@pytest.mark.parametrize(
    "candidate",
    [
        pytest.param(_repeated_item(), id="refused row"),
        # SQLite notices it only at the commit.
        pytest.param(dataclasses.replace(CANDIDATE, profiles=()), id="broken link"),
    ],
)
def test_spr_001_failure_while_storing(
    bank: Bank, replace: Any, snapshots: Path, candidate: BankData
):
    before, key, token = bank_rows(), token_key(), bank.token(FormKind.IMPORT_BANK)
    with pytest.raises(IntegrityError):
        replace(candidate, token=token)
    assert (bank_rows(), token_key(), snapshot_files(snapshots)) == (before, key, [])
    bank.bonus(bank.savings, 100)
    # The same form can be sent again with a good file.
    replace(token=token)


def test_spr_001_reason_of_a_failure_is_not_hidden(
    bank: Bank, replace: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    def refuse(_path: Path, **_options: Any) -> None:
        raise PermissionError("read-only")

    def take_and_refuse(*args: Any) -> Path:
        path = take_snapshot(*args)
        monkeypatch.setattr(Path, "unlink", refuse)
        return path

    take_snapshot = gateway_module.take_snapshot
    monkeypatch.setattr(gateway_module, "take_snapshot", take_and_refuse)
    with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError):
        replace(_repeated_item())
    assert "snapshot of a failed import" in caplog.text


def test_spr_001_failed_snapshot(bank: Bank, replace: Any, snapshots: Path):
    snapshots.write_text("a file where the directory should be")
    before = bank_rows()
    with pytest.raises(OSError, match="exists"):
        replace()
    assert bank_rows() == before
    bank.bonus(bank.savings, 100)


def test_spr_001_latest_three_snapshots(bank: Bank, replace: Any, snapshots: Path):
    names: list[str] = []
    # The clock is set back before the last import.
    for now in (SUNDAY + 5_000, SUNDAY + 6_000, SUNDAY + 7_000, SUNDAY - WEEK):
        bank.clock.set(now)
        replace()
        (new,) = set(snapshot_files(snapshots)) - set(names)
        names.append(new)
    assert snapshot_files(snapshots) == sorted(names[1:])
    for name in names[1:]:
        assert query(snapshots / name, "PRAGMA integrity_check") == [("ok",)]


def test_spr_001_old_snapshots_that_stay_do_not_fail_the_import(
    bank: Bank, replace: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    def refuse(_directory: Path) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(gateway_module, "keep_latest", refuse)
    bank.clock.set(SUNDAY + 5)
    with caplog.at_level(logging.ERROR):
        assert replace().status is StartupStatus.PASSED
    assert load_bank() == CANDIDATE
    assert "snapshots" in caplog.text


def test_dat_017_import_waits_for_the_write_lock(bank: Bank, replace: Any, snapshots: Path):
    bank.clock.set(SUNDAY + 5)
    results: list[Any] = []

    def import_bank() -> None:
        try:
            results.append(replace().status)
        except Exception as error:
            results.append(error)
        finally:
            connection.close()

    importing = threading.Thread(target=import_bank)
    # The lock itself, not a slow write: that would also hold SQLite's lock, which the import
    # waits for in any case.
    with gateway_module._write_lock:
        importing.start()
        importing.join(0.5)
        assert (results, snapshot_files(snapshots)) == ([], [])
    importing.join(30)
    assert results == [StartupStatus.PASSED]
    assert load_bank() == CANDIDATE
