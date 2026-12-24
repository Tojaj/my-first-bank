"""The server tick: pays due interest without anyone opening the app (TIM-021)."""

import logging
import threading
import time
from collections.abc import Callable

from django.db import connection

from domain.errors import BankNotReady, LedgerInconsistent
from domain.gateway import WriteGateway

logger = logging.getLogger(__name__)


class Tick:
    """Settles due cycles again and again in a background thread of the server process."""

    def __init__(
        self,
        gateway: WriteGateway,
        interval_seconds: float = 60,
        *,
        repeat_check: Callable[[], None] | None = None,
    ) -> None:
        self._gateway = gateway
        # Repeats a startup check that did not finish, so that nobody has to restart the server.
        self._repeat_check = repeat_check
        self._interval_seconds = interval_seconds
        # The blocked state already logged, or None after a run that was not blocked.
        self._logged_block: str | None = None

    def start(self) -> threading.Thread:
        """Start the thread; it ends with the process, at the latest in the middle of a cycle."""
        thread = threading.Thread(target=self._run, name="tick", daemon=True)
        thread.start()
        return thread

    def _run(self) -> None:
        while True:
            # First, because the server has just settled the due cycles at its start.
            time.sleep(self._interval_seconds)
            self.run_once()

    def run_once(self) -> None:
        """Settle what is due. An error is logged, never raised; the next run tries again."""
        try:
            try:
                if self._repeat_check is not None:
                    self._repeat_check()
                self._gateway.settle_due_cycles()
            finally:
                # Django closes connections only at the end of a web request.
                connection.close()
        except (BankNotReady, LedgerInconsistent) as error:
            # Lasts until someone resolves it, so it is logged once, not every minute.
            if self._logged_block != repr(error):
                self._logged_block = repr(error)
                self._log_block(error)
        except Exception:
            self._logged_block = None
            logger.exception("The tick failed; the next one tries again")
        else:
            self._logged_block = None

    def _log_block(self, error: Exception) -> None:
        if isinstance(error, BankNotReady):
            logger.warning("The tick settles nothing: the bank is not ready for writes")
        else:
            logger.error("The tick settles nothing: the ledger is inconsistent", exc_info=error)
