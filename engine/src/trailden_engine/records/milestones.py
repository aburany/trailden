"""Stage B: milestones, the Eddington number, and the best month and year.

What long training adds up to, worked out from stored stage-A results alone, like the streaks and the totals:
the same items, the same local days (``trailden_engine.days``), the same sums (``math.fsum``), so every number
here is one of ``totals_of`` (a test holds them equal).

- **Milestones:** fixed ladders of round numbers (1, 2.5, 5 and their tens) for all sports together and for
  each sport: workouts, distance, climbing and moving time (``LADDERS``: which of them a sport has, and where
  each starts). All sports together have no distance and no climbing: adding swim and ride kilometres says
  nothing. ``other`` and ``multisport`` have no distance either (they are a mixture too), and skiing has
  neither distance nor climbing (its lifts are in both). Climbing has one named step, 8,849 m, the height of
  Everest. **A step is reached by the workout that brings the sum to it**, in the order of the start instants
  (two that start together: by ``ref``), on that workout's own local day. A workout added, edited or taken out
  later moves the day a step was reached: it is a fact of today's history, not a log.
- **Explored squares** (``squares_ladder``): the map's squares he has been in
  (``trailden_engine.display.explored``), of all sports together. The same rule, but its steps are given
  apart, since no stage-A result knows them, and there is no "next" for it: it is a fact, not a goal (Ákos,
  2 January 2027).
- **What comes next:** the lowest step not reached, and how much is missing. No forecast of when.
- **The Eddington number:** the largest E such that at least E days have at least E units each, a unit being a
  kilometre (rides, runs, walks and hikes) or 100 m (swims). A day is the sum of the sport's workouts on it.
  With it: how many more days of at least E + 1 units the next number takes.
- **The best month and the best year** of each sport, by distance; a sport without distances by moving time.
  Of two equally good ones, the earlier. Next to them this month and this year. **Today** is the streaks'
  today: the home zone's day at ``now``, or the latest workout's own day when that is later.

Nothing here depends on a setting.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from itertools import accumulate
from typing import Any

from trailden_engine.days import local_day
from trailden_engine.errors import Stage
from trailden_engine.fitness.daily import is_day
from trailden_engine.fitness.model import SCOPE_ALL, sport_scope
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_aware,
    is_number,
    is_whole,
    req_float,
    req_int,
    req_str,
)
from trailden_engine.records.efforts import ActivityEfforts
from trailden_engine.records.items import Dated, HistoryItem, dated, month_of, year_of
from trailden_engine.version import ENGINE_VERSION

MEASURE_WORKOUTS = "workouts"  # a count
MEASURE_DISTANCE = "distance"  # metres
MEASURE_CLIMB = "climb"  # metres
MEASURE_MOVING_TIME = "moving_time"  # seconds
MEASURE_SQUARES = "squares"  # a count of the map's squares
MEASURES: tuple[str, ...] = (MEASURE_WORKOUTS, MEASURE_DISTANCE, MEASURE_CLIMB, MEASURE_MOVING_TIME,
                             MEASURE_SQUARES)

KM = 1000
HOUR = 3600
EVEREST_M = 8849  # Mount Everest, as Nepal and China measured it together in 2020
EVEREST = "everest"
NAMED_GOALS: dict[tuple[str, int], str] = {(MEASURE_CLIMB, EVEREST_M): EVEREST}

_ROUND = tuple(step * 10**power for power in range(8) for step in (10, 25, 50))  # 10, 25, 50, 100, 250, ...


def _rounds(first: int, last: int, unit: int = 1) -> tuple[int, ...]:
    """The round numbers from ``first`` to ``last``, times ``unit``."""
    return tuple(n * unit for n in _ROUND if first <= n <= last)


_WORKOUTS = _rounds(10, 100_000)
_CLIMB = tuple(sorted((*_rounds(1000, 10_000_000), EVEREST_M)))
SQUARE_GOALS = (100, 250, 500, 1000, 2500, 5000)  # of all sports together only


def _distance(first_km: int) -> tuple[int, ...]:
    return _rounds(first_km, 1_000_000, KM)


# Which ladders each scope has, and their steps, lowest first (our choice; round numbers, no source). A family
# that isn't named has its workouts only.
LADDERS: dict[str, dict[str, tuple[int, ...]]] = {
    SCOPE_ALL: {MEASURE_WORKOUTS: _WORKOUTS, MEASURE_MOVING_TIME: _rounds(10, 100_000, HOUR)},
    sport_scope("ride"): {MEASURE_WORKOUTS: _WORKOUTS, MEASURE_DISTANCE: _distance(100),
                          MEASURE_CLIMB: _CLIMB},
    sport_scope("run"): {MEASURE_WORKOUTS: _WORKOUTS, MEASURE_DISTANCE: _distance(50), MEASURE_CLIMB: _CLIMB},
    sport_scope("walk_hike"): {MEASURE_WORKOUTS: _WORKOUTS, MEASURE_DISTANCE: _distance(50),
                               MEASURE_CLIMB: _CLIMB},
    sport_scope("swim"): {MEASURE_WORKOUTS: _WORKOUTS, MEASURE_DISTANCE: _distance(10)},
    sport_scope("row"): {MEASURE_WORKOUTS: _WORKOUTS, MEASURE_DISTANCE: _distance(50)},
}
_DEFAULT_LADDERS = {MEASURE_WORKOUTS: _WORKOUTS}

# The unit of a sport's Eddington number, in metres; a sport that isn't here has none.
EDDINGTON_UNIT_M: dict[str, int] = {"ride": KM, "run": KM, "walk_hike": KM, "swim": 100}

# The families whose best month and year are never by distance: each is a mixture of sports, or has none.
_BY_TIME: frozenset[str] = frozenset({"other", "multisport", "strength"})

_SCOPES: tuple[str, ...] = (SCOPE_ALL, *(sport_scope(family) for family in FAMILIES))


def ladders_of(scope: str) -> dict[str, tuple[int, ...]]:
    """The ladders of a scope: the measures it is followed by, each with its steps, lowest first."""
    expect(scope in _SCOPES, Stage.RECORDS)
    return LADDERS.get(scope, _DEFAULT_LADDERS)


def steps_before(scope: str, measure: str, goal: int) -> int:
    """How many round numbers of its ladder are below ``goal``: how far up it is. The ladder of the squares
    starts at 100, as far up as 100 workouts are."""
    goals = _WORKOUTS if measure == MEASURE_SQUARES else ladders_of(scope)[measure]
    return bisect_left(goals, goal)


def goal_name(measure: str, goal: int) -> str | None:
    """The fixed code of a step that has a name (``everest``), else None."""
    return NAMED_GOALS.get((measure, goal))


@dataclass(frozen=True, repr=False)
class MilestoneStep:
    """A step that was reached: when, and by which workout."""

    goal: int  # in the measure's own unit: a count, metres or seconds
    day: date  # the local day of the workout that reached it
    ref: int  # that workout: the caller's own number (``HistoryItem.ref``)

    def __post_init__(self) -> None:
        expect(is_whole(self.goal) and self.goal > 0 and is_day(self.day) and is_whole(self.ref),
               Stage.RECORDS)

    def __repr__(self) -> str:  # never a value, a day or the workout
        return "MilestoneStep()"

    def to_dict(self) -> dict[str, Any]:
        return {"goal": int(self.goal), "day": self.day.isoformat(), "ref": int(self.ref)}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> MilestoneStep:
        return MilestoneStep(req_int(data["goal"]), date.fromisoformat(req_str(data["day"])),
                             req_int(data["ref"]))


@dataclass(frozen=True, repr=False)
class MilestoneLadder:
    """One measure of one scope: its sum so far, the steps reached and the next one."""

    measure: str
    total: float
    steps: tuple[MilestoneStep, ...]  # lowest first, so in the order they were reached
    next_goal: int | None  # None: the last step of the ladder is reached
    missing: float | None  # how much is still missing to the next step (over 0)

    def __post_init__(self) -> None:
        expect(self.measure in MEASURES and is_number(self.total) and self.total >= 0
               and isinstance(self.steps, tuple) and all(isinstance(s, MilestoneStep) for s in self.steps)
               and all(a.goal < b.goal for a, b in zip(self.steps, self.steps[1:], strict=False))
               and (self.next_goal is None) == (self.missing is None), Stage.RECORDS)
        if self.next_goal is not None:
            expect(is_whole(self.next_goal) and is_number(self.missing) and (self.missing or 0) > 0
                   and all(s.goal < self.next_goal for s in self.steps), Stage.RECORDS)

    def __repr__(self) -> str:
        return f"MilestoneLadder({self.measure})"

    def to_dict(self) -> dict[str, Any]:
        return {"measure": self.measure, "total": finite(self.total),
                "steps": [s.to_dict() for s in self.steps],
                "next_goal": self.next_goal, "missing": finite(self.missing)}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> MilestoneLadder:
        goal, missing = data["next_goal"], data["missing"]
        return MilestoneLadder(
            req_str(data["measure"]), req_float(data["total"]),
            tuple(MilestoneStep.from_dict(s) for s in data["steps"]),
            None if goal is None else req_int(goal), None if missing is None else req_float(missing))


@dataclass(frozen=True, repr=False)
class Eddington:
    """``number`` days with at least ``number`` units each."""

    number: int
    unit_m: int  # a unit in metres: 1000, or 100 for swims
    days_missing: int  # how many more days of at least ``number + 1`` units make it ``number + 1``

    def __post_init__(self) -> None:
        expect(is_whole(self.number) and self.number >= 0 and is_whole(self.unit_m) and self.unit_m > 0
               and is_whole(self.days_missing) and 1 <= self.days_missing <= self.number + 1, Stage.RECORDS)

    def __repr__(self) -> str:
        return "Eddington()"

    def to_dict(self) -> dict[str, Any]:
        return {"number": int(self.number), "unit_m": int(self.unit_m),
                "days_missing": int(self.days_missing)}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> Eddington:
        return Eddington(req_int(data["number"]), req_int(data["unit_m"]), req_int(data["days_missing"]))


@dataclass(frozen=True, repr=False)
class BestPeriod:
    """A month or a year and its sum: metres or seconds (``Bests.measure``)."""

    first_day: date  # the 1st of the month, 1 January of the year
    value: float

    def __post_init__(self) -> None:
        expect(is_day(self.first_day) and self.first_day.day == 1 and is_number(self.value)
               and self.value >= 0, Stage.RECORDS)

    def __repr__(self) -> str:
        return "BestPeriod()"

    def to_dict(self) -> dict[str, Any]:
        return {"first_day": self.first_day.isoformat(), "value": finite(self.value)}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> BestPeriod:
        return BestPeriod(date.fromisoformat(req_str(data["first_day"])), req_float(data["value"]))


@dataclass(frozen=True, repr=False)
class Bests:
    """A sport's best month and best year, and this month and this year (0 when nothing is in them yet)."""

    measure: str  # ``distance`` or ``moving_time``
    month: BestPeriod
    year: BestPeriod
    this_month: BestPeriod
    this_year: BestPeriod

    def __post_init__(self) -> None:
        expect(self.measure in (MEASURE_DISTANCE, MEASURE_MOVING_TIME)
               and all(isinstance(p, BestPeriod) for p in (self.month, self.year, self.this_month,
                                                           self.this_year))
               and self.month.value >= self.this_month.value and self.year.value >= self.this_year.value,
               Stage.RECORDS)

    def __repr__(self) -> str:
        return f"Bests({self.measure})"

    def to_dict(self) -> dict[str, Any]:
        return {"measure": self.measure, "month": self.month.to_dict(), "year": self.year.to_dict(),
                "this_month": self.this_month.to_dict(), "this_year": self.this_year.to_dict()}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> Bests:
        return Bests(req_str(data["measure"]), *(BestPeriod.from_dict(data[name]) for name in
                                                 ("month", "year", "this_month", "this_year")))


