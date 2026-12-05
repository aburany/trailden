"""Grade, and grade-adjusted speed with Minetti's cost of running.

Cost of running on a slope ``i`` (rise over run, as a fraction), in J per kg per metre (Minetti et al. 2002):

    C(i) = 155.4 i^5 - 30.4 i^4 - 43.3 i^3 + 46.3 i^2 + 19.5 i + 3.6      (valid for -0.45 <= i <= 0.45)

Grade-adjusted speed = speed x C(i) / C(0): the flat speed that costs the same energy. Uphill it is faster
than the real speed, on a gentle downhill it is slower (running down is cheaper).

How the grade of each second is found (our choices, see the README):
- altitude is smoothed with a centred 15-second mean, whose window shrinks symmetrically at both ends (so a
  straight ramp stays straight);
- the grade of a second is the smoothed altitude change over the 100 m of distance around it
  (50 m either side; one-sided at the ends), not second to second;
- with less than 20 m of distance in that window (standing about) the grade is 0 and the second is counted
  as ``grade_unknown``;
- the grade is clamped to Minetti's range; seconds cut off are counted as ``grade_clamped``;
- **an altitude step no one can climb is a break**: when the altitude of two usable seconds that follow each
  other in active time differs by more than 3 m for each active second between them (a barometer
  re-calibrated in a pause, a wet sensor port), nothing is taken across it: the smoothing and the 100 m
  window stop there (``altitude_break``). A pause counts as no time, so a jump across a pause is a break and
  a small drift is not.

Speed and its sanity limits (guesses, see the README): every sport family has a plausible top speed. A
second above it is not that sport. A run of at least 30 such seconds (a watch left running in a car) is
**cut**: those seconds stop being training time. A shorter one (a stray GPS point) is dropped and the speed
around it is made from its neighbours. Indoors (no GPS) nothing is cut: ``prepare`` leaves the time alone and
does not use the speed stream.

**A lift.** Nobody climbs 0.8 m of height a second for half a minute on foot. A stretch of a run, walk or hike
whose altitude does is a chairlift or a gondola: ``lift_seconds`` finds it, and ``prepare`` cuts it out of the
training time like a car drive. Going down is not limited. As a backstop, grade-adjusted speed is never
above the sport's top speed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from trailden_engine.errors import Stage
from trailden_engine.load.serial import expect, guard, is_bool_array, is_float_array, is_number, is_whole
from trailden_engine.model import BoolArray, FloatArray

GRADE_MIN = -0.45
GRADE_MAX = 0.45
FLAT_COST = 3.6  # C(0), J/kg/m

ALTITUDE_SMOOTH_HALF_S = 7  # a centred mean over 15 seconds
GRADE_WINDOW_M = 100.0
GRADE_MIN_SPAN_M = 20.0

SOURCE_ALTITUDE = "altitude"
SOURCE_FLAT_INDOOR = "flat_indoor"
SOURCE_FLAT_NO_ALTITUDE = "flat_no_altitude"

# Guesses: the fastest each sport family plausibly goes, in m/s. Above it for a second is a glitch (a stray
# GPS point); above it for SUSTAINED_IMPLAUSIBLE_S seconds is not that sport at all (a car).
PLAUSIBLE_TOP_SPEED_MPS: dict[str, float] = {
    "run": 9.0,  # 32 km/h
    "walk_hike": 7.0,  # 25 km/h
    "ride": 28.0,  # 100 km/h
    "ski": 40.0,  # 144 km/h
    "row": 8.0,  # 29 km/h
    "swim": 2.5,  # 9 km/h
    "multisport": 28.0,  # holds a ride
    "strength": 70.0,
    "other": 70.0,  # unknown sport: only a wild GPS point is caught
}
SUSTAINED_IMPLAUSIBLE_S = 30
# A guess: no runner climbs or drops 3 m in a second (a vertical kilometre race is about 0.6 m/s).
MAX_VERTICAL_SPEED_MPS = 3.0
# A guess: nobody on foot gains height faster than this for SUSTAINED_IMPLAUSIBLE_S seconds in a row. The best
# vertical-kilometre runners climb about 0.6 m/s for half an hour; a detachable chairlift about 1.4 m/s.
MAX_CLIMB_SPEED_MPS = 0.8
LIFT_FAMILIES: tuple[str, ...] = ("run", "walk_hike")
SPEED_SMOOTH_STEPS = 4  # speed from distance: the mean of the four 1-second steps around a second


def top_speed_for(family: str) -> float:
    expect(isinstance(family, str), Stage.PREPARE)
    return PLAUSIBLE_TOP_SPEED_MPS.get(family, PLAUSIBLE_TOP_SPEED_MPS["other"])


def _is_grade(value: object) -> bool:
    return is_number(value) or is_float_array(value) or (isinstance(value, np.ndarray) and value.ndim == 0)


@guard(Stage.PREPARE)
def minetti_cost(grade: FloatArray | float) -> FloatArray:
    """C(i) in J/kg/m. The caller keeps ``grade`` inside -0.45..0.45 (``grade_adjusted_speed`` does)."""
    expect(_is_grade(grade), Stage.PREPARE)
    i = np.asarray(grade, dtype=np.float64)
    cost: FloatArray = (((((155.4 * i - 30.4) * i - 43.3) * i + 46.3) * i + 19.5) * i) + FLAT_COST
    return cost


@guard(Stage.PREPARE)
def cost_ratio(grade: FloatArray | float) -> FloatArray:
    """C(i) / C(0), after clamping the grade to Minetti's range."""
    expect(_is_grade(grade), Stage.PREPARE)
    clamped = np.clip(np.asarray(grade, dtype=np.float64), GRADE_MIN, GRADE_MAX)
    return minetti_cost(clamped) / FLAT_COST


