"""Measures the app's state for the status page and the status report.

``collect_status()`` is the only impure part: it asks the database, the disk and the release file, and
turns every failure into a fixed code (a ``Check`` that is "unreadable"). It never keeps an error's text.
What may be said about the result is decided in report.py.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count
from procrastinate.contrib.django.models import ProcrastinateJob

from trailden_web.access import config_from_settings
from trailden_web.core.models import WORKER_HEARTBEAT, WorkerHeartbeat
from trailden_web.report import UNKNOWN, Check, Status, safe_release, safe_version

LOGGER = logging.getLogger("trailden_web.status")

# The release file is one short line. Anything longer is not a release tag.
RELEASE_FILE_MAX_BYTES = 64
GB = 1_000_000_000


def package_version() -> str:
    try:
        return safe_version(metadata.version("trailden-web"))
    except metadata.PackageNotFoundError:
        return UNKNOWN


def read_release(path: Path) -> str:
    """The release tag in the file (``vN.N.N``, one line), or "unknown" for anything else."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(RELEASE_FILE_MAX_BYTES + 1)
    except OSError:
        return UNKNOWN
    if len(raw) > RELEASE_FILE_MAX_BYTES:
        return UNKNOWN
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return UNKNOWN
    # One line: a single line end is fine, a second line is not.
    text = text.removesuffix("\n")
    return safe_release(text)


def _probe[T](check: Check, unreadable: set[Check], read: Callable[[], T], *,
              in_database: bool = True) -> T | None:
    """Run one reading. On any failure note the check as unreadable and log the error's class only."""
    try:
        if not in_database:
            return read()
        with transaction.atomic():  # a failed query must not spoil the ones after it
            return read()
    except Exception as error:  # noqa: BLE001 (a failing probe must never stop the report)
        LOGGER.warning("status: could not read %s (%s)", check.value, type(error).__name__)
        unreadable.add(check)
        return None


def _database_answers() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            answer = cursor.fetchone()
        return bool(answer == (1,))
    except Exception as error:  # noqa: BLE001 (any failure means the database is not usable)
        LOGGER.warning("status: database did not answer (%s)", type(error).__name__)
        return False


def _unapplied_migrations() -> int:
    executor = MigrationExecutor(connection)
    return len(executor.migration_plan(executor.loader.graph.leaf_nodes()))


def _worker_minutes_ago(now: datetime) -> int | None:
    seen = (WorkerHeartbeat.objects.filter(name=WORKER_HEARTBEAT).values_list("seen_at", flat=True).first())
    if seen is None:
        return None
    return max(0, int((now - seen).total_seconds() // 60))


def _job_counts() -> tuple[int, int]:
    counts = dict(ProcrastinateJob.objects.filter(status__in=["todo", "failed"])
                  .values_list("status").annotate(n=Count("id")))
    return int(counts.get("todo", 0)), int(counts.get("failed", 0))


def _free_gb(folder: Path) -> int:
    return shutil.disk_usage(folder).free // GB


def collect_status(*, now: datetime | None = None) -> Status:
    now = now or datetime.now(UTC)
    unreadable: set[Check] = set()
    database_ok = _database_answers()
    migrations: int | None = None
    worker: int | None = None
    queued: int | None = None
    failed: int | None = None
    if database_ok:
        migrations = _probe(Check.MIGRATIONS, unreadable, _unapplied_migrations)
        worker = _probe(Check.WORKER, unreadable, lambda: _worker_minutes_ago(now))
        counts = _probe(Check.JOBS, unreadable, _job_counts)
        if counts is not None:
            queued, failed = counts
    free = _probe(Check.DISK, unreadable, lambda: _free_gb(Path(settings.TRAILDEN_DATA_DIR)),
                  in_database=False)
    return Status(
        version=package_version(),
        release=read_release(Path(settings.TRAILDEN_RELEASE_FILE)),
        now=now,
        database_ok=database_ok,
        login_configured=config_from_settings() is not None,
        migrations_unapplied=migrations,
        worker_minutes_ago=worker,
        jobs_queued=queued,
        jobs_failed=failed,
        data_free_gb=free,
        unreadable=frozenset(unreadable),
    )
