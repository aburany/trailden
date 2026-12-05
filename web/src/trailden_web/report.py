"""What the status page and the status report are allowed to say. Pure: no database, no files, no Django.

``collect_status()`` (status.py) measures. ``Status`` below is the only thing that crosses over, and it
holds nothing but numbers, yes/no values, fixed codes, a time and two short strings (the version and the
release tag). ``build_report()`` turns it into the text you paste into the chat, from a fixed list of
fields (``REPORT_KEYS``). It re-checks every value on the way out, so even a ``Status`` built from
garbage can only print numbers, fixed words and strings of a fixed shape. It never prints an email, a
name, a file name, a path, raw error text or any measured value from your training data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

# A worker that did nothing for this long is "stale". The heartbeat job runs once a minute.
WORKER_STALE_MINUTES = 5
# Less free space than this on the data folder is a problem (bootstrap wants 5 GB on the disk too).
DISK_LOW_GB = 5

UNKNOWN = "unknown"

# [0-9] and re.ASCII on purpose: "\d" also matches digits of other scripts.
_RELEASE = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+", re.ASCII)
_VERSION = re.compile(r"[0-9][0-9A-Za-z.+!-]{0,31}", re.ASCII)


def safe_release(raw: object) -> str:
    """The release tag if it is exactly ``vN.N.N``, else "unknown". Never anything else."""
    return raw if isinstance(raw, str) and _RELEASE.fullmatch(raw) else UNKNOWN


def safe_version(raw: object) -> str:
    """The package version if it has the usual shape (``0.1.2``), else "unknown"."""
    return raw if isinstance(raw, str) and _VERSION.fullmatch(raw) else UNKNOWN


class Check(StrEnum):
    """A thing we try to read. If reading it fails, the report says "unknown" for it."""

    DATABASE = "database"
    MIGRATIONS = "migrations"
    WORKER = "worker"
    JOBS = "jobs"
    DISK = "disk"


class Problem(StrEnum):
    """The fixed codes the report may print under "problems". Nothing else is ever printed there."""

    DATABASE_DOWN = "database_down"
    MIGRATIONS_UNREADABLE = "migrations_unreadable"
    MIGRATIONS_PENDING = "migrations_pending"
    WORKER_UNREADABLE = "worker_unreadable"
    WORKER_NEVER_SEEN = "worker_never_seen"
    WORKER_STALE = "worker_stale"
    JOBS_UNREADABLE = "jobs_unreadable"
    JOBS_FAILED = "jobs_failed"
    DISK_UNREADABLE = "disk_unreadable"
    DISK_LOW = "disk_low"
    LOGIN_NOT_CONFIGURED = "login_not_configured"
    TUNNEL_NOT_RUNNING = "tunnel_not_running"


class Tunnel(StrEnum):
    """The Cloudflare tunnel service as the report words it. "Running" means the service is up, not that
    Cloudflare has accepted it: that is for the Cloudflare dashboard to say."""

    RUNNING = "running"
    NOT_RUNNING = "not running"
    NOT_SET_UP = "not set up"
    UNKNOWN = "unknown"


def safe_tunnel(raw: object) -> str:
    """One of the four fixed words, else "unknown". Never anything else."""
    return next((word.value for word in Tunnel if isinstance(raw, str) and raw == word.value), UNKNOWN)


@dataclass(frozen=True)
class Status:
    """Everything the status page and the report are built from. None means "could not be read"."""

    version: str
    release: str
    now: datetime
    database_ok: bool
    login_configured: bool
    migrations_unapplied: int | None = None
    # Whole minutes since the worker's last heartbeat. None: never seen (or not readable: see unreadable).
    worker_minutes_ago: int | None = None
    jobs_queued: int | None = None
    jobs_failed: int | None = None
    data_free_gb: int | None = None
    # Whether the tunnel service runs. Not a database reading, so it is not one of the ``unreadable`` checks.
    tunnel: Tunnel = Tunnel.UNKNOWN
    unreadable: frozenset[Check] = field(default_factory=frozenset)


def _count(value: object) -> int | None:
    """A non-negative whole number, or None. A bool is not a number here."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return max(0, value)


