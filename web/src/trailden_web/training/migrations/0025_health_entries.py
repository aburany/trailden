# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""What he types in on the page "Health" (``HealthEntry``), encrypted.

One new table and nothing else, so v0.10.0 runs on a database that has it: it never looks at it.

**Going back drops it, and what he typed in is gone for good**: no other copy exists but the dumps."""

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

KINDS = ["height", "blood_pressure", "cholesterol", "blood_sugar", "smoking", "food"]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_worker_heartbeat"),
        ("training", "0024_nights"),
    ]

    operations = [
        migrations.CreateModel(
            name="HealthEntry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("kind", models.CharField(choices=[(kind, kind) for kind in KINDS], max_length=16)),
                ("day", models.DateField()),
                ("number", models.BigIntegerField()),
                ("sealed", models.BinaryField()),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("athlete", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                              to="core.athlete")),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("athlete", "number"),
                                            name="training_health_one_per_number"),
                    models.CheckConstraint(condition=models.Q(("kind__in", KINDS)),
                                           name="training_health_kind_known"),
                ],
            },
        ),
    ]
