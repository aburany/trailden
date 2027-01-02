"""What the status page and the status report are allowed to say. Pure: no database, no files, no Django.

``collect_status()`` (status.py) measures. ``Status`` below is the only thing that crosses over, and it
holds nothing but numbers, yes/no values, fixed codes, a time, release tags (``vN.N.N``) and two short
strings (the version and the release tag). ``build_report()`` turns it into the text you paste into the chat,
from a fixed list of fields (``REPORT_KEYS``). It re-checks every value on the way out, so even a ``Status``
built from garbage can only print numbers, fixed words and strings of a fixed shape. It never prints an email,
a name, a file name, a path, raw error text or any measured value from your training data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from enum import StrEnum

from trailden_web.training.codes import SYNC_COUNTS, WITHINGS_RESULTS, SyncResult

# A worker that did nothing for this long is "stale". The heartbeat job runs once a minute.
WORKER_STALE_MINUTES = 5
# Less free space than this on the data folder is a problem (bootstrap wants 5 GB on the disk too).
DISK_LOW_GB = 5

UNKNOWN = "unknown"
NEVER = "never"  # a state file that isn't there yet (as opposed to one that can't be read: "unknown")
NONE = "none"

# The nightly backup runs at 03:30: a result older than this means a night was missed.
BACKUP_STALE_HOURS = 36
# The restore test runs monthly: older than this means a month was missed.
RESTORE_TEST_STALE_DAYS = 45
# A result that still says "running" after this long is a crashed update, not a running one: the buttons
# come back.
UPDATE_RUNNING_MAX_MINUTES = 120
# A request from the buttons that has waited this long is a problem: nothing picks it up (the path unit has
# stopped watching, or the service can't start). Root takes a request within a second; the longest it waits
# outside an update is behind a check that is still fetching (update.sh cuts the fetch at 2 minutes).
UPDATE_REQUEST_STUCK_MINUTES = 5

# The outcome words ops/ writes (ops/update.sh, backup.sh, restore-test.sh). Anything else reads as "unknown".
# "updated_with_warning": the update worked, but an optional step (the recompute, the tunnel's package or the
# tunnel itself, named in the step) did not. "tag_moved" is a fetch that failed because a release tag on
# GitHub was moved.
UPDATE_OUTCOMES = frozenset({"running", "updated", "updated_with_warning", "rolled_back", "rollback_failed",
                             "refused", "bad_request", "busy", "current"})
UPDATE_STEPS = frozenset({"none", "request", "lock", "fetch", "tag_moved", "tag", "dirty", "backup",
                          "checkout", "bootstrap", "restore", "rollback", "recompute", "tunnel_package",
                          "tunnel"})
CHECK_OUTCOMES = frozenset({"ok", "fetch_failed", "no_tags"})
CHECK_STEPS = frozenset({"none", "fetch", "tag_moved"})
BACKUP_OUTCOMES = frozenset({"ok", "dump_failed", "write_failed"})
RESTORE_TEST_OUTCOMES = frozenset({"ok", "count_mismatch", "restore_failed", "no_backup", "no_space"})

# [0-9] and re.ASCII on purpose: "\d" also matches digits of other scripts. At most 9 digits in a number:
# a tag with thousands of digits is not a release (and int() refuses to read one that long).
_RELEASE = re.compile(r"v[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}", re.ASCII)
_VERSION = re.compile(r"[0-9][0-9A-Za-z.+!-]{0,31}", re.ASCII)


def release_key(tag: object) -> tuple[int, int, int] | None:
    """``v1.2.3`` as (1, 2, 3) for comparing, or None for anything that is not a release tag."""
    if not isinstance(tag, str) or not _RELEASE.fullmatch(tag):
        return None
    major, minor, patch = tag[1:].split(".")
    return int(major), int(minor), int(patch)


def is_newer(tag: str, release: str) -> bool:
    """Whether release tag ``tag`` is higher than the running ``release``. A running release that isn't a tag
    ("unknown": the checkout isn't exactly on one) counts as older than every tag."""
    new = release_key(tag)
    if new is None:
        return False
    running = release_key(release)
    return running is None or new > running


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
    GARMIN = "garmin"
    WITHINGS = "withings"
    PROGRESS = "progress"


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
    # The built pages (trailden_web/frontend/) are missing or incomplete: the system check's Error E001,
    # which stops ``migrate``. The report says it with this code only, never which file (``trailden-web
    # check`` names it).
    BUILD_INCOMPLETE = "build_incomplete"
    LOGIN_NOT_CONFIGURED = "login_not_configured"
    TUNNEL_NOT_RUNNING = "tunnel_not_running"
    BACKUP_NEVER_RAN = "backup_never_ran"
    BACKUP_UNREADABLE = "backup_unreadable"
    BACKUP_FAILED = "backup_failed"
    BACKUP_STALE = "backup_stale"
    BACKUPS_NONE = "backups_none"
    BACKUPS_UNREADABLE = "backups_unreadable"
    RESTORE_TEST_FAILED = "restore_test_failed"
    RESTORE_TEST_STALE = "restore_test_stale"
    UPDATE_ROLLBACK_FAILED = "update_rollback_failed"
    # A request from the buttons has waited UPDATE_REQUEST_STUCK_MINUTES or more while no update runs.
    UPDATE_REQUEST_STUCK = "update_request_stuck"
    # The Garmin sync is on and has failed for more than a day (``garmin_sync_state.FAILING_AFTER``). Off is
    # not a problem.
    GARMIN_SYNC_FAILING = "garmin_sync_failing"
    # No good fetch of the weights for a day or more, while Withings is connected.
    WITHINGS_FAILING = "withings_failing"
    WITHINGS_UNREADABLE = "withings_unreadable"
    # The server has no key to encrypt with: nothing of Withings' is fetched or read (``training.sealing``).
    ENCRYPTION_KEY_MISSING = "encryption_key_missing"
    # The answers of the page "Progress" have been due for more than a day (``progress.FAILING_AFTER``).
    PROGRESS_FAILING = "progress_failing"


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
class Stamped:
    """One of ops/'s result files, already read and checked: how long ago it was written, and its outcome."""

    minutes_ago: int
    outcome: str
    # Only the update check has a step (what failed: "none", "fetch" or "tag_moved"), and only the backup and
    # the restore test count the dump files the manifest does not list ("unlisted_files").
    step: str = "none"
    unlisted_files: int = 0


@dataclass(frozen=True)
class UpdateResult:
    """ops/update.sh's last result file, already read and checked."""

    minutes_ago: int
    outcome: str
    from_tag: str  # a release tag, or "unknown"
    to_tag: str  # a release tag, or "none"
    step: str
    restored: bool


@dataclass(frozen=True)
class GarminReading:
    """The Garmin sync that is on: counts and a fixed code, nothing of a workout."""

    minutes_ago: int | None  # since the last run ended; None: none yet
    result: str  # one of ``SyncResult``
    counts: tuple[tuple[str, int], ...]  # ``SYNC_COUNTS`` of the last run
    given_up: int  # workouts tried several times that didn't come
    failing: bool  # for more than a day


@dataclass(frozen=True)
class ProgressReading:
    """The answers of the page "Progress": for how long they have been due, nothing of what they say."""

    due_hours: int | None  # None: they are up to date
    failing: bool = False


OFF = "off"


def safe_garmin(raw: object) -> GarminReading | str:
    """The sync's reading re-checked on its way out: "off", or fixed words and whole numbers, or "unknown"."""
    if isinstance(raw, str) and raw == OFF:
        return OFF
    results = {result.value for result in SyncResult}
    if not isinstance(raw, GarminReading) or not isinstance(raw.result, str) or raw.result not in results:
        return UNKNOWN
    found = dict(raw.counts)
    return GarminReading(_count(raw.minutes_ago), raw.result,
                         tuple((name, _count(found.get(name)) or 0) for name in SYNC_COUNTS),
                         _count(raw.given_up) or 0, raw.failing is True)


@dataclass(frozen=True)
class WithingsReading:
    """The connection to Withings: how many there are, and one's last fetch: when, and our code for how it
    ended. **No count of what it read**: the report is pasted into a chat, and nothing that comes from
    Withings may be. (More than one: the one that has failed the longest.)"""

    connected: int
    minutes_ago: int | None = None
    result: str = ""
    failing: bool = False


# What a state file's reading can be: the checked contents, "never" (no file) or "unknown" (anything else).
Reading = Stamped | str


def safe_stamped(raw: object, outcomes: frozenset[str]) -> Reading:
    """A reading re-checked on its way out: a ``Stamped`` with a known outcome, "never", or "unknown"."""
    if isinstance(raw, str) and raw == NEVER:
        return NEVER
    if (isinstance(raw, Stamped) and _is_count(raw.minutes_ago)
            and isinstance(raw.outcome, str) and raw.outcome in outcomes):
        step = raw.step if isinstance(raw.step, str) and raw.step in CHECK_STEPS else "none"
        unlisted = max(0, raw.unlisted_files) if _is_count(raw.unlisted_files) else 0
        return Stamped(max(0, raw.minutes_ago), raw.outcome, step, unlisted)
    return UNKNOWN


def safe_update_result(raw: object) -> UpdateResult | str:
    """The last update's result re-checked: every word must be a fixed one, else "never" or "unknown"."""
    if isinstance(raw, str) and raw == NEVER:
        return NEVER
    if (isinstance(raw, UpdateResult) and _is_count(raw.minutes_ago)
            and raw.outcome in UPDATE_OUTCOMES and raw.step in UPDATE_STEPS and isinstance(raw.restored, bool)
            and (raw.from_tag == UNKNOWN or release_key(raw.from_tag) is not None)
            and (raw.to_tag == NONE or release_key(raw.to_tag) is not None)):
        return UpdateResult(max(0, raw.minutes_ago), raw.outcome, raw.from_tag, raw.to_tag, raw.step,
                            raw.restored)
    return UNKNOWN


def safe_newest(raw: object) -> str:
    """The newest release the last check found: a release tag, "none" (no release tag yet) or "unknown"."""
    if isinstance(raw, str) and (raw == NONE or release_key(raw) is not None):
        return raw
    return UNKNOWN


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
    # Updates (ops/update.sh): the newest release the last check found, when that check ran, how the last
    # update ended, and whether a request from the buttons is still waiting to be picked up.
    update_newest: str = UNKNOWN
    update_check: Reading = NEVER
    update_result: UpdateResult | str = NEVER
    update_request_waiting: bool = False
    # How long the waiting request has been there, in whole minutes (None: none, or not readable), and whether
    # the page sent a request less than the gap ago (settings.TRAILDEN_UPDATE_PRESS_GAP_SECONDS: no button
    # then).
    update_request_minutes_ago: int | None = None
    update_pressed_just_now: bool = False
    # Backups (ops/backup.sh, ops/restore-test.sh): the last results, and how many dumps are in the folder.
    last_backup: Reading = NEVER
    backups_kept: int | None = None
    last_restore_test: Reading = NEVER
    # Whether the built pages are whole (serving.frontend_problems finds nothing). Anything but True is the
    # problem "build_incomplete".
    build_complete: bool = True
    # The Garmin sync that is on, or "off".
    garmin: GarminReading | str = OFF
    withings: WithingsReading | None = None  # None: not readable
    encryption_key: bool = False  # there is one that is fit; never more about it
    progress: ProgressReading | None = ProgressReading(None)  # None: not readable


def _is_count(value: object) -> bool:
    """A whole number that isn't a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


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
    if status.build_complete is not True:
        found.append(Problem.BUILD_INCOMPLETE)
    if not status.login_configured:
        found.append(Problem.LOGIN_NOT_CONFIGURED)
    # "Not set up" and "unknown" are not problems: the app also runs without the tunnel (on this machine
    # only). Only a tunnel that is there and not running is.
    if safe_tunnel(status.tunnel) == Tunnel.NOT_RUNNING:
        found.append(Problem.TUNNEL_NOT_RUNNING)
    found.extend(_backup_problems(status))
    result = safe_update_result(status.update_result)
    if isinstance(result, UpdateResult) and result.outcome == "rollback_failed":
        found.append(Problem.UPDATE_ROLLBACK_FAILED)
    if _request_stuck(status):
        found.append(Problem.UPDATE_REQUEST_STUCK)
    # A reading that failed is no problem of its own: the database's or the migrations' line says why.
    garmin = safe_garmin(status.garmin)
    if isinstance(garmin, GarminReading) and garmin.failing and Check.GARMIN not in unreadable:
        found.append(Problem.GARMIN_SYNC_FAILING)
    if status.database_ok:
        if not isinstance(status.withings, WithingsReading):
            found.append(Problem.WITHINGS_UNREADABLE)
        elif status.withings.failing is True:
            found.append(Problem.WITHINGS_FAILING)
        if isinstance(status.progress, ProgressReading) and status.progress.failing is True:
            found.append(Problem.PROGRESS_FAILING)
    if status.encryption_key is not True:
        found.append(Problem.ENCRYPTION_KEY_MISSING)
    return tuple(found)


def _update_running(result: object) -> bool:
    """A result that says "running" and is less than two hours old (an older one is a crashed update)."""
    return (isinstance(result, UpdateResult) and result.outcome == "running"
            and result.minutes_ago <= UPDATE_RUNNING_MAX_MINUTES)


def _request_stuck(status: Status) -> bool:
    """A request has waited UPDATE_REQUEST_STUCK_MINUTES or more, and no update runs (the service runs one
    request at a time: one that waits for a running update is not stuck)."""
    minutes = _count(status.update_request_minutes_ago)
    return (status.update_request_waiting is True and minutes is not None
            and minutes >= UPDATE_REQUEST_STUCK_MINUTES
            and not _update_running(safe_update_result(status.update_result)))


def _backup_problems(status: Status) -> list[Problem]:
    """A backup that never ran, failed or is a night late; no dump in the folder; a failed restore test."""
    found: list[Problem] = []
    backup = safe_stamped(status.last_backup, BACKUP_OUTCOMES)
    kept = _count(status.backups_kept)
    if backup == NEVER:
        found.append(Problem.BACKUP_NEVER_RAN)
    elif not isinstance(backup, Stamped):
        found.append(Problem.BACKUP_UNREADABLE)
    elif backup.outcome != "ok":
        found.append(Problem.BACKUP_FAILED)
    elif backup.minutes_ago > BACKUP_STALE_HOURS * 60:
        found.append(Problem.BACKUP_STALE)
    if kept is None:
        found.append(Problem.BACKUPS_UNREADABLE)
    elif kept == 0 and backup != NEVER:
        found.append(Problem.BACKUPS_NONE)
    test = safe_stamped(status.last_restore_test, RESTORE_TEST_OUTCOMES)
    # "Never" is not a fault: the first test runs on the first of the month.
    if isinstance(test, Stamped):
        if test.outcome != "ok":
            found.append(Problem.RESTORE_TEST_FAILED)
        elif test.minutes_ago > RESTORE_TEST_STALE_DAYS * 24 * 60:
            found.append(Problem.RESTORE_TEST_STALE)
    return found


def _number(value: object, *, readable: bool = True) -> str:
    count = _count(value)
    return str(count) if readable and count is not None else UNKNOWN


def _time(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


# The report's keys, in order. A test compares the report's lines with this list and checks each value
# against a pattern, so a field can't be added by accident.
REPORT_KEYS = (
    "status", "version", "release", "time_utc", "database", "migrations_unapplied", "worker_last_seen",
    "jobs_queued", "jobs_failed", "data_free_gb", "login_configured", "tunnel", "update_available",
    "last_update", "last_check_age", "last_backup", "backups_kept", "last_restore_test",
    "garmin_sync", "garmin_last_run", "withings", "encryption_key",
    "progress_answers", "problems",
)
REPORT_TITLE = "Trailden status report"


def _age(reading: object, outcomes: frozenset[str], *, unit_minutes: int, unit: str,
         with_outcome: bool) -> str:
    """"5 h ago (ok)", "never" or "unknown": a reading as the report words it."""
    checked = safe_stamped(reading, outcomes)
    if not isinstance(checked, Stamped):
        return checked
    text = f"{checked.minutes_ago // unit_minutes} {unit} ago"
    return f"{text} ({checked.outcome})" if with_outcome else text


def _update_available(status: Status) -> str:
    """The newest release found if it is newer than the one running; "none" if not; "unknown" if not known."""
    newest = safe_newest(status.update_newest)
    if newest in (NONE, UNKNOWN):
        return newest
    return newest if is_newer(newest, safe_release(status.release)) else NONE


def _last_update_word(status: Status) -> str:
    result = safe_update_result(status.update_result)
    return result.outcome if isinstance(result, UpdateResult) else result


def _garmin(status: Status) -> tuple[str, str]:
    """The sync's two lines: when it ran and how that ended, and what that run counted."""
    found = safe_garmin(status.garmin)
    if status.database_ok is not True or Check.GARMIN in status.unreadable or found == UNKNOWN:
        return UNKNOWN, UNKNOWN
    if not isinstance(found, GarminReading):
        return OFF, NONE
    if found.minutes_ago is None:
        return NEVER, NONE
    counts = ", ".join(f"{name} {count}" for name, count in (*found.counts, ("given_up", found.given_up)))
    return f"{found.minutes_ago} min ago ({found.result or NEVER})", counts


def _withings(reading: object) -> str:
    """"off" (not connected), "never" (not fetched yet), "12 min ago (ok)" or "unknown"."""
    if not isinstance(reading, WithingsReading) or _count(reading.connected) is None:
        return UNKNOWN
    if _count(reading.connected) == 0:
        return "off"
    minutes = _count(reading.minutes_ago)
    if minutes is None or not reading.result:
        return NEVER
    return f"{minutes} min ago ({reading.result if reading.result in WITHINGS_RESULTS else UNKNOWN})"


def _progress(reading: object) -> str:
    """"up to date", "due for 3 h" or "unknown"."""
    if not isinstance(reading, ProgressReading):
        return UNKNOWN
    hours = _count(reading.due_hours)
    return "up to date" if hours is None else f"due for {hours} h"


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
    garmin_sync, garmin_last_run = _garmin(status)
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
        ("update_available", _update_available(status)),
        ("last_update", _last_update_word(status)),
        ("last_check_age", _age(status.update_check, CHECK_OUTCOMES, unit_minutes=60, unit="h",
                                with_outcome=False)),
        ("last_backup", _age(status.last_backup, BACKUP_OUTCOMES, unit_minutes=60, unit="h",
                             with_outcome=True)),
        ("backups_kept", _number(status.backups_kept)),
        ("last_restore_test", _age(status.last_restore_test, RESTORE_TEST_OUTCOMES, unit_minutes=1440,
                                   unit="d", with_outcome=True)),
        ("garmin_sync", garmin_sync), ("garmin_last_run", garmin_last_run),
        ("withings", _withings(status.withings if database else None)),
        ("encryption_key", "there" if status.encryption_key is True else "missing"),
        ("progress_answers", _progress(status.progress if database else None)),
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

    @property
    def word(self) -> str:
        """What the last column says: a word, not only a colour. Nothing about a value nobody could read:
        "unknown" is not "ok"."""
        return "check" if not self.good else "" if self.value == UNKNOWN else "ok"


def page_rows(status: Status, home: tzinfo) -> tuple[Row, ...]:
    """The fields of the report he can use, with a label and a yes/no for each. The time is his own
    (``home``); the version is in the report only (the release says it better), and how many backups are kept
    and the encryption key show once they are a problem."""
    fields = {**dict(report_fields(status)),
              "time_here": status.now.astimezone(home).strftime("%a %-d %b %Y, %H:%M")}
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
        "last_backup": {Problem.BACKUP_NEVER_RAN, Problem.BACKUP_UNREADABLE, Problem.BACKUP_FAILED,
                        Problem.BACKUP_STALE},
        "backups_kept": {Problem.BACKUPS_NONE, Problem.BACKUPS_UNREADABLE},
        "last_restore_test": {Problem.RESTORE_TEST_FAILED, Problem.RESTORE_TEST_STALE},
        "garmin_sync": {Problem.GARMIN_SYNC_FAILING},
        "withings": {Problem.WITHINGS_FAILING, Problem.WITHINGS_UNREADABLE},
        "encryption_key": {Problem.ENCRYPTION_KEY_MISSING},
        "progress_answers": {Problem.PROGRESS_FAILING},
    }
    labels = (
        ("release", "Release"), ("time_here", "Time now"),
        ("database", "Database"), ("migrations_unapplied", "Migrations not applied"),
        ("worker_last_seen", "Worker last seen"), ("jobs_queued", "Jobs waiting"),
        ("jobs_failed", "Jobs failed"), ("data_free_gb", "Free space on the data folder (GB)"),
        ("login_configured", "Login fully configured"), ("tunnel", "Tunnel (web address)"),
        ("last_backup", "Last backup"), ("backups_kept", "Backups kept"),
        ("last_restore_test", "Last restore test"), ("garmin_sync", "Garmin sync"),
        ("garmin_last_run", "Garmin sync, last run"), ("withings", "Weights from Withings"),
        ("encryption_key", "Key for Withings and Health"),
        ("progress_answers", "Answers of the page Progress"),
    )
    rows = {key: Row(label, fields[key], not (bad.get(key, set()) & found)) for key, label in labels}
    only_when_wrong = {"backups_kept", "encryption_key"}
    return tuple(row for key, row in rows.items() if key not in only_when_wrong or not row.good)


