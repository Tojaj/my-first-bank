"""Creating and editing profiles and envelopes in the database (issues #41 and #45)."""

import datetime
import uuid
from typing import Any

import pytest

from domain.bank import BankService
from domain.bank_store import EnvelopeSettings
from domain.clock import FakeClock
from domain.deposits import DepositLine, DepositPart
from domain.errors import (
    BalanceNotZero,
    BankNotActivated,
    DefaultEnvelopeProtected,
    EnvelopeArchived,
    ProfileArchived,
    SummaryChanged,
    UnknownId,
)
from domain.gateway import PlannedOperation, WriteGateway
from domain.ledger import CorrectionCategory, ItemType, Metrics, PlannedItem
from domain.matching import TerminationReason
from domain.operations import LedgerService
from domain.requests import FormKind
from persistence.bank import BankStore
from persistence.ledger import LedgerStore
from persistence.models import (
    BankConfiguration,
    Envelope,
    Item,
    MatchingRule,
    Operation,
    Profile,
    RequestResult,
)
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

    def archive_envelope(self, envelope_id: str, *rules: str) -> None:
        token = self.token(FormKind.ARCHIVE_ENVELOPE)
        self.service.archive_envelope(token, envelope_id, frozenset(rules))

    def restore_envelope(self, envelope_id: str) -> None:
        self.service.restore_envelope(self.token(FormKind.RESTORE_ENVELOPE), envelope_id)

    def archive_profile(self, profile_id: str, *rules: str) -> None:
        token = self.token(FormKind.ARCHIVE_PROFILE)
        self.service.archive_profile(token, profile_id, frozenset(rules))

    def restore_profile(self, profile_id: str) -> None:
        self.service.restore_profile(self.token(FormKind.RESTORE_PROFILE), profile_id)

    def withdraw(self, envelope_id: str, halers: int) -> None:
        token = self.token(FormKind.WITHDRAWAL)
        LedgerService(self.gateway).withdraw(token, envelope_id, halers, "")

    def deposit(self, envelope_id: str, halers: int) -> None:
        self.gateway.execute_operation(
            FormKind.DEPOSIT,
            self.token(FormKind.DEPOSIT),
            lambda _: PlannedOperation([PlannedItem(envelope_id, ItemType.CHILD_DEPOSIT, halers)]),
        )


@pytest.fixture
def bank(activated_gateway: WriteGateway, activated_bank: FakeClock) -> Bank:
    return Bank(activated_gateway, activated_bank)


def stored() -> tuple[list[Any], ...]:
    models = (Profile, Envelope, Operation, Item, RequestResult, MatchingRule)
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
    assert stored() == ([], [], [], [], [], [])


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
    assert stored() == ([], [], [], [], [], [])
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


def make_rule(envelope_id: str, **fields: Any) -> str:
    """Insert a rule directly; the service for it comes with M2."""
    values = {
        "matching_id": str(uuid.uuid4()),
        "envelope_id": envelope_id,
        "coefficient_hundredths": 50,
        "min_deposit_halers": 0,
        "total_budget_halers": 10_000,
        "created_at_utc_ms": 1,
    }
    return MatchingRule.objects.create(**(values | fields)).matching_id


def rules() -> dict[str, dict[str, Any]]:
    return {row["matching_id"]: row for row in MatchingRule.objects.values()}


def test_opr_024_archive_needs_zero_balance(bank: Bank):
    lego = bank.create_envelope(bank.create_profile().profile_id)
    bank.deposit(lego, 1)
    before = stored()
    with pytest.raises(BalanceNotZero) as raised:
        bank.archive_envelope(lego)
    assert raised.value.balances_halers == {lego: 1}
    assert stored() == before


def test_opr_022_default_envelope_cannot_be_archived(bank: Bank):
    default = bank.create_profile().default_envelope_id
    before = stored()
    with pytest.raises(DefaultEnvelopeProtected):
        bank.archive_envelope(default)
    assert stored() == before


