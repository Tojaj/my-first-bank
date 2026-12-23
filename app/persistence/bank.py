"""Settings, profiles, envelopes and matching rules in the database (DAT-016)."""

import uuid
from typing import Any

from django.db.models import Max, Sum

from domain.bank_store import (
    BankConfiguration,
    EnvelopeSettings,
    OpenRule,
    ProfileState,
)
from domain.errors import UnknownId
from domain.interest import RatePeriod
from domain.ledger import ItemType
from domain.matching import MatchingRule as RuleState
from domain.matching import MatchingTerms, TerminationReason
from domain.schedule import NextCycle, Schedule
from persistence import models
from persistence.models import Envelope, Item, MatchingRule, Profile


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
        # create() always inserts, so it fails if there are settings already.
        models.BankConfiguration.objects.create(
            rate_period=configuration.rate_period.value,
            global_rate_units=_integer(configuration.global_rate_units),
            activated_at=_integer(configuration.activated_at_utc_ms),
            **_calendar(configuration.schedule, configuration.next_cycle),
        )

    def latest_completed_cycle_utc_ms(self) -> int | None:
        return models.CompletedCycle.objects.aggregate(latest=Max("scheduled_for"))["latest"]

    def update_schedule(self, schedule: Schedule, next_cycle: NextCycle) -> None:
        # The table holds at most one row.
        models.BankConfiguration.objects.update(**_calendar(schedule, next_cycle))

    def set_global_rate(self, units: int) -> None:
        models.BankConfiguration.objects.update(global_rate_units=_integer(units))

    def envelope_rate(self, envelope_id: str) -> int | None:
        envelope = Envelope.objects.filter(id=envelope_id).first()
        if envelope is None:
            raise UnknownId(unknown_id=envelope_id)
        return envelope.custom_rate_units

    def set_envelope_rate(self, envelope_id: str, units: int | None) -> None:
        updated = Envelope.objects.filter(id=envelope_id).update(
            custom_rate_units=_integer_or_none(units)
        )
        if not updated:
            raise UnknownId(unknown_id=envelope_id)

    def profile(self, profile_id: str) -> ProfileState:
        profile = Profile.objects.filter(id=profile_id).first()
        if profile is None:
            raise UnknownId(unknown_id=profile_id)
        return ProfileState(id=profile.id, name=profile.name, archived=profile.archived)

    def profile_names(self) -> list[str]:
        """The names of all children, also of archived ones."""
        return list(Profile.objects.order_by("name", "id").values_list("name", flat=True))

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

    def matching_rule(self, matching_id: str) -> RuleState:
        rule = MatchingRule.objects.filter(matching_id=matching_id).first()
        if rule is None:
            raise UnknownId(unknown_id=matching_id)
        return _rule_state(rule)

    def current_rule(self, envelope_id: str) -> RuleState | None:
        rules = MatchingRule.objects.filter(envelope_id=envelope_id)
        # The open one first: the clock may have been set back before it was created.
        rule = (
            rules.filter(termination_reason__isnull=True).first()
            or rules.order_by("-created_at_utc_ms", "matching_id").first()
        )
        if rule is None:
            # Raises for an unknown envelope.
            self.envelope_settings(envelope_id)
            return None
        return _rule_state(rule)

    def add_rule(
        self,
        envelope_id: str,
        terms: MatchingTerms,
        expires_at_utc_ms: int | None,
        now_utc_ms: int,
    ) -> str:
        # Not left to the foreign key, which SQLite checks only at the end of the transaction.
        self.envelope_settings(envelope_id)
        return MatchingRule.objects.create(
            matching_id=str(uuid.uuid4()),
            envelope_id=envelope_id,
            created_at_utc_ms=_integer(now_utc_ms),
            **rule_columns(terms, expires_at_utc_ms),
        ).matching_id

    def update_rule(
        self, matching_id: str, terms: MatchingTerms, expires_at_utc_ms: int | None
    ) -> None:
        updated = MatchingRule.objects.filter(
            matching_id=matching_id, termination_reason__isnull=True
        ).update(**rule_columns(terms, expires_at_utc_ms))
        if not updated:
            raise UnknownId(unknown_id=matching_id)

    def end_rule(self, matching_id: str, reason: TerminationReason, now_utc_ms: int) -> None:
        ended = MatchingRule.objects.filter(
            matching_id=matching_id, termination_reason__isnull=True
        ).update(termination_reason=reason.value, recognized_at_utc_ms=_integer_or_none(now_utc_ms))
        if not ended:
            raise UnknownId(unknown_id=matching_id)


def _rule_state(rule: MatchingRule) -> RuleState:
    bonuses = Item.objects.filter(matching_id=rule.matching_id, type=ItemType.MATCHING.value)
    reason = rule.termination_reason
    return RuleState(
        id=rule.matching_id,
        envelope_id=rule.envelope_id,
        terms=MatchingTerms(
            coefficient_hundredths=rule.coefficient_hundredths,
            min_deposit_halers=rule.min_deposit_halers,
            budget_halers=rule.total_budget_halers,
            expires_date=rule.expires_date,
        ),
        expires_at_utc_ms=rule.expires_at_utc_ms,
        drawn_halers=bonuses.aggregate(drawn=Sum("balance_delta_halers", default=0))["drawn"],
        termination_reason=None if reason is None else TerminationReason(reason),
    )


def rule_columns(terms: MatchingTerms, expires_at_utc_ms: int | None) -> dict[str, Any]:
    """The columns that a parent can change (OPR-018)."""
    return {
        "coefficient_hundredths": _integer(terms.coefficient_hundredths),
        "min_deposit_halers": _integer(terms.min_deposit_halers),
        "total_budget_halers": _integer_or_none(terms.budget_halers),
        "expires_date": terms.expires_date,
        "expires_at_utc_ms": _integer_or_none(expires_at_utc_ms),
    }


def _integer(value: int) -> int:
    """Refuse floats at run time too: Django would silently cut 1.5 to 1 when storing it."""
    if type(value) is not int:
        raise TypeError(f"expected an integer, got {value!r}")
    return value


def _integer_or_none(value: int | None) -> int | None:
    return None if value is None else _integer(value)


def _calendar(schedule: Schedule, cycle: NextCycle) -> dict[str, Any]:
    """The columns that always change together (TIM-017 point 6)."""
    return {
        "bank_zone_id": schedule.zone_id,
        "schedule_day": _integer(schedule.day),
        "schedule_local_time": schedule.local_time,
        "next_cycle_requested_local_date": cycle.requested_local_date,
        "next_cycle_requested_local_time": cycle.requested_local_time,
        "next_cycle_scheduled_for": _integer(cycle.scheduled_for_utc_ms),
        "next_cycle_zone_id": cycle.zone_id,
        "next_cycle_utc_offset_seconds": _integer(cycle.utc_offset_seconds),
    }