@dataclass(frozen=True)
class GradeResult:
    grade: FloatArray  # fraction, NaN on inactive seconds
    gas: FloatArray  # grade-adjusted speed, m/s, NaN where the speed is unknown
    source: str  # SOURCE_*
    clamped_seconds: int
    unknown_seconds: int
    breaks: int = 0  # altitude steps that no grade was taken across
    capped_seconds: int = 0  # seconds whose grade-adjusted speed was cut to the top speed

    def __post_init__(self) -> None:
        expect(is_float_array(self.grade) and is_float_array(self.gas, int(self.grade.shape[0]))
               and isinstance(self.source, str)
               and all(is_whole(v) and v >= 0 for v in (self.clamped_seconds, self.unknown_seconds,
                                                         self.breaks, self.capped_seconds)), Stage.PREPARE)


@dataclass(frozen=True)
class SpeedResult:
    """Speed on the 1 Hz grid after the sanity limits."""

    speed: FloatArray | None  # m/s; NaN on paused, cut and dropped seconds. None: the file has no speed
    source: str  # "device", "distance" or "none"
    cut: BoolArray  # seconds that are not training time: a sustained stretch over the sport's top speed
    glitch_seconds: int  # seconds dropped as too fast for a moment (a stray GPS point)
    steps: FloatArray | None  # metres moved in each second, from the distance; NaN unknown, paused or dropped
    jump_metres: float = 0.0  # the metres in the distance steps that were dropped as too fast for a moment

    def __post_init__(self) -> None:
        n = int(self.cut.shape[0]) if is_bool_array(self.cut) else -1
        expect(n >= 0 and (self.speed is None or is_float_array(self.speed, n))
               and (self.steps is None or is_float_array(self.steps, n)) and isinstance(self.source, str)
               and is_whole(self.glitch_seconds) and self.glitch_seconds >= 0
               and is_number(self.jump_metres) and self.jump_metres >= 0, Stage.PREPARE)


@guard(Stage.PREPARE)
def smooth_centered(values: FloatArray, half_width: int) -> FloatArray:
    """Centred moving mean over 2*half_width+1 values; the window shrinks symmetrically at both ends."""
    expect(is_float_array(values) and is_whole(half_width), Stage.PREPARE)
    n = int(values.shape[0])
    if n == 0 or half_width <= 0:
        return values.astype(np.float64, copy=True)
    cs = np.concatenate(([0.0], np.cumsum(values, dtype=np.float64)))
    i = np.arange(n)
    h = np.minimum(np.minimum(i, n - 1 - i), half_width)
    out: FloatArray = (cs[i + h + 1] - cs[i - h]) / (2 * h + 1)
    return out


