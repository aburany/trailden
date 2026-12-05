"""Mean-maximal curves: the best average over each fixed duration, for one activity.

A window of D seconds is D **consecutive seconds of the 1 Hz grid** (wall-clock time). It never glues two
efforts together across a pause. Two kinds of empty second are told apart:

- **A paused second** (the timer was stopped; ``active`` is False). For power and speed it counts as **0**:
  you were not moving. For heart rate a window that contains one is **void**.
- **A hole** (an active second with no value: a sensor dropout longer than the 30 s the resampler fills).
  A window that contains one is **void**, for every channel.

A window needs all D seconds, so an activity shorter than D has no point at D. Ties go to the earliest window.
Step 5c (best efforts) reuses these curves: every point also says where its window starts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.prepare import PreparedActivity
from trailden_engine.load.serial import (
    finite,
    guard,
    guard_from_dict,
    iso,
    opt_float,
    parse_iso,
    req_bool,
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


@dataclass(frozen=True)
class CurvePoint:
    duration_s: int
    value: float
    start_s: int  # where the best window starts: seconds after the first second of the grid


@dataclass(frozen=True)
class MeanMaximalCurve:
    channel: str
    unit: str  # "W", "m/s" or "bpm"
    points: tuple[CurvePoint, ...]  # only the durations that have a valid window, shortest first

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
    pace_excluded: str | None  # PACE_EXCLUDED_*: why a run has no pace curve
    engine_version: str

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
        }

    @staticmethod
    @guard_from_dict(Stage.CURVES)
    def from_dict(data: Mapping[str, Any]) -> ActivityCurves:
        pace = data["pace_excluded"]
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
        )


@guard(Stage.CURVES)
def curves_of(prepared: PreparedActivity) -> ActivityCurves:
    """The mean-maximal curves of a prepared activity.

    Power for any activity that has it. Heart rate (cleaned) for any that has it. Grade-adjusted speed for
    outdoor runs only: treadmill and indoor pace is left out of the pace markers (``pace_excluded``). Speed
    for swims, pool or open water, from a real speed stream only (a speed made from distance is not one)."""
    active = prepared.active
    out: dict[str, MeanMaximalCurve] = {}
    if prepared.power is not None:
        out[CHANNEL_POWER] = mean_maximal(
            prepared.power, active, CHANNEL_POWER, "W", paused_counts_as_zero=True)
    if prepared.hr is not None:
        out[CHANNEL_HR] = mean_maximal(prepared.hr, active, CHANNEL_HR, "bpm", paused_counts_as_zero=False)
    pace_excluded: str | None = None
    if prepared.family == "run" and prepared.gas is not None:
        if prepared.indoor:
            pace_excluded = PACE_EXCLUDED_INDOOR
        else:
            out[CHANNEL_GAS] = mean_maximal(
                prepared.gas, active, CHANNEL_GAS, "m/s", paused_counts_as_zero=True)
    if prepared.family == "swim" and prepared.speed is not None and prepared.speed_source == "device":
        out[CHANNEL_SWIM] = mean_maximal(
            prepared.speed, active, CHANNEL_SWIM, "m/s", paused_counts_as_zero=True)
    lock = prepared.hr_report is not None and prepared.hr_report.cadence_lock_suspected
    return ActivityCurves(
        start=prepared.start,
        family=prepared.family,
        hr_group=prepared.hr_group,
        indoor=prepared.indoor,
        start_epoch=prepared.start_epoch,
        seconds_active=prepared.seconds_active,
        curves={k: v for k, v in out.items() if v.points},
        hr_cadence_lock=bool(lock),
        pace_excluded=pace_excluded,
        engine_version=ENGINE_VERSION,
    )


__all__ = [
    "CHANNEL_GAS", "CHANNEL_HR", "CHANNEL_POWER", "CHANNEL_SWIM", "DURATIONS_S", "PACE_EXCLUDED_INDOOR",
    "ActivityCurves", "CurvePoint", "MeanMaximalCurve", "curves_of", "mean_maximal",
]
