"""Stage A: what one activity gives to the records. Worked out once per activity, from its 1 Hz streams.

``efforts_of(activity)`` returns an ``ActivityEfforts``: the activity's best efforts by distance, its best
efforts by duration (copied from its mean-maximal curves, never worked out a second way), and its own
totals (distance, moving time, climbing). It is small and plain, and it is all that stage B (records, ranks,
streaks, totals: ``history.py``, ``streaks.py``, ``totals.py``) ever reads. Stage B never sees a stream.

**Best effort by distance:** the shortest time in which the activity covers a distance (1 km, 5 km ...) in
one continuous stretch.

- **Elapsed time, not moving time** (our choice). The clock of a stretch runs through every pause inside it,
  as a race clock does: a 5 km with a two-minute stop at a crossing took two minutes longer. The curves use
  the same rule (a window is consecutive seconds of the wall clock). With moving time, two halves of a
  kilometre run flat out with a rest in between would be a "record" kilometre nobody ran.
- **The distance is the cleaned one** of step 5a (``PreparedActivity.steps``): the metres moved in each
  training second, after a stray GPS point was dropped and a stretch too fast for the sport (a car), or a
  lift, was cut out. A dropped, cut, paused or unknown second adds **no metres, and its time still counts**.
  So whatever the cleaning touches can only make an effort slower, never faster.
- **Exact, not sampled.** Within a second the speed is taken as constant, so the distance is a straight line
  between two seconds. The shortest stretch then always starts or ends on a whole second (between two
  seconds the stretch's time changes in a straight line, so its minimum is at an end). Both cases are tried
  for every second, and the other end is found inside its second by a straight line. A tie goes to the
  earliest stretch.
- **A pool swim with lengths** (an indoor swim whose file has ``length`` messages and names a pool length:
  ``trailden_engine.pool``) is measured in whole lengths, on two clocks. A distance takes whole active lengths
  in a row. The effort's **value is swim time**: the fastest such run, its lengths' own timer times added up,
  the rests at the wall left out (Ákos, 14 Dec: pool records use swim time). Next to it, ``race_s``, the
  **race clock**: the fastest such run from the start of its first length to the end of its last, the rests
  in (it may be another run); None when the file doesn't say when its lengths were swum. Its distance is the
  active lengths times the pool's length. No other effort has a race clock of its own: its value is one.
- **A pool swim without lengths** (an indoor swim of a file that has none, or names no pool length) is the
  one place the uncleaned distance is used: a pool watch often writes
  the distance once per length, so it stands still and then gains 25 m in one second, which the cleaning
  drops as too fast. Such a jump is **spread evenly over the seconds since the distance last moved** (the
  length, and the rest at the wall before it, which the file doesn't show). That can only read slow: taken
  as written, a window could catch four jumps in the time of three lengths.

**Totals of the activity.** Distance: the sum of the same metres (so a car drive is not in it). Moving time:
the training seconds (timer running, and not cut). Climbing: the summary's rule (a change counts once it is
2 m from the last turning point) on the 1 Hz altitude of the training seconds, started again after every cut
stretch, so the height a lift or a car gained is not climbed.

Nothing is left out here: an indoor ride or a run with a car drive in it still gets its efforts. Whether
they may set a record is stage B's rule, and the flags it needs (``indoor``, ``cut``, ``gpx_altitude``) are
kept on the result.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.curves import (
    CHANNEL_GAS,
    CHANNEL_POWER,
    CHANNEL_SWIM,
    PACE_EXCLUDED_CLIMB,
    PACE_EXCLUDED_IMPLAUSIBLE,
    ActivityCurves,
    curves_of,
)
from trailden_engine.load.grade import checked_speed, top_speed_for
from trailden_engine.load.prepare import PreparedActivity, prepare_activity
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
from trailden_engine.model import Activity, BoolArray, FloatArray, PoolSwim
from trailden_engine.pool import distance_m as pool_distance_m
from trailden_engine.pool import is_laid, length_effort, swim_s
from trailden_engine.summary import ASCENT_THRESHOLD_M
from trailden_engine.version import ENGINE_VERSION

KIND_DISTANCE = "distance"
KIND_DURATION = "duration"

# The standard distances per sport family, in metres (settings; the plan names none of them).
DEFAULT_DISTANCES: dict[str, tuple[tuple[str, float], ...]] = {
    "run": (("400m", 400.0), ("1k", 1000.0), ("1mile", 1609.344), ("5k", 5000.0), ("10k", 10000.0),
            ("half_marathon", 21097.5), ("marathon", 42195.0)),
    "ride": (("10k", 10000.0), ("20k", 20000.0), ("40k", 40000.0), ("50k", 50000.0), ("100k", 100000.0)),
    "swim": (("100m", 100.0), ("200m", 200.0), ("400m", 400.0), ("800m", 800.0), ("1500m", 1500.0)),
    "walk_hike": (("1k", 1000.0), ("5k", 5000.0), ("10k", 10000.0)),
}
# Which curve gives a family's best efforts by duration (named in the brief).
DEFAULT_DURATION_CHANNELS: dict[str, str] = {"ride": CHANNEL_POWER, "run": CHANNEL_GAS, "swim": CHANNEL_SWIM}
DURATION_CHANNELS: tuple[str, ...] = (CHANNEL_POWER, CHANNEL_GAS, CHANNEL_SWIM)

# A distance is covered when the activity comes within this of it: rounding in a sum of thousands of steps
# must not make a 400 m repeat recorded as exactly 400 m read as 399.9999999 m and be missed.
DISTANCE_TOLERANCE_M = 1e-6
TIE_TOLERANCE_S = 1e-9  # two stretches whose times differ by less are the same time: the earliest is taken

SETTINGS_NAME = "best-efforts"
VERSION_MAX = 32  # as wide as the web app's version columns
_HASH_MIN, _HASH_MAX = 8, 16
_NAME = re.compile(r"[a-z0-9_]{1,24}")


def versioned(told: Mapping[str, Any], stage: Stage = Stage.RECORDS) -> str:
    """The engine's version and a short hash of some settings, at most 32 characters (as the fitness
    model's ``model_version``): results made with other settings can be told apart."""
    digest = hashlib.sha256(json.dumps(told, sort_keys=True, separators=(",", ":"),
                                       allow_nan=False).encode()).hexdigest()
    room = min(_HASH_MAX, VERSION_MAX - len(ENGINE_VERSION) - 1)
    if room < _HASH_MIN:  # an engine version too long to leave room for the hash: ours to fix
        raise EngineError(ErrorCode.INTERNAL, stage)
    return f"{ENGINE_VERSION}+{digest[:room]}"


