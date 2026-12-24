"""Django models: the bank (DAT-016) and the server-local tables, never exported (DAT-017).

The fields of the bank tables are those of the backup format (SCH-005) in snake_case. An absent
value is NULL. Whatever follows from other columns is not stored.

Constraints on one row or one table are here. Rules that span tables, UUID format and control
characters in texts are checked by the domain code.

The bare `..._id: str` lines tell pyright about the columns that Django adds for foreign keys.
"""

import datetime
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.db import models
from django.db.models import Q
from django.db.models.functions import Cast, Left, Length
from django.db.models.lookups import Exact, Range

from domain.interest import RatePeriod
from domain.money import MAX_MONEY_HALERS
from domain.text import NAME_MAX_LENGTH, NOTE_MAX_LENGTH

# A UUID; `interest:` with the largest 64-bit cycle ID fits too.
ID_LENGTH = 36

# How Django's Argon2 hasher starts every hash.
ARGON2ID_PREFIX = "argon2$argon2id$"

MAX_RATE_UNITS_ANY_PERIOD = max(period.max_rate_units for period in RatePeriod)


def _range(table: str, field: str, minimum: Any, maximum: Any) -> models.CheckConstraint:
    """Allow `minimum` to `maximum`, and NULL if the column does."""
    return models.CheckConstraint(
        condition=Q(**{f"{field}__range": (minimum, maximum)}), name=f"{table}_{field}_range"
    )


def _known(table: str, field: str, *values: str) -> models.CheckConstraint:
    """Allow only the listed values, and NULL if the column does."""
    return models.CheckConstraint(
        condition=Q(**{f"{field}__in": values}), name=f"{table}_{field}_known"
    )


def _length(table: str, field: str, minimum: int, maximum: int) -> models.CheckConstraint:
    """Limit the length in code points; SQLite ignores the `max_length` of a column."""
    return models.CheckConstraint(
        condition=Range(Length(field), (minimum, maximum)), name=f"{table}_{field}_length"
    )


def _both_or_neither(first: str, second: str) -> Q:
    return Q(**{f"{first}__isnull": True, f"{second}__isnull": True}) | Q(
        **{f"{first}__isnull": False, f"{second}__isnull": False}
    )


class Profile(models.Model):
    """A child. The default envelope is the one with `is_default`."""

    id = models.CharField(max_length=ID_LENGTH, primary_key=True)
    name = models.CharField(max_length=NAME_MAX_LENGTH)
    archived = models.BooleanField(default=False)

    class Meta:
        db_table = "profiles"
        constraints = (_length("profile", "name", 1, NAME_MAX_LENGTH),)

    def __str__(self) -> str:
        return f"profile {self.id}"


class Envelope(models.Model):
    id = models.CharField(max_length=ID_LENGTH, primary_key=True)
    profile = models.ForeignKey(Profile, on_delete=models.PROTECT, related_name="envelopes")
    profile_id: str
    name = models.CharField(max_length=NAME_MAX_LENGTH)
    description = models.CharField(max_length=NOTE_MAX_LENGTH, default="", blank=True)
    # NULL: no goal (OPR-023).
    target_amount_halers = models.BigIntegerField(null=True, blank=True)
    # NULL: the global rate applies. 0 is a rate of its own (TIM-022).
    custom_rate_units = models.IntegerField(null=True, blank=True)
    archived = models.BooleanField(default=False)
    is_default = models.BooleanField(default=False)

    class Meta:
        db_table = "envelopes"
        constraints = (
            _length("envelope", "name", 1, NAME_MAX_LENGTH),
            _length("envelope", "description", 0, NOTE_MAX_LENGTH),
            _range("envelope", "target_amount_halers", 1, MAX_MONEY_HALERS),
            _range("envelope", "custom_rate_units", 0, MAX_RATE_UNITS_ANY_PERIOD),
            models.UniqueConstraint(
                fields=("profile",),
                condition=Q(is_default=True),
                name="envelope_single_default_per_profile",
            ),
        )

    def __str__(self) -> str:
        return f"envelope {self.id}"


