"""The serialized write path of the bank (DAT-010, DAT-017)."""

import hashlib
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Max

from domain.backup import BankData
from domain.backup_json import write_bank
from domain.clock import Clock
from domain.errors import (
    BackupOutdated,
    BackupTooLarge,
    BankFilesNotDeleted,
    BankNotActivated,
    BankNotReady,
    DeletionNotConfirmed,
    SummaryChanged,
    UnknownId,
)
from domain.gateway import Change, DueCycleSettler, Plan, WriteContext
from domain.ledger import PostedOperation
from domain.requests import FormKind
from persistence.app_state import close_cycle, close_past_cycles, withdraw_all_tokens
from persistence.bank import BankStore
from persistence.bank_data import clear_bank, load_bank, store_bank
from persistence.erasure import delete_copies, erase_deleted_rows
from persistence.ledger import LedgerStore
from persistence.models import AppState, CompletedCycle, Operation, RequestResult
from persistence.request_tokens import verify_token
from persistence.snapshots import keep_latest, take_snapshot
from persistence.startup import (
    StartupResult,
    StartupStatus,
    last_startup_result,
    run_startup_check,
    startup_check_passed,
)

logger = logging.getLogger(__name__)

# One for the process, not one per gateway. Reentrant, so that a command which wrongly calls the
# gateway fails on the nested durable transaction instead of blocking the only worker for ever.
_write_lock = threading.RLock()


@dataclass(frozen=True)
class _FixedClock:
    """Makes the token check use the time already read for the request."""

    now: int

    def now_utc_ms(self) -> int:
        return self.now


