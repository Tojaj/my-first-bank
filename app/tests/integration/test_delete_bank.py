"""Deleting the whole bank (issue #134)."""

import hashlib
import logging
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from django.db import connection

from domain.backup_json import write_bank
from domain.clock import FakeClock
from domain.errors import (
    BackupOutdated,
    BankFilesNotDeleted,
    BankNotActivated,
    BankNotReady,
    DeletionNotConfirmed,
    InvalidRequestToken,
    SummaryChanged,
)
from domain.requests import FormKind
from persistence import erasure, startup
from persistence import gateway as gateway_module
from persistence.bank_data import load_bank
from persistence.gateway import DomainWriteGateway
from persistence.models import AppState, Item, RequestResult
from persistence.snapshots import take_snapshot, take_update_copy
from persistence.startup import StartupStatus
from tests.integration.test_bank_data import bank_rows, fill, fixture
from tests.integration.test_settlement import SUNDAY, WEEK, Bank

# transaction=True: VACUUM cannot run inside the transaction of a test case.
pytestmark = pytest.mark.django_db(transaction=True)

CHILD = "Žofinka Mazaná"
NOTE = "Tajná poznámka"


@pytest.fixture
def data(tmp_path: Path) -> Path:
    """The directory with the working files and snapshots."""
    return tmp_path


@pytest.fixture
def gateway(activated_gateway: Any) -> DomainWriteGateway:
    return activated_gateway


@pytest.fixture
def bank(gateway: DomainWriteGateway, activated_bank: FakeClock) -> Bank:
    bank = fill(gateway, activated_bank)
    child = bank.create_profile(CHILD)
    bank.ledger.bonus(bank.token(FormKind.BONUS), child.default_envelope_id, 100, NOTE)
    return bank


@pytest.fixture
def delete(
    gateway: DomainWriteGateway, bank: Bank, data: Path
) -> Callable[..., startup.StartupResult]:
    def run(**changed: Any) -> startup.StartupResult:
        arguments = {
            "token": bank.token(FormKind.DELETE_BANK),
            "saved_backup_sha256": None,
            "without_backup": True,
            "seen_sequence": gateway.last_sequence(),
            "work_dir": data / "mfb-work",
            "snapshot_dir": data / "snapshots",
        } | changed
        return gateway.delete_bank(arguments.pop("token"), **arguments)

    return run


def backup_sha256() -> str:
    bank = load_bank()
    assert bank is not None
    return hashlib.sha256(write_bank(bank)).hexdigest()


def database_file() -> Path:
    return Path(connection.settings_dict["NAME"])


def database_content() -> bytes:
    path = database_file()
    files = [path, path.with_name(f"{path.name}-wal")]
    return b"".join(file.read_bytes() for file in files if file.exists())


def leave_copies(data: Path) -> None:
    """One file of every kind that the app or the README leaves beside the database."""
    (data / "mfb-work" / "upload").mkdir(parents=True)
    for name in ("export-1.zip", "export-2.tmp", "upload/data.json"):
        (data / "mfb-work" / name).write_text(CHILD)
    take_snapshot(data / "snapshots", 1_798_039_550_123)
    (data / "snapshots" / "before-import.tmp").write_text(CHILD)
    take_update_copy(data / "snapshots", "0005_token_key_length", 1_798_039_550_123)
    (data / "snapshots" / "before-update.tmp").write_text(CHILD)
    (data / "before-undo").mkdir()
    for ending in ("", "-wal", "-shm"):
        (data / "before-undo" / f"{database_file().name}{ending}").write_text(CHILD)


def files(data: Path) -> set[str]:
    return {str(path.relative_to(data)) for path in data.rglob("*") if path.is_file()}


def assert_kept(before: Any, key: str) -> None:
    assert bank_rows() == before
    state = AppState.objects.get()
    assert (state.is_ready, state.token_key) == (True, key)


def token_key() -> str:
    return AppState.objects.get().token_key


def test_spr_032_after_a_saved_export(delete: Any):
    key = token_key()
    result = delete(saved_backup_sha256=backup_sha256(), without_backup=False, seen_sequence=0)
    assert result.status is StartupStatus.PASSED
    assert not any(bank_rows().values())
    assert not RequestResult.objects.exists()
    assert token_key() != key
    assert AppState.objects.get().is_ready


def test_spr_032_deletion_clears_the_marker(delete: Any):
    AppState.objects.update(closed_cycle_utc_ms=SUNDAY + WEEK)
    delete()
    assert AppState.objects.get().closed_cycle_utc_ms is None


def test_spr_032_with_the_refusal(delete: Any, gateway: DomainWriteGateway):
    assert delete().status is StartupStatus.PASSED
    assert load_bank() is None
    with pytest.raises(BankNotActivated):
        gateway.capture_bank()


