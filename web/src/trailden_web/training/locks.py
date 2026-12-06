"""PostgreSQL advisory locks: who may work on a file, or on an athlete's derived rows, at one time.

- ``file_lock`` (held by the session, across a transaction and what follows it): one stored file at a time.
  Storing a file and processing it take it, so a transaction that rolls back can delete the file it wrote
  before anyone else may write the same name again.
- ``lock_athlete`` (held until the transaction ends): reading the thresholds and writing derived rows from
  them. A threshold change, a recompute and the processing of a new file are then one after the other, and
  each reads the thresholds only once it holds the lock: the last one to write always used the newest history.

Lock order, everywhere: the file lock, then the athlete lock, then a batch row.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from django.db import connection

# The first of the two keys: which kind of lock. Any two fixed numbers no other code of this database uses.
FILE_LOCK = 74_656_001
ATHLETE_LOCK = 74_656_002

_KNUTH = 2_654_435_761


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


def lock_athlete(athlete_id: int) -> None:
    """Take the athlete's lock until the current transaction ends."""
    if not connection.in_atomic_block:
        raise RuntimeError("lock_athlete needs a transaction")
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s::integer, %s::integer)",
                       [ATHLETE_LOCK, _int4(athlete_id)])
