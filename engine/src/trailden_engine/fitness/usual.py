"""A sport's usual level of form: three candidate rules (step 7c, part 1; one of them will be picked).

A sport's fitness counts the other endurance sports at ``cross_fitness`` and its fatigue all other load at
``cross_fatigue``, so in steady training in several sports its form sits below zero for good (a run of 50 and
a ride of 50 every day: -28 %). A page therefore shows a sport's form next to **the level it usually has**.
Each rule here gives that level per day, as a percentage like the form itself:

- ``usual_recent`` (rule ``recent``): the middle value (median) of the sport's own form over the
  ``window_days`` (90) local days that end with the day. Only settled days with a value count, and there
  must be ``min_days`` (28) of them: four whole weeks, so every weekday is in it four times and one week's
  pattern does not lead it.
- ``usual_steady_mix`` (rule ``steady_mix``): the form the sport would settle at if the mean daily load of
  the ``window_days`` (42) days behind the day's form went on for ever. Under a constant load fitness ends
  at the mean of what a day counts as for fitness and fatigue at the mean of what it counts as for fatigue,
  whatever the gain, so the level is ``100 x (1 - mean fatigue input / mean fitness input)``. Days before
  the history count as 0. No value while that mean fitness input is under ``min_fitness_for_form``.
- ``usual_slow`` (rule ``slow``): the form the sport would have if its fatigue were as slow as its fitness:
  the same daily fatigue input, averaged with the fitness time constant ("slow fatigue"), against the same
  fitness. It is the steady level of the mix as fitness itself remembers it. The slow fatigue needs no
  window and no stored state of its own: averaging is linear, so it follows from three stored fitness
  values of the same day (``slow_fatigue``). Form minus this level is ``100 x (slow fatigue - fatigue) /
  fitness``.

**No value** (``UsualLine.reasons``, fixed codes), in this order: ``not_settled`` (the day's form is not
settled), ``not_enough_fitness`` (the day's form has no value), then the rule's own: ``too_few_days``
(``recent``) or ``not_enough_load`` (``steady_mix``). ``slow`` has a value on every settled day with a form.

**What a rule needs before the first day asked for** (``days_before``): ``recent`` 89 days of the scope's
form, ``steady_mix`` 42 days of its inputs (41 with ``form_day="today"``), ``slow`` nothing. A series that
starts on the history's first day needs nothing before it: nothing happened there. Asking for a day whose
window reaches before the series, when the history goes back further, is refused (``invalid_input``).

The classic number (scope ``all``) has no usual level to work out: every sport counts fully on both sides, so
``steady_mix`` and ``slow`` are exactly 0 for it. Only sport scopes are taken here.

The rules read a ``SportSeries``: plain arrays per day, made from a run (``series_of_run``) or from stored
rows (``series_of_rows``); both give the same arrays, bit for bit. Nothing here changes a row, a setting or
``model_version``, and no level is a target or a zone: it says where the sport's form usually is.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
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
    fatigue_weight,
    fitness_weight,
    sport_scope,
)
from trailden_engine.fitness.rows import MetricRow
from trailden_engine.load.serial import expect, guard, invalid, is_float_array, is_number, is_whole
from trailden_engine.model import FloatArray

RULE_RECENT = "recent"
RULE_STEADY_MIX = "steady_mix"
RULE_SLOW = "slow"
RULES: tuple[str, ...] = (RULE_RECENT, RULE_STEADY_MIX, RULE_SLOW)

REASON_NOT_SETTLED = "not_settled"  # the day's form is not settled: the history behind it is too short
REASON_TOO_FEW_DAYS = "too_few_days"  # recent: fewer than ``min_days`` settled days with a form in the window
REASON_NOT_ENOUGH_LOAD = "not_enough_load"  # steady_mix: the window's mean fitness input is under the floor

RECENT_WINDOW_DAYS = 90
RECENT_MIN_DAYS = 28
MIX_WINDOW_DAYS = 42


@dataclass(frozen=True, eq=False)  # holds arrays: compare its numbers, not the object
class SportSeries:
    """What the rules read of one sport scope: one entry per day from ``first_day`` on.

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


def days_before(rule: str, settings: FitnessSettings | None = None, *,
                window_days: int | None = None) -> int:
    """How many days of the series a rule reads before a day it gives a level for (0: none)."""
    s = settings or FitnessSettings()
    expect(rule in RULES and isinstance(s, FitnessSettings)
           and (window_days is None or (is_whole(window_days) and window_days >= 1)), Stage.FITNESS)
    if rule == RULE_RECENT:
        return (window_days or RECENT_WINDOW_DAYS) - 1
    if rule == RULE_STEADY_MIX:
        return (window_days or MIX_WINDOW_DAYS) - (0 if s.form_day == FORM_YESTERDAY else 1)
    return 0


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


