"""Financial operations entered by a parent."""

from collections.abc import Sequence

from domain.deposits import DepositLine, DepositPart, allocate_deposit
from domain.errors import EnvelopeOfAnotherProfile, ReferenceToAnotherEnvelope, SummaryChanged
from domain.gateway import WriteContext, WriteGateway
from domain.ledger import (
    CorrectionCategory,
    ItemType,
    PlannedItem,
    PostedOperation,
    check_operation,
)
from domain.money import require_positive_amount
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

    # The impact of the next three follows from the input alone, so there is no changed summary
    # to confirm (DAT-011). The amount is always positive; the operation gives it its sign.

    def bonus(self, token: str, envelope_id: str, amount_halers: int, note: str) -> PostedOperation:
        """Post a one-off bonus from the parent; it never triggers matching (OPR-006)."""

        def plan(_context: WriteContext) -> list[PlannedItem]:
            amount = require_positive_amount(amount_halers)
            return [PlannedItem(envelope_id, ItemType.PARENT_BONUS, amount, clean_note(note))]

        return self._gateway.execute_operation(FormKind.BONUS, token, plan)

    def withdraw(
        self, token: str, envelope_id: str, amount_halers: int, note: str
    ) -> PostedOperation:
        """Pay out money from one envelope (OPR-007)."""

        def plan(_context: WriteContext) -> list[PlannedItem]:
            amount = require_positive_amount(amount_halers)
            return [PlannedItem(envelope_id, ItemType.WITHDRAWAL, -amount, clean_note(note))]

        return self._gateway.execute_operation(FormKind.WITHDRAWAL, token, plan)

    def transfer(
        self, token: str, source_id: str, target_id: str, amount_halers: int
    ) -> PostedOperation:
        """Move money between two envelopes of one child (DAT-010); it has no note (FR3.5)."""

        def plan(_context: WriteContext) -> list[PlannedItem]:
            # A ledger item may have either sign, so only this stops a negative amount from
            # moving the money the other way.
            amount = require_positive_amount(amount_halers)
            return [
                PlannedItem(source_id, ItemType.TRANSFER, -amount),
                PlannedItem(target_id, ItemType.TRANSFER, amount),
            ]

        return self._gateway.execute_operation(FormKind.TRANSFER, token, plan)

    def correct(
        self,
        token: str,
        envelope_id: str,
        delta: int,
        category: CorrectionCategory,
        note: str,
        ref_item_id: str | None = None,
    ) -> PostedOperation:
        """Post a correction that changes the balance by `delta` halers and nothing else (OPR-009).

        `ref_item_id` only explains which posted item of the same envelope is being corrected. It
        limits neither the amount, its sign nor the category (OPR-008).
        """

        def plan(context: WriteContext) -> list[PlannedItem]:
            if (
                ref_item_id is not None
                and context.ledger.item_envelope_id(ref_item_id) != envelope_id
            ):
                raise ReferenceToAnotherEnvelope(item_id=ref_item_id)
            item = PlannedItem(
                envelope_id,
                ItemType.CORRECTION,
                delta,
                clean_note(note),
                correction_category=category,
                correction_ref_item_id=ref_item_id,
            )
            # The store checks this again. Here, so that a plan is always admissible.
            check_operation(context.ledger, [item])
            return [item]

        return self._gateway.execute_operation(FormKind.CORRECTION, token, plan)
