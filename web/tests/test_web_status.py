"""The status page, collect_status() and the status-report command."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from importlib import metadata
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from api_helpers import SCRIPT, STYLE, plant_build
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import Client
from pytest_django.fixtures import Settings
from status_helpers import plant_state

from trailden_web import status as status_module
from trailden_web.core.models import WORKER_HEARTBEAT, WorkerHeartbeat
from trailden_web.report import Check, Problem, Tunnel, problems
from trailden_web.status import collect_status, package_version, read_tunnel, tunnel_from_properties
from trailden_web.status import read_build as real_read_build  # conftest replaces it for every test

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


@pytest.fixture
def folders(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A data folder and a release file of our own for the test, and a disk that is never full."""
    (tmp_path / "data").mkdir()
    settings.TRAILDEN_DATA_DIR = tmp_path / "data"
    settings.TRAILDEN_RELEASE_FILE = tmp_path / "release"
    monkeypatch.setattr(status_module, "_free_gb", lambda folder: 500)
    plant_state(tmp_path, settings)
    return tmp_path


def insert_job(status: str, *, task_name: str = "trailden.heartbeat", lock: str | None = None) -> None:
    # The Procrastinate models are read-only on purpose, so the test inserts with SQL.
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO procrastinate_jobs (queue_name, task_name, lock, args, status, abort_requested) "
            "VALUES ('default', %s, %s, '{}', %s::procrastinate_job_status, false)",
            [task_name, lock, status])


# --- the page -----------------------------------------------------------------------------------------

def test_the_status_page_needs_a_login(client: Client) -> None:
    response = client.get("/status")
    assert response.status_code == 403
    assert response.content == b"Forbidden\n"


@pytest.mark.django_db
def test_the_status_page_renders_with_a_database(client: Client, signed_in: dict[str, str],
                                                 folders: Path) -> None:
    (folders / "release").write_text("v0.4.1\n")
    response = client.get("/status", headers=signed_in)
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    page = response.content.decode()
    assert "<h1>Trailden status</h1>" in page
    assert f"version: {package_version()}\n" in page  # in the report only
    assert "<td>Version</td>" not in page
    assert page.index('<a href="/">Home</a>') < page.index("<h1>")
    here = datetime.now(UTC).astimezone(ZoneInfo("Europe/Budapest"))
    assert f"<td>{here:%a} {here.day} {here:%b %Y}, " in page  # his own time; the report's is UTC
    assert re.search(r"<details>\s*<summary>Report for pasting</summary>", page)  # folded shut
    assert "<td>v0.4.1</td>" in page
    assert "<td>never</td>" in page  # no worker has run
    assert "<script" not in page
    assert "Report for pasting" in page
    assert "<pre>Trailden status report\n" in page
    assert "worker_last_seen: never" in page


@pytest.mark.django_db
def test_the_page_says_so_when_the_worker_has_never_run(client: Client, signed_in: dict[str, str],
                                                        folders: Path) -> None:
    page = client.get("/status", headers=signed_in).content.decode()
    row = re.search(r"<td>Worker last seen</td>\s*<td>(.*?)</td>\s*<td class=\"(\w+)\">", page)
    assert row is not None
    assert row.groups() == ("never", "check")
    assert "problems: worker_never_seen" in page


@pytest.mark.django_db
def test_the_page_shows_a_recent_worker_as_fine(client: Client, signed_in: dict[str, str],
                                                folders: Path) -> None:
    WorkerHeartbeat.objects.create(name=WORKER_HEARTBEAT, seen_at=datetime.now(UTC) - timedelta(seconds=90))
    page = client.get("/status", headers=signed_in).content.decode()
    row = re.search(r"<td>Worker last seen</td>\s*<td>(.*?)</td>\s*<td class=\"(\w+)\">", page)
    assert row is not None
    assert row.groups() == ("1 min ago", "ok")
    assert "Everything looks fine." in page
    assert "problems: none" in page


