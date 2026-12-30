"""The status page and the status report never show a name, an email, a file name, a path or raw text.

Values that must never appear are planted everywhere the status code looks: the athletes, the login
settings, the jobs (arguments, names, locks), the data folder, the release file, the secret key and a
database error. Then the page and the command are read, and nothing planted may show up. The report's
lines are also held to the fixed keys and a pattern per value.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path

import pytest
from access_helpers import OWNER
from api_helpers import SHELL_HTML, plant_build
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import Client
from pytest_django.fixtures import Settings
from status_helpers import assert_shapes, parse_report, plant_state

from trailden_web import status as status_module
from trailden_web.core.models import Athlete
from trailden_web.status import read_build as real_read_build  # conftest replaces it for every test
from trailden_web.training.models import GarminSync, GarminSyncItem

MARKERS = (
    "leak-marker-athlete@example.invalid",
    "leak-marker-allowed@example.invalid",
    "MARKER-queue",
    "MARKER-task",
    "MARKER-lock",
    "MARKER-args",
    "MARKER-file",
    "MARKER-folder",
    "MARKER-release",
    "MARKER-db-error",
    "MARKER-systemctl",
    "MARKER-update-text",
    "MARKER-backup-file",
    "MARKER-garmin-title",
    "88887777666",
)


def fake_systemctl(folder: Path, body: str) -> str:
    script = folder / "systemctl"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    return str(script)


@pytest.fixture
def planted(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Plant the markers. Returns every value that must not show up (the markers and a few more)."""
    # A systemctl that says the tunnel runs, and a lot more besides: the extra text must not get through.
    monkeypatch.setattr(status_module, "SYSTEMCTL", fake_systemctl(
        tmp_path, "echo Description=MARKER-systemctl; echo LoadState=loaded; echo ActiveState=active; "
                  "echo MARKER-systemctl >&2"))
    data = tmp_path / "MARKER-folder"
    data.mkdir()
    (data / "MARKER-file.fit").write_bytes(b"MARKER-file")
    (tmp_path / "release").write_text("MARKER-release\n")
    settings.TRAILDEN_DATA_DIR = data
    settings.TRAILDEN_RELEASE_FILE = tmp_path / "release"
    settings.TRAILDEN_ALLOWED_EMAILS = (OWNER, "leak-marker-allowed@example.invalid")
    state = plant_state(tmp_path, settings)
    # The files ops/ leaves are read strictly: text that isn't exactly their shape reads as "unknown" and goes
    # no further.
    for name in ("update-available", "update-check", "update-result"):
        (state / name).write_text("MARKER-update-text\n/etc/training/secrets.env\n")
    for name in ("MARKER-backup-file.dump", "MARKER-backup-file", "trailden-MARKER-backup-file.dump"):
        (settings.TRAILDEN_BACKUP_DIR / name).write_bytes(b"MARKER-backup-file")
    athlete = Athlete.objects.create(email="leak-marker-athlete@example.invalid")
    # The Garmin sync fails for two days, and a workout with a title and an id didn't come.
    GarminSync.objects.create(athlete=athlete, enabled=True, result="key_rejected", counts={"MARKER-args": 1},
                              last_run_at=datetime.now(UTC),
                              failing_since=datetime.now(UTC) - timedelta(days=2))
    GarminSyncItem.objects.create(athlete=athlete, source_id="88887777666", name="MARKER-garmin-title",
                                  status="given_up", code="not_found", start_time=datetime.now(UTC))
    with connection.cursor() as cursor:
        for status in ("failed", "todo"):
            cursor.execute(
                "INSERT INTO procrastinate_jobs (queue_name, task_name, lock, args, status, "
                "abort_requested) VALUES ('MARKER-queue', 'MARKER-task', %s, "
                "'{\"note\": \"MARKER-args\"}', %s::procrastinate_job_status, false)",
                [f"MARKER-lock-{status}", status])
    return [*MARKERS, OWNER, str(tmp_path), settings.SECRET_KEY, settings.TRAILDEN_ENCRYPTION_KEY,
            settings.TRAILDEN_ACCESS_AUD]


def assert_clean(text: str, planted: list[str]) -> None:
    for value in planted:
        assert value not in text, value


