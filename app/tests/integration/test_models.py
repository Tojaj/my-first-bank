"""Bank tables: what the database itself refuses (issue #34)."""

import datetime
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from django.db import IntegrityError, connection, models, transaction
from django.db.models import ProtectedError

from persistence.models import (
    BankConfiguration,
    CompletedCycle,
    CompletedCycleRow,
    Envelope,
    ImmutableRowError,
    Item,
    MatchingRule,
    Operation,
    Profile,
)

pytestmark = pytest.mark.django_db

MAX = 9_999_999_999
CYCLE_MS = 1_800_000_000_000
BANK_TABLES = (
    Profile,
    Envelope,
    Operation,
    Item,
    CompletedCycle,
    CompletedCycleRow,
    MatchingRule,
    BankConfiguration,
)


@contextmanager
def refused(constraint: str) -> Iterator[None]:
    """Expect an IntegrityError that names `constraint` (or `table.column` for UNIQUE)."""
    with pytest.raises(IntegrityError, match=rf"{constraint}\b"), transaction.atomic():
        yield


def new_id() -> str:
    return str(uuid.uuid4())


def make_profile() -> Profile:
    return Profile.objects.create(id=new_id(), name="Eva")


def make_envelope(profile: Profile | None = None, **fields: Any) -> Envelope:
    values = {"id": new_id(), "profile": profile or make_profile(), "name": "Lego"}
    return Envelope.objects.create(**(values | fields))


def make_operation(sequence: int = 1, **fields: Any) -> Operation:
    values = {"operation_id": new_id(), "operation_sequence": sequence, "posted_at_utc_ms": 1}
    return Operation.objects.create(**(values | fields))


def make_item(operation: Operation, envelope: Envelope, **fields: Any) -> Item:
    values = {
        "item_id": new_id(),
        "operation": operation,
        "position": Item.objects.filter(operation=operation).count() + 1,
        "child_id": envelope.profile_id,
        "envelope": envelope,
        "envelope_name_at_time": envelope.name,
        "type": "PARENT_BONUS",
        "balance_delta_halers": 100,
    }
    return Item.objects.create(**(values | fields))


def make_cycle(scheduled_for: int = CYCLE_MS, **fields: Any) -> CompletedCycle:
    values = {
        "cycle_id": str(scheduled_for),
        "scheduled_for": scheduled_for,
        "actual_processed_at_utc_ms": scheduled_for + 5,
    }
    return CompletedCycle.objects.create(**(values | fields))


def make_cycle_row(cycle: CompletedCycle, envelope: Envelope, **fields: Any) -> CompletedCycleRow:
    values = {
        "cycle": cycle,
        "child_id": envelope.profile_id,
        "envelope": envelope,
        "base_halers": 40_000,
        "rate_units": 100,
        "rate_source_kind": "global",
        "interest_halers": 400,
        "capped": False,
        "carry_after": 0,
    }
    return CompletedCycleRow.objects.create(**(values | fields))


def make_rule(envelope: Envelope, **fields: Any) -> MatchingRule:
    values = {
        "matching_id": new_id(),
        "envelope": envelope,
        "coefficient_hundredths": 50,
        "min_deposit_halers": 0,
        "created_at_utc_ms": 1,
    }
    return MatchingRule.objects.create(**(values | fields))


def make_configuration(**fields: Any) -> BankConfiguration:
    values = {
        "bank_zone_id": "Europe/Prague",
        "rate_period": "week",
        "global_rate_units": 100,
        "activated_at": 1,
        "schedule_day": 7,
        "schedule_local_time": datetime.time(18, 0),
        "next_cycle_requested_local_date": datetime.date(2027, 1, 3),
        "next_cycle_requested_local_time": datetime.time(18, 0),
        "next_cycle_scheduled_for": CYCLE_MS,
        "next_cycle_zone_id": "Europe/Prague",
        "next_cycle_utc_offset_seconds": 3600,
    }
    return BankConfiguration.objects.create(**(values | fields))


def test_dat_016_table_names():
    assert {model._meta.db_table for model in BANK_TABLES} == {
        "profiles",
        "envelopes",
        "operations",
        "items",
        "completed_cycles",
        "completed_cycle_rows",
        "matching_rules",
        "bank_configuration",
    }


def test_dat_016_unique_ids():
    envelope = make_envelope()
    operation = make_operation(1)
    item = make_item(operation, envelope)
    with refused("operations.operation_id"):
        make_operation(2, operation_id=operation.operation_id)
    with refused("operations.operation_sequence"):
        make_operation(1)
    with refused("items.item_id"):
        make_item(operation, envelope, item_id=item.item_id)