@pytest.mark.django_db
def test_the_page_counts_waiting_and_failed_jobs(client: Client, signed_in: dict[str, str],
                                                 folders: Path) -> None:
    for status in ("todo", "todo", "failed", "succeeded", "doing"):
        insert_job(status)
    page = client.get("/status", headers=signed_in).content.decode()
    assert "jobs_queued: 2" in page
    assert "jobs_failed: 1" in page
    assert "problems: worker_never_seen, jobs_failed" in page


@pytest.mark.django_db
def test_the_home_page_links_to_the_status_page(client: Client, signed_in: dict[str, str]) -> None:
    page = client.get("/", headers=signed_in).content.decode()
    assert '<a href="/status">Status</a>' in page


@pytest.mark.django_db
def test_only_get_is_allowed_on_the_status_page(client: Client, signed_in: dict[str, str]) -> None:
    assert client.post("/status", headers=signed_in).status_code == 405


# --- collect_status -----------------------------------------------------------------------------------

@pytest.mark.django_db
def test_collect_status_on_a_healthy_system(folders: Path, settings: Settings) -> None:
    (folders / "release").write_text("v1.0.0\n")
    WorkerHeartbeat.objects.create(name=WORKER_HEARTBEAT, seen_at=NOW - timedelta(minutes=2, seconds=59))
    insert_job("todo")
    insert_job("failed")
    insert_job("failed")
    got = collect_status(now=NOW)
    assert got.database_ok is True
    assert got.release == "v1.0.0"
    assert got.version == metadata.version("trailden-web")
    assert got.migrations_unapplied == 0
    assert got.worker_minutes_ago == 2
    assert (got.jobs_queued, got.jobs_failed) == (1, 2)
    assert got.data_free_gb == 500
    assert got.login_configured is True
    assert got.tunnel == Tunnel.UNKNOWN  # the tests have no systemctl (conftest)
    assert got.unreadable == frozenset()


@pytest.mark.django_db
def test_collect_status_counts_migrations_not_applied(folders: Path) -> None:
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM django_migrations WHERE app = 'core' AND name = '0002_worker_heartbeat'")
    assert collect_status(now=NOW).migrations_unapplied == 1


@pytest.mark.django_db
def test_the_worker_age_is_never_negative(folders: Path) -> None:
    WorkerHeartbeat.objects.create(name=WORKER_HEARTBEAT, seen_at=NOW + timedelta(minutes=10))
    assert collect_status(now=NOW).worker_minutes_ago == 0


@pytest.mark.parametrize(("free_bytes", "gb"), [(5_999_999_999, 5), (5_000_000_000, 5), (4_999_999_999, 4),
                                                 (999_999_999, 0)])
def test_free_space_is_whole_gb_rounded_down(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                             free_bytes: int, gb: int) -> None:
    usage = SimpleNamespace(total=0, used=0, free=free_bytes)
    monkeypatch.setattr(status_module.shutil, "disk_usage", lambda folder: usage)
    assert status_module._free_gb(tmp_path) == gb


def test_a_missing_data_folder_is_unreadable_not_a_crash(settings: Settings, tmp_path: Path) -> None:
    settings.TRAILDEN_DATA_DIR = tmp_path / "does-not-exist"
    got = collect_status(now=NOW)
    assert got.data_free_gb is None
    assert Check.DISK in got.unreadable
    assert Problem.DISK_UNREADABLE in problems(got)


@pytest.mark.django_db
def test_a_missing_procrastinate_table_is_unreadable_and_later_probes_still_work(
        folders: Path) -> None:
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE procrastinate_jobs RENAME TO procrastinate_jobs_away")
    try:
        got = collect_status(now=NOW)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE procrastinate_jobs_away RENAME TO procrastinate_jobs")
    assert Check.JOBS in got.unreadable
    assert got.jobs_queued is None
    assert got.database_ok is True
    assert got.data_free_gb is not None  # the probes after the failed one still ran


def test_collect_status_survives_a_database_that_is_down(monkeypatch: pytest.MonkeyPatch,
                                                         folders: Path) -> None:
    class Broken:
        def cursor(self) -> None:
            raise OperationalError("MARKER secret details from the database")

    monkeypatch.setattr(status_module, "connection", Broken())
    got = collect_status(now=NOW)
    assert got.database_ok is False
    assert got.migrations_unapplied is None
    assert got.worker_minutes_ago is None
    assert (got.jobs_queued, got.jobs_failed) == (None, None)
    assert got.data_free_gb is not None  # the disk does not need the database
    assert problems(got) == (Problem.DATABASE_DOWN,)


