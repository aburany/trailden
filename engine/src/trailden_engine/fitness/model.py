"""Fitness, fatigue and form: the classic single number, and one set per sport.

Fitness and fatigue are averages of the daily load in which recent days count more: fitness over about six
weeks, fatigue over about one. Every day each of them moves a fixed share of the way to that day's load
(``FitnessSettings.gain``):

    value_today = value_yesterday + (load_today - value_yesterday) x gain

- **The classic number** (scope ``all``): the load of all sports summed, with no weights.
- **Per sport** (scope ``sport:<family>``), for every family that has any load in the history:
  fitness counts the sport's own load plus ``cross_fitness`` x the load of the **other endurance sports**
  (every family except strength, and except the sport itself; ``multisport`` and ``other`` are endurance);
  **strength stands alone**: its fitness counts strength only, and strength adds nothing to another
  sport's fitness. Fatigue counts the sport's own load plus ``cross_fatigue`` x **all other load**,
  strength included, for every sport: a hard ride also tires the legs for running.
- **Form**: the classic one is fitness minus fatigue, in points; a sport's is that difference as a
  percentage of its fitness, and has no value while that fitness is under ``min_fitness_for_form``.

One function steps every scope through every day, so a series continued from a stored state
(``continue_model``) is the same, bit for bit, as the full run (``run_model``): a full run is a continuation
from an empty state. Where the rules come from, and which numbers are guesses, is in the README.

No injury-risk score is made here, in any form: no ratio of fatigue to fitness is stored or named.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.fitness.daily import FAMILY_INDEX, DailyLoad, IntArray, is_day
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_number,
    req_float,
    req_str,
)
from trailden_engine.model import FloatArray
from trailden_engine.version import ENGINE_VERSION

SCOPE_ALL = "all"
SPORT_PREFIX = "sport:"

KEY_LOAD = "load"
KEY_FITNESS = "fitness"
KEY_FATIGUE = "fatigue"
KEY_FORM = "form"
KEYS: tuple[str, ...] = (KEY_LOAD, KEY_FITNESS, KEY_FATIGUE, KEY_FORM)

STRENGTH = "strength"  # the one family that is not endurance

GAIN_ONE_OVER_DAYS = "one_over_days"  # gain = 1 / days
GAIN_EXPONENTIAL = "exponential"  # gain = 1 - e^(-1 / days)
FORM_YESTERDAY = "yesterday"  # form of a day = fitness - fatigue of the day before: how fresh the day starts
FORM_TODAY = "today"  # form of a day = fitness - fatigue of that same day: how fresh the day ends

REASON_NOT_ENOUGH_FITNESS = "not_enough_fitness"  # a sport's form: its fitness is under the floor

MODEL_NAME = "fitness-fatigue-form"
MODEL_VERSION_MAX = 32  # the width of the web app's ``model_version`` column
_HASH_MIN, _HASH_MAX = 8, 16


@dataclass(frozen=True)
class FitnessSettings:
    """The numbers of the model. Every one of them can be changed; changing one changes ``model_version``."""

    fitness_days: float = 42.0  # the time constant of fitness (named in the plan)
    fatigue_days: float = 7.0  # the time constant of fatigue (named in the plan)
    cross_fitness: float = 0.25  # other endurance load in a sport's fitness (named in the plan; a guess)
    cross_fatigue: float = 0.6  # all other load in a sport's fatigue (named in the plan; a guess)
    gain: str = GAIN_ONE_OVER_DAYS
    form_day: str = FORM_YESTERDAY
    min_fitness_for_form: float = 5.0  # under this fitness a sport's form in percent has no value (a guess)
    settle_time_constants: float = 3.0  # settled once the history is this many time constants long

    def __post_init__(self) -> None:
        numbers = (self.fitness_days, self.fatigue_days, self.cross_fitness, self.cross_fatigue,
                   self.min_fitness_for_form, self.settle_time_constants)
        expect(all(is_number(n) for n in numbers) and self.fitness_days >= 1 and self.fatigue_days >= 1
               and 0 <= self.cross_fitness <= 1 and 0 <= self.cross_fatigue <= 1
               and self.gain in (GAIN_ONE_OVER_DAYS, GAIN_EXPONENTIAL)
               and self.form_day in (FORM_YESTERDAY, FORM_TODAY)
               and self.min_fitness_for_form > 0 and self.settle_time_constants > 0, Stage.FITNESS)

    def gain_of(self, days: float) -> float:
        """The share of the way a value moves towards one day's load."""
        return 1.0 / days if self.gain == GAIN_ONE_OVER_DAYS else 1.0 - math.exp(-1.0 / days)

    def days_of(self, key: str) -> float:
        """The time constant behind a key (form needs the longer one)."""
        expect(key in (KEY_FITNESS, KEY_FATIGUE, KEY_FORM), Stage.FITNESS)
        if key == KEY_FITNESS:
            return float(self.fitness_days)
        if key == KEY_FATIGUE:
            return float(self.fatigue_days)
        return float(max(self.fitness_days, self.fatigue_days))

    def settle_days(self, key: str) -> float:
        """How many days of history a key needs before it counts as settled."""
        return self.settle_time_constants * self.days_of(key)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fitness_days": float(self.fitness_days), "fatigue_days": float(self.fatigue_days),
            "cross_fitness": float(self.cross_fitness), "cross_fatigue": float(self.cross_fatigue),
            "gain": self.gain, "form_day": self.form_day,
            "min_fitness_for_form": float(self.min_fitness_for_form),
            "settle_time_constants": float(self.settle_time_constants),
        }

    @staticmethod
    @guard_from_dict(Stage.FITNESS)
    def from_dict(data: Mapping[str, Any]) -> FitnessSettings:
        return FitnessSettings(
            fitness_days=req_float(data["fitness_days"]), fatigue_days=req_float(data["fatigue_days"]),
            cross_fitness=req_float(data["cross_fitness"]), cross_fatigue=req_float(data["cross_fatigue"]),
            gain=req_str(data["gain"]), form_day=req_str(data["form_day"]),
            min_fitness_for_form=req_float(data["min_fitness_for_form"]),
            settle_time_constants=req_float(data["settle_time_constants"]))

    def model_version(self) -> str:
        """What every row stores: the engine's version and a short hash of these settings, at most 32
        characters. A changed setting gives another text, so rows made with other numbers can be told."""
        told = {"model": MODEL_NAME, **self.to_dict()}
        digest = hashlib.sha256(json.dumps(told, sort_keys=True, separators=(",", ":"),
                                           allow_nan=False).encode()).hexdigest()
        room = min(_HASH_MAX, MODEL_VERSION_MAX - len(ENGINE_VERSION) - 1)
        if room < _HASH_MIN:  # an engine version too long to leave room for the hash: ours to fix
            raise EngineError(ErrorCode.INTERNAL, Stage.FITNESS)
        return f"{ENGINE_VERSION}+{digest[:room]}"


