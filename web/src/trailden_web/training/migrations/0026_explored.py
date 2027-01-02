# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The map's squares a workout's line was in, beside that line (``ActivityRoute.squares``), for the page's
"Explored".

Three columns without a value, so nothing is rewritten and nothing worked out here: a job fills them from the
stored lines after the update (``training.explored``). v0.11.0 runs on a database that has them: it names the
columns it writes, and a line it writes again no longer matches its squares, so they are made anew. Going back
drops the columns; nothing is lost, they come from the lines."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0025_health_entries"),
    ]

    operations = [
        migrations.AddField(
            model_name="activityroute",
            name="squares",
            field=models.BinaryField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="activityroute",
            name="squares_grid",
            field=models.CharField(blank=True, db_default="", default="", max_length=16),
        ),
        migrations.AddField(
            model_name="activityroute",
            name="squares_line",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
