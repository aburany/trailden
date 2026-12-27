"""Shared by the progress tests: made-up workouts from arrays, and made-up markers without any workout."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from trailden_engine.model import Activity
from trailden_engine.progress.markers import ActivityMarkers, Marker
from trailden_engine.progress.settings import KIND_FAMILY, RIDE_POWER_HR, RUN_HR, SWIM_PACE
from trailden_engine.testing.arrays import make_activity

FIRST = datetime(2030, 1, 7, 7, 0, tzinfo=UTC)
A_WATCH, B_WATCH = "a" * 16, "b" * 16  # two watches whose files name them
A_METER, B_METER = "c" * 16, "d" * 16  # and two power meters


def on(day: float) -> datetime:
    return FIRST + timedelta(days=day)


def steady_run(seconds: int = 2400, **more: Any) -> Activity:
    """3.0 m/s at 150 beats on the flat; any channel can be another array, one number, or None."""
    given = {"speed": 3.0, "heart_rate": 150.0, "altitude": 100.0, **more}
    filled = {k: np.full(seconds, v) if isinstance(v, float) else v for k, v in given.items()}
    return make_activity(**{"sport": "running", **filled})


def marked(day: float, value: float, *, kind: str = RUN_HR, sensor: str = A_WATCH, effort: float = 0.0,
           hills: float = 0.0, rest: float = 0.0, pool: float = 25.0, stroke: str = "freestyle",
           meter: str = A_METER) -> ActivityMarkers:
    """One workout with one marker whose value is given (ln output per beat, or ln speed for a swim)."""
    if kind == SWIM_PACE:
        marker = Marker(kind, value, math.exp(value), None, 30.0, 1.0, {
            "repeat": 0.0, "rest": rest, "long": 0.0}, group=f"{pool:.2f}|{stroke}")
    else:
        marker = Marker(kind, value, math.exp(value) * 90.0, 150.0, 27.0, 1.2,
                        {"effort": effort, "hills": hills, "late": 0.0})
    return ActivityMarkers(on(day), 60, KIND_FAMILY[kind], sensor, (marker,), {},
                           meter=meter if kind == RIDE_POWER_HR else "")


def history(level: Callable[[float], float], days: Sequence[float], *, scatter: float = 0.02, seed: int = 1,
            kind: str = RUN_HR, sensor: Callable[[float], str] = lambda _d: A_WATCH, **more: Any
            ) -> list[ActivityMarkers]:
    """A workout on each of the days: the level of the day plus scatter."""
    rng = np.random.default_rng(seed)
    middle = {SWIM_PACE: 0.0, RIDE_POWER_HR: 1.04}.get(kind, -3.38)
    return [marked(day, middle + level(day) + float(rng.normal(0, scatter)), kind=kind, sensor=sensor(day),
                   effort=0.0 if kind == SWIM_PACE else float(rng.normal(0, 0.05)), **more) for day in days]