def distance_code(name: str) -> str:
    """The effort code of a standard distance: ``distance:5k``."""
    expect(isinstance(name, str) and _NAME.fullmatch(name), Stage.RECORDS)
    return f"{KIND_DISTANCE}:{name}"


def duration_code(channel: str, seconds: int) -> str:
    """The effort code of a best average over a duration: ``duration:power:300``."""
    expect(channel in DURATION_CHANNELS and is_whole(seconds) and seconds > 0, Stage.RECORDS)
    return f"{KIND_DURATION}:{channel}:{seconds}"


@dataclass(frozen=True)
class EffortSettings:
    """Which efforts an activity is asked for. Changing one changes ``version()``."""

    distances: dict[str, tuple[tuple[str, float], ...]] = field(
        default_factory=lambda: dict(DEFAULT_DISTANCES))  # by family: (name, metres), shortest first
    duration_channels: dict[str, str] = field(
        default_factory=lambda: dict(DEFAULT_DURATION_CHANNELS))  # by family: the curve its efforts are from

    def __post_init__(self) -> None:
        expect(isinstance(self.distances, dict) and isinstance(self.duration_channels, dict), Stage.RECORDS)
        for family, table in self.distances.items():
            expect(family in FAMILIES and isinstance(table, tuple), Stage.RECORDS)
            names: list[str] = []
            for entry in table:
                expect(isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[0], str)
                       and _NAME.fullmatch(entry[0]) and is_number(entry[1]) and entry[1] > 0, Stage.RECORDS)
                names.append(entry[0])
            expect(len(set(names)) == len(names), Stage.RECORDS)
        for family, channel in self.duration_channels.items():
            expect(family in FAMILIES and channel in DURATION_CHANNELS, Stage.RECORDS)

    def to_dict(self) -> dict[str, Any]:
        return {
            "distances": {family: [[name, float(metres)] for name, metres in table]
                          for family, table in sorted(self.distances.items())},
            "duration_channels": dict(sorted(self.duration_channels.items())),
        }

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> EffortSettings:
        return EffortSettings(
            distances={req_str(family): tuple((req_str(name), req_float(metres)) for name, metres in table)
                       for family, table in data["distances"].items()},
            duration_channels={req_str(family): req_str(channel)
                               for family, channel in data["duration_channels"].items()})

    def version(self) -> str:
        """What every stage-A result stores: the engine's version and a short hash of these settings."""
        return versioned({"model": SETTINGS_NAME, **self.to_dict()})


