"""Random sequences of weeks, actions and changes pay interest and bonuses exactly once (#88).

An export and an import of the bank in between change nothing (#135).
"""

import json
import runpy
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, time, timedelta
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.db import connection, transaction
from django.db.models import Sum
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.extra.django import TestCase
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from domain.backup import BankData
from domain.backup_check import check_bank
from domain.backup_json import read_bank, write_bank
from domain.bank import DEFAULT_ENVELOPE_NAME, BankService
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock, utc_ms_to_datetime
from domain.configuration import ConfigurationService, NewBank
from domain.deposits import DepositLine, DepositPart
from domain.errors import (
    AmountOutOfRangeError,
    BalanceNotZero,
    BudgetBelowDrawdown,
    DefaultEnvelopeProtected,
    DomainError,
    EndNotInFuture,
    EnvelopeArchived,
    InsufficientFunds,
    InvalidRequestToken,
    InvalidTransfer,
    MatchingAlreadyActive,
    MatchingEnded,
    MoneyLimitExceeded,
    ProfileArchived,
)
from domain.interest import RatePeriod, credit_interest
from domain.ledger import CorrectionCategory, ItemType, MatchingReason, PostedOperation
from domain.matching import MatchingTerms, TerminationReason
from domain.matching_rules import MatchingService
from domain.money import MAX_MONEY_HALERS
from domain.operations import LedgerService
from domain.requests import FormKind
from domain.schedule import Schedule, end_of_day, first_cycle_after, following_cycle
from persistence import startup
from persistence.bank import BankStore
from persistence.bank_data import clear_bank, load_bank, store_bank
from persistence.gateway import DomainWriteGateway
from persistence.models import (
    BankConfiguration,
    CompletedCycle,
    CompletedCycleRow,
    Envelope,
    Item,
    MatchingRule,
    Operation,
    Profile,
    RequestResult,
)
from persistence.request_tokens import issue_token
from persistence.settlement import InterestSettler
from persistence.startup import StartupResult, StartupStatus, run_startup_check
from tests.conftest import FIXTURES
from tests.contract.test_backup_format import VALIDATOR
from tests.integration.test_bank_data import bank_rows

type Refusals = set[type[DomainError]]
# Envelope, type, balance change, matching rule and matching reason of one expected item.
type Change = tuple[str, ItemType, int, str | None, MatchingReason | None]

# Checks what the schema cannot express; a script of the specification, not a module of ours.
domain_checks = runpy.run_path(str(FIXTURES.parents[1] / "tools/validate.py"))["domain_checks"]

START = 1_783_871_880_000  # Sunday 2026-07-12 17:58 in Prague
DAY = 24 * 60 * 60_000
TOKEN_LIFE = 30 * DAY
# In the order in which their rows can be deleted.
TABLES = (
    RequestResult,
    Item,
    Operation,
    CompletedCycleRow,
    CompletedCycle,
    MatchingRule,
    Envelope,
    Profile,
    BankConfiguration,
)

# Small ones are below a minimum deposit or give no bonus; near the limit, interest is reduced.
AMOUNTS = (
    st.integers(1, 600)
    | st.integers(600, 100_000)
    | st.integers(MAX_MONEY_HALERS - 100_000, MAX_MONEY_HALERS)
)
# Divides the balance to get the amount; None takes the drawn amount instead.
SHARES = st.sampled_from([None, 1, 2, 3])
# Few envelopes would be empty by chance, so most are emptied before they are archived.
EMPTY_FIRST = st.sampled_from([True, True, False])
# Lowered to the maximum of the period.
RATES = st.integers(0, 2_000) | st.integers(0, RatePeriod.YEAR.max_rate_units)
SCHEDULES = st.builds(
    Schedule,
    st.sampled_from(["Europe/Prague", "America/New_York", "Pacific/Auckland"]),
    st.integers(1, 7),
    st.sampled_from([time(0, 0), time(2, 30), time(18, 0)]),
)
COEFFICIENTS = st.sampled_from([1, 100]) | st.integers(1, 1_000)
MINIMUMS = st.sampled_from([0, 0, 500])
BUDGETS = st.none() | st.integers(1, 2_000) | st.integers(1, 50_000)
# The last day of a rule, counted from today; the rule of yesterday is refused.
DAYS_LEFT = st.none() | st.integers(-1, 1) | st.integers(1, 20)

# With characters that JSON escapes or that take several bytes.
SETTINGS = st.sampled_from(
    [
        EnvelopeSettings("Lego"),
        EnvelopeSettings("Hrad", 'Velký "hrad" \\\\ 🏰', 250_000),
        EnvelopeSettings("Žluťoučké kolo", "", 1),
    ]
)


def _known(attribute: str) -> st.SearchStrategy[Any]:
    """One of the values that the running machine has collected in a list or dictionary."""
    return st.runner().flatmap(lambda machine: st.sampled_from(list(getattr(machine, attribute))))


ENVELOPES = _known("envelopes")
# Mostly those for which an action can succeed; the lists are never empty.
ACTIVE = _known("active") | ENVELOPES
TO_ARCHIVE = _known("active_goals") | ENVELOPES
WITH_RULE = _known("with_rule") | ACTIVE
RULES = _known("open_or_all_rules") | _known("rules")