@pytest.mark.django_db
def test_a_probe_that_raises_anything_is_noted_by_name_only(monkeypatch: pytest.MonkeyPatch, folders: Path,
                                                            caplog: pytest.LogCaptureFixture) -> None:
    def boom() -> int:
        raise ValueError("MARKER-probe-error-text")

    monkeypatch.setattr(status_module, "_unapplied_migrations", boom)
    got = collect_status(now=NOW)
    assert Check.MIGRATIONS in got.unreadable
    logged = "\n".join(f"{r.getMessage()} {r.exc_text} {r.args}" for r in caplog.records)
    assert "migrations" in logged
    assert "ValueError" in logged
    assert "MARKER-probe-error-text" not in logged


def test_the_build_reading_says_whole_only_for_a_whole_build(monkeypatch: pytest.MonkeyPatch,
                                                              settings: Settings, tmp_path: Path) -> None:
    """The reading behind "build_incomplete" (review of 7.0, S1): the system check's own, as a yes/no."""
    monkeypatch.setattr(status_module, "read_build", real_read_build)
    builds = {
        "whole": plant_build(tmp_path / "whole"),
        "a file missing": plant_build(tmp_path / "broken", files=(SCRIPT, STYLE)),
        "no shell": plant_build(tmp_path / "no-shell", shell=None),
        "no build": tmp_path / "none",
    }
    found = {}
    for name, root in builds.items():
        settings.TRAILDEN_FRONTEND_ROOT = root
        found[name] = status_module.read_build()
    assert found == {"whole": True, "a file missing": False, "no shell": False, "no build": False}


def test_a_build_that_cant_be_read_counts_as_incomplete_and_logs_the_class_only(
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    def boom(root: Path) -> list[str]:
        raise PermissionError("MARKER-build-folder")

    monkeypatch.setattr(status_module, "read_build", real_read_build)
    monkeypatch.setattr(status_module.serving, "frontend_problems", boom)
    assert status_module.read_build() is False
    logged = "\n".join(f"{r.getMessage()} {r.args}" for r in caplog.records)
    assert "could not read the built pages (PermissionError)" in logged
    assert "MARKER" not in logged


@pytest.mark.django_db
def test_a_broken_build_is_a_problem_of_the_page_and_the_report(
        monkeypatch: pytest.MonkeyPatch, settings: Settings, folders: Path, client: Client,
        signed_in: dict[str, str]) -> None:
    monkeypatch.setattr(status_module, "read_build", real_read_build)
    WorkerHeartbeat.objects.create(name=WORKER_HEARTBEAT, seen_at=datetime.now(UTC))
    settings.TRAILDEN_FRONTEND_ROOT = plant_build(folders / "frontend")
    assert problems(collect_status()) == ()
    settings.TRAILDEN_FRONTEND_ROOT = plant_build(folders / "broken", files=(SCRIPT, STYLE))
    assert problems(collect_status()) == (Problem.BUILD_INCOMPLETE,)
    page = client.get("/status", headers=signed_in).content.decode()
    assert "problems: build_incomplete" in page
    assert "Everything looks fine." not in page


def test_package_version_is_the_installed_version() -> None:
    assert package_version() == metadata.version("trailden-web")


def test_package_version_is_unknown_when_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> str:
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(status_module.metadata, "version", missing)
    assert package_version() == "unknown"


# --- the command --------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_the_command_prints_the_same_report_as_the_page(folders: Path, client: Client,
                                                        signed_in: dict[str, str]) -> None:
    out = StringIO()
    call_command("status_report", stdout=out)
    printed = out.getvalue()
    page = client.get("/status", headers=signed_in).content.decode()
    assert printed.startswith("Trailden status report\nstatus: ")
    # Same lines, apart from the time (the minute can have changed between the two calls).
    drop_time = re.compile(r"^time_utc: .*\n", re.MULTILINE)
    assert drop_time.sub("", printed) in drop_time.sub("", page)


