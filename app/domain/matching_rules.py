"""Creating, editing and ending matching rules (OPR-018 to OPR-021)."""

from datetime import date
from typing import Any

from domain.bank import require_active_envelope
from domain.errors import (
    BankNotActivated,
    BudgetBelowDrawdown,
    EndNotInFuture,
    MatchingAlreadyActive,
    MatchingEnded,
    SummaryChanged,
)
from domain.gateway import WriteContext, WriteGateway
from domain.matching import (
    MatchingRule,
    MatchingTerms,
    TerminationReason,
    check_terms,
    has_expired,
)
from domain.requests import FormKind
from domain.schedule import end_of_day


class MatchingService:
    """Changes to matching rules. None of them posts a ledger item.

    Raises a `DomainError` if a change is refused; nothing is then stored. All checks run inside
    the change, so a repeated request returns its first result whatever its input is now
    (TIM-018).
    """

    def __init__(self, gateway: WriteGateway) -> None:
        self._gateway = gateway

    def create(self, token: str, envelope_id: str, terms: MatchingTerms) -> str:
        """Give the envelope a new rule and return its ID.

        An active rule is never replaced (OPR-021). One that has expired without a record of it
        is recorded as expired first, so the parent need not end it.
        """

        def change(context: WriteContext) -> dict[str, Any]:
            require_active_envelope(context, envelope_id)
            current = context.bank.current_rule(envelope_id)
            if current is not None and _end_reason(current, context.now_utc_ms) is None:
                raise MatchingAlreadyActive(matching_id=current.id)
            check_terms(terms)
            expires_at = _new_end(context, terms.expires_date)
            if current is not None and current.termination_reason is None:
                context.bank.end_rule(current.id, TerminationReason.EXPIRED, context.now_utc_ms)
            matching_id = context.bank.add_rule(envelope_id, terms, expires_at, context.now_utc_ms)
            return {"matching_id": matching_id}

        result = self._gateway.execute_change(FormKind.CREATE_MATCHING, token, change)
        return result["matching_id"]

    def edit(
        self,
        token: str,
        matching_id: str,
        seen_terms: MatchingTerms,
        seen_drawn_halers: int,
        terms: MatchingTerms,
    ) -> None:
        """Replace the terms of an active rule; its identity and drawdown stay (OPR-018).

        `SummaryChanged` carries the current `MatchingRule` if its terms or drawdown are not
        those that the parent saw. A budget equal to the drawdown ends the rule as exhausted.
        """

        def change(context: WriteContext) -> dict[str, Any]:
            rule = _require_active_rule(context, matching_id)
            if (seen_terms, seen_drawn_halers) != (rule.terms, rule.drawn_halers):
                raise SummaryChanged(current=rule)
            check_terms(terms)
            # The stored instant is authoritative, also after a change of the zone (OPR-013).
            expires_at = rule.expires_at_utc_ms
            if terms.expires_date != rule.terms.expires_date:
                expires_at = _new_end(context, terms.expires_date)
            if terms.budget_halers is not None and terms.budget_halers < rule.drawn_halers:
                raise BudgetBelowDrawdown(drawn_halers=rule.drawn_halers)
            context.bank.update_rule(matching_id, terms, expires_at)
            if terms.budget_halers == rule.drawn_halers:
                context.bank.end_rule(matching_id, TerminationReason.EXHAUSTED, context.now_utc_ms)
            return {}

        self._gateway.execute_change(FormKind.EDIT_MATCHING, token, change)

    def end(self, token: str, matching_id: str) -> None:
        """End a rule for good; one that has expired meanwhile ends as expired (OPR-019)."""

        def change(context: WriteContext) -> dict[str, Any]:
            rule = context.bank.matching_rule(matching_id)
            require_active_envelope(context, rule.envelope_id)
            if rule.termination_reason is not None:
                raise MatchingEnded(matching_id=matching_id, reason=rule.termination_reason)
            reason = _end_reason(rule, context.now_utc_ms) or TerminationReason.DISABLED_BY_PARENT
            context.bank.end_rule(matching_id, reason, context.now_utc_ms)
            return {}

        self._gateway.execute_change(FormKind.END_MATCHING, token, change)


def _require_active_rule(context: WriteContext, matching_id: str) -> MatchingRule:
    rule = context.bank.matching_rule(matching_id)
    require_active_envelope(context, rule.envelope_id)
    reason = _end_reason(rule, context.now_utc_ms)
    if reason is not None:
        raise MatchingEnded(matching_id=matching_id, reason=reason)
    return rule


def _end_reason(rule: MatchingRule, now_utc_ms: int) -> TerminationReason | None:
    """Why the rule no longer holds, also if its expiry is not recorded yet; None if it does."""
    if rule.termination_reason is None and has_expired(rule.expires_at_utc_ms, now_utc_ms):
        return TerminationReason.EXPIRED
    return rule.termination_reason


def _new_end(context: WriteContext, expires_date: date | None) -> int | None:
    """The end of that day in the zone of the bank; it must be later than now (OPR-020)."""
    configuration = context.bank.configuration()
    if configuration is None:
        raise BankNotActivated
    if expires_date is None:
        return None
    expires_at = end_of_day(expires_date, configuration.schedule.zone_id)
    if has_expired(expires_at, context.now_utc_ms):
        raise EndNotInFuture(expires_at_utc_ms=expires_at)
    return expires_at
