"""On trial: a hike's or a ride's climb read as whole stretches. **Nothing the app shows is made from this.**

The rule in force (``markers``) wants minutes on end that are uphill all the way, without a real stop. Real
hikes are seldom like that. Here a stretch of some minutes is taken as it is: its flat bits and short stops
are in its mean output, as they are in its mean heart rate (half a minute later). What is asked is that the
stretch as a whole goes uphill, that little of it is standing still, and that there are a few of them.

The price: a mean over uneven minutes scatters more. ``trailden-web climb_check`` holds both rules against an
athlete's own workouts, in counts, to say whether it is worth it. Taking it over into ``markers`` means new
settings, so a new version of every marker; until then it must not be mixed with stored ones.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load import PreparedActivity
from trailden_engine.load.serial import expect, guard, is_number, is_whole
from trailden_engine.model import Activity
from trailden_engine.progress.markers import HILLS, Marker, _cum, _marker, _means, _Tiles, climb_ground
from trailden_engine.progress.settings import HIKE_CLIMB_HR, RIDE_CLIMB_HR, MarkerSettings


@dataclass(frozen=True)
class WholeRule:
    """Which stretches count."""

    length_s: int = 600
    grade: float = 0.05  # the stretch as a whole: its rise over its distance, at least
    still: float = 0.25  # at most this share of it standing (or with the timer stopped)
    fewest: int = 2  # stretches
    warm_up_s: int = 600
    until_s: int = 10800
    lag_s: int = 30
    step_s: int = 30

    def __post_init__(self) -> None:
        expect(all(is_whole(v) and v > 0 for v in (self.length_s, self.fewest, self.step_s))
               and all(is_whole(v) and v >= 0 for v in (self.warm_up_s, self.until_s, self.lag_s))
               and is_number(self.grade) and is_number(self.still) and 0 <= self.still < 1, Stage.PROGRESS)


@guard(Stage.PROGRESS)
def whole_climb(kind: str, activity: Activity, p: PreparedActivity, rule: WholeRule,
                settings: MarkerSettings | None = None) -> Marker | None:
    """The marker of the whole stretches of one workout; None: too few, or nothing to read them from."""
    expect(kind in (HIKE_CLIMB_HR, RIDE_CLIMB_HR), Stage.PROGRESS)
    s = settings or MarkerSettings()
    altitude = activity.streams.channels.get("altitude")
    if altitude is None or p.indoor or p.hr is None or p.steps is None or p.speed is None:
        return None
    ground = climb_ground(kind, altitude, p, s)
    n = int(p.active.shape[0])
    starts = np.arange(0, n - rule.length_s - rule.lag_s + 1, rule.step_s)
    if ground is None or starts.shape[0] == 0:
        return None
    clock = np.cumsum(p.active)
    middle = starts + rule.length_s // 2
    starts = starts[(clock[starts] >= rule.warm_up_s) & (clock[middle] <= rule.until_s)]
    if starts.shape[0] == 0:
        return None
    with np.errstate(invalid="ignore"):
        going = p.active & (p.speed >= s.climb_min_mps[kind])
        high = altitude > s.high_m
    # A second's output is that of the minute around it, so a stop is in it already: never take it out twice.
    # Rolling downhill costs nothing.
    output = np.maximum(ground.output, 0.0)
    ends = starts + rule.length_s
    moved = np.concatenate(([0], np.cumsum(going)))
    above = np.concatenate(([0], np.cumsum(high)))
    mean = _means(*_cum(output), starts, rule.length_s, 0.9)
    rate = _means(*_cum(p.hr), starts + rule.lag_s, rule.length_s, 0.75)
    run_m = ground.along[ends - 1] - ground.along[starts]
    rise_m = ground.height[ends - 1] - ground.height[starts]
    with np.errstate(invalid="ignore", divide="ignore"):
        grade = np.where(run_m > 0.0, rise_m / run_m, np.nan)
        ok = (np.isfinite(mean) & (mean > 0) & np.isfinite(rate) & (grade >= rule.grade)
              & (grade <= s.climb_grade[kind][1]) & (above[ends] == above[starts])
              & (moved[ends] - moved[starts] >= (1 - rule.still) * rule.length_s))
    picked: list[int] = []
    free = -1
    for i in np.flatnonzero(ok).tolist():
        if starts[i] >= free:
            picked.append(i)
            free = int(ends[i])
    at = np.asarray(picked, dtype=np.int64)
    at = at[rate[at] >= s.base[kind] + s.min_over_base]
    if at.shape[0] < rule.fewest:
        return None
    tiles = _Tiles(mean[at], rate[at], clock[starts[at] + rule.length_s // 2] / 60.0, starts[at],
                   rule.length_s)
    return _marker(kind, tiles, s, {HILLS: float(grade[at].mean())},
                   s.gpx_altitude_noise if p.altitude_from_gpx else 1.0)


__all__ = ["WholeRule", "whole_climb"]
