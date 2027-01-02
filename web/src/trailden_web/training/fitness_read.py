"""What the pages read of fitness, fatigue and form (step 7 makes the pages): plain functions, no views.

- ``series(athlete, first, last, scope)``: the rows of one scope for a range of local days, day by day, with
  what each day's rows say: the values, whether each is settled (``"settled"``), and why a form has no value
  (``"not_enough_fitness"``). **The days after the last stored day, up to the athlete's local today, are
  worked out here** (our choice): the stored rows end on the last workout's day, and a rest day is the stored
  series continued with no load (``continue_model``), which gives exactly the rows a full run up to today
  would. A day starts at midnight in the athlete's home zone, whenever a job last ran. Nothing is written.
- ``contributions_of(athlete, day, scope, key)``: what each workout adds to one day's fitness or fatigue (the
  engine's ``contributions``), each with its activity's id.
- ``chart(athlete, first, last, scopes)``: the same numbers, lean, for drawing years: values per day for
  several scopes in one call, and only the flags a chart needs (from which day each line is settled, and why
  a day has no form). ``series`` stays the reader of the day a user clicks: it carries every row's
  explanation, which costs about 15 times as much (design review, M5b).
- ``loads(athlete, first, last)``: the days with training and the load of each, every sport together: the
  chart's own numbers, without the rest of it.
- **A sport's usual level of form** (step 7c; ``chart`` gives it per day, ``explain_day`` for one day with
  what it is made from): Ákos' rule C, ``slow`` (``trailden_engine.fitness.usual``): the form the sport would
  have if its fatigue were counted as slowly as its fitness. It is worked out from the stored rows of the
  same days, rest days included, through the engine's own ``slow_fatigue``: a day's level needs the fitness
  its form is made from (the day before's) of the scope, of ``all`` and of ``sport:strength``, so the chart
  reads those scopes and the day before its range too, and shows neither. A day without a level says why,
  with a fixed code (``USUAL_REASONS``), never a guess. The classic number (``all``) has none: its usual
  level is always 0, the zero line.
- ``explain_day(athlete, day, scope)``: one day of one scope, explained: its rows (``series``), what moved
  its fitness and its fatigue (``contributions_of``), and a sport's usual level with what it is made from.

A series also says whether its rows are up to date: something that will change them may still be waiting for
the worker (``pending``: a fitness mark, a load recompute after a threshold change, or files of the athlete
not processed yet), or the rows were made by other settings or another engine version (``outdated``: no rest
day is worked out from them then). Days before the first workout have no rows: the history starts there.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta, tzinfo

import numpy as np
from django.db.models import Max, Subquery
from django.db.models.fields.json import KT
from django.utils import timezone

from trailden_engine.errors import EngineError
from trailden_engine.fitness import (
    FORM_YESTERDAY,
    KEY_FATIGUE,
    KEY_FITNESS,
    KEY_FORM,
    KEY_LOAD,
    KEYS,
    REASON_NOT_ENOUGH_FITNESS,
    SCOPE_ALL,
    LoadRecord,
    MetricRow,
    continue_model,
    contributions,
    daily_load,
    family_of,
    rows_of,
    sport_scope,
)
from trailden_engine.fitness.model import STRENGTH
from trailden_engine.fitness.usual import REASON_NOT_SETTLED, slow_fatigue
from trailden_engine.load.codes import FAMILIES
from trailden_web.core.models import Athlete
from trailden_web.training import days, fitness
from trailden_web.training.codes import RawFileStatus
from trailden_web.training.models import FitnessRecomputeMark, LoadRecomputeMark, MetricSnapshot, RawFile

LOGGER = logging.getLogger("trailden_web.training")

_KEY_ORDER = {key: i for i, key in enumerate(KEYS)}
STRENGTH_SCOPE = sport_scope(STRENGTH)

# Why a day of a sport has no usual level (fixed codes, in the order they are decided): the engine's two
# (``not_settled``: the day's form is not settled; ``not_enough_fitness``: the day's form has no value), and
# the reader's own: ``outdated`` (the rows were made by other settings or another engine version: today's
# weights on them would be a guess; the next update works them out again), ``no_rows`` (a fitness number the
# level is made from isn't there: never in a whole history), ``refused`` (the engine refused the numbers:
# logged by its code).
USUAL_OUTDATED = "outdated"
USUAL_NO_ROWS = "no_rows"
USUAL_REFUSED = "refused"
USUAL_REASONS = (REASON_NOT_SETTLED, REASON_NOT_ENOUGH_FITNESS, USUAL_OUTDATED, USUAL_NO_ROWS, USUAL_REFUSED)
# The code a log line gives a stored value the engine no longer names (a load row's sport family, rows of an
# older engine): left out, never a 500 (review of 7c, C3; the API's ``core.UNKNOWN_VALUE``).
UNKNOWN_VALUE = "unknown_value"


def _athlete_id(athlete: Athlete | int) -> int:
    athlete_id = athlete.pk if isinstance(athlete, Athlete) else athlete
    if type(athlete_id) is not int:
        raise TypeError("an athlete, or the id of one")
    return athlete_id


def _checked_scope(scope: str) -> str:
    """``all`` or ``sport:<family>``; anything else is a ``ValueError``."""
    try:
        family_of(scope)
    except EngineError:
        raise ValueError("a scope is 'all' or 'sport:<family>'") from None
    return scope


def local_today(home: tzinfo) -> date:
    """Today in the athlete's home zone."""
    return timezone.now().astimezone(home).date()


