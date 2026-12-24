"""Financial operations entered by a parent."""

from collections.abc import Sequence
from dataclasses import dataclass

from domain.deposits import (
    DepositLine,
    DepositPart,
    MatchedLine,
    allocate_deposit,
    match_deposit,
)
from domain.errors import (
    EnvelopeOfAnotherProfile,
    MoneyLimitExceeded,
    ReferenceToAnotherEnvelope,
    SummaryChanged,
)
from domain.gateway import EndedRule, Plan, PlannedOperation, WriteContext, WriteGateway
from domain.ledger import (
    CorrectionCategory,
    ItemType,
    PlannedItem,
    PostedOperation,
    check_operation,
)
from domain.matching import MatchingOutcome, MatchingRule
from domain.money import MAX_MONEY_HALERS, require_positive_amount
from domain.requests import FormKind
from domain.text import clean_note


@dataclass(frozen=True)
class DepositPreviewLine:
    """What a deposit would do with one envelope if it were posted now."""

    line: DepositLine
    # The current rule of the envelope and what it does; None: the envelope never had one.
    rule: MatchingRule | None
    outcome: MatchingOutcome | None
    old_balance_halers: int
    # With the bonus.
    new_balance_halers: int


@dataclass(frozen=True)
class BalanceChange:
    """What an operation would do with one envelope if it were posted now."""

    envelope_id: str
    old_halers: int
    new_halers: int