@dataclass(frozen=True, repr=False)
class SportMilestones:
    """Everything of one scope: ``all``, or one sport (``sport:<family>``)."""

    scope: str
    ladders: tuple[MilestoneLadder, ...]  # in the order of ``LADDERS``
    eddington: Eddington | None  # None: not a sport that has one
    bests: Bests | None  # None: ``all``, or a sport with neither a distance nor any moving time

    def __post_init__(self) -> None:
        expect(self.scope in _SCOPES and isinstance(self.ladders, tuple)
               and all(isinstance(one, MilestoneLadder) for one in self.ladders)
               and (self.eddington is None or isinstance(self.eddington, Eddington))
               and (self.bests is None or isinstance(self.bests, Bests)), Stage.RECORDS)

    def __repr__(self) -> str:
        return f"SportMilestones({self.scope})"

    def to_dict(self) -> dict[str, Any]:
        return {"scope": self.scope, "ladders": [one.to_dict() for one in self.ladders],
                "eddington": None if self.eddington is None else self.eddington.to_dict(),
                "bests": None if self.bests is None else self.bests.to_dict()}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> SportMilestones:
        eddington, bests = data["eddington"], data["bests"]
        return SportMilestones(req_str(data["scope"]),
                               tuple(MilestoneLadder.from_dict(one) for one in data["ladders"]),
                               None if eddington is None else Eddington.from_dict(eddington),
                               None if bests is None else Bests.from_dict(bests))