@dataclass(frozen=True)
class FitnessDay:
    """One day of one scope: its rows (``load``, ``fitness``, ``fatigue``, and ``form`` when it has a value),
    in the order of the engine's ``KEYS``. ``explain_en(row)`` turns a row into English."""

    date: date
    rows: tuple[MetricRow, ...]
    stored: bool  # False: a rest day after the last stored day, worked out when read

    def row(self, key: str) -> MetricRow | None:
        return next((row for row in self.rows if row.key == key), None)

    def value(self, key: str) -> float | None:
        """The number of a key. None: it has no value that day (only a sport's form can have none)."""
        found = self.row(key)
        return None if found is None else found.value

    def settled(self, key: str) -> bool | None:
        """Whether the history behind the number is long enough to trust it (a load always is). None: the key
        has no value that day."""
        found = self.row(key)
        if found is None:
            return None
        return key == KEY_LOAD or found.explanation.get("settled") is True

    @property
    def form_reason(self) -> str | None:
        """Why the form has no value that day: ``"not_enough_fitness"`` (the sport's fitness is under the
        floor). None when it has one."""
        if self.row(KEY_FORM) is not None:
            return None
        found = self.row(KEY_FITNESS)
        reason = None if found is None else found.explanation.get("form")
        return reason if isinstance(reason, str) else None


@dataclass(frozen=True)
class FitnessSeries:
    """The days of one scope from ``first`` to ``last`` that have numbers, oldest first."""

    scope: str
    first: date
    last: date
    today: date  # the athlete's local today: rest days are worked out up to it
    days: tuple[FitnessDay, ...]
    # Something waits for the worker that will change the rows: a fitness mark (a change came in), a load
    # recompute (a threshold changed), or files of the athlete not processed yet (an import).
    pending: bool
    outdated: bool  # the stored rows were made by other settings or another engine version

    @property
    def up_to_date(self) -> bool:
        return not self.pending and not self.outdated

    @property
    def rows(self) -> tuple[MetricRow, ...]:
        return tuple(row for day in self.days for row in day.rows)


def series(athlete: Athlete | int, first: date, last: date, scope: str = SCOPE_ALL, *,
           today: date | None = None) -> FitnessSeries:
    """The rows of ``scope`` for the local days ``first`` to ``last`` (both included), including the rest days
    up to today (``today``: the athlete's local today unless given)."""
    athlete_id = _athlete_id(athlete)
    _checked_scope(scope)
    if first > last:
        raise ValueError("the first day is after the last")
    home = days.home_zone_of(athlete_id)
    if today is None:
        today = local_today(home)
    stored = MetricSnapshot.objects.of(athlete_id)
    pending, outdated = _state(athlete_id)
    found = [fitness.metric_row(row) for row in
             stored.filter(scope=scope, date__gte=first, date__lte=last).order_by("date", "key")]
    by_day: dict[date, list[MetricRow]] = {}
    for row in found:
        by_day.setdefault(row.date, []).append(row)
    stored_last = stored.aggregate(last=Max("date"))["last"]
    rest: dict[date, list[MetricRow]] = {}
    if stored_last is not None and not outdated:
        for row in _rest_days(athlete_id, home, stored_last, max(first, stored_last + fitness.ONE_DAY),
                              min(last, today)):
            if row.scope == scope:
                rest.setdefault(row.date, []).append(row)
    out = [FitnessDay(day, _ordered(rows), True) for day, rows in by_day.items()]
    out += [FitnessDay(day, _ordered(rows), False) for day, rows in rest.items()]
    out.sort(key=lambda d: d.date)
    return FitnessSeries(scope, first, last, today, tuple(out), pending, outdated)


