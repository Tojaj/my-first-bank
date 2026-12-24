"""Rules for creating and editing profiles and envelopes (issue #41), without a database."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, time
from typing import Any

import pytest

from domain.bank import BankService, NewProfile
from domain.bank_store import (
    BankConfiguration,
    EnvelopeSettings,
    OpenRule,
    ProfileState,
)
from domain.errors import (
    AmountOutOfRangeError,
    BalanceNotZero,
    BankNotActivated,
    ControlCharacterError,
    DefaultEnvelopeProtected,
    DomainError,
    EnvelopeArchived,
    NotArchived,
    ProfileArchived,
    RateOutOfRange,
    SummaryChanged,
    TextLengthError,
    UnknownId,
)
from domain.gateway import Change, Plan, WriteContext
from domain.interest import RatePeriod
from domain.ledger import EnvelopeState, PostedOperation
from domain.matching import MatchingRule, MatchingTerms, TerminationReason
from domain.requests import FormKind
from domain.schedule import NextCycle, Schedule

LEGO = EnvelopeSettings("Lego", "Castle", 50_000)
NOW = 1_000
CYCLE = NextCycle(date(1970, 1, 4), time(18, 0), 2_000, "Europe/Prague", 3600)
CONFIGURATION = BankConfiguration(
    schedule=Schedule("Europe/Prague", 7, time(18, 0)),
    rate_period=RatePeriod.WEEK,
    global_rate_units=100,
    activated_at_utc_ms=1,
    next_cycle=CYCLE,
)


class FakeBank:
    """`BankStore`, `LedgerView` and `WriteGateway` over dictionaries."""

    def __init__(self) -> None:
        self.activated = True
        self.profiles: dict[str, ProfileState] = {}
        self.settings: dict[str, EnvelopeSettings] = {}
        self.stored: BankConfiguration | None = None
        # Individual rates, by envelope.
        self.rates: dict[str, int | None] = {}
        self.envelopes: dict[str, EnvelopeState] = {}
        # Rules that have not ended, by envelope.
        self.rules: dict[str, OpenRule] = {}
        self.ended: dict[str, tuple[TerminationReason, int]] = {}
        self.requests: list[tuple[FormKind, str]] = []

    def is_activated(self) -> bool:
        return self.activated

    def configuration(self) -> BankConfiguration | None:
        return self.stored

    def add_configuration(self, configuration: BankConfiguration) -> None:
        raise NotImplementedError

    def latest_completed_cycle_utc_ms(self) -> int | None:
        raise NotImplementedError

    def update_schedule(self, schedule: Schedule, next_cycle: NextCycle) -> None:
        raise NotImplementedError

    def set_global_rate(self, units: int) -> None:
        assert self.stored is not None
        self.stored = replace(self.stored, global_rate_units=units)

    def envelope_rate(self, envelope_id: str) -> int | None:
        return self.rates.get(envelope_id)

    def set_envelope_rate(self, envelope_id: str, units: int | None) -> None:
        self.rates[envelope_id] = units

    def profile(self, profile_id: str) -> ProfileState:
        if profile_id not in self.profiles:
            raise UnknownId(unknown_id=profile_id)
        return self.profiles[profile_id]

    def envelope_settings(self, envelope_id: str) -> EnvelopeSettings:
        return self.settings[envelope_id]

    def add_profile(self, name: str) -> str:
        profile_id = f"profile {len(self.profiles) + 1}"
        self.profiles[profile_id] = ProfileState(profile_id, name, archived=False)
        return profile_id

    def add_envelope(
        self, profile_id: str, settings: EnvelopeSettings, *, is_default: bool = False
    ) -> str:
        envelope_id = f"envelope {len(self.envelopes) + 1}"
        self.settings[envelope_id] = settings
        self.envelopes[envelope_id] = EnvelopeState(
            envelope_id, profile_id, settings.name, is_default, False, False, 0
        )
        return envelope_id

    def rename_profile(self, profile_id: str, name: str) -> None:
        self.profiles[profile_id] = replace(self.profiles[profile_id], name=name)

    def update_envelope(self, envelope_id: str, settings: EnvelopeSettings) -> None:
        self.settings[envelope_id] = settings

    def envelope_ids(self, profile_id: str) -> list[str]:
        return [e.id for e in self.envelopes.values() if e.profile_id == profile_id]

    def set_profile_archived(self, profile_id: str, *, archived: bool) -> None:
        self.profiles[profile_id] = replace(self.profiles[profile_id], archived=archived)
        for envelope_id in self.envelope_ids(profile_id):
            self.change(envelope_id, profile_archived=archived)

    def set_envelope_archived(self, envelope_id: str, *, archived: bool) -> None:
        self.change(envelope_id, archived=archived)

    def open_rule(self, envelope_id: str) -> OpenRule | None:
        return self.rules.get(envelope_id)

    def matching_rule(self, matching_id: str) -> MatchingRule:
        raise NotImplementedError

    def current_rule(self, envelope_id: str) -> MatchingRule | None:
        raise NotImplementedError

    def add_rule(
        self,
        envelope_id: str,
        terms: MatchingTerms,
        expires_at_utc_ms: int | None,
        now_utc_ms: int,
    ) -> str:
        raise NotImplementedError

    def update_rule(
        self, matching_id: str, terms: MatchingTerms, expires_at_utc_ms: int | None
    ) -> None:
        raise NotImplementedError

    def end_rule(self, matching_id: str, reason: TerminationReason, now_utc_ms: int) -> None:
        self.rules = {e: rule for e, rule in self.rules.items() if rule.id != matching_id}
        self.ended[matching_id] = (reason, now_utc_ms)

    def change(self, envelope_id: str, **fields: Any) -> None:
        self.envelopes[envelope_id] = replace(self.envelopes[envelope_id], **fields)

    def envelope(self, envelope_id: str) -> EnvelopeState:
        if envelope_id not in self.envelopes:
            raise UnknownId(unknown_id=envelope_id)
        return self.envelopes[envelope_id]

    def default_envelope(self, profile_id: str) -> EnvelopeState:
        raise NotImplementedError

    def item_envelope_id(self, item_id: str) -> str:
        raise NotImplementedError

    def settle_due_cycles(self) -> None:
        raise NotImplementedError

    def preview[Result](self, read: Callable[[WriteContext], Result]) -> Result:
        raise NotImplementedError

    def execute_operation(self, kind: FormKind, token: str, plan: Plan) -> PostedOperation:
        raise NotImplementedError

    def execute_change(self, kind: FormKind, token: str, change: Change) -> dict[str, Any]:
        self.requests.append((kind, token))
        return change(WriteContext(now_utc_ms=NOW, ledger=self, bank=self))


@pytest.fixture
def bank() -> FakeBank:
    """A bank with Eva and her envelope Lego."""
    bank = FakeBank()
    bank.add_envelope(bank.add_profile("Eva"), LEGO)
    return bank


type Action = Callable[[BankService], object]


def rename(service: BankService) -> None:
    service.rename_profile("t", "profile 1", seen_name="Eva", name="Petr")


def create(service: BankService) -> None:
    service.create_envelope("t", "profile 1", EnvelopeSettings("Bike"))


def edit(service: BankService) -> None:
    service.edit_envelope("t", "envelope 1", seen=LEGO, settings=EnvelopeSettings("Bike"))


def refuse(bank: FakeBank, action: Action, error: type[DomainError]) -> Any:
    """Check that the action raises `error` and changes nothing; return the error."""

    def state() -> tuple[dict[str, Any], ...]:
        tables = (
            bank.profiles,
            bank.settings,
            bank.rates,
            bank.envelopes,
            bank.rules,
            bank.ended,
        )
        return tuple(dict(table) for table in tables)

    before = state()
    with pytest.raises(error) as raised:
        action(BankService(bank))
    assert state() == before
    return raised.value


def test_opr_022_new_profile_has_savings_as_its_default_envelope():
    bank = FakeBank()
    assert BankService(bank).create_profile("t", " Eva ") == NewProfile("profile 1", "envelope 1")
    assert bank.profiles["profile 1"].name == "Eva"
    assert bank.settings == {"envelope 1": EnvelopeSettings("Savings", "", None)}
    assert bank.envelopes["envelope 1"].is_default is True
    assert bank.envelopes["envelope 1"].profile_id == "profile 1"


def test_opr_022_default_envelope_can_get_another_first_name(bank: FakeBank):
    service = BankService(bank)
    service.create_profile("t", "Jan", default_envelope_name=" Spoření ")
    assert bank.settings["envelope 2"] == EnvelopeSettings("Spoření")
    assert bank.envelopes["envelope 2"].is_default is True
    refuse(
        bank,
        lambda service: service.create_profile("t", "Ota", default_envelope_name=" "),
        TextLengthError,
    )


def test_opr_022_added_envelope_is_not_default(bank: FakeBank):
    settings = EnvelopeSettings(" Bike ", " Red ", 1)
    assert BankService(bank).create_envelope("t", "profile 1", settings) == "envelope 2"
    assert bank.settings["envelope 2"] == EnvelopeSettings("Bike", "Red", 1)
    assert bank.envelopes["envelope 2"].is_default is False
    assert bank.envelopes["envelope 2"].profile_id == "profile 1"


def test_opr_022_edits_store_cleaned_values(bank: FakeBank):
    service = BankService(bank)
    service.rename_profile("t", "profile 1", seen_name="Eva", name=" Evička ")
    service.edit_envelope(
        "t", "envelope 1", seen=LEGO, settings=EnvelopeSettings(" Bike ", " Red ", None)
    )
    assert bank.profiles["profile 1"].name == "Evička"
    assert bank.settings["envelope 1"] == EnvelopeSettings("Bike", "Red", None)


def test_tim_018_each_form_has_its_own_kind(bank: FakeBank):
    service = BankService(bank)
    service.create_profile("a", "Jan")
    service.rename_profile("b", "profile 1", seen_name="Eva", name="E")
    service.create_envelope("c", "profile 1", LEGO)
    service.edit_envelope("d", "envelope 1", seen=LEGO, settings=LEGO)
    service.archive_envelope("e", "envelope 1", frozenset())
    service.restore_envelope("f", "envelope 1")
    service.archive_profile("g", "profile 1", frozenset())
    service.restore_profile("h", "profile 1")
    assert bank.requests == [
        (FormKind.CREATE_PROFILE, "a"),
        (FormKind.RENAME_PROFILE, "b"),
        (FormKind.CREATE_ENVELOPE, "c"),
        (FormKind.EDIT_ENVELOPE, "d"),
        (FormKind.ARCHIVE_ENVELOPE, "e"),
        (FormKind.RESTORE_ENVELOPE, "f"),
        (FormKind.ARCHIVE_PROFILE, "g"),
        (FormKind.RESTORE_PROFILE, "h"),
    ]


@pytest.mark.parametrize("goal", [None, 1, 9_999_999_999])
def test_opr_023_goal_values(bank: FakeBank, goal: int | None):
    settings = EnvelopeSettings("Bike", goal_halers=goal)
    service = BankService(bank)
    assert bank.settings[service.create_envelope("t", "profile 1", settings)] == settings
    service.edit_envelope("t", "envelope 1", seen=LEGO, settings=settings)
    assert bank.settings["envelope 1"] == settings


@pytest.mark.parametrize("goal", [0, -1, 10_000_000_000])
def test_opr_023_invalid_goal_values(bank: FakeBank, goal: int):
    settings = EnvelopeSettings("Bike", goal_halers=goal)
    refuse(
        bank,
        lambda service: service.create_envelope("t", "profile 1", settings),
        AmountOutOfRangeError,
    )
    refuse(
        bank,
        lambda service: service.edit_envelope("t", "envelope 1", seen=LEGO, settings=settings),
        AmountOutOfRangeError,
    )


def test_opr_022_invalid_texts_are_refused(bank: FakeBank):
    refuse(bank, lambda service: service.create_profile("t", " "), TextLengthError)
    refuse(
        bank,
        lambda service: service.rename_profile("t", "profile 1", seen_name="Eva", name="x" * 31),
        TextLengthError,
    )
    refuse(
        bank,
        lambda service: service.create_envelope("t", "profile 1", EnvelopeSettings("Bike\n")),
        ControlCharacterError,
    )
    refuse(
        bank,
        lambda service: service.edit_envelope(
            "t", "envelope 1", seen=LEGO, settings=EnvelopeSettings("Bike", "x" * 201)
        ),
        TextLengthError,
    )


def test_spr_029_nothing_is_created_before_activation(bank: FakeBank):
    bank.activated = False
    refuse(bank, lambda service: service.create_profile("t", "Jan"), BankNotActivated)
    refuse(bank, create, BankNotActivated)


@pytest.mark.parametrize("action", [rename, create])
def test_opr_027_archived_profile_is_read_only(bank: FakeBank, action: Action):
    bank.profiles["profile 1"] = replace(bank.profiles["profile 1"], archived=True)
    assert refuse(bank, action, ProfileArchived).profile_id == "profile 1"


def test_opr_027_envelope_of_an_archived_profile_is_read_only(bank: FakeBank):
    # Archived itself too: the profile must be restored first, so it is the reason given.
    bank.envelopes["envelope 1"] = replace(
        bank.envelopes["envelope 1"], archived=True, profile_archived=True
    )
    assert refuse(bank, edit, ProfileArchived).profile_id == "profile 1"


def test_opr_024_archived_envelope_is_read_only(bank: FakeBank):
    bank.envelopes["envelope 1"] = replace(bank.envelopes["envelope 1"], archived=True)
    assert refuse(bank, edit, EnvelopeArchived).envelope_id == "envelope 1"


@pytest.mark.parametrize(
    "current",
    [
        replace(LEGO, name="Duplo"),
        replace(LEGO, description=""),
        replace(LEGO, goal_halers=None),
    ],
)
def test_opr_029_changed_start_values_need_new_confirmation(
    bank: FakeBank, current: EnvelopeSettings
):
    bank.settings["envelope 1"] = current
    assert refuse(bank, edit, SummaryChanged).current == current

    bank.rename_profile("profile 1", "Jan")
    assert refuse(bank, rename, SummaryChanged).current == "Jan"


def test_opr_029_archiving_is_reported_before_changed_values(bank: FakeBank):
    bank.settings["envelope 1"] = replace(LEGO, name="Duplo")
    bank.envelopes["envelope 1"] = replace(bank.envelopes["envelope 1"], archived=True)
    refuse(bank, edit, EnvelopeArchived)
    bank.profiles["profile 1"] = ProfileState("profile 1", "Jan", archived=True)
    refuse(bank, rename, ProfileArchived)


def archive(*rules: str) -> Action:
    return lambda service: service.archive_envelope("t", "envelope 1", frozenset(rules))


def archive_eva(*rules: str) -> Action:
    return lambda service: service.archive_profile("t", "profile 1", frozenset(rules))


def restore(service: BankService) -> None:
    service.restore_envelope("t", "envelope 1")


def restore_eva(service: BankService) -> None:
    service.restore_profile("t", "profile 1")


def test_opr_024_only_the_named_envelope_is_archived_and_restored(bank: FakeBank):
    bank.add_envelope("profile 1", LEGO)
    before = dict(bank.envelopes)
    archive()(BankService(bank))
    assert bank.envelopes == before | {"envelope 1": replace(before["envelope 1"], archived=True)}
    restore(BankService(bank))
    assert bank.envelopes == before


def test_opr_024_archive_needs_zero_balance(bank: FakeBank):
    bank.change("envelope 1", balance_halers=1)
    bank.rules["envelope 1"] = OpenRule("rule", None)
    # Reported before the changed summary, which would be confirmed in vain.
    assert refuse(bank, archive(), BalanceNotZero).balances_halers == {"envelope 1": 1}


def test_opr_022_default_envelope_cannot_be_archived(bank: FakeBank):
    # With money too: emptying it would not help.
    bank.change("envelope 1", is_default=True, balance_halers=1)
    assert refuse(bank, archive(), DefaultEnvelopeProtected).envelope_id == "envelope 1"


def test_opr_024_archived_envelope_is_not_archived_again(bank: FakeBank):
    bank.change("envelope 1", archived=True)
    refuse(bank, archive(), EnvelopeArchived)


def test_opr_024_only_an_archived_envelope_is_restored(bank: FakeBank):
    assert refuse(bank, restore, NotArchived).active_id == "envelope 1"


def test_opr_026_profile_is_archived_and_restored(bank: FakeBank):
    bank.add_envelope(bank.add_profile("Jan"), LEGO)
    before = (dict(bank.profiles), dict(bank.envelopes))
    archive_eva()(BankService(bank))
    assert bank.profiles == before[0] | {"profile 1": ProfileState("profile 1", "Eva", True)}
    # The separate state of the envelope is unchanged (OPR-027).
    assert bank.envelopes["envelope 1"].archived is False
    restore_eva(BankService(bank))
    assert (bank.profiles, bank.envelopes) == before


def test_opr_026_profile_needs_zero_in_every_envelope(bank: FakeBank):
    for balance in (0, 1, 2):
        envelope_id = bank.add_envelope("profile 1", LEGO)
        bank.change(envelope_id, balance_halers=balance)
    # Must not happen, but money may not disappear from sight even then.
    bank.change("envelope 4", archived=True)
    bank.change(bank.add_envelope(bank.add_profile("Jan"), LEGO), balance_halers=3)
    bank.rules["envelope 1"] = OpenRule("rule", None)
    error = refuse(bank, archive_eva(), BalanceNotZero)
    assert error.balances_halers == {"envelope 3": 1, "envelope 4": 2}


def test_opr_026_only_an_archived_profile_is_restored(bank: FakeBank):
    assert refuse(bank, restore_eva, NotArchived).active_id == "profile 1"


def test_opr_027_archived_profile_blocks_its_envelopes(bank: FakeBank):
    bank.set_profile_archived("profile 1", archived=True)
    refuse(bank, archive_eva(), ProfileArchived)
    refuse(bank, archive(), ProfileArchived)
    refuse(bank, restore, ProfileArchived)
    bank.change("envelope 1", archived=True)
    assert refuse(bank, restore, ProfileArchived).profile_id == "profile 1"


@pytest.mark.parametrize(
    ("expires_at", "expired"), [(None, False), (NOW + 1, False), (NOW, True), (NOW - 1, True)]
)
def test_opr_019_archiving_ends_rules_with_the_true_reason(
    bank: FakeBank, expires_at: int | None, expired: bool
):
    bank.rules["envelope 1"] = OpenRule("rule", expires_at)
    archive("rule")(BankService(bank))
    reason = TerminationReason.EXPIRED if expired else TerminationReason.ARCHIVED_ENVELOPE
    assert bank.ended == {"rule": (reason, NOW)}


def test_opr_027_archiving_a_profile_ends_all_its_rules(bank: FakeBank):
    bank.add_envelope("profile 1", LEGO)
    bank.add_envelope("profile 1", LEGO)
    bank.add_envelope(bank.add_profile("Jan"), LEGO)
    bank.rules = {
        "envelope 1": OpenRule("a", None),
        "envelope 2": OpenRule("b", NOW),
        "envelope 4": OpenRule("jan", None),
    }
    archive_eva("a", "b")(BankService(bank))
    assert bank.ended == {
        "a": (TerminationReason.ARCHIVED_PROFILE, NOW),
        "b": (TerminationReason.EXPIRED, NOW),
    }
    assert set(bank.rules) == {"envelope 4"}


@pytest.mark.parametrize("confirmed", [(), ("other",), ("rule", "other")])
@pytest.mark.parametrize("action", [archive, archive_eva])
def test_opr_029_other_rules_than_confirmed(
    bank: FakeBank, action: Callable[..., Action], confirmed: tuple[str, ...]
):
    bank.rules["envelope 1"] = OpenRule("rule", None)
    assert refuse(bank, action(*confirmed), SummaryChanged).current == frozenset({"rule"})


def set_rate(
    seen: int | None, units: int | None, confirmed: int = 2_000, seen_global: int = 100
) -> Action:
    return lambda service: service.change_envelope_rate(
        "t", "envelope 1", seen, units, confirmed, seen_global_units=seen_global
    )


@pytest.fixture
def rated_bank(bank: FakeBank) -> FakeBank:
    """Eva's bank with 1 % per week for everyone."""
    bank.stored = CONFIGURATION
    return bank


