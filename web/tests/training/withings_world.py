"""What the Withings tests share: the made-up server, and one place that moves both clocks."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fake_withings import CLIENT_ID, CLIENT_SECRET, FakeWithings, running
from pytest_django.fixtures import Settings

from trailden_connectors.withings import WithingsClient
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.training import withings_state, withings_sync
from trailden_web.training.models import WithingsLink

START = datetime.fromisoformat("2026-12-20T08:00:00+00:00")


@pytest.fixture(scope="session")
def withings_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FakeWithings]:
    with running(tmp_path_factory.mktemp("withings")) as fake:
        yield fake


class World:
    """The server, the folder of the login files, and the time."""

    def __init__(self, server: FakeWithings, folder: Path) -> None:
        self.server = server
        self.folder = folder
        self.now = START

    def pass_time(self, **how_long: float) -> None:
        self.now += timedelta(**how_long)
        self.server.now = self.now

    def connect(self, athlete: Athlete) -> withings_state.Ending:
        url = withings_state.begin(athlete, self.now)
        state = url.partition("state=")[2]
        return withings_state.finish(athlete, {"state": state, "code": self.server.new_code()}, self.now)

    def fetch(self, athlete: Athlete, stop: Callable[[], bool] = lambda: False) -> str | None:
        return withings_sync.run(athlete.pk, stop)

    def link(self, athlete: Athlete) -> WithingsLink:
        return WithingsLink.objects.of(athlete).get()

    def login_files(self) -> list[Path]:
        return sorted(path for path in self.folder.iterdir() if path.suffix != ".lock")


@pytest.fixture
def world(withings_server: FakeWithings, settings: Settings, tmp_path: Path,
          monkeypatch: pytest.MonkeyPatch) -> World:
    folder = tmp_path / "state"
    folder.mkdir(mode=0o700)
    settings.TRAILDEN_STATE_DIR = folder
    withings_server.reset()
    world = World(withings_server, folder)
    withings_server.now = world.now
    monkeypatch.setattr(clock, "now", lambda: world.now)
    monkeypatch.setenv(withings_state.CLIENT_ID, CLIENT_ID)
    monkeypatch.setenv(withings_state.CLIENT_SECRET, CLIENT_SECRET)
    monkeypatch.setattr(withings_state, "make_client", lambda transport=withings_server.transport:
                        WithingsClient(CLIENT_ID, CLIENT_SECRET, transport=transport,
                                       clock=lambda: world.now.timestamp(), timeout=2.0))
    return world
