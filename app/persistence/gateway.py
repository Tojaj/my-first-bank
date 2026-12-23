"""The serialized write path of the bank (DAT-010, DAT-017)."""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.db import IntegrityError, transaction

from domain.clock import Clock
from domain.errors import BankNotReady
from domain.gateway import Change, DueCycleSettler, Plan, WriteContext
from domain.ledger import PostedOperation
from domain.requests import FormKind
from persistence.bank import BankStore
from persistence.ledger import LedgerStore
from persistence.models import AppState, RequestResult
from persistence.request_tokens import verify_token
from persistence.startup import startup_check_passed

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
    """Implements `domain.gateway.WriteGateway`."""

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

    def settle_at_start(self) -> None:
        """Settle due cycles while the bank is not ready yet (DAT-017 point 3).

        Only for `run_startup_check`, which calls it between a passed check and `is_ready`.
        """
        with _write_lock:
            self._settler.settle_due(self._clock.now_utc_ms())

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


def _find_result(request_id: str) -> dict[str, Any] | None:
    stored = RequestResult.objects.filter(request_id=request_id).first()
    return None if stored is None else stored.result