def test_dat_010_item_position_is_unique_and_not_negative():
    envelope = make_envelope()
    operation = make_operation(1)
    make_item(operation, envelope, position=1)
    make_item(make_operation(2), envelope, position=1)
    with refused("items.operation_id, items.position"):
        make_item(operation, envelope, position=1)
    with refused("position"):
        make_item(operation, envelope, position=-1)


def test_dat_016_links_are_protected_and_indexed():
    found = set()
    for model in BANK_TABLES:
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(cursor, model._meta.db_table)
        # Not the unique ones: some cover only a part of the rows.
        indexed = {c["columns"][0] for c in constraints.values() if c["index"] and not c["unique"]}
        for field in model._meta.concrete_fields:
            if isinstance(field, models.ForeignKey):
                found.add(f"{model._meta.db_table}.{field.column}")
                assert field.remote_field.on_delete is models.PROTECT, field
                assert field.column in indexed, field
    assert found == {
        "envelopes.profile_id",
        "items.operation_id",
        "items.child_id",
        "items.envelope_id",
        "items.correction_ref_item_id",
        "items.matching_id",
        "items.source_deposit_item_id",
        "items.cycle_id",
        "completed_cycle_rows.cycle_id",
        "completed_cycle_rows.child_id",
        "completed_cycle_rows.envelope_id",
        "matching_rules.envelope_id",
    }


def test_dat_016_protected_links():
    envelope = make_envelope()
    with pytest.raises(ProtectedError):
        envelope.profile.delete()
    make_item(make_operation(), envelope)
    with pytest.raises(ProtectedError):
        envelope.delete()


@pytest.mark.django_db(transaction=True)
def test_dat_016_orphan_is_refused_at_commit():
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        Envelope.objects.create(id=new_id(), profile_id=new_id(), name="Lego")
    assert not Envelope.objects.exists()


def test_dat_015_item_delta_range():
    envelope = make_envelope()
    operation = make_operation()
    for delta in (0, MAX + 1, -MAX - 1):
        with refused("item_balance_delta_halers_range"):
            make_item(operation, envelope, balance_delta_halers=delta)
    for delta in (MAX, -MAX):
        item = make_item(operation, envelope, balance_delta_halers=delta)
        item.refresh_from_db()
        assert item.balance_delta_halers == delta


def test_dat_013_sequence_is_positive():
    with refused("operation_sequence_positive"):
        make_operation(0)


def test_sch_001_instants_are_not_negative():
    # Django adds this CHECK to PositiveBigIntegerField itself, named after the column.
    with refused("posted_at_utc_ms"):
        make_operation(posted_at_utc_ms=-1)
    with refused("actual_processed_at_utc_ms"):
        make_cycle(actual_processed_at_utc_ms=-1)


def test_opr_022_single_default_envelope():
    profile = make_profile()
    make_envelope(profile, is_default=True)
    make_envelope(profile)
    make_envelope(is_default=True)
    with refused("envelopes.profile_id"):
        make_envelope(profile, is_default=True)


def test_opr_023_target_amount_range():
    for target in (None, 1, MAX):
        make_envelope(target_amount_halers=target)
    for target in (0, MAX + 1):
        with refused("envelope_target_amount_halers_range"):
            make_envelope(target_amount_halers=target)


def test_tim_022_custom_rate_range():
    for rate in (None, 0, 520_000):
        make_envelope(custom_rate_units=rate)
    for rate in (-1, 520_001):
        with refused("envelope_custom_rate_units_range"):
            make_envelope(custom_rate_units=rate)


def test_sch_005_text_lengths():
    # SQLite ignores the length of a varchar, so these need their own constraints.
    profile = make_profile()
    envelope = make_envelope(profile, name="ž" * 30, description="ž" * 200)
    operation = make_operation()
    make_item(operation, envelope, note="ž" * 200)
    for name in ("", "x" * 31):
        with refused("profile_name_length"):
            Profile.objects.create(id=new_id(), name=name)
        with refused("envelope_name_length"):
            make_envelope(profile, name=name)
        with refused("item_envelope_name_at_time_length"):
            make_item(operation, envelope, envelope_name_at_time=name)
    with refused("envelope_description_length"):
        make_envelope(profile, description="x" * 201)
    with refused("item_note_length"):
        make_item(operation, envelope, note="x" * 201)


def test_opr_021_single_active_rule():
    envelope = make_envelope()
    ended = {"termination_reason": "disabledByParent", "recognized_at_utc_ms": 2}
    make_rule(envelope, **ended)
    make_rule(envelope, **ended)
    make_rule(envelope)
    make_rule(make_envelope())
    with refused("matching_rules.envelope_id"):
        make_rule(envelope)