@dataclass(frozen=True)
class Effort:
    """One best effort of one activity.

    ``value`` is the **time in seconds** of a distance effort (lower is better), and the best average of a
    duration effort in its curve's unit (W or m/s; higher is better). ``start_s`` is where its stretch
    starts, in seconds after the first second of the activity's grid (a distance effort can start inside a
    second; 0 for a pool swim whose file doesn't say when its lengths were swum).

    ``race_s``: only a distance effort of a pool swim with lengths has one (the module text). Its ``value``
    is swim time (the rests at the wall left out); ``race_s`` is the race clock's time for the same distance
    (the rests in), which may come from another run of lengths. None: every other effort, and a pool swim
    whose file doesn't say when its lengths were swum."""

    code: str  # ``distance:<name>`` or ``duration:<channel>:<seconds>``
    value: float
    start_s: float
    race_s: float | None = None

    def __post_init__(self) -> None:
        expect(isinstance(self.code, str) and effort_kind(self.code) is not None
               and is_number(self.value) and self.value > 0
               and is_number(self.start_s) and self.start_s >= 0
               and (self.race_s is None or (effort_kind(self.code) == KIND_DISTANCE
                                            and is_number(self.race_s) and self.race_s > 0)), Stage.RECORDS)


def effort_kind(code: object) -> str | None:
    """``distance`` or ``duration`` for a well-formed effort code, else None."""
    if not isinstance(code, str):
        return None
    parts = code.split(":")
    if len(parts) == 2 and parts[0] == KIND_DISTANCE and _NAME.fullmatch(parts[1]):
        return KIND_DISTANCE
    if (len(parts) == 3 and parts[0] == KIND_DURATION and parts[1] in DURATION_CHANNELS
            and parts[2].isascii() and parts[2].isdigit() and not parts[2].startswith("0")):
        return KIND_DURATION
    return None


def duration_channel(code: str) -> str | None:
    """The curve a duration effort came from; None for any other code."""
    return code.split(":")[1] if effort_kind(code) == KIND_DURATION else None


