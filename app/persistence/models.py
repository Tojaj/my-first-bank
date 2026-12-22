"""Django models. For now only the server-local tables, which are never exported (DAT-017)."""

from django.db import models


class AppState(models.Model):
    """The single row of server state (DAT-017 point 2); get it with `ensure_app_state()`."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    is_ready = models.BooleanField(default=False)
    # Name of the last applied `persistence` migration; empty until the startup check sets it.
    schema_version = models.CharField(max_length=255, default="", blank=True)
    # Signs request tokens (TIM-018). A secret: keep it out of logs, exports and __str__.
    token_key = models.CharField(max_length=64)

    class Meta:
        db_table = "app_state"
        constraints = (
            models.CheckConstraint(condition=models.Q(id=1), name="app_state_single_row"),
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