@dataclass(frozen=True)
class _MatchedDeposit:
    """An admissible deposit with everything that its summary says."""

    lines: tuple[MatchedLine, ...]
    rules: dict[str, MatchingRule | None]
    planned: PlannedOperation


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

        `confirmed` is the allocation with the bonuses that the parent saw. Raises
        `SummaryChanged` with the current one if it differs (DAT-011).
        """

        def plan(context: WriteContext) -> PlannedOperation:
            deposit = _match_deposit(context, profile_id, total_halers, parts, note)
            current = tuple(line.line for line in deposit.lines)
            # Without the reasons: one that changes no money needs no new confirmation.
            if tuple(confirmed) != current:
                raise SummaryChanged(current=current)
            return deposit.planned

        return self._gateway.execute_operation(FormKind.DEPOSIT, token, plan)

    def preview_deposit(
        self, profile_id: str, total_halers: int, parts: Sequence[DepositPart], note: str
    ) -> tuple[DepositPreviewLine, ...]:
        """What `deposit` would do now, for its summary; refuses the same input (DAT-011)."""

        def read(context: WriteContext) -> tuple[DepositPreviewLine, ...]:
            deposit = _match_deposit(context, profile_id, total_halers, parts, note)

            def preview(matched: MatchedLine) -> DepositPreviewLine:
                line = matched.line
                balance = context.ledger.envelope(line.envelope_id).balance_halers
                return DepositPreviewLine(
                    line=line,
                    rule=deposit.rules[line.envelope_id],
                    outcome=matched.outcome,
                    old_balance_halers=balance,
                    new_balance_halers=balance + line.amount_halers + line.bonus_halers,
                )

            return tuple(preview(matched) for matched in deposit.lines)

        return self._gateway.preview(read)

    # The impact of the next four follows from the input alone, so there is no changed summary to
    # confirm (DAT-011). Each has a preview for its summary, which refuses the same input.

    def bonus(self, token: str, envelope_id: str, amount_halers: int, note: str) -> PostedOperation:
        """Post a one-off bonus from the parent; it never triggers matching (OPR-006)."""
        plan = _plan_bonus(envelope_id, amount_halers, note)
        return self._gateway.execute_operation(FormKind.BONUS, token, plan)

    def preview_bonus(self, envelope_id: str, amount_halers: int, note: str) -> BalanceChange:
        [change] = self._preview(_plan_bonus(envelope_id, amount_halers, note))
        return change

    def withdraw(
        self, token: str, envelope_id: str, amount_halers: int, note: str
    ) -> PostedOperation:
        """Pay out money from one envelope (OPR-007)."""
        plan = _plan_withdrawal(envelope_id, amount_halers, note)
        return self._gateway.execute_operation(FormKind.WITHDRAWAL, token, plan)

    def preview_withdrawal(self, envelope_id: str, amount_halers: int, note: str) -> BalanceChange:
        [change] = self._preview(_plan_withdrawal(envelope_id, amount_halers, note))
        return change

    def transfer(
        self, token: str, source_id: str, target_id: str, amount_halers: int
    ) -> PostedOperation:
        """Move money between two envelopes of one child (DAT-010); it has no note (FR3.5)."""
        plan = _plan_transfer(source_id, target_id, amount_halers)
        return self._gateway.execute_operation(FormKind.TRANSFER, token, plan)

    def preview_transfer(
        self, source_id: str, target_id: str, amount_halers: int
    ) -> tuple[BalanceChange, BalanceChange]:
        """The changes of the source and of the target."""
        source, target = self._preview(_plan_transfer(source_id, target_id, amount_halers))
        return source, target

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
        plan = _plan_correction(envelope_id, delta, category, note, ref_item_id)
        return self._gateway.execute_operation(FormKind.CORRECTION, token, plan)

    def preview_correction(
        self,
        envelope_id: str,
        delta: int,
        category: CorrectionCategory,
        note: str,
        ref_item_id: str | None = None,
    ) -> BalanceChange:
        plan = _plan_correction(envelope_id, delta, category, note, ref_item_id)
        [change] = self._preview(plan)
        return change

    def _preview(self, plan: Plan) -> tuple[BalanceChange, ...]:
        """What each item of the plan would do now. Only for one item for each envelope."""

        def read(context: WriteContext) -> tuple[BalanceChange, ...]:
            items = plan(context).items
            # The store checks this when it posts them.
            check_operation(context.ledger, items)
            balances = [context.ledger.envelope(item.envelope_id).balance_halers for item in items]
            return tuple(
                BalanceChange(item.envelope_id, old, old + item.delta_halers)
                for item, old in zip(items, balances, strict=True)
            )

        return self._gateway.preview(read)


# The amount of the next three is always positive; the operation gives it its sign.


def _plan_bonus(envelope_id: str, amount_halers: int, note: str) -> Plan:
    def plan(_context: WriteContext) -> PlannedOperation:
        amount = require_positive_amount(amount_halers)
        return PlannedOperation(
            [PlannedItem(envelope_id, ItemType.PARENT_BONUS, amount, clean_note(note))]
        )

    return plan


def _plan_withdrawal(envelope_id: str, amount_halers: int, note: str) -> Plan:
    def plan(_context: WriteContext) -> PlannedOperation:
        amount = require_positive_amount(amount_halers)
        return PlannedOperation(
            [PlannedItem(envelope_id, ItemType.WITHDRAWAL, -amount, clean_note(note))]
        )

    return plan


def _plan_transfer(source_id: str, target_id: str, amount_halers: int) -> Plan:
    def plan(_context: WriteContext) -> PlannedOperation:
        # A ledger item may have either sign, so only this stops a negative amount from moving
        # the money the other way.
        amount = require_positive_amount(amount_halers)
        return PlannedOperation(
            [
                PlannedItem(source_id, ItemType.TRANSFER, -amount),
                PlannedItem(target_id, ItemType.TRANSFER, amount),
            ]
        )

    return plan


def _plan_correction(
    envelope_id: str,
    delta: int,
    category: CorrectionCategory,
    note: str,
    ref_item_id: str | None,
) -> Plan:
    def plan(context: WriteContext) -> PlannedOperation:
        if ref_item_id is not None and context.ledger.item_envelope_id(ref_item_id) != envelope_id:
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
        return PlannedOperation([item])

    return plan


def _match_deposit(
    context: WriteContext,
    profile_id: str,
    total_halers: int,
    parts: Sequence[DepositPart],
    note: str,
) -> _MatchedDeposit:
    """Split and match the deposit, or raise a `DomainError` if it may not be posted now."""
    # By its role: a parent may have renamed it (OPR-022).
    default = context.ledger.default_envelope(profile_id)
    lines = allocate_deposit(total_halers, parts, default.id)
    for line in lines:
        if context.ledger.envelope(line.envelope_id).profile_id != profile_id:
            raise EnvelopeOfAnotherProfile(envelope_id=line.envelope_id)
    rules = {line.envelope_id: context.bank.current_rule(line.envelope_id) for line in lines}
    matched = match_deposit(lines, rules, context.now_utc_ms)
    planned = _plan_deposit(matched, clean_note(note))
    # The store checks this again. Here, so that the parent is not asked to confirm a summary of a
    # deposit that would then be refused.
    check_operation(context.ledger, planned.items)
    return _MatchedDeposit(matched, rules, planned)


def _plan_deposit(matched: Sequence[MatchedLine], note: str) -> PlannedOperation:
    """Each deposit directly followed by its bonus, and the rules that end with them (OPR-017)."""
    items: list[PlannedItem] = []
    ended_rules: list[EndedRule] = []
    for line, outcome in ((each.line, each.outcome) for each in matched):
        items.append(
            PlannedItem(
                line.envelope_id,
                ItemType.CHILD_DEPOSIT,
                line.amount_halers,
                note,
                matching_id=outcome and outcome.matching_id,
                matching_reason=outcome and outcome.reason,
            )
        )
        if outcome is None:
            continue
        if outcome.bonus_halers > MAX_MONEY_HALERS:
            # Before the check of single amounts, which would blame an input of the parent.
            raise MoneyLimitExceeded(envelope_id=line.envelope_id)
        if outcome.bonus_halers:
            bonus = PlannedItem(
                line.envelope_id,
                ItemType.MATCHING,
                outcome.bonus_halers,
                matching_id=outcome.matching_id,
                source_position=len(items),
            )
            items.append(bonus)
        if outcome.ends_as is not None:
            ended_rules.append(EndedRule(outcome.matching_id, outcome.ends_as))
    return PlannedOperation(items, ended_rules)
