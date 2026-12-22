"""Creating and editing profiles and envelopes (OPR-022, OPR-023)."""

from dataclasses import dataclass
from typing import Any

from domain.bank_store import EnvelopeSettings, ProfileState
from domain.errors import BankNotActivated, EnvelopeArchived, ProfileArchived, SummaryChanged
from domain.gateway import WriteContext, WriteGateway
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

    def create_profile(self, token: str, name: str) -> NewProfile:
        """Create a child with its default envelope."""

        def change(context: WriteContext) -> dict[str, Any]:
            _require_activated(context)
            profile_id = context.bank.add_profile(clean_name(name))
            envelope_id = context.bank.add_envelope(
                profile_id, EnvelopeSettings(DEFAULT_ENVELOPE_NAME), is_default=True
            )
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
            _require_active_envelope(context, envelope_id)
            _require_unchanged(seen, context.bank.envelope_settings(envelope_id))
            context.bank.update_envelope(envelope_id, _checked(settings))
            return {}

        self._gateway.execute_change(FormKind.EDIT_ENVELOPE, token, change)


def _require_activated(context: WriteContext) -> None:
    if not context.bank.is_activated():
        raise BankNotActivated


def _require_active_profile(context: WriteContext, profile_id: str) -> ProfileState:
    profile = context.bank.profile(profile_id)
    if profile.archived:
        raise ProfileArchived(profile_id=profile_id)
    return profile


def _require_active_envelope(context: WriteContext, envelope_id: str) -> None:
    envelope = context.ledger.envelope(envelope_id)
    if envelope.profile_archived:
        raise ProfileArchived(profile_id=envelope.profile_id)
    if envelope.archived:
        raise EnvelopeArchived(envelope_id=envelope_id)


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
