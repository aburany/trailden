"""A sport's usual level of form (step 7c): rule C, ``slow``, the one Ákos picked (7 Dec, from pictures).

A sport's fitness counts the other endurance sports at ``cross_fitness`` and its fatigue all other load at
``cross_fatigue``, so in steady training in several sports its form sits below zero for good (a run of 50 and
a ride of 50 every day: -28 %). A page therefore shows a sport's form next to **the level it usually has**:

- ``usual_slow`` (rule ``slow``): the form the sport would have if its fatigue were as slow as its fitness:
  the same daily fatigue input, averaged with the fitness time constant ("slow fatigue"), against the same
  fitness. It is the steady level of the mix as fitness itself remembers it. The slow fatigue needs no
  window and no stored state of its own: averaging is linear, so it follows from three stored fitness
  values of the same day (``slow_fatigue``). Form minus this level is ``100 x (slow fatigue - fatigue) /
  fitness``.

**No value** (``UsualLine.reasons``, fixed codes), in this order: ``not_settled`` (the day's form is not
settled), ``not_enough_fitness`` (the day's form has no value). Otherwise every day has a value.

**Nothing before the first day asked for** is read: the level of a day comes from that day's own numbers.

The classic number (scope ``all``) has no usual level to work out: every sport counts fully on both sides, so
its level is exactly 0 (the zero line). Only sport scopes are taken here.

The rule reads a ``SportSeries``: plain arrays per day, made from a run (``series_of_run``) or from stored
rows (``series_of_rows``); both give the same arrays, bit for bit. Nothing here changes a row, a setting or
``model_version``, and no level is a target or a zone: it says where the sport's form usually is.

(Part 1 of step 7c built two other rules next to it, ``recent`` and ``steady_mix``; they were taken out once
``slow`` was picked.)
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.fitness.daily import is_day
from trailden_engine.fitness.model import (
    FORM_YESTERDAY,
    KEY_FITNESS,
    KEY_FORM,
    KEY_LOAD,
    REASON_NOT_ENOUGH_FITNESS,
    SCOPE_ALL,
    STRENGTH,
    FitnessRun,
    FitnessSettings,
    family_of,
    sport_scope,
)
from trailden_engine.fitness.rows import MetricRow
from trailden_engine.load.serial import expect, guard, invalid, is_float_array
from trailden_engine.model import FloatArray

RULE_SLOW = "slow"
RULES: tuple[str, ...] = (RULE_SLOW,)

REASON_NOT_SETTLED = "not_settled"  # the day's form is not settled: the history behind it is too short


@dataclass(frozen=True, eq=False)  # holds arrays: compare its numbers, not the object
class SportSeries:
    """What the rule reads of one sport scope: one entry per day from ``first_day`` on.

    ``form`` is NaN where it has no value. ``form_fitness`` is the scope's fitness each day's form is made
    from (the day before's, or that day's, by ``form_day``); ``form_all_fitness`` and
    ``form_strength_fitness`` are the fitness of ``all`` and of strength on that same day (0 when the history
    has no strength). ``fitness_input`` and ``fatigue_input`` are what each day counts as for the scope."""

    scope: str
    first_day: date
    history_first_day: date
    settings: FitnessSettings
    form: FloatArray
    form_fitness: FloatArray
    form_all_fitness: FloatArray
    form_strength_fitness: FloatArray
    fitness_input: FloatArray
    fatigue_input: FloatArray

    def __post_init__(self) -> None:
        expect(isinstance(self.settings, FitnessSettings) and isinstance(self.scope, str)
               and self.scope != SCOPE_ALL and family_of(self.scope) is not None
               and is_day(self.first_day) and is_day(self.history_first_day)
               and self.history_first_day <= self.first_day and is_float_array(self.form), Stage.FITNESS)
        for series in (self.form_fitness, self.form_all_fitness, self.form_strength_fitness,
                       self.fitness_input, self.fatigue_input):
            expect(is_float_array(series, self.days) and bool(np.isfinite(series).all()), Stage.FITNESS)

    @property
    def days(self) -> int:
        return int(self.form.shape[0])

    @property
    def family(self) -> str:
        family = family_of(self.scope)
        expect(family is not None, Stage.FITNESS)
        return str(family)

    def day(self, index: int) -> date:
        return self.first_day + timedelta(days=index)

    def settled(self, index: int) -> bool:
        """Whether the form of that day is settled: the rule of ``FitnessRun.settled``."""
        behind = (self.first_day - self.history_first_day).days + index + 1
        if self.settings.form_day == FORM_YESTERDAY:
            behind -= 1
        return behind >= self.settings.settle_days(KEY_FORM)


@dataclass(frozen=True)
class UsualLine:
    """The usual level of one sport scope by one rule: one entry per day from ``first_day`` on. A day has a
    value or a reason (a fixed code), never both."""

    scope: str
    rule: str
    first_day: date
    values: tuple[float | None, ...]
    reasons: tuple[str | None, ...]

    @property
    def days(self) -> int:
        return len(self.values)

    def _index(self, day: date) -> int:
        expect(is_day(day) and 0 <= (day - self.first_day).days < self.days, Stage.FITNESS)
        return (day - self.first_day).days

    def value(self, day: date) -> float | None:
        return self.values[self._index(day)]

    def reason(self, day: date) -> str | None:
        """Why that day has no level; None when it has one."""
        return self.reasons[self._index(day)]


def slow_fatigue(family: str, fitness: Any, all_fitness: Any, strength_fitness: Any,
                 settings: FitnessSettings | None = None) -> Any:
    """A sport's fatigue input averaged with the fitness time constant, from three fitness values of one day
    (numbers or arrays): the sport's own, that of ``all`` and that of strength (0 when there is none).

    Every fitness is the same average of a sum of daily loads, so the average of the sport's own load is
    ``(fitness - cross_fitness x (all - strength)) / (1 - cross_fitness)`` (for strength: its fitness), and
    the slow fatigue is ``(1 - cross_fatigue) x that + cross_fatigue x all``. Refused when ``cross_fitness``
    is 1: the sport's own load can't be told from the others' then."""
    s = settings or FitnessSettings()
    expect(isinstance(s, FitnessSettings) and isinstance(family, str) and family_of(sport_scope(family))
           and (family == STRENGTH or s.cross_fitness < 1), Stage.FITNESS)
    own = fitness if family == STRENGTH \
        else (fitness - s.cross_fitness * (all_fitness - strength_fitness)) / (1.0 - s.cross_fitness)
    return (1.0 - s.cross_fatigue) * own + s.cross_fatigue * all_fitness


