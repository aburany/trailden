"""The weights' fetch in a real worker process, stopped as systemd stops it, with the settings the NAS has."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.db import connection
from fake_withings import CLIENT_ID, CLIENT_SECRET, FakeWithings, running

from trailden_connectors.withings import WithingsClient
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.envconf import THROWAWAY_ENCRYPTION_KEY
from trailden_web.training import withings_state
from trailden_web.training.models import ScaleWeight, WithingsLink

# The NAS' own command. Only Withings' host is swapped for the made-up server.
WORKER = """
import ssl, sys, django
django.setup()
import trailden_web.status
trailden_web.status.SYSTEMCTL = "/nonexistent/systemctl"
from django.core.management import call_command
from trailden_connectors.form import post_form
from trailden_connectors.withings import BASE_URL
from trailden_web.training import withings_state
base, trusted = sys.argv[1], ssl.create_default_context(cafile=sys.argv[2])
real = withings_state.make_client
withings_state.make_client = lambda: real(lambda url, *args, **kwargs: post_form(
    base + url.removeprefix(BASE_URL), *args, context=trusted, **kwargs))
call_command("procrastinate", "worker")
"""


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeWithings]:
    monkeypatch.setenv(withings_state.CLIENT_ID, CLIENT_ID)
    monkeypatch.setenv(withings_state.CLIENT_SECRET, CLIENT_SECRET)
    with running(tmp_path) as fake:
        fake.now = datetime.now(UTC)
        monkeypatch.setattr(withings_state, "make_client", lambda: WithingsClient(
            CLIENT_ID, CLIENT_SECRET, transport=fake.transport))
        yield fake


@pytest.mark.django_db(transaction=True)
def test_a_worker_that_is_stopped_ends_the_fetch_after_the_answer_it_waits_for(
        server: FakeWithings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "state"
    folder.mkdir(mode=0o700)
    monkeypatch.setattr(settings, "TRAILDEN_STATE_DIR", folder)
    monkeypatch.setattr(settings, "TRAILDEN_ENCRYPTION_KEY", THROWAWAY_ENCRYPTION_KEY)  # as the worker's
    athlete = Athlete.objects.create(email="stop@example.invalid")
    for number in range(1, 41):
        server.weigh(number, server.now - timedelta(days=number), 70.0)
    server.page_size, server.list_takes = 1, 0.8  # 40 answers: more than half a minute
    state = withings_state.begin(athlete, clock.now()).partition("state=")[2]
    assert withings_state.finish(athlete, {"state": state, "code": server.new_code()},
                                 clock.now()) is withings_state.Ending.CONNECTED
    found = connection.settings_dict
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "trailden_web.settings_dev",
           "TRAILDEN_DB_HOST": str(found["HOST"]), "TRAILDEN_DB_NAME": str(found["NAME"]),
           "TRAILDEN_DB_USER": str(found["USER"]), "TRAILDEN_DATA_DIR": str(settings.TRAILDEN_DATA_DIR),
           "TRAILDEN_STATE_DIR": str(folder)}
    log = tmp_path / "worker.log"
    with log.open("wb") as handle:
        worker = subprocess.Popen([sys.executable, "-c", WORKER, server.base, str(tmp_path / "cert.pem")],
                                  env=env, stdout=handle, stderr=handle)
    try:
        end = time.monotonic() + 30
        while server.count("list") < 2:
            assert time.monotonic() < end, log.read_text()
            assert worker.poll() is None, log.read_text()
            time.sleep(0.05)
        worker.send_signal(signal.SIGTERM)
        began = time.monotonic()
        worker.wait(30)
        took = time.monotonic() - began
        link = WithingsLink.objects.of(athlete).get()
        assert link.result == "stopped"
        assert (link.started_at, link.failing_since, link.hold_until) == (None, None, None)
        assert 4 < took < 12, took  # five seconds until it is told, and the answer it waits for
        assert 0 < ScaleWeight.objects.of(athlete).count() < 40  # what it had is stored
        assert link.next_at is not None
        assert link.next_at - clock.now() < timedelta(minutes=10)
    finally:
        if worker.poll() is None:
            worker.kill()
        worker.wait()
        with connection.cursor() as cursor:
            for table in ("periodic_defers", "jobs", "workers"):
                cursor.execute(f"DELETE FROM procrastinate_{table}")  # noqa: S608 (fixed names)
