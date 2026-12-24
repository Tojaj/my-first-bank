"""The only way to change the bank, as the domain services see it (DAT-017)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from domain.bank_store import BankStore
from domain.ledger import LedgerView, PlannedItem, PostedOperation
from domain.matching import TerminationReason
from domain.requests import FormKind


@dataclass(frozen=True)
class WriteContext:
    """What a command may use; valid only during the call, inside its transaction."""

    # The one time of the whole request; a command must not read the clock again.
    now_utc_ms: int
    ledger: LedgerView
    bank: BankStore


@dataclass(frozen=True)
class EndedRule:
    """An open matching rule that an operation ends for good (OPR-019)."""

    matching_id: str
    reason: TerminationReason


@dataclass(frozen=True)
class PlannedOperation:
    """What the gateway stores in one transaction: the items and the rules that end with them."""

    items: Sequence[PlannedItem]
    ended_rules: Sequence[EndedRule] = ()


# Must not write anything itself.
type Plan = Callable[[WriteContext], PlannedOperation]
# Performs a change that posts no items and returns a small JSON object describing its result.
type Change = Callable[[WriteContext], dict[str, Any]]


class WriteGateway(Protocol):
    """Runs one write at a time, each in one transaction, and each request at most once.

    A repeated token returns the stored result; the plan or change is then not called. Any
    exception means that nothing of this request was stored and its token can be used again.
    Raises `BankNotReady`, `InvalidRequestToken`, whatever the settlement raises
    (`LedgerInconsistent`) and whatever the command raises.
    """

    def execute_operation(self, kind: FormKind, token: str, plan: Plan) -> PostedOperation: ...

    def execute_change(self, kind: FormKind, token: str, change: Change) -> dict[str, Any]: ...

    def settle_due_cycles(self) -> None:
        """Settle every due cycle without any other write (TIM-002).

        Raises `BankNotReady` and whatever the settlement raises; cycles already settled stay.
        """
        ...

    def preview[Result](self, read: Callable[[WriteContext], Result]) -> Result:
        """Settle every due cycle, then return what `read` finds; nothing else is stored.

        For the summary of a change, which so uses the rules, the time and the balances of a write
        (DAT-011). Raises `BankNotReady`, whatever the settlement raises and whatever `read` raises.
        """
        ...


class DueCycleSettler(Protocol):
    """Settles due interest cycles (TIM-002)."""

    def settle_due(self, now_utc_ms: int) -> None:
        """Settle every cycle scheduled at or before `now_utc_ms`, or raise.

        The gateway calls this while it holds its lock but outside a transaction, because each
        cycle is stored on its own and stays settled if the write that follows is refused.
        """
        ...
