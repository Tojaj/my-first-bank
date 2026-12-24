from typing import Any

from django.db import migrations, models


def close_past_cycles(apps: Any, schema_editor: Any) -> None:
    """Without this, the update would announce all interest since the bank was set up."""
    cycles = apps.get_model("persistence", "CompletedCycle").objects
    latest = cycles.aggregate(latest=models.Max("scheduled_for"))["latest"]
    apps.get_model("persistence", "AppState").objects.update(closed_cycle_utc_ms=latest)


class Migration(migrations.Migration):
    dependencies = [
        ("persistence", "0005_token_key_length"),
    ]

    operations = [
        migrations.AddField(
            model_name="appstate",
            name="closed_cycle_utc_ms",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.RunPython(close_past_cycles, migrations.RunPython.noop),
    ]
