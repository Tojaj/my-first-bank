"""The serialized write path (issue #40)."""

import datetime
import threading
from collections.abc import Callable
from typing import Any

import pytest
from django.db import IntegrityError, OperationalError, connection

from domain.clock import FakeClock
from domain.errors import (
    BankNotReady,
    InsufficientFunds,
    InvalidRequestToken,
    LedgerInconsistent,
    UnknownId,
)
from domain.gateway import (
    Change,
    EndedRule,
    Plan,
    PlannedOperation,
    WriteContext,
    WriteGateway,
)
from domain.ledger import ItemType, PlannedItem
from domain.matching import MatchingTerms, TerminationReason
from domain.requests import FormKind
from persistence import gateway as gateway_module
from persistence import startup
from persistence.bank import BankStore
from persistence.gateway import DomainWriteGateway
from persistence.ledger import LedgerStore
from persistence.models import (
    AppState,
    CompletedCycle,
    Item,
    MatchingRule,
    Operation,
    Profile,
    RequestResult,
)
from persistence.request_tokens import issue_token
from persistence.settlement import InterestSettler
from tests.integration.test_models import (
    CYCLE_MS,
    make_configuration,
    make_envelope,
    make_profile,
    new_id,
)
from tests.integration.test_settlement import SUNDAY, Bank

pytestmark = pytest.mark.django_db

NOW = 1_790_000_000_000


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW)