def steady_form(fitness_input: float, fatigue_input: float,
                settings: FitnessSettings | None = None) -> float | None:
    """The form a sport settles at when every day counts as ``fitness_input`` for its fitness and as
    ``fatigue_input`` for its fatigue, in percent. None while that fitness is under the floor."""
    s = settings or FitnessSettings()
    expect(isinstance(s, FitnessSettings) and is_number(fitness_input) and is_number(fatigue_input)
           and fitness_input >= 0 and fatigue_input >= 0, Stage.FITNESS)
    if fitness_input < s.min_fitness_for_form:
        return None
    return (fitness_input - fatigue_input) / fitness_input * 100.0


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


def inputs_of_loads(family: str, loads: Mapping[str, FloatArray],
                    settings: FitnessSettings | None = None) -> tuple[FloatArray, FloatArray]:
    """What each day counts as for a sport's fitness and for its fatigue, from every family's own daily load
    (``loads``: by family, arrays of one length; a sport scope's ``load`` rows are its family's own load).
    For a reader that holds the values but not the explanations."""
    s = settings or FitnessSettings()
    expect(isinstance(s, FitnessSettings) and isinstance(family, str) and isinstance(loads, Mapping)
           and family in loads and all(family_of(sport_scope(f)) and is_float_array(series)
                                       and series.shape == loads[family].shape
                                       for f, series in loads.items()), Stage.FITNESS)
    scope = sport_scope(family)
    fitness_input: FloatArray = loads[family].astype(np.float64)
    fatigue_input: FloatArray = loads[family].astype(np.float64)
    for other, series in loads.items():
        if other != family:
            fitness_input = fitness_input + fitness_weight(scope, other, s) * series
            fatigue_input = fatigue_input + fatigue_weight(scope, other, s) * series
    return fitness_input, fatigue_input


# ------------------------------------------------------------------ the three rules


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
def usual_recent(series: SportSeries, *, since: date | None = None, window_days: int = RECENT_WINDOW_DAYS,
                 min_days: int = RECENT_MIN_DAYS) -> UsualLine:
    """Rule ``recent``: the median of the scope's form over the ``window_days`` days that end with the day
    (settled days with a value; at least ``min_days`` of them). From ``since`` on (default: the first day the
    series covers the window of)."""
    expect(is_whole(window_days) and is_whole(min_days) and 1 <= min_days <= window_days, Stage.FITNESS)
    start = _start(series, since, window_days - 1)
    settled = np.array([series.settled(i) for i in range(series.days)], dtype=np.bool_)
    counts = settled & ~np.isnan(series.form)
    found: list[tuple[float | None, str | None]] = []
    for i in range(start, series.days):
        reason = _no_form(series, i)
        if reason is None:
            low = max(i - window_days + 1, 0)
            window = series.form[low:i + 1][counts[low:i + 1]]
            if window.shape[0] < min_days:
                reason = REASON_TOO_FEW_DAYS
            else:
                found.append((float(np.median(window)), None))
                continue
        found.append((None, reason))
    return _line(series, RULE_RECENT, start, found)


@guard(Stage.FITNESS)
def usual_steady_mix(series: SportSeries, *, since: date | None = None,
                     window_days: int = MIX_WINDOW_DAYS) -> UsualLine:
    """Rule ``steady_mix``: the form the scope would settle at if the mean daily inputs of the
    ``window_days`` days behind the day's form went on for ever (``steady_form``). The window ends on the day
    before with ``form_day="yesterday"`` (the form is made from that day's numbers), else on the day itself.
    From ``since`` on (default: the first day the series covers the window of)."""
    expect(is_whole(window_days) and window_days >= 1, Stage.FITNESS)
    start = _start(series, since, days_before(RULE_STEADY_MIX, series.settings, window_days=window_days))
    shift = 1 if series.settings.form_day == FORM_YESTERDAY else 0
    fitness_input, fatigue_input = series.fitness_input.tolist(), series.fatigue_input.tolist()
    found: list[tuple[float | None, str | None]] = []
    for i in range(start, series.days):
        reason = _no_form(series, i)
        if reason is None:
            high = i - shift + 1  # the window is [high - window_days, high); days before the history are 0
            low = max(high - window_days, 0)
            level = steady_form(math.fsum(fitness_input[low:high]) / window_days,
                                math.fsum(fatigue_input[low:high]) / window_days, series.settings)
            if level is None:
                reason = REASON_NOT_ENOUGH_LOAD
            else:
                found.append((level, None))
                continue
        found.append((None, reason))
    return _line(series, RULE_STEADY_MIX, start, found)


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
    if rule == RULE_RECENT:
        return usual_recent(series, since=since)
    if rule == RULE_STEADY_MIX:
        return usual_steady_mix(series, since=since)
    return usual_slow(series, since=since)


__all__ = [
    "MIX_WINDOW_DAYS", "REASON_NOT_ENOUGH_LOAD", "REASON_NOT_SETTLED", "REASON_TOO_FEW_DAYS",
    "RECENT_MIN_DAYS", "RECENT_WINDOW_DAYS", "RULES", "RULE_RECENT", "RULE_SLOW", "RULE_STEADY_MIX",
    "SportSeries", "UsualLine", "days_before", "inputs_of_loads", "series_of_rows", "series_of_run",
    "slow_fatigue", "steady_form", "usual_level", "usual_recent", "usual_slow", "usual_steady_mix",
]
