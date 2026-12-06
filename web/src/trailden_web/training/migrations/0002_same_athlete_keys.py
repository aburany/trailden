# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""A child row's athlete is always its parent's.

Django's foreign keys say "this batch exists"; these say "this batch exists *and is the same athlete's*". Each
points at the parent's unique (id, athlete_id), so a row can never mix two athletes: a raw file in another
athlete's batch, an activity source joining one athlete's activity to another's raw file, a load row on
another athlete's activity. Deferred to the commit, like Django's own foreign keys.
"""

from django.db import migrations

# (table, its column that points at the parent, the parent's table)
SAME_ATHLETE = (
    ("training_importbatch", "connection_id", "training_sourceconnection"),
    ("training_rawfile", "batch_id", "training_importbatch"),
    ("training_activitysource", "activity_id", "training_activity"),
    ("training_activitysource", "raw_file_id", "training_rawfile"),
    ("training_activityedit", "activity_id", "training_activity"),
    ("training_activitycurves", "activity_id", "training_activity"),
    ("training_activityload", "activity_id", "training_activity"),
)


def _name(table: str, column: str) -> str:
    return f"{table}_{column}_same_athlete"


def _add(table: str, column: str, parent: str) -> str:
    return (f"ALTER TABLE {table} ADD CONSTRAINT {_name(table, column)} FOREIGN KEY ({column}, athlete_id) "
            f"REFERENCES {parent} (id, athlete_id) DEFERRABLE INITIALLY DEFERRED")


def _drop(table: str, column: str) -> str:
    return f"ALTER TABLE {table} DROP CONSTRAINT {_name(table, column)}"


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(sql=_add(table, column, parent), reverse_sql=_drop(table, column))
        for table, column, parent in SAME_ATHLETE
    ]
