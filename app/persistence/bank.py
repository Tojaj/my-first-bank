"""Settings, profiles and envelopes in the database (DAT-016)."""

import uuid

from domain.bank_store import (
    BankConfiguration,
    EnvelopeSettings,
    OpenRule,
    ProfileState,
    TerminationReason,
)
from domain.errors import UnknownId
from domain.interest import RatePeriod
from domain.schedule import NextCycle, Schedule
from persistence import models
from persistence.models import Envelope, MatchingRule, Profile


class BankStore:
    """Implements `domain.bank_store.BankStore`; only the write gateway may use it to write."""

    def is_activated(self) -> bool:
        return models.BankConfiguration.objects.exists()

    def configuration(self) -> BankConfiguration | None:
        row = models.BankConfiguration.objects.first()
        if row is None:
            return None
        return BankConfiguration(
            schedule=Schedule(row.bank_zone_id, row.schedule_day, row.schedule_local_time),
            rate_period=RatePeriod(row.rate_period),
            global_rate_units=row.global_rate_units,
            activated_at_utc_ms=row.activated_at,
            next_cycle=NextCycle(
                requested_local_date=row.next_cycle_requested_local_date,
                requested_local_time=row.next_cycle_requested_local_time,
                scheduled_for_utc_ms=row.next_cycle_scheduled_for,
                zone_id=row.next_cycle_zone_id,
                utc_offset_seconds=row.next_cycle_utc_offset_seconds,
            ),
        )

    def add_configuration(self, configuration: BankConfiguration) -> None:
        schedule, cycle = configuration.schedule, configuration.next_cycle
        # create() always inserts, so it fails if there are settings already.
        models.BankConfiguration.objects.create(
            bank_zone_id=schedule.zone_id,
            rate_period=configuration.rate_period.value,
            global_rate_units=_integer(configuration.global_rate_units),
            activated_at=_integer(configuration.activated_at_utc_ms),
            schedule_day=_integer(schedule.day),
            schedule_local_time=schedule.local_time,
            next_cycle_requested_local_date=cycle.requested_local_date,
            next_cycle_requested_local_time=cycle.requested_local_time,
            next_cycle_scheduled_for=_integer(cycle.scheduled_for_utc_ms),
            next_cycle_zone_id=cycle.zone_id,
            next_cycle_utc_offset_seconds=_integer(cycle.utc_offset_seconds),
        )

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

    def envelope_ids(self, profile_id: str) -> list[str]:
        self.profile(profile_id)
        envelopes = Envelope.objects.filter(profile_id=profile_id).order_by("id")
        return list(envelopes.values_list("id", flat=True))

    def set_profile_archived(self, profile_id: str, *, archived: bool) -> None:
        if not Profile.objects.filter(id=profile_id).update(archived=archived):
            raise UnknownId(unknown_id=profile_id)

    def set_envelope_archived(self, envelope_id: str, *, archived: bool) -> None:
        if not Envelope.objects.filter(id=envelope_id).update(archived=archived):
            raise UnknownId(unknown_id=envelope_id)

    def open_rule(self, envelope_id: str) -> OpenRule | None:
        # At most one: the database has a unique constraint for it.
        rule = MatchingRule.objects.filter(
            envelope_id=envelope_id, termination_reason__isnull=True
        ).first()
        if rule is None:
            # Raises for an unknown envelope.
            self.envelope_settings(envelope_id)
            return None
        return OpenRule(id=rule.matching_id, expires_at_utc_ms=rule.expires_at_utc_ms)

    def end_rule(self, matching_id: str, reason: TerminationReason, now_utc_ms: int) -> None:
        ended = MatchingRule.objects.filter(
            matching_id=matching_id, termination_reason__isnull=True
        ).update(termination_reason=reason.value, recognized_at_utc_ms=_integer_or_none(now_utc_ms))
        if not ended:
            raise UnknownId(unknown_id=matching_id)


def _integer(value: int) -> int:
    """Refuse floats at run time too: Django would silently cut 1.5 to 1 when storing it."""
    if type(value) is not int:
        raise TypeError(f"expected an integer, got {value!r}")
    return value


def _integer_or_none(value: int | None) -> int | None:
    return None if value is None else _integer(value)
