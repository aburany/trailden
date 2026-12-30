"""One workout's progress markers: how fast (or how strong) at which heart rate, on steady stretches.

``markers_of(activity)`` gives an ``ActivityMarkers``: a small, plain result, stored per workout and all the
model ever reads. For each kind of marker the workout's sport can have it holds the marker, or a fixed code
that says why there is none.

**What a marker is.** The workout is cut into stretches (*tiles*) of a few minutes in which the effort was
steady. Each tile has a mean output (speed, power or climbing power) and the mean heart rate over the same
seconds 30 seconds later (the heart follows the legs). The tile's value is

    ln(output) - ln(heart rate - base)

where ``base`` is roughly the heart rate at no output. Output goes up in a nearly straight line with heart
rate above it, so this number is nearly the same for an easy and a hard stretch of one day, and it goes up by
0.05 when the same heart rate gives 5 % more. The marker's value is the mean over the tiles. What is left of
effort, hills and time into the workout is kept next to it as *conditions*: the model takes them out.

**Which seconds count.** Not the first 10 minutes of training (warming up), nothing late in a long workout
(the heart drifts up), nothing within a minute and a half of a stop, and no tile whose parts differ too much.
A hike is the exception: see ``hike_climb_hr``.

**The kinds** (``KINDS``):

- ``run_hr``: grade-adjusted speed. Outdoors only: a treadmill's speed is a guess.
- ``ride_power_hr``: power. Indoors too.
- ``ride_climb_hr``: a ride without a power meter, on climbs only. There the speed is mostly work against
  gravity, so it says something; on the flat it is mostly wind, drafting and the bike, and it is left out.
- ``hike_climb_hr``: walking uphill, as the cost of walking at that speed and grade. Real hikes are seldom
  uphill for minutes on end without a stop, so a stretch of five minutes is taken as it is: its flat bits and
  short stops are in its mean output, as they are in its mean heart rate. It has to go uphill as a whole, with
  little standing still, and a hike needs two of them (``settings.WholeRule``). The price: a mean over uneven
  minutes scatters more.
- ``swim_pace``: the pace of the middle length of front crawl in a pool swim. No heart rate: under water it is
  often missing or wrong. So this one can't see effort: it is the pace and nothing else. What makes the pace
  of one day differ from another is kept next to it: how long the repeats were, how much rest there was at
  the wall, how long the whole swim was. A watch miscounts: a missed turn makes one length of double time, a
  turn counted twice two short ones. Such lengths are not read; a swim with too many of them has no marker
  (``miscounted``).

**The group of a swim** (``Marker.group``): the pool length the watch was set to, and the stroke. Only swims
of one group are ever compared. The stroke is the watch's guess, length by length (``PoolLength.stroke``):
front crawl when enough lengths have it, else the stroke that most have (someone who swims breaststroke is
followed in breaststroke). Lengths named as drills, a medley or a mix are never read. A file that names no
stroke gives the pace of all its lengths, in a group of its own (``?``), and never a word: another stroke
would look like another pace.

**Not read:** a ride by e-bike (``e_bike``), and seconds above 2,000 m (``too_high`` when nothing is left).
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.grade import distance_from_steps, smooth_centered
from trailden_engine.load.prepare import PreparedActivity, prepare_activity
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_aware,
    is_number,
    is_whole,
    iso,
    parse_iso,
    req_float,
    req_int,
    req_str,
)
from trailden_engine.model import CRAWL, Activity, BoolArray, FloatArray, PoolSwim
from trailden_engine.progress.settings import (
    HIKE_CLIMB_HR,
    KIND_FAMILY,
    KINDS,
    RIDE_CLIMB_HR,
    RIDE_POWER_HR,
    RUN_HR,
    SWIM_PACE,
    UNTOLD,
    MarkerSettings,
    TileRule,
)
from trailden_engine.sports import is_e_bike
from trailden_engine.version import ENGINE_VERSION

# Why a workout has no marker of a kind (fixed codes).
NO_HEART_RATE = "no_heart_rate"
CADENCE_LOCK = "cadence_lock"  # the wrist sensor followed the step rate
NO_OUTPUT = "no_output"  # no speed, no power, no lengths
INDOOR = "indoor"  # a treadmill's speed
CUT = "cut"  # a car or a lift was cut out of it
NO_ALTITUDE = "no_altitude"
NO_STEADY_STRETCH = "no_steady_stretch"  # too short, too many stops, or never steady
HAS_POWER = "has_power"  # a ride with power has the better marker
TOO_HILLY = "too_hilly"
MISCOUNTED = "miscounted"  # a pool swim whose watch lost count of the lengths
MIXED_STROKES = "mixed_strokes"  # a pool swim without enough lengths of any one stroke
E_BIKE = "e_bike"
TOO_HIGH = "too_high"  # its steady stretches were all in thin air
BY_HAND = "by_hand"  # typed in, without a file (``by_hand``)
NOT_READ = "not_read"  # its file could not be read once more, so what only the file says isn't known
REASONS: tuple[str, ...] = (NO_HEART_RATE, CADENCE_LOCK, NO_OUTPUT, INDOOR, CUT, NO_ALTITUDE,
                            NO_STEADY_STRETCH, HAS_POWER, TOO_HILLY, MISCOUNTED, MIXED_STROKES, E_BIKE,
                            TOO_HIGH, BY_HAND, NOT_READ)

# The conditions a marker may carry (``Marker.conditions``).
EFFORT = "effort"  # how hard, against a fixed middle effort (0.1: about 10 % harder)
HILLS = "hills"  # run: mean |ln(grade-adjusted speed / speed)|; climbs: mean grade
LATE = "late"  # how far into the workout the tiles were, in 10 minutes from a fixed point
INSIDE = "indoor"  # 1 indoors, else 0
REPEAT = "repeat"  # swim: ln(mean metres swum without a rest / 100)
REST = "rest"  # swim: the share of the time spent at the wall, over a fifth
LONG = "long"  # swim: ln(metres swum / 1500)
CONDITIONS: tuple[str, ...] = (EFFORT, HILLS, LATE, INSIDE, REPEAT, REST, LONG)

_G = 9.81
SWIM_TOP_MPS = 2.5  # as in ``load.grade``: a faster length is a turn counted twice


@dataclass(frozen=True, repr=False)
class Marker:
    """One marker of one workout."""

    kind: str
    value: float  # ln(output) - ln(heart rate - base); swim: ln(speed)
    output: float  # the mean output: m/s (run, swim), W (ride_power_hr), W per kg (climbs)
    heart_rate: float | None  # the mean heart rate of the same tiles
    minutes: float  # how much of the workout it rests on
    noise: float  # 1 = as sure as this kind gets; 1.5 = its scatter is taken 1.5 times as wide
    conditions: dict[str, float]
    group: str = ""  # swim: pool length and stroke. Workouts of two groups are never compared

    def __post_init__(self) -> None:
        expect(self.kind in KINDS and isinstance(self.group, str) and len(self.group) <= 32
               and all(is_number(v) for v in (self.value, self.output, self.minutes,
                                                                 self.noise))
               and self.output > 0 and self.minutes > 0 and self.noise > 0
               and (self.heart_rate is None or is_number(self.heart_rate))
               and isinstance(self.conditions, dict)
               and all(k in CONDITIONS and is_number(v) for k, v in self.conditions.items()), Stage.PROGRESS)

    def __repr__(self) -> str:  # never a value
        return f"Marker({self.kind})"

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "value": finite(self.value), "output": finite(self.output),
                "heart_rate": finite(self.heart_rate), "minutes": finite(self.minutes),
                "noise": finite(self.noise),
                "conditions": {k: finite(v) for k, v in sorted(self.conditions.items())}, "group": self.group}

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> Marker:
        rate = data["heart_rate"]
        return Marker(req_str(data["kind"]), req_float(data["value"]), req_float(data["output"]),
                      None if rate is None else req_float(rate), req_float(data["minutes"]),
                      req_float(data["noise"]),
                      {req_str(k): req_float(v) for k, v in data["conditions"].items()},
                      req_str(data["group"]))


@dataclass(frozen=True, repr=False)
class ActivityMarkers:
    """What one workout gives to the progress model. Stored per workout; all the model reads."""

    start: datetime  # aware, UTC
    utc_offset_min: int | None
    family: str
    sensor: str  # which watch and which heart-rate sensor, as an opaque word (``sensor_key``)
    markers: tuple[Marker, ...]
    reasons: dict[str, str]  # by kind: why this workout has no such marker
    engine_version: str = ENGINE_VERSION
    settings_version: str = field(default_factory=lambda: MarkerSettings().version())
    # A ride with power: the word of its power meter (``Activity.power_meter``), or ``?`` when the file has
    # watts and doesn't name the meter. Else empty.
    meter: str = ""

    def __post_init__(self) -> None:
        expect(is_aware(self.start) and (self.utc_offset_min is None or is_whole(self.utc_offset_min))
               and self.family in FAMILIES and isinstance(self.sensor, str) and 0 < len(self.sensor) <= 32
               and isinstance(self.markers, tuple) and all(isinstance(m, Marker) for m in self.markers)
               and len({m.kind for m in self.markers}) == len(self.markers)
               and isinstance(self.reasons, dict)
               and all(k in KINDS and v in REASONS for k, v in self.reasons.items())
               and isinstance(self.engine_version, str) and isinstance(self.settings_version, str)
               and isinstance(self.meter, str) and len(self.meter) <= 32,
               Stage.PROGRESS)

    def __repr__(self) -> str:  # never a value, a day or the sensor
        return f"ActivityMarkers({self.family}, markers={len(self.markers)}, reasons={len(self.reasons)})"

    def marker(self, kind: str) -> Marker | None:
        for found in self.markers:
            if found.kind == kind:
                return found
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"start": iso(self.start), "utc_offset_min": self.utc_offset_min, "family": self.family,
                "sensor": self.sensor, "markers": [m.to_dict() for m in self.markers],
                "reasons": dict(sorted(self.reasons.items())), "engine_version": self.engine_version,
                "settings_version": self.settings_version, "meter": self.meter}

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> ActivityMarkers:
        offset = data["utc_offset_min"]
        return ActivityMarkers(
            start=parse_iso(data["start"], Stage.PROGRESS),
            utc_offset_min=None if offset is None else req_int(offset),
            family=req_str(data["family"]), sensor=req_str(data["sensor"]),
            markers=tuple(Marker.from_dict(m) for m in data["markers"]),
            reasons={req_str(k): req_str(v) for k, v in data["reasons"].items()},
            engine_version=req_str(data["engine_version"]),
            settings_version=req_str(data["settings_version"]), meter=req_str(data["meter"]))


@guard(Stage.PROGRESS)
def sensor_key(activity: Activity) -> str:
    """Which watch, and which heart-rate sensor, measured this workout: an opaque word of 16 letters, the same
    for every workout of the same pair, with a ``?`` at its end when the file doesn't name the watch (a GPX
    file) or doesn't say what measured the heart rate: then a change of sensor can go unnoticed, and the model
    looks for one. It holds no name and no number that can be read back; still, it belongs in the database
    only, never in a report."""
    expect(isinstance(activity, Activity), Stage.PROGRESS)
    who = activity.identity
    named = who.serial_number is not None or who.product is not None
    told = f"{who.manufacturer}|{who.product}|{who.serial_number}|{activity.hr_sensor}"
    return hashlib.sha256(told.encode()).hexdigest()[:16] + (
        "" if named and activity.hr_sensor is not None else UNTOLD)


# ---------------------------------------------------------------- steady tiles


@dataclass(frozen=True, repr=False)
class _Tiles:
    output: FloatArray  # the mean output of each tile
    heart_rate: FloatArray
    minute: FloatArray  # training minutes before the middle of each tile
    start: Any  # the first second of each tile on the grid
    seconds: int  # of one tile


def _means(csum: FloatArray, count: FloatArray, start: Any, length: int, need: float) -> FloatArray:
    """The mean over ``length`` seconds from each start; NaN when under ``need`` of them have a value."""
    known = count[start + length] - count[start]
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = (csum[start + length] - csum[start]) / known
        out: FloatArray = np.where(known >= need * length, mean, np.nan)
    return out


def _cum(values: FloatArray) -> tuple[FloatArray, FloatArray]:
    good = np.isfinite(values)
    return (np.concatenate(([0.0], np.cumsum(np.where(good, values, 0.0)))),
            np.concatenate(([0.0], np.cumsum(good, dtype=np.float64))))


def _undisturbed(active: BoolArray, moving: BoolArray, rule: TileRule) -> BoolArray:
    """Seconds that are training, moving, and not within ``settle_s`` after a stop of over ``stop_s``."""
    n = int(active.shape[0])
    still = ~(active & moving)
    edges = np.flatnonzero(np.diff(np.concatenate(([False], still, [False])).astype(np.int8)))
    bad = np.zeros(n + 1, dtype=np.int64)
    for a, b in zip(edges[::2], edges[1::2], strict=True):
        if b - a > rule.stop_s:
            bad[a] += 1
            bad[min(b + rule.settle_s, n)] -= 1
    out: BoolArray = np.cumsum(bad)[:n] == 0
    return out


def steady_tiles(output: FloatArray, hr: FloatArray, active: BoolArray, moving: BoolArray,
                 rule: TileRule) -> _Tiles | None:
    """The steady stretches of a workout (the module text), at most one per ``tile_s`` seconds."""
    n = int(output.shape[0])
    clock = np.cumsum(active)
    span = rule.lead_s + rule.tile_s + rule.lag_s
    starts = np.arange(rule.lead_s, n - rule.tile_s - rule.lag_s + 1, rule.step_s)
    if n < span or starts.shape[0] == 0:
        return None
    middle = starts + rule.tile_s // 2
    starts = starts[(clock[starts] >= rule.warm_up_s) & (clock[middle] <= rule.until_s)]
    if starts.shape[0] == 0:
        return None
    calm = np.concatenate(([0], np.cumsum(~_undisturbed(active, moving, rule))))
    starts = starts[calm[starts + rule.tile_s] - calm[starts - rule.lead_s] == 0]
    if starts.shape[0] == 0:
        return None
    x_sum, x_count = _cum(output)
    h_sum, h_count = _cum(hr)
    mean = _means(x_sum, x_count, starts, rule.tile_s, 0.9)
    rate = _means(h_sum, h_count, starts + rule.lag_s, rule.tile_s, 0.9)
    parts = np.stack([_means(x_sum, x_count, starts + at, rule.part_s, 0.8)
                      for at in range(-rule.lead_s, rule.tile_s, rule.part_s)])
    with np.errstate(invalid="ignore"):
        ok = (np.isfinite(mean) & (mean > 0) & np.isfinite(rate) & np.isfinite(parts).all(axis=0)
              & (parts.max(axis=0) - parts.min(axis=0) <= rule.spread * mean))
    picked: list[int] = []
    free = -1
    for i in np.flatnonzero(ok).tolist():
        if starts[i] >= free:
            picked.append(i)
            free = int(starts[i]) + rule.tile_s
    if len(picked) < rule.min_tiles:
        return None
    at = np.asarray(picked)
    return _Tiles(mean[at], rate[at], clock[starts[at] + rule.tile_s // 2] / 60.0, starts[at], rule.tile_s)


def _marker(kind: str, tiles: _Tiles, s: MarkerSettings, conditions: dict[str, float],
            noise: float = 1.0) -> Marker | None:
    base, middle_out, middle_hr = s.base[kind], s.middle_output[kind], s.middle_hr[kind]
    if bool((tiles.heart_rate < base + s.min_over_base).any()):
        keep = tiles.heart_rate >= base + s.min_over_base
        if int(keep.sum()) < s.tiles[kind].min_tiles:
            return None
        tiles = _Tiles(tiles.output[keep], tiles.heart_rate[keep], tiles.minute[keep], tiles.start[keep],
                       tiles.seconds)
    out, over = np.log(tiles.output), np.log(tiles.heart_rate - base)
    effort = 0.5 * (float(out.mean()) - math.log(middle_out)
                    + float(over.mean()) - math.log(middle_hr - base))
    count = int(tiles.output.shape[0])
    return Marker(
        kind=kind, value=float((out - over).mean()), output=float(np.exp(out.mean())),
        heart_rate=float(tiles.heart_rate.mean()), minutes=count * tiles.seconds / 60.0,
        noise=float(noise * math.sqrt(1.0 + s.few_tiles / count)),
        conditions={EFFORT: effort, LATE: (float(tiles.minute.mean()) - s.middle_minute) / 10.0,
                    **conditions})


def _on_tiles(values: FloatArray, tiles: _Tiles) -> FloatArray:
    total, count = _cum(values)
    return _means(total, count, tiles.start, tiles.seconds, 0.5)


def _tiles_below(output: FloatArray, activity: Activity, p: PreparedActivity, moving: BoolArray, kind: str,
                 s: MarkerSettings) -> _Tiles | str:
    """The steady stretches under ``high_m``, or why there are none."""
    assert p.hr is not None
    rule = s.tiles[kind]
    altitude = None if p.indoor else activity.streams.channels.get("altitude")  # indoors it is a made-up one
    if altitude is None:
        return steady_tiles(output, p.hr, p.active, moving, rule) or NO_STEADY_STRETCH
    with np.errstate(invalid="ignore"):
        high = altitude > s.high_m
    tiles = steady_tiles(np.where(high, np.nan, output), p.hr, p.active, moving, rule)
    if tiles is None and bool(high.any()) and steady_tiles(output, p.hr, p.active, moving, rule) is not None:
        return TOO_HIGH
    return tiles or NO_STEADY_STRETCH


# ---------------------------------------------------------------- the kinds


def _run(activity: Activity, p: PreparedActivity, s: MarkerSettings) -> Marker | str:
    if p.indoor:
        return INDOOR
    if p.implausible_speed or p.implausible_climb:
        return CUT
    if p.gas is None or p.speed is None:
        return NO_OUTPUT
    if p.hr is None:
        return NO_HEART_RATE
    if p.cadence_lock:
        return CADENCE_LOCK
    with np.errstate(invalid="ignore", divide="ignore"):
        moving: BoolArray = ~(p.speed < s.run_min_mps)
        tilt = np.abs(np.log(np.where(p.speed > 0.5, p.gas / p.speed, np.nan)))
    tiles = _tiles_below(p.gas, activity, p, moving, RUN_HR, s)
    if isinstance(tiles, str):
        return tiles
    hills = float(np.nanmean(_on_tiles(tilt, tiles)))
    if not math.isfinite(hills) or hills > s.run_max_hills:
        return TOO_HILLY
    noise = s.no_altitude_noise if p.grade_source != "altitude" else (
        s.gpx_altitude_noise if p.altitude_from_gpx else 1.0)
    return _marker(RUN_HR, tiles, s, {HILLS: hills}, noise) or NO_STEADY_STRETCH


def _ride_power(activity: Activity, p: PreparedActivity, s: MarkerSettings) -> Marker | str:
    if p.power is None:
        return NO_OUTPUT
    if p.hr is None:
        return NO_HEART_RATE
    moving: BoolArray = np.ones(p.active.shape[0], dtype=bool)
    tiles = _tiles_below(p.power, activity, p, moving, RIDE_POWER_HR, s)
    if isinstance(tiles, str):
        return tiles
    return _marker(RIDE_POWER_HR, tiles, s, {INSIDE: float(p.indoor)}) or NO_STEADY_STRETCH


def walking_cost(grade: FloatArray) -> FloatArray:
    """The cost of walking on a slope, J per kg per metre (Minetti et al. 2002), for -0.45 to 0.45."""
    i = np.clip(grade, -0.45, 0.45)
    out: FloatArray = ((((280.5 * i - 58.7) * i - 76.8) * i + 51.9) * i + 19.6) * i + 2.5
    return out


@dataclass(frozen=True, repr=False)
class Ground:
    """A workout on foot or by bike, second by second, from its height and its distance."""

    output: FloatArray  # what moving costs there, uphill and down (W per kg)
    grade: FloatArray
    along: FloatArray  # metres since the start
    height: FloatArray


def climb_ground(kind: str, altitude: FloatArray, p: PreparedActivity, s: MarkerSettings) -> Ground | None:
    """None: the file has a height for less than a minute. ``p`` has its steps."""
    assert p.steps is not None
    n = int(p.active.shape[0])
    known = np.flatnonzero(p.active & np.isfinite(altitude))
    if known.shape[0] < 60:
        return None
    height = smooth_centered(np.interp(np.arange(n), known, altitude[known]), 7)
    along = distance_from_steps(p.steps)
    # The output of a second comes from the height and the distance gained over the minute around it.
    lo, hi = np.maximum(np.arange(n) - 30, 0), np.minimum(np.arange(n) + 30, n - 1)
    run_m, rise_m = along[hi] - along[lo], height[hi] - height[lo]
    seconds = (hi - lo).astype(np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        grade = np.where(run_m > 5.0, rise_m / run_m, 0.0)
        speed = run_m / seconds
        if kind == HIKE_CLIMB_HR:
            output = speed * walking_cost(grade)
        else:
            drag = 0.5 * s.air_drag * speed**3 / s.ride_mass_kg
            output = _G * (grade + s.rolling) * speed + drag
    return Ground(output, grade, along, height)


def _whole_stretches(ground: Ground, altitude: FloatArray, p: PreparedActivity,
                     s: MarkerSettings) -> tuple[_Tiles, FloatArray] | str:
    """A hike's stretches as they are (``WholeRule``), each with its grade as a whole; or why none."""
    assert p.hr is not None
    assert p.speed is not None
    rule = s.hike
    n = int(p.active.shape[0])
    clock = np.cumsum(p.active)
    starts = np.arange(0, n - rule.length_s - rule.lag_s + 1, rule.step_s)
    middle = starts + rule.length_s // 2
    starts = starts[(clock[starts] >= rule.warm_up_s) & (clock[middle] <= rule.until_s)]
    if starts.shape[0] == 0:
        return NO_STEADY_STRETCH
    with np.errstate(invalid="ignore"):
        going = p.active & (p.speed >= s.climb_min_mps[HIKE_CLIMB_HR])
        high = altitude > s.high_m
    ends = starts + rule.length_s
    moved = np.concatenate(([0], np.cumsum(going)))
    above = np.concatenate(([0], np.cumsum(high)))
    # A second's output is that of the minute around it, so a stop is in it already: never take it out twice.
    # Going down costs nothing here.
    mean = _means(*_cum(np.maximum(ground.output, 0.0)), starts, rule.length_s, 0.9)
    rate = _means(*_cum(p.hr), starts + rule.lag_s, rule.length_s, 0.75)
    run_m = ground.along[ends - 1] - ground.along[starts]
    rise_m = ground.height[ends - 1] - ground.height[starts]
    low, steep = s.climb_grade[HIKE_CLIMB_HR]
    with np.errstate(invalid="ignore", divide="ignore"):
        grade = np.where(run_m > 0.0, rise_m / run_m, np.nan)
        ok = (np.isfinite(mean) & (mean > 0) & np.isfinite(rate) & (grade >= low) & (grade <= steep)
              & (moved[ends] - moved[starts] >= (1 - rule.still) * rule.length_s))

    def picked(those: BoolArray) -> Any:
        found: list[int] = []
        free = -1
        for i in np.flatnonzero(those).tolist():
            if starts[i] >= free:
                found.append(i)
                free = int(ends[i])
        return np.asarray(found, dtype=np.int64)

    at = picked(ok & (above[ends] == above[starts]))
    at = at[rate[at] >= s.base[HIKE_CLIMB_HR] + s.min_over_base]
    if at.shape[0] < rule.fewest:
        thin = bool(high.any()) and picked(ok).shape[0] >= rule.fewest
        return TOO_HIGH if thin else NO_STEADY_STRETCH
    return _Tiles(mean[at], rate[at], clock[starts[at] + rule.length_s // 2] / 60.0, starts[at],
                  rule.length_s), grade[at]


def _climb(kind: str, activity: Activity, p: PreparedActivity, s: MarkerSettings) -> Marker | str:
    if p.indoor:
        return INDOOR
    if p.implausible_speed or p.implausible_climb:
        return CUT
    if p.hr is None:
        return NO_HEART_RATE
    altitude = activity.streams.channels.get("altitude")
    if altitude is None or not bool(np.isfinite(altitude[p.active]).any()):
        return NO_ALTITUDE
    if p.steps is None or p.speed is None or not bool(np.isfinite(p.steps).any()):
        return NO_OUTPUT
    ground = climb_ground(kind, altitude, p, s)
    if ground is None:
        return NO_ALTITUDE
    noise = s.gpx_altitude_noise if p.altitude_from_gpx else 1.0
    if kind == HIKE_CLIMB_HR:
        found = _whole_stretches(ground, altitude, p, s)
        if isinstance(found, str):
            return found
        return _marker(kind, found[0], s, {HILLS: float(found[1].mean())}, noise) or NO_STEADY_STRETCH
    output, grade = ground.output, ground.grade
    with np.errstate(invalid="ignore", divide="ignore"):
        low, high = s.climb_grade[kind]
        output = np.where(p.active & (grade >= low) & (grade <= high) & (output > 0), output, np.nan)
        moving: BoolArray = ~(p.speed < s.climb_min_mps[kind])
    tiles = _tiles_below(output, activity, p, moving, kind, s)
    if isinstance(tiles, str):
        return tiles
    return _marker(kind, tiles, s, {HILLS: float(np.nanmean(_on_tiles(grade, tiles)))}, noise) \
        or NO_STEADY_STRETCH


def _swim(activity: Activity, p: PreparedActivity, s: MarkerSettings) -> Marker | str:
    pool = activity.streams.pool
    if not p.indoor or not isinstance(pool, PoolSwim):
        return NO_OUTPUT
    times: list[float] = []
    strokes: list[str | None] = []
    repeats, current, rested, pending = [], 0, 0.0, 0.0
    for length in pool.lengths:
        own = length.timer_s if length.timer_s else length.elapsed_s
        if length.active and own is not None and math.isfinite(own) and own > 0:
            times.append(float(own))
            strokes.append(length.stroke)
            current += 1
            rested, pending = rested + pending, 0.0  # a rest counts only between two lengths
        elif not length.active and math.isfinite(length.elapsed_s or 0.0):
            rest = max(length.elapsed_s or 0.0, 0.0)
            pending += rest if times else 0.0
            if rest >= s.swim_rest_s and current:
                repeats.append(current)
                current = 0
    if current:
        repeats.append(current)
    if len(times) * pool.pool_m < s.swim_min_m or len(times) < s.swim_min_lengths:
        return NO_STEADY_STRETCH
    stroke = _stroke(strokes, s)
    if stroke is None:
        return MIXED_STROKES
    read = np.asarray([t for t, was in zip(times[s.swim_skip_lengths:], strokes[s.swim_skip_lengths:],
                                           strict=True) if stroke in (UNTOLD, was)])
    middle = float(np.median(read))
    good = read[(read < s.swim_missed * middle) & (read > s.swim_doubled * middle)
                & (pool.pool_m <= SWIM_TOP_MPS * read)]
    if good.shape[0] < (1 - s.swim_miscounted) * read.shape[0]:
        return MISCOUNTED
    speed = pool.pool_m / float(np.median(good))
    # How long the repeat was that a typical length was part of.
    mean_repeat = float(np.average(repeats, weights=repeats)) * pool.pool_m
    return Marker(kind=SWIM_PACE, value=math.log(speed), output=speed, heart_rate=None,
                  minutes=float(good.sum()) / 60.0, noise=math.sqrt(1.0 + s.swim_few_lengths / good.shape[0]),
                  conditions={REPEAT: math.log(min(mean_repeat, 2000.0) / 100.0),
                              REST: min(rested / (rested + sum(times)), 0.8) - 0.2,
                              LONG: math.log(len(times) * pool.pool_m / 1500.0)},
                  group=f"{pool.pool_m:.2f}|{stroke}")


# Read when it is the stroke of the swim, in this order when two are as frequent.
_ONE_STROKE = (CRAWL, "breaststroke", "backstroke", "butterfly")


def _stroke(strokes: list[str | None], s: MarkerSettings) -> str | None:
    """The stroke whose lengths are read (the module's text); ``?``: the file names none; None: too few
    lengths of any."""
    if sum(stroke is not None for stroke in strokes) < s.swim_named * len(strokes):
        return UNTOLD
    after = strokes[s.swim_skip_lengths:]
    if after.count(CRAWL) >= s.swim_min_read:
        return CRAWL
    most = max(_ONE_STROKE, key=after.count)
    return most if after.count(most) >= s.swim_min_read else None


@guard(Stage.PROGRESS)
def markers_of(activity: Activity, settings: MarkerSettings | None = None, *,
               prepared: PreparedActivity | None = None, sensor: str | None = None,
               meter: str | None = None) -> ActivityMarkers:
    """The markers of one workout. ``prepared`` is the activity's own, when the caller has made it already.
    ``sensor`` is the word of ``sensor_key`` and ``meter`` that of ``Activity.power_meter``, when the caller
    keeps its own (an activity made from stored streams doesn't know them). Never changes the activity."""
    expect(isinstance(activity, Activity) and (settings is None or isinstance(settings, MarkerSettings))
           and (prepared is None or isinstance(prepared, PreparedActivity))
           and (sensor is None or isinstance(sensor, str)) and (meter is None or isinstance(meter, str)),
           Stage.PROGRESS)
    s = settings or MarkerSettings()
    p = prepared if prepared is not None else prepare_activity(activity)
    expect(p.family == activity.sport_family and p.active.shape[0] == activity.streams.active.shape[0],
           Stage.PROGRESS)
    found: list[Marker] = []
    reasons: dict[str, str] = {}
    for kind in KINDS:
        if KIND_FAMILY[kind] != p.family:
            continue
        made: Marker | str
        if kind == RUN_HR:
            made = _run(activity, p, s)
        elif KIND_FAMILY[kind] == "ride" and is_e_bike(activity.sport, activity.sub_sport):
            made = E_BIKE
        elif kind == RIDE_POWER_HR:
            made = _ride_power(activity, p, s)
        elif kind == SWIM_PACE:
            made = _swim(activity, p, s)
        elif kind == RIDE_CLIMB_HR and p.power is not None:
            made = HAS_POWER
        else:
            made = _climb(kind, activity, p, s)
        if isinstance(made, Marker):
            found.append(made)
        else:
            reasons[kind] = made
    return ActivityMarkers(start=p.start, utc_offset_min=p.utc_offset_min, family=p.family,
                           sensor=sensor if sensor is not None else sensor_key(activity),
                           markers=tuple(found), reasons=reasons, engine_version=ENGINE_VERSION,
                           settings_version=s.version(),
                           meter="" if p.power is None or p.family != "ride"
                           else meter or activity.power_meter or UNTOLD)


@guard(Stage.PROGRESS)
def by_hand(start: datetime, utc_offset_min: int | None, family: str,
            settings: MarkerSettings | None = None) -> ActivityMarkers:
    """A workout without a file. It has no marker, but it was training: without it a stretch of such workouts
    would look like a break."""
    kinds = [k for k in KINDS if KIND_FAMILY[k] == family]
    return ActivityMarkers(start=start, utc_offset_min=utc_offset_min, family=family, sensor=UNTOLD,
                           markers=(), reasons=dict.fromkeys(kinds, BY_HAND),
                           settings_version=(settings or MarkerSettings()).version())


@guard(Stage.PROGRESS)
def as_e_bike(markers: ActivityMarkers) -> ActivityMarkers:
    """The same ride when a source's list says it was on an electric bike and the file doesn't: training, and
    nothing to compare. Another sport stays as it is."""
    expect(isinstance(markers, ActivityMarkers), Stage.PROGRESS)
    if markers.family != "ride":
        return markers
    return replace(markers, markers=(), reasons={k: E_BIKE for k in KINDS if KIND_FAMILY[k] == "ride"})
