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
- the grade is clamped to Minetti's range; seconds cut off are counted as ``grade_clamped``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.serial import guard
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


@guard(Stage.PREPARE)
def minetti_cost(grade: FloatArray | float) -> FloatArray:
    """C(i) in J/kg/m. The caller keeps ``grade`` inside -0.45..0.45 (``grade_adjusted_speed`` does)."""
    i = np.asarray(grade, dtype=np.float64)
    cost: FloatArray = (((((155.4 * i - 30.4) * i - 43.3) * i + 46.3) * i + 19.5) * i) + FLAT_COST
    return cost


@guard(Stage.PREPARE)
def cost_ratio(grade: FloatArray | float) -> FloatArray:
    """C(i) / C(0), after clamping the grade to Minetti's range."""
    clamped = np.clip(np.asarray(grade, dtype=np.float64), GRADE_MIN, GRADE_MAX)
    return minetti_cost(clamped) / FLAT_COST


@dataclass(frozen=True)
class GradeResult:
    grade: FloatArray  # fraction, NaN on inactive seconds
    gas: FloatArray  # grade-adjusted speed, m/s, NaN where the speed is unknown
    source: str  # SOURCE_*
    clamped_seconds: int
    unknown_seconds: int


@guard(Stage.PREPARE)
def smooth_centered(values: FloatArray, half_width: int) -> FloatArray:
    """Centred moving mean over 2*half_width+1 values; the window shrinks symmetrically at both ends."""
    n = int(values.shape[0])
    if n == 0 or half_width <= 0:
        return values.astype(np.float64, copy=True)
    cs = np.concatenate(([0.0], np.cumsum(values, dtype=np.float64)))
    i = np.arange(n)
    h = np.minimum(np.minimum(i, n - 1 - i), half_width)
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
) -> GradeResult:
    """Grade and grade-adjusted speed on the 1 Hz grid. Without altitude, or indoors, grade is 0."""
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
    a = smooth_centered(altitude[usable], ALTITUDE_SMOOTH_HALF_S)
    half = GRADE_WINDOW_M / 2.0
    lo = np.searchsorted(d, d - half, side="left")
    hi = np.searchsorted(d, d + half, side="right") - 1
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
    return GradeResult(grade, gas, SOURCE_ALTITUDE, clamped, unknown)


@guard(Stage.PREPARE)
def speed_stream(
    speed: FloatArray | None, distance: FloatArray | None, active: BoolArray
) -> tuple[FloatArray | None, str]:
    """Speed in m/s on active seconds: the file's own speed if it covers half the activity, else made from
    distance (a 4-second centred difference). GPX files carry no speed, so they take the second way.
    Returns the stream (None when neither exists) and its source: "device", "distance" or "none"."""
    count = int(active.sum())
    if count == 0:
        return None, "none"
    if speed is not None:
        valid = active & np.isfinite(speed)
        if int(valid.sum()) >= 0.5 * count:
            return np.where(valid & (speed >= 0), speed, np.nan), "device"
    if distance is not None and int((active & np.isfinite(distance)).sum()) >= 0.5 * count:
        return _speed_from_distance(distance, active), "distance"
    return None, "none"


def _speed_from_distance(distance: FloatArray, active: BoolArray) -> FloatArray:
    n = int(distance.shape[0])
    i = np.arange(n)
    lo = np.maximum(i - 2, 0)
    hi = np.minimum(i + 2, n - 1)
    step = hi - lo
    step = np.where(step == 0, 1, step)
    d = np.maximum.accumulate(np.where(np.isfinite(distance), distance, -np.inf))
    d = np.where(np.isfinite(d), d, np.nan)
    with np.errstate(invalid="ignore"):
        v: FloatArray = (d[hi] - d[lo]) / step
    out: FloatArray = np.where(active & np.isfinite(v) & (v >= 0), v, np.nan)
    return out
