"""Workouts in the database: the import chain, the activities, their load, and the thresholds behind it.

See web/README.md, "Workouts: storing and load". The pieces:

- ``models``: the tables. Every one has ``athlete``; every query is scoped to one athlete.
- ``files``: where files go under ``TRAILDEN_DATA_DIR`` and how they are written.
- ``store``: the one way in for a workout file (``store_file``).
- ``processing``: the job that reads a stored file with the engine, and the derived rows (curves, load).
- ``thresholds``: the thresholds the athlete set, typed in or accepted.
- ``merge``, ``merge_store``, ``merge_entered``: the same workout from two sources is one workout (importer
  part 4a): the rule (pure), and what it does to the stored files and entries.
- ``recompute``: rows of an older engine version, or every row of an athlete, worked out again.
- ``jobs``: the background tasks (thin: each calls one function of the modules above).
"""