def test_tim_022_individual_rate_is_set_and_removed(rated_bank: FakeBank):
    # 0 is a rate of its own; only None means the global one.
    for seen, units in [(None, 0), (0, 10_000), (10_000, None), (None, None)]:
        set_rate(seen, units)(BankService(rated_bank))
        assert rated_bank.rates == {"envelope 1": units}
    assert rated_bank.requests == [(FormKind.CHANGE_ENVELOPE_RATE, "t")] * 4
    assert rated_bank.stored == CONFIGURATION


@pytest.mark.parametrize("units", [-1, 10_001])
def test_tim_022_individual_rate_outside_the_range(rated_bank: FakeBank, units: int):
    # Said before the changed summary, which would be confirmed in vain.
    error = refuse(rated_bank, set_rate(5, units, 1), RateOutOfRange)
    assert (error.units, error.maximum) == (units, 10_000)


def test_opr_024_rate_of_an_archived_envelope_is_read_only(rated_bank: FakeBank):
    rated_bank.change("envelope 1", archived=True)
    assert refuse(rated_bank, set_rate(5, -1), EnvelopeArchived).envelope_id == "envelope 1"
    rated_bank.change("envelope 1", profile_archived=True)
    assert refuse(rated_bank, set_rate(5, -1), ProfileArchived).profile_id == "profile 1"