def _state(athlete_id: int) -> tuple[bool, bool]:
    """``(pending, outdated)`` of the athlete's rows (see ``FitnessSeries``)."""
    outdated = (MetricSnapshot.objects.of(athlete_id)
                .exclude(model_version=fitness.FITNESS_SETTINGS.model_version()).exists())
    pending = (FitnessRecomputeMark.objects.of(athlete_id).exists()
               or LoadRecomputeMark.objects.of(athlete_id).exists()
               or RawFile.objects.of(athlete_id).filter(status=RawFileStatus.WAITING.value).exists())
    return pending, outdated


def _ordered(rows: Iterable[MetricRow]) -> tuple[MetricRow, ...]:
    return tuple(sorted(rows, key=lambda row: _KEY_ORDER.get(row.key, len(_KEY_ORDER))))


def _rest_days(athlete_id: int, home: tzinfo, stored_last: date, since: date, until: date) -> list[MetricRow]:
    """The rows of every scope from ``since`` to ``until``: the stored series continued from its last day with
    no load. Nothing when the range is empty, or when the last day's rows can't be read (logged, by code)."""
    if since > until:
        return []
    state = fitness.stored_state(athlete_id, stored_last)
    if state is None:
        LOGGER.warning("athlete %s: the rest days could not be worked out: the last stored day is not whole",
                       athlete_id)
        return []
    try:
        run = continue_model(state, daily_load([], home, until, since=stored_last + fitness.ONE_DAY),
                             fitness.FITNESS_SETTINGS)
        return rows_of(run, since=since)
    except EngineError as exc:
        LOGGER.warning("athlete %s: the rest days could not be worked out: %s", athlete_id, exc.code.value)
        return []


@dataclass(frozen=True)
class WorkoutShare:
    """One workout's part of a day's fitness or fatigue."""

    activity_id: int
    day: date  # the local day the workout counts on
    days_ago: int  # 0: the day asked about
    weight: float  # 1 for the sport itself and for "all"; the cross weight for another sport
    share: float  # what it adds to the value, in points
    family: str  # the sport its load was worked out for (an edit's sport override counts)
    points: float  # its load points


@dataclass(frozen=True)
class DayContributions:
    """A day's fitness or fatigue as a sum: ``value = carried + the shares`` (``carried`` is 0: a whole
    history starts from nothing). The workouts are largest first; those that add nothing are left out."""

    day: date
    scope: str
    key: str
    value: float
    carried: float
    workouts: tuple[WorkoutShare, ...]


def contributions_of(athlete: Athlete | int, day: date, scope: str, key: str) -> DayContributions | None:
    """What each workout adds to the ``key`` (``fitness`` or ``fatigue``) of ``scope`` on the local ``day``,
    worked out from the stored loads. None: there is no such number that day (before the first workout, or a
    sport with no load in the history)."""
    athlete_id = _athlete_id(athlete)
    _checked_scope(scope)
    if key not in (KEY_FITNESS, KEY_FATIGUE):
        raise ValueError("contributions are of fitness or fatigue")
    return _contributions(_load_records(athlete_id), days.home_zone_of(athlete_id), day, scope, key)


def _load_records(athlete_id: int) -> list[LoadRecord]:
    """``fitness.load_records``, for the explanations: a load row of a sport family the engine no longer
    knows (rows of an older engine, until the update works them out again) is left out instead of refusing the
    whole explanation, and counted in one log line by the fixed code ``unknown_value`` (review of 7c, C3).
    Its share is then missing from the list, which says so (``adds_up``)."""
    out: list[LoadRecord] = []
    unknown = 0
    for ref, start, offset, family, points in fitness.load_rows(athlete_id):
        if family not in FAMILIES:
            unknown += 1
            continue
        out.append(LoadRecord(start, offset, family, float(points), ref))
    if unknown:
        LOGGER.warning("athlete %s: %d load row(s) of a sport no longer known left out of an explanation "
                       "(%s)", athlete_id, unknown, UNKNOWN_VALUE)
    return out


