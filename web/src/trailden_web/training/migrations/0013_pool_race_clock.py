# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""A pool swim's two clocks (swim records fix, part 1): ``Achievement.race_s``.

A pool swim's distance record is on swim time (``value``: the rests at the wall left out). Its race clock time
for the same distance (the rests in) is kept next to it, so the records page can show both. Every other entry
has none: the column is empty for all the rows stored before, and the records pass after the update's
recompute fills it for the pool swims. Going back drops the column."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0012_same_source_twice_fill"),
    ]

    operations = [
        migrations.AddField(
            model_name="achievement",
            name="race_s",
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="achievement",
            constraint=models.CheckConstraint(
                condition=models.Q(("race_s__isnull", True))
                | (models.Q(("race_s__gt", 0)) & models.Q(("race_s__lt", float("inf")))),
                name="training_achievement_race_clock",
            ),
        ),
    ]