def test_opr_024_archived_envelope_is_read_only(bank: Bank):
    eva = bank.create_profile()
    lego = bank.create_envelope(eva.profile_id)
    bank.deposit(eva.default_envelope_id, 100)
    bank.archive_envelope(lego)
    ledger = LedgerService(bank.gateway)
    before = stored()

    with pytest.raises(EnvelopeArchived):
        ledger.deposit(
            bank.token(FormKind.DEPOSIT),
            eva.profile_id,
            100,
            [DepositPart(lego, 100)],
            "",
            [DepositLine(lego, 100)],
        )
    with pytest.raises(EnvelopeArchived):
        ledger.bonus(bank.token(FormKind.BONUS), lego, 1, "")
    with pytest.raises(EnvelopeArchived):
        bank.withdraw(lego, 1)
    with pytest.raises(EnvelopeArchived):
        ledger.transfer(bank.token(FormKind.TRANSFER), eva.default_envelope_id, lego, 1)
    with pytest.raises(EnvelopeArchived):
        ledger.transfer(bank.token(FormKind.TRANSFER), lego, eva.default_envelope_id, 1)
    with pytest.raises(EnvelopeArchived):
        ledger.correct(bank.token(FormKind.CORRECTION), lego, 1, CorrectionCategory.NONE, "")
    with pytest.raises(EnvelopeArchived):
        bank.edit_envelope(lego, LEGO, EnvelopeSettings("Bike"))

    assert stored() == before


def test_opr_024_restore_keeps_id_and_metrics(bank: Bank):
    eva = bank.create_profile()
    lego = bank.create_envelope(eva.profile_id)
    # 0 is a rate of its own, not the global one.
    Envelope.objects.filter(id=lego).update(custom_rate_units=0)
    bank.deposit(lego, 100)
    bank.withdraw(lego, 100)
    envelopes = list(Envelope.objects.order_by("pk").values())
    ledger_rows = (list(Operation.objects.values()), list(Item.objects.values()))

    bank.archive_envelope(lego)
    assert Envelope.objects.get(id=lego).archived is True
    assert LedgerStore().child_metrics(eva.profile_id) == Metrics(100, 0, 0, 100, 0, 0)
    bank.restore_envelope(lego)

    assert list(Envelope.objects.order_by("pk").values()) == envelopes
    assert (list(Operation.objects.values()), list(Item.objects.values())) == ledger_rows
    assert LedgerStore().envelope_metrics(lego) == Metrics(100, 0, 0, 100, 0, 0)
    bank.deposit(lego, 5)
    assert LedgerStore().envelope_balance(lego) == 5


def test_opr_025_archiving_ends_active_rule(bank: Bank):
    profile_id = bank.create_profile().profile_id
    lego, bike = bank.create_envelope(profile_id), bank.create_envelope(profile_id)
    # Neither the ended rule nor the one of another envelope may change.
    make_rule(lego, termination_reason="exhausted", recognized_at_utc_ms=2)
    make_rule(bike)
    active = make_rule(lego)
    before = rules()

    bank.archive_envelope(lego, active)

    assert rules() == before | {
        active: before[active]
        | {
            "termination_reason": "disabledArchivedEnvelope",
            "recognized_at_utc_ms": bank.clock.now_utc_ms(),
        }
    }
    assert not Item.objects.exists()


def test_opr_025_restore_does_not_revive_rule(bank: Bank):
    profile_id = bank.create_profile().profile_id
    lego, bike = bank.create_envelope(profile_id), bank.create_envelope(profile_id)
    first, second = make_rule(lego), make_rule(bike)
    bank.archive_envelope(lego, first)
    # Only the open rule is confirmed, and the other keeps its reason.
    bank.archive_profile(profile_id, second)
    ended = rules()
    assert ended[first]["termination_reason"] == "disabledArchivedEnvelope"
    assert ended[second]["termination_reason"] == "disabledArchivedProfile"

    bank.clock.advance(1)
    bank.restore_profile(profile_id)
    bank.restore_envelope(lego)
    assert rules() == ended


def test_opr_025_archiving_and_ending_the_rule_are_atomic(
    bank: Bank, monkeypatch: pytest.MonkeyPatch
):
    profile_id = bank.create_profile().profile_id
    lego = bank.create_envelope(profile_id)
    rule = make_rule(lego)
    before = stored()

    def failing(*args: Any, **kwargs: Any) -> None:
        assert MatchingRule.objects.get().termination_reason is not None
        raise RuntimeError("crash after ending the rule")

    monkeypatch.setattr(BankStore, "set_envelope_archived", failing)
    monkeypatch.setattr(BankStore, "set_profile_archived", failing)
    with pytest.raises(RuntimeError, match="crash after"):
        bank.archive_envelope(lego, rule)
    with pytest.raises(RuntimeError, match="crash after"):
        bank.archive_profile(profile_id, rule)
    assert stored() == before