def _contributions(records: list[LoadRecord], home: tzinfo, day: date, scope: str,
                   key: str) -> DayContributions | None:
    own = family_of(scope)
    if own is not None and not any(r.family == own and r.points > 0 for r in records):
        return None  # a sport has a series only when it has load in the history
    daily = daily_load(records, home, day)
    if daily.days == 0:
        return None  # no workout, or the first one is after that day
    explained = contributions(daily, day, scope, key, fitness.FITNESS_SETTINGS)
    workouts = []
    for part in explained.contributions:
        if part.record.ref is None:  # every record of load_records has one
            raise RuntimeError("a workout without its activity id")
        workouts.append(WorkoutShare(part.record.ref, part.day, part.days_ago, part.weight, part.share,
                                     part.record.family, part.record.points))
    return DayContributions(day, scope, key, explained.value, explained.carried, tuple(workouts))


@dataclass(frozen=True)
class DayExplained:
    """One day of one scope, explained (a page's click on a day): its rows as ``series`` gives them, what each
    workout adds to its fitness and its fatigue, and a sport's usual level with what it is made from.

    The workouts are worked out from the loads as they are **now**, with today's settings; the numbers are the
    stored rows. The two differ while something waits for the worker (a new workout, an RPE or sport edit: the
    load is written at once, the rows wait; ``pending``) and when the rows were made by other settings or
    another engine (``outdated``). ``fitness_adds_up`` and ``fatigue_adds_up`` say whether the workouts add up
    to the stored number (within ``ADDS_UP_WITHIN``, relative or absolute); None when there is no list (review
    of 7c, S2)."""

    day: date
    scope: str
    today: date  # the athlete's local today
    found: FitnessDay | None  # its rows; None: no numbers that day (before the first workout, or after today)
    fitness_by: DayContributions | None  # None without a day, or for a sport with no load in the history
    fatigue_by: DayContributions | None
    usual: UsualDay | None  # None for "all" (its usual level is always 0), or without a day
    pending: bool  # as ``FitnessSeries``
    outdated: bool
    fitness_adds_up: bool | None  # None: no list (``fitness_by`` None) or no number
    fatigue_adds_up: bool | None
    form_floor: float  # under this fitness (points) a sport's form has no value (the model's setting)


# How near the workouts' sum must be to the stored number to count as the same (relative, and absolute for a
# number near 0): float sums in another order differ far less; a workout added or edited, far more.
ADDS_UP_WITHIN = 1e-9


def form_floor() -> float:
    """The fitness (points) under which a sport's form has no value: the model's setting, for the pages to
    say (review of 7c, C6), never a number of their own."""
    return float(fitness.FITNESS_SETTINGS.min_fitness_for_form)


def adds_up(by: DayContributions | None, stored: float | None) -> bool | None:
    """Whether the workouts of ``by`` add up to the ``stored`` number. None when either is missing."""
    if by is None or stored is None:
        return None
    return math.isclose(by.value, stored, rel_tol=ADDS_UP_WITHIN, abs_tol=ADDS_UP_WITHIN)


def explain_day(athlete: Athlete | int, day: date, scope: str = SCOPE_ALL, *,
                today: date | None = None) -> DayExplained:
    """The local ``day`` of ``scope`` explained: ``series`` of that one day, ``contributions_of`` its fitness
    and its fatigue (the loads read once for both), whether those add up to the stored numbers, and its usual
    level as ``chart`` gives it."""
    athlete_id = _athlete_id(athlete)
    _checked_scope(scope)
    home = days.home_zone_of(athlete_id)
    if today is None:
        today = local_today(home)
    found = series(athlete_id, day, day, scope, today=today)
    the_day = found.days[0] if found.days else None
    if the_day is None:
        return DayExplained(day, scope, today, None, None, None, None, found.pending, found.outdated, None,
                            None, form_floor())
    _, levels = _chart(athlete_id, day, day, [scope], today)
    level = levels.get(scope)
    records = _load_records(athlete_id)
    fitness_by = _contributions(records, home, day, scope, KEY_FITNESS)
    fatigue_by = _contributions(records, home, day, scope, KEY_FATIGUE)
    return DayExplained(
        day, scope, today, the_day, fitness_by, fatigue_by, level[0] if level else None, found.pending,
        found.outdated, adds_up(fitness_by, the_day.value(KEY_FITNESS)),
        adds_up(fatigue_by, the_day.value(KEY_FATIGUE)), form_floor())


