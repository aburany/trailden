# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The scale's weights get a table of their own, where they are stored encrypted (``training.sealing``).
Migration 0022 moves them.

One new table, nothing else is touched. The release before this one runs on a database that has it: it finds
the weights he typed in, and stores the scale's in the clear again. Going back drops the table: the scale's
weights come again after the next fetch (0022)."""

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_worker_heartbeat"),
        ("training", "0020_home_cards"),
    ]

    operations = [
        migrations.CreateModel(
            name="ScaleWeight",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("source_id", models.BigIntegerField()),
                ("measured_at", models.DateTimeField()),
                ("sealed", models.BinaryField()),
                ("missing_since", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("athlete", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                              to="core.athlete")),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("athlete", "source_id"),
                                            name="training_scale_one_per_source_id"),
                ],
            },
        ),
    ]