@pytest.mark.django_db
def test_the_page_and_the_command_show_none_of_it(client: Client, signed_in: dict[str, str],
                                                  planted: list[str]) -> None:
    page = client.get("/status", headers=signed_in).content.decode()
    assert_clean(page, planted)
    out = StringIO()
    call_command("status_report", stdout=out)
    assert_clean(out.getvalue(), planted)

    values = parse_report(out.getvalue())
    assert_shapes(values)
    assert values["release"] == "unknown"  # the planted text is not a release tag
    assert (values["jobs_queued"], values["jobs_failed"]) == ("1", "1")  # counted, never shown
    assert values["tunnel"] == "running"
    assert (values["update_available"], values["last_update"], values["last_check_age"]) == (
        "unknown", "unknown", "unknown")  # hostile text in the files read as "unknown", never as itself
    assert values["garmin_sync"] == "0 min ago (key_rejected)"
    assert values["garmin_last_run"].endswith("given_up 1")
    assert "garmin_sync_failing" in values["problems"]
    # The one real name is counted; the others are not, and none is shown.
    assert values["backups_kept"] == "1"
    # The report inside the page is the same text.
    pre = re.search(r"<pre>(.*?)</pre>", page, re.DOTALL)
    assert pre is not None
    assert_shapes(parse_report(pre.group(1)))


@pytest.mark.django_db
def test_a_database_error_reaches_neither_the_report_nor_the_log(
        monkeypatch: pytest.MonkeyPatch, planted: list[str], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    class Broken:
        def cursor(self) -> None:
            raise OperationalError("MARKER-db-error: password authentication failed for user x")

    monkeypatch.setattr(status_module, "connection", Broken())
    out = StringIO()
    call_command("status_report", stdout=out)
    logged = "\n".join(f"{r.getMessage()} {r.exc_text} {r.args} {r.exc_info}" for r in caplog.records)
    assert_clean(out.getvalue(), planted)
    assert_clean(logged, [*planted, "password authentication"])
    assert "database did not answer" in logged  # the failure was logged, as a class name only
    values = parse_report(out.getvalue())
    assert_shapes(values)
    assert values["problems"] == "database_down"


@pytest.mark.django_db
def test_a_probe_error_text_reaches_neither_the_report_nor_the_log(
        monkeypatch: pytest.MonkeyPatch, planted: list[str], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    def boom() -> tuple[int, int]:
        raise RuntimeError("MARKER-db-error in " + str(planted))

    monkeypatch.setattr(status_module, "_job_counts", boom)
    out = StringIO()
    call_command("status_report", stdout=out)
    logged = "\n".join(f"{r.getMessage()} {r.exc_text} {r.args}" for r in caplog.records)
    assert_clean(out.getvalue(), planted)
    assert_clean(logged, planted)
    values = parse_report(out.getvalue())
    assert_shapes(values)
    assert (values["jobs_queued"], values["jobs_failed"]) == ("unknown", "unknown")


@pytest.mark.django_db
@pytest.mark.parametrize("body", [
    "echo MARKER-systemctl >&2; echo 'Failed to connect to bus: MARKER-systemctl'; exit 1",
    "echo LoadState=loaded; echo ActiveState=MARKER-systemctl",
    "sleep 30",
])
def test_a_tunnel_reading_that_fails_leaves_no_text_in_the_report_or_the_log(
        monkeypatch: pytest.MonkeyPatch, planted: list[str], tmp_path: Path, body: str,
        caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(status_module, "SYSTEMCTL", fake_systemctl(tmp_path, body))
    monkeypatch.setattr(status_module, "SYSTEMCTL_TIMEOUT_SECONDS", 0.3)
    out = StringIO()
    call_command("status_report", stdout=out)
    logged = "\n".join(f"{r.getMessage()} {r.exc_text} {r.args}" for r in caplog.records)
    assert_clean(out.getvalue(), planted)
    assert_clean(logged, planted)
    values = parse_report(out.getvalue())
    assert_shapes(values)
    assert values["tunnel"] == "unknown"
    assert "tunnel_not_running" not in values["problems"]


@pytest.mark.django_db
def test_a_broken_build_is_said_by_its_code_never_by_its_file_names(
        monkeypatch: pytest.MonkeyPatch, planted: list[str], tmp_path: Path, settings: Settings,
        client: Client, signed_in: dict[str, str], caplog: pytest.LogCaptureFixture) -> None:
    """The system check names the missing file; the page, the report and the log say ``build_incomplete``."""
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(status_module, "read_build", real_read_build)
    missing = '<script src="/assets/MARKER-build-file-Ab3_Cd9z.js"></script></head>'
    settings.TRAILDEN_FRONTEND_ROOT = plant_build(tmp_path / "MARKER-build-folder",
                                                  shell=SHELL_HTML.replace("</head>", missing))
    page = client.get("/status", headers=signed_in).content.decode()
    out = StringIO()
    call_command("status_report", stdout=out)
    logged = "\n".join(f"{r.getMessage()} {r.exc_text} {r.args}" for r in caplog.records)
    for text in (page, out.getvalue(), logged):
        assert_clean(text, [*planted, "MARKER-build"])
    values = parse_report(out.getvalue())
    assert_shapes(values)
    assert "build_incomplete" in values["problems"].split(", ")