# ------------------------------------------------------------------ the lean reader, for charts


SETTLED_KEYS = (KEY_FITNESS, KEY_FATIGUE, KEY_FORM)  # a load is a fact: always settled


@dataclass(frozen=True)
class ChartLine:
    """One scope's values, one per day of the chart's ``days`` (None: no number that day)."""

    scope: str
    load: tuple[float | None, ...]
    fitness: tuple[float | None, ...]
    fatigue: tuple[float | None, ...]
    form: tuple[float | None, ...]
    # Why a day has no form: "not_enough_fitness" (a sport's fitness is under the floor), else None.
    form_reason: tuple[str | None, ...]
    # For ``fitness``, ``fatigue`` and ``form``: the first day of the chart from which every number of the key
    # is settled (the history behind it is long enough). None: not settled on the last day that has one.
    settled_from: Mapping[str, date | None]
    # A sport's usual level of form, in percent like its form, and why a day has none (``USUAL_REASONS``).
    # None for "all": its usual level is always 0, the zero line.
    usual: tuple[float | None, ...] | None = None
    usual_reason: tuple[str | None, ...] | None = None


@dataclass(frozen=True)
class FitnessChart:
    first: date
    last: date
    today: date  # the athlete's local today: rest days are worked out up to it
    days: tuple[date, ...]  # every day of the range that has a number in some scope, oldest first
    lines: tuple[ChartLine, ...]  # in the order asked for (``scopes``), or every stored scope by name
    pending: bool  # as ``FitnessSeries``
    outdated: bool
    stored_scopes: tuple[str, ...] = ()  # every scope the athlete has rows of, by name (a page's choices)
    form_floor: float = field(default_factory=lambda: form_floor())  # under it a sport's form has no value


@dataclass(frozen=True)
class UsualDay:
    """A sport's usual level of form on one day (rule C, ``slow``) and what it is made from: ``value`` =
    100 x (``fitness`` - ``slow_fatigue``) / ``fitness``, the fitness being the one the day's form is made
    from (the day before's, by default). No value: ``reason`` says why (``USUAL_REASONS``)."""

    value: float | None
    reason: str | None
    fitness: float | None
    slow_fatigue: float | None  # the sport's fatigue input averaged as slowly as its fitness


_NO_USUAL: dict[str, UsualDay] = {reason: UsualDay(None, reason, None, None) for reason in USUAL_REASONS}

# One value read for a chart: the day, the scope, the key, the value, its "settled" flag, a form's reason.
_Found = tuple[date, str, str, float, bool, str | None]


def chart(athlete: Athlete | int, first: date, last: date, scopes: Iterable[str] | None = None, *,
          today: date | None = None) -> FitnessChart:
    """The values of ``scopes`` (default: every scope the athlete has rows of) for the local days ``first`` to
    ``last``, with the rest days up to today, as ``series`` gives them, without the explanations, and each
    sport scope's usual level of form. One query reads the stored values (bare columns, and the two flags read
    from the explanation in the database): of the scopes asked for and, for a usual level, of ``all`` and
    ``sport:strength`` too, from the day before ``first`` (a day's level is made from the day before's
    fitness). Neither the extra scopes nor the day before are shown."""
    chart_, _ = _chart(_athlete_id(athlete), first, last, scopes, today)
    return chart_


def loads(athlete: Athlete | int, first: date, last: date) -> dict[date, float]:
    """The load of each local day with training from ``first`` to ``last``, every sport together, as
    ``chart`` has it. One query. Whether the rows are up to date is the chart's to say."""
    return dict(MetricSnapshot.objects.of(_athlete_id(athlete)).filter(
        scope=SCOPE_ALL, key=KEY_LOAD, date__gte=first, date__lte=last, value__gt=0)
        .values_list("date", "value"))