def test_the_command_exists_under_its_hyphenated_name() -> None:
    from django.core.management import get_commands

    from trailden_web.manage import ALIASES

    assert ALIASES == {"status-report": "status_report"}
    assert "status_report" in get_commands()


def run_console_script(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    # The real web app in a fresh process: never with the real systemctl (helpers' rule, 7 Dec), so the
    # tunnel reads "unknown" there as in every other test.
    code = ("import os, django; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'trailden_web.settings'); "
            "django.setup(); import trailden_web.status as status; "
            "status.SYSTEMCTL = '/nonexistent/systemctl'; "
            f"from trailden_web.manage import main; main(['trailden-web', *{list(args)!r}])")
    full = {"PATH": os.environ["PATH"], "TRAILDEN_SECRET_KEY": "k" * 40, **env}
    return subprocess.run([sys.executable, "-I", "-c", code], env=full, capture_output=True, text=True,
                          check=False)


def test_trailden_web_status_report_works_when_the_database_is_down(tmp_path: Path) -> None:
    # The exact invocation of the NAS, with production settings, and nothing to connect to.
    reply = run_console_script("status-report", TRAILDEN_DB_HOST=str(tmp_path / "no-socket-here"),
                               TRAILDEN_DATA_DIR=str(tmp_path), TRAILDEN_RELEASE_FILE=str(tmp_path / "r"),
                               TRAILDEN_STATE_DIR=str(tmp_path / "state"))
    assert reply.returncode == 0, reply.stderr
    out = reply.stdout
    assert out.startswith("Trailden status report\n")
    assert "database: not ok\n" in out
    assert "migrations_unapplied: unknown\n" in out
    # No systemctl in this process (run_console_script), so the tunnel reads "unknown".
    assert "tunnel: unknown\n" in out
    # No backup has ever run in this made-up setup, and the report says so.
    assert ("problems: database_down, login_not_configured, backup_never_ran, encryption_key_missing\n"
            in out)
    assert "last_backup: never\n" in out
    assert "backups_kept: 0\n" in out
    assert "status: not ok\n" in out
    assert str(tmp_path) not in out + reply.stderr  # no path, whatever the error was


def test_help_works_for_the_hyphenated_name() -> None:
    reply = run_console_script("help", "status-report", TRAILDEN_DB_HOST="/nonexistent")
    assert reply.returncode == 0, reply.stderr
    assert "Print the status report" in reply.stdout


# --- the tunnel ---------------------------------------------------------------------------------------

@pytest.mark.parametrize(("text", "expected"), [
    ("LoadState=loaded\nActiveState=active\n", Tunnel.RUNNING),
    ("ActiveState=active\nLoadState=loaded\n", Tunnel.RUNNING),  # the order is systemd's, not ours
    ("LoadState=loaded\nActiveState=inactive\n", Tunnel.NOT_RUNNING),
    ("LoadState=loaded\nActiveState=failed\n", Tunnel.NOT_RUNNING),
    ("LoadState=loaded\nActiveState=activating\n", Tunnel.NOT_RUNNING),  # restarting after a failure
    ("LoadState=loaded\nActiveState=deactivating\n", Tunnel.NOT_RUNNING),
    # Checked on a real machine: a unit that isn't there is ActiveState=inactive, which says nothing.
    ("LoadState=not-found\nActiveState=inactive\n", Tunnel.NOT_SET_UP),
    ("LoadState=masked\nActiveState=inactive\n", Tunnel.UNKNOWN),
    ("LoadState=error\nActiveState=failed\n", Tunnel.UNKNOWN),
    ("LoadState=loaded\nActiveState=whatever\n", Tunnel.UNKNOWN),
    ("LoadState=loaded\n", Tunnel.UNKNOWN),
    ("ActiveState=active\n", Tunnel.UNKNOWN),  # no LoadState: can't tell
    ("", Tunnel.UNKNOWN),
    ("MARKER-text\n", Tunnel.UNKNOWN),
    # Only an exact line counts: nothing else on the line, nothing before it.
    ("LoadState=loaded MARKER\nActiveState=active\n", Tunnel.UNKNOWN),
    (" LoadState=loaded\nActiveState=active\n", Tunnel.UNKNOWN),
    ("LoadState=loaded\nActiveState=Active\n", Tunnel.UNKNOWN),
    ("LoadState=loaded\nActiveState=active MARKER\n", Tunnel.UNKNOWN),
    # The first line of a name wins, so a second (odd) one can't turn "not running" into "running".
    ("LoadState=loaded\nActiveState=failed\nActiveState=active\n", Tunnel.NOT_RUNNING),
    ("LoadState=not-found\nLoadState=loaded\nActiveState=active\n", Tunnel.NOT_SET_UP),
])
def test_tunnel_from_properties(text: str, expected: Tunnel) -> None:
    assert tunnel_from_properties(text) == expected


def fake_systemctl(tmp_path: Path, body: str) -> str:
    script = tmp_path / "systemctl"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    return str(script)


def test_read_tunnel_asks_systemd_with_fixed_arguments_and_a_clean_environment(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TRAILDEN_SECRET_KEY", "MARKER-secret-from-the-environment")
    record = tmp_path / "record"
    monkeypatch.setattr(status_module, "SYSTEMCTL", fake_systemctl(
        tmp_path, f'echo "$@" > {record}; env >> {record}; echo LoadState=loaded; echo ActiveState=active'))
    assert read_tunnel() == Tunnel.RUNNING
    text = record.read_text()
    assert text.splitlines()[0] == "show -p LoadState -p ActiveState trailden-tunnel.service"
    assert "MARKER-secret-from-the-environment" not in text  # nothing of the app's settings goes along


@pytest.mark.parametrize(("body", "expected"), [
    ("echo LoadState=loaded; echo ActiveState=inactive", Tunnel.NOT_RUNNING),
    ("echo LoadState=not-found; echo ActiveState=inactive", Tunnel.NOT_SET_UP),
    ("echo LoadState=loaded; echo ActiveState=active; exit 1", Tunnel.UNKNOWN),  # an error is not an answer
    ("echo MARKER-error-text >&2; exit 1", Tunnel.UNKNOWN),
    ("exit 0", Tunnel.UNKNOWN),
    ("printf '\\377\\376 LoadState=loaded'", Tunnel.UNKNOWN),  # bytes that are not text
])
def test_read_tunnel_turns_every_answer_into_a_fixed_word(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str, expected: Tunnel) -> None:
    monkeypatch.setattr(status_module, "SYSTEMCTL", fake_systemctl(tmp_path, body))
    assert read_tunnel() == expected


def test_read_tunnel_gives_up_after_the_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(status_module, "SYSTEMCTL", fake_systemctl(tmp_path, "sleep 30"))
    monkeypatch.setattr(status_module, "SYSTEMCTL_TIMEOUT_SECONDS", 0.3)
    assert read_tunnel() == Tunnel.UNKNOWN


def test_read_tunnel_is_unknown_without_systemctl() -> None:
    assert status_module.SYSTEMCTL == "/nonexistent/systemctl"  # the conftest default
    assert read_tunnel() == Tunnel.UNKNOWN


def test_the_real_systemctl_path_is_the_one_ubuntu_has() -> None:
    # The conftest swaps the value for every test, so read what the module itself says.
    source = Path(status_module.__file__).read_text()
    assert re.search(r'^SYSTEMCTL = "/usr/bin/systemctl"$', source, re.MULTILINE)
    assert re.search(r'^TUNNEL_UNIT = "trailden-tunnel.service"$', source, re.MULTILINE)


@pytest.mark.django_db
def test_the_page_and_the_report_show_the_tunnel(client: Client, signed_in: dict[str, str], folders: Path,
                                                monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(status_module, "SYSTEMCTL", fake_systemctl(
        tmp_path, "echo LoadState=loaded; echo ActiveState=failed"))
    page = client.get("/status", headers=signed_in).content.decode()
    assert "Tunnel (web address)" in page
    assert "<td>not running</td>" in page
    assert "tunnel: not running\n" in page
    assert "tunnel_not_running" in page