@pytest.fixture
def gateway(db: None, clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> WriteGateway:
    # Restores the flag after the test, so that no other test finds a passed check.
    monkeypatch.setattr(startup, "_passed_in_this_process", False)
    startup.run_startup_check()
    return DomainWriteGateway(clock, InterestSettler())


def deposit(envelope_id: str, halers: int = 100) -> Plan:
    item = PlannedItem(envelope_id, ItemType.CHILD_DEPOSIT, halers)
    return lambda context: PlannedOperation([item])


def add_profile(name: str) -> Change:
    def change(context: WriteContext) -> dict[str, Any]:
        return {"profile_id": Profile.objects.create(id=new_id(), name=name).id}

    return change


def never(context: WriteContext) -> Any:
    pytest.fail("the command must not be called")


def assert_nothing_stored() -> None:
    assert not Operation.objects.exists()
    assert not Item.objects.exists()
    assert not RequestResult.objects.exists()


def assert_both_refused(
    gateway: WriteGateway, clock: FakeClock, error: type[Exception], token: str | None = None
) -> None:
    for execute in (gateway.execute_operation, gateway.execute_change):
        with pytest.raises(error):
            execute(FormKind.DEPOSIT, token or issue_token(FormKind.DEPOSIT, clock), never)
    assert_nothing_stored()


def test_dat_010_operation_is_posted_under_the_token_id(gateway: WriteGateway, clock: FakeClock):
    lego = make_envelope().id
    token = issue_token(FormKind.DEPOSIT, clock)
    clock.advance(5)
    posted = gateway.execute_operation(FormKind.DEPOSIT, token, deposit(lego))

    assert (posted.operation_id, posted.posted_at_utc_ms) == (token.split(":")[0], NOW + 5)
    assert LedgerStore().envelope_balance(lego) == 100


def test_dat_017_not_ready_blocks_write(gateway: WriteGateway, clock: FakeClock):
    AppState.objects.update(is_ready=False)
    assert_both_refused(gateway, clock, BankNotReady)


def test_dat_012_check_must_pass_in_this_process(
    gateway: WriteGateway, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
):
    def locked() -> None:
        raise OperationalError("database is locked")

    # The next check cannot even withdraw the flag stored by the previous one.
    monkeypatch.setattr(startup, "ensure_app_state", locked)
    startup.run_startup_check()
    assert AppState.objects.get().is_ready is True
    assert_both_refused(gateway, clock, BankNotReady)


def test_dat_017_readiness_is_checked_again_after_settlement(clock: FakeClock, gateway: Any):
    class Damaging:
        def settle_due(self, now_utc_ms: int) -> None:
            AppState.objects.update(is_ready=False)

    assert_both_refused(DomainWriteGateway(clock, Damaging()), clock, BankNotReady)


def test_tim_018_result_is_looked_up_again_after_settlement(clock: FakeClock, gateway: Any):
    token = issue_token(FormKind.CREATE_PROFILE, clock)

    class Storing:
        """Stands for whatever may store the result between the two checks."""

        def settle_due(self, now_utc_ms: int) -> None:
            RequestResult.objects.create(
                request_id=token.split(":")[0],
                form_kind="create_profile",
                result={"by": "settler"},
                created_at_utc_ms=now_utc_ms,
            )

    result = DomainWriteGateway(clock, Storing()).execute_change(
        FormKind.CREATE_PROFILE, token, never
    )
    assert result == {"by": "settler"}


def test_dat_017_settle_due_cycles_requires_readiness(clock: FakeClock, gateway: Any):
    settled: list[int] = []

    class Recording:
        def settle_due(self, now_utc_ms: int) -> None:
            settled.append(now_utc_ms)

    recording = DomainWriteGateway(clock, Recording())
    recording.settle_due_cycles()
    assert settled == [NOW]

    AppState.objects.update(is_ready=False)
    with pytest.raises(BankNotReady):
        recording.settle_due_cycles()
    assert settled == [NOW]


def test_dat_017_invalid_token_is_rejected(gateway: WriteGateway, clock: FakeClock):
    assert_both_refused(gateway, clock, InvalidRequestToken, issue_token(FormKind.BONUS, clock))
    assert_both_refused(gateway, clock, InvalidRequestToken, "forged")


def test_dat_010_replay_returns_original(gateway: WriteGateway, clock: FakeClock):
    profile = make_profile()
    lego, bike = make_envelope(profile).id, make_envelope(profile).id
    token = issue_token(FormKind.DEPOSIT, clock)

    def plan(context: WriteContext) -> PlannedOperation:
        return PlannedOperation(
            [
                PlannedItem(envelope_id, ItemType.CHILD_DEPOSIT, halers)
                for envelope_id, halers in ((lego, 3), (bike, 1), (lego, 2))
            ]
        )

    first = gateway.execute_operation(FormKind.DEPOSIT, token, plan)
    clock.advance(1_000)
    assert gateway.execute_operation(FormKind.DEPOSIT, token, never) == first
    assert [item.delta_halers for item in first.items] == [3, 1, 2]
    assert (Operation.objects.count(), Item.objects.count()) == (1, 3)


def test_tim_018_replay_ignores_new_input(gateway: WriteGateway, clock: FakeClock):
    lego = make_envelope().id
    token = issue_token(FormKind.DEPOSIT, clock)
    first = gateway.execute_operation(FormKind.DEPOSIT, token, deposit(lego, 100))
    assert gateway.execute_operation(FormKind.DEPOSIT, token, deposit(lego, 999)) == first
    assert LedgerStore().envelope_balance(lego) == 100


def test_dat_010_rejected_operation_keeps_the_token_usable(gateway: WriteGateway, clock: FakeClock):
    lego = make_envelope().id
    token = issue_token(FormKind.WITHDRAWAL, clock)

    def withdraw(context: WriteContext) -> PlannedOperation:
        return PlannedOperation([PlannedItem(lego, ItemType.WITHDRAWAL, -100)])

    with pytest.raises(InsufficientFunds):
        gateway.execute_operation(FormKind.WITHDRAWAL, token, withdraw)
    assert_nothing_stored()

    gateway.execute_operation(
        FormKind.DEPOSIT, issue_token(FormKind.DEPOSIT, clock), deposit(lego, 100)
    )
    gateway.execute_operation(FormKind.WITHDRAWAL, token, withdraw)
    assert LedgerStore().envelope_balance(lego) == 0


def test_opr_016_item_and_end_of_a_rule_are_stored_together(
    gateway: WriteGateway, clock: FakeClock
):
    lego = make_envelope().id
    matching_id = BankStore().add_rule(lego, MatchingTerms(100), None, NOW)
    item = PlannedItem(lego, ItemType.CHILD_DEPOSIT, 100)

    def ending(*matching_ids: str) -> Plan:
        ended = [EndedRule(id, TerminationReason.EXPIRED) for id in matching_ids]
        return lambda context: PlannedOperation([item], ended)

    token = issue_token(FormKind.DEPOSIT, clock)
    with pytest.raises(UnknownId):
        gateway.execute_operation(FormKind.DEPOSIT, token, ending(matching_id, "unknown"))
    assert_nothing_stored()
    assert BankStore().open_rule(lego) is not None

    clock.advance(5)
    gateway.execute_operation(FormKind.DEPOSIT, token, ending(matching_id))
    assert LedgerStore().envelope_balance(lego) == 100
    rule = MatchingRule.objects.get()
    assert (rule.termination_reason, rule.recognized_at_utc_ms) == ("expired", NOW + 5)


def miss_twice(find: Callable[..., Any]) -> Callable[..., Any]:
    """Hide a stored result from both checks before the write, as if it was stored after them."""
    calls = 0

    def wrapped(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        return None if calls <= 2 else find(*args)

    return wrapped


def test_tim_018_stored_result_is_never_overwritten(
    gateway: WriteGateway, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
):
    token = issue_token(FormKind.CREATE_PROFILE, clock)
    first = gateway.execute_change(FormKind.CREATE_PROFILE, token, add_profile("Eva"))
    stored = RequestResult.objects.values().get()
    clock.advance(1_000)

    monkeypatch.setattr(gateway_module, "_find_result", miss_twice(gateway_module._find_result))
    assert gateway.execute_change(FormKind.CREATE_PROFILE, token, add_profile("Jan")) == first
    assert RequestResult.objects.values().get() == stored
    assert Profile.objects.get().name == "Eva"


def test_dat_010_used_operation_id_returns_the_original(
    gateway: WriteGateway, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
):
    lego = make_envelope().id
    token = issue_token(FormKind.DEPOSIT, clock)
    first = gateway.execute_operation(FormKind.DEPOSIT, token, deposit(lego))

    find = miss_twice(LedgerStore().find_operation)
    monkeypatch.setattr(LedgerStore, "find_operation", lambda self, *args: find(*args))
    assert gateway.execute_operation(FormKind.DEPOSIT, token, deposit(lego, 999)) == first
    assert LedgerStore().envelope_balance(lego) == 100


def test_dat_010_other_integrity_error_propagates(gateway: WriteGateway, clock: FakeClock):
    def change(context: WriteContext) -> dict[str, Any]:
        Profile.objects.create(id=new_id(), name="")
        return {}

    with pytest.raises(IntegrityError, match="profile_name_length"):
        gateway.execute_change(
            FormKind.CREATE_PROFILE, issue_token(FormKind.CREATE_PROFILE, clock), change
        )
    assert_nothing_stored()


def test_opr_028_change_replay(gateway: WriteGateway, clock: FakeClock):
    token = issue_token(FormKind.CREATE_PROFILE, clock)

    def change(context: WriteContext) -> dict[str, Any]:
        return {**add_profile("Eva")(context), "pair": (context.now_utc_ms, None)}

    first = gateway.execute_change(FormKind.CREATE_PROFILE, token, change)
    clock.advance(1_000)
    assert gateway.execute_change(FormKind.CREATE_PROFILE, token, never) == first
    assert first == {"profile_id": Profile.objects.get().id, "pair": [NOW, None]}
    stored = RequestResult.objects.get()
    assert (stored.form_kind, stored.created_at_utc_ms) == ("create_profile", NOW)


def test_opr_028_empty_result_is_a_result(gateway: WriteGateway, clock: FakeClock):
    token = issue_token(FormKind.EDIT_ENVELOPE, clock)
    assert gateway.execute_change(FormKind.EDIT_ENVELOPE, token, lambda context: {}) == {}
    assert gateway.execute_change(FormKind.EDIT_ENVELOPE, token, never) == {}


def test_opr_028_failed_change_stores_nothing(gateway: WriteGateway, clock: FakeClock):
    token = issue_token(FormKind.CREATE_PROFILE, clock)

    def failing(context: WriteContext) -> dict[str, Any]:
        add_profile("Eva")(context)
        raise RuntimeError("crash after a write")

    with pytest.raises(RuntimeError, match="crash after a write"):
        gateway.execute_change(FormKind.CREATE_PROFILE, token, failing)
    assert not Profile.objects.exists()
    assert_nothing_stored()

    gateway.execute_change(FormKind.CREATE_PROFILE, token, add_profile("Eva"))
    assert Profile.objects.count() == 1


@pytest.mark.parametrize("late_ms", [0, 1])
def test_tim_002_due_cycle_is_settled_first(gateway: WriteGateway, clock: FakeClock, late_ms: int):
    make_configuration(
        next_cycle_scheduled_for=CYCLE_MS,
        # The Sunday before that instant, so that the following cycle comes after it.
        next_cycle_requested_local_date=datetime.date(2027, 1, 10),
    )
    clock.set(CYCLE_MS + late_ms)

    def change(context: WriteContext) -> dict[str, Any]:
        return {"settled": list(CompletedCycle.objects.values_list("cycle_id", flat=True))}

    token = issue_token(FormKind.CREATE_PROFILE, clock)
    result = gateway.execute_change(FormKind.CREATE_PROFILE, token, change)
    assert result == {"settled": [str(CYCLE_MS)]}


def test_tim_002_cycle_due_in_1_ms_does_not_block(gateway: WriteGateway, clock: FakeClock):
    make_configuration(next_cycle_scheduled_for=CYCLE_MS)
    clock.set(CYCLE_MS - 1)
    token = issue_token(FormKind.DEPOSIT, clock)
    gateway.execute_operation(FormKind.DEPOSIT, token, deposit(make_envelope().id))
    assert Operation.objects.count() == 1


def test_dat_010_replay_works_while_a_cycle_is_due(gateway: WriteGateway, clock: FakeClock):
    make_configuration(next_cycle_scheduled_for=NOW + 1)
    token = issue_token(FormKind.DEPOSIT, clock)
    first = gateway.execute_operation(FormKind.DEPOSIT, token, deposit(make_envelope().id))
    clock.advance(1)

    class Failing:
        def settle_due(self, now_utc_ms: int) -> None:
            raise LedgerInconsistent

    failing = DomainWriteGateway(clock, Failing())
    assert failing.execute_operation(FormKind.DEPOSIT, token, never) == first
    # Any other write is refused.
    with pytest.raises(LedgerInconsistent):
        failing.execute_operation(FormKind.DEPOSIT, issue_token(FormKind.DEPOSIT, clock), never)


def test_tim_002_settled_cycles_survive_a_rejected_write(gateway: Any, clock: FakeClock):
    class Settling:
        def settle_due(self, now_utc_ms: int) -> None:
            Profile.objects.create(id=new_id(), name=f"settled {now_utc_ms}")

    lego = make_envelope().id
    settling = DomainWriteGateway(clock, Settling())
    with pytest.raises(InsufficientFunds):
        settling.execute_operation(
            FormKind.WITHDRAWAL,
            issue_token(FormKind.WITHDRAWAL, clock),
            lambda _: PlannedOperation([PlannedItem(lego, ItemType.WITHDRAWAL, -1)]),
        )
    assert Profile.objects.filter(name=f"settled {NOW}").exists()


def test_tim_002_one_time_for_the_due_check_and_the_posting(gateway: Any):
    class Ticking(FakeClock):
        def now_utc_ms(self) -> int:
            self.advance(1)
            return super().now_utc_ms()

    clock = Ticking(NOW)
    settled: list[int] = []

    class Recording:
        def settle_due(self, now_utc_ms: int) -> None:
            settled.append(now_utc_ms)

    token = issue_token(FormKind.DEPOSIT, clock)  # reads NOW + 1
    posted = DomainWriteGateway(clock, Recording()).execute_operation(
        FormKind.DEPOSIT, token, deposit(make_envelope().id)
    )
    assert (settled, posted.posted_at_utc_ms) == ([NOW + 2], NOW + 2)


@pytest.mark.django_db(transaction=True)
def test_dat_017_nested_write_fails_instead_of_blocking(gateway: WriteGateway, clock: FakeClock):
    def nested(context: WriteContext) -> dict[str, Any]:
        token = issue_token(FormKind.CREATE_PROFILE, clock)
        return gateway.execute_change(FormKind.CREATE_PROFILE, token, never)

    with pytest.raises(RuntimeError, match="durable"):
        gateway.execute_change(
            FormKind.CREATE_PROFILE, issue_token(FormKind.CREATE_PROFILE, clock), nested
        )
    assert_nothing_stored()


@pytest.mark.django_db(transaction=True)
def test_dat_017_writes_are_serialized(gateway: WriteGateway, clock: FakeClock):
    lego = make_envelope().id
    tokens = [[issue_token(FormKind.DEPOSIT, clock) for _ in range(5)] for _ in range(4)]
    start = threading.Barrier(4)
    errors: list[Exception] = []
    inside = 0
    overlaps: list[int] = []

    class Watching:
        """Runs outside a transaction, so only the gateway's lock keeps the threads apart."""

        def settle_due(self, now_utc_ms: int) -> None:
            nonlocal inside
            inside += 1
            threading.Event().wait(0.002)
            overlaps.append(inside)
            inside -= 1

    def work(own_tokens: list[str]) -> None:
        # A gateway for each thread: the lock belongs to the process, not to the object.
        own = DomainWriteGateway(clock, Watching())
        try:
            start.wait(timeout=10)
            for token in own_tokens:
                own.execute_operation(FormKind.DEPOSIT, token, deposit(lego))
                # The tick settles without any other write and must take the same lock.
                own.settle_due_cycles()
        except Exception as error:
            errors.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=work, args=(own_tokens,)) for own_tokens in tokens]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert overlaps == [1] * 40
    sequences = Operation.objects.order_by("operation_sequence").values_list(
        "operation_sequence", flat=True
    )
    assert list(sequences) == list(range(1, 21))
    assert LedgerStore().envelope_balance(lego) == 2_000