def sport_scope(family: str) -> str:
    expect(isinstance(family, str) and family in FAMILY_INDEX, Stage.FITNESS)
    return f"{SPORT_PREFIX}{family}"


def family_of(scope: str) -> str | None:
    """The family of a sport scope; None for ``all``. Anything else is refused."""
    if scope == SCOPE_ALL:
        return None
    expect(isinstance(scope, str) and scope.startswith(SPORT_PREFIX)
           and scope[len(SPORT_PREFIX):] in FAMILY_INDEX, Stage.FITNESS)
    return scope[len(SPORT_PREFIX):]


def fitness_weight(scope: str, family: str, settings: FitnessSettings) -> float:
    """How much of a workout of ``family`` counts for the fitness of ``scope``."""
    own = family_of(scope)
    expect(isinstance(family, str) and family in FAMILY_INDEX, Stage.FITNESS)
    if own is None or own == family:
        return 1.0
    if STRENGTH in (own, family):
        return 0.0  # strength stands alone, both ways
    return float(settings.cross_fitness)


def fatigue_weight(scope: str, family: str, settings: FitnessSettings) -> float:
    """How much of a workout of ``family`` counts for the fatigue of ``scope``."""
    own = family_of(scope)
    expect(isinstance(family, str) and family in FAMILY_INDEX, Stage.FITNESS)
    return 1.0 if own is None or own == family else float(settings.cross_fatigue)