@dataclass(frozen=True)
class ActivityEfforts:
    """What one activity gives to the records (stage A). Stored per activity; all that stage B reads.

    The offset is the watch's (``Activity.utc_offset_min``): it says which local day the activity belongs
    to. It is kept here as it is in the curves: stored, never pasted."""

    start: datetime  # the activity's start instant (aware, UTC)
    utc_offset_min: int | None
    family: str
    indoor: bool
    cut: str | None  # "implausible_speed" / "implausible_climb": a stretch was cut out of the training time
    gpx_altitude: bool  # the grade came from GPS height: grade-adjusted speed reads a little fast
    distance_source: str  # the summary's: "device", "gps", "lengths" or "none"
    distance_m: float | None  # the cleaned distance; None: the activity has no distance
    moving_s: int  # training seconds: timer running, and not cut (a pool swim with lengths: ``moving_s_of``)
    climb_m: float | None  # None: the activity has no altitude
    efforts: tuple[Effort, ...]  # distance efforts shortest first, then the duration efforts
    engine_version: str
    settings_version: str  # ``EffortSettings.version()`` of the settings it was made with

    def __post_init__(self) -> None:
        expect(
            is_aware(self.start) and (self.utc_offset_min is None or is_whole(self.utc_offset_min))
            and isinstance(self.family, str) and self.family in FAMILIES and isinstance(self.indoor, bool)
            and self.cut in (None, PACE_EXCLUDED_IMPLAUSIBLE, PACE_EXCLUDED_CLIMB)
            and isinstance(self.gpx_altitude, bool) and isinstance(self.distance_source, str)
            and (self.distance_m is None or (is_number(self.distance_m) and self.distance_m >= 0))
            and is_whole(self.moving_s) and self.moving_s >= 0
            and (self.climb_m is None or (is_number(self.climb_m) and self.climb_m >= 0))
            and isinstance(self.efforts, tuple) and all(isinstance(e, Effort) for e in self.efforts)
            and len({e.code for e in self.efforts}) == len(self.efforts)
            and isinstance(self.engine_version, str) and isinstance(self.settings_version, str),
            Stage.RECORDS)

    def effort(self, code: str) -> Effort | None:
        for found in self.efforts:
            if found.code == code:
                return found
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": iso(self.start),
            "utc_offset_min": self.utc_offset_min,
            "family": self.family,
            "indoor": bool(self.indoor),
            "cut": self.cut,
            "gpx_altitude": bool(self.gpx_altitude),
            "distance_source": self.distance_source,
            "distance_m": finite(self.distance_m),
            "moving_s": int(self.moving_s),
            "climb_m": finite(self.climb_m),
            "efforts": [{"code": e.code, "value": finite(e.value), "start_s": finite(e.start_s),
                         **({} if e.race_s is None else {"race_s": finite(e.race_s)})}
                        for e in self.efforts],
            "engine_version": self.engine_version,
            "settings_version": self.settings_version,
        }

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> ActivityEfforts:
        offset, cut = data["utc_offset_min"], data["cut"]
        efforts = []
        for raw in data["efforts"]:
            value, start_s = opt_float(raw["value"]), opt_float(raw["start_s"])
            if value is not None and start_s is not None:  # a value that was not a number is no effort
                # Only a pool swim's distance efforts have the key (rows stored before it have none).
                efforts.append(Effort(req_str(raw["code"]), value, start_s, opt_float(raw.get("race_s"))))
        return ActivityEfforts(
            start=parse_iso(data["start"], Stage.RECORDS),
            utc_offset_min=None if offset is None else req_int(offset),
            family=req_str(data["family"]),
            indoor=req_bool(data["indoor"]),
            cut=None if cut is None else req_str(cut),
            gpx_altitude=req_bool(data["gpx_altitude"]),
            distance_source=req_str(data["distance_source"]),
            distance_m=opt_float(data["distance_m"]),
            moving_s=req_int(data["moving_s"]),
            climb_m=opt_float(data["climb_m"]),
            efforts=tuple(efforts),
            engine_version=req_str(data["engine_version"]),
            settings_version=req_str(data["settings_version"]),
        )


# ---------------------------------------------------------------- the maths


@guard(Stage.RECORDS)
def fastest_stretch(moved: FloatArray, metres: float) -> tuple[float, float] | None:
    """The shortest time in which ``metres`` are covered in one continuous stretch, and where it starts.

    ``moved`` is the metres moved during each second of the grid (second i runs from time i to i + 1);
    anything that is not a positive number (a pause, a cut, an unknown second) counts as 0 m of a second
    that still takes its time. Returns ``(seconds, start_s)``, or None when the whole activity is shorter
    than ``metres``. Exact for a speed that is constant within each second (see the module text)."""
    expect(is_float_array(moved) and is_number(metres) and metres > 0, Stage.RECORDS)
    return _fastest(_cumulative(moved), float(metres))


