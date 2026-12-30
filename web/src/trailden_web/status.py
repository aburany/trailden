"""Measures the app's state for the status page and the status report.

``collect_status()`` is the only impure part: it asks the database, the disk, the release file and the built
pages (whole or not, nothing more), and turns every failure into a fixed code (a ``Check`` that is
"unreadable"). It never keeps an error's text.
What may be said about the result is decided in report.py.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count
from procrastinate.contrib.django.models import ProcrastinateJob

from trailden_web import serving, statefiles
from trailden_web.access import config_from_settings
from trailden_web.core.models import WORKER_HEARTBEAT, WorkerHeartbeat
from trailden_web.report import (
    OFF,
    UNKNOWN,
    Check,
    GarminReading,
    ProgressReading,
    Status,
    Tunnel,
    WithingsReading,
    safe_release,
    safe_version,
)
from trailden_web.training import garmin_sync_state, progress, sealing, withings_state

LOGGER = logging.getLogger("trailden_web.status")

# The release file is one short line. Anything longer is not a release tag.
RELEASE_FILE_MAX_BYTES = 64
GB = 1_000_000_000

# The tunnel is a systemd service of its own (ops/systemd/trailden-tunnel.service). Its state is asked of
# systemd with fixed arguments, and only two words of the answer are ever looked at. The web unit's sandbox
# allows this (a unix socket to the system bus); if it ever doesn't, the answer is "unknown", not a failure.
SYSTEMCTL = "/usr/bin/systemctl"
TUNNEL_UNIT = "trailden-tunnel.service"
SYSTEMCTL_TIMEOUT_SECONDS = 3
SYSTEMCTL_MAX_CHARS = 4096
# A clean environment: nothing of the app's settings reaches the child.
_SYSTEMCTL_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "SYSTEMD_COLORS": "0", "SYSTEMD_PAGER": ""}
_PROPERTY = re.compile(r"(LoadState|ActiveState)=([a-z-]{1,20})", re.ASCII)
# What systemd may say for a service that is loaded but not running.
_STOPPED_STATES = frozenset({"inactive", "failed", "activating", "deactivating", "maintenance"})


def package_version() -> str:
    try:
        return safe_version(metadata.version("trailden-web"))
    except metadata.PackageNotFoundError:
        return UNKNOWN


def read_release(path: Path) -> str:
    """The release tag in the file (``vN.N.N``, one line), or "unknown" for anything else. Read like every
    other state file: a plain file only (never through a link, never a pipe or a device), at most 64 bytes,
    as ASCII."""
    try:
        text = statefiles.read_plain_text(path, RELEASE_FILE_MAX_BYTES)
    except ValueError:
        return UNKNOWN
    if text is None:
        return UNKNOWN
    # One line: a single line end is fine, a second line is not.
    return safe_release(text.removesuffix("\n"))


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


def tunnel_from_properties(text: str) -> Tunnel:
    """The tunnel's state from ``systemctl show -p LoadState -p ActiveState`` output. Pure.

    A unit that doesn't exist is reported by systemd as ``ActiveState=inactive`` too (checked on the dev
    machine), so ``LoadState`` is what tells "not set up" from "not running". Any word that isn't one of the
    known ones gives "unknown".
    """
    found: dict[str, str] = {}
    for line in text[:SYSTEMCTL_MAX_CHARS].splitlines():
        match = _PROPERTY.fullmatch(line)
        if match:
            found.setdefault(match.group(1), match.group(2))
    load, active = found.get("LoadState"), found.get("ActiveState")
    if load == "not-found":
        return Tunnel.NOT_SET_UP
    if load == "loaded" and active == "active":
        return Tunnel.RUNNING
    if load == "loaded" and active in _STOPPED_STATES:
        return Tunnel.NOT_RUNNING
    return Tunnel.UNKNOWN


def read_tunnel() -> Tunnel:
    """Ask systemd whether the tunnel runs. Never raises and never keeps an error's text: "unknown"."""
    command = [SYSTEMCTL, "show", "-p", "LoadState", "-p", "ActiveState", TUNNEL_UNIT]
    try:
        reply = subprocess.run(command, capture_output=True, text=True, errors="replace",  # noqa: S603 (fixed arguments)
                               stdin=subprocess.DEVNULL, env=_SYSTEMCTL_ENV, check=False,
                               timeout=SYSTEMCTL_TIMEOUT_SECONDS)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        LOGGER.warning("status: could not read tunnel (%s)", type(error).__name__)
        return Tunnel.UNKNOWN
    if reply.returncode != 0:
        LOGGER.warning("status: could not read tunnel (systemctl answered with an error)")
        return Tunnel.UNKNOWN
    return tunnel_from_properties(reply.stdout)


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


