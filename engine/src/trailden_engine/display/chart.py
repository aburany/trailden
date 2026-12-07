"""The streams of one workout thinned for a chart: at most N points per channel, for a browser.

``chart_of(activity)`` cuts the activity's 1 Hz grid into **equal buckets of whole seconds** and gives, for
every channel a chart shows, the mean, the lowest and the highest value of each bucket, with the two x axes a
chart needs.

- **The buckets.** The width is the smallest whole number of seconds that makes at most ``max_points``
  buckets: ``ceil(seconds / max_points)``, never under 1. Bucket k holds the seconds from ``k * width`` up to,
  not including, ``(k + 1) * width``; the last bucket is shorter when the length is not a multiple. With more
  room than seconds the width is 1 and the chart is the stream itself.
- **The values** are the cleaned ones (step 5a), on training seconds only: a paused second, a second cut out
  as a car or a lift, and a value the cleaning dropped are all missing. A mean skips what is missing; a
  bucket with nothing in it is NaN (``None`` in ``to_dict()``). Nothing is filled in.
- **The channels:** ``speed`` (m/s: a page shows pace as 1 / the mean speed, never as a mean of paces),
  ``heart_rate``, ``power``, ``altitude``, ``cadence``, and on runs ``grade_adjusted_speed``. A channel the
  activity has no value of is left out. Speed, heart rate, power and grade-adjusted speed are the prepared
  activity's own arrays; altitude and cadence are the file's, on training seconds.
- **The x axes.** ``elapsed_s`` is the middle of each bucket on the wall clock, in seconds after the grid's
  first second (the mean of the bucket's seconds: with a width of 1 it is the second itself).
  ``distance_m`` is the **cleaned** distance covered by then (the efforts' and the totals' distance:
  ``records.cleaned_distance``), as the mean over the same seconds. It stands still through a pause or a cut,
  so on a distance axis those buckets sit on one spot, with no value.
- **Low and high** are kept for every bucket because a mean hides what a long ride's bucket holds: a
  5-second sprint inside 36 seconds. A page can draw them as a band, or not ask for them.
- **A window.** ``first_s`` and ``last_s`` thin a part of the activity with the same number of points, so a
  page that zooms in can ask again and get finer buckets, down to the seconds themselves.

Values are rounded to what a chart can show (``DECIMALS``), so the JSON is small and the same every time.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.prepare import PreparedActivity, prepare_activity
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_bool_array,
    is_float_array,
    is_number,
    is_whole,
    opt_float,
    req_int,
    req_str,
)
from trailden_engine.model import Activity, BoolArray, FloatArray
from trailden_engine.records.efforts import cleaned_distance, versioned
from trailden_engine.version import ENGINE_VERSION

CHANNEL_SPEED = "speed"
CHANNEL_HEART_RATE = "heart_rate"
CHANNEL_POWER = "power"
CHANNEL_ALTITUDE = "altitude"
CHANNEL_CADENCE = "cadence"
CHANNEL_GAS = "grade_adjusted_speed"
# In the order a page would stack them. The decimals each is rounded to.
DECIMALS: dict[str, int] = {
    CHANNEL_SPEED: 3,  # m/s: under a tenth of a second per km of pace
    CHANNEL_GAS: 3,
    CHANNEL_HEART_RATE: 1,
    CHANNEL_POWER: 1,
    CHANNEL_ALTITUDE: 1,
    CHANNEL_CADENCE: 1,
}
CHART_CHANNELS: tuple[str, ...] = tuple(DECIMALS)
DISTANCE_DECIMALS = 1  # of a metre
DEFAULT_MAX_POINTS = 1000  # about one per pixel of a wide chart
SETTINGS_NAME = "chart-streams"


@dataclass(frozen=True)
class ChartSettings:
    """How a chart is thinned. Changing one changes ``version()``."""

    max_points: int = DEFAULT_MAX_POINTS  # the most buckets a chart gets

    def __post_init__(self) -> None:
        expect(is_whole(self.max_points) and self.max_points >= 1, Stage.CHART)

    def to_dict(self) -> dict[str, Any]:
        return {"max_points": int(self.max_points)}

    @staticmethod
    @guard_from_dict(Stage.CHART)
    def from_dict(data: Mapping[str, Any]) -> ChartSettings:
        return ChartSettings(max_points=req_int(data["max_points"]))

    def version(self) -> str:
        return versioned({"model": SETTINGS_NAME, "decimals": dict(sorted(DECIMALS.items())),
                          "distance_decimals": DISTANCE_DECIMALS, **self.to_dict()}, Stage.CHART)


@dataclass(frozen=True, eq=False, repr=False)
class ChartSeries:
    """One channel: a value per bucket. NaN: the bucket holds no value of it."""

    mean: FloatArray
    low: FloatArray
    high: FloatArray

    def __post_init__(self) -> None:
        count = int(self.mean.shape[0]) if is_float_array(self.mean) else -1
        expect(count >= 0 and is_float_array(self.low, count) and is_float_array(self.high, count),
               Stage.CHART)

    def __repr__(self) -> str:  # never the values: this may end up in a log or a failed test
        return f"ChartSeries(buckets={int(self.mean.shape[0])})"

    def to_dict(self) -> dict[str, Any]:
        return {"mean": _listed(self.mean), "low": _listed(self.low), "high": _listed(self.high)}


@dataclass(frozen=True, eq=False, repr=False)
class ActivityChart:
    """The thinned streams of one activity, or of a window of it. Prints as counts, never as values."""

    family: str
    seconds: int  # the length of the activity's 1 Hz grid
    first_s: int  # the window that was thinned: grid seconds first_s up to, not including, last_s
    last_s: int
    bucket_s: int  # the width of a bucket, in seconds (the last bucket can be shorter)
    elapsed_s: FloatArray  # the middle of each bucket, in seconds after the grid's first second
    distance_m: FloatArray | None  # the cleaned distance covered by then; None: the activity has none
    distance_total_m: float | None  # the cleaned distance of the whole activity: where the axis ends
    channels: dict[str, ChartSeries] = field(default_factory=dict)
    engine_version: str = ENGINE_VERSION
    settings_version: str = ""  # ``ChartSettings.version()`` of the settings it was made with

    def __post_init__(self) -> None:
        count = int(self.elapsed_s.shape[0]) if is_float_array(self.elapsed_s) else -1
        expect(count >= 0 and isinstance(self.family, str) and self.family in FAMILIES
               and is_whole(self.seconds) and is_whole(self.first_s) and is_whole(self.last_s)
               and 0 <= self.first_s <= self.last_s <= self.seconds
               and is_whole(self.bucket_s) and self.bucket_s >= 1
               and (self.distance_m is None or is_float_array(self.distance_m, count))
               and (self.distance_total_m is None
                    or (is_number(self.distance_total_m) and self.distance_total_m >= 0))
               and (self.distance_m is None) == (self.distance_total_m is None)
               and isinstance(self.channels, dict)
               and all(name in DECIMALS and isinstance(series, ChartSeries)
                       and int(series.mean.shape[0]) == count for name, series in self.channels.items())
               and isinstance(self.engine_version, str) and isinstance(self.settings_version, str),
               Stage.CHART)

    def __len__(self) -> int:
        return int(self.elapsed_s.shape[0])

    def __repr__(self) -> str:
        names = [name for name in CHART_CHANNELS if name in self.channels]
        return (f"ActivityChart(family={self.family!r}, seconds={self.seconds!r}, "
                f"window=({self.first_s!r}, {self.last_s!r}), buckets={len(self)}, "
                f"bucket_s={self.bucket_s!r}, channels={names!r})")

    def to_dict(self) -> dict[str, Any]:
        """Strict JSON: a missing value is ``None``."""
        return {
            "family": self.family,
            "seconds": int(self.seconds),
            "first_s": int(self.first_s),
            "last_s": int(self.last_s),
            "bucket_s": int(self.bucket_s),
            "elapsed_s": _listed(self.elapsed_s),
            "distance_m": None if self.distance_m is None else _listed(self.distance_m),
            "distance_total_m": finite(self.distance_total_m),
            "channels": {name: self.channels[name].to_dict() for name in CHART_CHANNELS
                         if name in self.channels},
            "engine_version": self.engine_version,
            "settings_version": self.settings_version,
        }

    @staticmethod
    @guard_from_dict(Stage.CHART)
    def from_dict(data: Mapping[str, Any]) -> ActivityChart:
        distance = data["distance_m"]
        return ActivityChart(
            family=req_str(data["family"]),
            seconds=req_int(data["seconds"]),
            first_s=req_int(data["first_s"]),
            last_s=req_int(data["last_s"]),
            bucket_s=req_int(data["bucket_s"]),
            elapsed_s=_array(data["elapsed_s"]),
            distance_m=None if distance is None else _array(distance),
            distance_total_m=opt_float(data["distance_total_m"]),
            channels={req_str(name): ChartSeries(_array(raw["mean"]), _array(raw["low"]), _array(raw["high"]))
                      for name, raw in data["channels"].items()},
            engine_version=req_str(data["engine_version"]),
            settings_version=req_str(data["settings_version"]),
        )


def _listed(values: FloatArray) -> list[float | None]:
    return [finite(value) for value in values.tolist()]


def _array(values: object) -> FloatArray:
    if not isinstance(values, list):
        raise TypeError("list expected")
    numbers = [opt_float(value) for value in values]
    out: FloatArray = np.array([np.nan if number is None else number for number in numbers],
                               dtype=np.float64)
    return out


# ---------------------------------------------------------------- the maths


def bucket_width(seconds: int, max_points: int) -> int:
    """The width of a bucket: the smallest whole number of seconds that gives at most ``max_points`` of
    them."""
    return max(1, -(-int(seconds) // int(max_points)))


@guard(Stage.CHART)
def thin(values: FloatArray, width: int) -> tuple[FloatArray, FloatArray, FloatArray]:
    """The mean, lowest and highest of each bucket of ``width`` values (the last one can be shorter). What is
    not a finite number is skipped; a bucket with nothing left is NaN in all three."""
    expect(is_float_array(values) and is_whole(width) and width >= 1, Stage.CHART)
    n = int(values.shape[0])
    count = -(-n // width)
    padded = np.full(count * width, np.nan)
    padded[:n] = values
    table = padded.reshape(count, width)
    known = np.isfinite(table)
    filled = known.sum(axis=1)
    some = filled > 0
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(some, np.where(known, table, 0.0).sum(axis=1) / filled, np.nan)
    low = np.where(some, np.where(known, table, np.inf).min(axis=1, initial=np.inf), np.nan)
    high = np.where(some, np.where(known, table, -np.inf).max(axis=1, initial=-np.inf), np.nan)
    return mean, low, high


def _rounded(values: FloatArray, decimals: int) -> FloatArray:
    out: FloatArray = np.round(values, decimals) + 0.0  # + 0.0: a rounded -0.0004 is 0.0, not -0.0
    return out


@guard(Stage.CHART)
def chart_of(
    activity: Activity,
    settings: ChartSettings | None = None,
    *,
    prepared: PreparedActivity | None = None,
    first_s: int = 0,
    last_s: int | None = None,
) -> ActivityChart:
    """The thinned streams of one activity (see the module text).

    ``prepared`` is the activity's own, when the caller has made it already; it is made here when not given.
    ``first_s`` and ``last_s`` choose a window of the grid (all of it when left out). Only the 1 Hz streams
    are read. Never changes the activity."""
    expect(isinstance(activity, Activity) and (settings is None or isinstance(settings, ChartSettings))
           and (prepared is None or isinstance(prepared, PreparedActivity)), Stage.CHART)
    s = settings or ChartSettings()
    ready = prepared if prepared is not None else prepare_activity(activity)
    timer = activity.streams.active
    n = int(timer.shape[0]) if is_bool_array(timer) else -1
    expect(n >= 0 and is_bool_array(ready.active, n) and ready.family == activity.sport_family
           and ready.start_epoch == activity.streams.start_epoch, Stage.CHART)
    last = n if last_s is None else last_s
    expect(is_whole(first_s) and is_whole(last) and 0 <= first_s <= last <= n, Stage.CHART)
    training: BoolArray = ready.active
    width = bucket_width(last - first_s, int(s.max_points))

    raw = activity.streams.channels
    sources: dict[str, FloatArray | None] = {
        CHANNEL_SPEED: ready.speed,
        CHANNEL_GAS: ready.gas,
        CHANNEL_HEART_RATE: ready.hr,
        CHANNEL_POWER: ready.power,
        CHANNEL_ALTITUDE: raw.get("altitude"),
        CHANNEL_CADENCE: raw.get("cadence"),
    }
    channels: dict[str, ChartSeries] = {}
    for name in CHART_CHANNELS:
        source = sources[name]
        if source is None:
            continue
        expect(is_float_array(source, n), Stage.CHART)
        with np.errstate(invalid="ignore"):
            values = np.where(training & np.isfinite(source), source, np.nan)
        if not bool(np.isfinite(values).any()):
            continue
        mean, low, high = thin(values[first_s:last], width)
        places = DECIMALS[name]
        channels[name] = ChartSeries(_rounded(mean, places), _rounded(low, places), _rounded(high, places))

    clock, _, _ = thin(np.arange(first_s, last, dtype=np.float64), width)
    covered = cleaned_distance(activity, ready)
    distance: FloatArray | None = None
    total: float | None = None
    if covered is not None:
        distance = _rounded(thin(covered[first_s:last], width)[0], DISTANCE_DECIMALS)
        total = round(float(covered[-1]), DISTANCE_DECIMALS)
    return ActivityChart(
        family=ready.family,
        seconds=n,
        first_s=int(first_s),
        last_s=int(last),
        bucket_s=width,
        elapsed_s=clock,
        distance_m=distance,
        distance_total_m=total,
        channels=channels,
        engine_version=ENGINE_VERSION,
        settings_version=s.version(),
    )


__all__ = [
    "CHANNEL_ALTITUDE", "CHANNEL_CADENCE", "CHANNEL_GAS", "CHANNEL_HEART_RATE", "CHANNEL_POWER",
    "CHANNEL_SPEED", "CHART_CHANNELS", "DECIMALS", "DEFAULT_MAX_POINTS", "DISTANCE_DECIMALS",
    "ActivityChart", "ChartSeries", "ChartSettings", "bucket_width", "chart_of", "thin",
]
