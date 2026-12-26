# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The Garmin sync (session 1.6): two new tables, ``GarminSync`` (the switch, when it may ask Garmin again,
how the last run ended) and ``GarminSyncItem`` (the workouts that didn't simply come in). Nothing that exists
is changed, so the release before this one runs on the new database as it is. Going back drops both tables:
the workouts that came stay, and a sync turned on again later finds them by their ids."""

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

RESULTS = ["", "ok", "more", "stopped", "internal_error", "no_key", "key_rejected", "token_rejected",
           "forbidden", "rate_limited", "not_found", "service_unavailable", "http_error", "network_error",
           "bad_token", "bad_response", "response_too_large", "download_not_a_file", "download_too_large"]
STATUSES = ["retry", "given_up", "no_file"]
CODES = [*(word for word in RESULTS if word not in ("", "ok", "more", "stopped", "no_key")),
         "not_the_workout", "no_workout_file", "by_hand", "no_samples"]


def _id() -> tuple[str, "models.BigAutoField[int, int]"]:
    return "id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")


def _words(words: list[str]) -> list[tuple[str, str]]:
    return [(word, word) for word in words]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_worker_heartbeat"),
        ("training", "0014_records_choice"),
    ]

    operations = [
        migrations.CreateModel(
            name="GarminSync",
            fields=[
                _id(),
                ("enabled", models.BooleanField(default=False)),
                ("asked_at", models.DateTimeField(blank=True, null=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("next_at", models.DateTimeField(blank=True, null=True)),
                ("hold_until", models.DateTimeField(blank=True, null=True)),
                ("refusals", models.PositiveSmallIntegerField(default=0)),
                ("outages", models.PositiveSmallIntegerField(default=0)),
                ("window_from", models.DateField(blank=True, null=True)),
                ("synced_to", models.DateField(blank=True, null=True)),
                ("looked_back_on", models.DateField(blank=True, null=True)),
                ("units_backed", models.BooleanField(default=False)),
                ("last_run_at", models.DateTimeField(blank=True, null=True)),
                ("last_ok_at", models.DateTimeField(blank=True, null=True)),
                ("failing_since", models.DateTimeField(blank=True, null=True)),
                ("result", models.CharField(blank=True, choices=_words(RESULTS), max_length=32)),
                ("counts", models.JSONField(default=dict)),
                ("came_total", models.PositiveIntegerField(default=0)),
                ("key_mark", models.CharField(blank=True, max_length=16)),
                ("athlete", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="+", to="core.athlete")),
            ],
            options={"constraints": [
                models.UniqueConstraint(condition=models.Q(("enabled", True)), fields=("enabled",),
                                        name="training_garminsync_one_on"),
                models.CheckConstraint(condition=models.Q(("result__in", RESULTS)),
                                       name="training_garminsync_result_known"),
            ]},
        ),
        migrations.CreateModel(
            name="GarminSyncItem",
            fields=[
                _id(),
                ("source_id", models.CharField(max_length=200)),
                ("status", models.CharField(choices=_words(STATUSES), max_length=16)),
                ("code", models.CharField(choices=_words(CODES), max_length=32)),
                ("tries", models.PositiveSmallIntegerField(default=0)),
                ("next_try_at", models.DateTimeField(blank=True, null=True)),
                ("start_time", models.DateTimeField(blank=True, null=True)),
                ("name", models.TextField(blank=True)),
                ("entered", models.JSONField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("athlete", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                              to="core.athlete")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("athlete", "source_id"), name="training_syncitem_one_per_id"),
                models.CheckConstraint(condition=models.Q(("status__in", STATUSES)),
                                       name="training_syncitem_status_known"),
                models.CheckConstraint(condition=models.Q(("code__in", CODES)),
                                       name="training_syncitem_code_known"),
            ]},
        ),
    ]
