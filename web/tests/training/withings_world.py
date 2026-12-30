"""What the Withings tests share: the made-up server, and one place that moves both clocks."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fake_withings import CLIENT_ID, CLIENT_SECRET, FakeWithings, running
from pytest_django.fixtures import Settings

from trailden_connectors.withings import Night, WithingsClient
from trailden_engine.sleep import Measured
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.training import sealing, withings_state, withings_sync
from trailden_web.training.models import MatNight, ScaleWeight, WithingsLink

START = datetime.fromisoformat("2026-12-20T08:00:00+00:00")


def seal(athlete: Athlete, number: int, at: datetime, kilograms: str) -> ScaleWeight:
    """A weight of the scale, stored as a fetch stores it."""
    with_ = sealing.sealer()
    assert with_ is not None
    return ScaleWeight.objects.create(
        athlete=athlete, source_id=number, measured_at=at,
        sealed=sealing.seal_weight(with_, athlete.pk, number, Decimal(kilograms)))


def seal_many(athlete: Athlete, last: datetime, count: int) -> None:
    """One a day before ``last``, numbered from 1; 70 kg each."""
    with_ = sealing.sealer()
    assert with_ is not None
    ScaleWeight.objects.bulk_create([ScaleWeight(
        athlete=athlete, source_id=number, measured_at=last - timedelta(days=number),
        sealed=sealing.seal_weight(with_, athlete.pk, number, Decimal(70)))
        for number in range(1, count + 1)])


def opened(row: ScaleWeight) -> Decimal:
    with_ = sealing.sealer()
    assert with_ is not None
    return sealing.open_weight(with_, row.athlete_id, row.source_id, bytes(row.sealed))


def stored(athlete: Athlete) -> dict[int, float]:
    """The scale's weights, by Withings' id of each."""
    return {row.source_id: float(opened(row))
            for row in ScaleWeight.objects.of(athlete).order_by("source_id")}


def night(number: int, start: datetime, end: datetime, *, zone: str | None = "Europe/Budapest",
          changed: int = 0, **measured: Any) -> Night:
    """Nine tenths of it asleep, and nothing else measured, unless said otherwise."""
    asleep = int((end - start).total_seconds() * 0.9)
    return Night(number, start.astimezone(UTC), end.astimezone(UTC), zone, changed,
                 Measured(**{"asleep_s": asleep, **measured}))


def seal_nights(athlete: Athlete, *nights: Night, missing_since: datetime | None = None) -> None:
    """Nights of the mat, stored as a fetch stores them."""
    with_ = sealing.sealer()
    assert with_ is not None
    MatNight.objects.bulk_create([MatNight(
        athlete=athlete, source_id=one.number, ended_on=one.end.date(), missing_since=missing_since,
        sealed=sealing.seal_night(with_, athlete.pk, one)) for one in nights])


def nights_of(athlete: Athlete) -> dict[int, Night]:
    """The mat's nights as they are stored, by Withings' id of each."""
    with_ = sealing.sealer()
    assert with_ is not None
    return {row.source_id: sealing.open_night(with_, row.athlete_id, row.source_id, bytes(row.sealed))
            for row in MatNight.objects.of(athlete).order_by("source_id")}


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