def test_spr_032_needs_one_of_them(delete: Any, data: Path):
    leave_copies(data)
    before, key, kept = bank_rows(), token_key(), files(data)
    with pytest.raises(DeletionNotConfirmed):
        delete(without_backup=False)
    assert_kept(before, key)
    assert files(data) == kept


def _deposit(bank: Bank) -> None:
    bank.bonus(bank.savings, 1)


def _rename(bank: Bank) -> None:
    bank.profiles.rename_profile(
        bank.token(FormKind.RENAME_PROFILE), bank.eva.profile_id, seen_name="Eva", name="Evička"
    )


def _interest(bank: Bank) -> None:
    bank.settle(bank.clock.now_utc_ms() + WEEK)


@pytest.mark.parametrize("change", [_deposit, _rename, _interest])
@pytest.mark.parametrize("refused", [False, True])
def test_spr_032_outdated_backup(
    bank: Bank, delete: Any, data: Path, change: Callable[[Bank], None], refused: bool
):
    saved = backup_sha256()
    change(bank)
    leave_copies(data)
    before, key, kept = bank_rows(), token_key(), files(data)
    # The backup counts even if the refusal comes with it.
    with pytest.raises(BackupOutdated):
        delete(saved_backup_sha256=saved, without_backup=refused)
    assert_kept(before, key)
    assert files(data) == kept


def test_spr_032_bank_that_outgrew_a_backup(
    delete: Any, bank: Bank, monkeypatch: pytest.MonkeyPatch
):
    saved = backup_sha256()
    monkeypatch.setattr("domain.backup_json.MAX_DATA_BYTES", 10)
    with pytest.raises(BackupOutdated):
        delete(saved_backup_sha256=saved)


def test_spr_032_due_interest_is_not_settled(delete: Any, bank: Bank):
    saved = backup_sha256()
    bank.clock.advance(3 * WEEK)
    assert delete(saved_backup_sha256=saved).status is StartupStatus.PASSED


def test_spr_032_changed_bank_without_backup(
    delete: Any, bank: Bank, gateway: DomainWriteGateway, data: Path
):
    seen = gateway.last_sequence()
    bank.bonus(bank.savings, 1)
    leave_copies(data)
    before, key, kept = bank_rows(), token_key(), files(data)
    with pytest.raises(SummaryChanged) as changed:
        delete(seen_sequence=seen)
    assert changed.value.current == seen + 1
    assert_kept(before, key)
    assert files(data) == kept


def test_spr_032_deletes_copies_from_updates(delete: Any, data: Path):
    leave_copies(data)
    assert "snapshots/before-update-from-0005_token_key_length.sqlite3" in files(data)
    delete()
    assert files(data) == set()


def test_spr_032_nothing_is_left(delete: Any, data: Path):
    leave_copies(data)
    assert CHILD.encode() in database_content()
    assert NOTE.encode() in database_content()
    delete()
    assert files(data) == set()
    assert not (data / "before-undo").exists()
    assert CHILD.encode() not in database_content()
    assert NOTE.encode() not in database_content()


def test_spr_032_files_of_others_stay(delete: Any, data: Path):
    leave_copies(data)
    others = {
        "holiday.jpg",
        "snapshots/before-import-mine.sqlite3",
        "snapshots/before-update-from-mine.sqlite3",
        "before-undo/notes.txt",
    }
    for name in others:
        (data / name).write_text("mine")
    delete()
    assert files(data) == others


def test_spr_032_link_in_the_work_dir_is_not_followed(delete: Any, data: Path):
    (data / "other").mkdir()
    (data / "other" / "holiday.jpg").write_text("mine")
    (data / "mfb-work").mkdir()
    (data / "mfb-work" / "link").symlink_to(data / "other", target_is_directory=True)
    delete()
    assert files(data) == {"other/holiday.jpg"}


def _refuse_unlink(monkeypatch: pytest.MonkeyPatch, start: str) -> None:
    unlink = Path.unlink

    def refuse(path: Path, missing_ok: bool = False) -> None:
        if path.name.startswith(start):
            raise PermissionError("read-only")
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", refuse)