@pytest.mark.parametrize(("stored", "seen"), [(None, 0), (0, None), (200, 100)])
def test_opr_029_individual_rate_changed_meanwhile(
    rated_bank: FakeBank, stored: int | None, seen: int | None
):
    rated_bank.rates["envelope 1"] = stored
    assert refuse(rated_bank, set_rate(seen, 300), SummaryChanged).current == stored


@pytest.mark.parametrize("confirmed", [1_999, 2_001])
def test_opr_029_another_first_date_of_an_individual_rate(rated_bank: FakeBank, confirmed: int):
    assert refuse(rated_bank, set_rate(None, 300, confirmed), SummaryChanged).current == CYCLE


@pytest.mark.parametrize(("seen", "units"), [(200, None), (None, 200), (0, None), (None, 0)])
def test_opr_029_global_rate_changed_while_the_envelope_uses_it(
    rated_bank: FakeBank, seen: int | None, units: int | None
):
    rated_bank.rates["envelope 1"] = seen
    error = refuse(rated_bank, set_rate(seen, units, seen_global=99), SummaryChanged)
    # The whole configuration, so that it cannot be taken for the envelope's own rate.
    assert error.current == CONFIGURATION


def test_opr_029_global_rate_does_not_matter_between_individual_rates(rated_bank: FakeBank):
    rated_bank.rates["envelope 1"] = 0
    set_rate(0, 300, seen_global=99)(BankService(rated_bank))
    assert rated_bank.rates == {"envelope 1": 300}


def test_spr_029_no_individual_rate_before_activation(bank: FakeBank):
    refuse(bank, set_rate(None, 300), BankNotActivated)
