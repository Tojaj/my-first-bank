"""Rules for creating, editing and ending matching rules (issue #86), without a database."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, time
from typing import Any

import pytest

from domain.bank_store import BankConfiguration, EnvelopeSettings
from domain.errors import (
    AmountOutOfRangeError,
    BankNotActivated,
    BudgetBelowDrawdown,
    CoefficientOutOfRange,
    DomainError,
    EndNotInFuture,
    EnvelopeArchived,
    MatchingAlreadyActive,
    MatchingEnded,
    ProfileArchived,
    SummaryChanged,
    UnknownId,
)
from domain.gateway import Change, WriteContext
from domain.interest import RatePeriod
from domain.matching import MatchingRule, MatchingTerms, TerminationReason
from domain.matching_rules import MatchingService
from domain.requests import FormKind
from domain.schedule import Schedule, first_cycle_after
from tests.unit.test_bank import FakeBank

# In Prague: Sunday 2026-10-18 at 15:00, and the ends of that day and of 2026-10-31.
NOW = 1_792_328_400_000
END_OF_TODAY = 1_792_360_800_000
END_OF_OCTOBER = 1_793_487_600_000

TODAY = date(2026, 10, 18)
OCTOBER = date(2026, 10, 31)
TERMS = MatchingTerms(50, 1_000, 100_000, OCTOBER)


class RuleBank(FakeBank):
    """An activated bank in Prague with Eva, her envelope and a clock that the test can set."""

    def __init__(self) -> None:
        super().__init__()
        self.now = NOW
        self.zone = "Europe/Prague"
        self.matching: dict[str, MatchingRule] = {}
        self.add_envelope(self.add_profile("Eva"), EnvelopeSettings("Lego"))

    def configuration(self) -> BankConfiguration | None:
        if not self.activated:
            return None
        schedule = Schedule(self.zone, 7, time(12, 0))
        return BankConfiguration(
            schedule, RatePeriod.WEEK, 20, NOW, first_cycle_after(schedule, NOW)
        )

    def matching_rule(self, matching_id: str) -> MatchingRule:
        if matching_id not in self.matching:
            raise UnknownId(unknown_id=matching_id)
        return self.matching[matching_id]

    def current_rule(self, envelope_id: str) -> MatchingRule | None:
        rules = [rule for rule in self.matching.values() if rule.envelope_id == envelope_id]
        rules.sort(key=lambda rule: rule.termination_reason is None)
        return rules[-1] if rules else None

    def add_rule(
        self,
        envelope_id: str,
        terms: MatchingTerms,
        expires_at_utc_ms: int | None,
        now_utc_ms: int,
    ) -> str:
        assert now_utc_ms == self.now
        current = self.current_rule(envelope_id)
        assert current is None or current.termination_reason is not None
        matching_id = f"rule {len(self.matching) + 1}"
        self.matching[matching_id] = MatchingRule(
            matching_id, envelope_id, terms, expires_at_utc_ms, 0, None
        )
        return matching_id

    def update_rule(
        self, matching_id: str, terms: MatchingTerms, expires_at_utc_ms: int | None
    ) -> None:
        self.set(matching_id, terms=terms, expires_at_utc_ms=expires_at_utc_ms)

    def end_rule(self, matching_id: str, reason: TerminationReason, now_utc_ms: int) -> None:
        assert self.matching[matching_id].termination_reason is None
        self.set(matching_id, termination_reason=reason)
        self.ended[matching_id] = (reason, now_utc_ms)

    def set(self, matching_id: str, **fields: Any) -> None:
        self.matching[matching_id] = replace(self.matching[matching_id], **fields)

    def execute_change(self, kind: FormKind, token: str, change: Change) -> dict[str, Any]:
        self.requests.append((kind, token))
        return change(WriteContext(now_utc_ms=self.now, ledger=self, bank=self))


type Action = Callable[[MatchingService], object]


def create(terms: MatchingTerms = TERMS) -> Action:
    return lambda service: service.create("t", "envelope 1", terms)


def edit(terms: MatchingTerms, seen: MatchingTerms = TERMS, drawn: int = 0) -> Action:
    return lambda service: service.edit("t", "rule 1", seen, drawn, terms)


def end(service: MatchingService) -> None:
    service.end("t", "rule 1")


@pytest.fixture
def empty() -> RuleBank:
    return RuleBank()


@pytest.fixture
def bank(empty: RuleBank) -> RuleBank:
    """The bank with the active rule 1."""
    create()(MatchingService(empty))
    return empty


def refuse(bank: RuleBank, action: Action, error: type[DomainError]) -> Any:
    """Check that the action raises `error` and changes nothing; return the error."""
    before = (dict(bank.matching), dict(bank.ended))
    with pytest.raises(error) as raised:
        action(MatchingService(bank))
    assert (bank.matching, bank.ended) == before
    return raised.value


def test_opr_021_new_rule_is_active_with_nothing_drawn(empty: RuleBank):
    assert MatchingService(empty).create("t", "envelope 1", TERMS) == "rule 1"
    assert empty.matching == {
        "rule 1": MatchingRule("rule 1", "envelope 1", TERMS, END_OF_OCTOBER, 0, None)
    }


def test_tim_018_each_matching_form_has_its_own_kind(empty: RuleBank):
    service = MatchingService(empty)
    service.create("a", "envelope 1", TERMS)
    service.edit("b", "rule 1", TERMS, 0, TERMS)
    service.end("c", "rule 1")
    assert empty.requests == [
        (FormKind.CREATE_MATCHING, "a"),
        (FormKind.EDIT_MATCHING, "b"),
        (FormKind.END_MATCHING, "c"),
    ]


def test_opr_014_rule_without_limits(empty: RuleBank):
    create(MatchingTerms(50))(MatchingService(empty))
    assert empty.matching["rule 1"].terms == MatchingTerms(50, 0, None, None)
    assert empty.matching["rule 1"].expires_at_utc_ms is None


@pytest.mark.parametrize(
    ("terms", "error"),
    [
        (replace(TERMS, coefficient_hundredths=0), CoefficientOutOfRange),
        (replace(TERMS, min_deposit_halers=-1), AmountOutOfRangeError),
        (replace(TERMS, budget_halers=0), AmountOutOfRangeError),
    ],
)
def test_opr_014_invalid_terms_are_refused(
    empty: RuleBank, terms: MatchingTerms, error: type[DomainError]
):
    refuse(empty, create(terms), error)
    create()(MatchingService(empty))
    refuse(empty, edit(terms), error)


def test_opr_020_new_end_must_be_in_the_future(empty: RuleBank):
    today = replace(TERMS, expires_date=TODAY)
    yesterday = replace(TERMS, expires_date=date(2026, 10, 17))
    refuse(empty, create(yesterday), EndNotInFuture)
    empty.now = END_OF_TODAY
    assert refuse(empty, create(today), EndNotInFuture).expires_at_utc_ms == END_OF_TODAY
    empty.now = END_OF_TODAY - 1
    create(today)(MatchingService(empty))
    assert empty.matching["rule 1"].expires_at_utc_ms == END_OF_TODAY


def test_opr_020_edited_end_must_be_in_the_future(bank: RuleBank):
    refuse(bank, edit(replace(TERMS, expires_date=date(2026, 10, 17))), EndNotInFuture)
    edit(replace(TERMS, expires_date=TODAY))(MatchingService(bank))
    assert bank.matching["rule 1"].expires_at_utc_ms == END_OF_TODAY


def test_spr_029_no_rule_before_activation(empty: RuleBank):
    empty.activated = False
    refuse(empty, create(), BankNotActivated)


def test_opr_021_active_rule_blocks_another(bank: RuleBank):
    bank.now = END_OF_OCTOBER - 1
    another = create(MatchingTerms(10))
    assert refuse(bank, another, MatchingAlreadyActive).matching_id == "rule 1"


def test_opr_021_expired_rule_is_ended_by_a_new_one(bank: RuleBank):
    bank.now = END_OF_OCTOBER
    # Refused for its own reason, so the old rule stays as it is.
    refuse(bank, create(MatchingTerms(0)), CoefficientOutOfRange)
    assert MatchingService(bank).create("t", "envelope 1", MatchingTerms(10)) == "rule 2"
    assert bank.ended == {"rule 1": (TerminationReason.EXPIRED, END_OF_OCTOBER)}
    assert bank.matching["rule 1"].terms == TERMS


def test_opr_021_ended_rule_keeps_its_reason_after_a_new_one(bank: RuleBank):
    end(MatchingService(bank))
    bank.now = END_OF_OCTOBER
    create(MatchingTerms(10))(MatchingService(bank))
    assert bank.ended == {"rule 1": (TerminationReason.DISABLED_BY_PARENT, NOW)}
    assert bank.matching["rule 2"].termination_reason is None


def test_opr_018_edit_keeps_identity_and_drawdown(bank: RuleBank):
    bank.set("rule 1", drawn_halers=50_000)
    terms = MatchingTerms(200, 0, 150_000, None)
    edit(terms, drawn=50_000)(MatchingService(bank))
    assert bank.matching == {
        "rule 1": MatchingRule("rule 1", "envelope 1", terms, None, 50_000, None)
    }


@pytest.mark.parametrize("budget", [50_001, None])
def test_opr_018_budget_above_drawdown_keeps_the_rule_active(bank: RuleBank, budget: int | None):
    bank.set("rule 1", drawn_halers=50_000)
    edit(replace(TERMS, budget_halers=budget), drawn=50_000)(MatchingService(bank))
    assert bank.matching["rule 1"].terms.budget_halers == budget
    assert bank.ended == {}


def test_opr_018_budget_below_drawdown_is_refused(bank: RuleBank):
    bank.set("rule 1", drawn_halers=50_000)
    below = edit(replace(TERMS, budget_halers=49_999), drawn=50_000)
    assert refuse(bank, below, BudgetBelowDrawdown).drawn_halers == 50_000


def test_opr_018_budget_equal_to_drawdown_exhausts_the_rule(bank: RuleBank):
    bank.set("rule 1", drawn_halers=50_000)
    edit(replace(TERMS, budget_halers=50_000), drawn=50_000)(MatchingService(bank))
    assert bank.matching["rule 1"].terms.budget_halers == 50_000
    assert bank.ended == {"rule 1": (TerminationReason.EXHAUSTED, NOW)}


def test_opr_013_unchanged_date_keeps_the_end(bank: RuleBank):
    bank.zone = "America/New_York"
    edited = replace(TERMS, coefficient_hundredths=70)
    edit(edited)(MatchingService(bank))
    assert bank.matching["rule 1"].terms == edited
    assert bank.matching["rule 1"].expires_at_utc_ms == END_OF_OCTOBER

    edit(replace(edited, expires_date=TODAY), seen=edited)(MatchingService(bank))
    # Midnight in New York is 04:00 UTC.
    assert bank.matching["rule 1"].expires_at_utc_ms == 1_792_382_400_000


@pytest.mark.parametrize(
    "current", [{"terms": replace(TERMS, min_deposit_halers=0)}, {"drawn_halers": 1}]
)
def test_opr_029_changed_rule_needs_new_confirmation(bank: RuleBank, current: dict[str, Any]):
    bank.set("rule 1", **current)
    changed = refuse(bank, edit(replace(TERMS, budget_halers=1)), SummaryChanged)
    assert changed.current == bank.matching["rule 1"]


def test_opr_019_end_by_parent(bank: RuleBank):
    bank.now = END_OF_OCTOBER - 1
    end(MatchingService(bank))
    assert bank.ended == {"rule 1": (TerminationReason.DISABLED_BY_PARENT, END_OF_OCTOBER - 1)}


def test_opr_019_end_after_expiry_is_recorded_as_expired(bank: RuleBank):
    bank.now = END_OF_OCTOBER
    end(MatchingService(bank))
    assert bank.ended == {"rule 1": (TerminationReason.EXPIRED, END_OF_OCTOBER)}


@pytest.mark.parametrize("reason", TerminationReason)
def test_opr_019_ended_rule_is_final(bank: RuleBank, reason: TerminationReason):
    bank.set("rule 1", termination_reason=reason)
    # Its end passes too, which changes nothing about the recorded reason.
    bank.now = END_OF_OCTOBER
    for action in (edit(MatchingTerms(10)), end):
        error = refuse(bank, action, MatchingEnded)
        assert (error.matching_id, error.reason) == ("rule 1", reason)


def test_opr_018_expired_rule_is_not_edited(bank: RuleBank):
    bank.now = END_OF_OCTOBER
    # Said before the changed values: a new confirmation would not help.
    bank.set("rule 1", drawn_halers=1)
    error = refuse(bank, edit(MatchingTerms(10)), MatchingEnded)
    assert error.reason is TerminationReason.EXPIRED


@pytest.mark.parametrize("action", [create(), edit(MatchingTerms(10)), end])
def test_opr_024_archived_envelope_has_no_matching_changes(bank: RuleBank, action: Action):
    bank.change("envelope 1", archived=True)
    assert refuse(bank, action, EnvelopeArchived).envelope_id == "envelope 1"
    bank.change("envelope 1", profile_archived=True)
    assert refuse(bank, action, ProfileArchived).profile_id == "profile 1"


def test_dat_010_unknown_ids_are_refused(empty: RuleBank):
    assert refuse(empty, end, UnknownId).unknown_id == "rule 1"
    refuse(empty, edit(TERMS), UnknownId)
    unknown = refuse(empty, lambda service: service.create("t", "x", TERMS), UnknownId)
    assert unknown.unknown_id == "x"