@dataclass(frozen=True)
class ModelState:
    """Fitness and fatigue of every scope on one day: all a series needs to go on from the next day.

    ``history_first_day`` is the first day of the whole history (the first workout's day): "settled" counts
    from it. At the very start (``day`` is the day before it) there are no values: everything starts at 0."""

    day: date
    history_first_day: date
    values: dict[str, tuple[float, float]]  # by scope: (fitness, fatigue)
    model_version: str  # of the settings the values were made with

    def __post_init__(self) -> None:
        expect(is_day(self.day) and is_day(self.history_first_day)
               and self.history_first_day <= self.day + timedelta(days=1)
               and isinstance(self.model_version, str) and isinstance(self.values, dict), Stage.FITNESS)
        for scope, pair in self.values.items():
            family_of(scope)
            expect(isinstance(pair, tuple) and len(pair) == 2 and all(is_number(v) and v >= 0 for v in pair),
                   Stage.FITNESS)
        if self.at_start:
            expect(not self.values, Stage.FITNESS)
        else:
            expect(SCOPE_ALL in self.values, Stage.FITNESS)

    @property
    def at_start(self) -> bool:
        """The day before the history starts: nothing has happened yet."""
        return self.day < self.history_first_day

    @staticmethod
    def empty(first_day: date, settings: FitnessSettings) -> ModelState:
        """The state before a history that starts on ``first_day``."""
        expect(is_day(first_day) and isinstance(settings, FitnessSettings), Stage.FITNESS)
        return ModelState(first_day - timedelta(days=1), first_day, {}, settings.model_version())

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day.isoformat(), "history_first_day": self.history_first_day.isoformat(),
            "values": {scope: [finite(pair[0]), finite(pair[1])]
                       for scope, pair in sorted(self.values.items())},
            "model_version": self.model_version,
        }

    @staticmethod
    @guard_from_dict(Stage.FITNESS)
    def from_dict(data: Mapping[str, Any]) -> ModelState:
        return ModelState(
            day=date.fromisoformat(req_str(data["day"])),
            history_first_day=date.fromisoformat(req_str(data["history_first_day"])),
            values={req_str(scope): (req_float(pair[0]), req_float(pair[1]))
                    for scope, pair in data["values"].items()},
            model_version=req_str(data["model_version"]))


