# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The same workout twice in one export (importer part 4b): what was stored before migration 0011, filled in.

``RawFile.read_samples`` from the file's activity, for a file that is its workout's **primary** (the
activity's values are that file's). A file that is another file of a workout (the merge of part 4a) has its
sample count nowhere: it stays empty until the file is read again (a recompute), and until then the merge
ranks it after the files of its source and format whose count is known.

On an empty database, and on one with an athlete and no workouts, the statement touches no row. Going back
writes nothing (0011's own way back drops the column)."""

from django.db import migrations

FILL = """
    UPDATE training_rawfile r
    SET read_samples = a.sample_count
    FROM training_activitysource s JOIN training_activity a ON a.id = s.activity_id
    WHERE s.raw_file_id = r.id AND s."primary" AND r.status = 'processed' AND r.read_samples IS NULL
"""


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0011_same_source_twice"),
    ]

    operations = [
        migrations.RunSQL(sql=FILL, reverse_sql=migrations.RunSQL.noop),
    ]
