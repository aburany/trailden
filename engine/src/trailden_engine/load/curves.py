"""Mean-maximal curves: the best average over each fixed duration, for one activity.

A window of D seconds is D **consecutive seconds of the 1 Hz grid** (wall-clock time). It never glues two
efforts together across a pause. Two kinds of empty second are told apart:

- **A paused second** (the timer was stopped; ``active`` is False). For power and speed it counts as **0**:
  you were not moving. For heart rate a window that contains one is **void**. A second cut out for an
  implausible speed or climb (see ``prepare``) is treated the same way.
- **A hole** (an active second with no value: a sensor dropout longer than the 30 s the resampler fills).
  A window that contains one is **void**, for every channel.
- **A short hole made by cleaning** (one wild power sample, a heart-rate dropout that read 0): up to
  ``FILL_MAX_S`` seconds in a row with a value on both sides are filled in a straight line between their
  neighbours before the curve is made (``curves_of`` does it; ``mean_maximal`` itself fills nothing).

A window needs all D seconds, so an activity shorter than D has no point at D. Ties go to the earliest window.
Step 5c (best efforts) reuses these curves: every point also says where its window starts.

``standout`` says how far the best effort stood out from the rest of its activity: the best average divided
by the **median** of the active seconds outside that window (power: the best 20 minutes; grade-adjusted
speed: the largest of the 3, 5, 10 and 20 minute ones). The median, so that stops and coasting (zeros) in the
rest don't make an easy activity look like one with an effort in it. The threshold code reads it as evidence
of a hard effort when there is no heart rate to judge by.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.prepare import SPEED_DEVICE, SPEED_LENGTHS, PreparedActivity
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_aware,
    is_bool_array,
    is_float_array,
    is_number,
    is_whole,
    iso,
    opt_float,
    parse_iso,
    req_bool,
    req_float,
    req_int,
    req_str,
)
from trailden_engine.model import BoolArray, FloatArray
from trailden_engine.version import ENGINE_VERSION

DURATIONS_S: tuple[int, ...] = (5, 60, 180, 300, 600, 1200, 1800, 3600)  # 5 s, 1, 3, 5, 10, 20, 30, 60 min

CHANNEL_POWER = "power"
CHANNEL_GAS = "grade_adjusted_speed"
CHANNEL_SWIM = "swim_speed"
CHANNEL_HR = "heart_rate"

PACE_EXCLUDED_INDOOR = "indoor"
PACE_EXCLUDED_IMPLAUSIBLE = "implausible_speed"  # a stretch was cut out: what is left is not a pace marker
PACE_EXCLUDED_CLIMB = "implausible_climb"  # a lift was cut out: what is left is not a pace marker either

FILL_MAX_S = 5  # a hole of up to this many seconds is filled from its neighbours, for the curves
STANDOUT_MIN_REST_S = 300  # the "rest of the activity" must be at least this long to compare with
STANDOUT_CAP = 99.0
STANDOUT_DURATIONS: dict[str, tuple[int, ...]] = {
    CHANNEL_POWER: (1200,),
    CHANNEL_GAS: (180, 300, 600, 1200),
}


@dataclass(frozen=True)
class CurvePoint:
    duration_s: int
    value: float
    start_s: int  # where the best window starts: seconds after the first second of the grid

    def __post_init__(self) -> None:
        expect(is_whole(self.duration_s) and self.duration_s > 0 and is_number(self.value)
               and is_whole(self.start_s) and self.start_s >= 0, Stage.CURVES)


@dataclass(frozen=True)
class MeanMaximalCurve:
    channel: str
    unit: str  # "W", "m/s" or "bpm"
    points: tuple[CurvePoint, ...]  # only the durations that have a valid window, shortest first

    def __post_init__(self) -> None:
        expect(isinstance(self.channel, str) and isinstance(self.unit, str)
               and isinstance(self.points, tuple)
               and all(isinstance(p, CurvePoint) for p in self.points), Stage.CURVES)

    def point(self, duration_s: int) -> CurvePoint | None:
        for p in self.points:
            if p.duration_s == duration_s:
                return p
        return None

    def value_at(self, duration_s: int) -> float | None:
        p = self.point(duration_s)
        return p.value if p is not None else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel": self.channel,
            "unit": self.unit,
            "points": [{"duration_s": p.duration_s, "value": finite(p.value), "start_s": p.start_s}
                       for p in self.points],
        }

    @staticmethod
    @guard_from_dict(Stage.CURVES)
    def from_dict(data: Mapping[str, Any]) -> MeanMaximalCurve:
        points = []
        for raw in data["points"]:
            value = opt_float(raw["value"])
            if value is not None:
                points.append(CurvePoint(req_int(raw["duration_s"]), value, req_int(raw["start_s"])))
        return MeanMaximalCurve(req_str(data["channel"]), req_str(data["unit"]), tuple(points))


@guard(Stage.CURVES)
def mean_maximal(
    values: FloatArray,
    active: BoolArray,
    channel: str,
    unit: str,
    *,
    paused_counts_as_zero: bool,
    durations: Sequence[int] = DURATIONS_S,
) -> MeanMaximalCurve:
    """The curve of one channel. ``values`` is NaN on paused seconds; see the module text for the rules."""
    expect(is_float_array(values) and is_bool_array(active, int(values.shape[0]))
           and isinstance(channel, str) and isinstance(unit, str)
           and isinstance(paused_counts_as_zero, bool)
           and isinstance(durations, (tuple, list)) and all(is_whole(d) for d in durations), Stage.CURVES)
    x = values.astype(np.float64, copy=True)
    if paused_counts_as_zero:
        x[~active] = 0.0
    else:
        x[~active] = np.nan
    x[~np.isfinite(x)] = np.nan
    bad = np.isnan(x)
    csum = np.concatenate(([0.0], np.cumsum(np.where(bad, 0.0, x))))
    cbad = np.concatenate(([0], np.cumsum(bad)))
    n = int(x.shape[0])
    points: list[CurvePoint] = []
    for d in sorted(set(durations)):
        if d <= 0 or d > n:
            continue
        sums = csum[d:] - csum[:-d]
        holes = (cbad[d:] - cbad[:-d]) > 0
        if holes.all():
            continue
        sums = np.where(holes, -np.inf, sums)
        start = int(np.argmax(sums))
        points.append(CurvePoint(int(d), float(sums[start] / d), start))
    return MeanMaximalCurve(channel, unit, tuple(points))


@guard(Stage.CURVES)
def fill_short_holes(values: FloatArray, active: BoolArray, max_gap_s: int = FILL_MAX_S) -> FloatArray:
    """A copy of ``values`` with every hole of at most ``max_gap_s`` active seconds filled in a straight line
    between the values on both sides. A hole at the edge of a pause, or a longer one, is left alone."""
    expect(is_float_array(values) and is_bool_array(active, int(values.shape[0]))
           and is_whole(max_gap_s) and max_gap_s >= 0, Stage.CURVES)
    x = values.astype(np.float64, copy=True)
    hole = active & ~np.isfinite(x)
    if max_gap_s == 0 or not hole.any():
        return x
    edges = np.flatnonzero(np.diff(np.concatenate(([False], hole, [False])).astype(np.int8)))
    starts, ends = edges[::2], edges[1::2]  # [start, end) of each hole
    n = int(x.shape[0])
    known = active & np.isfinite(x)
    fits = ((ends - starts) <= max_gap_s) & (starts > 0) & (ends < n)
    fits &= known[np.maximum(starts - 1, 0)] & known[np.minimum(ends, n - 1)]
    if not fits.any():
        return x
    fill = np.zeros(n + 1, dtype=np.int64)
    np.add.at(fill, starts[fits], 1)
    np.add.at(fill, ends[fits], -1)
    where = np.flatnonzero(np.cumsum(fill)[:n] > 0)
    good = np.flatnonzero(known)
    x[where] = np.interp(where, good, x[good])
    return x


def _standout(values: FloatArray, active: BoolArray, curve: MeanMaximalCurve,
              durations: Sequence[int]) -> float | None:
    """The best effort over the median of the rest of the activity (the largest over ``durations``)."""
    known = active & np.isfinite(values)
    best: float | None = None
    for d in durations:
        point = curve.point(d)
        if point is None:
            continue
        a, b = point.start_s, point.start_s + d
        rest = np.concatenate((values[:a][known[:a]], values[b:][known[b:]]))
        if rest.shape[0] < STANDOUT_MIN_REST_S:
            continue
        typical = float(np.median(rest))
        ratio = STANDOUT_CAP if typical <= 0 else min(point.value / typical, STANDOUT_CAP)
        best = ratio if best is None else max(best, ratio)
    return best


@dataclass(frozen=True)
class ActivityCurves:
    """The curves of one activity, plus what the threshold code needs to know about it."""

    start: datetime  # the activity's start instant (aware, UTC)
    family: str
    hr_group: str
    indoor: bool
    start_epoch: int  # epoch second of the grid's first second; plus start_s = wall-clock time
    seconds_active: int
    curves: dict[str, MeanMaximalCurve]  # by CHANNEL_*; a curve is left out when the activity can't give it
    hr_cadence_lock: bool  # wrist heart rate suspected of following the step rate: not used for thresholds
    pace_excluded: str | None  # PACE_EXCLUDED_*: why this activity's pace or speed is not a threshold marker
    engine_version: str
    standout: dict[str, float] = field(default_factory=dict)  # by CHANNEL_*: best effort / rest of activity
    gpx_altitude: bool = False  # the grade came from GPS height (a GPX file): the pace reads a little fast
    # The offset from UTC the watch recorded, in minutes (None: the file has none). With the athlete's home
    # zone it says which local day, and so which week, the activity belongs to (``trailden_engine.days``).
    utc_offset_min: int | None = None

    def __post_init__(self) -> None:
        expect(
            is_aware(self.start) and isinstance(self.family, str) and isinstance(self.hr_group, str)
            and isinstance(self.indoor, bool) and is_whole(self.start_epoch)
            and is_whole(self.seconds_active) and self.seconds_active >= 0
            and isinstance(self.curves, dict)
            and all(isinstance(k, str) and isinstance(v, MeanMaximalCurve) for k, v in self.curves.items())
            and isinstance(self.hr_cadence_lock, bool)
            and (self.pace_excluded is None or isinstance(self.pace_excluded, str))
            and isinstance(self.engine_version, str) and isinstance(self.standout, dict)
            and all(isinstance(k, str) and is_number(v) for k, v in self.standout.items())
            and isinstance(self.gpx_altitude, bool)
            and (self.utc_offset_min is None or is_whole(self.utc_offset_min)),
            Stage.CURVES)

    def curve(self, channel: str) -> MeanMaximalCurve | None:
        return self.curves.get(channel)

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": iso(self.start),
            "family": self.family,
            "hr_group": self.hr_group,
            "indoor": bool(self.indoor),
            "start_epoch": int(self.start_epoch),
            "seconds_active": int(self.seconds_active),
            "curves": {name: c.to_dict() for name, c in sorted(self.curves.items())},
            "hr_cadence_lock": bool(self.hr_cadence_lock),
            "pace_excluded": self.pace_excluded,
            "engine_version": self.engine_version,
            "standout": {name: finite(v) for name, v in sorted(self.standout.items())},
            "gpx_altitude": bool(self.gpx_altitude),
            "utc_offset_min": self.utc_offset_min,
        }

    @staticmethod
    @guard_from_dict(Stage.CURVES)
    def from_dict(data: Mapping[str, Any]) -> ActivityCurves:
        pace = data["pace_excluded"]
        offset = data.get("utc_offset_min")  # curves stored before step 5b have no such key: no offset
        return ActivityCurves(
            start=parse_iso(data["start"], Stage.CURVES),
            family=req_str(data["family"]),
            hr_group=req_str(data["hr_group"]),
            indoor=req_bool(data["indoor"]),
            start_epoch=req_int(data["start_epoch"]),
            seconds_active=req_int(data["seconds_active"]),
            curves={name: MeanMaximalCurve.from_dict(c) for name, c in data["curves"].items()},
            hr_cadence_lock=req_bool(data["hr_cadence_lock"]),
            pace_excluded=None if pace is None else req_str(pace),
            engine_version=req_str(data["engine_version"]),
            standout={req_str(name): req_float(v) for name, v in data["standout"].items()},
            gpx_altitude=req_bool(data["gpx_altitude"]),
            utc_offset_min=None if offset is None else req_int(offset),
        )


@guard(Stage.CURVES)
def curves_of(prepared: PreparedActivity) -> ActivityCurves:
    """The mean-maximal curves of a prepared activity.

    Power for any activity that has it. Heart rate (cleaned) for any that has it. Grade-adjusted speed for
    outdoor runs only: treadmill and indoor pace is left out of the pace markers (``pace_excluded``). Speed
    for swims, pool or open water, from a real speed stream only: the device's own, or a pool swim's counted
    lengths (each length's metres over its own seconds, a rest at 0: ``trailden_engine.pool``). A speed made
    from a distance the file wrote in jumps is not one.
    An activity that had a stretch cut for an implausible speed or climb (a car, a lift) keeps its curves,
    made from what is left, but its pace is not a threshold marker either (``pace_excluded``)."""
    expect(isinstance(prepared, PreparedActivity), Stage.CURVES)
    active = prepared.active
    out: dict[str, MeanMaximalCurve] = {}
    standout: dict[str, float] = {}

    def add(channel: str, values: FloatArray, unit: str, *, paused_counts_as_zero: bool) -> None:
        filled = fill_short_holes(values, active)
        curve = mean_maximal(filled, active, channel, unit, paused_counts_as_zero=paused_counts_as_zero)
        if not curve.points:
            return
        out[channel] = curve
        if channel in STANDOUT_DURATIONS:
            ratio = _standout(filled, active, curve, STANDOUT_DURATIONS[channel])
            if ratio is not None:
                standout[channel] = ratio

    if prepared.power is not None:
        add(CHANNEL_POWER, prepared.power, "W", paused_counts_as_zero=True)
    if prepared.hr is not None:
        add(CHANNEL_HR, prepared.hr, "bpm", paused_counts_as_zero=False)
    pace_excluded: str | None = None
    if prepared.family == "run" and prepared.gas is not None:
        if prepared.indoor:
            pace_excluded = PACE_EXCLUDED_INDOOR
        else:
            add(CHANNEL_GAS, prepared.gas, "m/s", paused_counts_as_zero=True)
    if (prepared.family == "swim" and prepared.speed is not None
            and prepared.speed_source in (SPEED_DEVICE, SPEED_LENGTHS)):
        add(CHANNEL_SWIM, prepared.speed, "m/s", paused_counts_as_zero=True)
    if prepared.implausible_speed and pace_excluded is None:
        pace_excluded = PACE_EXCLUDED_IMPLAUSIBLE
    if prepared.implausible_climb and pace_excluded is None:
        pace_excluded = PACE_EXCLUDED_CLIMB
    lock = prepared.hr_report is not None and prepared.hr_report.cadence_lock_suspected
    return ActivityCurves(
        start=prepared.start,
        family=prepared.family,
        hr_group=prepared.hr_group,
        indoor=prepared.indoor,
        start_epoch=prepared.start_epoch,
        seconds_active=prepared.seconds_active,
        curves=out,
        hr_cadence_lock=bool(lock),
        pace_excluded=pace_excluded,
        engine_version=ENGINE_VERSION,
        standout=dict(sorted(standout.items())),
        gpx_altitude=bool(prepared.altitude_from_gpx),
        utc_offset_min=prepared.utc_offset_min,
    )


__all__ = [
    "CHANNEL_GAS", "CHANNEL_HR", "CHANNEL_POWER", "CHANNEL_SWIM", "DURATIONS_S", "FILL_MAX_S",
    "PACE_EXCLUDED_CLIMB", "PACE_EXCLUDED_IMPLAUSIBLE", "PACE_EXCLUDED_INDOOR", "ActivityCurves",
    "CurvePoint", "MeanMaximalCurve",
    "curves_of", "fill_short_holes", "mean_maximal",
]
