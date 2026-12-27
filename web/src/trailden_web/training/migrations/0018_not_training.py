# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""His word that a workout is no training: ``ActivityEdit.not_training``.

Every edit row stored before reads False: nothing changes for them. The database's own default is False too,
so the release before this one can still write an edit row on a database that has the column; it counts every
workout, as before. Going back drops the column and his marks with it (``ops/README.md``)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0017_watch_resting_hr"),
    ]

    operations = [
        migrations.AddField(
            model_name="activityedit",
            name="not_training",
            field=models.BooleanField(db_default=False, default=False),
        ),
    ]