def _garmin(now: datetime) -> GarminReading | str:
    found = garmin_sync_state.status(now)
    if not found.enabled:
        return OFF
    minutes = None if found.last_run is None else max(0, int((now - found.last_run).total_seconds() // 60))
    return GarminReading(minutes, found.result, found.counts, found.missed, found.failing)


def _withings(now: datetime) -> WithingsReading:
    found = withings_state.status(now)
    ran = found.last_run_at
    minutes = None if ran is None else max(0, int((now - ran).total_seconds() // 60))
    return WithingsReading(found.connected, minutes, found.result, found.failing)


def _progress(now: datetime) -> ProgressReading:
    since = progress.longest_due()
    return ProgressReading(None if since is None else max(0, int((now - since).total_seconds() // 3600)),
                           progress.failing(since, now))


def _free_gb(folder: Path) -> int:
    return shutil.disk_usage(folder).free // GB


def read_build() -> bool:
    """Whether the built pages are whole: the system check's reading (``serving.frontend_problems``), without
    its words (they name files). A reading that fails counts as not whole; the log gets the error's class."""
    try:
        return not serving.frontend_problems(serving.frontend_root())
    except Exception as error:  # noqa: BLE001 (a failing reading must never stop the report)
        LOGGER.warning("status: could not read the built pages (%s)", type(error).__name__)
        return False


def collect_status(*, now: datetime | None = None) -> Status:
    now = now or datetime.now(UTC)
    unreadable: set[Check] = set()
    database_ok = _database_answers()
    migrations: int | None = None
    worker: int | None = None
    queued: int | None = None
    failed: int | None = None
    garmin: GarminReading | str | None = None
    withings: WithingsReading | None = None
    due: ProgressReading | None = None
    if database_ok:
        migrations = _probe(Check.MIGRATIONS, unreadable, _unapplied_migrations)
        worker = _probe(Check.WORKER, unreadable, lambda: _worker_minutes_ago(now))
        counts = _probe(Check.JOBS, unreadable, _job_counts)
        if counts is not None:
            queued, failed = counts
        garmin = _probe(Check.GARMIN, unreadable, lambda: _garmin(now))
        withings = _probe(Check.WITHINGS, unreadable, lambda: _withings(now))
        due = _probe(Check.PROGRESS, unreadable, lambda: _progress(now))
    free = _probe(Check.DISK, unreadable, lambda: _free_gb(Path(settings.TRAILDEN_DATA_DIR)),
                  in_database=False)
    update_check = statefiles.read_update_check(Path(settings.TRAILDEN_UPDATE_CHECK_FILE), now=now)
    request = Path(settings.TRAILDEN_UPDATE_REQUEST_FILE)
    waiting = statefiles.request_waiting(request)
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
        tunnel=read_tunnel(),
        unreadable=frozenset(unreadable),
        update_newest=statefiles.newest_release(
            statefiles.read_update_available(Path(settings.TRAILDEN_UPDATE_AVAILABLE_FILE)), update_check),
        update_check=update_check,
        update_result=statefiles.read_update_result(Path(settings.TRAILDEN_UPDATE_RESULT_FILE), now=now),
        update_request_waiting=waiting,
        update_request_minutes_ago=statefiles.request_minutes_waiting(request, now=now) if waiting else None,
        update_pressed_just_now=statefiles.request_sent_within(
            request, settings.TRAILDEN_UPDATE_PRESS_GAP_SECONDS, now=now.timestamp()),
        last_backup=statefiles.read_backup_result(Path(settings.TRAILDEN_BACKUP_RESULT_FILE), now=now),
        backups_kept=statefiles.count_backups(Path(settings.TRAILDEN_BACKUP_DIR),
                                              Path(settings.TRAILDEN_BACKUP_MANIFEST)),
        last_restore_test=statefiles.read_restore_test_result(Path(settings.TRAILDEN_RESTORE_TEST_FILE),
                                                              now=now),
        build_complete=read_build(),
        garmin=UNKNOWN if garmin is None else garmin,
        withings=withings,
        encryption_key=sealing.sealer() is not None,
        progress=due,
    )
