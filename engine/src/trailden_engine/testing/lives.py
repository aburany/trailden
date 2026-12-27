"""Made-up athletes with a known truth, for the progress model: whole training lives of 2 to 12 years.

Every workout is made second by second (heart rate that lags and drifts, hills, wind, stops at lights, a bad
sensor now and then) and goes through the engine's own cleaning and marker code. The one thing a life knows
that the model doesn't is ``truth``: ln(ability) of each sport on each day. Nothing the noise does is in it.

``LIVES`` names the lives; ``make_life(name, seed)`` draws an athlete and their workouts. The numbers of the
noise are our guesses at real life, on the pessimistic side; each athlete draws their own.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from trailden_engine.load.grade import cost_ratio
from trailden_engine.model import Activity, FloatArray, PoolLength, PoolSwim
from trailden_engine.progress.markers import ActivityMarkers, by_hand, markers_of, walking_cost
from trailden_engine.progress.settings import MarkerSettings
from trailden_engine.testing.arrays import make_activity

FIRST_DAY = datetime(2020, 1, 6, tzinfo=UTC)
STEP = 5  # the streams are made every 5 seconds and drawn straight in between
Curve = Callable[[float], float]


def flat(_day: float) -> float:
    return 0.0


@dataclass(frozen=True)
class Sport:
    """How one sport is trained over a life. Every curve takes the day since the start."""

    family: str
    ability: Curve = flat  # ln, against day 0
    per_week: Curve = lambda _d: 3.0
    efforts: Callable[[float], dict[str, float]] = lambda _d: {"easy": 0.6, "steady": 0.2, "tempo": 0.1,
                                                              "intervals": 0.05, "long": 0.05}
    hills: Curve = lambda _d: 0.015  # the size of the grade (0.015: gently rolling)
    sensor: Callable[[float], tuple[str, float]] = lambda _d: ("a", 0.0)  # its name, and beats it reads high
    effort_shift: Curve = flat  # everything this much harder (0.05) or easier, on purpose
    power_share: Curve = lambda _d: 1.0  # rides: how many have a power meter
    indoor_share: Curve = lambda _d: 0.0
    lock_share: float = 0.0  # runs whose wrist sensor follows the step rate
    bad_share: float = 0.02  # workouts whose heart rate is plainly wrong
    pool: Curve = lambda _d: 25.0  # swims: the length of the usual pool (one swim in eight is elsewhere)
    rests: Curve = lambda _d: 1.0  # swims: how long the rests at the wall are, against the usual
    lost_turns: float = 0.01  # swims: how often the watch loses a turn
    drills: float = 0.12  # swims: repeats swum slowly on purpose
    breast: Curve = lambda _d: 0.15  # swims: the share of repeats in breaststroke, a fifth slower
    named: bool = True  # swims: whether the file names the stroke of a length
    set_to: Callable[[float], float | None] = lambda _d: None  # swims: a pool the watch is wrongly set to
    meter: Callable[[float], tuple[str, float]] = lambda _d: ("meter", 0.0)  # rides: the power meter's name,
    # and how much more it reads (ln)


@dataclass(frozen=True)
class Life:
    name: str
    years: float
    sports: tuple[Sport, ...]
    heat: float | None = None  # beats added at the height of summer; None: each athlete draws their own
    note: str = ""
    first: datetime = FIRST_DAY


@dataclass
class Traits:
    """One athlete: drawn once per seed."""

    base: float  # heart rate at no output, running
    hills: float  # how much hills cost them, against Minetti's curve
    drift: float  # share the heart rate over the base goes up per hour
    heat: float
    heat_peak: float
    day_bpm: float
    ground: float  # wind, ground and GPS, per workout
    form: float  # how much a good or bad fortnight does
    mood_bpm: float  # sleep, stress, coffee, medicine: beats that come and go over a month or two
    swim_habit: float  # how much harder or easier they choose to swim for weeks on end, without a plan

    @staticmethod
    def draw(rng: np.random.Generator, heat: float | None) -> Traits:
        return Traits(base=float(rng.normal(60, 8)), hills=float(rng.uniform(0.85, 1.2)),
                      drift=float(rng.uniform(0.03, 0.09)),
                      heat=float(rng.uniform(0, 5)) if heat is None else heat,
                      heat_peak=float(rng.normal(200, 12)), day_bpm=float(rng.uniform(2.0, 4.5)),
                      ground=float(rng.uniform(0.01, 0.03)), form=float(rng.uniform(0.004, 0.012)),
                      mood_bpm=float(rng.uniform(0.5, 1.8)), swim_habit=float(rng.uniform(0.01, 0.04)))


@dataclass
class MadeLife:
    life: Life
    markers: list[ActivityMarkers] = field(default_factory=list)
    truth: dict[str, FloatArray] = field(default_factory=dict)  # by family: ln(ability) per day
    first: datetime = FIRST_DAY

    @property
    def days(self) -> int:
        return round(self.life.years * 365.25)


# ---------------------------------------------------------------- streams


def _wobble(rng: np.random.Generator, n: int, sd: float, tau: float) -> FloatArray:
    """A smooth random line of ``n`` steps with a memory of ``tau`` steps."""
    width = max(3, min(int(3 * tau), 4 * n))
    kernel = np.exp(-np.arange(width) / tau)
    kernel /= math.sqrt(float((kernel**2).sum()))
    out: FloatArray = np.convolve(rng.normal(0, sd, n + width), kernel, "full")[width:width + n]
    return out


def _lag(wanted: FloatArray, tau_s: float) -> FloatArray:
    kernel = np.exp(-np.arange(0, 6 * tau_s, STEP) / tau_s)
    kernel /= kernel.sum()
    padded = np.concatenate((np.full(kernel.shape[0], wanted[0] * 0.6), wanted))
    out: FloatArray = np.convolve(padded, kernel, "full")[kernel.shape[0]:kernel.shape[0] + wanted.shape[0]]
    return out


def _fine(values: FloatArray, seconds: int) -> FloatArray:
    return np.interp(np.arange(seconds), np.arange(values.shape[0]) * STEP, values)


def _plan(rng: np.random.Generator, effort: str, minutes: float) -> FloatArray:
    """The wanted share of threshold effort, per step."""
    n = int(minutes * 60 / STEP)
    level = {"easy": 0.74, "steady": 0.81, "tempo": 0.76, "intervals": 0.74, "long": 0.72,
             "race": 0.95}[effort]
    if effort == "race" and minutes > 50:
        level = 0.90
    out = np.full(n, level * (1 + rng.normal(0, 0.035)))
    if effort == "tempo":
        a = int(n * 0.35)
        out[a:a + int(20 * 60 / STEP)] = 0.92
    if effort == "intervals":
        at = int(15 * 60 / STEP)
        for _ in range(5):
            out[at:at + int(180 / STEP)] = 1.03
            out[at + int(180 / STEP):at + int(300 / STEP)] = 0.6
            at += int(300 / STEP)
    return out[:n]


def _stops(rng: np.random.Generator, n: int, every_min: float) -> list[tuple[int, int]]:
    out = []
    at = rng.exponential(every_min * 60 / STEP)
    while at < n - 60:
        length = int(rng.uniform(8, 70) / STEP)
        out.append((int(at), int(at) + length))
        at += length + rng.exponential(every_min * 60 / STEP)
    return out


def _heart(rng: np.random.Generator, load: FloatArray, traits: Traits, base: float, reach: float,
           extra: float, bad: bool) -> FloatArray:
    """Heart rate from the share of threshold effort: straight above the base, late, and drifting up."""
    minutes = np.arange(load.shape[0]) * STEP / 60.0
    over = reach * load * (1 + traits.drift * np.clip(minutes - 15, 0, None) / 60.0)
    hr = base + _lag(over, float(rng.uniform(30, 55))) + extra + _wobble(rng, load.shape[0], 1.2, 12)
    hr = np.minimum(hr, 191.0 + extra)
    if bad:
        kind = rng.integers(3)
        if kind == 0:
            hr = hr + rng.choice([-18.0, -12.0, 14.0])
        elif kind == 1:
            a = int(rng.integers(0, max(1, load.shape[0] - 40)))
            hr[a:a + 40] = rng.uniform(195, 215)
        else:
            hr = 0.4 * hr + 0.6 * float(np.median(hr)) - 6
    return hr


def _run(rng: np.random.Generator, t: Traits, ability: float, effort: str, hills: float, extra: float,
         start: datetime, *, shift: float, lock: bool, bad: bool, indoor: bool) -> Activity:
    minutes = {"easy": rng.uniform(30, 60), "steady": rng.uniform(35, 60), "tempo": 60.0, "intervals": 52.0,
               "long": rng.uniform(80, 130), "race": float(rng.choice([24.0, 48.0, 105.0]))}[effort]
    want = _plan(rng, effort, float(minutes)) * math.exp(shift)
    n = want.shape[0]
    seconds = n * STEP
    load = want * (1 + _wobble(rng, n, 0.025, 8))
    metres = np.cumsum(np.full(n, 2.8 * STEP))
    waves = rng.uniform(300, 2500, 4)
    grade = hills * np.sum([np.sin(2 * math.pi * (metres / w + rng.uniform())) for w in waves], axis=0) / 1.4
    if indoor:
        grade[:] = 0
    cost = np.asarray(cost_ratio(grade)) ** t.hills
    held = cost ** float(rng.uniform(0.6, 1.0))  # runners let the effort rise a little uphill
    speed = 3.5 * math.exp(ability) * load / held
    felt = load * cost / held
    active = np.ones(n, dtype=bool)
    paused = rng.uniform() < 0.5
    for a, b in ([] if effort == "race" else _stops(rng, n, 14)):
        speed[a:b], felt[a:b] = 0.0, 0.35
        if paused:
            active[a:b] = False
    hr = _heart(rng, felt, t, t.base, 165 - t.base, extra, bad)
    shown = speed * math.exp(rng.normal(0, t.ground)) * (1 + _wobble(rng, n, 0.02, 2))
    fine = np.clip(_fine(shown, seconds), 0, None)
    altitude = 200 + np.cumsum(_fine(speed * grade, seconds)) + _fine(_wobble(rng, n, 0.6, 30), seconds)
    cadence = _fine(82 + _wobble(rng, n, 1.5, 10), seconds)
    beat = _fine(hr, seconds)
    if lock:
        beat = 2 * cadence + rng.normal(0, 0.6, seconds)
    return make_activity(
        sport="running", sub_sport="treadmill" if indoor else "generic", seconds=seconds, start=start,
        speed=fine, heart_rate=np.round(beat), cadence=np.round(cadence), altitude=np.round(altitude * 5) / 5,
        active=np.repeat(active, STEP), has_gps=not indoor)


def _ride(rng: np.random.Generator, t: Traits, ability: float, effort: str, hills: float, extra: float,
          start: datetime, *, power: bool, bad: bool, indoor: bool, reads: float) -> Activity:
    minutes = float(rng.uniform(50, 75) if indoor else {"long": rng.uniform(150, 240), "race": 60.0}.get(
        effort, rng.uniform(60, 130)))
    want = _plan(rng, effort, minutes) * 0.95
    n = want.shape[0]
    seconds = n * STEP
    load = want * (1 + _wobble(rng, n, 0.03, 10))
    grade = np.zeros(n)
    if not indoor:
        waves = rng.uniform(60, 400, 4)
        steps = np.arange(n)
        grade += 0.008 * np.sum([np.sin(2 * math.pi * (steps / w + rng.uniform())) for w in waves], axis=0)
        at = int(rng.uniform(600, 1500) / STEP)
        while at < n - 300 and hills > 0:  # real climbs: some minutes long, then down again
            if rng.uniform() < min(1.0, hills * 30):
                up = int(rng.uniform(5, 22) * 60 / STEP)
                steep = float(rng.uniform(0.035, 0.08))
                grade[at:at + up] = steep + _wobble(rng, grade[at:at + up].shape[0], 0.008, 6)
                down = grade[at + up:at + up + up // 3]
                down[:] = -steep * 0.9
                load[at:at + up] *= 1.08
                load[at + up:at + up + up // 3] *= 0.3
                at += up + up // 3
            at += int(rng.uniform(300, 1200) / STEP)
        load = np.clip(load * (1 + _wobble(rng, n, 0.17, 4)), 0, None)
        load[rng.uniform(size=n) < 0.05] = 0.0
    watts = 240 * math.exp(ability) * load
    active = np.ones(n, dtype=bool)
    speed = _ride_speed(watts, grade, float(rng.normal(0, 2.0)), 85 * math.exp(rng.normal(0, 0.015)))
    paused = rng.uniform() < 0.6
    for a, b in ([] if indoor else _stops(rng, n, 18)):
        watts[a:b], speed[a:b], load[a:b] = 0.0, 0.0, 0.1
        if paused:
            active[a:b] = False
    base = t.base + 18
    hr = _heart(rng, load, t, base, 162 - base, extra + (4.0 if indoor else 0.0), bad)
    altitude = 200 + np.cumsum(_fine(speed * grade, seconds)) + _fine(_wobble(rng, n, 0.6, 30), seconds)
    shown = np.round(np.clip(_fine(watts, seconds) * math.exp(reads + rng.normal(0, 0.012)), 0, None))
    return make_activity(
        sport="cycling", sub_sport="indoor_cycling" if indoor else "generic", seconds=seconds, start=start,
        power=shown if power else None, heart_rate=np.round(_fine(hr, seconds)),
        speed=None if indoor else np.clip(_fine(speed, seconds), 0, None),
        altitude=None if indoor else np.round(altitude * 5) / 5, active=np.repeat(active, STEP),
        has_gps=not indoor)


def _ride_speed(watts: FloatArray, grade: FloatArray, wind: float, mass: float) -> FloatArray:
    """The steady speed of a bike at some power, grade and head wind (a few Newton steps)."""
    force = mass * 9.81 * (grade + 0.0055)
    v = np.full(watts.shape[0], 7.0)
    for _ in range(12):
        f = force * v + 0.22 * (v + wind) * np.abs(v + wind) * v - watts
        slope = force + 0.22 * (3 * v**2 + 4 * v * wind + wind**2)
        v = np.clip(v - f / np.where(np.abs(slope) < 5, 5, slope), 0.8, 18)
    kernel = np.full(5, 0.2)
    out: FloatArray = np.convolve(np.pad(v, 2, mode="edge"), kernel, "valid")
    return out


def _hike(rng: np.random.Generator, t: Traits, ability: float, hills: float, extra: float, start: datetime,
          *, bad: bool, walk: bool) -> Activity:
    minutes = float(rng.uniform(40, 80) if walk else rng.uniform(120, 300))
    n = int(minutes * 60 / STEP)
    seconds = n * STEP
    grade = np.full(n, 0.0) + _wobble(rng, n, 0.01, 40)
    if not walk:
        at = int(rng.uniform(5, 25) * 60 / STEP)
        while at < n - 200:
            up = int(rng.uniform(20, 80) * 60 / STEP)
            steep = float(rng.uniform(0.08, 0.22))
            part = grade[at:at + up]
            part[:] = steep + _wobble(rng, part.shape[0], 0.03, 20)
            down = grade[at + up:at + 2 * up]
            down[:] = -steep + _wobble(rng, down.shape[0], 0.03, 20)
            at += 2 * up + int(rng.uniform(5, 30) * 60 / STEP)
    share = float(np.clip(rng.normal(0.42 if walk else 0.62, 0.05), 0.3, 0.8))
    load = share * (1 + _wobble(rng, n, 0.07, 20))
    going_down = grade < -0.03
    load[going_down] *= 0.7
    trail = math.exp(rng.normal(0, 0.045))  # the ground, the backpack, the company
    speed = np.clip(9.0 * math.exp(ability) * load / walking_cost(grade), 0.1, 1.7)
    felt = speed * walking_cost(grade) / (9.0 * math.exp(ability))
    speed = speed * trail
    active = np.ones(n, dtype=bool)
    for a, b in _stops(rng, n, 25):
        b = min(n, b + int(rng.exponential(120) / STEP))
        speed[a:b], felt[a:b] = 0.0, 0.2
    hr = _heart(rng, felt, t, t.base + 5, 160 - t.base, extra, bad)
    altitude = 400 + np.cumsum(_fine(speed * grade, seconds)) + _fine(_wobble(rng, n, 0.8, 60), seconds)
    return make_activity(
        sport="walking" if walk else "hiking", seconds=seconds, start=start,
        speed=np.clip(_fine(speed * (1 + _wobble(rng, n, 0.06, 2)), seconds), 0, None),
        heart_rate=np.round(_fine(hr, seconds)), altitude=np.round(altitude * 5) / 5,
        active=np.repeat(active, STEP))


def _swim(rng: np.random.Generator, ability: float, shift: float, start: datetime, *, pool_m: float,
          rests: float, lost: float, drills: float, breast: float, named: bool,
          set_to: float | None) -> Activity:
    """``rests``: how long the rests are against the usual; ``lost``: how often the watch loses a turn;
    ``drills``: how many repeats are swum slowly on purpose (kickboard, technique); ``breast``: how many in
    breaststroke. A watch guesses the stroke from the arms: mostly right for the two strokes, anything for a
    drill (``named``: it writes its guess into the file). ``set_to``: the pool it is wrongly set to."""
    total = float(rng.uniform(700, 2400))
    effort = 0.86 * math.exp(shift + rng.normal(0, 0.028))
    lengths: list[PoolLength] = []
    clock = start.timestamp()
    swum = 0.0
    usual = float(rng.choice([100, 200, 400, 1000]))
    usual_rest = float(rng.uniform(10, 45)) * rests
    bad_day = lost * (8.0 if rng.uniform() < 0.05 else 1.0)  # another swimmer in the lane, a loose strap
    shown = pool_m
    if rng.uniform() < 0.02:  # the watch was set to another pool
        shown = 50.0 if pool_m < 30 else 25.0
    if set_to is not None:
        shown = set_to
    owed = 0.0
    while swum < total:
        repeat = max(pool_m, float(rng.choice([usual, usual, usual / 2])))
        drawn = float(rng.uniform())
        slow, really = 1.0, "freestyle"
        if drawn < drills:
            slow, really = float(rng.uniform(1.12, 1.6)), "drill"
        elif drawn < drills + breast:
            slow, really = 1.25, "breaststroke"
        for number in range(int(repeat / pool_m)):
            speed = 1.10 * math.exp(ability) * effort * (repeat / 100) ** -0.05
            speed *= math.exp(0.10 * (usual_rest / 40 - 0.6)) * (0.975 if pool_m > 30 else 1.0)
            took = slow * pool_m / speed * math.exp(rng.normal(0, 0.035)) * (0.94 if number == 0 else 1.0)
            clock += took
            swum += pool_m
            seen = really if really != "drill" else str(rng.choice(["drill", "mixed", "freestyle"]))
            if rng.uniform() < 0.04:
                seen = str(rng.choice(["freestyle", "breaststroke", "backstroke", "mixed"]))
            stroke = seen if named else None
            if rng.uniform() < bad_day:  # the turn is missed: this length and the next are one
                owed += took
                continue
            took, owed = took + owed, 0.0
            if rng.uniform() < bad_day / 2:  # a turn too many
                part = took * float(rng.uniform(0.3, 0.7))
                lengths.append(PoolLength(True, clock - took, part, part, stroke))
                lengths.append(PoolLength(True, clock - took + part, took - part, took - part, stroke))
            else:
                lengths.append(PoolLength(True, clock - took, took, took, stroke))
        rest = usual_rest * float(rng.uniform(0.6, 1.6)) if slow == 1.0 else usual_rest
        lengths.append(PoolLength(False, clock, rest, rest))
        clock += rest
    seconds = int(clock - start.timestamp()) + 1
    made = make_activity(sport="swimming", sub_sport="lap_swimming", seconds=seconds, start=start,
                         speed=np.full(seconds, 1.0), has_gps=False)
    return replace(made, streams=replace(made.streams, pool=PoolSwim(shown, "metric", tuple(lengths))))


# ---------------------------------------------------------------- lives


def ramp(points: list[tuple[float, float]]) -> Curve:
    """A line through (day, value) points, level outside them."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return lambda day: float(np.interp(day, xs, ys))