def test_opr_012_opr_014_matching_rule_ranges():
    envelope = make_envelope()
    ended = {"termination_reason": "expired", "recognized_at_utc_ms": 2}
    for fields in (
        {"coefficient_hundredths": 1, "min_deposit_halers": MAX, "total_budget_halers": 1},
        {"coefficient_hundredths": 1000, "total_budget_halers": MAX},
    ):
        make_rule(envelope, **ended, **fields)
    for field, values in {
        "coefficient_hundredths": (0, 1001),
        "min_deposit_halers": (-1, MAX + 1),
        "total_budget_halers": (0, MAX + 1),
    }.items():
        for value in values:
            with refused(f"matching_rule_{field}_range"):
                make_rule(envelope, **ended, **{field: value})


def test_opr_013_rule_end_has_both_date_and_instant():
    first, last = datetime.date(2000, 1, 1), datetime.date(2100, 12, 31)
    for date in (first, last):
        make_rule(make_envelope(), expires_date=date, expires_at_utc_ms=5)
    envelope = make_envelope()
    for fields in ({"expires_date": last}, {"expires_at_utc_ms": 5}):
        with refused("matching_rule_expiry_complete"):
            make_rule(envelope, **fields)
    day = datetime.timedelta(days=1)
    for date in (first - day, last + day):
        with refused("matching_rule_expires_date_range"):
            make_rule(envelope, expires_date=date, expires_at_utc_ms=5)


def test_opr_019_rule_termination_is_complete():
    envelope = make_envelope()
    for fields in ({"termination_reason": "expired"}, {"recognized_at_utc_ms": 5}):
        with refused("matching_rule_termination_complete"):
            make_rule(envelope, **fields)
    with refused("matching_rule_termination_reason_known"):
        make_rule(envelope, termination_reason="paused", recognized_at_utc_ms=5)


def test_tim_003_single_interest_item_per_cycle():
    envelope = make_envelope()
    other = make_envelope(envelope.profile)
    cycle, next_cycle = make_cycle(), make_cycle(CYCLE_MS + 1)
    operation = make_operation(operation_id=f"interest:{cycle.cycle_id}")
    make_item(operation, envelope, type="INTEREST", cycle=cycle)
    make_item(operation, other, type="INTEREST", cycle=cycle)
    make_item(make_operation(2), envelope, type="INTEREST", cycle=next_cycle)
    with refused("items.envelope_id, items.cycle_id"):
        make_item(make_operation(3), envelope, type="INTEREST", cycle=cycle)


def test_tim_017_cycle_id_is_its_instant():
    make_cycle()
    with refused("completed_cycles.cycle_id"):
        make_cycle()
    for cycle_id in (str(CYCLE_MS + 1), f"0{CYCLE_MS}"):
        with refused("completed_cycle_id_is_scheduled_for"):
            make_cycle(cycle_id=cycle_id)


def test_tim_024_one_row_per_envelope_and_cycle():
    envelope = make_envelope()
    cycle = make_cycle()
    make_cycle_row(cycle, envelope)
    make_cycle_row(make_cycle(CYCLE_MS + 1), envelope)
    with refused("completed_cycle_rows.cycle_id, completed_cycle_rows.envelope_id"):
        make_cycle_row(cycle, envelope)


def test_sch_005_cycle_row_ranges():
    cycle = make_cycle()
    limits = {
        "base_halers": MAX,
        "rate_units": 520_000,
        "interest_halers": MAX,
        "carry_after": 519_999,
    }
    make_cycle_row(cycle, make_envelope(), **limits)
    make_cycle_row(cycle, make_envelope(), **dict.fromkeys(limits, 0))
    envelope = make_envelope()
    for field, maximum in limits.items():
        for value in (-1, maximum + 1):
            with refused(f"completed_cycle_row_{field}_range"):
                make_cycle_row(cycle, envelope, **{field: value})
    with refused("completed_cycle_row_rate_source_kind_known"):
        make_cycle_row(cycle, envelope, rate_source_kind="custom")


