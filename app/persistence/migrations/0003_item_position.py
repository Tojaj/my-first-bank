"""Order of the items within an operation (DAT-010)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("persistence", "0002_bank_tables")]

    operations = [
        migrations.AddField(
            model_name="item",
            name="position",
            # Only SQL needs the default: no released code could post an item before this.
            field=models.PositiveIntegerField(default=1),
            preserve_default=False,
        ),
        migrations.AddConstraint(
            model_name="item",
            constraint=models.UniqueConstraint(
                fields=("operation", "position"), name="item_single_position_in_operation"
            ),
        ),
    ]