def _smooth_within(values: FloatArray, first: npt.NDArray[np.int64], last: npt.NDArray[np.int64],
                   half_width: int) -> FloatArray:
    """Like ``smooth_centered``, but each value's window stays inside its own stretch [first, last]."""
    n = int(values.shape[0])
    cs = np.concatenate(([0.0], np.cumsum(values, dtype=np.float64)))
    i = np.arange(n)
    h = np.minimum(np.minimum(i - first, last - i), half_width)
    out: FloatArray = (cs[i + h + 1] - cs[i - h]) / (2 * h + 1)
    return out


@guard(Stage.PREPARE)
def grade_adjusted_speed(
    speed: FloatArray,
    distance: FloatArray | None,
    altitude: FloatArray | None,
    active: BoolArray,
    *,
    indoor: bool,
    max_vertical_speed: float = MAX_VERTICAL_SPEED_MPS,
    top_speed: float = math.inf,
) -> GradeResult:
    """Grade and grade-adjusted speed on the 1 Hz grid. Without altitude, or indoors, grade is 0.
    ``top_speed`` is the sport's top speed: a grade-adjusted speed above it is cut to it (a backstop for a
    lift that climbs too slowly to be caught)."""
    expect(is_float_array(speed) and is_bool_array(active, int(speed.shape[0]))
           and (distance is None or is_float_array(distance, int(speed.shape[0])))
           and (altitude is None or is_float_array(altitude, int(speed.shape[0])))
           and isinstance(indoor, bool) and is_number(max_vertical_speed) and max_vertical_speed > 0
           and isinstance(top_speed, (int, float)) and not isinstance(top_speed, bool) and top_speed > 0,
           Stage.PREPARE)
    n = int(speed.shape[0])
    speed = np.where(active & np.isfinite(speed) & (speed >= 0), speed, np.nan)
    if indoor or altitude is None or distance is None:
        source = SOURCE_FLAT_INDOOR if indoor else SOURCE_FLAT_NO_ALTITUDE
        grade = np.where(active, 0.0, np.nan)
        return GradeResult(grade, speed.copy(), source, 0, 0)

    grade = np.full(n, np.nan)
    usable = np.flatnonzero(active & np.isfinite(altitude) & np.isfinite(distance))
    clamped = unknown = 0
    if usable.shape[0] < 2:
        grade[active] = 0.0
        unknown = int(active.sum())
        return GradeResult(grade, speed.copy(), SOURCE_FLAT_NO_ALTITUDE, 0, unknown)

    d = np.maximum.accumulate(distance[usable])  # a distance reset must not run backwards
    raw_altitude = altitude[usable]
    # Stretches between breaks. Time is counted in active seconds, so a pause is no time at all.
    active_clock = np.cumsum(active)[usable]
    too_steep = np.abs(np.diff(raw_altitude)) > max_vertical_speed * np.diff(active_clock)
    breaks = int(np.count_nonzero(too_steep))
    stretch = np.concatenate(([0], np.cumsum(too_steep)))
    starts = np.flatnonzero(np.concatenate(([True], too_steep)))
    ends = np.concatenate((starts[1:] - 1, [usable.shape[0] - 1]))
    first, last = starts[stretch], ends[stretch]
    a = _smooth_within(raw_altitude, first, last, ALTITUDE_SMOOTH_HALF_S)
    half = GRADE_WINDOW_M / 2.0
    lo = np.maximum(np.searchsorted(d, d - half, side="left"), first)
    hi = np.minimum(np.searchsorted(d, d + half, side="right") - 1, last)
    span = d[hi] - d[lo]
    known = span >= GRADE_MIN_SPAN_M
    raw = np.zeros(usable.shape[0])
    raw[known] = (a[hi] - a[lo])[known] / span[known]
    clamped = int(np.count_nonzero(np.abs(raw) > GRADE_MAX))
    unknown = int(np.count_nonzero(~known))
    grade[usable] = np.clip(raw, GRADE_MIN, GRADE_MAX)
    # Active seconds without altitude or distance (a hole in the data) are treated as flat.
    grade[active & np.isnan(grade)] = 0.0
    gas: FloatArray = speed * cost_ratio(np.where(np.isnan(grade), 0.0, grade))
    with np.errstate(invalid="ignore"):
        over = gas > top_speed
    capped = int(np.count_nonzero(over))
    if capped:
        gas = np.where(over, top_speed, gas)
    return GradeResult(grade, gas, SOURCE_ALTITUDE, clamped, unknown, breaks, capped)


