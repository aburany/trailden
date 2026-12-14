# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""His word on a workout's records (swim records fix, part 2): ``ActivityEdit.records_choice``.

``""`` (nothing said), ``fine`` ("It's fine": he checked it, its records are real) or ``left_out`` ("Leave
out": the workout is in no record). Every edit row stored before reads ``""``: nothing changes for them. The
database's own default is ``""`` too, so the release before this one can still write an edit row on a
database that has the column. Going back drops the column and his choices with it (``ops/README.md``, "Back
from v0.3.9")."""

from django.db import migrations, models

CHOICES = ["", "fine", "left_out"]


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0013_pool_race_clock"),
    ]

    operations = [
        migrations.AddField(
            model_name="activityedit",
            name="records_choice",
            field=models.CharField(blank=True, choices=[(word, word) for word in CHOICES], db_default="",
                                   default="", max_length=16),
        ),
        migrations.AddConstraint(
            model_name="activityedit",
            constraint=models.CheckConstraint(
                condition=models.Q(("records_choice__in", CHOICES)),
                name="training_edit_records_choice_known",
            ),
        ),
    ]