def test_opr_019_expired_rule_ends_as_expired(bank: Bank):
    lego = bank.create_envelope(bank.create_profile().profile_id)
    expires_at = bank.clock.now_utc_ms() + 1_000
    rule = make_rule(lego, expires_date=datetime.date(2026, 12, 31), expires_at_utc_ms=expires_at)
    # It expires after the parent saw the summary; it ends either way, so that still holds.
    bank.clock.advance(1_500)
    bank.archive_envelope(lego, rule)
    stored_rule = MatchingRule.objects.get()
    assert stored_rule.termination_reason == "expired"
    assert stored_rule.expires_at_utc_ms == expires_at
    assert stored_rule.recognized_at_utc_ms == expires_at + 500


def test_opr_026_profile_needs_zero_total(bank: Bank):
    eva = bank.create_profile()
    lego = bank.create_envelope(eva.profile_id)
    bank.deposit(eva.default_envelope_id, 2)
    bank.deposit(lego, 1)
    before = stored()
    with pytest.raises(BalanceNotZero) as raised:
        bank.archive_profile(eva.profile_id)
    assert raised.value.balances_halers == {eva.default_envelope_id: 2, lego: 1}
    assert stored() == before

    bank.withdraw(eva.default_envelope_id, 2)
    bank.withdraw(lego, 1)
    operations = Operation.objects.count()
    bank.archive_profile(eva.profile_id)
    assert Profile.objects.get().archived is True
    assert Operation.objects.count() == operations


def test_opr_027_restore_keeps_separate_archives(bank: Bank):
    profile_id = bank.create_profile().profile_id
    lego = bank.create_envelope(profile_id)
    bank.create_envelope(profile_id)
    bank.archive_envelope(lego)
    before = list(Envelope.objects.order_by("pk").values())

    bank.archive_profile(profile_id)
    with pytest.raises(ProfileArchived):
        bank.restore_envelope(lego)
    bank.restore_profile(profile_id)

    assert Profile.objects.get().archived is False
    assert list(Envelope.objects.order_by("pk").values()) == before
    assert Envelope.objects.get(archived=True).id == lego


def test_opr_029_new_rule_needs_new_confirmation(bank: Bank):
    profile_id = bank.create_profile().profile_id
    lego = bank.create_envelope(profile_id)
    seen = make_rule(lego, termination_reason="disabledByParent", recognized_at_utc_ms=2)
    new = make_rule(lego)
    before = stored()
    with pytest.raises(SummaryChanged) as raised:
        bank.archive_envelope(lego, seen)
    assert raised.value.current == frozenset({new})
    with pytest.raises(SummaryChanged):
        bank.archive_profile(profile_id)
    assert stored() == before


def test_dat_004_unknown_ids_are_not_archived(bank: Bank):
    bank.create_profile()
    before = stored()
    for action in (
        bank.archive_envelope,
        bank.restore_envelope,
        bank.archive_profile,
        bank.restore_profile,
    ):
        with pytest.raises(UnknownId):
            action("x")
    store = BankStore()
    with pytest.raises(UnknownId):
        store.set_envelope_archived("x", archived=True)
    with pytest.raises(UnknownId):
        store.set_profile_archived("x", archived=True)
    with pytest.raises(UnknownId):
        store.end_rule("x", TerminationReason.EXPIRED, 1)
    assert stored() == before


def test_opr_019_ended_rule_is_not_ended_again(bank: Bank):
    lego = bank.create_envelope(bank.create_profile().profile_id)
    rule = make_rule(lego, termination_reason="exhausted", recognized_at_utc_ms=2)
    before = stored()
    with pytest.raises(UnknownId):
        BankStore().end_rule(rule, TerminationReason.EXPIRED, 3)
    assert stored() == before


def test_tim_018_repeated_archiving_does_not_undo_a_restore(bank: Bank):
    lego = bank.create_envelope(bank.create_profile().profile_id)
    token = bank.token(FormKind.ARCHIVE_ENVELOPE)
    bank.service.archive_envelope(token, lego, frozenset())
    bank.restore_envelope(lego)
    bank.service.archive_envelope(token, lego, frozenset())
    assert Envelope.objects.get(id=lego).archived is False