@guard(Stage.PREPARE)
def lift_seconds(
    altitude: FloatArray | None,
    active: BoolArray,
    max_climb_speed: float = MAX_CLIMB_SPEED_MPS,
    sustained_s: int = SUSTAINED_IMPLAUSIBLE_S,
) -> BoolArray:
    """The seconds spent on a lift: a run of at least ``sustained_s`` training seconds in a row, each of them
    climbing faster than ``max_climb_speed``.

    The climb of a second is read off the altitude smoothed with the same centred 15-second mean as the grade,
    along training time (a pause is no time). So a single step in the altitude (a barometer re-calibrated, a
    walk up to the trail during a pause) shows as 15 fast seconds at most and is never a lift, whatever its
    size. The smoothing also blurs the two ends of a real lift, so the 7 seconds either side go with it.
    Going down is not looked at."""
    expect(is_bool_array(active) and (altitude is None or is_float_array(altitude, int(active.shape[0])))
           and is_number(max_climb_speed) and max_climb_speed > 0
           and is_whole(sustained_s) and sustained_s > 0, Stage.PREPARE)
    cut: BoolArray = np.zeros(int(active.shape[0]), dtype=bool)
    if altitude is None:
        return cut
    usable = np.flatnonzero(active & np.isfinite(altitude))
    if usable.shape[0] <= sustained_s:
        return cut
    smooth = smooth_centered(altitude[usable], ALTITUDE_SMOOTH_HALF_S)
    clock = np.cumsum(active)[usable]  # training seconds: a hole in the altitude is more than one of them
    fast = np.diff(smooth) > max_climb_speed * np.diff(clock)
    edges = np.flatnonzero(np.diff(np.concatenate(([False], fast, [False])).astype(np.int8)))
    last = int(usable.shape[0]) - 1
    for a, b in zip(edges[::2], edges[1::2], strict=True):  # steps a..b-1 are fast: samples a..b
        if clock[b] - clock[a] >= sustained_s:
            first_s = usable[max(int(a) - ALTITUDE_SMOOTH_HALF_S, 0)]
            last_s = usable[min(int(b) + ALTITUDE_SMOOTH_HALF_S, last)]
            cut[first_s:last_s + 1] = active[first_s:last_s + 1]
    return cut


@guard(Stage.PREPARE)
def speed_stream(
    speed: FloatArray | None, distance: FloatArray | None, active: BoolArray
) -> tuple[FloatArray | None, str]:
    """Speed in m/s on active seconds, with no sanity limit: the file's own speed if it covers half the
    activity, else made from distance. GPX files carry no speed, so they take the second way.
    Returns the stream (None when neither exists) and its source: "device", "distance" or "none"."""
    result = checked_speed(speed, distance, active, math.inf)
    return result.speed, result.source