# ------------------------------------------------------------------ the series, from a run or from rows


@guard(Stage.FITNESS)
def series_of_run(run: FitnessRun, scope: str) -> SportSeries:
    """The series of one sport scope of a run (a full run or a continued one)."""
    expect(isinstance(run, FitnessRun) and isinstance(scope, str) and scope != SCOPE_ALL
           and scope in run.scopes, Stage.FITNESS)
    j = run.column(scope)
    strength = sport_scope(STRENGTH)
    of_strength: FloatArray = (run.form_fitness[:, run.column(strength)].copy() if strength in run.scopes
                               else np.zeros(run.days, dtype=np.float64))
    return SportSeries(
        scope, run.first_day, run.history_first_day, run.settings, run.form[:, j].copy(),
        run.form_fitness[:, j].copy(), run.form_fitness[:, run.column(SCOPE_ALL)].copy(), of_strength,
        run.fitness_input[:, j].copy(), run.fatigue_input[:, j].copy())


def _told(row: MetricRow, name: str) -> float:
    value: object = row.explanation.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise invalid(Stage.FITNESS)
    return float(value)


@guard(Stage.FITNESS)
def series_of_rows(rows: Iterable[MetricRow], scope: str,
                   settings: FitnessSettings | None = None) -> SportSeries:
    """The series of one sport scope from stored rows (or rows worked out for rest days): the same arrays as
    ``series_of_run`` gives for those days.

    Give it the rows of every day of a stretch without a gap: the scope's own (``load``, ``fitness``, and
    ``form`` where there is one) and the ``fitness`` rows of ``all`` and, when the history has strength, of
    ``sport:strength``; other rows are ignored. Refused (``invalid_input``) when a day or a row is missing,
    the rows are of other settings, or a day counts strength load while no strength row was given (the
    slow level would be wrong without a word)."""
    s = settings or FitnessSettings()
    expect(isinstance(s, FitnessSettings) and isinstance(scope, str) and scope != SCOPE_ALL
           and family_of(scope) is not None, Stage.FITNESS)
    strength = sport_scope(STRENGTH)
    version = s.model_version()
    found: dict[tuple[str, str], dict[date, MetricRow]] = {}
    for row in rows:
        expect(isinstance(row, MetricRow), Stage.FITNESS)
        wanted = ((row.scope == scope and row.key in (KEY_LOAD, KEY_FITNESS, KEY_FORM))
                  or (row.scope in (SCOPE_ALL, strength) and row.key == KEY_FITNESS))
        if wanted:
            expect(row.model_version == version and row.date not in found.get((row.scope, row.key), {}),
                   Stage.FITNESS)
            found.setdefault((row.scope, row.key), {})[row.date] = row
    own = found.get((scope, KEY_FITNESS), {})
    expect(bool(own), Stage.FITNESS)
    first, n = min(own), len(own)
    axis = [first + timedelta(days=i) for i in range(n)]
    loads, everything = found.get((scope, KEY_LOAD), {}), found.get((SCOPE_ALL, KEY_FITNESS), {})
    strong, forms = found.get((strength, KEY_FITNESS), {}), found.get((scope, KEY_FORM), {})
    expect(all(set(series) == set(axis) for series in (own, loads, everything))
           and (not strong or set(strong) == set(axis)) and set(forms) <= set(axis), Stage.FITNESS)
    behind: object = own[first].explanation.get("history_days")
    if isinstance(behind, bool) or not isinstance(behind, int) or behind < 1:
        raise invalid(Stage.FITNESS)
    yesterday = s.form_day == FORM_YESTERDAY

    def before_form(row: MetricRow) -> float:
        return _told(row, "previous") if yesterday else float(row.value)

    def array(values: list[float]) -> FloatArray:
        return np.array(values, dtype=np.float64)

    mine = array([float(loads[day].value) for day in axis])
    fitness_input = array([_told(loads[day], "fitness_input") for day in axis])
    fatigue_input = array([_told(loads[day], "fatigue_input") for day in axis])
    if not strong and scope != strength and s.cross_fitness > 0:
        # Strength counts for this sport's fatigue and not for its fitness: what the fatigue input holds
        # beyond the other endurance sports' part is strength load, which must then have its rows.
        other = s.cross_fatigue * (fitness_input - mine) / s.cross_fitness
        expect(bool((fatigue_input - mine - other <= 1e-6 * (1.0 + fatigue_input)).all()), Stage.FITNESS)
    return SportSeries(
        scope, first, first - timedelta(days=behind - 1), s,
        array([float(forms[day].value) if day in forms else math.nan for day in axis]),
        array([before_form(own[day]) for day in axis]),
        array([before_form(everything[day]) for day in axis]),
        array([before_form(strong[day]) if strong else 0.0 for day in axis]),
        fitness_input, fatigue_input)


