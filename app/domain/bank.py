"""Creating, editing and archiving profiles and envelopes (OPR-022 to OPR-027)."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from domain.bank_store import EnvelopeSettings, ProfileState
from domain.configuration import check_rate_change, require_configuration
from domain.errors import (
    BalanceNotZero,
    BankNotActivated,
    DefaultEnvelopeProtected,
    EnvelopeArchived,
    NotArchived,
    ProfileArchived,
    SummaryChanged,
)
from domain.gateway import WriteContext, WriteGateway
from domain.ledger import EnvelopeState
from domain.matching import TerminationReason, has_expired
from domain.money import require_positive_amount
from domain.requests import FormKind
from domain.text import clean_name, clean_note

# Only the initial name: a parent may change it, so never look the envelope up by it (OPR-022).
DEFAULT_ENVELOPE_NAME = "Savings"


@dataclass(frozen=True)
class NewProfile:
    """IDs created together with a child."""

    profile_id: str
    default_envelope_id: str


class BankService:
    """Changes to the bank that post no ledger items.

    Raises a `DomainError` if a change is refused; nothing is then stored. An edit takes the
    values that the parent saw and raises `SummaryChanged` if they are no longer the stored ones
    (OPR-029).

    All checks run inside the change, so a repeated request returns its first result whatever
    its input is now (TIM-018).
    """

    def __init__(self, gateway: WriteGateway) -> None:
        self._gateway = gateway

    def create_profile(
        self, token: str, name: str, *, default_envelope_name: str = DEFAULT_ENVELOPE_NAME
    ) -> NewProfile:
        """Create a child with its default envelope.

        The web passes the translated name, which is stored like any other one.
        """

        def change(context: WriteContext) -> dict[str, Any]:
            _require_activated(context)
            envelope = EnvelopeSettings(clean_name(default_envelope_name))
            profile_id = context.bank.add_profile(clean_name(name))
            envelope_id = context.bank.add_envelope(profile_id, envelope, is_default=True)
            return {"profile_id": profile_id, "default_envelope_id": envelope_id}

        return NewProfile(**self._gateway.execute_change(FormKind.CREATE_PROFILE, token, change))

    def rename_profile(self, token: str, profile_id: str, *, seen_name: str, name: str) -> None:
        def change(context: WriteContext) -> dict[str, Any]:
            profile = _require_active_profile(context, profile_id)
            _require_unchanged(seen_name, profile.name)
            context.bank.rename_profile(profile_id, clean_name(name))
            return {}

        self._gateway.execute_change(FormKind.RENAME_PROFILE, token, change)

    def create_envelope(self, token: str, profile_id: str, settings: EnvelopeSettings) -> str:
        """Create an envelope that uses the global rate and return its ID."""

        def change(context: WriteContext) -> dict[str, Any]:
            _require_activated(context)
            _require_active_profile(context, profile_id)
            return {"envelope_id": context.bank.add_envelope(profile_id, _checked(settings))}

        result = self._gateway.execute_change(FormKind.CREATE_ENVELOPE, token, change)
        return result["envelope_id"]

    def edit_envelope(
        self, token: str, envelope_id: str, *, seen: EnvelopeSettings, settings: EnvelopeSettings
    ) -> None:
        """Replace the settings of an envelope, the default one included."""

        def change(context: WriteContext) -> dict[str, Any]:
            require_active_envelope(context, envelope_id)
            _require_unchanged(seen, context.bank.envelope_settings(envelope_id))
            context.bank.update_envelope(envelope_id, _checked(settings))
            return {}

        self._gateway.execute_change(FormKind.EDIT_ENVELOPE, token, change)

    def change_envelope_rate(
        self,
        token: str,
        envelope_id: str,
        seen_units: int | None,
        units: int | None,
        confirmed_next_cycle_utc_ms: int,
        *,
        seen_global_units: int,
    ) -> None:
        """Give the envelope its own rate, or None for the global one; 0 is a rate of its own.

        `SummaryChanged` carries the envelope's stored rate if it is not the seen one, or the
        `NextCycle` if it is not the confirmed one. If the envelope uses the global rate before
        or after the change and that is not the seen one, it carries the `BankConfiguration`.
        """

        def change(context: WriteContext) -> dict[str, Any]:
            configuration = require_configuration(context)
            require_active_envelope(context, envelope_id)
            check_rate_change(
                configuration,
                stored_units=context.bank.envelope_rate(envelope_id),
                seen_units=seen_units,
                units=units,
                confirmed_next_cycle_utc_ms=confirmed_next_cycle_utc_ms,
            )
            # Between two individual rates the global one has no effect (OPR-029 point 3).
            uses_global = seen_units is None or units is None
            if uses_global and seen_global_units != configuration.global_rate_units:
                raise SummaryChanged(current=configuration)
            context.bank.set_envelope_rate(envelope_id, units)
            return {}

        self._gateway.execute_change(FormKind.CHANGE_ENVELOPE_RATE, token, change)

    # Archiving ends matching rules for good. `confirmed_rule_ids` are the rules that the parent
    # was told will end: every rule without a recorded end (`BankStore.open_rule`), also one that
    # has expired since, because it ends either way.

    def archive_envelope(
        self, token: str, envelope_id: str, confirmed_rule_ids: frozenset[str]
    ) -> None:
        """Put away an empty envelope and end its matching rule (OPR-024, OPR-025)."""

        def change(context: WriteContext) -> dict[str, Any]:
            envelope = require_active_envelope(context, envelope_id)
            if envelope.is_default:
                raise DefaultEnvelopeProtected(envelope_id=envelope_id)
            _require_empty([envelope])
            _end_rules(
                context, [envelope_id], confirmed_rule_ids, TerminationReason.ARCHIVED_ENVELOPE
            )
            context.bank.set_envelope_archived(envelope_id, archived=True)
            return {}

        self._gateway.execute_change(FormKind.ARCHIVE_ENVELOPE, token, change)

    def restore_envelope(self, token: str, envelope_id: str) -> None:
        """Bring back an archived envelope; its ended rules stay ended (OPR-025)."""

        def change(context: WriteContext) -> dict[str, Any]:
            envelope = context.ledger.envelope(envelope_id)
            _require_active_profile(context, envelope.profile_id)
            if not envelope.archived:
                raise NotArchived(active_id=envelope_id)
            context.bank.set_envelope_archived(envelope_id, archived=False)
            return {}

        self._gateway.execute_change(FormKind.RESTORE_ENVELOPE, token, change)

    def archive_profile(
        self, token: str, profile_id: str, confirmed_rule_ids: frozenset[str]
    ) -> None:
        """Put away a child without money and end all its matching rules (OPR-026, OPR-027)."""

        def change(context: WriteContext) -> dict[str, Any]:
            _require_active_profile(context, profile_id)
            envelope_ids = context.bank.envelope_ids(profile_id)
            _require_empty(context.ledger.envelope(envelope_id) for envelope_id in envelope_ids)
            _end_rules(
                context, envelope_ids, confirmed_rule_ids, TerminationReason.ARCHIVED_PROFILE
            )
            context.bank.set_profile_archived(profile_id, archived=True)
            return {}

        self._gateway.execute_change(FormKind.ARCHIVE_PROFILE, token, change)

    def restore_profile(self, token: str, profile_id: str) -> None:
        """Bring back an archived child; separately archived envelopes stay archived (OPR-027)."""

        def change(context: WriteContext) -> dict[str, Any]:
            if not context.bank.profile(profile_id).archived:
                raise NotArchived(active_id=profile_id)
            context.bank.set_profile_archived(profile_id, archived=False)
            return {}

        self._gateway.execute_change(FormKind.RESTORE_PROFILE, token, change)


def _require_activated(context: WriteContext) -> None:
    if not context.bank.is_activated():
        raise BankNotActivated


def _require_active_profile(context: WriteContext, profile_id: str) -> ProfileState:
    profile = context.bank.profile(profile_id)
    if profile.archived:
        raise ProfileArchived(profile_id=profile_id)
    return profile


def require_active_envelope(context: WriteContext, envelope_id: str) -> EnvelopeState:
    envelope = context.ledger.envelope(envelope_id)
    if envelope.profile_archived:
        raise ProfileArchived(profile_id=envelope.profile_id)
    if envelope.archived:
        raise EnvelopeArchived(envelope_id=envelope_id)
    return envelope


def _require_empty(envelopes: Iterable[EnvelopeState]) -> None:
    balances = {
        envelope.id: envelope.balance_halers for envelope in envelopes if envelope.balance_halers
    }
    if balances:
        raise BalanceNotZero(balances_halers=balances)


def _end_rules(
    context: WriteContext,
    envelope_ids: Iterable[str],
    confirmed_rule_ids: frozenset[str],
    reason: TerminationReason,
) -> None:
    """End the open rules of the envelopes, if they are the ones that the parent confirmed."""
    found = (context.bank.open_rule(envelope_id) for envelope_id in envelope_ids)
    rules = [rule for rule in found if rule is not None]
    _require_unchanged(confirmed_rule_ids, frozenset(rule.id for rule in rules))
    for rule in rules:
        expired = has_expired(rule.expires_at_utc_ms, context.now_utc_ms)
        context.bank.end_rule(
            rule.id, TerminationReason.EXPIRED if expired else reason, context.now_utc_ms
        )


def _require_unchanged[Value](seen: Value, current: Value) -> None:
    if seen != current:
        raise SummaryChanged(current=current)


def _checked(settings: EnvelopeSettings) -> EnvelopeSettings:
    """Settings with trimmed texts, or a `DomainError` if any value is not allowed."""
    goal = settings.goal_halers
    return EnvelopeSettings(
        name=clean_name(settings.name),
        description=clean_note(settings.description),
        goal_halers=None if goal is None else require_positive_amount(goal),
    )
