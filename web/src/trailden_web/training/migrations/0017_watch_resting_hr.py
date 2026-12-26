# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The resting heart rate his watch wrote into a file (batch 5): ``RawFile.fit_resting_hr``, and whether the
file was looked at for it (``watch_values_read``).

No file is read here: every stored one says False, and the update's recompute reads them once more for this
value alone (``training.watch_values``). Nothing any page shows changes meanwhile. The database's own default
is False too, so the release before this one can still store files on a database that has the columns. Going
back drops both: they are read again from the kept files after the next update."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0016_weight_withings"),
    ]

    operations = [
        migrations.AddField(
            model_name="rawfile",
            name="fit_resting_hr",
            field=models.SmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="rawfile",
            name="watch_values_read",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddConstraint(
            model_name="rawfile",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("fit_resting_hr__isnull", True),
                    models.Q(("fit_resting_hr__gte", 25), ("fit_resting_hr__lte", 120)),
                    _connector="OR",
                ),
                name="training_rawfile_resting_hr_range",
            ),
        ),
    ]
