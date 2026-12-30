# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The nights with his ResMed machine (``MachineNight``).

One new table and nothing else, so the release before this one works on a database that has it: it never looks
at it. Going back drops it: the nights come again from a copy of the card (``ops/import.sh card``)."""

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_worker_heartbeat"),
        ("training", "0022_seal_scale_weights"),
    ]

    operations = [
        migrations.CreateModel(
            name="MachineNight",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("day", models.DateField()),
                ("began_at", models.DateTimeField()),
                ("use_s", models.PositiveIntegerField()),
                ("counted", models.PositiveSmallIntegerField()),
                ("whole", models.BooleanField()),
                ("machine_use_min", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("machine_per_hour", models.FloatField(blank=True, null=True)),
                ("leak_median", models.FloatField(blank=True, null=True)),
                ("leak_95", models.FloatField(blank=True, null=True)),
                ("uses", models.JSONField()),
                ("events", models.JSONField()),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("athlete", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                              to="core.athlete")),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("athlete", "day"), name="training_night_one_a_day"),
                    models.CheckConstraint(condition=models.Q(("use_s__gte", 1), ("use_s__lte", 93600)),
                                           name="training_night_length_possible"),
                ],
            },
        ),
    ]