def test_sch_005_item_variant_fields():
    envelope = make_envelope()
    operation = make_operation()
    cycle, rule = make_cycle(), make_rule(envelope)

    deposit = make_item(operation, envelope, type="CHILD_DEPOSIT")
    matching = {"matching": rule, "source_deposit_item": deposit}
    for fields in (
        {"type": "CHILD_DEPOSIT", "matching": rule, "matching_reason": "applied"},
        {"type": "MATCHING", **matching},
        {"type": "INTEREST", "cycle": cycle},
        {"type": "CORRECTION", "correction_category": "none"},
        {"type": "CORRECTION", "correction_category": "bonuses", "correction_ref_item": deposit},
        {"type": "WITHDRAWAL"},
        {"type": "TRANSFER"},
    ):
        make_item(operation, envelope, **fields)

    for constraint, fields in (
        ("item_type_known", {"type": "FEE"}),
        ("item_correction_fields", {"type": "CORRECTION"}),
        ("item_correction_fields", {"type": "CORRECTION", "correction_ref_item": deposit}),
        ("item_correction_fields", {"type": "WITHDRAWAL", "correction_category": "none"}),
        ("item_correction_fields", {"type": "WITHDRAWAL", "correction_ref_item": deposit}),
        (
            "item_correction_category_known",
            {"type": "CORRECTION", "correction_category": "transfers"},
        ),
        ("item_cycle_fields", {"type": "INTEREST"}),
        ("item_cycle_fields", {"type": "WITHDRAWAL", "cycle": cycle}),
        ("item_matching_fields", {"type": "CHILD_DEPOSIT", "matching": rule}),
        ("item_matching_fields", {"type": "CHILD_DEPOSIT", "matching_reason": "applied"}),
        (
            "item_matching_fields",
            {"type": "CHILD_DEPOSIT", "matching_reason": "applied", **matching},
        ),
        ("item_matching_fields", {"type": "CHILD_DEPOSIT", "source_deposit_item": deposit}),
        ("item_matching_fields", {"type": "MATCHING", "matching": rule}),
        ("item_matching_fields", {"type": "MATCHING", "source_deposit_item": deposit}),
        ("item_matching_fields", {"type": "MATCHING", "matching_reason": "applied", **matching}),
        ("item_matching_fields", {"type": "PARENT_BONUS", "matching": rule}),
        ("item_matching_fields", {"type": "PARENT_BONUS", "source_deposit_item": deposit}),
        ("item_matching_fields", {"type": "PARENT_BONUS", "matching_reason": "applied"}),
        (
            "item_matching_reason_known",
            {"type": "CHILD_DEPOSIT", "matching": rule, "matching_reason": "paused"},
        ),
    ):
        with refused(constraint):
            make_item(operation, envelope, **fields)


def test_dat_016_bank_configuration_single_row():
    make_configuration()
    with refused("bank_configuration.id"):
        make_configuration()
    with refused("bank_configuration_single_row"):
        make_configuration(id=2)


def test_sch_005_bank_configuration_ranges():
    for day in (0, 8):
        with refused("bank_configuration_schedule_day_range"):
            make_configuration(schedule_day=day)
    for period, maximum in {"week": 10_000, "month": 40_000, "year": 520_000}.items():
        make_configuration(rate_period=period, global_rate_units=maximum).delete()
        with refused("bank_configuration_global_rate_units_range"):
            make_configuration(rate_period=period, global_rate_units=maximum + 1)
    with refused("bank_configuration_global_rate_units_range"):
        make_configuration(global_rate_units=-1)
    # An unknown period has no maximum rate, so the same constraint refuses it.
    with refused("bank_configuration_global_rate_units_range"):
        make_configuration(rate_period="day")


def test_dat_002_posted_rows_are_immutable():
    envelope = make_envelope()
    operation = make_operation()
    item = make_item(operation, envelope, note="first")
    for row in (operation, item, Operation.objects.get(), Item.objects.get()):
        with pytest.raises(ImmutableRowError):
            row.save()
        with pytest.raises(ImmutableRowError):
            row.delete()

    # A new object with a used ID must not turn into an UPDATE.
    with refused("operations.operation_id"):
        Operation(
            operation_id=operation.operation_id, operation_sequence=9, posted_at_utc_ms=9
        ).save()
    item.refresh_from_db()
    operation.refresh_from_db()
    assert (item.note, operation.operation_sequence) == ("first", 1)


def test_dat_002_completed_cycle_is_immutable():
    cycle = make_cycle()
    row = make_cycle_row(cycle, make_envelope())
    for saved in (cycle, row, CompletedCycle.objects.get(), CompletedCycleRow.objects.get()):
        with pytest.raises(ImmutableRowError):
            saved.save()
        with pytest.raises(ImmutableRowError):
            saved.delete()

    with refused("completed_cycles.cycle_id"):
        CompletedCycle(
            cycle_id=cycle.cycle_id, scheduled_for=CYCLE_MS, actual_processed_at_utc_ms=9
        ).save()
    with refused("completed_cycle_rows.id"):
        CompletedCycleRow(
            id=row.pk,
            cycle=cycle,
            child_id=row.child_id,
            envelope=make_envelope(),
            base_halers=0,
            rate_units=0,
            rate_source_kind="global",
            interest_halers=0,
            capped=False,
            carry_after=0,
        ).save()
    cycle.refresh_from_db()
    row.refresh_from_db()
    assert (cycle.actual_processed_at_utc_ms, row.interest_halers) == (CYCLE_MS + 5, 400)