class MatchingRule(models.Model):
    """A matching rule; it is active until it has a termination reason (OPR-019)."""

    matching_id = models.CharField(max_length=ID_LENGTH, primary_key=True)
    envelope = models.ForeignKey(Envelope, on_delete=models.PROTECT, related_name="matching_rules")
    envelope_id: str
    coefficient_hundredths = models.IntegerField()
    # 0: no minimum (OPR-014).
    min_deposit_halers = models.BigIntegerField()
    # NULL: no budget limit.
    total_budget_halers = models.BigIntegerField(null=True, blank=True)
    # Both NULL: no end. The instant decides; the date is what the parent entered (OPR-013).
    expires_date = models.DateField(null=True, blank=True)
    expires_at_utc_ms = models.PositiveBigIntegerField(null=True, blank=True)
    # Both NULL: the rule is active.
    termination_reason = models.CharField(max_length=32, null=True, blank=True)  # noqa: DJ001 - absence is NULL
    recognized_at_utc_ms = models.PositiveBigIntegerField(null=True, blank=True)
    created_at_utc_ms = models.PositiveBigIntegerField()

    class Meta:
        db_table = "matching_rules"
        constraints = (
            _range("matching_rule", "coefficient_hundredths", 1, 1000),
            _range("matching_rule", "min_deposit_halers", 0, MAX_MONEY_HALERS),
            _range("matching_rule", "total_budget_halers", 1, MAX_MONEY_HALERS),
            _range(
                "matching_rule",
                "expires_date",
                datetime.date(2000, 1, 1),
                datetime.date(2100, 12, 31),
            ),
            models.CheckConstraint(
                condition=_both_or_neither("expires_date", "expires_at_utc_ms"),
                name="matching_rule_expiry_complete",
            ),
            _known(
                "matching_rule",
                "termination_reason",
                "disabledByParent",
                "disabledArchivedEnvelope",
                "disabledArchivedProfile",
                "expired",
                "exhausted",
            ),
            models.CheckConstraint(
                condition=_both_or_neither("termination_reason", "recognized_at_utc_ms"),
                name="matching_rule_termination_complete",
            ),
            models.UniqueConstraint(
                fields=("envelope",),
                condition=Q(termination_reason__isnull=True),
                name="matching_rule_single_active_per_envelope",
            ),
        )

    def __str__(self) -> str:
        return f"matching rule {self.matching_id}"


class ImmutableRowError(Exception):
    """Code tried to change or delete a posted row; a defect, not a parent's mistake."""