# --- the "Updates" box on the status page ----------------------------------------------------------------

def ago(minutes: int) -> str:
    """"just now", "5 minutes ago", "3 hours ago", "4 days ago"."""
    minutes = max(0, minutes)
    if minutes < 2:
        return "just now"
    if minutes < 120:
        return f"{minutes} minutes ago"
    if minutes < 48 * 60:
        return f"{minutes // 60} hours ago"
    return f"{minutes // 1440} days ago"


# What each step of an update was doing when it stopped, in words. The step itself is one of UPDATE_STEPS.
_STEP_WORDS = {
    "none": "", "request": "reading the request", "lock": "waiting for another update",
    "fetch": "fetching the release list", "tag": "choosing the release", "dirty": "checking the code folder",
    "backup": "taking the backup",
    "checkout": "checking the new code out", "bootstrap": "setting the new release up",
    "restore": "restoring the database", "rollback": "setting the old release up again",
    "tag_moved": "fetching the release list (a release tag was moved on GitHub)",
    "recompute": "queuing the recompute of stored workouts",
    "tunnel_package": "installing the tunnel program", "tunnel": "starting the tunnel",
}
_CHECK_WORDS = {"ok": "", "fetch_failed": " - the repository could not be reached",
                "no_tags": " - no release tag found"}
