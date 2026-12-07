"""Made-up activities built straight from arrays, for tests of the load code.

``testing/synth.py`` writes whole workout files and reads them back, which is right for checking the readers
but slow for months of rides. Here an ``Activity`` is built from 1 Hz arrays: the same classes the pipeline
returns, the same sport family and indoor rules, no file in between.

Pauses are seconds where ``active`` is False; their values are NaN, as the resampler leaves them.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import numpy as np

from trailden_engine.model import (
    Activity,
    BoolArray,
    DeviceTotals,
    FileIdentity,
    FloatArray,
    PauseSource,
    RawTrack,
    SourceFormat,
    Streams1Hz,
    Summary,
)
from trailden_engine.sports import family, is_indoor
from trailden_engine.version import ENGINE_VERSION

START = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)


def blocks(parts: Sequence[tuple[int, float | None]]) -> FloatArray:
    """One channel from (seconds, value) parts. A value of None is a pause (NaN)."""
    pieces = [np.full(seconds, np.nan if value is None else float(value)) for seconds, value in parts]
    return np.concatenate(pieces) if pieces else np.zeros(0)


def active_of(parts: Sequence[tuple[int, float | None]]) -> BoolArray:
    """The active mask of parts made with ``blocks``: a part with value None is a pause."""
    pieces = [np.full(seconds, value is not None, dtype=bool) for seconds, value in parts]
    mask: BoolArray = np.concatenate(pieces) if pieces else np.zeros(0, dtype=bool)
    return mask


def make_activity(
    *,
    sport: str,
    sub_sport: str = "generic",
    seconds: int | None = None,
    start: datetime = START,
    active: BoolArray | None = None,
    power: FloatArray | None = None,
    heart_rate: FloatArray | None = None,
    speed: FloatArray | None = None,
    cadence: FloatArray | None = None,
    altitude: FloatArray | None = None,
    distance: FloatArray | None = None,
    lat: FloatArray | None = None,
    lon: FloatArray | None = None,
    has_gps: bool = True,
    fmt: SourceFormat = SourceFormat.FIT,
    sha: str = "0" * 64,
) -> Activity:
    """An Activity from arrays. All arrays are as long as the grid; give ``seconds``, ``active`` or an array.
    A distance is made from the speed when not given. Values on paused seconds are blanked. ``lat`` and
    ``lon`` are positions in degrees (made-up ones), for the route line."""
    given = (active, power, heart_rate, speed, cadence, altitude, distance, lat, lon)
    first = next((a for a in given if a is not None), None)
    n = seconds if seconds is not None else (int(first.shape[0]) if first is not None else 0)
    mask: BoolArray = np.ones(n, dtype=bool) if active is None else active.astype(bool)
    if speed is not None and distance is None:
        moved = np.where(mask & np.isfinite(speed), speed, 0.0)
        distance = np.concatenate(([0.0], np.cumsum(moved)[:-1]))
    channels: dict[str, FloatArray] = {}
    for name, values in (("power", power), ("heart_rate", heart_rate), ("speed", speed), ("cadence", cadence),
                         ("altitude", altitude), ("lat", lat), ("lon", lon)):
        if values is not None:
            channels[name] = np.where(mask, values, np.nan)
    if distance is not None:
        # cumulative: carried through pauses
        channels["distance"] = np.asarray(distance, dtype=np.float64).copy()
    start_epoch = int(start.timestamp())
    t = start_epoch + np.arange(n, dtype=np.float64)
    runs = _runs(mask)
    track = RawTrack(t=t, channels=dict(channels), active=tuple((float(a), float(b)) for a, b in runs),
                     pause_source=PauseSource.NONE)
    sub = sub_sport
    summary = Summary(
        start_time=start, elapsed_s=float(max(n - 1, 0)), timer_s=float(mask.sum()), distance_m=None,
        distance_source="none", ascent_m=None, descent_m=None, avg_speed_mps=None, avg_heart_rate=None,
        max_heart_rate=None, avg_power=None, max_power=None, avg_cadence=None, has_gps=has_gps,
        sample_count=n)
    return Activity(
        identity=FileIdentity(sha256=sha, format=fmt, was_gzipped=False),
        sport=sport, sub_sport=sub, sport_family=family(sport, sub), indoor=is_indoor(sub, has_gps),
        track=track, streams=Streams1Hz(start_epoch=start_epoch, active=mask, channels=channels),
        summary=summary, device_totals=DeviceTotals(), engine_version=ENGINE_VERSION)


def _runs(mask: BoolArray) -> list[tuple[int, int]]:
    """[start, end) of each run of True."""
    padded = np.concatenate(([False], mask, [False])).astype(np.int8)
    edges = np.flatnonzero(np.diff(padded))
    return [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]