class PostedRow(models.Model):
    """A row that can only be inserted (DAT-002)."""

    class Meta:
        abstract = True

    def save(self, **kwargs: Any) -> None:
        if not self._state.adding:
            raise ImmutableRowError(f"{self} is posted and cannot be changed")
        # Without this, a new object with a used primary key would update the old row.
        kwargs["force_insert"] = True
        super().save(**kwargs)

    def delete(self, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise ImmutableRowError(f"{self} is posted and cannot be deleted")


class CompletedCycle(PostedRow):
    """A settled interest cycle (TIM-003), also when it paid no interest."""

    cycle_id = models.CharField(max_length=ID_LENGTH, primary_key=True)
    scheduled_for = models.PositiveBigIntegerField()
    actual_processed_at_utc_ms = models.PositiveBigIntegerField()

    class Meta:
        db_table = "completed_cycles"
        constraints = (
            models.CheckConstraint(
                condition=Q(cycle_id=Cast("scheduled_for", models.TextField())),
                name="completed_cycle_id_is_scheduled_for",
            ),
        )

    def __str__(self) -> str:
        return f"cycle {self.cycle_id}"


class CompletedCycleRow(PostedRow):
    """Interest calculation of one envelope in one cycle, also when the result is 0 (TIM-024)."""

    cycle = models.ForeignKey(CompletedCycle, on_delete=models.PROTECT, related_name="rows")
    cycle_id: str
    child = models.ForeignKey(Profile, on_delete=models.PROTECT, related_name="cycle_rows")
    child_id: str
    envelope = models.ForeignKey(Envelope, on_delete=models.PROTECT, related_name="cycle_rows")
    envelope_id: str
    base_halers = models.BigIntegerField()
    rate_units = models.IntegerField()
    rate_source_kind = models.CharField(max_length=16)
    interest_halers = models.BigIntegerField()
    capped = models.BooleanField()
    carry_after = models.IntegerField()

    class Meta:
        db_table = "completed_cycle_rows"
        constraints = (
            _range("completed_cycle_row", "base_halers", 0, MAX_MONEY_HALERS),
            _range("completed_cycle_row", "rate_units", 0, MAX_RATE_UNITS_ANY_PERIOD),
            _known("completed_cycle_row", "rate_source_kind", "global", "individual"),
            _range("completed_cycle_row", "interest_halers", 0, MAX_MONEY_HALERS),
            # Always below the divisor of the rate period (TIM-022 point 4).
            _range("completed_cycle_row", "carry_after", 0, 519_999),
            models.UniqueConstraint(
                fields=("cycle", "envelope"), name="completed_cycle_row_single_per_envelope"
            ),
        )

    def __str__(self) -> str:
        return f"cycle {self.cycle_id}, envelope {self.envelope_id}"


class Operation(PostedRow):
    """One atomic operation; `operation_sequence` gives the ledger order (DAT-013)."""

    # A UUID, or `interest:<cycle_id>` for interest (SCH-003).
    operation_id = models.CharField(max_length=ID_LENGTH, primary_key=True)
    operation_sequence = models.PositiveBigIntegerField(unique=True)
    posted_at_utc_ms = models.PositiveBigIntegerField()

    class Meta:
        db_table = "operations"
        constraints = (
            models.CheckConstraint(
                condition=Q(operation_sequence__gte=1), name="operation_sequence_positive"
            ),
        )

    def __str__(self) -> str:
        return f"operation {self.operation_id}"


class Item(PostedRow):
    """One balance change of one envelope."""

    item_id = models.CharField(max_length=ID_LENGTH, primary_key=True)
    operation = models.ForeignKey(Operation, on_delete=models.PROTECT, related_name="items")
    operation_id: str
    # Order within the operation, from 1. Not exported: the order of the array carries it.
    position = models.PositiveIntegerField()
    child = models.ForeignKey(Profile, on_delete=models.PROTECT, related_name="items")
    child_id: str
    envelope = models.ForeignKey(Envelope, on_delete=models.PROTECT, related_name="items")
    envelope_id: str
    envelope_name_at_time = models.CharField(max_length=NAME_MAX_LENGTH)
    type = models.CharField(max_length=16)
    balance_delta_halers = models.BigIntegerField()
    note = models.CharField(max_length=NOTE_MAX_LENGTH, default="", blank=True)
    # The rest is NULL unless the type has the field (SCH-005 point 19).
    correction_category = models.CharField(max_length=16, null=True, blank=True)  # noqa: DJ001 - absence is NULL
    correction_ref_item = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="corrections"
    )
    correction_ref_item_id: str | None
    matching = models.ForeignKey(
        MatchingRule, on_delete=models.PROTECT, null=True, blank=True, related_name="items"
    )
    matching_id: str | None
    matching_reason = models.CharField(max_length=16, null=True, blank=True)  # noqa: DJ001 - absence is NULL
    source_deposit_item = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="matching_items"
    )
    source_deposit_item_id: str | None
    cycle = models.ForeignKey(
        CompletedCycle, on_delete=models.PROTECT, null=True, blank=True, related_name="items"
    )
    cycle_id: str | None

    class Meta:
        db_table = "items"
        constraints = (
            _length("item", "envelope_name_at_time", 1, NAME_MAX_LENGTH),
            _length("item", "note", 0, NOTE_MAX_LENGTH),
            _known(
                "item",
                "type",
                "CHILD_DEPOSIT",
                "PARENT_BONUS",
                "MATCHING",
                "INTEREST",
                "WITHDRAWAL",
                "TRANSFER",
                "CORRECTION",
            ),
            models.CheckConstraint(
                condition=Q(balance_delta_halers__range=(-MAX_MONEY_HALERS, MAX_MONEY_HALERS))
                & ~Q(balance_delta_halers=0),
                name="item_balance_delta_halers_range",
            ),
            # A CHECK that evaluates to NULL passes, so required fields need an explicit isnull.
            models.CheckConstraint(
                condition=Q(type="CORRECTION", correction_category__isnull=False)
                | (
                    ~Q(type="CORRECTION")
                    & Q(correction_category__isnull=True, correction_ref_item__isnull=True)
                ),
                name="item_correction_fields",
            ),
            _known(
                "item",
                "correction_category",
                "ownDeposits",
                "bonuses",
                "interests",
                "withdrawals",
                "none",
            ),
            models.CheckConstraint(
                condition=Q(type="INTEREST", cycle__isnull=False)
                | (~Q(type="INTEREST") & Q(cycle__isnull=True)),
                name="item_cycle_fields",
            ),
            models.CheckConstraint(
                condition=Q(
                    type="MATCHING",
                    matching__isnull=False,
                    source_deposit_item__isnull=False,
                    matching_reason__isnull=True,
                )
                | (
                    Q(type="CHILD_DEPOSIT", source_deposit_item__isnull=True)
                    & _both_or_neither("matching", "matching_reason")
                )
                | (
                    ~Q(type__in=("MATCHING", "CHILD_DEPOSIT"))
                    & Q(
                        matching__isnull=True,
                        source_deposit_item__isnull=True,
                        matching_reason__isnull=True,
                    )
                ),
                name="item_matching_fields",
            ),
            _known(
                "item",
                "matching_reason",
                "inactive",
                "expired",
                "belowMinimum",
                "exhausted",
                "zeroNoItem",
                "capped",
                "applied",
            ),
            models.UniqueConstraint(
                fields=("operation", "position"), name="item_single_position_in_operation"
            ),
            models.UniqueConstraint(
                fields=("envelope", "cycle"),
                condition=Q(type="INTEREST"),
                name="item_single_interest_per_cycle",
            ),
        )

    def __str__(self) -> str:
        return f"item {self.item_id}"


