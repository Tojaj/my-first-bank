"""The settings of the bank and its first activation (SPR-029, SPR-030)."""

from dataclasses import dataclass
from datetime import time
from types import MappingProxyType
from typing import Any

from domain.bank_store import BankConfiguration
from domain.errors import BankAlreadyActivated, SummaryChanged
from domain.gateway import WriteContext, WriteGateway
from domain.interest import RatePeriod, require_rate_units
from domain.requests import FormKind
from domain.schedule import Schedule, first_cycle_after, require_zone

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
