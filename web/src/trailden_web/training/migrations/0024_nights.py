# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The mat's nights (``MatNight``), what the fetching remembers of them, and the card "sleep" on Home.

Only additions, so v0.7.2 runs on it as before: it writes neither the new table nor the new columns (which may
be empty for that), and passes over a card it doesn't know.

**Going back** deletes the nights (Withings has them) and that card."""

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

KEYS = ["ride", "run", "swim", "walk_hike", "ski", "row", "multisport", "strength", "weight", "sleep"]
CARDS = ("homecard", "homesnooze")


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_worker_heartbeat"),
        ("training", "0023_machine_night"),
    ]

    operations = [
        migrations.CreateModel(
            name="MatNight",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("source_id", models.BigIntegerField()),
                ("ended_on", models.DateField()),
                ("sealed", models.BinaryField()),
                ("missing_since", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("athlete", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                              to="core.athlete")),
            ],
            options={
                "indexes": [
                    models.Index(fields=["athlete", "ended_on"], name="training_mat_by_day"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("athlete", "source_id"),
                                            name="training_mat_one_per_source_id"),
                ],
            },
        ),
        migrations.AddField("withingslink", "nights_until", models.DateTimeField(blank=True, null=True)),
        migrations.AddField("withingslink", "nights_whole_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField("withingslink", "nights_back_to", models.DateField(blank=True, null=True)),
        migrations.AddField("withingslink", "nights_refused_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField("withingslink", "nights_account",
                            models.CharField(blank=True, max_length=64, null=True)),
        migrations.AddField("withingslink", "nights_result",
                            models.CharField(blank=True, max_length=32, null=True)),
        migrations.AddField("withingslink", "nights_failing_since",
                            models.DateTimeField(blank=True, null=True)),
        *(migrations.RemoveConstraint(card, f"training_{card}_key_known") for card in CARDS),
        *(migrations.AlterField(card, "key", models.CharField(choices=[(key, key) for key in KEYS],
                                                              max_length=16)) for card in CARDS),
        # Going back, this runs before the narrower rule returns: it would refuse them.
        *(migrations.RunSQL(migrations.RunSQL.noop, f"DELETE FROM training_{card} WHERE key = 'sleep'")  # noqa: S608
          for card in CARDS),
        *(migrations.AddConstraint(card, models.CheckConstraint(
            condition=models.Q(key__in=KEYS), name=f"training_{card}_key_known")) for card in CARDS),
    ]
