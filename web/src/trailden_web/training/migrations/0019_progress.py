# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The page "Progress" (batch 6): what each workout says about his level (``ActivityProgress``), the answers
as the worker last worked them out (``ProgressAnswers``), since when new ones are due (``ProgressDue``), the
opaque words of the watch and the power meter of a file (``RawFile.sensor_word``, ``meter_word``), and whether
a source's list calls a ride an e-bike ride (``SourceRecord.e_bike``). And how often a file could not be read
once more (``RawFile.look_tries``, ``look_failed_at``: ``training.old_files``).

No file is read here: every stored one has an empty ``sensor_word``, and the update's recompute reads it once
(``training.progress``). The new columns have defaults of the database's own, and the row of a workout goes
with it in the database itself (ON DELETE CASCADE), so the release before this one still works on a database
that has all this. Going back drops it: it is made again from the kept files after the next update."""

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

SAME_ATHLETE = "training_activityprogress_activity_id_same_athlete"


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_worker_heartbeat"),
        ("training", "0018_not_training"),
    ]

    operations = [
        migrations.AddField(
            model_name="rawfile",
            name="sensor_word",
            field=models.CharField(blank=True, db_default="", default="", max_length=32),
        ),
        migrations.AddField(
            model_name="rawfile",
            name="meter_word",
            field=models.CharField(blank=True, db_default="", default="", max_length=32),
        ),
        migrations.AddField(
            model_name="rawfile",
            name="look_tries",
            field=models.PositiveSmallIntegerField(db_default=0, default=0),
        ),
        migrations.AddField(
            model_name="rawfile",
            name="look_failed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="sourcerecord",
            name="e_bike",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.CreateModel(
            name="ProgressAnswers",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("as_of", models.DateTimeField()),
                ("made_from", models.CharField(max_length=64)),
                ("made_with", models.CharField(max_length=96)),
                ("data", models.JSONField()),
                ("computed_at", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "athlete",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT, related_name="+", to="core.athlete"
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="ProgressDue",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("since", models.DateTimeField()),
                (
                    "athlete",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT, related_name="+", to="core.athlete"
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="ActivityProgress",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "family",
                    models.CharField(
                        choices=[
                            ("ride", "ride"),
                            ("run", "run"),
                            ("swim", "swim"),
                            ("walk_hike", "walk_hike"),
                            ("ski", "ski"),
                            ("row", "row"),
                            ("other", "other"),
                            ("multisport", "multisport"),
                            ("strength", "strength"),
                        ],
                        max_length=16,
                    ),
                ),
                ("data", models.JSONField()),
                ("settings_version", models.CharField(max_length=32)),
                ("computed_at", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "activity",
                    models.OneToOneField(
                        db_constraint=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="progress",
                        to="training.activity",
                    ),
                ),
                (
                    "athlete",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="+", to="core.athlete"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            (
                                "family__in",
                                [
                                    "ride",
                                    "run",
                                    "swim",
                                    "walk_hike",
                                    "ski",
                                    "row",
                                    "other",
                                    "multisport",
                                    "strength",
                                ],
                            )
                        ),
                        name="training_progress_family_known",
                    ),
                ],
            },
        ),
        migrations.RunSQL(
            sql=f"ALTER TABLE training_activityprogress ADD CONSTRAINT {SAME_ATHLETE} "
                "FOREIGN KEY (activity_id, athlete_id) REFERENCES training_activity (id, athlete_id) "
                "ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED",
            reverse_sql=f"ALTER TABLE training_activityprogress DROP CONSTRAINT {SAME_ATHLETE}",
        ),
    ]
