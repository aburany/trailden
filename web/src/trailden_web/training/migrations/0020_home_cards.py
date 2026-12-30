# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The cards he has on Home (``HomeCard``), and when he last said something about one (``HomeSnooze``).

Two new tables and nothing else, so the release before this one works on a database that has them. Their rows
go with the athlete in the database itself (ON DELETE CASCADE): that release doesn't know the tables. Going
back drops them: the cards he chose, and nothing that was measured or worked out."""

import django.db.models.deletion
from django.db import migrations, models

KEYS = ["ride", "run", "swim", "walk_hike", "ski", "row", "multisport", "strength", "weight"]


def _athlete_key(table: str) -> migrations.RunSQL:
    name = f"{table}_athlete_id_gone_with_him"
    return migrations.RunSQL(
        sql=f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY (athlete_id) "
            "REFERENCES core_athlete (id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED",
        reverse_sql=f"ALTER TABLE {table} DROP CONSTRAINT {name}")


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_worker_heartbeat"),
        ("training", "0019_progress"),
    ]

    operations = [
        migrations.CreateModel(
            name="HomeCard",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("key", models.CharField(choices=[(key, key) for key in KEYS], max_length=16)),
                (
                    "athlete",
                    models.ForeignKey(
                        db_constraint=False, on_delete=django.db.models.deletion.CASCADE,
                        related_name="+", to="core.athlete",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("athlete", "key"), name="training_homecard_one_per_key"),
                    models.CheckConstraint(condition=models.Q(("key__in", KEYS)),
                                           name="training_homecard_key_known"),
                ],
            },
        ),
        migrations.CreateModel(
            name="HomeSnooze",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("key", models.CharField(choices=[(key, key) for key in KEYS], max_length=16)),
                ("at", models.DateTimeField()),
                (
                    "athlete",
                    models.ForeignKey(
                        db_constraint=False, on_delete=django.db.models.deletion.CASCADE,
                        related_name="+", to="core.athlete",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("athlete", "key"),
                                            name="training_homesnooze_one_per_key"),
                    models.CheckConstraint(condition=models.Q(("key__in", KEYS)),
                                           name="training_homesnooze_key_known"),
                ],
            },
        ),
        _athlete_key("training_homecard"),
        _athlete_key("training_homesnooze"),
    ]
