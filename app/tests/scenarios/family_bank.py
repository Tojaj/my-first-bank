"""A family bank for the sample scenarios (issue #89).

It is activated and changed only through the services and the tick, on a `FakeClock`. The
stores and models are only read.
"""

from datetime import datetime, time
from typing import Any, cast
from zoneinfo import ZoneInfo

from domain.bank import BankService
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock, datetime_to_utc_ms
from domain.configuration import ConfigurationService, NewBank
from domain.deposits import DepositLine, DepositPart
from domain.errors import SummaryChanged
from domain.interest import RatePeriod
from domain.ledger import CorrectionCategory, Metrics, PostedOperation
from domain.matching import MatchingRule, MatchingTerms
from domain.matching_rules import MatchingService
from domain.operations import LedgerService
from domain.requests import FormKind
from domain.schedule import Schedule
from mfb.tick import Tick
from persistence.bank import BankStore
from persistence.gateway import DomainWriteGateway
from persistence.ledger import LedgerStore
from persistence.models import CompletedCycle, Item
from persistence.request_tokens import issue_token
from persistence.settlement import InterestSettler

ZONE = "Europe/Prague"


def prague(day: str, local_time: str) -> int:
    """The instant of a local time in Prague, as UTC ms."""
    local = datetime.fromisoformat(f"{day}T{local_time}").replace(tzinfo=ZoneInfo(ZONE))
    return datetime_to_utc_ms(local)


class FamilyBank:
    """Eva's bank: Sunday 18:00, 1 % per week, activated two minutes before the first cycle."""

    def __init__(self, activation_day: str = "2026-07-12", clock: FakeClock | None = None) -> None:
        self.clock = clock or FakeClock(0)
        self.clock.set(prague(activation_day, "17:58"))
        gateway = DomainWriteGateway(self.clock, InterestSettler())
        self.configuration = ConfigurationService(gateway)
        self.profiles = BankService(gateway)
        self.ledger = LedgerService(gateway)
        self.matching = MatchingService(gateway)
        self._tick = Tick(gateway)

        self.schedule = Schedule(ZONE, 7, time(18, 0))
        self.first_cycle = self.configuration.activate(
            self.token(FormKind.ACTIVATE),
            NewBank(self.schedule, RatePeriod.WEEK, 100),
            prague(activation_day, "18:00"),
        )
        eva = self.profiles.create_profile(self.token(FormKind.CREATE_PROFILE), "Eva")
        self.profile_id = eva.profile_id
        self.savings = eva.default_envelope_id

    def token(self, kind: FormKind) -> str:
        return issue_token(kind, self.clock)

    def create_envelope(self, name: str) -> str:
        return self.profiles.create_envelope(
            self.token(FormKind.CREATE_ENVELOPE), self.profile_id, EnvelopeSettings(name)
        )

    def add_rule(self, envelope_id: str) -> str:
        """The rule of the samples: 1 Kč per 1 Kč, at least 100 Kč, 1 000 Kč in total."""
        terms = MatchingTerms(100, min_deposit_halers=10_000, budget_halers=100_000)
        return self.matching.create(self.token(FormKind.CREATE_MATCHING), envelope_id, terms)

    def deposit(self, envelope_id: str, halers: int) -> PostedOperation:
        """Deposit into one envelope; the summary that the parent sees is confirmed."""
        token = self.token(FormKind.DEPOSIT)

        def post(confirmed: tuple[DepositLine, ...]) -> PostedOperation:
            parts = [DepositPart(envelope_id, halers)]
            return self.ledger.deposit(token, self.profile_id, halers, parts, "", confirmed)

        try:
            return post(())
        except SummaryChanged as summary:
            return post(cast("tuple[DepositLine, ...]", summary.current))

    def bonus(self, envelope_id: str, halers: int) -> PostedOperation:
        return self.ledger.bonus(self.token(FormKind.BONUS), envelope_id, halers, "")

    def withdraw(self, envelope_id: str, halers: int) -> PostedOperation:
        return self.ledger.withdraw(self.token(FormKind.WITHDRAWAL), envelope_id, halers, "")

    def transfer(self, source_id: str, target_id: str, halers: int) -> PostedOperation:
        return self.ledger.transfer(self.token(FormKind.TRANSFER), source_id, target_id, halers)

    def correct_own_deposits(self, envelope_id: str, delta: int) -> PostedOperation:
        return self.ledger.correct(
            self.token(FormKind.CORRECTION),
            envelope_id,
            delta,
            CorrectionCategory.OWN_DEPOSITS,
            "Typo",
        )

    def tick_at(self, day: str, local_time: str) -> None:
        self.clock.set(prague(day, local_time))
        self._tick.run_once()

    # Reading only from here on.

    def balance(self, envelope_id: str) -> int:
        return LedgerStore().envelope_balance(envelope_id)

    def metrics(self, envelope_id: str) -> Metrics:
        return LedgerStore().envelope_metrics(envelope_id)

    def rule(self, matching_id: str) -> MatchingRule:
        return BankStore().matching_rule(matching_id)

    def items(self, envelope_id: str) -> list[tuple[str, int]]:
        """Type and amount of the envelope's items, in the order in which they were posted."""
        found = Item.objects.filter(envelope_id=envelope_id)
        ordered = found.order_by("operation__operation_sequence", "position")
        return list(ordered.values_list("type", "balance_delta_halers"))

    def cycles(self) -> list[int]:
        """The instants of the completed cycles, oldest first."""
        ordered = CompletedCycle.objects.order_by("scheduled_for")
        return list(ordered.values_list("scheduled_for", flat=True))

    def cycle_rows(self, envelope_id: str, *fields: str) -> list[Any]:
        """The given fields of the envelope's breakdown, oldest cycle first (TIM-024)."""
        cycles = CompletedCycle.objects.filter(rows__envelope_id=envelope_id)
        ordered = cycles.order_by("scheduled_for")
        return list(ordered.values_list(*(f"rows__{field}" for field in fields)))


def metrics(
    own_deposits: int = 0, bonuses: int = 0, interest: int = 0, net_transfers: int = 0
) -> Metrics:
    """Expected metrics; no sample has a withdrawal or an unclassified correction."""
    return Metrics(own_deposits, bonuses, interest, 0, net_transfers, 0)