def _chart(athlete_id: int, first: date, last: date, scopes: Iterable[str] | None,
           today: date | None) -> tuple[FitnessChart, dict[str, tuple[UsualDay, ...]]]:
    """The chart, and every sport line's usual level day by day with what it is made from."""
    wanted = None if scopes is None else tuple(dict.fromkeys(_checked_scope(scope) for scope in scopes))
    if first > last:
        raise ValueError("the first day is after the last")
    home = days.home_zone_of(athlete_id)
    if today is None:
        today = local_today(home)
    stored = MetricSnapshot.objects.of(athlete_id)
    pending, outdated = _state(athlete_id)
    usual = wanted is None or any(family_of(scope) is not None for scope in wanted)
    read = wanted if wanted is None or not usual else tuple(
        dict.fromkeys((*wanted, SCOPE_ALL, STRENGTH_SCOPE)))
    reach = first - fitness.ONE_DAY if usual and first > date.min else first
    rows = stored.filter(date__gte=reach, date__lte=last)
    if read is not None:
        rows = rows.filter(scope__in=read)
    found: list[_Found] = [
        (day, scope, key, value, settled == "true", reason if isinstance(reason, str) else None)
        for day, scope, key, value, settled, reason in rows.values_list(
            "date", "scope", "key", "value", KT("explanation__settled"), KT("explanation__form"))]
    # The last stored day and every scope it has (a scope has rows on every day of the history): one query.
    last_day = list(stored.filter(date=Subquery(stored.order_by("-date").values("date")[:1]), key=KEY_FITNESS)
                    .values_list("date", "scope"))
    stored_last = last_day[0][0] if last_day else None
    stored_scopes = tuple(sorted(scope for _, scope in last_day))
    if stored_last is not None and not outdated:
        for row in _rest_days(athlete_id, home, stored_last, max(reach, stored_last + fitness.ONE_DAY),
                              min(last, today)):
            if read is None or row.scope in read:
                found.append((row.date, row.scope, row.key, row.value, row.explanation.get("settled") is True,
                              _reason(row)))
    return _chart_of(athlete_id, found, wanted, first, last, today, pending, outdated, stored_scopes)


def _reason(row: MetricRow) -> str | None:
    reason = row.explanation.get("form")
    return reason if isinstance(reason, str) else None


def _chart_of(athlete_id: int, found: list[_Found], wanted: tuple[str, ...] | None, first: date, last: date,
              today: date, pending: bool, outdated: bool,
              stored_scopes: tuple[str, ...]) -> tuple[FitnessChart, dict[str, tuple[UsualDay, ...]]]:
    # What the chart shows: the range's days, the scopes asked for. The rest (the day before, all and
    # strength for a usual level) is read for the usual levels only.
    shown = [row for row in found if row[0] >= first and (wanted is None or row[1] in wanted)]
    axis = tuple(sorted({row[0] for row in shown}))
    at = {day: i for i, day in enumerate(axis)}
    order = wanted if wanted is not None else tuple(sorted({row[1] for row in shown}))
    values: dict[str, dict[str, list[float | None]]] = {
        scope: {key: [None] * len(axis) for key in KEYS} for scope in order}
    settled: dict[str, dict[str, list[bool | None]]] = {
        scope: {key: [None] * len(axis) for key in SETTLED_KEYS} for scope in order}
    reasons: dict[str, list[str | None]] = {scope: [None] * len(axis) for scope in order}
    for day, scope, key, value, is_settled, reason in shown:
        if key not in _KEY_ORDER:
            continue
        i = at[day]
        values[scope][key][i] = value
        if key in SETTLED_KEYS:
            settled[scope][key][i] = is_settled
        if key == KEY_FITNESS and reason is not None:
            reasons[scope][i] = reason
    # For the usual levels: every fitness read (the day before's included), and whether a day's form is
    # settled, from the classic number's form row (every day has one; "settled" depends on the day only).
    fitness_at = {(scope, day): value for day, scope, key, value, _, _ in found if key == KEY_FITNESS}
    form_settled = {day: flag for day, scope, key, _, flag, _ in found
                    if scope == SCOPE_ALL and key == KEY_FORM}
    lines = []
    usual: dict[str, tuple[UsualDay, ...]] = {}
    for scope in order:
        own = values[scope]
        # A form reason only on a day without a form (the engine never writes both).
        reason_of = tuple(r if own[KEY_FORM][i] is None else None for i, r in enumerate(reasons[scope]))
        level = _usual_days(athlete_id, scope, axis, own[KEY_FORM], fitness_at, form_settled, outdated)
        if level is not None:
            usual[scope] = level
        lines.append(ChartLine(
            scope=scope, load=tuple(own[KEY_LOAD]), fitness=tuple(own[KEY_FITNESS]),
            fatigue=tuple(own[KEY_FATIGUE]), form=tuple(own[KEY_FORM]), form_reason=reason_of,
            settled_from={key: _settled_from(axis, settled[scope][key]) for key in SETTLED_KEYS},
            usual=None if level is None else tuple(d.value for d in level),
            usual_reason=None if level is None else tuple(d.reason for d in level)))
    return FitnessChart(first, last, today, axis, tuple(lines), pending, outdated, stored_scopes,
                        form_floor()), usual