@pytest.mark.parametrize("start", ["before-import-", "before-update-", "export-", "test_"])
def test_spr_032_snapshot_cannot_be_deleted(
    delete: Any,
    bank: Bank,
    data: Path,
    start: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    leave_copies(data)
    before, key = bank_rows(), token_key()
    token = bank.token(FormKind.DELETE_BANK)
    with monkeypatch.context() as patch:
        # `test_` begins the name of the database in the tests.
        _refuse_unlink(patch, start)
        with pytest.raises(BankFilesNotDeleted):
            delete(token=token)
    assert_kept(before, key)
    assert "read-only" in caplog.text
    bank.bonus(bank.savings, 1)
    # The same form works once the files can be deleted.
    delete(token=token)
    assert files(data) == set()


def test_spr_032_checks_again_after_deleting_files(
    delete: Any, bank: Bank, monkeypatch: pytest.MonkeyPatch
):
    delete_copies = gateway_module.delete_copies

    def delete_and_change(*args: Any) -> None:
        delete_copies(*args)
        bank.bonus(bank.savings, 1)

    monkeypatch.setattr(gateway_module, "delete_copies", delete_and_change)
    with pytest.raises(SummaryChanged):
        delete()
    assert load_bank() is not None


def test_spr_032_failure_in_the_database_keeps_the_bank(
    delete: Any, monkeypatch: pytest.MonkeyPatch
):
    before, key = bank_rows(), token_key()

    def fail() -> None:
        raise RuntimeError

    monkeypatch.setattr(gateway_module, "withdraw_all_tokens", fail)
    with pytest.raises(RuntimeError):
        delete()
    assert_kept(before, key)


def test_spr_032_waits_for_a_page_that_reads(
    delete: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.setattr(erasure, "_WAIT_MS", 10)
    with closing(sqlite3.connect(database_file(), isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM profiles").fetchall()
        with caplog.at_level(logging.ERROR):
            # The bank is gone all the same.
            assert delete().status is StartupStatus.PASSED
        assert "may still hold" in caplog.text
        assert load_bank() is None
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA busy_timeout")
            assert cursor.fetchone() == (120_000,)


def test_spr_032_tries_the_cleaning_again(delete: Any, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(erasure, "_WAIT_MS", 10)
    reader = sqlite3.connect(database_file(), isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT * FROM profiles").fetchall()
    clean = erasure._clean
    calls: list[int] = []

    def clean_and_end_reading() -> None:
        calls.append(1)
        try:
            clean()
        finally:
            reader.close()

    monkeypatch.setattr(erasure, "_clean", clean_and_end_reading)
    delete()
    assert len(calls) == 2
    assert CHILD.encode() not in database_content()


def test_spr_032_old_forms_are_refused(
    delete: Any, bank: Bank, gateway: DomainWriteGateway, data: Path
):
    deposit, second = bank.token(FormKind.BONUS), bank.token(FormKind.DELETE_BANK)
    first = bank.token(FormKind.DELETE_BANK)
    delete(token=first)
    with pytest.raises(InvalidRequestToken):
        bank.ledger.bonus(deposit, bank.savings, 100, "")
    candidate = fixture("valid-active-full")
    gateway.replace_bank(
        bank.token(FormKind.IMPORT_BANK),
        candidate,
        seen_sequence=0,
        snapshot_dir=data / "snapshots",
    )
    before, kept = bank_rows(), files(data)
    for token in (first, second):
        with pytest.raises(InvalidRequestToken):
            delete(token=token)
    assert (bank_rows(), files(data)) == (before, kept)


def test_tim_018_token_of_another_form_does_not_delete(delete: Any, bank: Bank):
    with pytest.raises(InvalidRequestToken):
        delete(token=bank.token(FormKind.IMPORT_BANK))
    assert load_bank() is not None


def test_spr_032_nothing_to_delete(delete: Any, bank: Bank):
    delete()
    with pytest.raises(BankNotActivated):
        delete()


def test_dat_014_inconsistent_bank_is_not_deleted(delete: Any, data: Path):
    leave_copies(data)
    half = Item.objects.filter(type="TRANSFER", balance_delta_halers__gt=0).get()
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM items WHERE item_id = %s", [half.item_id])
    assert startup.run_startup_check().status is StartupStatus.INCONSISTENT
    before, kept = bank_rows(), files(data)
    with pytest.raises(BankNotReady):
        delete()
    assert (bank_rows(), files(data)) == (before, kept)


def test_dat_017_deletion_waits_for_the_write_lock(delete: Any, data: Path):
    leave_copies(data)
    kept = files(data)
    results: list[Any] = []

    def delete_bank() -> None:
        try:
            results.append(delete().status)
        except Exception as error:
            results.append(error)
        finally:
            connection.close()

    deleting = threading.Thread(target=delete_bank)
    # The lock itself, not a slow write, which would also hold SQLite's lock.
    with gateway_module._write_lock:
        deleting.start()
        deleting.join(0.5)
        assert (results, files(data)) == ([], kept)
    deleting.join(30)
    assert results == [StartupStatus.PASSED]
    assert load_bank() is None