class DomainWriteGateway:
    """Implements `domain.gateway.WriteGateway`, and what concerns the bank as a whole."""

    def __init__(self, clock: Clock, settler: DueCycleSettler) -> None:
        self._clock = clock
        self._settler = settler
        self._ledger = LedgerStore()
        self._bank = BankStore()

    def execute_operation(self, kind: FormKind, token: str, plan: Plan) -> PostedOperation:
        def post(request_id: str, context: WriteContext) -> PostedOperation:
            planned = plan(context)
            posted = self._ledger.post_operation(request_id, context.now_utc_ms, planned.items)
            for ended in planned.ended_rules:
                self._bank.end_rule(ended.matching_id, ended.reason, context.now_utc_ms)
            return posted

        return self._execute(kind, token, self._ledger.find_operation, post)

    def execute_change(self, kind: FormKind, token: str, change: Change) -> dict[str, Any]:
        def perform(request_id: str, context: WriteContext) -> dict[str, Any]:
            # Not save(), which would overwrite the result of a used request ID.
            stored = RequestResult.objects.create(
                request_id=request_id,
                form_kind=kind.value,
                result=change(context),
                created_at_utc_ms=context.now_utc_ms,
            )
            # Read back, so that the first answer equals the repeated ones (JSON has no tuples).
            stored.refresh_from_db(fields=["result"])
            return stored.result

        return self._execute(kind, token, _find_result, perform)

    def settle_due_cycles(self) -> None:
        with _write_lock:
            now = self._clock.now_utc_ms()
            _require_ready()
            self._settler.settle_due(now)

    def preview[Result](self, read: Callable[[WriteContext], Result]) -> Result:
        with _write_lock:
            now = self._clock.now_utc_ms()
            _require_ready()
            self._settler.settle_due(now)
            with transaction.atomic(durable=True):
                _require_ready()
                result = read(WriteContext(now, self._ledger, self._bank))
                # Whatever `read` may have written by mistake must not stay.
                transaction.set_rollback(True)
            return result

    def settle_at_start(self) -> None:
        """Settle due cycles while the bank is not ready yet (DAT-017 point 3).

        Only for `run_startup_check`, which calls it between a passed check and `is_ready`.
        """
        with _write_lock:
            self._settler.settle_due(self._clock.now_utc_ms())

    def repeat_unfinished_check(self) -> None:
        """Run the startup check again if the last one did not finish (DAT-014 point 7).

        One that found damage is not repeated: only an import or a repair by hand helps then.
        """
        with _write_lock:
            # An import or a deletion may have run a new check during the wait for the lock.
            result = last_startup_result()
            if result is not None and result.status is StartupStatus.INCOMPLETE:
                run_startup_check(self.settle_at_start)

    def require_bank(self) -> None:
        """Raise `BankNotReady` or `BankNotActivated` if `capture_bank` would.

        For a page: it does not wait for the lock, so the answer may be outdated at once.
        """
        _require_ready()
        if not self._bank.is_activated():
            raise BankNotActivated

    def close_interest_banner(self, cycle_utc_ms: int) -> None:
        """Announce no more interest up to the cycle planned for this instant (section 7 point 3).

        Changes no data of the bank, so it needs no request token and settles nothing. Raises
        `BankNotReady`, or `UnknownId` if there is no such completed cycle.
        """
        # First without the lock, which a running check holds for a long time.
        _require_ready()
        with _write_lock, transaction.atomic(durable=True):
            _require_ready()
            if not CompletedCycle.objects.filter(scheduled_for=cycle_utc_ms).exists():
                raise UnknownId(unknown_id=str(cycle_utc_ms))
            close_cycle(cycle_utc_ms)

    def capture_bank(self) -> BankData:
        """Read the whole bank at one moment, for an export (SPR-015).

        Settles nothing: due cycles stay due, also in the export (SPR-014). Raises `BankNotReady`
        or `BankNotActivated`.
        """
        with _write_lock, transaction.atomic(durable=True):
            _require_ready()
            bank = load_bank()
        if bank is None:
            raise BankNotActivated
        return bank

    def read_unverified_bank(self) -> BankData | None:
        """Read the bank even if it is not ready, only to show what an import would replace.

        None before activation. Damaged data can raise any error.
        """
        with _write_lock, transaction.atomic(durable=True):
            return load_bank()

    def last_sequence(self) -> int:
        """The sequence number of the last operation, 0 if there is none; for the summary."""
        return Operation.objects.aggregate(last=Max("operation_sequence", default=0))["last"]

    def operation_count(self) -> int:
        """Differs from `last_sequence` if an imported history has gaps in its numbers."""
        return Operation.objects.count()

    def profile_names(self) -> list[str]:
        """The names of all children, for the summary."""
        return self._bank.profile_names()

    def replace_bank(
        self, token: str, candidate: BankData, *, seen_sequence: int, snapshot_dir: Path
    ) -> StartupResult:
        """Replace the whole bank and return the result of the startup check that follows.

        `candidate` must come from a backup file that passed every check: nothing here checks it
        again. `seen_sequence` is the `last_sequence` of the confirmed summary. The current bank
        need not be ready, consistent or even activated (DAT-014 point 4), and its due cycles are
        not settled. An exception means that it is unchanged and as ready as before: besides
        errors of the disk and the database `InvalidRequestToken`, or `SummaryChanged` with the
        current last sequence.
        """
        with _write_lock:
            now = self._clock.now_utc_ms()

            def check() -> None:
                verify_token(FormKind.IMPORT_BANK, token, _FixedClock(now))
                if (last := self.last_sequence()) != seen_sequence:
                    raise SummaryChanged(current=last)

            with transaction.atomic(durable=True):
                check()
            snapshot = take_snapshot(snapshot_dir, now)
            try:
                with transaction.atomic(durable=True):
                    check()
                    clear_bank()
                    store_bank(candidate)
                    RequestResult.objects.all().delete()
                    withdraw_all_tokens()
                    close_past_cycles()
            except BaseException:
                # Otherwise failed attempts would push out the snapshots of real imports.
                _discard(snapshot)
                raise
            result = run_startup_check(self.settle_at_start)
            try:
                keep_latest(snapshot_dir)
            except OSError:
                logger.exception("Could not delete old snapshots")
            return result

    def delete_bank(
        self,
        token: str,
        *,
        saved_backup_sha256: str | None,
        without_backup: bool,
        seen_sequence: int,
        work_dir: Path,
        snapshot_dir: Path,
    ) -> StartupResult:
        """Delete the whole bank and return the result of the startup check that follows (SPR-032).

        It needs either `saved_backup_sha256`, the checksum of the data in a backup that the parent
        has, which must equal the bank as it is now, or `without_backup` with the `last_sequence`
        of the confirmed summary. If both come, the backup counts. Accounts and sessions stay.

        Due cycles are not settled, because that would make every backup outdated. An exception
        means that the bank is unchanged and as ready as before; only after an error during or
        after the deletion of the copies some or all of these are gone.
        """
        with _write_lock:
            now = self._clock.now_utc_ms()

            def check() -> None:
                _require_ready()
                verify_token(FormKind.DELETE_BANK, token, _FixedClock(now))
                if saved_backup_sha256 is not None:
                    _require_current(saved_backup_sha256)
                elif not self._bank.is_activated():
                    raise BankNotActivated
                elif not without_backup:
                    raise DeletionNotConfirmed
                elif (last := self.last_sequence()) != seen_sequence:
                    raise SummaryChanged(current=last)

            with transaction.atomic(durable=True):
                check()
            # Before the bank: a crash must not leave copies of a bank that seems to be gone.
            try:
                delete_copies(work_dir, snapshot_dir)
            except OSError as error:
                logger.exception("Could not delete the copies of the bank, so it stays")
                raise BankFilesNotDeleted from error
            with transaction.atomic(durable=True):
                check()
                clear_bank()
                RequestResult.objects.all().delete()
                withdraw_all_tokens()
                close_past_cycles()
            erase_deleted_rows()
            return run_startup_check(self.settle_at_start)

    def _execute[Result](
        self,
        kind: FormKind,
        token: str,
        find: Callable[[str], Result | None],
        run: Callable[[str, WriteContext], Result],
    ) -> Result:
        with _write_lock:
            # Read after the wait for the lock, or a cycle that fell due meanwhile would be missed.
            now = self._clock.now_utc_ms()

            def check() -> tuple[str, Result | None]:
                _require_ready()
                request_id = verify_token(kind, token, _FixedClock(now))
                return request_id, find(request_id)

            # A repeated request gets its result even while a due cycle blocks new writes.
            with transaction.atomic(durable=True):
                request_id, original = check()
            if original is not None:
                return original

            self._settler.settle_due(now)

            try:
                with transaction.atomic(durable=True):
                    # Again: only this transaction sees the state that the command changes.
                    request_id, original = check()
                    if original is not None:
                        return original
                    return run(request_id, WriteContext(now, self._ledger, self._bank))
            except IntegrityError:
                original = find(request_id)
                if original is None:
                    raise
                return original


def _require_ready() -> None:
    # The stored flag alone may be left over from the previous run of the server.
    if not (startup_check_passed() and AppState.objects.filter(is_ready=True).exists()):
        raise BankNotReady


def _require_current(saved_backup_sha256: str) -> None:
    bank = load_bank()
    if bank is None:
        raise BankNotActivated
    try:
        data = write_bank(bank)
    except BackupTooLarge:
        # There is a backup, so the bank was smaller then.
        raise BackupOutdated from None
    if hashlib.sha256(data).hexdigest() != saved_backup_sha256:
        raise BackupOutdated


def _discard(snapshot: Path) -> None:
    try:
        snapshot.unlink()
    except OSError:
        # Must not hide why the import failed.
        logger.exception("Could not delete the snapshot of a failed import")


def _find_result(request_id: str) -> dict[str, Any] | None:
    stored = RequestResult.objects.filter(request_id=request_id).first()
    return None if stored is None else stored.result