@dataclass(frozen=True, eq=False)  # holds arrays: compare its numbers, not the object
class FitnessRun:
    """The series of one run: one row per day from ``first_day`` on, one column per scope.

    ``form`` is NaN where it has no value (``form_reason`` says why). ``form_fitness`` and ``form_fatigue``
    are the two numbers each day's form was made from (yesterday's or that day's, by the setting)."""

    settings: FitnessSettings
    before: ModelState  # what the run started from
    first_day: date
    scopes: tuple[str, ...]  # "all", then "sport:<family>" in the order of FAMILIES
    load: FloatArray  # the scope's own load of the day ("all": every sport)
    activities: IntArray  # how many workouts that is
    fitness_input: FloatArray  # what the day counts as for the scope's fitness
    fatigue_input: FloatArray
    fitness: FloatArray
    fatigue: FloatArray
    form: FloatArray
    form_fitness: FloatArray
    form_fatigue: FloatArray

    @property
    def days(self) -> int:
        return int(self.load.shape[0])

    @property
    def last_day(self) -> date:
        return self.first_day + timedelta(days=self.days - 1)

    @property
    def history_first_day(self) -> date:
        return self.before.history_first_day

    @property
    def model_version(self) -> str:
        return self.before.model_version

    def index(self, day: date) -> int:
        expect(is_day(day) and self.first_day <= day <= self.last_day, Stage.FITNESS)
        return (day - self.first_day).days

    def column(self, scope: str) -> int:
        expect(isinstance(scope, str) and scope in self.scopes, Stage.FITNESS)
        return self.scopes.index(scope)

    def value(self, day: date, scope: str, key: str) -> float | None:
        """One number of one day. None: no value (only a sport's form can have none)."""
        expect(key in KEYS, Stage.FITNESS)
        series = {KEY_LOAD: self.load, KEY_FITNESS: self.fitness, KEY_FATIGUE: self.fatigue,
                  KEY_FORM: self.form}[key]
        return finite(float(series[self.index(day), self.column(scope)]))

    def form_reason(self, day: date, scope: str) -> str | None:
        """Why the form of that day and scope has no value; None when it has one."""
        return None if self.value(day, scope, KEY_FORM) is not None else REASON_NOT_ENOUGH_FITNESS

    def history_days(self, day: date) -> int:
        """How many days of history the values of ``day`` rest on, that day included."""
        expect(is_day(day), Stage.FITNESS)
        return (day - self.history_first_day).days + 1

    def settled(self, day: date, key: str) -> bool:
        """Whether the history behind a number is long enough for it to be trusted (see the README).
        A day's load is a fact: always settled."""
        expect(key in KEYS, Stage.FITNESS)
        if key == KEY_LOAD:
            return True
        behind = self.history_days(day)
        if key == KEY_FORM and self.settings.form_day == FORM_YESTERDAY:
            behind -= 1  # made from yesterday's numbers
        return behind >= self.settings.settle_days(key)

    def state_at(self, day: date) -> ModelState:
        """The state on ``day``: what ``continue_model`` needs to go on from the day after."""
        if is_day(day) and day == self.before.day:
            return self.before
        i = self.index(day)
        values = {scope: (float(self.fitness[i, j]), float(self.fatigue[i, j]))
                  for j, scope in enumerate(self.scopes)}
        return ModelState(day, self.history_first_day, values, self.model_version)

    @property
    def end_state(self) -> ModelState:
        return self.state_at(self.last_day)


def _added(points: FloatArray, columns: list[int]) -> FloatArray:
    """The sum of some family columns, added one by one in a fixed order (so a day's sum does not depend on
    how many days are in the array)."""
    total: FloatArray = np.zeros(points.shape[0], dtype=np.float64)
    for column in columns:
        total = total + points[:, column]
    return total


def _settings(settings: FitnessSettings | None) -> FitnessSettings:
    expect(settings is None or isinstance(settings, FitnessSettings), Stage.FITNESS)
    return settings or FitnessSettings()


