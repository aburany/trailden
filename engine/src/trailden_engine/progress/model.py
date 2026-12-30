"""The level behind the markers, over time, with how sure it is.

Each kind of marker of one athlete is a scatter of values: ln(output per beat), one per workout. The model
says each value is the sum of

- the **level** (what we want): it drifts, slowly over years and faster over months;
- a **short wobble** of a week or two: a cold, a hot week, tired legs. It is not progress;
- the **season**: a yearly wave (heat pushes the heart rate up). See ``season_doubt``;
- the **conditions** of the workout (effort, hills, time into it ...), each times a number learned from the
  athlete's own history, starting from a cautious guess;
- an **offset per sensor**: another watch, or a strap for a wrist, reads the heart a few beats differently;
- **scatter**.

All of it is Gaussian, so what a history says about the level on any day, and about the *difference* between
two days, has an exact answer (Gaussian process regression) with an honest width: a gap widens it, a change of
sensor between the two days widens it, workouts that were much harder or easier widen it.

**Causal by construction.** Workouts are taken in one at a time (``Fit``). What is asked for a day uses
the workouts up to that day and nothing later; adding later ones changes no earlier number. So there is no
state to store: a full run and one continued with new workouts are the same.

How much the level moves and how much the values scatter is not known beforehand either: a small grid of both
is carried along, each pair weighted by how well it has foretold every workout so far.

**A wild value** (a spike, a wrong wheel, a lift the cleaning missed) is met when it arrives: one that lies
far from what was foretold gets a wide scatter of its own, so it can't pull the level far.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from typing import Any

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.serial import (
    expect,
    guard_from_dict,
    is_number,
    is_whole,
    req_bool,
    req_float,
    req_int,
    req_str,
)
from trailden_engine.model import FloatArray
from trailden_engine.progress.markers import CONDITIONS
from trailden_engine.progress.settings import (
    HIKE_CLIMB_HR,
    KINDS,
    RIDE_CLIMB_HR,
    RIDE_POWER_HR,
    RUN_HR,
    SWIM_PACE,
)

YEAR = 365.25


@dataclass(frozen=True)
class KindNumbers:
    """What the model believes about one kind before it has seen a workout (all in ln units: 0.03 is 3 %)."""

    middle: float  # a usual value: only a starting point
    conditions: dict[str, tuple[float, float]]  # by condition: (first guess, how unsure)
    sensor: float  # how differently two sensors read
    season: float  # the size of the yearly wave
    habit: float = 0.015  # what comes and goes over a month or two and is not progress
    unsaid: bool = True  # whether a sudden step may be a sensor the files don't tell of
    scatter: tuple[float, ...] = (0.02, 0.03, 0.045, 0.065, 0.095)

    def __post_init__(self) -> None:
        expect(all(is_number(v) for v in (self.middle, self.sensor, self.season, self.habit))
               and self.sensor > 0 and self.season >= 0 and self.habit >= 0 and isinstance(self.unsaid, bool)
               and isinstance(self.scatter, tuple) and self.scatter
               and all(is_number(v) and v > 0 for v in self.scatter)
               and isinstance(self.conditions, dict)
               and all(name in CONDITIONS and is_number(pair[0]) and is_number(pair[1]) and pair[1] >= 0
                       for name, pair in self.conditions.items()), Stage.PROGRESS)

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> KindNumbers:
        return KindNumbers(
            middle=req_float(data["middle"]),
            conditions={req_str(k): (req_float(v[0]), req_float(v[1]))
                        for k, v in data["conditions"].items()},
            sensor=req_float(data["sensor"]), season=req_float(data["season"]),
            habit=req_float(data["habit"]),
            unsaid=req_bool(data["unsaid"]), scatter=tuple(req_float(v) for v in data["scatter"]))


def _kinds() -> dict[str, KindNumbers]:
    effort = (0.0, 0.13)
    late = (-0.01, 0.01)
    return {
        RUN_HR: KindNumbers(-3.38, {"effort": effort, "hills": (0.0, 0.25), "late": late}, 0.035, 0.03),
        RIDE_POWER_HR: KindNumbers(
            1.04, {"effort": effort, "indoor": (-0.05, 0.05), "late": late}, 0.05, 0.035),
        RIDE_CLIMB_HR: KindNumbers(-3.28, {"effort": effort, "hills": (0.0, 1.0), "late": late}, 0.05, 0.035),
        HIKE_CLIMB_HR: KindNumbers(
            -2.48, {"effort": effort, "hills": (0.0, 0.7), "late": (-0.005, 0.006)}, 0.05, 0.035),
        # A swim has no heart rate, so how hard someone chooses to swim is in the pace: a plan, company, a
        # tired month move it by some percent for weeks. Hence twice the habit of the others. No sensor is
        # involved; a wrongly set pool is met before the model reads the swims (``pools.py``).
        SWIM_PACE: KindNumbers(
            0.0, {"repeat": (-0.05, 0.03), "rest": (0.08, 0.10), "long": (-0.02, 0.02)},
            0.03, 0.01, habit=0.03, unsaid=False),
    }


@dataclass(frozen=True)
class ModelSettings:
    kinds: dict[str, KindNumbers] = field(default_factory=_kinds)
    middle_unsure: float = 0.5
    slow_size: float = 0.08  # the drift over years
    slow_days: float = 900.0
    level_sizes: tuple[float, ...] = (0.025, 0.045, 0.07, 0.10)  # the drift over months: one of these
    level_days: float = 150.0
    wobble_size: float = 0.012
    wobble_days: float = 12.0
    habit_days: float = 45.0
    second_wave: float = 0.35  # the season's half-year wave, against the yearly one
    step_size: float = 0.045  # an unsaid change of sensor: about this large ...
    steps_told: float = 0.04  # ... and this often a year where the files name the watch and the sensor,
    steps_meter: float = 0.3  # ... don't name the power meter (one is bought, or serviced, every few years),
    steps_untold: float = 2.5  # ... or don't name what measured the heart (a strap today, the wrist tomorrow)
    step_gap_days: float = 21.0  # after a break longer than this a step may be real
    step_side: int = 6  # workouts needed on both sides
    season_doubt: float = 0.5  # half of a yearly wave may be real: see ``Fit.change``
    effort_doubt: float = 0.05  # an error in "effort" that no history can show
    wild: float = 2.5  # a value further from the foretold than this many times its width is wild
    tail: float = 6.0  # how heavy the tails of the scatter are taken when a pair of the grid is judged

    def __post_init__(self) -> None:
        single = [getattr(self, f.name) for f in fields(self)
                  if f.name not in ("kinds", "level_sizes")]
        expect(all(is_number(v) and v >= 0 for v in single) and is_whole(self.step_side)
               and self.step_side >= 1
               and min(self.slow_days, self.level_days, self.wobble_days, self.habit_days, self.step_size,
                       self.steps_told, self.steps_meter, self.steps_untold, self.wild, self.tail) > 0
               and isinstance(self.level_sizes, tuple) and self.level_sizes
               and all(is_number(v) and v > 0 for v in self.level_sizes)
               and isinstance(self.kinds, dict) and set(self.kinds) == set(KINDS)
               and all(isinstance(k, KindNumbers) for k in self.kinds.values()), Stage.PROGRESS)

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["level_sizes"] = list(self.level_sizes)
        for kind in out["kinds"].values():
            kind["scatter"] = list(kind["scatter"])
            kind["conditions"] = {name: list(pair) for name, pair in kind["conditions"].items()}
        return out

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> ModelSettings:
        made: dict[str, Any] = {}
        for f in fields(ModelSettings):
            raw = data[f.name]
            if f.name == "kinds":
                made[f.name] = {req_str(name): KindNumbers.from_dict(kind) for name, kind in raw.items()}
            elif f.name == "level_sizes":
                made[f.name] = tuple(req_float(v) for v in raw)
            else:
                made[f.name] = req_int(raw) if f.name == "step_side" else req_float(raw)
        return ModelSettings(**made)


def _matern(days: FloatArray, scale: float) -> FloatArray:
    r = math.sqrt(3.0) * np.abs(days) / scale
    out: FloatArray = (1.0 + r) * np.exp(-r)
    return out


@dataclass(repr=False)
class Seen:
    """The workouts of one kind, in time order, as the model reads them."""

    day: FloatArray  # days since the epoch
    value: FloatArray
    noise: FloatArray
    conditions: dict[str, FloatArray]
    sensor: FloatArray  # a number per sensor
    often: FloatArray  # how often a year a sensor may have changed without the file telling

    def __repr__(self) -> str:  # never a value (nor a place in memory, which can look like one)
        return "Seen()"


@dataclass(frozen=True, repr=False)
class Change:
    """The change of the level between two days: its middle and its spread, in ln units."""

    mean: float
    sd: float
    season: float  # the share of the spread (as variance) that is doubt about the season
    step: float  # how likely a sudden step between the two days is a sensor the files don't tell of
    pull: FloatArray  # how much each workout's value counts for ``mean`` (its weight, with a sign)
    # Of a real change that comes evenly between the two days, the share that ``mean`` shows: the model leans
    # towards "no change", the more so the fewer workouts there are and the shorter the time is.
    told: float = 1.0

    def __repr__(self) -> str:  # never a value
        return "Change()"


class Fit:
    """One kind's history, taken in one workout at a time."""

    def __init__(self, seen: Seen, numbers: KindNumbers, s: ModelSettings) -> None:
        self.s, self.numbers, self.seen = s, numbers, seen
        n = int(seen.day.shape[0])
        self.sizes = np.repeat(np.asarray(s.level_sizes), len(numbers.scatter))
        self.scatter = np.tile(np.asarray(numbers.scatter), len(s.level_sizes))
        h = int(self.sizes.shape[0])
        expected = np.full(n, numbers.middle)
        for name, (guess, _) in numbers.conditions.items():
            expected += guess * seen.conditions[name]
        self.y = seen.value - expected
        gap = seen.day[:, None] - seen.day[None, :]
        self._slow = s.slow_size**2 * _matern(gap, s.slow_days)
        fixed = np.full((n, n), s.middle_unsure**2) + self._slow
        short = s.wobble_size**2 * np.exp(-np.abs(gap) / s.wobble_days)
        short += numbers.habit**2 * np.exp(-np.abs(gap) / s.habit_days)
        fixed += short + self._wave(gap)
        fixed += numbers.sensor**2 * (seen.sensor[:, None] == seen.sensor[None, :])
        for name, (_, unsure) in numbers.conditions.items():
            f = seen.conditions[name]
            fixed += unsure**2 * f[:, None] * f[None, :]
        moving = _matern(gap, s.level_days)
        self._fixed, self._moving, self._short = fixed, moving, short
        self.inverse = np.zeros((h, n, n))  # of the Cholesky factor: its first k rows are those of k workouts
        self.white = np.zeros((h, n))
        self.log_weight = np.zeros((n + 1, h))
        self.foretold = np.full((n, 2), np.nan)  # middle and spread, over the grid, before each workout
        self.widened = np.ones((n, h))
        self._steps: dict[int, tuple[FloatArray, FloatArray, FloatArray]] = {}
        for i in range(n):
            k = fixed[i, :i][None, :] + self.sizes[:, None] ** 2 * moving[i, :i][None, :]
            row = np.einsum("hij,hj->hi", self.inverse[:, :i, :i], k)
            own = fixed[i, i] + self.sizes**2 + (self.scatter * seen.noise[i]) ** 2
            left = np.maximum(own - (row**2).sum(axis=1), 1e-10)
            middle = (row * self.white[:, :i]).sum(axis=1)
            miss = self.y[i] - middle
            weight = self._weights(i)
            centre = float(weight @ middle)
            self.foretold[i] = centre, math.sqrt(float(weight @ (left + (middle - centre) ** 2)))
            z2 = miss**2 / left
            self.log_weight[i + 1] = self.log_weight[i] - 0.5 * np.log(left) \
                - 0.5 * (s.tail + 1) * np.log1p(z2 / s.tail)
            grow = np.maximum(z2 / s.wild**2, 1.0)  # a wild value: its own scatter grows until it isn't
            self.widened[i] = grow
            left = left * grow**2
            root = np.sqrt(left)
            self.inverse[:, i, :i] = -np.einsum("hi,hij->hj", row, self.inverse[:, :i, :i]) / root[:, None]
            self.inverse[:, i, i] = 1.0 / root
            self.white[:, i] = miss / root

    def __repr__(self) -> str:  # never a value
        return "Fit()"

    def _wave(self, gap: FloatArray) -> FloatArray:
        turn = 2 * math.pi * gap / YEAR
        out: FloatArray = self.numbers.season**2 * (np.cos(turn) + self.s.second_wave**2 * np.cos(2 * turn))
        return out

    def _step(self, h: int) -> tuple[FloatArray, FloatArray, FloatArray]:
        """For a step right before each workout: its direction, and (by number of workouts) how it fits."""
        if h not in self._steps:
            ahead = np.cumsum(self.inverse[h][:, ::-1], axis=1)[:, ::-1]
            self._steps[h] = (ahead, np.cumsum(ahead * self.white[h][:, None], axis=0),
                              np.cumsum(ahead**2, axis=0))
        return self._steps[h]

    def _weights(self, n: int) -> FloatArray:
        w = self.log_weight[n]
        out: FloatArray = np.exp(w - w.max())
        return out / out.sum()

    def _live(self, n: int) -> tuple[Any, FloatArray]:
        """The pairs of the grid that still count after ``n`` workouts, and their weights."""
        weight = self._weights(n)
        live = np.flatnonzero(weight > 1e-3)
        return live, weight[live] / weight[live].sum()

    def foretell(self, n: int, of: Any) -> tuple[float, float, float]:
        """What the first ``n`` workouts foretell for the mean value of the later ones ``of``: its middle, its
        spread, and what it really was."""
        live, weight = self._live(n)
        size2 = self.sizes[live] ** 2
        near = np.ix_(of, np.arange(n))
        k = self._fixed[near].mean(axis=0) + size2[:, None] * self._moving[near].mean(axis=0)
        both = np.ix_(of, of)
        own = (self._fixed[both].mean() + size2 * self._moving[both].mean()
               + self.scatter[live] ** 2 * float((self.seen.noise[of] ** 2).sum()) / len(of) ** 2)
        row = np.einsum("hij,hj->hi", self.inverse[live, :n, :n], k)
        middle = (row * self.white[live, :n]).sum(axis=1)
        left = np.maximum(own - (row**2).sum(axis=1), 1e-10)
        centre = float(weight @ middle)
        return centre, math.sqrt(float(weight @ (left + (middle - centre) ** 2))), float(self.y[of].mean())

    def against(self, then: float, of: Any, n: int) -> FloatArray:
        """How far each workout ``of`` (among the first ``n``) lies above what it would have been with the
        level of the day ``then``, everything else about it the same: its conditions, its sensor, its
        season."""
        s, day = self.s, self.seen.day[:n]
        live, weight = self._live(n)
        near = np.ix_(of, np.arange(n))
        k = self._fixed[near] - self._short[near] - self._slow[near]
        k = k + s.slow_size**2 * _matern(then - day, s.slow_days)
        moving = _matern(then - day, s.level_days)
        expected = np.zeros(len(of))
        for h, w in zip(live.tolist(), weight.tolist(), strict=True):
            row = (k + self.sizes[h] ** 2 * moving) @ self.inverse[h, :n, :n].T
            expected += w * (row @ self.white[h, :n])
        out: FloatArray = self.y[of] - expected
        return out

    def change(self, now: float, then: float, n: int) -> Change:
        """The change of the level from ``then`` to ``now``, from the first ``n`` workouts.

        **The season.** A yearly wave in the values is either the weather (not progress) or the athlete being
        fitter every summer (progress, and lost again). Heart rate and speed alone can't tell the two apart.
        So half of the wave counts as change, and the doubt between none and all of it goes into the spread.
        The same day a year ago has no such doubt: the wave is the same on both."""
        s, seen = self.s, self.seen
        day = seen.day[:n]
        live, weight = self._live(n)
        a, b = now - day, then - day
        slow = s.slow_size**2 * (_matern(a, s.slow_days) - _matern(b, s.slow_days))
        level = _matern(a, s.level_days) - _matern(b, s.level_days)
        wave = self._wave(a) - self._wave(b)
        apart = np.asarray([now - then])
        own_slow = 2 * s.slow_size**2 * float(1 - _matern(apart, s.slow_days)[0])
        own_level = 2 * float(1 - _matern(apart, s.level_days)[0])
        own_wave = 2 * float((self._wave(np.zeros(1)) - self._wave(apart))[0])
        maybe = self._candidates(n)
        half = 0.5
        means, spreads, pulls, seasons, steps = [], [], [], [], []
        for h, w in zip(live.tolist(), weight.tolist(), strict=True):
            inverse, white = self.inverse[h, :n, :n], self.white[h, :n]
            size2 = float(self.sizes[h]) ** 2
            told = inverse @ np.stack([slow + size2 * level, wave], axis=1)
            level_mean, wave_mean = (told * white[:, None]).sum(axis=0)
            both = told[:, 0] + half * told[:, 1]
            var = own_slow + size2 * own_level + half**2 * own_wave - float(both @ both)
            wave_var = max(own_wave - float(told[:, 1] @ told[:, 1]), 0.0)
            season = s.season_doubt**2 * (float(wave_mean) ** 2 + wave_var)
            var += season
            likely = 0.0
            level_mean += half * wave_mean
            if maybe.shape[0]:
                shift, more, likely = self._unsaid(h, n, maybe, both, then)
                level_mean += shift
                var += more
            means.append(level_mean)
            spreads.append(max(var, 1e-12))
            seasons.append(season)
            steps.append(likely)
            pulls.append(w * (both @ inverse))
        mean = float(np.dot(weight, means))
        var = float(np.dot(weight, np.asarray(spreads) + (np.asarray(means) - mean) ** 2))
        if "effort" in seen.conditions:
            f = seen.conditions["effort"][:n]
            near_now, near_then = np.exp(-np.abs(a) / 30.0), np.exp(-np.abs(b) / 30.0)
            gap = float(f @ near_now / max(near_now.sum(), 1e-9) - f @ near_then / max(near_then.sum(), 1e-9))
            var += (s.effort_doubt * gap) ** 2
        pull = np.sum(pulls, axis=0)
        evenly = np.clip((day - then) / (now - then), 0.0, 1.0) if now != then else np.zeros(n)
        return Change(mean, math.sqrt(var), float(np.dot(weight, seasons)) / var,
                      float(np.dot(weight, steps)), pull, min(max(float(pull @ evenly), 0.0), 1.0))

    def _candidates(self, n: int) -> Any:
        side = self.s.step_side
        if not self.numbers.unsaid or n < 2 * side:
            return np.zeros(0, dtype=np.int64)
        at = np.arange(side, n - side + 1)
        day = self.seen.day
        return at[day[at] - day[at - 1] <= self.s.step_gap_days]

    def _unsaid(self, h: int, n: int, at: Any, both: FloatArray,
                then: float) -> tuple[float, float, float]:
        """What a possible sudden step does to a change: added to its middle and to its variance. Every place
        a step could be is weighed by how much better it explains the values than no step at all. The last
        number is how likely there was one after ``then``."""
        s = self.s
        ahead, fits, size = self._step(h)
        b, c = fits[n - 1, at], size[n - 1, at] + 1.0 / s.step_size**2
        years = max(float(self.seen.day[n - 1] - self.seen.day[0]) / YEAR, 0.5)
        often = np.maximum(self.seen.often[at], self.seen.often[at - 1])
        log_odds = 0.5 * b**2 / c - 0.5 * np.log(s.step_size**2 * c) + np.log(often * years / at.shape[0])
        top = max(float(log_odds.max()), 0.0)
        odds = np.exp(log_odds - top)
        share = odds / (odds.sum() + math.exp(-top))
        along = ahead[:n, at].T @ both
        shift = -along * b / c
        mean = float(share @ shift)
        rest = 1.0 - float(share.sum())
        likely = float(share[self.seen.day[at] > then].sum())
        return mean, float(share @ (along**2 / c + (shift - mean) ** 2)) + rest * mean**2, likely


def seen_of(days: Sequence[float], values: Sequence[float], noise: Sequence[float],
            conditions: Sequence[dict[str, float]], sensors: Sequence[str], often: Sequence[float],
            numbers: KindNumbers) -> Seen:
    names: dict[str, int] = {}
    return Seen(np.asarray(days, dtype=np.float64), np.asarray(values, dtype=np.float64),
                np.asarray(noise, dtype=np.float64),
                {name: np.asarray([c.get(name, 0.0) for c in conditions], dtype=np.float64)
                 for name in numbers.conditions},
                np.asarray([names.setdefault(w, len(names)) for w in sensors], dtype=np.float64),
                np.asarray(often, dtype=np.float64))
