"""Settings, profiles, envelopes and matching rules as the domain services read and store them."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from domain.interest import RatePeriod
from domain.matching import MatchingRule, MatchingTerms, TerminationReason
from domain.schedule import NextCycle, Schedule


@dataclass(frozen=True)
class BankConfiguration:
    """Settings and calendar of an activated bank; they exist only as a whole (SPR-030)."""

    schedule: Schedule
    # Fixed at activation (TIM-022).
    rate_period: RatePeriod
    global_rate_units: int
    activated_at_utc_ms: int
    next_cycle: NextCycle


@dataclass(frozen=True)
class ProfileState:
    """Current state of a child's profile."""

    id: str
    name: str
    archived: bool


@dataclass(frozen=True)
class EnvelopeSettings:
    """What a parent enters about an envelope."""

    name: str
    description: str = ""
    # None: no goal; never 0 (OPR-023).
    goal_halers: int | None = None


@dataclass(frozen=True)
class OpenRule:
    """A matching rule without a recorded end. It may have expired already (OPR-019 point 4)."""

    id: str
    # None: no end. The rule holds only before this instant (OPR-013).
    expires_at_utc_ms: int | None


class BankStore(Protocol):
    """Stores what it is given; the services check the rules first.

    Every method that takes an ID raises `UnknownId` if there is no such profile, envelope
    or rule.
    Whether an envelope is archived is in `LedgerView.envelope`.
    """

    def is_activated(self) -> bool: ...

    def configuration(self) -> BankConfiguration | None:
        """Return the settings, or None before activation."""
        ...

    def add_configuration(self, configuration: BankConfiguration) -> None:
        """Store the first settings, which activates the bank."""
        ...

    def latest_completed_cycle_utc_ms(self) -> int | None:
        """Return the scheduled instant of the latest completed cycle, or None (TIM-010)."""
        ...

    def update_schedule(self, schedule: Schedule, next_cycle: NextCycle) -> None:
        """Replace the schedule of an activated bank together with its next cycle (TIM-017)."""
        ...

    def set_global_rate(self, units: int) -> None:
        """Change only the global rate of an activated bank."""
        ...

    def envelope_rate(self, envelope_id: str) -> int | None:
        """Return the envelope's own rate, or None if it uses the global one."""
        ...

    def set_envelope_rate(self, envelope_id: str, units: int | None) -> None: ...

    def profile(self, profile_id: str) -> ProfileState: ...

    def envelope_settings(self, envelope_id: str) -> EnvelopeSettings: ...

    def add_profile(self, name: str) -> str:
        """Return the ID of the new profile. It still needs its default envelope (OPR-022)."""
        ...

    def add_envelope(
        self, profile_id: str, settings: EnvelopeSettings, *, is_default: bool = False
    ) -> str:
        """Return the ID of the new envelope, which uses the global rate."""
        ...

    def rename_profile(self, profile_id: str, name: str) -> None: ...

    def update_envelope(self, envelope_id: str, settings: EnvelopeSettings) -> None: ...

    def envelope_ids(self, profile_id: str) -> Sequence[str]:
        """Return the IDs of all envelopes of a child, archived ones included."""
        ...

    def set_profile_archived(self, profile_id: str, *, archived: bool) -> None:
        """Change only the profile; its envelopes keep their own state (OPR-027)."""
        ...

    def set_envelope_archived(self, envelope_id: str, *, archived: bool) -> None: ...

    def open_rule(self, envelope_id: str) -> OpenRule | None:
        """Return the only rule of the envelope without a recorded end, if there is one."""
        ...

    def matching_rule(self, matching_id: str) -> MatchingRule: ...

    def current_rule(self, envelope_id: str) -> MatchingRule | None:
        """Return the open rule of the envelope, otherwise the one created last, if any."""
        ...

    def add_rule(
        self,
        envelope_id: str,
        terms: MatchingTerms,
        expires_at_utc_ms: int | None,
        now_utc_ms: int,
    ) -> str:
        """Return the ID of the new rule. The envelope must have no open one (OPR-021)."""
        ...

    def update_rule(
        self, matching_id: str, terms: MatchingTerms, expires_at_utc_ms: int | None
    ) -> None:
        """Change an open rule. A rule that has ended is unknown here (OPR-019)."""
        ...

    def end_rule(self, matching_id: str, reason: TerminationReason, now_utc_ms: int) -> None:
        """End an open rule for good. A rule that has ended is unknown here (OPR-019)."""
        ...
