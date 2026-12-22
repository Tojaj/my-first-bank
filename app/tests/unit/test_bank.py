"""Rules for creating and editing profiles and envelopes (issue #41), without a database."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from domain.bank import BankService, NewProfile
from domain.bank_store import EnvelopeSettings, ProfileState
from domain.errors import (
    AmountOutOfRangeError,
    BankNotActivated,
    ControlCharacterError,
    DomainError,
    EnvelopeArchived,
    ProfileArchived,
    SummaryChanged,
    TextLengthError,
    UnknownId,
)
from domain.gateway import Change, Plan, WriteContext
from domain.ledger import EnvelopeState, PostedOperation
from domain.requests import FormKind

LEGO = EnvelopeSettings("Lego", "Castle", 50_000)


class FakeBank:
    """`BankStore`, `LedgerView` and `WriteGateway` over dictionaries."""

    def __init__(self) -> None:
        self.activated = True
        self.profiles: dict[str, ProfileState] = {}
        self.settings: dict[str, EnvelopeSettings] = {}
        self.envelopes: dict[str, EnvelopeState] = {}
        self.requests: list[tuple[FormKind, str]] = []

    def is_activated(self) -> bool:
        return self.activated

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

    def envelope(self, envelope_id: str) -> EnvelopeState:
        if envelope_id not in self.envelopes:
            raise UnknownId(unknown_id=envelope_id)
        return self.envelopes[envelope_id]

    def default_envelope(self, profile_id: str) -> EnvelopeState:
        raise NotImplementedError

    def item_envelope_id(self, item_id: str) -> str:
        raise NotImplementedError

    def execute_operation(self, kind: FormKind, token: str, plan: Plan) -> PostedOperation:
        raise NotImplementedError

    def execute_change(self, kind: FormKind, token: str, change: Change) -> dict[str, Any]:
        self.requests.append((kind, token))
        return change(WriteContext(now_utc_ms=0, ledger=self, bank=self))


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
    before = (dict(bank.profiles), dict(bank.settings))
    with pytest.raises(error) as raised:
        action(BankService(bank))
    assert (bank.profiles, bank.settings) == before
    return raised.value


def test_opr_022_new_profile_has_savings_as_its_default_envelope():
    bank = FakeBank()
    assert BankService(bank).create_profile("t", " Eva ") == NewProfile("profile 1", "envelope 1")
    assert bank.profiles["profile 1"].name == "Eva"
    assert bank.settings == {"envelope 1": EnvelopeSettings("Savings", "", None)}
    assert bank.envelopes["envelope 1"].is_default is True
    assert bank.envelopes["envelope 1"].profile_id == "profile 1"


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
    assert bank.requests == [
        (FormKind.CREATE_PROFILE, "a"),
        (FormKind.RENAME_PROFILE, "b"),
        (FormKind.CREATE_ENVELOPE, "c"),
        (FormKind.EDIT_ENVELOPE, "d"),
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