def _cumulative(moved: FloatArray) -> FloatArray:
    """The distance covered by each whole second: n + 1 values for n seconds, starting at 0."""
    with np.errstate(invalid="ignore"):
        clean = np.where(np.isfinite(moved) & (moved > 0), moved, 0.0)
    out: FloatArray = np.concatenate(([0.0], np.cumsum(clean, dtype=np.float64)))
    return out


def _fastest(cum: FloatArray, metres: float) -> tuple[float, float] | None:
    n = int(cum.shape[0]) - 1
    total = float(cum[-1])
    if n < 1 or total + DISTANCE_TOLERANCE_M < metres:
        return None
    grid = np.arange(n + 1, dtype=np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        # (a) The stretch starts on a whole second k and ends where the distance first reaches
        # cum[k] + metres. The distance never shrinks, so the seconds that can still start one are the
        # first ``last_start``.
        last_start = int(np.searchsorted(cum, total - metres + DISTANCE_TOLERANCE_M, side="right"))
        last_start = min(max(last_start, 1), n)
        target = np.minimum(cum[:last_start] + metres, total)
        j = np.clip(np.searchsorted(cum, target, side="left"), 1, n)  # the first j with cum[j] >= target
        ends = (j - 1) + (target - cum[j - 1]) / (cum[j] - cum[j - 1])
        starts_a = grid[:last_start]
        times_a = ends - starts_a
        # (b) The stretch ends on a whole second k and starts at the last moment the distance is
        # cum[k] - metres. The seconds that can end one are those from ``first_end`` on.
        first_end = int(np.searchsorted(cum, metres - DISTANCE_TOLERANCE_M, side="left"))
        first_end = min(max(first_end, 1), n)
        target = np.maximum(cum[first_end:] - metres, 0.0)
        j = np.clip(np.searchsorted(cum, target, side="right") - 1, 0, n - 1)  # the last cum[j] <= target
        starts_b = j + (target - cum[j]) / (cum[j + 1] - cum[j])
        times_b = grid[first_end:] - starts_b
    times = np.concatenate((times_a, times_b))
    starts = np.concatenate((starts_a, starts_b))
    usable = np.isfinite(times) & (times > 0) & np.isfinite(starts)
    if not bool(usable.any()):
        return None
    times, starts = times[usable], starts[usable]
    best = float(times.min())
    return best, float(starts[times <= best + TIE_TOLERANCE_S].min())


def _pool_moved(distance: FloatArray, timer: BoolArray) -> FloatArray:
    """Metres moved in each second of a pool swim, from the file's own distance.

    A step faster than a swimmer (a length counted in one jump) is spread evenly over the timer seconds
    since the distance last moved, its own second included. If that is still faster than a swimmer (a jump
    with no time before it), the metres are left out."""
    top = top_speed_for("swim")
    steps = checked_speed(None, distance, timer, math.inf).steps
    n = int(timer.shape[0])
    if steps is None:
        return np.zeros(n)
    with np.errstate(invalid="ignore"):
        moved = np.where(np.isfinite(steps) & (steps > 0), steps, 0.0)
    for at in np.flatnonzero(moved > top).tolist():
        first = at
        while first > 0 and timer[first - 1] and moved[first - 1] == 0.0:
            first -= 1
        share = float(moved[at]) / (at - first + 1)
        if share <= top:
            moved[first:at + 1] = share
        else:
            moved[at] = 0.0
    return moved


def _climb(altitude: FloatArray | None, training: BoolArray, timer: BoolArray) -> float | None:
    """Metres climbed in the training seconds: the summary's rule (``ASCENT_THRESHOLD_M`` from the last
    turning point), started again after every stretch that was cut out."""
    if altitude is None:
        return None
    known = np.flatnonzero(training & np.isfinite(altitude))
    if known.shape[0] < 2:
        return None
    stretch = np.cumsum(timer & ~training)[known].tolist()  # which stretch between cuts a second is in
    values = altitude[known].tolist()
    up = 0.0
    anchor, direction, last, current = values[0], 0, values[0], stretch[0]
    for value, part in zip(values[1:], stretch[1:], strict=True):
        if part != current:  # a cut lies in between: close the stretch, and start again from here
            if last - anchor > 0 and direction >= 0:
                up += last - anchor
            anchor, direction, current = value, 0, part
        elif value - anchor >= ASCENT_THRESHOLD_M:
            up += value - anchor
            anchor, direction = value, 1
        elif anchor - value >= ASCENT_THRESHOLD_M:
            anchor, direction = value, -1
        last = value
    # The last stretch may end short of the threshold; it counts if it goes on with the last trend.
    if last - anchor > 0 and direction >= 0:
        up += last - anchor
    return up


def _counted_pool(activity: Activity, ready: PreparedActivity) -> PoolSwim | None:
    """The lengths of a pool swim that is worked out from them (the module text): an indoor swim whose
    streams hold them. None: any other activity."""
    pool = activity.streams.pool
    return pool if ready.family == "swim" and ready.indoor and isinstance(pool, PoolSwim) else None


def _moved(activity: Activity, ready: PreparedActivity) -> FloatArray | None:
    """The metres moved in each second of the grid, as the efforts count them: step 5a's cleaned steps; for a
    pool swim with lengths laid on the clock, each length's metres over its own seconds (the streams'
    distance, as ``pool.spread`` made it); for any other pool swim the file's own distance with its jumps
    spread (the module text). None: no distance."""
    timer = activity.streams.active
    if ready.family == "swim" and ready.indoor:
        raw_distance = activity.streams.channels.get("distance")
        if raw_distance is None or not bool(np.isfinite(raw_distance[timer]).any()):
            return None
        pool = _counted_pool(activity, ready)
        if pool is not None and is_laid(pool):
            steps = checked_speed(None, raw_distance, timer, math.inf).steps
            if steps is None:
                return None
            with np.errstate(invalid="ignore"):
                return np.where(np.isfinite(steps) & (steps > 0), steps, 0.0)
        return _pool_moved(raw_distance, timer)
    if ready.steps is not None and bool(np.isfinite(ready.steps).any()):
        return ready.steps
    return None


def moving_s_of(ready: PreparedActivity, pool: PoolSwim | None) -> int:
    """The workout's moving time: the timer's seconds, not cut. A pool swim worked out from its lengths
    (``_counted_pool``) whose lengths are laid on the clock: its swim time, the rests at the wall left out
    (``pool.swim_s``; Ákos, 14 Dec), never above the timer's seconds. The load keeps its own seconds
    (``ready.seconds_active``): only what reads this moves (pace, totals, streaks, the longest time)."""
    seconds = int(ready.seconds_active)
    swum = None if pool is None else swim_s(pool)
    if swum is None or not math.isfinite(swum):
        return seconds
    return min(seconds, round(swum))


@guard(Stage.RECORDS)
def cleaned_distance(activity: Activity, prepared: PreparedActivity) -> FloatArray | None:
    """The cleaned distance covered by each whole second: n + 1 values for the n seconds of the grid, from 0
    to the activity's cleaned distance (``ActivityEfforts.distance_m``). A paused, cut, dropped or unknown
    second adds nothing. None: the activity has no distance. The one rule the efforts, the totals and a
    chart's distance axis share.

    A pool swim with lengths: its ``distance_m`` is the lengths counted (``pool.distance_m``), and this ends
    there too when every length lies in the recording's timer time. A length the file puts outside it (or
    lengths that can't be laid on the clock) is in the count and not on the axis."""
    expect(isinstance(activity, Activity) and isinstance(prepared, PreparedActivity)
           and is_bool_array(prepared.active, int(activity.streams.active.shape[0]))
           and prepared.family == activity.sport_family, Stage.RECORDS)
    moved = _moved(activity, prepared)
    return None if moved is None else _cumulative(moved)


@guard(Stage.RECORDS)
def efforts_of(
    activity: Activity,
    settings: EffortSettings | None = None,
    *,
    prepared: PreparedActivity | None = None,
    curves: ActivityCurves | None = None,
) -> ActivityEfforts:
    """Stage A for one activity: its best efforts and its own totals.

    ``prepared`` and ``curves`` are the activity's own, when the caller has made them already (the streams
    are then cleaned only once); they are made here when not given. Never changes the activity."""
    expect(isinstance(activity, Activity) and (settings is None or isinstance(settings, EffortSettings))
           and (prepared is None or isinstance(prepared, PreparedActivity))
           and (curves is None or isinstance(curves, ActivityCurves)), Stage.RECORDS)
    s = settings or EffortSettings()
    ready = prepared if prepared is not None else prepare_activity(activity)
    found = curves if curves is not None else curves_of(ready)
    timer = activity.streams.active
    n = int(timer.shape[0])
    family = ready.family
    expect(is_bool_array(ready.active, n) and family == activity.sport_family and found.family == family
           and found.start_epoch == ready.start_epoch == activity.streams.start_epoch, Stage.RECORDS)

    channels = activity.streams.channels
    pool = _counted_pool(activity, ready)

    efforts: list[Effort] = []
    distance: float | None = None
    if pool is not None:
        # Whole lengths on two clocks (the module text): the value is swim time, the race clock next to it.
        distance = pool_distance_m(pool)
        for name, metres in sorted(s.distances.get(family, ()), key=lambda entry: entry[1]):
            found_lengths = length_effort(pool, float(metres))
            if found_lengths is not None:
                at = found_lengths.starts_at
                efforts.append(Effort(
                    distance_code(name), found_lengths.swim_s,
                    0.0 if at is None else max(0.0, at - activity.streams.start_epoch), found_lengths.race_s))
    else:
        moved = _moved(activity, ready)
        if moved is not None:
            cum = _cumulative(moved)
            distance = float(cum[-1])
            for name, metres in sorted(s.distances.get(family, ()), key=lambda entry: entry[1]):
                best = _fastest(cum, float(metres))
                if best is not None and best[0] > 0:
                    efforts.append(Effort(distance_code(name), best[0], best[1]))
    channel = s.duration_channels.get(family)
    curve = found.curve(channel) if channel is not None else None
    if channel is not None and curve is not None:
        for point in curve.points:
            if point.value > 0:
                efforts.append(Effort(duration_code(channel, point.duration_s), float(point.value),
                                      float(point.start_s)))

    cut: str | None = None
    if ready.implausible_speed:
        cut = PACE_EXCLUDED_IMPLAUSIBLE
    elif ready.implausible_climb:
        cut = PACE_EXCLUDED_CLIMB
    return ActivityEfforts(
        start=ready.start,
        utc_offset_min=ready.utc_offset_min,
        family=family,
        indoor=bool(ready.indoor),
        cut=cut,
        gpx_altitude=bool(found.gpx_altitude),
        distance_source=str(activity.summary.distance_source),
        distance_m=distance,
        moving_s=moving_s_of(ready, pool),
        climb_m=_climb(channels.get("altitude"), ready.active, timer),
        efforts=tuple(efforts),
        engine_version=ENGINE_VERSION,
        settings_version=s.version(),
    )


__all__ = [
    "DEFAULT_DISTANCES", "DEFAULT_DURATION_CHANNELS", "DISTANCE_TOLERANCE_M", "DURATION_CHANNELS",
    "KIND_DISTANCE", "KIND_DURATION", "ActivityEfforts", "Effort", "EffortSettings", "cleaned_distance",
    "distance_code", "duration_channel", "duration_code", "effort_kind", "efforts_of", "fastest_stretch",
    "versioned",
]