@guard(Stage.PREPARE)
def checked_speed(
    speed: FloatArray | None, distance: FloatArray | None, active: BoolArray, top_speed: float
) -> SpeedResult:
    """Speed on active seconds after the sanity limits (see the module text).

    The file's own speed is used when it covers half the active seconds. Otherwise speed is made from the
    distance: the mean of the (up to four) 1-second steps around a second that belong to active time. A step
    is the distance moved *during* a second, so nothing is lost at the edge of a pause."""
    expect(is_bool_array(active) and (speed is None or is_float_array(speed, int(active.shape[0])))
           and (distance is None or is_float_array(distance, int(active.shape[0])))
           and isinstance(top_speed, (int, float)) and not isinstance(top_speed, bool) and top_speed > 0,
           Stage.PREPARE)
    n = int(active.shape[0])
    nothing: BoolArray = np.zeros(n, dtype=bool)
    count = int(active.sum())
    if count == 0:
        return SpeedResult(None, "none", nothing, 0, None)
    steps = _forward_steps(distance, active) if distance is not None else None
    step_cut, step_glitch = _implausible(steps, top_speed) if steps is not None else (nothing, nothing)
    jump_metres = float(steps[step_glitch].sum()) if steps is not None and step_glitch.any() else 0.0

    if speed is not None:
        valid = active & np.isfinite(speed)
        if int(valid.sum()) >= 0.5 * count:
            own = np.where(valid & (speed >= 0), speed, np.nan)
            cut, glitch = _implausible(own, top_speed)
            own[cut | glitch] = np.nan
            if steps is not None:
                steps[cut | step_cut | step_glitch] = np.nan
            return SpeedResult(own, "device", cut, int(glitch.sum()), steps, jump_metres)
    if steps is not None and distance is not None \
            and int((active & np.isfinite(distance)).sum()) >= 0.5 * count:
        steps[step_cut | step_glitch] = np.nan
        made = _speed_from_steps(steps, active & ~step_cut)
        return SpeedResult(made, "distance", step_cut, int(step_glitch.sum()), steps, jump_metres)
    return SpeedResult(None, "none", nothing, 0, steps)


def _forward_steps(distance: FloatArray, active: BoolArray) -> FloatArray:
    """Metres moved during each active second: distance[k+1] - distance[k]. NaN when unknown or paused. The
    last second of the grid has no next value. In a file the timer has stopped by then; when it has not (a
    made-up activity from arrays), that second takes the step before it."""
    n = int(distance.shape[0])
    d = np.maximum.accumulate(np.where(np.isfinite(distance), distance, -np.inf))
    d = np.where(np.isfinite(d), d, np.nan)
    steps: FloatArray = np.full(n, np.nan)
    if n >= 2:
        with np.errstate(invalid="ignore"):
            steps[:-1] = d[1:] - d[:-1]
        if active[-1] and active[-2]:
            steps[-1] = steps[-2]  # no later sample to measure against: it went on as in the second before
    steps[~active] = np.nan
    return steps


def _implausible(values: FloatArray, top_speed: float) -> tuple[BoolArray, BoolArray]:
    """Seconds over the top speed, split into (sustained stretches to cut, short glitches to drop)."""
    with np.errstate(invalid="ignore"):
        over: BoolArray = np.isfinite(values) & (values > top_speed)
    cut: BoolArray = np.zeros(values.shape[0], dtype=bool)
    if not over.any():
        return cut, over
    edges = np.flatnonzero(np.diff(np.concatenate(([False], over, [False])).astype(np.int8)))
    for a, b in zip(edges[::2], edges[1::2], strict=True):
        if b - a >= SUSTAINED_IMPLAUSIBLE_S:
            cut[a:b] = True
    glitch: BoolArray = over & ~cut
    return cut, glitch


def _speed_from_steps(steps: FloatArray, active: BoolArray) -> FloatArray:
    n = int(steps.shape[0])
    valid = np.isfinite(steps) & active
    total = np.concatenate(([0.0], np.cumsum(np.where(valid, steps, 0.0))))
    known = np.concatenate(([0], np.cumsum(valid)))
    i = np.arange(n)
    back = SPEED_SMOOTH_STEPS // 2
    lo = np.maximum(i - back, 0)
    hi = np.minimum(i + SPEED_SMOOTH_STEPS - back, n)
    seconds = known[hi] - known[lo]
    with np.errstate(invalid="ignore", divide="ignore"):
        v = (total[hi] - total[lo]) / seconds
    out: FloatArray = np.where(active & (seconds > 0), v, np.nan)
    return out


@guard(Stage.PREPARE)
def distance_from_steps(steps: FloatArray) -> FloatArray:
    """Cumulative distance rebuilt from the cleaned steps (a dropped, cut or paused second adds nothing)."""
    expect(is_float_array(steps), Stage.PREPARE)
    moved = np.where(np.isfinite(steps), steps, 0.0)
    out: FloatArray = np.concatenate(([0.0], np.cumsum(moved)[:-1]))
    return out
