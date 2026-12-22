"""Profiles and envelopes in the database (DAT-016)."""

import uuid

from domain.bank_store import EnvelopeSettings, ProfileState
from domain.errors import UnknownId
from persistence.models import BankConfiguration, Envelope, Profile


class BankStore:
    """Implements `domain.bank_store.BankStore`; only the write gateway may use it to write."""

    def is_activated(self) -> bool:
        return BankConfiguration.objects.exists()

    def profile(self, profile_id: str) -> ProfileState:
        profile = Profile.objects.filter(id=profile_id).first()
        if profile is None:
            raise UnknownId(unknown_id=profile_id)
        return ProfileState(id=profile.id, name=profile.name, archived=profile.archived)

    def envelope_settings(self, envelope_id: str) -> EnvelopeSettings:
        envelope = Envelope.objects.filter(id=envelope_id).first()
        if envelope is None:
            raise UnknownId(unknown_id=envelope_id)
        return EnvelopeSettings(
            name=envelope.name,
            description=envelope.description,
            goal_halers=envelope.target_amount_halers,
        )

    def add_profile(self, name: str) -> str:
        return Profile.objects.create(id=str(uuid.uuid4()), name=name).id

    def add_envelope(
        self, profile_id: str, settings: EnvelopeSettings, *, is_default: bool = False
    ) -> str:
        # Not left to the foreign key, which SQLite checks only at the end of the transaction.
        self.profile(profile_id)
        return Envelope.objects.create(
            id=str(uuid.uuid4()),
            profile_id=profile_id,
            is_default=is_default,
            name=settings.name,
            description=settings.description,
            target_amount_halers=_integer_or_none(settings.goal_halers),
        ).id

    def rename_profile(self, profile_id: str, name: str) -> None:
        if not Profile.objects.filter(id=profile_id).update(name=name):
            raise UnknownId(unknown_id=profile_id)

    def update_envelope(self, envelope_id: str, settings: EnvelopeSettings) -> None:
        updated = Envelope.objects.filter(id=envelope_id).update(
            name=settings.name,
            description=settings.description,
            target_amount_halers=_integer_or_none(settings.goal_halers),
        )
        if not updated:
            raise UnknownId(unknown_id=envelope_id)


def _integer_or_none(value: int | None) -> int | None:
    """Refuse floats at run time too: Django would silently cut 1.5 to 1 when storing it."""
    if value is not None and type(value) is not int:
        raise TypeError(f"expected an integer, got {value!r}")
    return value
