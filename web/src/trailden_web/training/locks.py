"""PostgreSQL advisory locks: who may work on a file, or on an athlete's derived rows, at one time.

- ``file_lock`` (held by the session, across a transaction and what follows it): one stored file at a time.
  Storing a file and processing it take it, so a transaction that rolls back can delete the file it wrote
  before anyone else may write the same name again.
- ``lock_athlete`` (held until the transaction ends): reading the thresholds and writing derived rows from
  them. A threshold change, a recompute and the processing of a new file are then one after the other, and
  each reads the thresholds only once it holds the lock: the last one to write always used the newest history.
  A caller that answers a person (the API's edit) gives a ``wait_s``: the lock not free within it is
  ``AthleteBusy``, never a request that hangs behind a long recompute (review of 7b, S3). The worker's jobs
  wait as long as it takes.

Lock order, everywhere: the file lock, then the athlete lock, then a batch row.

The athlete's lock also puts the merge in order (importer part 4a): the processing of a file takes it
**before** it looks for the file's twins (the same recording in other bytes has another sha256, so another
file lock), and the settle job and the importers' entries without a file take it too. A processing job holds
its file's row while it waits for this lock, ``FOR NO KEY UPDATE``: a holder of this lock that adds a row
pointing at that file (an origin, a record, a link) takes a KEY SHARE lock on it for the foreign key, which
does not wait for that, so the two never wait for each other (review of part 4a, S3; with ``FOR UPDATE``
they would). A workout is only ever written from a file while that file's lock is held: when the merge wants
another file to be a workout's primary, it saves a job that processes that file (``merge_store``), it never
reads it under this one's lock.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from django.db import OperationalError, connection, transaction

# The first of the two keys: which kind of lock. Any two fixed numbers no other code of this database uses.
FILE_LOCK = 74_656_001
ATHLETE_LOCK = 74_656_002
SYNC_LOCK = 74_656_003  # one Garmin sync at a time (``garmin_sync``; tried, never waited for)
# Held by the session of the worker that fetches an athlete's weights (``withings_sync``): never two at once.
WITHINGS_LOCK = 74_656_004
# PostgreSQL's code for a lock not had within ``lock_timeout`` (lock_not_available).
LOCK_NOT_AVAILABLE = "55P03"

_KNUTH = 2_654_435_761


class AthleteBusy(Exception):
    """The athlete's lock was not free within the wait: someone (a recompute, a file) is working on the
    athlete's rows. Nothing was done; asking again in a moment works."""


def _int4(value: int) -> int:
    """A number as a signed 32-bit key. Two things that share a key only wait for each other."""
    value &= 0xFFFF_FFFF
    return value - (1 << 32) if value >= 1 << 31 else value


def file_key(athlete_id: int, sha256: str) -> int:
    return _int4(int(sha256[:8], 16) ^ (athlete_id * _KNUTH))


@contextmanager
def file_lock(athlete_id: int, sha256: str) -> Iterator[None]:
    """Hold the lock of one stored file for the block. Taken outside a transaction (it outlives one)."""
    key = file_key(athlete_id, sha256)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s::integer, %s::integer)", [FILE_LOCK, key])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s::integer, %s::integer)", [FILE_LOCK, key])


@contextmanager
def withings_lock(athlete_id: int) -> Iterator[bool]:
    """True: this session holds the athlete's Withings lock for the block; False: another does. Never waits.
    PostgreSQL gives it back when the session ends, also when the worker is killed."""
    key = [WITHINGS_LOCK, _int4(athlete_id)]
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s::integer, %s::integer)", key)
        row = cursor.fetchone()
    mine = row is not None and row[0] is True
    try:
        yield mine
    finally:
        if mine:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s::integer, %s::integer)", key)


def lock_athlete(athlete_id: int, *, wait_s: float | None = None) -> None:
    """Take the athlete's lock until the current transaction ends. ``wait_s``: wait at most this long, else
    ``AthleteBusy`` (the transaction goes on, without the lock); None: as long as it takes.

    The wait is PostgreSQL's ``lock_timeout``, which bounds an advisory lock's wait too, set for the lock's
    statement only: in a savepoint of its own (a timeout rolls back to it, so the caller's transaction is
    still usable), and put back to what it was once the lock is held (``set_config(..., true)`` would
    otherwise last until the transaction ends)."""
    if not connection.in_atomic_block:
        raise RuntimeError("lock_athlete needs a transaction")
    key = [ATHLETE_LOCK, _int4(athlete_id)]
    if wait_s is None:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s::integer, %s::integer)", key)
        return
    if not wait_s > 0:
        raise ValueError("a wait is a time above 0")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('lock_timeout')")
        row = cursor.fetchone()
    before = "0" if row is None else str(row[0])
    wait = f"{max(1, round(wait_s * 1000))}ms"
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SELECT set_config('lock_timeout', %s, true)", [wait])
            cursor.execute("SELECT pg_advisory_xact_lock(%s::integer, %s::integer)", key)
    except OperationalError as exc:
        if getattr(exc.__cause__, "sqlstate", None) == LOCK_NOT_AVAILABLE:
            raise AthleteBusy from None
        raise
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('lock_timeout', %s, true)", [before])