class BankConfiguration(models.Model):
    """The single row of settings, schedule and next cycle; there is none before activation."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    bank_zone_id = models.CharField(max_length=64)
    rate_period = models.CharField(max_length=8)
    global_rate_units = models.IntegerField()
    activated_at = models.PositiveBigIntegerField()
    # ISO 8601: 1 is Monday.
    schedule_day = models.PositiveSmallIntegerField()
    schedule_local_time = models.TimeField()
    # The next cycle's ID is its `scheduled_for` in decimal (TIM-017), so it is not stored.
    next_cycle_requested_local_date = models.DateField()
    next_cycle_requested_local_time = models.TimeField()
    next_cycle_scheduled_for = models.PositiveBigIntegerField()
    next_cycle_zone_id = models.CharField(max_length=64)
    next_cycle_utc_offset_seconds = models.IntegerField()

    class Meta:
        db_table = "bank_configuration"
        constraints = (
            models.CheckConstraint(condition=Q(id=1), name="bank_configuration_single_row"),
            _range("bank_configuration", "schedule_day", 1, 7),
            models.CheckConstraint(
                condition=Q(
                    *(
                        Q(
                            rate_period=period.value,
                            global_rate_units__range=(0, period.max_rate_units),
                        )
                        for period in RatePeriod
                    ),
                    _connector=Q.OR,
                ),
                name="bank_configuration_global_rate_units_range",
            ),
        )

    def __str__(self) -> str:
        return "bank_configuration"


class AppState(models.Model):
    """The single row of server state (DAT-017 point 2); get it with `ensure_app_state()`."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    is_ready = models.BooleanField(default=False)
    # Name of the last applied `persistence` migration; empty until the startup check sets it.
    schema_version = models.CharField(max_length=255, default="", blank=True)
    # Signs request tokens (TIM-018). A secret: keep it out of logs, exports and __str__.
    token_key = models.CharField(max_length=64)
    # The planned instant of the last cycle whose interest banner was closed (section 7 point 3).
    # NULL: none was. Not a foreign key, because an import replaces the cycles.
    closed_cycle_utc_ms = models.PositiveBigIntegerField(null=True, blank=True)

    class Meta:
        db_table = "app_state"
        constraints = (
            models.CheckConstraint(condition=models.Q(id=1), name="app_state_single_row"),
            # With an empty key anyone could sign a token.
            _length("app_state", "token_key", 1, 64),
        )

    def __str__(self) -> str:
        return f"app_state(is_ready={self.is_ready}, schema_version={self.schema_version!r})"


class RequestResult(models.Model):
    """Stored result of a completed request, returned when the request repeats (TIM-018)."""

    # Canonical UUID text, like all IDs; UUIDField would drop the hyphens in SQLite.
    request_id = models.CharField(max_length=36, primary_key=True)
    form_kind = models.CharField(max_length=64)
    result = models.JSONField()
    created_at_utc_ms = models.BigIntegerField()

    class Meta:
        db_table = "request_results"

    def __str__(self) -> str:
        return f"{self.form_kind} {self.request_id}"


class ParentAccount(AbstractBaseUser):
    """A parent who can sign in; all have the same rights (section 6 point 1). Never exported."""

    # Already cleaned and case-folded by the domain code, so that UNIQUE ignores case.
    sign_in_name = models.CharField(max_length=NAME_MAX_LENGTH, unique=True)
    display_name = models.CharField(max_length=NAME_MAX_LENGTH)
    # Consecutive failed sign-ins and the lock that follows from them (section 6 point 6).
    failed_attempts = models.PositiveIntegerField(default=0)
    # NULL: not locked.
    locked_until_utc_ms = models.PositiveBigIntegerField(null=True, blank=True)
    # Removes the column of the base class; the app does not use it.
    last_login = None  # pyright: ignore[reportAssignmentType] - Django's way to drop a field

    USERNAME_FIELD = "sign_in_name"

    class Meta:
        db_table = "parent_accounts"
        constraints = (
            _length("parent_account", "sign_in_name", 1, NAME_MAX_LENGTH),
            _length("parent_account", "display_name", 1, NAME_MAX_LENGTH),
            # Not `startswith`: that is LIKE, which ignores case in SQLite.
            models.CheckConstraint(
                condition=Exact(Left("password", len(ARGON2ID_PREFIX)), ARGON2ID_PREFIX),
                name="parent_account_password_argon2id",
            ),
        )

    def __str__(self) -> str:
        return f"parent account {self.pk}"
