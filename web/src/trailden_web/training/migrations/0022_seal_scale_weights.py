# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The scale's weights go from ``BodyMeasurement``, in the clear, to ``ScaleWeight``, sealed; then the old
table's file is written anew, so that no deleted row stays in it (``training.sealing``).

**Without a key** nothing is moved and nothing fails: the worker moves them within five minutes of the app
starting with one.

**Going back** puts nothing back in the clear. It makes the next fetch read the whole history again, by
whichever release fetches it.

Not in one transaction: a table can't be written anew in one. Each athlete's move is one, and running this
again goes on where it stopped."""

from typing import Any

from django.db import migrations

from trailden_web.training import sealing

ASK_FOR_EVERYTHING = "UPDATE training_withingslink SET changes_until = NULL, whole_at = NULL"


def seal(apps: Any, _editor: object) -> None:
    with_ = sealing.sealer()
    tables = sealing.Tables(*(apps.get_model("training", name)
                              for name in ("BodyMeasurement", "ScaleWeight", "WithingsLink")))
    athletes = sealing.athletes_in_the_clear(tables)
    if with_ is None:
        return
    for athlete_id in athletes:
        sealing.move_clear(with_, athlete_id, tables)
    sealing.wipe_the_old_table()  # also with nobody left: the last run may have stopped just before it


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("training", "0021_scale_weights_sealed"),
    ]

    operations = [
        migrations.RunPython(seal, migrations.RunPython.noop, elidable=True),
        migrations.RunSQL(sql=migrations.RunSQL.noop, reverse_sql=ASK_FOR_EVERYTHING),
    ]