# ------------------------------------------------------------------ the rule


def _start(series: SportSeries, since: date | None, before: int) -> int:
    """The index of the first day to give a level for. Refused when ``since`` is not a day of the series, or
    its window reaches before the series while the history goes back further."""
    expect(isinstance(series, SportSeries) and (since is None or is_day(since)), Stage.FITNESS)
    covered = 0 if series.first_day == series.history_first_day else before
    if since is None:
        return min(covered, series.days)
    start = (since - series.first_day).days
    expect(covered <= start <= series.days, Stage.FITNESS)
    return start


def _line(series: SportSeries, rule: str, start: int,
          found: list[tuple[float | None, str | None]]) -> UsualLine:
    return UsualLine(series.scope, rule, series.day(start), tuple(value for value, _ in found),
                     tuple(reason for _, reason in found))


def _no_form(series: SportSeries, index: int) -> str | None:
    """Why a day can have no level whatever the rule: its form is not settled, or has no value."""
    if not series.settled(index):
        return REASON_NOT_SETTLED
    if math.isnan(float(series.form[index])):
        return REASON_NOT_ENOUGH_FITNESS
    return None


@guard(Stage.FITNESS)
def usual_slow(series: SportSeries, *, since: date | None = None) -> UsualLine:
    """Rule ``slow``: the form the scope would have if its fatigue were as slow as its fitness
    (``slow_fatigue`` against the fitness the day's form is made from). Needs no day before the day."""
    start = _start(series, since, 0)
    slow = slow_fatigue(series.family, series.form_fitness, series.form_all_fitness,
                        series.form_strength_fitness, series.settings)
    found: list[tuple[float | None, str | None]] = []
    for i in range(start, series.days):
        reason = _no_form(series, i)
        if reason is None:
            fitness = float(series.form_fitness[i])
            found.append(((fitness - float(slow[i])) / fitness * 100.0, None))
        else:
            found.append((None, reason))
    return _line(series, RULE_SLOW, start, found)


@guard(Stage.FITNESS)
def usual_level(series: SportSeries, rule: str, *, since: date | None = None) -> UsualLine:
    """The usual level by one of ``RULES``, with the rule's own numbers."""
    expect(rule in RULES, Stage.FITNESS)
    return usual_slow(series, since=since)


__all__ = [
    "REASON_NOT_SETTLED", "RULES", "RULE_SLOW", "SportSeries", "UsualLine", "series_of_rows", "series_of_run",
    "slow_fatigue", "usual_level", "usual_slow",
]