@dataclass(frozen=True, repr=False)
class Milestones:
    today: date  # the day "this month" and "this year" are of (the module text)
    sports: tuple[SportMilestones, ...]  # ``all`` first, then each sport that has a workout
    engine_version: str

    def __post_init__(self) -> None:
        expect(is_day(self.today) and isinstance(self.sports, tuple)
               and all(isinstance(s, SportMilestones) for s in self.sports)
               and len({s.scope for s in self.sports}) == len(self.sports)
               and isinstance(self.engine_version, str), Stage.RECORDS)

    def __repr__(self) -> str:
        return "Milestones()"

    def to_dict(self) -> dict[str, Any]:
        return {"today": self.today.isoformat(), "sports": [s.to_dict() for s in self.sports],
                "engine_version": self.engine_version}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> Milestones:
        return Milestones(date.fromisoformat(req_str(data["today"])),
                          tuple(SportMilestones.from_dict(s) for s in data["sports"]),
                          req_str(data["engine_version"]))


def _value(measure: str, efforts: ActivityEfforts) -> float:
    """What one workout adds to a measure, as in the totals: one without a distance or an altitude adds 0."""
    if measure == MEASURE_WORKOUTS:
        return 1.0
    if measure == MEASURE_DISTANCE:
        return float(efforts.distance_m or 0.0)
    if measure == MEASURE_CLIMB:
        return float(efforts.climb_m or 0.0)
    return float(efforts.moving_s)