def _usual_days(athlete_id: int, scope: str, axis: tuple[date, ...], form: list[float | None],
                fitness_at: Mapping[tuple[str, date], float], form_settled: Mapping[date, bool],
                outdated: bool) -> tuple[UsualDay, ...] | None:
    """A sport scope's usual level on each day of ``axis`` (None for ``all``): rule C, ``slow``, as the
    engine's ``usual_slow`` gives it from the same rows (a test holds the two equal, bit for bit), through
    the engine's own ``slow_fatigue``. The codes of no value come in the engine's order, the reader's own
    around them: no rows of the scope that day; not settled; no form; a fitness it is made from missing."""
    family = family_of(scope)
    if family is None:
        return None
    if outdated:
        return tuple(_NO_USUAL[USUAL_OUTDATED] for _ in axis)
    settings = fitness.FITNESS_SETTINGS
    behind = fitness.ONE_DAY if settings.form_day == FORM_YESTERDAY else timedelta(0)
    # Strength counts for every sport's fatigue: its fitness is 0 in a history without strength.
    has_strength = any(of == STRENGTH_SCOPE for of, _ in fitness_at)
    out: list[UsualDay] = []
    todo: list[tuple[int, float, float, float]] = []  # index, the scope's, all's and strength's fitness
    for i, day in enumerate(axis):
        made = day - behind  # the day the form is made from
        mine, everything = fitness_at.get((scope, made)), fitness_at.get((SCOPE_ALL, made))
        strong = fitness_at.get((STRENGTH_SCOPE, made)) if has_strength else 0.0
        if (scope, day) not in fitness_at or day not in form_settled:
            reason = USUAL_NO_ROWS
        elif not form_settled[day]:
            reason = REASON_NOT_SETTLED
        elif form[i] is None:
            reason = REASON_NOT_ENOUGH_FITNESS
        elif mine is None or everything is None or strong is None:
            reason = USUAL_NO_ROWS
        else:
            todo.append((i, mine, everything, strong))
            out.append(_NO_USUAL[USUAL_NO_ROWS])  # replaced below
            continue
        out.append(_NO_USUAL[reason])
    if todo:
        try:
            slow = slow_fatigue(family, np.array([t[1] for t in todo], dtype=np.float64),
                                np.array([t[2] for t in todo], dtype=np.float64),
                                np.array([t[3] for t in todo], dtype=np.float64), settings)
        except EngineError as exc:
            LOGGER.warning("athlete %s: no usual level of form: the engine refused it (%s)", athlete_id,
                           exc.code.value)
            for i, *_ in todo:
                out[i] = _NO_USUAL[USUAL_REFUSED]
        else:
            for k, (i, mine, _, _) in enumerate(todo):
                slow_k = float(slow[k])
                out[i] = UsualDay((mine - slow_k) / mine * 100.0, None, mine, slow_k)
    return tuple(out)


def _settled_from(axis: tuple[date, ...], flags: list[bool | None]) -> date | None:
    """The first day after the last unsettled one (days without a number are skipped). None: the last day
    with a number is not settled, or no day has one."""
    start: date | None = None
    for day, flag in zip(axis, flags, strict=True):
        if flag is None:
            continue
        if flag:
            if start is None:
                start = day
        else:
            start = None
    return start
