"""Shared by the status tests: the shape every value of the status report must have."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from pytest_django.fixtures import Settings

from trailden_web.report import REPORT_KEYS, REPORT_TITLE, Problem

_CODES = "|".join(problem.value for problem in Problem)

# The shape each value must have, whatever the input. A leak test checks real reports against it too.
VALUE_SHAPES = {
    "status": r"ok|not ok",
    "version": r"unknown|[0-9][0-9A-Za-z.+!-]{0,31}",
    "release": r"unknown|v[0-9]+\.[0-9]+\.[0-9]+",
    "time_utc": r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}",
    "database": r"ok|not ok",
    "migrations_unapplied": r"unknown|[0-9]+",
    "worker_last_seen": r"unknown|never|[0-9]+ min ago",
    "jobs_queued": r"unknown|[0-9]+",
    "jobs_failed": r"unknown|[0-9]+",
    "data_free_gb": r"unknown|[0-9]+",
    "login_configured": r"yes|no",
    "tunnel": r"running|not running|not set up|unknown",
    "update_available": r"none|unknown|v[0-9]+\.[0-9]+\.[0-9]+",
    "last_update": (r"never|unknown|running|updated|rolled_back|rollback_failed|refused|bad_request|busy"
                    r"|current"),
    "last_check_age": r"never|unknown|[0-9]+ h ago",
    "last_backup": r"never|unknown|[0-9]+ h ago \((?:ok|dump_failed|write_failed)\)",
    "backups_kept": r"unknown|[0-9]+",
    "last_restore_test": r"never|unknown|[0-9]+ d ago \((?:ok|count_mismatch|restore_failed|no_backup)\)",
    "problems": rf"none|(?:{_CODES})(?:, (?:{_CODES}))*",
}


def parse_report(text: str) -> dict[str, str]:
    """The report as {key: value}. Fails unless it is exactly the title and the fixed keys, in order."""
    assert text.endswith("\n")
    first, *rest = text.splitlines()
    assert first == REPORT_TITLE
    pairs = [line.split(": ", 1) for line in rest]
    assert [pair[0] for pair in pairs] == list(REPORT_KEYS)
    assert all(len(pair) == 2 for pair in pairs)
    return {key: value for key, value in pairs}


def assert_shapes(values: dict[str, str]) -> None:
    assert set(values) == set(VALUE_SHAPES)
    for key, value in values.items():
        assert re.fullmatch(VALUE_SHAPES[key], value), (key, value)


def stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def plant_state(folder: Path, settings: Settings) -> Path:
    """A healthy set of ops/'s state files in ``folder/state``, and one dump in ``folder/backups``: a backup
    that ran just now, a restore test that passed, no update to talk about. Points the settings at them.
    Returns the state folder. (Without this the report says that no backup ever ran, a problem of its own.)"""
    state = folder / "state"
    backups = folder / "backups"
    state.mkdir()
    backups.mkdir()
    (backups / "trailden-20261204T033112Z.dump").write_bytes(b"made up")
    (state / "backup-result").write_text(f"time={stamp()}\noutcome=ok\nkind=nightly\nsize_mb=1\nkept=1\n")
    (state / "restore-test-result").write_text(
        f"time={stamp()}\noutcome=ok\ntables=2\nmismatched=0\nmismatched_tables=none\nmigrations=same\n")
    for name in ("REQUEST_FILE", "AVAILABLE_FILE", "CHECK_FILE", "RESULT_FILE"):
        setattr(settings, f"TRAILDEN_UPDATE_{name}", state / f"update-{name.split('_')[0].lower()}")
    settings.TRAILDEN_BACKUP_RESULT_FILE = state / "backup-result"
    settings.TRAILDEN_RESTORE_TEST_FILE = state / "restore-test-result"
    settings.TRAILDEN_BACKUP_DIR = backups
    return state
