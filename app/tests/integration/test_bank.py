"""Creating and editing profiles and envelopes in the database (issue #41)."""

from typing import Any

import pytest

from domain.bank import BankService
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.errors import (
    BankNotActivated,
    EnvelopeArchived,
    ProfileArchived,
    SummaryChanged,
    UnknownId,
)
from domain.gateway import WriteGateway
from domain.ledger import ItemType, Metrics, PlannedItem
from domain.requests import FormKind
from persistence.bank import BankStore
from persistence.ledger import LedgerStore
from persistence.models import BankConfiguration, Envelope, Item, Operation, Profile, RequestResult
from persistence.request_tokens import issue_token

pytestmark = pytest.mark.django_db

LEGO = EnvelopeSettings("Lego", "Castle", 50_000)


class Bank:
    """Calls the service with a new token each time."""

    def __init__(self, gateway: WriteGateway, clock: FakeClock) -> None:
        self.gateway = gateway
        self.clock = clock
        self.service = BankService(gateway)

    def token(self, kind: FormKind) -> str:
        return issue_token(kind, self.clock)

    def create_profile(self, name: str = "Eva"):
        return self.service.create_profile(self.token(FormKind.CREATE_PROFILE), name)

    def rename_profile(self, profile_id: str, seen_name: str, name: str) -> None:
        token = self.token(FormKind.RENAME_PROFILE)
        self.service.rename_profile(token, profile_id, seen_name=seen_name, name=name)

    def create_envelope(self, profile_id: str, settings: EnvelopeSettings = LEGO) -> str:
        token = self.token(FormKind.CREATE_ENVELOPE)
        return self.service.create_envelope(token, profile_id, settings)

    def edit_envelope(
        self, envelope_id: str, seen: EnvelopeSettings, settings: EnvelopeSettings
    ) -> None:
        token = self.token(FormKind.EDIT_ENVELOPE)
        self.service.edit_envelope(token, envelope_id, seen=seen, settings=settings)

    def deposit(self, envelope_id: str, halers: int) -> None:
        self.gateway.execute_operation(
            FormKind.DEPOSIT,
            self.token(FormKind.DEPOSIT),
            lambda context: [PlannedItem(envelope_id, ItemType.CHILD_DEPOSIT, halers)],
        )


@pytest.fixture
def bank(activated_gateway: WriteGateway, activated_bank: FakeClock) -> Bank:
    return Bank(activated_gateway, activated_bank)


def stored() -> tuple[list[Any], ...]:
    models = (Profile, Envelope, Operation, Item, RequestResult)
    return tuple(list(model.objects.order_by("pk").values()) for model in models)


def test_opr_022_profile_gets_one_default_envelope(bank: Bank):
    created = bank.create_profile()

    profile = Profile.objects.get()
    assert (profile.id, profile.name, profile.archived) == (created.profile_id, "Eva", False)
    assert Envelope.objects.values().get() == {
        "id": created.default_envelope_id,
        "profile_id": created.profile_id,
        "name": "Savings",
        "description": "",
        "target_amount_halers": None,
        "custom_rate_units": None,
        "archived": False,
        "is_default": True,
    }
    ledger = LedgerStore()
    assert ledger.default_envelope(created.profile_id).id == created.default_envelope_id
    assert ledger.envelope_balance(created.default_envelope_id) == 0
    assert ledger.envelope_metrics(created.default_envelope_id) == Metrics(0, 0, 0, 0, 0, 0)
    assert not Operation.objects.exists()
    assert not Item.objects.exists()


def test_opr_022_profile_creation_is_atomic(bank: Bank, monkeypatch: pytest.MonkeyPatch):
    def failing(*args: Any, **kwargs: Any) -> str:
        assert Profile.objects.exists()
        raise RuntimeError("crash between the profile and its envelope")

    monkeypatch.setattr(BankStore, "add_envelope", failing)
    with pytest.raises(RuntimeError, match="crash between"):
        bank.create_profile()
    assert stored() == ([], [], [], [], [])


def test_opr_022_default_envelope_rename_keeps_role_and_id(bank: Bank):
    created = bank.create_profile()
    bank.deposit(created.default_envelope_id, 100)
    before = Envelope.objects.values().get()

    bank.edit_envelope(
        created.default_envelope_id, EnvelopeSettings("Savings"), EnvelopeSettings("Piggy bank")
    )

    assert Envelope.objects.values().get() == before | {"name": "Piggy bank"}
    default = LedgerStore().default_envelope(created.profile_id)
    assert (default.id, default.balance_halers) == (created.default_envelope_id, 100)
    assert Item.objects.get().envelope_name_at_time == "Savings"


def test_opr_022_edits_change_only_their_target(bank: Bank):
    eva, jan = bank.create_profile("Eva"), bank.create_profile("Jan")
    lego = bank.create_envelope(eva.profile_id)
    others = Envelope.objects.exclude(id=lego).order_by("pk")
    before = list(others.values())

    assert BankStore().envelope_settings(lego) == LEGO
    bank.edit_envelope(lego, LEGO, EnvelopeSettings("Bike", "Red", None))
    bank.rename_profile(eva.profile_id, "Eva", "Evička")

    assert BankStore().envelope_settings(lego) == EnvelopeSettings("Bike", "Red", None)
    assert list(others.values()) == before
    assert BankStore().profile(eva.profile_id).name == "Evička"
    assert BankStore().profile(jan.profile_id).name == "Jan"