def _ladder(measure: str, goals: Sequence[int], history: Sequence[Dated]) -> MilestoneLadder:
    """The steps ``history`` (in the order of time) has reached.

    A plain running sum finds about where a step was passed, ``fsum`` over the workouts up to there says
    exactly where: so a step is reached when the total the pages show has reached it, never by a rounding of
    the running sum."""
    values = [_value(measure, entry.item.efforts) for entry in history]
    total = math.fsum(values)
    running = list(accumulate(values))
    steps: list[MilestoneStep] = []
    for goal in goals:
        if total < goal:
            return MilestoneLadder(measure, total, tuple(steps), goal, goal - total)
        at = min(bisect_left(running, goal), len(values) - 1)
        while math.fsum(values[:at + 1]) < goal:
            at += 1
        while at > 0 and math.fsum(values[:at]) >= goal:
            at -= 1
        steps.append(MilestoneStep(goal, history[at].day, history[at].ref))
    return MilestoneLadder(measure, total, tuple(steps), None, None)


@guard(Stage.RECORDS)
def squares_ladder(new: Sequence[tuple[int, date, int]]) -> MilestoneLadder:
    """The steps of the explored squares: for each workout, in the order of time, how many squares it was the
    first in, its local day and its ``ref``. Never a next step."""
    expect(all(is_whole(count) and count >= 0 for count, _, _ in new), Stage.RECORDS)
    running = list(accumulate(count for count, _, _ in new))
    total = running[-1] if running else 0
    return MilestoneLadder(MEASURE_SQUARES, float(total), tuple(
        MilestoneStep(goal, *new[bisect_left(running, goal)][1:]) for goal in SQUARE_GOALS if goal <= total),
        None, None)


