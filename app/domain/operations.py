"""Financial operations entered by a parent."""

from collections.abc import Sequence

from domain.deposits import DepositLine, DepositPart, allocate_deposit
from domain.errors import EnvelopeOfAnotherProfile, SummaryChanged
from domain.gateway import WriteContext, WriteGateway
from domain.ledger import ItemType, PlannedItem, PostedOperation, check_operation
from domain.requests import FormKind
from domain.text import clean_note


class LedgerService:
    """Posts the operations of a parent to the ledger.

    Raises a `DomainError` if an operation is refused; nothing is then posted. All checks run
    inside the plan, so a repeated request returns its first result whatever its input is now
    (TIM-018).
    """

    def __init__(self, gateway: WriteGateway) -> None:
        self._gateway = gateway

    def deposit(
        self,
        token: str,
        profile_id: str,
        total_halers: int,
        parts: Sequence[DepositPart],
        note: str,
        confirmed: Sequence[DepositLine],
    ) -> PostedOperation:
        """Post the child's own deposit, split among its envelopes.

        `confirmed` is the allocation that the parent saw. Raises `SummaryChanged` with the
        current one if it differs (DAT-011).
        """

        def plan(context: WriteContext) -> list[PlannedItem]:
            # By its role: a parent may have renamed it (OPR-022).
            default = context.ledger.default_envelope(profile_id)
            lines = allocate_deposit(total_halers, parts, default.id)
            for line in lines:
                if context.ledger.envelope(line.envelope_id).profile_id != profile_id:
                    raise EnvelopeOfAnotherProfile(envelope_id=line.envelope_id)
            cleaned_note = clean_note(note)
            items = [
                PlannedItem(
                    line.envelope_id, ItemType.CHILD_DEPOSIT, line.amount_halers, cleaned_note
                )
                for line in lines
            ]
            # The store checks this again. Here, so that the parent is not asked to confirm a new
            # summary of a deposit that would then be refused.
            check_operation(context.ledger, items)
            if tuple(confirmed) != lines:
                raise SummaryChanged(current=lines)
            return items

        return self._gateway.execute_operation(FormKind.DEPOSIT, token, plan)
