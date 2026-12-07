"""Shared by the route and chart tests: made-up places, and checks that never print one.

**No position in a failure message.** pytest prints the value of everything named inside a failed
``assert``: both sides of a comparison, and the arguments of a call too (``assert ok(activity)`` prints the
activity, streams and all). So the tests never name a position, an activity, a stored dict or a bounding box
inside an ``assert``. A helper works the answer out as a bool, a count or a distance in metres, **the test
puts it in a local, and the local is asserted**. Seconds (whole numbers on the activity's grid) say which
points a line kept. A route, a line and a segment are safe to name: they print as counts.

Every place is made up: a spot is given in metres east and north of ``ORIGIN``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

import numpy as np
import pytest

from trailden_engine.display.route import DECIMALS, ActivityRoute, RouteLine
from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.geo import EARTH_RADIUS_M
from trailden_engine.model import Activity, BoolArray, FloatArray
from trailden_engine.testing.arrays import make_activity

ORIGIN = (46.0, 7.0)  # made up


def place(east_m: FloatArray, north_m: FloatArray,
          origin: tuple[float, float] = ORIGIN) -> tuple[FloatArray, FloatArray]:
    """Latitudes and longitudes of spots given in metres east and north of ``origin``."""
    lat0, lon0 = origin
    lat: FloatArray = lat0 + np.degrees(np.asarray(north_m, dtype=np.float64) / EARTH_RADIUS_M)
    lon: FloatArray = lon0 + np.degrees(np.asarray(east_m, dtype=np.float64)
                                        / (EARTH_RADIUS_M * math.cos(math.radians(lat0))))
    return lat, lon


def outdoor(east_m: FloatArray, north_m: FloatArray, *, sport: str = "running",
            active: BoolArray | None = None, speed: FloatArray | None = None,
            origin: tuple[float, float] = ORIGIN, **more: FloatArray) -> Activity:
    """An outdoor activity with a position every second (NaN east or north: no position that second). The
    speed is 3 m/s unless given: the load code's cleaning reads it, the route line only the positions."""
    lat, lon = place(east_m, north_m, origin)
    n = int(lat.shape[0])
    return make_activity(sport=sport, active=active, lat=lat, lon=lon,
                         speed=np.full(n, 3.0) if speed is None else speed, **more)


def seconds_of(line: RouteLine | None) -> list[tuple[int, ...]]:
    """Which seconds each segment of a detail line kept."""
    assert line is not None
    out = []
    for segment in line.segments:
        assert segment.seconds is not None
        out.append(segment.seconds)
    return out


def kinds_of(line: RouteLine | None) -> list[str]:
    assert line is not None
    return [segment.kind for segment in line.segments]


def kept_are_recorded(activity: Activity, route: ActivityRoute) -> bool:
    """Every point of the detail line is the recorded position of its second, rounded (a longitude may be a
    whole turn away: the line is continuous past the date line)."""
    assert route.detail is not None
    lat, lon = activity.streams.channels["lat"], activity.streams.channels["lon"]
    for segment in route.detail.segments:
        assert segment.seconds is not None
        at = np.asarray(segment.seconds)
        turns = (np.asarray(segment.lon) - lon[at]) / 360.0
        if not (np.allclose(np.asarray(segment.lat), np.round(lat[at], DECIMALS), rtol=0, atol=1e-9)
                and np.allclose(turns, np.round(turns), rtol=0, atol=1e-8)):
            return False
    return True


def _to_pieces(lat: FloatArray, lon: FloatArray, line_lat: FloatArray, line_lon: FloatArray) -> FloatArray:
    """The distance in metres from each spot to the nearest piece of a line, worked out on a flat sheet
    centred on the spot itself (so not with the route code's own projection)."""
    scale = EARTH_RADIUS_M * np.cos(np.radians(lat))[:, None]
    ax = scale * np.radians(line_lon[None, :-1] - lon[:, None])
    ay = EARTH_RADIUS_M * np.radians(line_lat[None, :-1] - lat[:, None])
    bx = scale * np.radians(line_lon[None, 1:] - lon[:, None])
    by = EARTH_RADIUS_M * np.radians(line_lat[None, 1:] - lat[:, None])
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    with np.errstate(invalid="ignore", divide="ignore"):
        along = np.where(length > 0, np.clip(-(ax * dx + ay * dy) / length, 0.0, 1.0), 0.0)
    nearest: FloatArray = np.hypot(ax + along * dx, ay + along * dy).min(axis=1)
    return nearest


def furthest_from(line: RouteLine | None, lat: FloatArray, lon: FloatArray) -> float:
    """The largest distance in metres from any of the given recorded spots to the drawn line (any segment of
    it). NaN spots are skipped."""
    assert line is not None
    known = np.isfinite(lat) & np.isfinite(lon)
    best = np.full(int(known.sum()), np.inf)
    for segment in line.segments:
        best = np.minimum(best, _to_pieces(lat[known], lon[known], np.asarray(segment.lat),
                                           np.asarray(segment.lon)))
    return float(best.max())


def longest_step_deg(line: RouteLine | None) -> float:
    """The largest change of longitude between two neighbouring points of a line, in degrees."""
    assert line is not None
    return max(float(np.abs(np.diff(np.asarray(segment.lon))).max()) for segment in line.segments)


def same(a: object, b: object) -> bool:
    """Equality as a bool. Put it in a local and assert that: ``assert same(a, b)`` would still print both."""
    return bool(a == b)


def refused(call: Callable[[], object], stage: Stage,
            code: ErrorCode = ErrorCode.INVALID_INPUT) -> EngineError:
    """The call is refused with a fixed code at the given stage, and its text holds no value."""
    with pytest.raises(EngineError) as caught:
        call()
    error = caught.value
    assert error.code is code
    assert error.stage is stage
    assert str(error) in (f"{code.value} (stage {stage.value})",
                          f"{code.value} (stage {stage.value}); cause {error.cause_type}")
    assert error.report()["counts"] == {}
    return error


def joined(parts: Sequence[FloatArray]) -> FloatArray:
    out: FloatArray = np.concatenate([np.asarray(part, dtype=np.float64) for part in parts])
    return out
