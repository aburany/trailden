# ruff: noqa: RUF012 (Django reads these class attributes; they are never changed)
"""The merge (importer part 4a): what was stored before migration 0009, filled in.

- ``FileOrigin`` for the files stored already: each file's batch's connection, and the connection of every
  source record that names it.
- ``RawFile.read_*`` from the file's activity: every activity stored before the merge had exactly one file,
  so its values are its file's.
- ``SourceRecord.entered`` from the simple workout the entry made (its values are that list's), in the shape
  of ``entered.to_stored``.

On an empty database every statement touches no row. Going back writes nothing (0009's own way back drops the
columns and the table)."""

from django.db import migrations

FILL = (
    # Which sources hold each stored file: the import that stored it ...
    """
    INSERT INTO training_fileorigin (athlete_id, raw_file_id, connection_id, created_at)
    SELECT r.athlete_id, r.id, b.connection_id, r.received_at
    FROM training_rawfile r JOIN training_importbatch b ON b.id = r.batch_id
    ON CONFLICT (raw_file_id, connection_id) DO NOTHING
    """,
    # ... and every source whose list names it.
    """
    INSERT INTO training_fileorigin (athlete_id, raw_file_id, connection_id, created_at)
    SELECT DISTINCT ON (s.raw_file_id, s.connection_id) s.athlete_id, s.raw_file_id, s.connection_id,
           s.created_at
    FROM training_sourcerecord s WHERE s.raw_file_id IS NOT NULL
    ORDER BY s.raw_file_id, s.connection_id, s.created_at, s.id
    ON CONFLICT (raw_file_id, connection_id) DO NOTHING
    """,
    # What the engine read of each file: its activity's values (one file per activity until now).
    """
    UPDATE training_rawfile r
    SET read_start = a.start_time, read_elapsed_s = a.elapsed_s, read_family = a.family,
        read_distance_m = a.distance_m
    FROM training_activitysource s JOIN training_activity a ON a.id = s.activity_id
    WHERE s.raw_file_id = r.id AND r.status = 'processed'
    """,
    # What each entry without a file said: the simple workout it made (``entered.to_stored``'s shape).
    """
    UPDATE training_sourcerecord s
    SET entered = jsonb_build_object(
        'start', to_char(a.start_time AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US') || '+00:00',
        'family', a.family, 'sport', a.sport, 'indoor', a.indoor, 'elapsed_s', a.elapsed_s,
        'moving_s', a.timer_s, 'distance_m', a.distance_m, 'climb_m', a.ascent_m)
    FROM training_activity a
    WHERE a.id = s.activity_id AND a.has_file = false AND s.entered IS NULL
    """,
)


class Migration(migrations.Migration):
    dependencies = [
        ("training", "0009_merge"),
    ]

    operations = [
        migrations.RunSQL(sql=statement, reverse_sql=migrations.RunSQL.noop) for statement in FILL
    ]
