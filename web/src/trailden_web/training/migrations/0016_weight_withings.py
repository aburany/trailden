# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""His weight, and the connection to Withings (session 1.9): two new tables, nothing else is touched.

The release before this one runs on a database that has them (it doesn't know them). Going back drops both:
the scale's weights come again after a new connect, **the ones typed in are lost** (``ops/README.md``)."""

from typing import Any

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def _id() -> Any:
    return models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")


def _moment() -> Any:
    return models.DateTimeField(blank=True, null=True)


def _word(length: int) -> Any:
    return models.CharField(blank=True, default="", max_length=length)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_worker_heartbeat"),
        ("training", "0015_garmin_sync"),
    ]

    operations = [
        migrations.CreateModel(
            name="BodyMeasurement",
            fields=[
                ("id", _id()),
                ("source", models.CharField(choices=[("withings", "withings"), ("typed", "typed")],
                                            max_length=16)),
                ("source_id", models.BigIntegerField(blank=True, null=True)),
                ("measured_at", _moment()),
                ("day", models.DateField(blank=True, null=True)),
                ("kilograms", models.DecimalField(decimal_places=3, max_digits=6)),
                ("missing_since", _moment()),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("athlete", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                              to="core.athlete")),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("athlete", "source_id"),
                                            name="training_body_one_per_source_id"),
                    models.UniqueConstraint(fields=("athlete", "day"), name="training_body_one_typed_a_day"),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("day__isnull", True), ("measured_at__isnull", False),
                                     ("source", "withings"), ("source_id__isnull", False)),
                            models.Q(("day__isnull", False), ("measured_at__isnull", True),
                                     ("source", "typed"), ("source_id__isnull", True)),
                            _connector="OR"),
                        name="training_body_source_shape"),
                    models.CheckConstraint(
                        condition=models.Q(("kilograms__gte", 20), ("kilograms__lte", 400)),
                        name="training_body_weight_possible"),
                ],
            },
        ),
        migrations.CreateModel(
            name="WithingsLink",
            fields=[
                ("id", _id()),
                ("mark", _word(64)),
                ("account", _word(64)),
                ("connected_at", _moment()),
                ("state_hash", _word(64)),
                ("state_until", _moment()),
                ("changes_until", _moment()),
                ("whole_at", _moment()),
                ("asked_at", _moment()),
                ("started_at", _moment()),
                ("next_at", _moment()),
                ("hold_until", _moment()),
                ("refusals", models.PositiveIntegerField(default=0)),
                ("outages", models.PositiveIntegerField(default=0)),
                ("last_run_at", _moment()),
                ("last_ok_at", _moment()),
                ("failing_since", _moment()),
                ("result", _word(32)),
                ("counts", models.JSONField(default=dict)),
                ("athlete", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="+", to="core.athlete")),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=models.Q(("result__regex", "^[a-z_]*$")),
                                           name="training_withings_result_is_a_code"),
                ],
            },
        ),
    ]