_TAG_MOVED_WORDS = " - a release tag was moved on GitHub, so nothing could be fetched (see ops/README.md)"


@dataclass(frozen=True)
class UpdateCard:
    """What the "Updates" box says. Every word is fixed, an age, or a release tag."""

    running: str  # the release running ("v0.1.0" or "unknown")
    newest: str  # the newest release the last check found, in words
    last_check: str
    last_update: str
    update_to: str | None  # the release the "Update to" button names; None: no such button
    can_check: bool  # whether the "Check for updates" button is shown
    note: str  # "", or a line about an update that is running, a request that is waiting, or a press just now
    good: bool  # False when the last update could not be rolled back
    # "", or the line that says the last update needs fixing by hand first: while update-result says
    # rollback_failed, update.sh refuses an update request (also a cut-off update), so no "Update to" is
    # offered.
    repair: str = ""


REPAIR_FIRST = ("The last update needs fixing on the NAS first (see \"If an update fails\" in "
                "ops/README.md). Until then the NAS refuses an update from this page; \"Check for updates\" "
                "still works.")


def _update_sentence(result: UpdateResult) -> str:
    when, step = ago(result.minutes_ago), _STEP_WORDS[result.step]
    frm, to = result.from_tag, result.to_tag
    if result.outcome == "running":
        return f"An update to {to} is running (started {when})."
    if result.outcome == "updated":
        return f"Updated from {frm} to {to} ({when})."
    if result.outcome == "updated_with_warning":
        return (f"Updated from {frm} to {to} ({when}), but an optional step did not work: {step}. "
                "The app and the worker run.")
    if result.outcome == "current":
        return f"{to} was already running ({when})."
    if result.outcome == "refused":
        return f"The update to {to} was refused while {step}. Nothing was changed ({when})."
    if result.outcome == "rolled_back":
        database = "restored from the backup" if result.restored else "left as it was"
        return (f"The update to {to} failed while {step}. Rolled back to {frm}; "
                f"the database was {database} ({when}).")
    if result.outcome == "rollback_failed" and result.step == "none":
        # update.sh's record of an update that was cut off (a restart, a kill): nothing was rolled back.
        update = f"The update to {to}" if to != NONE else "An update"
        return (f"{update} was cut off before it ended ({when}), and nothing was rolled back. It may have "
                "stopped half way: see \"If an update fails\" in ops/README.md, part \"If an update was cut "
                "off\".")
    if result.outcome == "rollback_failed":
        return (f"The update to {to} failed, and putting {frm} back failed too, while {step} ({when}). "
                "The app may be stopped: see \"If an update fails\" in ops/README.md.")
    if result.outcome == "bad_request":
        return f"A request was not understood and was ignored ({when})."
    return (f"A request found another update or check running and was dropped ({when}). "
            "Press the button again.")


