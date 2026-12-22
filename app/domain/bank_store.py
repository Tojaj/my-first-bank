"""Profiles and envelopes as the domain services read and store them."""

from dataclasses import dataclass
from typing import Protocol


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


class BankStore(Protocol):
    """Stores what it is given; the services check the rules first.

    Every method that takes an ID raises `UnknownId` if there is no such profile or envelope.
    Whether an envelope is archived is in `LedgerView.envelope`.
    """

    def is_activated(self) -> bool: ...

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