# Preview


def test_dat_011_preview_stores_nothing_but_due_interest(
    activated_gateway: WriteGateway, activated_bank: FakeClock
):
    bank = Bank(activated_gateway, activated_bank)
    bank.bonus(bank.savings, 100_000)
    bank.clock.set(SUNDAY + 5)
    before = Operation.objects.count()

    def read(context: WriteContext) -> tuple[int, int]:
        # Not allowed, but it must not stay stored.
        context.bank.add_profile("Jan")
        return context.now_utc_ms, context.ledger.envelope(bank.savings).balance_halers

    # The interest is in the balance.
    assert activated_gateway.preview(read) == (SUNDAY + 5, 101_000)
    assert Operation.objects.count() == before + 1
    assert not Profile.objects.filter(name="Jan").exists()
    assert activated_gateway.preview(read) == (SUNDAY + 5, 101_000)
    assert Operation.objects.count() == before + 1


def test_dat_017_preview_requires_readiness(gateway: Any, clock: FakeClock):
    class Damaging:
        def settle_due(self, now_utc_ms: int) -> None:
            AppState.objects.update(is_ready=False)

    with pytest.raises(BankNotReady):
        DomainWriteGateway(clock, Damaging()).preview(never)
    with pytest.raises(BankNotReady):
        gateway.preview(never)