def _winter(day: float) -> bool:
    return (day % 365.25) < 60 or (day % 365.25) > 320  # day 0 is 6 January


EASY = {"easy": 0.85, "long": 0.15}
HARD = {"easy": 0.3, "steady": 0.35, "tempo": 0.2, "intervals": 0.05, "race": 0.1}


def _shift(points: dict[int, float]) -> Curve:
    """A level that changes over six weeks from each given day on."""
    line: list[tuple[float, float]] = []
    level = 0.0
    for day, to in sorted(points.items()):
        line += [(float(day), level), (float(day + 42), to)]
        level = to
    return ramp(line)


def _wander(seed: int, size: float) -> Curve:
    rng = np.random.default_rng(seed)
    waves = [(rng.uniform(250, 1400), rng.uniform(0, 2 * math.pi), rng.uniform(0.4, 1.0)) for _ in range(4)]
    return lambda d: size * sum(a * math.sin(2 * math.pi * d / w + p) for w, p, a in waves)


def _uneven(seed: int, a_year: float, summer: float = 0.0) -> Curve:
    """About ``a_year`` workouts a year, as a life leaves them: a break of two to five months in most years,
    busy and quiet stretches, and more of them in summer (``summer`` up to 1) or in winter (below 0)."""
    rng = np.random.default_rng([seed, round(a_year * 10)])
    breaks = [(at, at + float(rng.uniform(60, 150))) for year in range(12) if rng.uniform() < 0.7
              for at in [365.25 * year + float(rng.uniform(0, 300))]]
    busy = np.exp(rng.normal(0, 0.5, 80))  # one factor for every eight weeks

    def per_week(day: float) -> float:
        if any(a <= day < b for a, b in breaks):
            return 0.0
        wave = 1 + summer * math.sin(2 * math.pi * (day - 100) / 365.25)
        return a_year / 52 * 1.1 * float(busy[int(day // 56) % 80]) * wave
    return per_week


def _watch(at: float, reads: float, before: str, after: str) -> Callable[[float], tuple[str, float]]:
    return lambda d: (before, 0.0) if d < at else (after, reads)


# Workouts a year of the athlete this app is made for: swims, rides, hikes and walks, runs.
HIS_YEARS: dict[int, tuple[int, int, int, int]] = {
    2015: (1, 29, 0, 0), 2016: (10, 6, 1, 5), 2017: (10, 4, 5, 4), 2018: (2, 8, 6, 1), 2019: (0, 3, 8, 0),
    2020: (8, 15, 19, 1), 2021: (39, 27, 10, 1), 2022: (41, 12, 19, 0), 2023: (53, 50, 8, 0),
    2024: (104, 11, 19, 0), 2025: (112, 6, 19, 0), 2026: (98, 26, 25, 0)}
HIS_FIRST = datetime(2015, 1, 1, tzinfo=UTC)
HIS_ILL = (3865, 3865 + 84)  # ``his_illness``: from 1 August 2025
TYPED_IN = 0.21  # of his swims have no file


def his_days(seed: int, sport: int, typed_in: float = TYPED_IN) -> tuple[set[int], set[int]]:
    """The days of one of his sports, exactly as many a year as ``HIS_YEARS`` says, some months full and some
    nearly empty, and none in the last month (he is ill). Swims typed in without a file come second."""
    rng = np.random.default_rng([seed, sport, 77])
    found: list[int] = []
    for year, counts in HIS_YEARS.items():
        a = (datetime(year, 1, 1, tzinfo=UTC) - HIS_FIRST).days
        b = (datetime(year, 11, 27, tzinfo=UTC) - HIS_FIRST).days if year == max(HIS_YEARS) \
            else (datetime(year + 1, 1, 1, tzinfo=UTC) - HIS_FIRST).days
        busy = np.exp(rng.normal(0, 0.45, 13))[(np.arange(a, b) - a) // 30]
        if sport in (1, 2):  # rides and hikes: more in summer
            busy = busy * (1 + 0.7 * np.sin(2 * math.pi * (np.arange(b - a) - 105) / 365.25))
        found += rng.choice(np.arange(a, b), min(counts[sport], b - a), replace=False,
                            p=busy / busy.sum()).tolist()
    if sport != 0:
        return set(found), set()
    typed = set(rng.choice(found, round(typed_in * len(found)), replace=False).tolist())
    return set(found) - typed, typed


def _on(days: set[int]) -> Curve:
    return lambda day: 7.0 if int(day) in days else 0.0


def _his(seed: int) -> dict[str, Life]:
    """His rhythm (``HIS_YEARS``), twelve years of it, with one thing going on in each life."""
    swims, rides, hikes, runs = (_on(his_days(seed, i)[0]) for i in range(4))
    at = (datetime(2025, 2, 1, tzinfo=UTC) - HIS_FIRST).days  # when it happens: 22 months before the end
    ill, back = HIS_ILL

    def swim(ability: Curve = flat, **more: Any) -> Sport:
        return Sport("swim", ability, more.pop("per_week", swims), **more)

    def ride(ability: Curve = flat, **more: Any) -> Sport:
        return Sport("ride", ability, more.pop("per_week", rides),
                     **{"hills": lambda _d: 0.02, "power_share": lambda _d: 0.7, **more})

    def hike(ability: Curve = flat, **more: Any) -> Sport:
        return Sport("walk_hike", ability, more.pop("per_week", hikes), **more)

    def pause(curve: Curve) -> Curve:
        return lambda d: 0.0 if ill <= d < back and int(d) % 25 else curve(d)

    def lost(size: float) -> Curve:  # down while ill, back at the old level four months after
        return ramp([(ill, 0.0), (back, -size), (back + 120, 0.0)])

    def summer(day: float) -> float:
        return 0.04 * math.sin(2 * math.pi * (day - 105) / 365.25)

    lives = [
        ("his_flat", (swim(), ride(), hike(), Sport("run", per_week=runs)), "nothing changes"),
        ("his_better", (swim(_shift({at: 0.06})), ride(_shift({at: 0.08})), hike(_shift({at: 0.12}))),
         "swims +6 %, rides +8 %, hikes +13 % in early 2025"),
        ("his_worse", (swim(_shift({at: -0.06})), ride(_shift({at: -0.08}))), "swims -6 %, rides -8 %"),
        ("his_slowly", (swim(lambda d: 0.02 * d / 365.25), ride(lambda d: 0.02 * d / 365.25),
                        hike(lambda d: 0.02 * d / 365.25)), "+2 % a year in all three"),
        ("his_illness", (swim(lost(0.08), per_week=pause(swims)), ride(lost(0.08), per_week=pause(rides)),
                         hike(lost(0.06), per_week=pause(hikes))),
         "ill for 12 weeks in autumn 2025, 8 % lost, back after four months"),
        ("his_to_crawl", (swim(breast=lambda d: 0.6 if d < at else 0.1),), "breaststroke, then front crawl"),
        ("his_to_crawl_unnamed", (swim(breast=lambda d: 0.6 if d < at else 0.1, named=False),),
         "the same, the files don't name the stroke"),
        ("his_pool_set_wrong", (swim(pool=lambda d: 100 / 3 if at <= d < at + 120 else 25.0,
                                     set_to=lambda d: 25.0 if at <= d < at + 120 else None),),
         "four months in a 33 m pool, the watch at 25 m"),
        ("his_club", (swim(effort_shift=lambda d: 0.05 if d >= at else 0.0),), "swims 5 % harder: a club"),
        ("his_new_meter", (ride(meter=lambda d: ("m1", 0.0) if d < at else ("m2", 0.05)),),
         "a new power meter that reads 5 % more"),
        ("his_summer_form", (ride(summer), hike(summer)), "4 % fitter every summer"),
    ]
    return {name: Life(name, 11.99, sports, note=note, first=HIS_FIRST) for name, sports, note in lives}


def _runners(seed: int) -> dict[str, Life]:
    """Someone who runs or rides several times a week: many workouts, one thing going on in each life."""
    run, ride = "run", "ride"
    listed = [
        Life("steady_progress", 4, (Sport(run, ramp([(0, 0), (1461, 0.24)])),), note="+6 % a year"),
        Life("plateau", 4, (Sport(run),), note="flat"),
        Life("injury", 4, (Sport(run, ramp([(700, 0), (770, -0.12), (980, -0.02)]),
                                 lambda d: 0.0 if 690 < d < 765 else 3.0),),
             note="10 weeks off, -12 %, then back"),
        Life("easy_winters", 4, (Sport(run, efforts=lambda d: EASY if _winter(d) else HARD,
                                       effort_shift=lambda d: -0.05 if _winter(d) else 0.0),), note="flat"),
        Life("only_easy", 4, (Sport(run, efforts=lambda _d: EASY),), note="flat"),
        Life("only_races", 4, (Sport(run, per_week=lambda _d: 0.6, efforts=lambda _d: {"race": 1.0}),),
             note="flat"),
        Life("more_hills", 3, (Sport(run, hills=lambda d: 0.008 if d < 550 else 0.035),), note="flat"),
        Life("new_watch", 4, (Sport(run, sensor=_watch(800, 4.0, "a", "b")),),
             note="flat, HR reads 4 high from day 800"),
        Life("new_strap_unsaid", 4, (Sport(run, sensor=_watch(800, -4.0, "a?", "a?")),),
             note="flat, HR reads 4 low, the files don't say"),
        Life("cadence_lock", 3, (Sport(run, lock_share=0.25, bad_share=0.10),), note="flat, bad wrist HR"),
        Life("hot_summers", 5, (Sport(run),), heat=9.0, note="flat"),
        Life("one_a_week", 4, (Sport(run, per_week=lambda _d: 1.0),), note="flat"),
        Life("one_a_month", 5, (Sport(run, per_week=lambda _d: 0.25),), note="flat"),
        Life("run_five_percent", 4, (Sport(run, _shift({700: 0.05, 1100: 0.0})),),
             note="+5 % in 6 weeks at day 700, lost again at 1100"),
        Life("run_wander", 6, (Sport(run, _wander(seed, 0.035)),), note="goes up and down for years"),
        Life("ride_plateau", 4, (Sport(ride, per_week=lambda _d: 2.0),), note="flat, power"),
        Life("ride_partly_power", 4, (Sport(ride, _shift({800: 0.06}), lambda _d: 2.0, hills=lambda _d: 0.02,
                                            power_share=lambda _d: 0.5, indoor_share=lambda _d: 0.2),),
             note="half the rides have power; +6 % at day 800"),
        Life("ride_no_power", 4, (Sport(ride, _shift({800: 0.06}), lambda _d: 2.0, hills=lambda _d: 0.03,
                                        power_share=lambda _d: 0.0),), note="no power; +6 % at day 800"),
        Life("ride_indoor_winter", 4, (Sport(ride, per_week=lambda _d: 2.0,
                                             indoor_share=lambda d: 0.8 if _winter(d) else 0.05),),
             note="flat, indoors in winter"),
        Life("ride_no_power_far", 4, (Sport(ride, _shift({800: 0.13}), lambda _d: 2.0, hills=lambda _d: 0.03,
                                            power_share=lambda _d: 0.0),), note="no power; +14 % at day 800"),
        Life("two_sports", 4, (Sport(run, _shift({700: 0.06}), lambda _d: 2.0),
                               Sport(ride, _shift({700: -0.05}), lambda _d: 2.0)),
             note="run +6 %, ride -5 % at day 700"),
    ]
    return {life.name: life for life in listed}


def _mixed(seed: int) -> dict[str, Life]:
    run, ride, hike, swim = "run", "ride", "walk_hike", "swim"
    swims, rides, hikes = _uneven(seed, 35, -0.4), _uneven(seed, 20, 0.6), _uneven(seed, 20.5, 0.5)
    runs = _uneven(seed, 1.2)

    his = [
        Life("swim_flat", 6, (Sport(swim, per_week=swims),), note="flat"),
        Life("swim_better", 6, (Sport(swim, _shift({1100: 0.05}), swims),), note="+5 % at day 1100"),
        Life("swim_slowly_better", 6, (Sport(swim, ramp([(0, 0), (2190, 0.24)]), swims),),
             note="+4 % a year"),
        Life("swim_easy_phase", 6, (Sport(swim, per_week=swims, effort_shift=lambda d: -0.05
                                          if 1000 < d < 1200 else 0.0),),
             note="flat, 6 months of easy swims"),
        Life("swim_new_pool", 6, (Sport(swim, per_week=swims, pool=lambda d: 25.0 if d < 1100 else 50.0),),
             note="flat, from a 25 m to a 50 m pool"),
        Life("swim_miscounted", 6, (Sport(swim, per_week=swims, lost_turns=0.05, drills=0.25),),
             note="flat, a watch that loses 1 turn in 20, many drills"),
        Life("swim_longer_rests", 6, (Sport(swim, per_week=swims, rests=lambda d: 1.0 if d < 1100
                                            else 2.0),),
             note="flat, twice the rest from day 1100"),
        Life("swim_back_again", 6, (Sport(swim, ramp([(900, 0), (1150, -0.08), (1400, 0)]),
                                          lambda d: 0.0 if 900 < d < 1150 else swims(d)),),
             note="8 months off, -8 %, then back"),
        Life("ride_flat", 6, (Sport(ride, per_week=rides),), note="flat, power"),
        Life("ride_better", 6, (Sport(ride, _shift({1100: 0.08}), rides),), note="+8 % at day 1100, power"),
        Life("ride_climbs", 6, (Sport(ride, per_week=rides, hills=lambda _d: 0.03,
                                      power_share=lambda _d: 0.0),), note="flat, no power"),
        Life("ride_climbs_better", 6, (Sport(ride, _shift({1100: 0.13}), rides, hills=lambda _d: 0.03,
                                             power_share=lambda _d: 0.0),),
             note="+14 % at day 1100, no power"),
        Life("ride_new_watch", 6, (Sport(ride, per_week=rides, sensor=_watch(1100, 4.0, "a", "b")),),
             note="flat, HR reads 4 high from day 1100"),
        Life("ride_strap_unsaid", 6, (Sport(ride, per_week=rides,
                                            sensor=_watch(1100, -4.0, "a?", "a?")),),
             note="flat, HR reads 4 low, the files don't say"),
        Life("ride_hot_summers", 6, (Sport(ride, per_week=rides),), heat=9.0, note="flat"),
        Life("hike_flat", 6, (Sport(hike, per_week=hikes),), note="flat"),
        Life("hike_better", 6, (Sport(hike, _shift({1100: 0.12}), hikes),), note="+13 % at day 1100"),
        Life("his_mix", 6, (Sport(swim, per_week=swims), Sport(ride, per_week=rides, hills=lambda _d: 0.02,
                                                               power_share=lambda _d: 0.5),
                            Sport(hike, per_week=hikes), Sport(run, per_week=runs)), note="flat, all sports"),
        Life("his_mix_moves", 6, (Sport(swim, _shift({1100: 0.05}), swims),
                                  Sport(ride, _shift({1100: -0.08}), rides), Sport(hike, per_week=hikes)),
             note="swim +5 %, ride -8 % at day 1100"),
    ]
    return {life.name: life for life in his}


def _lives(seed: int) -> dict[str, Life]:
    return {**_his(seed), **_mixed(seed), **_runners(seed)}


# The athlete this app is made for; then the same sports with few workouts a year, and two runners, as
# a check.
HIS: tuple[str, ...] = tuple(_his(0))
MIXED: tuple[str, ...] = (*_mixed(0), "injury", "run_wander")
LIVES: tuple[str, ...] = tuple(_lives(0))


def make_life(name: str, seed: int, settings: MarkerSettings | None = None,
              watcher: Callable[[Activity], None] | None = None, rough: float = 1.0) -> MadeLife:
    """One athlete living one life. The same name and seed always give the same markers. ``rough``: everything
    that is not progress (days, months, wind, heat) is this many times as large as we guess."""
    life = _lives(seed)[name]
    rng = np.random.default_rng([seed, LIVES.index(name)])
    drawn = Traits.draw(rng, life.heat)
    traits = replace(drawn, heat=drawn.heat * rough, day_bpm=drawn.day_bpm * rough, form=drawn.form * rough,
                     ground=drawn.ground * rough, mood_bpm=drawn.mood_bpm * rough)
    made = MadeLife(life, first=life.first)
    s = settings or MarkerSettings()
    days = made.days
    for sport in life.sports:
        made.truth[sport.family] = np.asarray([sport.ability(float(d)) for d in range(days)])
        form = _wobble(rng, days, traits.form, 10)
        mood = _wobble(rng, days, traits.mood_bpm, 40)
        habit = _wobble(rng, days, traits.swim_habit, 60) if sport.family == "swim" else np.zeros(days)
        for day in range(days):
            if rng.uniform() >= sport.per_week(day) / 7:
                continue
            start = made.first + timedelta(days=day, hours=float(rng.uniform(6, 19)))
            level = float(made.truth[sport.family][day])
            good_day = float(form[day])
            name_, reads = sport.sensor(day)
            warm = traits.heat * max(0.0, math.cos(2 * math.pi * (day - traits.heat_peak) / 365.25))
            extra = reads + float(mood[day]) + warm * float(rng.uniform(0.6, 1.2))
            extra += float(rng.normal(0, traits.day_bpm))
            mix = sport.efforts(day)
            effort = str(rng.choice(list(mix), p=np.asarray(list(mix.values())) / sum(mix.values())))
            bad = bool(rng.uniform() < sport.bad_share)
            indoor = bool(rng.uniform() < sport.indoor_share(day))
            hills = sport.hills(day) * float(rng.uniform(0.4, 1.6))
            a = level + good_day
            meter = None
            if sport.family == "run":
                activity = _run(rng, traits, a, effort, hills, extra, start, shift=sport.effort_shift(day),
                                lock=bool(rng.uniform() < sport.lock_share), bad=bad, indoor=indoor)
            elif sport.family == "ride":
                meter, more = sport.meter(day)
                activity = _ride(rng, traits, a, effort, hills, extra, start, bad=bad, indoor=indoor,
                                 reads=more, power=indoor or bool(rng.uniform() < sport.power_share(day)))
            elif sport.family == "swim":
                home = sport.pool(day)
                pool_m = home if rng.uniform() < 0.88 else (50.0 if home < 30 else 25.0)
                activity = _swim(rng, a, sport.effort_shift(day) + float(habit[day]), start, pool_m=pool_m,
                                 rests=sport.rests(day), lost=sport.lost_turns, drills=sport.drills,
                                 breast=sport.breast(day), named=sport.named, set_to=sport.set_to(day))
            else:
                activity = _hike(rng, traits, a, hills, extra, start, bad=bad, walk=bool(rng.uniform() < 0.3))
            if watcher is not None:
                watcher(activity)
            made.markers.append(markers_of(activity, s, sensor=name_, meter=meter))
    if name.startswith("his_") and name in HIS:
        made.markers += [by_hand(made.first + timedelta(days=day, hours=8), None, "swim", s)
                         for day in sorted(his_days(seed, 0)[1])
                         if name != "his_illness" or not HIS_ILL[0] <= day < HIS_ILL[1]]
    made.markers.sort(key=lambda m: m.start)
    return made