@dataclass
class ExpectedEnvelope:
    settings: EnvelopeSettings
    balance: int = 0
    carry: int = 0
    rate: int | None = None
    archived: bool = False


@dataclass
class ExpectedRule:
    envelope_id: str
    terms: MatchingTerms
    expires_at: int | None
    created_at: int
    drawn: int = 0
    reason: TerminationReason | None = None

    def expired(self, now: int) -> bool:
        return self.expires_at is not None and now >= self.expires_at


@dataclass(frozen=True)
class Request:
    """An accepted request; running it again must give the same result."""

    run: Callable[[], object]
    result: object
    issued_at: int
    # How many imports there were before it; each one withdraws all tokens.
    imports: int


@dataclass
class ExpectedCycles:
    # Scheduled and processed instant of each completed cycle, in the order of settlement.
    completed: list[tuple[int, int]] = field(default_factory=list[tuple[int, int]])
    # Cycle, envelope, base, rate, interest, capped and carry of each row.
    rows: set[tuple[str, str, int, int, int, bool, int]] = field(
        default_factory=set[tuple[str, str, int, int, int, bool, int]]
    )


class InterestMachine(RuleBasedStateMachine):
    """Drives the real services and compares the database with a plain Python model.

    Refused inputs such as a negative amount are left to `test_ledger_properties.py`; the
    refusals here come from the state of the bank.
    """

    def __init__(self) -> None:
        super().__init__()
        # Not at the end of an example, so that one with damaged data cannot affect the next one.
        with connection.cursor() as cursor:
            for model in TABLES:
                cursor.execute(f"DELETE FROM {model._meta.db_table}")  # noqa: S608 - fixed names
        assert run_startup_check() == StartupResult(StartupStatus.PASSED)
        self.clock = FakeClock(START)
        self.gateway = DomainWriteGateway(self.clock, InterestSettler())
        self.bank = BankService(self.gateway)
        self.ledger = LedgerService(self.gateway)
        self.matching = MatchingService(self.gateway)
        self.configuration = ConfigurationService(self.gateway)
        self.envelopes: dict[str, ExpectedEnvelope] = {}
        self.rules: dict[str, ExpectedRule] = {}
        self.profile_archived = False
        self.cycles = ExpectedCycles()
        self.counts: Counter[Any] = Counter()
        self.requests: list[Request] = []
        self.imports = 0
        # The first correct answer of the database for every rule that has ended.
        self.ended_rows: dict[str, dict[str, Any]] = {}

    @initialize(
        schedule=SCHEDULES,
        period=st.sampled_from(RatePeriod),
        rate=RATES,
        coefficient=COEFFICIENTS,
        minimum=MINIMUMS,
        budget=BUDGETS,
        days_left=st.integers(1, 20),
        # Only here, because a drawn rule would rarely run before the first week is settled.
        clock_set_back=st.sampled_from([False, False, True]),
    )
    def activate(
        self,
        schedule: Schedule,
        period: RatePeriod,
        rate: int,
        coefficient: int,
        minimum: int,
        budget: int | None,
        days_left: int,
        clock_set_back: bool,
    ) -> None:
        self.schedule, self.period = schedule, period
        self.global_rate = self.within_period(rate)
        self.next_cycle = first_cycle_after(schedule, self.now)
        new_bank = NewBank(schedule, period, self.global_rate)
        first = self.next_cycle.scheduled_for_utc_ms
        self.change(
            FormKind.ACTIVATE,
            lambda token: self.configuration.activate(token, new_bank, first),
            set(),
            {BankConfiguration: 1},
        )
        child = self.change(
            FormKind.CREATE_PROFILE,
            lambda token: self.bank.create_profile(token, "Eva"),
            set(),
            {Profile: 1, Envelope: 1},
        )
        assert child is not None
        self.profile_id, self.default = child.profile_id, child.default_envelope_id
        self.envelopes[self.default] = ExpectedEnvelope(EnvelopeSettings(DEFAULT_ENVELOPE_NAME))
        # From an empty bank, most sequences would end before a week with interest and a bonus.
        self.create_envelope()
        self.create_envelope()
        self.bonus(self.default, 100_000)
        _, lego, _ = self.envelopes
        self.create_rule(self.default, 100, 0, budget, None)
        self.create_rule(lego, coefficient, minimum, None, days_left)
        if clock_set_back:
            self.change_schedule_before_activation()

    # The model

    @property
    def now(self) -> int:
        return self.clock.now_utc_ms()

    def within_period(self, units: int) -> int:
        return min(units, self.period.max_rate_units)

    def settle(self) -> None:
        """What every new request and the tick do first, also if the request is then refused."""
        while self.next_cycle.scheduled_for_utc_ms <= self.now:
            cycle = self.next_cycle
            interest_items = 0
            for envelope_id, envelope in self.envelopes.items():
                if envelope.archived or self.profile_archived:
                    continue
                rate = self.global_rate if envelope.rate is None else envelope.rate
                interest = credit_interest(envelope.balance, rate, self.period, envelope.carry)
                self.cycles.rows.add(
                    (
                        cycle.cycle_id,
                        envelope_id,
                        envelope.balance,
                        rate,
                        interest.interest_halers,
                        interest.capped,
                        interest.carry_after,
                    )
                )
                self.counts[CompletedCycleRow] += 1
                envelope.balance += interest.interest_halers
                envelope.carry = interest.carry_after
                interest_items += interest.interest_halers > 0
            self.cycles.completed.append((cycle.scheduled_for_utc_ms, self.now))
            self.counts[CompletedCycle] += 1
            self.counts[Operation] += interest_items > 0
            self.counts[Item] += interest_items
            self.next_cycle = following_cycle(self.schedule, cycle)

    @property
    def active(self) -> list[str]:
        """Never empty: the default envelope cannot be archived."""
        return [key for key, envelope in self.envelopes.items() if not envelope.archived]

    @property
    def active_goals(self) -> list[str]:
        """Envelopes that can be archived once they are empty, or all if there is none."""
        return [key for key in self.active if key != self.default] or list(self.envelopes)

    @property
    def with_rule(self) -> list[str]:
        """Envelopes with an open rule, or all if there is none."""
        return [key for key in self.active if self.open_rules(key)] or list(self.envelopes)

    @property
    def open_or_all_rules(self) -> list[str]:
        return list(self.open_rules(*self.envelopes) or self.rules)

    @property
    def with_end(self) -> list[str]:
        """Rules that hold now and have a last day."""
        rules = self.open_rules(*self.active)
        return [
            key for key, rule in rules.items() if rule.expires_at and not rule.expired(self.now)
        ]

    def read_only(self, *envelope_ids: str) -> Refusals:
        refusals: Refusals = set()
        if self.profile_archived:
            refusals.add(ProfileArchived)
        if any(self.envelopes[envelope_id].archived for envelope_id in envelope_ids):
            refusals.add(EnvelopeArchived)
        return refusals

    def open_rules(self, *envelope_ids: str) -> dict[str, ExpectedRule]:
        return {
            rule_id: rule
            for rule_id, rule in self.rules.items()
            if rule.envelope_id in envelope_ids and rule.reason is None
        }

    def current_rule(self, envelope_id: str) -> str | None:
        """The open rule, otherwise the one created last."""
        if is_open := self.open_rules(envelope_id):
            (rule_id,) = is_open
            return rule_id
        of_envelope = [key for key, rule in self.rules.items() if rule.envelope_id == envelope_id]
        # The clock may stand still between two rules; the lower ID then decides.
        return min(of_envelope, key=lambda key: (-self.rules[key].created_at, key), default=None)

    def assess(self, rule: ExpectedRule, amount: int) -> tuple[MatchingReason, int]:
        """The rules of OPR-017 point 2 again, written apart from the code under test."""
        budget = rule.terms.budget_halers
        left = None if budget is None else budget - rule.drawn
        bonus = (amount * rule.terms.coefficient_hundredths + 50) // 100
        if rule.reason is not None:
            return MatchingReason.INACTIVE, 0
        if rule.expired(self.now):
            return MatchingReason.EXPIRED, 0
        if amount < rule.terms.min_deposit_halers:
            return MatchingReason.BELOW_MINIMUM, 0
        assert left != 0, "a rule without budget must have ended"
        if bonus == 0:
            return MatchingReason.ZERO_NO_ITEM, 0
        if left is not None and bonus > left:
            return MatchingReason.CAPPED, left
        return MatchingReason.APPLIED, bonus

    # Requests

    def attempt[Result](
        self,
        kind: FormKind,
        run: Callable[[str], Result],
        refusals: Refusals,
        new_rows: dict[Any, int],
    ) -> Result | None:
        """Run a new request; it must fail for one of `refusals`, or succeed if there are none.

        The caller has settled the model. The invariants then find anything else that was stored.
        """
        token = issue_token(kind, self.clock)
        if refusals:
            with pytest.raises(tuple(refusals)):
                run(token)
            return None
        result = run(token)
        self.counts.update(new_rows)
        self.requests.append(Request(lambda: run(token), result, self.now, self.imports))
        return result

    def change[Result](
        self,
        kind: FormKind,
        run: Callable[[str], Result],
        refusals: Refusals,
        new_rows: dict[Any, int] | None = None,
    ) -> Result | None:
        return self.attempt(kind, run, refusals, {RequestResult: 1, **(new_rows or {})})

    def post(
        self,
        kind: FormKind,
        run: Callable[[str], PostedOperation],
        refusals: Refusals,
        changes: list[Change],
    ) -> bool:
        """Return whether the operation was posted."""
        totals: Counter[str] = Counter()
        for envelope_id, _type, delta, _rule, _reason in changes:
            totals[envelope_id] += delta
        refusals = refusals | self.read_only(*totals)
        balances = [self.envelopes[key].balance + total for key, total in totals.items()]
        if any(balance < 0 for balance in balances):
            refusals.add(InsufficientFunds)
        if any(balance > MAX_MONEY_HALERS for balance in balances):
            refusals.add(MoneyLimitExceeded)

        operation = self.attempt(kind, run, refusals, {Operation: 1, Item: len(changes)})
        if operation is None:
            return False
        assert [
            (
                item.envelope_id,
                item.type,
                item.delta_halers,
                item.matching_id,
                item.matching_reason,
            )
            for item in operation.items
        ] == changes
        for envelope_id, total in totals.items():
            self.envelopes[envelope_id].balance += total
        return True

    # Time

    # Not only one number of ms: most drawn ones would be too small to reach a cycle.
    @rule(days=st.integers(1, 21), ms=st.integers(-DAY, 0))
    def advance(self, days: int, ms: int) -> None:
        self.clock.advance(days * DAY + ms)

    @rule(ms=st.sampled_from([-1, 0]))
    def advance_to_next_cycle(self, ms: int) -> None:
        """The very instant at which a cycle falls due or the last one before it."""
        self.clock.set(max(self.now, self.next_cycle.scheduled_for_utc_ms + ms))

    @rule(weeks=st.integers(1, 3))
    def pass_weeks(self, weeks: int) -> None:
        """Time with the tick running, so that later actions meet settled cycles."""
        for _ in range(weeks):
            self.advance_to_next_cycle(0)
            self.tick()

    @rule(ms=st.integers(1, 2 * DAY))
    def set_clock_back(self, ms: int) -> None:
        self.clock.set(self.now - ms)

    @rule()
    def tick(self) -> None:
        self.settle()
        self.gateway.settle_due_cycles()

    # Settings

    @rule(new=SCHEDULES)
    def change_schedule(self, new: Schedule) -> None:
        self.settle()
        seen = self.schedule
        if new != seen:
            latest = max((scheduled for scheduled, _ in self.cycles.completed), default=START)
            self.next_cycle = first_cycle_after(new, max(self.now, latest))
            self.schedule = new
        confirmed = self.next_cycle.scheduled_for_utc_ms
        self.change(
            FormKind.CHANGE_SCHEDULE,
            lambda token: self.configuration.change_schedule(token, seen, new, confirmed),
            set(),
        )

    @rule()
    def change_schedule_after_clock_set_back(self) -> None:
        """The new schedule has a time after now but before the latest cycle, which is skipped.

        TIM-010 point 5; drawn values would rarely meet in those two days.
        """
        self.pass_weeks(1)
        self.set_clock_back(2 * DAY)
        self.change_schedule(replace(self.schedule, day=self.schedule.day - 1 or 7))

    def change_schedule_before_activation(self) -> None:
        """With the clock set back, the new schedule has a time after now but before the activation.

        That time is skipped; a backup with such a next week would be refused (SCH-005 point 7).
        """
        self.clock.set(START - 2 * DAY)
        # Saturday, between that Friday and the activation on Sunday.
        self.change_schedule(replace(self.schedule, day=6))

    @rule(units=RATES)
    def change_global_rate(self, units: int) -> None:
        self.settle()
        seen, units = self.global_rate, self.within_period(units)
        confirmed = self.next_cycle.scheduled_for_utc_ms
        self.change(
            FormKind.CHANGE_GLOBAL_RATE,
            lambda token: self.configuration.change_global_rate(token, seen, units, confirmed),
            set(),
        )
        self.global_rate = units

    # 0 is a rate of its own; the weeks show what the change did.
    @rule(
        envelope_id=ACTIVE,
        units=st.sampled_from([None, 0]) | RATES,
        weeks=st.integers(0, 2),
    )
    def change_envelope_rate(self, envelope_id: str, units: int | None, weeks: int) -> None:
        self.settle()
        units = None if units is None else self.within_period(units)
        seen, seen_global = self.envelopes[envelope_id].rate, self.global_rate
        confirmed = self.next_cycle.scheduled_for_utc_ms
        refusals = self.read_only(envelope_id)
        self.change(
            FormKind.CHANGE_ENVELOPE_RATE,
            lambda token: self.bank.change_envelope_rate(
                token, envelope_id, seen, units, confirmed, seen_global_units=seen_global
            ),
            refusals,
        )
        if not refusals:
            self.envelopes[envelope_id].rate = units
        self.pass_weeks(weeks)

    # Envelopes and the child

    @precondition(lambda self: len(self.envelopes) < 4)
    @rule()
    def create_envelope(self) -> None:
        self.settle()
        settings = EnvelopeSettings("Lego")
        envelope_id = self.change(
            FormKind.CREATE_ENVELOPE,
            lambda token: self.bank.create_envelope(token, self.profile_id, settings),
            self.read_only(),
            {Envelope: 1},
        )
        if envelope_id is not None:
            self.envelopes[envelope_id] = ExpectedEnvelope(settings)

    @rule(envelope_id=ACTIVE, new=SETTINGS)
    def edit_envelope(self, envelope_id: str, new: EnvelopeSettings) -> None:
        """Items posted before keep the earlier name."""
        self.settle()
        seen = self.envelopes[envelope_id].settings
        refusals = self.read_only(envelope_id)
        self.change(
            FormKind.EDIT_ENVELOPE,
            lambda token: self.bank.edit_envelope(token, envelope_id, seen=seen, settings=new),
            refusals,
        )
        if not refusals:
            self.envelopes[envelope_id].settings = new

    def end_rules(self, rules: dict[str, ExpectedRule], reason: TerminationReason) -> None:
        for each in rules.values():
            each.reason = TerminationReason.EXPIRED if each.expired(self.now) else reason

    @rule(envelope_id=TO_ARCHIVE, empty_first=EMPTY_FIRST, restore=st.booleans())
    def archive_envelope(self, envelope_id: str, empty_first: bool, restore: bool) -> None:
        self.settle()
        if empty_first and self.envelopes[envelope_id].balance:
            self.withdraw(envelope_id, 1, 1)
        refusals = self.read_only(envelope_id)
        if envelope_id == self.default:
            refusals.add(DefaultEnvelopeProtected)
        if self.envelopes[envelope_id].balance:
            refusals.add(BalanceNotZero)
        rules = self.open_rules(envelope_id)
        self.change(
            FormKind.ARCHIVE_ENVELOPE,
            lambda token: self.bank.archive_envelope(token, envelope_id, frozenset(rules)),
            refusals,
        )
        if not refusals:
            self.envelopes[envelope_id].archived = True
            self.end_rules(rules, TerminationReason.ARCHIVED_ENVELOPE)
            if restore:
                self.restore_envelope(envelope_id)

    @property
    def put_away(self) -> list[str]:
        return [key for key, envelope in self.envelopes.items() if envelope.archived]

    @precondition(lambda self: self.put_away)
    @rule(envelope_id=_known("put_away"))
    def restore_envelope(self, envelope_id: str) -> None:
        self.settle()
        refusals = self.read_only()
        self.change(
            FormKind.RESTORE_ENVELOPE,
            lambda token: self.bank.restore_envelope(token, envelope_id),
            refusals,
        )
        if not refusals:
            self.envelopes[envelope_id].archived = False

    # Not from the start: an archived child refuses nearly everything.
    @precondition(lambda self: self.profile_archived or len(self.requests) >= 10)
    @rule(empty_first=EMPTY_FIRST, restore=st.booleans())
    def archive_profile(self, empty_first: bool, restore: bool) -> None:
        self.settle()
        if empty_first:
            for envelope_id, envelope in self.envelopes.items():
                if envelope.balance:
                    self.withdraw(envelope_id, 1, 1)
        refusals = self.read_only()
        if any(envelope.balance for envelope in self.envelopes.values()):
            refusals.add(BalanceNotZero)
        rules = self.open_rules(*self.envelopes)
        self.change(
            FormKind.ARCHIVE_PROFILE,
            lambda token: self.bank.archive_profile(token, self.profile_id, frozenset(rules)),
            refusals,
        )
        if not refusals:
            self.profile_archived = True
            self.end_rules(rules, TerminationReason.ARCHIVED_PROFILE)
            if restore:
                self.restore_profile()

    @precondition(lambda self: self.profile_archived)
    @rule()
    def restore_profile(self) -> None:
        self.settle()
        self.change(
            FormKind.RESTORE_PROFILE,
            lambda token: self.bank.restore_profile(token, self.profile_id),
            set(),
        )
        self.profile_archived = False

    # Matching rules

    def last_day(self, days_left: int | None) -> date | None:
        if days_left is None:
            return None
        today = utc_ms_to_datetime(self.now).astimezone(ZoneInfo(self.schedule.zone_id)).date()
        return today + timedelta(days=days_left)

    def end_of(self, last_day: date | None) -> int | None:
        return None if last_day is None else end_of_day(last_day, self.schedule.zone_id)

    @rule(
        envelope_id=ENVELOPES,
        coefficient=COEFFICIENTS,
        minimum=MINIMUMS,
        budget=BUDGETS,
        days_left=DAYS_LEFT,
    )
    def create_rule(
        self,
        envelope_id: str,
        coefficient: int,
        minimum: int,
        budget: int | None,
        days_left: int | None,
    ) -> None:
        self.settle()
        terms = MatchingTerms(coefficient, minimum, budget, self.last_day(days_left))
        expires_at = self.end_of(terms.expires_date)
        refusals = self.read_only(envelope_id)
        before = self.open_rules(envelope_id)
        if any(not each.expired(self.now) for each in before.values()):
            refusals.add(MatchingAlreadyActive)
        if expires_at is not None and expires_at <= self.now:
            refusals.add(EndNotInFuture)
        rule_id = self.change(
            FormKind.CREATE_MATCHING,
            lambda token: self.matching.create(token, envelope_id, terms),
            refusals,
            {MatchingRule: 1},
        )
        if rule_id is not None:
            self.end_rules(before, TerminationReason.EXPIRED)
            self.rules[rule_id] = ExpectedRule(envelope_id, terms, expires_at, self.now)

    @precondition(lambda self: self.rules)
    @rule(
        rule_id=RULES,
        coefficient=COEFFICIENTS,
        budget=BUDGETS | st.just("drawn"),
        days_left=DAYS_LEFT | st.just("same"),
    )
    def edit_rule(
        self,
        rule_id: str,
        coefficient: int,
        budget: int | str | None,
        days_left: int | str | None,
    ) -> None:
        self.settle()
        edited = self.rules[rule_id]
        seen_terms, seen_drawn = edited.terms, edited.drawn
        if isinstance(budget, str):
            budget = edited.drawn or None
        last_day = (
            seen_terms.expires_date if isinstance(days_left, str) else self.last_day(days_left)
        )
        terms = replace(
            seen_terms,
            coefficient_hundredths=coefficient,
            budget_halers=budget,
            expires_date=last_day,
        )
        expires_at = edited.expires_at
        refusals = self.read_only(edited.envelope_id)
        if edited.reason is not None or edited.expired(self.now):
            refusals.add(MatchingEnded)
        if last_day != seen_terms.expires_date:
            expires_at = self.end_of(last_day)
            if expires_at is not None and expires_at <= self.now:
                refusals.add(EndNotInFuture)
        if budget is not None and budget < edited.drawn:
            refusals.add(BudgetBelowDrawdown)
        self.change(
            FormKind.EDIT_MATCHING,
            lambda token: self.matching.edit(token, rule_id, seen_terms, seen_drawn, terms),
            refusals,
        )
        if not refusals:
            edited.terms, edited.expires_at = terms, expires_at
            if budget == edited.drawn:
                edited.reason = TerminationReason.EXHAUSTED

    @precondition(lambda self: self.with_end)
    @rule(rule_id=_known("with_end"), coefficient=COEFFICIENTS)
    def edit_rule_after_a_change_of_zone(self, rule_id: str, coefficient: int) -> None:
        """The stored end stays, although the same day now ends at another instant (OPR-013)."""
        zone = "Europe/Prague"
        if self.schedule.zone_id == zone:
            zone = "America/New_York"
        self.change_schedule(replace(self.schedule, zone_id=zone))
        self.edit_rule(rule_id, coefficient, None, "same")

    @precondition(lambda self: self.rules)
    @rule(rule_id=RULES)
    def end_rule(self, rule_id: str) -> None:
        self.settle()
        ended = self.rules[rule_id]
        refusals = self.read_only(ended.envelope_id)
        if ended.reason is not None:
            refusals.add(MatchingEnded)
        self.change(
            FormKind.END_MATCHING, lambda token: self.matching.end(token, rule_id), refusals
        )
        if not refusals:
            self.end_rules({rule_id: ended}, TerminationReason.DISABLED_BY_PARENT)

    # Operations

    @rule(parts=st.dictionaries(WITH_RULE, AMOUNTS, max_size=2), rest=st.integers(0, 100_000))
    def deposit(self, parts: dict[str, int], rest: int) -> None:
        """`rest` goes to the default envelope."""
        self.settle()
        amounts = dict(parts)
        if rest or not amounts:
            rest = rest or 1
            amounts[self.default] = amounts.get(self.default, 0) + rest
        confirmed: list[DepositLine] = []
        changes: list[Change] = []
        bonuses: dict[str, tuple[MatchingReason, int]] = {}
        for envelope_id, amount in amounts.items():
            rule_id = self.current_rule(envelope_id)
            reason, bonus = None, 0
            if rule_id is not None:
                reason, bonus = bonuses[rule_id] = self.assess(self.rules[rule_id], amount)
            remainder = rest if envelope_id == self.default else 0
            confirmed.append(DepositLine(envelope_id, amount, remainder, bonus))
            changes.append((envelope_id, ItemType.CHILD_DEPOSIT, amount, rule_id, reason))
            if bonus:
                changes.append((envelope_id, ItemType.MATCHING, bonus, rule_id, None))
        total = sum(amounts.values())
        refusals: Refusals = {AmountOutOfRangeError} if total > MAX_MONEY_HALERS else set()
        posted = self.post(
            FormKind.DEPOSIT,
            lambda token: self.ledger.deposit(
                token,
                self.profile_id,
                total,
                [DepositPart(envelope_id, amount) for envelope_id, amount in parts.items()],
                "",
                confirmed,
            ),
            refusals,
            changes,
        )
        if not posted:
            return
        for rule_id, (reason, bonus) in bonuses.items():
            matched = self.rules[rule_id]
            matched.drawn += bonus
            if reason is MatchingReason.EXPIRED:
                matched.reason = TerminationReason.EXPIRED
            elif matched.reason is None and matched.drawn == matched.terms.budget_halers:
                matched.reason = TerminationReason.EXHAUSTED

    @rule(envelope_id=WITH_RULE, amount=st.integers(1, 40) | st.integers(1, 20_000))
    def deposit_to_one(self, envelope_id: str, amount: int) -> None:
        """Rarely refused, so that rules pay bonuses and use up their budgets."""
        self.deposit({envelope_id: amount}, 0)

    @precondition(lambda self: self.rules)
    @rule(rule_id=RULES, ms=st.sampled_from([-1, 0]), amount=st.integers(1, 20_000))
    def deposit_at_the_end_of_a_rule(self, rule_id: str, ms: int, amount: int) -> None:
        """At the first instant after the rule or the last one before it (OPR-013)."""
        expires_at = self.rules[rule_id].expires_at
        if expires_at is not None:
            self.clock.set(max(self.now, expires_at + ms))
        self.deposit({self.rules[rule_id].envelope_id: amount}, 0)

    @rule(envelope_id=ACTIVE, amount=AMOUNTS)
    def bonus(self, envelope_id: str, amount: int) -> None:
        self.settle()
        self.post(
            FormKind.BONUS,
            lambda token: self.ledger.bonus(token, envelope_id, amount, ""),
            set(),
            [(envelope_id, ItemType.PARENT_BONUS, amount, None, None)],
        )

    def share_of(self, envelope_id: str, share: int | None) -> int:
        return self.envelopes[envelope_id].balance // share if share else 0

    @rule(envelope_id=ACTIVE, amount=AMOUNTS, share=SHARES)
    def withdraw(self, envelope_id: str, amount: int, share: int | None) -> None:
        self.settle()
        amount = self.share_of(envelope_id, share) or amount
        self.post(
            FormKind.WITHDRAWAL,
            lambda token: self.ledger.withdraw(token, envelope_id, amount, ""),
            set(),
            [(envelope_id, ItemType.WITHDRAWAL, -amount, None, None)],
        )

    @rule(
        source_id=ACTIVE,
        target_id=ACTIVE,
        to_itself=st.sampled_from([False, False, True]),
        amount=AMOUNTS,
        share=SHARES,
    )
    def transfer(
        self, source_id: str, target_id: str, to_itself: bool, amount: int, share: int | None
    ) -> None:
        self.settle()
        others = [key for key in self.active if key != source_id]
        # Otherwise most transfers would have equal sides and be refused.
        if target_id == source_id and others and not to_itself:
            target_id = others[0]
        amount = self.share_of(source_id, share) or amount
        self.post(
            FormKind.TRANSFER,
            lambda token: self.ledger.transfer(token, source_id, target_id, amount),
            {InvalidTransfer} if source_id == target_id else set(),
            [
                (source_id, ItemType.TRANSFER, -amount, None, None),
                (target_id, ItemType.TRANSFER, amount, None, None),
            ],
        )

    @rule(
        envelope_id=ENVELOPES,
        delta=AMOUNTS | AMOUNTS.map(lambda amount: -amount),
        share=SHARES,
        category=st.sampled_from(CorrectionCategory),
    )
    def correct(
        self, envelope_id: str, delta: int, share: int | None, category: CorrectionCategory
    ) -> None:
        self.settle()
        delta = -self.share_of(envelope_id, share) or delta
        self.post(
            FormKind.CORRECTION,
            lambda token: self.ledger.correct(token, envelope_id, delta, category, ""),
            set(),
            [(envelope_id, ItemType.CORRECTION, delta, None, None)],
        )

    @rule(request=_known("requests"), when_due=st.booleans())
    def repeat(self, request: Request, when_due: bool) -> None:
        """A used token gives its first result and settles nothing, or is refused (TIM-018).

        It is refused after 30 days and after an import.
        """
        if when_due:
            self.advance_to_next_cycle(0)
        if self.now - request.issued_at > TOKEN_LIFE or request.imports < self.imports:
            with pytest.raises(InvalidRequestToken):
                request.run()
        else:
            assert request.run() == request.result

    # Export and import

    def export(self) -> BankData:
        """The bank as another server reads it from a backup, after every check."""
        bank = self.gateway.capture_bank()
        check_bank(bank)
        data = write_bank(bank)
        document = json.loads(data)
        VALIDATOR.validate(document)
        assert domain_checks(document) == []
        candidate = read_bank(data)
        assert candidate == bank
        return candidate

    @rule(when_due=st.booleans(), weeks=st.integers(0, 2), amount=st.integers(1, 20_000))
    def export_and_import(self, when_due: bool, weeks: int, amount: int) -> None:
        """Later weeks and deposits, here and in other rules, are as without the import."""
        if when_due:
            self.advance_to_next_cycle(0)
        candidate = self.export()
        with (
            TemporaryDirectory() as directory,
            # A real one needs committed data; test_replace_bank.py covers it.
            patch("persistence.gateway.take_snapshot", return_value=Path(directory, "unused")),
        ):
            result = self.gateway.replace_bank(
                issue_token(FormKind.IMPORT_BANK, self.clock),
                candidate,
                seen_sequence=self.gateway.last_sequence(),
                snapshot_dir=Path(directory),
            )
        assert result == StartupResult(StartupStatus.PASSED)
        self.imports += 1
        self.counts[RequestResult] = 0
        # What was due in the backup is settled at once.
        self.settle()
        self.pass_weeks(weeks)
        self.deposit({self.with_rule[0]: amount}, 0)

    @rule()
    def import_after_a_skipped_day(self) -> None:
        """The stored next week is kept: a new calculation would find an earlier one (SPR-021).

        The new day of the schedule has passed since the last week, which drawn values rarely give.
        """
        self.pass_weeks(1)
        self.clock.advance(2 * DAY)
        self.change_schedule(replace(self.schedule, day=self.schedule.day % 7 + 1))
        self.export_and_import(when_due=False, weeks=1, amount=1)

    # What holds after every action

    @invariant()
    def nothing_else_is_stored(self) -> None:
        assert {model: model.objects.count() for model in TABLES} == {
            model: self.counts[model] for model in TABLES
        }

    @invariant()
    def balances_match_the_model(self) -> None:
        sums = Item.objects.values_list("envelope_id").annotate(Sum("balance_delta_halers"))
        stored = dict(sums)
        for envelope_id, envelope in self.envelopes.items():
            assert stored.get(envelope_id, 0) == envelope.balance
            assert 0 <= envelope.balance <= MAX_MONEY_HALERS

    @invariant()
    def cycles_only_go_forward(self) -> None:
        completed = list(
            CompletedCycle.objects.order_by("scheduled_for").values_list(
                "scheduled_for", "actual_processed_at_utc_ms"
            )
        )
        # The model has them in the order of settlement, so equal lists prove that order.
        assert completed == self.cycles.completed
        assert all(earlier < later for (earlier, _), (later, _) in pairwise(completed))
        configuration = BankStore().configuration()
        assert configuration is not None
        assert configuration.schedule == self.schedule
        assert configuration.global_rate_units == self.global_rate
        assert configuration.next_cycle == self.next_cycle
        if completed:
            assert configuration.next_cycle.scheduled_for_utc_ms > completed[-1][0]

    @invariant()
    def interest_follows_from_the_rows(self) -> None:
        carries: dict[str, int] = {}
        rows = list(CompletedCycleRow.objects.order_by("cycle__scheduled_for"))
        for row in rows:
            interest = credit_interest(
                row.base_halers, row.rate_units, self.period, carries.get(row.envelope_id, 0)
            )
            assert (row.interest_halers, row.capped, row.carry_after) == (
                interest.interest_halers,
                interest.capped,
                interest.carry_after,
            )
            carries[row.envelope_id] = row.carry_after
        # With the balances of the model as bases, also in cycles that paid nothing.
        assert {
            (
                row.cycle_id,
                row.envelope_id,
                row.base_halers,
                row.rate_units,
                row.interest_halers,
                row.capped,
                row.carry_after,
            )
            for row in rows
        } == self.cycles.rows

        items = list(Item.objects.select_related("operation"))
        interest_items = [item for item in items if item.type == "INTEREST"]
        assert Counter(
            (item.cycle_id, item.child_id, item.envelope_id, item.balance_delta_halers)
            for item in interest_items
        ) == Counter(
            (row.cycle_id, row.child_id, row.envelope_id, row.interest_halers)
            for row in rows
            if row.interest_halers
        )
        bases = {(row.cycle_id, row.envelope_id): row.base_halers for row in rows}
        for item in interest_items:
            assert item.operation_id == f"interest:{item.cycle_id}"
            assert bases[item.cycle_id or "", item.envelope_id] == sum(
                earlier.balance_delta_halers
                for earlier in items
                if earlier.envelope_id == item.envelope_id
                and earlier.operation.operation_sequence < item.operation.operation_sequence
            )

    @invariant()
    def bonuses_stay_within_the_rules(self) -> None:
        rows = {row["matching_id"]: row for row in MatchingRule.objects.values()}
        drawn: Counter[str | None] = Counter()
        bonus_sources: Counter[tuple[str | None, str | None, str, str]] = Counter()
        deposits: Counter[tuple[str | None, str | None, str, str]] = Counter()
        for item in Item.objects.exclude(matching_id=None):
            if item.type == "MATCHING":
                drawn[item.matching_id] += item.balance_delta_halers
                source = item.source_deposit_item_id
                bonus_sources[source, item.matching_id, item.envelope_id, item.operation_id] += 1
            elif item.matching_reason in ("applied", "capped"):
                deposits[item.item_id, item.matching_id, item.envelope_id, item.operation_id] += 1
        assert bonus_sources == deposits

        for rule_id, expected in self.rules.items():
            row = rows[rule_id]
            reason = expected.reason and expected.reason.value
            assert (drawn[rule_id], row["termination_reason"]) == (expected.drawn, reason)
            assert (row["expires_date"], row["expires_at_utc_ms"]) == (
                expected.terms.expires_date,
                expected.expires_at,
            )
            budget = row["total_budget_halers"]
            assert budget == expected.terms.budget_halers
            assert budget is None or drawn[rule_id] <= budget
            if reason is not None:
                assert self.ended_rows.setdefault(rule_id, row) == row

    def teardown(self) -> None:
        assert run_startup_check() == StartupResult(StartupStatus.PASSED)
        if not self.envelopes:
            return  # The activation failed, which is the error to report.
        candidate = self.export()
        # Row by row, because reading and storing could make the same mistake.
        before = bank_rows()
        with transaction.atomic():
            clear_bank()
            assert not any(bank_rows().values())
            store_bank(candidate)
        assert bank_rows() == before
        assert load_bank() == candidate
        assert run_startup_check() == StartupResult(StartupStatus.PASSED)
        self.nothing_else_is_stored()
        self.balances_match_the_model()
        self.cycles_only_go_forward()
        self.interest_follows_from_the_rows()
        self.bonuses_stay_within_the_rules()


class InterestPropertiesTest(TestCase):
    @pytest.fixture(autouse=True)
    def _restore_startup_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # So that no other test finds a passed check.
        monkeypatch.setattr(startup, "_passed_in_this_process", False)

    def test_tim_003_tim_010_tim_024_opr_016_random_weeks_pay_exactly_once(self) -> None:
        run_state_machine_as_test(
            InterestMachine,
            settings=settings(max_examples=50, stateful_step_count=30, deadline=None),
        )