def problems(status: Status) -> tuple[Problem, ...]:
    """What is wrong, as fixed codes, in a fixed order."""
    found: list[Problem] = []
    unreadable = status.unreadable
    if not status.database_ok:
        # The rest lives in the database: say it once instead of piling on.
        found.append(Problem.DATABASE_DOWN)
    else:
        migrations = _count(status.migrations_unapplied)
        if Check.MIGRATIONS in unreadable or migrations is None:
            found.append(Problem.MIGRATIONS_UNREADABLE)
        elif migrations > 0:
            found.append(Problem.MIGRATIONS_PENDING)
        minutes = _count(status.worker_minutes_ago)
        if Check.WORKER in unreadable:
            found.append(Problem.WORKER_UNREADABLE)
        elif minutes is None:
            found.append(Problem.WORKER_NEVER_SEEN)
        elif minutes > WORKER_STALE_MINUTES:
            found.append(Problem.WORKER_STALE)
        failed = _count(status.jobs_failed)
        if Check.JOBS in unreadable or failed is None or _count(status.jobs_queued) is None:
            found.append(Problem.JOBS_UNREADABLE)
        elif failed > 0:
            found.append(Problem.JOBS_FAILED)
    free = _count(status.data_free_gb)
    if Check.DISK in unreadable or free is None:
        found.append(Problem.DISK_UNREADABLE)
    elif free < DISK_LOW_GB:
        found.append(Problem.DISK_LOW)
    if not status.login_configured:
        found.append(Problem.LOGIN_NOT_CONFIGURED)
    # "Not set up" and "unknown" are not problems: the app also runs without the tunnel (on this machine
    # only). Only a tunnel that is there and not running is.
    if safe_tunnel(status.tunnel) == Tunnel.NOT_RUNNING:
        found.append(Problem.TUNNEL_NOT_RUNNING)
    return tuple(found)


def _number(value: object, *, readable: bool = True) -> str:
    count = _count(value)
    return str(count) if readable and count is not None else UNKNOWN


def _time(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


# The report's keys, in order. A test compares the report's lines with this list and checks each value
# against a pattern, so a field can't be added by accident.
REPORT_KEYS = (
    "status", "version", "release", "time_utc", "database", "migrations_unapplied", "worker_last_seen",
    "jobs_queued", "jobs_failed", "data_free_gb", "login_configured", "tunnel", "problems",
)
REPORT_TITLE = "Trailden status report"


def report_fields(status: Status) -> tuple[tuple[str, str], ...]:
    """The report's fields as (key, value), exactly ``REPORT_KEYS``, every value re-checked here."""
    found = problems(status)
    database = status.database_ok is True
    unreadable = status.unreadable
    minutes = _count(status.worker_minutes_ago)
    if not database or Check.WORKER in unreadable:
        seen = UNKNOWN
    else:
        seen = "never" if minutes is None else f"{minutes} min ago"
    fields = (
        ("status", "ok" if not found else "not ok"),
        ("version", safe_version(status.version)),
        ("release", safe_release(status.release)),
        ("time_utc", _time(status.now)),
        ("database", "ok" if database else "not ok"),
        ("migrations_unapplied", _number(status.migrations_unapplied,
                                          readable=database and Check.MIGRATIONS not in unreadable)),
        ("worker_last_seen", seen),
        ("jobs_queued", _number(status.jobs_queued, readable=database and Check.JOBS not in unreadable)),
        ("jobs_failed", _number(status.jobs_failed, readable=database and Check.JOBS not in unreadable)),
        ("data_free_gb", _number(status.data_free_gb, readable=Check.DISK not in unreadable)),
        ("login_configured", "yes" if status.login_configured is True else "no"),
        ("tunnel", safe_tunnel(status.tunnel)),
        ("problems", ", ".join(p.value for p in found) if found else "none"),
    )
    assert tuple(key for key, _ in fields) == REPORT_KEYS  # a slip here must fail loudly
    return fields


def build_report(status: Status) -> str:
    """The text to paste: a title and one ``key: value`` line per field. Ends with a newline."""
    lines = [REPORT_TITLE, *(f"{key}: {value}" for key, value in report_fields(status))]
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class Row:
    """One line of the status page: what it is, the value, and whether it is fine."""

    label: str
    value: str
    good: bool


def page_rows(status: Status) -> tuple[Row, ...]:
    """The same fields as the report, with a label and a yes/no for each (the page shows a word, not
    only a colour)."""
    fields = dict(report_fields(status))
    found = set(problems(status))
    bad = {
        "database": {Problem.DATABASE_DOWN},
        "migrations_unapplied": {Problem.MIGRATIONS_PENDING, Problem.MIGRATIONS_UNREADABLE},
        "worker_last_seen": {Problem.WORKER_NEVER_SEEN, Problem.WORKER_STALE, Problem.WORKER_UNREADABLE},
        "jobs_queued": {Problem.JOBS_UNREADABLE},
        "jobs_failed": {Problem.JOBS_FAILED, Problem.JOBS_UNREADABLE},
        "data_free_gb": {Problem.DISK_LOW, Problem.DISK_UNREADABLE},
        "login_configured": {Problem.LOGIN_NOT_CONFIGURED},
        "tunnel": {Problem.TUNNEL_NOT_RUNNING},
    }
    labels = (
        ("version", "Version"), ("release", "Release"), ("time_utc", "Time now (UTC)"),
        ("database", "Database"), ("migrations_unapplied", "Migrations not applied"),
        ("worker_last_seen", "Worker last seen"), ("jobs_queued", "Jobs waiting"),
        ("jobs_failed", "Jobs failed"), ("data_free_gb", "Free space on the data folder (GB)"),
        ("login_configured", "Login fully configured"), ("tunnel", "Tunnel (web address)"),
    )
    return tuple(Row(label, fields[key], not (bad.get(key, set()) & found)) for key, label in labels)