def _sums(measure: str, history: Sequence[Dated], first: Any) -> dict[date, float]:
    """The sum of each period (``first``: a day's own first day of it) that holds a workout."""
    parts: dict[date, list[float]] = {}
    for entry in history:
        parts.setdefault(first(entry.day), []).append(_value(measure, entry.item.efforts))
    return {day: math.fsum(values) for day, values in parts.items()}


def _eddington(unit_m: int, history: Sequence[Dated]) -> Eddington:
    units = sorted((int(metres // unit_m) for metres in
                    _sums(MEASURE_DISTANCE, history, lambda day: day).values()), reverse=True)
    number = 0
    while number < len(units) and units[number] >= number + 1:
        number += 1
    return Eddington(number, unit_m, number + 1 - sum(1 for found in units if found >= number + 1))


def _bests(family: str, history: Sequence[Dated], today: date) -> Bests | None:
    measure = MEASURE_DISTANCE
    if family in _BY_TIME or not any(entry.item.efforts.distance_m for entry in history):
        measure = MEASURE_MOVING_TIME

    def best(sums: Mapping[date, float]) -> BestPeriod:
        # of two equally good ones the earlier
        return BestPeriod(*min(sums.items(), key=lambda pair: (-pair[1], pair[0])))

    months, years = _sums(measure, history, month_of), _sums(measure, history, year_of)
    if not any(months.values()):
        return None
    month, year = month_of(today), year_of(today)
    return Bests(measure, best(months), best(years), BestPeriod(month, months.get(month, 0.0)),
                 BestPeriod(year, years.get(year, 0.0)))


@guard(Stage.RECORDS)
def milestones_of(items: Sequence[HistoryItem], home: tzinfo, now: datetime) -> Milestones:
    """The milestones, the Eddington numbers and the best months and years (the module text).

    ``home`` is the athlete's home time zone (no default); ``now`` an aware instant."""
    expect(is_aware(now), Stage.RECORDS)
    history = dated(items, home)
    today = max([local_day(now, None, home), *(entry.day for entry in history)])
    by_scope: dict[str, list[Dated]] = {SCOPE_ALL: history} if history else {}
    for entry in history:
        by_scope.setdefault(sport_scope(entry.item.efforts.family), []).append(entry)
    found: list[SportMilestones] = []
    for scope in _SCOPES:
        if scope not in by_scope:
            continue
        own = by_scope[scope]
        family = None if scope == SCOPE_ALL else own[0].item.efforts.family
        unit = None if family is None else EDDINGTON_UNIT_M.get(family)
        found.append(SportMilestones(
            scope, tuple(_ladder(measure, goals, own) for measure, goals in ladders_of(scope).items()),
            None if unit is None else _eddington(unit, own),
            None if family is None else _bests(family, own, today)))
    return Milestones(today, tuple(found), ENGINE_VERSION)


__all__ = [
    "EDDINGTON_UNIT_M",
    "EVEREST",
    "LADDERS",
    "MEASURES",
    "MEASURE_CLIMB",
    "MEASURE_DISTANCE",
    "MEASURE_MOVING_TIME",
    "MEASURE_SQUARES",
    "MEASURE_WORKOUTS",
    "SQUARE_GOALS",
    "BestPeriod",
    "Bests",
    "Eddington",
    "MilestoneLadder",
    "MilestoneStep",
    "Milestones",
    "SportMilestones",
    "goal_name",
    "ladders_of",
    "milestones_of",
    "squares_ladder",
    "steps_before",
]
