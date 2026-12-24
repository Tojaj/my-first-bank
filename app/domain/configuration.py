"""The settings of the bank and its first activation (SPR-029, SPR-030)."""

from dataclasses import dataclass
from datetime import time
from types import MappingProxyType
from typing import Any

from domain.bank_store import BankConfiguration
from domain.errors import BankAlreadyActivated, BankNotActivated, SummaryChanged
from domain.gateway import WriteContext, WriteGateway
from domain.interest import RatePeriod, require_rate_units
from domain.requests import FormKind
from domain.schedule import Schedule, first_cycle_after, next_cycle_after_change, require_zone

# What the setup wizard pre-fills (TIM-026, SPR-030 point 3). Only the wizard may use these:
# the service never puts them in place of a missing value.
DEFAULT_SCHEDULE_DAY = 7
DEFAULT_SCHEDULE_TIME = time(18, 0)
# For the other periods the field starts empty.
DEFAULT_RATE_UNITS = MappingProxyType({RatePeriod.WEEK: 20})


@dataclass(frozen=True)
class NewBank:
    """Everything that a parent chooses at the first setup."""

    schedule: Schedule
    rate_period: RatePeriod
    global_rate_units: int


class ConfigurationService:
    """Changes to the settings of the bank.

    Raises a `DomainError` if a change is refused; nothing is then stored. All checks run inside
    the change, so a repeated request returns its first result whatever its input is now
    (TIM-018).
    """

    def __init__(self, gateway: WriteGateway) -> None:
        self._gateway = gateway

    def activate(self, token: str, settings: NewBank, confirmed_first_cycle_utc_ms: int) -> int:
        """Save the first settings, start the calendar and return the first cycle's instant.

        The parent confirms the date of the first interest. If that instant has passed since,
        `SummaryChanged` carries the new `NextCycle` (TIM-007, OPR-029).
        """

        def change(context: WriteContext) -> dict[str, Any]:
            if context.bank.is_activated():
                raise BankAlreadyActivated
            require_zone(settings.schedule.zone_id)
            require_rate_units(settings.global_rate_units, settings.rate_period)
            first_cycle = first_cycle_after(settings.schedule, context.now_utc_ms)
            if first_cycle.scheduled_for_utc_ms != confirmed_first_cycle_utc_ms:
                raise SummaryChanged(current=first_cycle)
            context.bank.add_configuration(
                BankConfiguration(
                    schedule=settings.schedule,
                    rate_period=settings.rate_period,
                    global_rate_units=settings.global_rate_units,
                    activated_at_utc_ms=context.now_utc_ms,
                    next_cycle=first_cycle,
                )
            )
            return {"first_cycle_utc_ms": first_cycle.scheduled_for_utc_ms}

        result = self._gateway.execute_change(FormKind.ACTIVATE, token, change)
        return result["first_cycle_utc_ms"]

    def change_schedule(
        self, token: str, seen: Schedule, new: Schedule, confirmed_next_cycle_utc_ms: int
    ) -> int:
        """Replace the schedule at once and return the instant of the next cycle (TIM-009).

        The gateway has settled what was due under the old schedule. `SummaryChanged` carries the
        stored `Schedule` if it is not the one the parent has seen, or the new `NextCycle` if it
        is not at the confirmed instant (OPR-029).
        """

        def change(context: WriteContext) -> dict[str, Any]:
            configuration = require_configuration(context)
            if configuration.schedule != seen:
                raise SummaryChanged(current=configuration.schedule)
            if new == seen:
                # Not a change: the planned cycle stays, whatever today's zone rules say.
                return {"next_cycle_utc_ms": configuration.next_cycle.scheduled_for_utc_ms}
            require_zone(new.zone_id)
            boundary = schedule_boundary(context, configuration)
            next_cycle = next_cycle_after_change(new, context.now_utc_ms, boundary)
            if next_cycle.scheduled_for_utc_ms != confirmed_next_cycle_utc_ms:
                raise SummaryChanged(current=next_cycle)
            context.bank.update_schedule(new, next_cycle)
            return {"next_cycle_utc_ms": next_cycle.scheduled_for_utc_ms}

        result = self._gateway.execute_change(FormKind.CHANGE_SCHEDULE, token, change)
        return result["next_cycle_utc_ms"]

    def change_global_rate(
        self, token: str, seen_units: int, units: int, confirmed_next_cycle_utc_ms: int
    ) -> None:
        """Change the rate of all envelopes without their own rate, from the next cycle on.

        `SummaryChanged` carries the stored rate if it is not the seen one, or the `NextCycle`
        if it is not the confirmed one (OPR-029).
        """

        def change(context: WriteContext) -> dict[str, Any]:
            configuration = require_configuration(context)
            check_rate_change(
                configuration,
                stored_units=configuration.global_rate_units,
                seen_units=seen_units,
                units=units,
                confirmed_next_cycle_utc_ms=confirmed_next_cycle_utc_ms,
            )
            context.bank.set_global_rate(units)
            return {}

        self._gateway.execute_change(FormKind.CHANGE_GLOBAL_RATE, token, change)


def require_configuration(context: WriteContext) -> BankConfiguration:
    configuration = context.bank.configuration()
    if configuration is None:
        raise BankNotActivated
    return configuration


def schedule_boundary(context: WriteContext, configuration: BankConfiguration) -> int:
    """The instant that the first cycle of a changed schedule must follow (TIM-010 point 5).

    It is the latest completed cycle. Without one it is activation (SCH-005 point 7): the clock
    may have been set back to before it.
    """
    latest = context.bank.latest_completed_cycle_utc_ms()
    return configuration.activated_at_utc_ms if latest is None else latest


def check_rate_change(
    configuration: BankConfiguration,
    *,
    stored_units: int | None,
    seen_units: int | None,
    units: int | None,
    confirmed_next_cycle_utc_ms: int,
) -> None:
    """Refuse a new rate outside the range, or one whose summary no longer holds.

    None is the rate of an envelope that uses the global one. The gateway has settled the due
    cycles by now, so the next cycle is the first one with the new rate (TIM-002 point 6).
    """
    if units is not None:
        require_rate_units(units, configuration.rate_period)
    if seen_units != stored_units:
        raise SummaryChanged(current=stored_units)
    if confirmed_next_cycle_utc_ms != configuration.next_cycle.scheduled_for_utc_ms:
        raise SummaryChanged(current=configuration.next_cycle)