def _step(state: ModelState, daily: DailyLoad, s: FitnessSettings) -> FitnessRun:
    expect(isinstance(state, ModelState) and isinstance(daily, DailyLoad)
           and state.model_version == s.model_version()
           and daily.first_day == state.day + timedelta(days=1), Stage.FITNESS)
    points = daily.points
    loaded = {family for family in FAMILIES if bool((points[:, FAMILY_INDEX[family]] > 0).any())}
    known = {family for family in (family_of(scope) for scope in state.values) if family is not None}
    # A sport that has no stored state can't be continued: its series starts on the history's first day.
    expect(state.at_start or loaded <= known, Stage.FITNESS)
    families = [family for family in FAMILIES if family in loaded or family in known]
    scopes = (SCOPE_ALL, *(sport_scope(family) for family in families))
    n, width = daily.days, len(scopes)
    everything = list(range(len(FAMILIES)))

    load = np.zeros((n, width), dtype=np.float64)
    activities = np.zeros((n, width), dtype=np.int64)
    fitness_input = np.zeros((n, width), dtype=np.float64)
    fatigue_input = np.zeros((n, width), dtype=np.float64)
    load[:, 0] = fitness_input[:, 0] = fatigue_input[:, 0] = _added(points, everything)
    activities[:, 0] = daily.counts.sum(axis=1)
    for j, family in enumerate(families, start=1):
        own = FAMILY_INDEX[family]
        others = [c for c in everything if c != own]
        endurance = [c for c in others if c != FAMILY_INDEX[STRENGTH]]
        load[:, j] = points[:, own]
        activities[:, j] = daily.counts[:, own]
        fitness_input[:, j] = points[:, own] if family == STRENGTH \
            else points[:, own] + s.cross_fitness * _added(points, endurance)
        fatigue_input[:, j] = points[:, own] + s.cross_fatigue * _added(points, others)

    fitness_now = np.array([state.values.get(scope, (0.0, 0.0))[0] for scope in scopes], dtype=np.float64)
    fatigue_now = np.array([state.values.get(scope, (0.0, 0.0))[1] for scope in scopes], dtype=np.float64)
    fitness_gain, fatigue_gain = s.gain_of(s.fitness_days), s.gain_of(s.fatigue_days)
    fitness = np.zeros((n, width), dtype=np.float64)
    fatigue = np.zeros((n, width), dtype=np.float64)
    form_fitness = np.zeros((n, width), dtype=np.float64)
    form_fatigue = np.zeros((n, width), dtype=np.float64)
    yesterday = s.form_day == FORM_YESTERDAY
    for d in range(n):
        if yesterday:
            form_fitness[d], form_fatigue[d] = fitness_now, fatigue_now
        fitness_now = fitness_now + (fitness_input[d] - fitness_now) * fitness_gain
        fatigue_now = fatigue_now + (fatigue_input[d] - fatigue_now) * fatigue_gain
        fitness[d], fatigue[d] = fitness_now, fatigue_now
        if not yesterday:
            form_fitness[d], form_fatigue[d] = fitness_now, fatigue_now

    form = np.full((n, width), np.nan, dtype=np.float64)
    form[:, 0] = form_fitness[:, 0] - form_fatigue[:, 0]  # the classic form: points
    for j in range(1, width):  # a sport's form: percent of its fitness, never divided by less than the floor
        enough = form_fitness[:, j] >= s.min_fitness_for_form
        form[enough, j] = ((form_fitness[enough, j] - form_fatigue[enough, j]) / form_fitness[enough, j]
                           * 100.0)
    return FitnessRun(s, state, daily.first_day, scopes, load, activities, fitness_input, fatigue_input,
                      fitness, fatigue, form, form_fitness, form_fatigue)


@guard(Stage.FITNESS)
def run_model(daily: DailyLoad, settings: FitnessSettings | None = None) -> FitnessRun:
    """The whole history: every scope starts from 0 on the day before ``daily`` starts."""
    s = _settings(settings)
    expect(isinstance(daily, DailyLoad), Stage.FITNESS)
    return _step(ModelState.empty(daily.first_day, s), daily, s)


@guard(Stage.FITNESS)
def continue_model(state: ModelState, daily: DailyLoad,
                   settings: FitnessSettings | None = None) -> FitnessRun:
    """The series from the day after ``state`` on: exactly what a full run gives for those days.

    ``daily`` must start on the day after the state's day (``daily_load(..., since=that day)``), and the
    state must be of the same settings. Refused (``invalid_input``) when ``daily`` holds load of a sport the
    state has no values for: that sport's series starts on the first day of the history, so the whole
    history is run again (``run_model``)."""
    return _step(state, daily, _settings(settings))


__all__ = [
    "FORM_TODAY", "FORM_YESTERDAY", "GAIN_EXPONENTIAL", "GAIN_ONE_OVER_DAYS", "KEYS", "KEY_FATIGUE",
    "KEY_FITNESS", "KEY_FORM", "KEY_LOAD", "MODEL_VERSION_MAX", "REASON_NOT_ENOUGH_FITNESS", "SCOPE_ALL",
    "SPORT_PREFIX", "STRENGTH", "FitnessRun", "FitnessSettings", "ModelState", "continue_model",
    "family_of", "fatigue_weight", "fitness_weight", "run_model", "sport_scope",
]