def update_card(status: Status) -> UpdateCard:
    """The "Updates" box, from the same readings as the report (and re-checked the same way)."""
    release = safe_release(status.release)
    newest = safe_newest(status.update_newest)
    available = _update_available(status)
    if release_key(available) is not None:
        newest_text = f"{available} (newer than the one running)"
    elif release_key(newest) is not None:
        newest_text = f"{newest} (nothing newer)"
    elif newest == NONE:
        newest_text = "no release yet"
    else:
        newest_text = "not known yet: check for updates"
    check = safe_stamped(status.update_check, CHECK_OUTCOMES)
    if isinstance(check, Stamped):
        words = _TAG_MOVED_WORDS if check.outcome == "fetch_failed" and check.step == "tag_moved" \
            else _CHECK_WORDS[check.outcome]
        last_check = ago(check.minutes_ago) + words
    else:
        last_check = "never" if check == NEVER else "unknown (the file could not be read)"
    result = safe_update_result(status.update_result)
    if isinstance(result, UpdateResult):
        last_update = _update_sentence(result)
    else:
        last_update = "none yet" if result == NEVER else "unknown (the result file could not be read)"
    running_now = _update_running(result)
    waiting = status.update_request_waiting is True
    pressed = status.update_pressed_just_now is True
    note = ""
    if running_now:
        note = "An update is running. This page may be unreachable for a moment while the app restarts."
    elif _request_stuck(status):
        note = (f"A request has waited {_count(status.update_request_minutes_ago)} minutes. The NAS has not "
                "picked it up: see \"Updates\", point 5, in ops/README.md.")
    elif waiting:
        note = "A request is waiting for the NAS to pick it up. Reload this page in a minute."
    elif pressed:
        note = "A button was pressed a moment ago. Reload this page in a few seconds."
    busy = running_now or waiting or pressed
    failed = isinstance(result, UpdateResult) and result.outcome == "rollback_failed"
    return UpdateCard(
        running=release, newest=newest_text, last_check=last_check, last_update=last_update,
        update_to=available if release_key(available) is not None and not busy and not failed else None,
        can_check=not busy, note=note, good=not failed, repair=REPAIR_FIRST if failed else "")