def test_opr_023_goal_below_the_balance_changes_nothing_else(bank: Bank):
    lego = bank.create_envelope(bank.create_profile().profile_id)
    bank.deposit(lego, 1_000)
    bank.edit_envelope(lego, LEGO, EnvelopeSettings("Lego", "Castle", 999))
    assert Envelope.objects.get(id=lego).target_amount_halers == 999
    assert LedgerStore().envelope_balance(lego) == 1_000
    assert Item.objects.count() == 1


def test_opr_023_goal_must_be_an_integer(bank: Bank):
    profile_id = bank.create_profile().profile_id
    lego = bank.create_envelope(profile_id)
    before = stored()
    # Django would store 1.
    settings = EnvelopeSettings("Lego", goal_halers=1.5)  # type: ignore[arg-type] - the point of the test
    with pytest.raises(TypeError, match="integer"):
        bank.create_envelope(profile_id, settings)
    with pytest.raises(TypeError, match="integer"):
        bank.edit_envelope(lego, LEGO, settings)
    assert stored() == before


def test_spr_029_profile_needs_activated_bank(bank: Bank):
    BankConfiguration.objects.all().delete()
    with pytest.raises(BankNotActivated):
        bank.create_profile()
    assert stored() == ([], [], [], [], [])
    assert not BankConfiguration.objects.exists()


def test_opr_024_archived_envelope_is_not_edited(bank: Bank):
    lego = bank.create_envelope(bank.create_profile().profile_id)
    Envelope.objects.filter(id=lego).update(archived=True)
    before = stored()
    with pytest.raises(EnvelopeArchived):
        bank.edit_envelope(lego, LEGO, EnvelopeSettings("Bike"))
    assert stored() == before


def test_opr_027_archived_profile_is_not_changed(bank: Bank):
    profile_id = bank.create_profile().profile_id
    lego = bank.create_envelope(profile_id)
    Profile.objects.update(archived=True)
    before = stored()
    with pytest.raises(ProfileArchived):
        bank.rename_profile(profile_id, "Eva", "Jan")
    with pytest.raises(ProfileArchived):
        bank.create_envelope(profile_id)
    with pytest.raises(ProfileArchived):
        bank.edit_envelope(lego, LEGO, EnvelopeSettings("Bike"))
    assert stored() == before


def test_opr_029_stale_edit_stores_nothing(bank: Bank):
    profile_id = bank.create_profile().profile_id
    lego = bank.create_envelope(profile_id)
    newer = EnvelopeSettings("Lego", "Castle", 60_000)
    bank.edit_envelope(lego, LEGO, newer)
    before = stored()
    with pytest.raises(SummaryChanged) as raised:
        bank.edit_envelope(lego, LEGO, EnvelopeSettings("Bike", "Castle", 50_000))
    assert raised.value.current == newer
    with pytest.raises(SummaryChanged):
        bank.rename_profile(profile_id, "Jan", "Petr")
    assert stored() == before


def test_dat_004_duplicate_names_allowed(bank: Bank):
    first, second = bank.create_profile("Eva"), bank.create_profile("Eva")
    assert first.profile_id != second.profile_id
    lego = bank.create_envelope(first.profile_id)
    other = bank.create_envelope(first.profile_id)
    assert lego != other
    bank.deposit(other, 100)
    assert (LedgerStore().envelope_balance(lego), LedgerStore().envelope_balance(other)) == (0, 100)


def test_dat_004_unknown_ids_are_refused(bank: Bank):
    bank.create_profile()
    before = stored()
    with pytest.raises(UnknownId):
        bank.rename_profile("x", "Eva", "Jan")
    with pytest.raises(UnknownId):
        bank.create_envelope("x")
    with pytest.raises(UnknownId):
        bank.edit_envelope("x", LEGO, LEGO)
    with pytest.raises(UnknownId):
        BankStore().envelope_settings("x")
    with pytest.raises(UnknownId):
        BankStore().rename_profile("x", "Jan")
    with pytest.raises(UnknownId):
        BankStore().update_envelope("x", LEGO)
    assert stored() == before


def test_tim_018_create_profile_replay(bank: Bank):
    token = bank.token(FormKind.CREATE_PROFILE)
    first = bank.service.create_profile(token, "Eva")
    # Even an invalid name: the new input of a repeated request is not looked at.
    assert bank.service.create_profile(token, "") == first
    assert (Profile.objects.count(), Envelope.objects.count()) == (1, 1)
    assert Profile.objects.get().name == "Eva"


def test_tim_018_replayed_edit_keeps_a_newer_value(bank: Bank):
    profile_id = bank.create_profile().profile_id
    envelope_token = bank.token(FormKind.CREATE_ENVELOPE)
    lego = bank.service.create_envelope(envelope_token, profile_id, LEGO)
    assert bank.service.create_envelope(envelope_token, profile_id, LEGO) == lego

    token = bank.token(FormKind.RENAME_PROFILE)
    bank.service.rename_profile(token, profile_id, seen_name="Eva", name="Jan")
    bank.rename_profile(profile_id, "Jan", "Petr")
    bank.service.rename_profile(token, profile_id, seen_name="Eva", name="Jan")
    assert Profile.objects.get().name == "Petr"
