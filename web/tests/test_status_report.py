"""The report builder (pure) and the release-file reader."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from status_helpers import assert_shapes, parse_report

from trailden_web.report import (
    DISK_LOW_GB,
    NEVER,
    REPORT_KEYS,
    WORKER_STALE_MINUTES,
    Check,
    GarminReading,
    Problem,
    ProgressReading,
    Stamped,
    Status,
    Tunnel,
    WithingsReading,
    build_report,
    page_rows,
    problems,
    report_fields,
    safe_release,
    safe_tunnel,
    safe_version,
)
from trailden_web.status import RELEASE_FILE_MAX_BYTES, read_release

NOW = datetime(2026, 12, 4, 23, 50, 41, tzinfo=UTC)


def healthy(**changes: Any) -> Status:
    base = Status(version="0.1.2", release="v0.3.0", now=NOW, database_ok=True, login_configured=True,
                  migrations_unapplied=0, worker_minutes_ago=1, jobs_queued=0, jobs_failed=0,
                  data_free_gb=900, tunnel=Tunnel.RUNNING, update_newest="v0.3.0",
                  update_check=Stamped(180, "ok"),
                  update_result=NEVER, last_backup=Stamped(300, "ok"), backups_kept=15,
                  last_restore_test=Stamped(2 * 24 * 60, "ok"),
                  withings=WithingsReading(1, 12, "ok"), encryption_key=True)
    return replace(base, **changes)


def lines(status: Status) -> dict[str, str]:
    return parse_report(build_report(status))


def test_a_healthy_report() -> None:
    assert build_report(healthy()) == (
        "Trailden status report\n"
        "status: ok\n"
        "version: 0.1.2\n"
        "release: v0.3.0\n"
        "time_utc: 2026-12-04 23:50\n"
        "database: ok\n"
        "migrations_unapplied: 0\n"
        "worker_last_seen: 1 min ago\n"
        "jobs_queued: 0\n"
        "jobs_failed: 0\n"
        "data_free_gb: 900\n"
        "login_configured: yes\n"
        "tunnel: running\n"
        "update_available: none\n"
        "last_update: never\n"
        "last_check_age: 3 h ago\n"
        "last_backup: 5 h ago (ok)\n"
        "backups_kept: 15\n"
        "last_restore_test: 2 d ago (ok)\n"
        "garmin_sync: off\n"
        "garmin_last_run: none\n"
        "withings: 12 min ago (ok)\n"
        "encryption_key: there\n"
        "progress_answers: up to date\n"
        "problems: none\n"
    )


def test_the_report_keys_are_fixed() -> None:
    assert tuple(key for key, _ in report_fields(healthy())) == REPORT_KEYS
    assert REPORT_KEYS == (
        "status", "version", "release", "time_utc", "database", "migrations_unapplied",
        "worker_last_seen", "jobs_queued", "jobs_failed", "data_free_gb", "login_configured", "tunnel",
        "update_available", "last_update", "last_check_age", "last_backup", "backups_kept",
        "last_restore_test", "garmin_sync", "garmin_last_run", "withings", "encryption_key",
        "progress_answers", "problems")


@pytest.mark.parametrize(("changes", "expected"), [
    ({}, ()),
    ({"migrations_unapplied": 2}, (Problem.MIGRATIONS_PENDING,)),
    ({"migrations_unapplied": None}, (Problem.MIGRATIONS_UNREADABLE,)),
    ({"worker_minutes_ago": None}, (Problem.WORKER_NEVER_SEEN,)),
    ({"worker_minutes_ago": WORKER_STALE_MINUTES}, ()),
    ({"worker_minutes_ago": WORKER_STALE_MINUTES + 1}, (Problem.WORKER_STALE,)),
    ({"jobs_failed": 1}, (Problem.JOBS_FAILED,)),
    ({"jobs_queued": None}, (Problem.JOBS_UNREADABLE,)),
    ({"data_free_gb": DISK_LOW_GB}, ()),
    ({"data_free_gb": DISK_LOW_GB - 1}, (Problem.DISK_LOW,)),
    ({"data_free_gb": None}, (Problem.DISK_UNREADABLE,)),
    ({"login_configured": False}, (Problem.LOGIN_NOT_CONFIGURED,)),
    ({"tunnel": Tunnel.NOT_RUNNING}, (Problem.TUNNEL_NOT_RUNNING,)),
    ({"tunnel": Tunnel.NOT_SET_UP}, ()),  # not set up yet is not a fault
    ({"tunnel": Tunnel.UNKNOWN}, ()),  # a reading that failed is not a fault either
    ({"login_configured": False, "tunnel": Tunnel.NOT_RUNNING},
     (Problem.LOGIN_NOT_CONFIGURED, Problem.TUNNEL_NOT_RUNNING)),
    ({"unreadable": frozenset({Check.WORKER}), "worker_minutes_ago": None}, (Problem.WORKER_UNREADABLE,)),
    ({"unreadable": frozenset({Check.JOBS}), "jobs_queued": None, "jobs_failed": None},
     (Problem.JOBS_UNREADABLE,)),
    ({"unreadable": frozenset({Check.MIGRATIONS}), "migrations_unapplied": None},
     (Problem.MIGRATIONS_UNREADABLE,)),
    ({"unreadable": frozenset({Check.DISK}), "data_free_gb": None}, (Problem.DISK_UNREADABLE,)),
    ({"withings": WithingsReading(0)}, ()),  # not connected: his choice, no fault
    ({"withings": WithingsReading(1, 5, "network_error")}, ()),  # a first failure is none yet
    ({"withings": WithingsReading(1, 5, "network_error", failing=True)}, (Problem.WITHINGS_FAILING,)),
    ({"withings": None}, (Problem.WITHINGS_UNREADABLE,)),
    ({"encryption_key": False}, (Problem.ENCRYPTION_KEY_MISSING,)),
    ({"encryption_key": "a-key-that-came-here-by-mistake"}, (Problem.ENCRYPTION_KEY_MISSING,)),
    ({"progress": ProgressReading(23)}, ()),  # being worked out, or not for a day yet
    ({"progress": ProgressReading(25, failing=True)}, (Problem.PROGRESS_FAILING,)),
    ({"progress": None, "unreadable": frozenset({Check.PROGRESS})}, ()),  # the database's line says why
    ({"build_complete": False}, (Problem.BUILD_INCOMPLETE,)),
    ({"garmin": GarminReading(5, "rate_limited", (), 3, failing=False)}, ()),  # not for a day yet
    ({"garmin": GarminReading(5, "key_rejected", (), 0, failing=True)}, (Problem.GARMIN_SYNC_FAILING,)),
    ({"garmin": "unknown", "unreadable": frozenset({Check.GARMIN})}, ()),
    ({"build_complete": None}, (Problem.BUILD_INCOMPLETE,)),  # anything but True: garbage is not "whole"
    ({"build_complete": False, "database_ok": False, "migrations_unapplied": None, "worker_minutes_ago": None,
      "jobs_queued": None, "jobs_failed": None},
     (Problem.DATABASE_DOWN, Problem.BUILD_INCOMPLETE)),  # the build is no database reading: said too
])
def test_problems(changes: dict[str, Any], expected: tuple[Problem, ...]) -> None:
    assert problems(healthy(**changes)) == expected


@pytest.mark.parametrize(("garmin", "sync", "last_run"), [
    ("off", "off", "none"),
    (GarminReading(None, "", (), 0, failing=False), "never", "none"),
    (GarminReading(12, "ok", (("listed", 9), ("came", 2)), 1, failing=False), "12 min ago (ok)",
     "listed 9, came 2, had 0, unread 0, simple 0, failed 0, outside 0, given_up 1"),
    (GarminReading(12, "MARKER", (), 0, failing=False), "unknown", "unknown"),
    (GarminReading(3, "ok", (("MARKER", 9), ("came", "MARKER")), -4, failing=False), "3 min ago (ok)",  # type: ignore[arg-type]
     "listed 0, came 0, had 0, unread 0, simple 0, failed 0, outside 0, given_up 0"),
    (None, "unknown", "unknown"), ("MARKER", "unknown", "unknown"),
])
def test_the_garmin_lines_say_counts_and_fixed_words_only(garmin: Any, sync: str, last_run: str) -> None:
    values = lines(healthy(garmin=garmin))
    assert_shapes(values)
    assert (values["garmin_sync"], values["garmin_last_run"]) == (sync, last_run)


def test_a_broken_build_is_named_by_its_code_only() -> None:
    values = lines(healthy(build_complete=False))
    assert_shapes(values)
    assert (values["status"], values["problems"]) == ("not ok", "build_incomplete")


def test_a_problem_makes_the_overall_status_not_ok() -> None:
    values = lines(healthy(jobs_failed=3))
    assert values["status"] == "not ok"
    assert values["jobs_failed"] == "3"
    assert values["problems"] == "jobs_failed"


def test_when_the_database_is_down_the_database_fields_are_unknown() -> None:
    down = healthy(database_ok=False, migrations_unapplied=None, worker_minutes_ago=None, jobs_queued=None,
                   jobs_failed=None, unreadable=frozenset())
    values = lines(down)
    assert values["database"] == "not ok"
    assert values["migrations_unapplied"] == values["jobs_queued"] == values["jobs_failed"] == "unknown"
    assert values["worker_last_seen"] == "unknown"
    assert values["data_free_gb"] == "900"  # the disk does not need the database
    assert values["problems"] == "database_down"
    assert values["status"] == "not ok"


def test_the_database_down_wins_over_stale_values() -> None:
    # Even if a caller passed numbers along, nothing from a down database is reported.
    values = lines(healthy(database_ok=False, migrations_unapplied=5, jobs_failed=9, jobs_queued=9,
                           worker_minutes_ago=3))
    assert values["migrations_unapplied"] == values["jobs_failed"] == values["worker_last_seen"] == "unknown"


@pytest.mark.parametrize(("raw", "expected"), [
    ("v1.2.3", "v1.2.3"), ("v10.20.30", "v10.20.30"), ("v0.0.0", "v0.0.0"),
    ("1.2.3", "unknown"), ("v1.2", "unknown"), ("v1.2.3.4", "unknown"), ("v1.2.3-rc1", "unknown"),
    ("v1.2.3\n", "unknown"), (" v1.2.3", "unknown"), ("V1.2.3", "unknown"), ("", "unknown"),
    ("v\u0661.2.3", "unknown"),  # an Arabic-Indic digit one
    ("v1.2.3\nsecret", "unknown"), ("unknown", "unknown"), (None, "unknown"), (5, "unknown"),
])
def test_safe_release(raw: object, expected: str) -> None:
    assert safe_release(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), [
    ("0.1.2", "0.1.2"), ("1.0.0rc1", "1.0.0rc1"), ("1!2.0+local.1", "1!2.0+local.1"),
    ("", "unknown"), ("v1", "unknown"), ("1 2", "unknown"), ("1.0\n", "unknown"), ("\u0661.0", "unknown"),
    ("1." + "0" * 40, "unknown"), (None, "unknown"), ("owner@example.invalid", "unknown"),
])
def test_safe_version(raw: object, expected: str) -> None:
    assert safe_version(raw) == expected


def test_the_report_re_checks_what_it_is_given() -> None:
    hostile = healthy(version="owner@example.invalid", release="/srv/training/data/secret.fit",
                      migrations_unapplied=True, jobs_queued=-4, jobs_failed=-1)  # type: ignore[arg-type]
    values = lines(hostile)
    assert values["version"] == "unknown"
    assert values["release"] == "unknown"
    assert values["migrations_unapplied"] == "unknown"  # a bool is not a count
    assert values["jobs_queued"] == "0"  # never a negative number
    assert_shapes(values)


def test_the_time_is_in_utc_whatever_zone_it_came_in() -> None:
    zone = timezone(timedelta(hours=5))
    assert lines(healthy(now=datetime(2026, 12, 5, 4, 50, tzinfo=zone)))["time_utc"] == "2026-12-04 23:50"


def test_the_page_rows_follow_the_report() -> None:
    rows = {row.label: row for row in page_rows(healthy(jobs_failed=2, worker_minutes_ago=None), UTC)}
    assert rows["Jobs failed"].value == "2"
    assert rows["Jobs failed"].good is False
    assert rows["Worker last seen"].value == "never"
    assert rows["Worker last seen"].good is False
    assert rows["Database"].good is True
    assert "Version" not in rows  # the report has it; the release says more
    assert "Backups kept" not in rows  # only when it is a problem
    assert rows["Tunnel (web address)"].value == "running"
    assert rows["Tunnel (web address)"].good is True
    assert rows["Weights from Withings"].value == "12 min ago (ok)"
    assert len(rows) == 16  # the first 10, two of the backups and of the Garmin sync, Withings, Progress
    assert "Key for Withings and Health" not in rows  # only when it is missing
    keyless = {row.label: row for row in page_rows(healthy(encryption_key=False), UTC)}
    found = keyless["Key for Withings and Health"]
    assert (found.value, found.word) == ("missing", "check")
    assert rows["Answers of the page Progress"].word == "ok"
    late = {row.label: row for row in page_rows(healthy(progress=ProgressReading(30, failing=True)), UTC)}
    found = late["Answers of the page Progress"]
    assert (found.value, found.word) == ("due for 30 h", "check")


def test_the_page_says_his_own_time_and_no_ok_for_what_nobody_could_read() -> None:
    """Report B, B17: the time was in UTC, and "Tunnel unknown" was "ok"."""
    rows = {row.label: row for row in page_rows(healthy(tunnel=Tunnel.UNKNOWN), ZoneInfo("Europe/Budapest"))}
    assert rows["Time now"].value == "Sat 5 Dec 2026, 00:50"
    tunnel = rows["Tunnel (web address)"]
    assert (tunnel.value, tunnel.good, tunnel.word) == ("unknown", True, "")
    assert (rows["Database"].word, rows["Jobs failed"].word) == ("ok", "ok")


@pytest.mark.parametrize(("reading", "word"), [
    (WithingsReading(0), "off"), (WithingsReading(1), "never"), (None, "unknown"),
    (WithingsReading(1, 90, "token_rejected", True), "90 min ago (token_rejected)"),
    (WithingsReading(1, 5, "71.4 kg"), "5 min ago (unknown)"), ("71.4", "unknown"),
])
def test_the_withings_line_holds_an_age_and_a_code_only(reading: Any, word: str) -> None:
    values = lines(healthy(withings=reading))
    assert values["withings"] == word
    assert_shapes(values)


def test_of_the_encryption_key_only_whether_it_is_there() -> None:
    assert lines(healthy(encryption_key="KEYMARKER"))["encryption_key"] == "missing"
    assert "KEYMARKER" not in build_report(healthy(encryption_key="KEYMARKER"))


def test_a_tunnel_that_is_not_running_is_marked_on_the_page_and_in_the_report() -> None:
    stopped = healthy(tunnel=Tunnel.NOT_RUNNING)
    rows = {row.label: row for row in page_rows(stopped, UTC)}
    assert rows["Tunnel (web address)"].value == "not running"
    assert rows["Tunnel (web address)"].good is False
    values = lines(stopped)
    assert values["tunnel"] == "not running"
    assert values["problems"] == "tunnel_not_running"
    assert values["status"] == "not ok"
    # "Not set up" is shown as it is and marked fine.
    not_set_up = {row.label: row for row in page_rows(healthy(tunnel=Tunnel.NOT_SET_UP), UTC)}
    assert not_set_up["Tunnel (web address)"].value == "not set up"
    assert not_set_up["Tunnel (web address)"].good is True


@pytest.mark.parametrize(("raw", "expected"), [
    (Tunnel.RUNNING, "running"), ("running", "running"), ("not running", "not running"),
    ("not set up", "not set up"), ("unknown", "unknown"),
    ("Running", "unknown"), ("running\n", "unknown"), (" running", "unknown"), ("active", "unknown"),
    ("/etc/training/tunnel-token", "unknown"), ("owner@example.invalid", "unknown"), ("", "unknown"),
    (None, "unknown"), (1, "unknown"), (True, "unknown"),
])
def test_safe_tunnel(raw: object, expected: str) -> None:
    assert safe_tunnel(raw) == expected


def test_the_report_re_checks_the_tunnel_too() -> None:
    values = lines(healthy(tunnel="MARKER /etc/training/tunnel-token"))  # type: ignore[arg-type]
    assert values["tunnel"] == "unknown"
    assert_shapes(values)


def test_every_row_is_fine_for_a_healthy_status() -> None:
    assert all(row.good for row in page_rows(healthy(), UTC))


# --- the release file ---------------------------------------------------------------------------------

@pytest.mark.parametrize(("content", "expected"), [
    (b"v1.2.3\n", "v1.2.3"),
    (b"v1.2.3", "v1.2.3"),
    (b"unknown\n", "unknown"),
    (b"", "unknown"),
    (b"\n", "unknown"),
    (b"v1.2.3\n\n", "unknown"),
    (b"v1.2.3\nv1.2.4\n", "unknown"),
    (b"v1.2.3\r\n", "unknown"),
    (b" v1.2.3\n", "unknown"),
    (b"v1.2.3 \n", "unknown"),
    (b"v1.2\n", "unknown"),
    (b"v1.2.3-4-gabcdef\n", "unknown"),
    (b"v1.2.3\x00", "unknown"),
    ("v\u0661.2.3\n".encode(), "unknown"),
    (b"\xff\xfe", "unknown"),
    (b"MARKER-secret-text\n", "unknown"),
    (b"v" + b"1" * RELEASE_FILE_MAX_BYTES + b".2.3", "unknown"),
])
def test_read_release(tmp_path: Path, content: bytes, expected: str) -> None:
    release = tmp_path / "release"
    release.write_bytes(content)
    assert read_release(release) == expected


def test_a_missing_release_file_is_unknown(tmp_path: Path) -> None:
    assert read_release(tmp_path / "nope") == "unknown"


def test_a_folder_instead_of_the_release_file_is_unknown(tmp_path: Path) -> None:
    assert read_release(tmp_path) == "unknown"


def test_a_huge_release_file_is_not_read_whole(tmp_path: Path) -> None:
    release = tmp_path / "release"
    release.write_bytes(b"v1.2.3\n" + b"x" * 10_000_000)
    assert read_release(release) == "unknown"
