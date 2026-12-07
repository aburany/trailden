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

A series also says whether its rows are up to date: something that will change them may still be waiting for
the worker (``pending``: a fitness mark, a load recompute after a threshold change, or files of the athlete
not processed yet), or the rows were made by other settings or another engine version (``outdated``: no rest
day is worked out from them then). Days before the first workout have no rows: the history starts there.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, tzinfo

from django.db.models import Max
from django.db.models.fields.json import KT
from django.utils import timezone

from trailden_engine.errors import EngineError
from trailden_engine.fitness import (
    KEY_FATIGUE,
    KEY_FITNESS,
    KEY_FORM,
    KEY_LOAD,
    KEYS,
    SCOPE_ALL,
    MetricRow,
    continue_model,
    contributions,
    daily_load,
    family_of,
    rows_of,
)
from trailden_web.core.models import Athlete
from trailden_web.training import days, fitness
from trailden_web.training.codes import RawFileStatus
from trailden_web.training.models import FitnessRecomputeMark, LoadRecomputeMark, MetricSnapshot, RawFile

LOGGER = logging.getLogger("trailden_web.training")

_KEY_ORDER = {key: i for i, key in enumerate(KEYS)}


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
    records = fitness.load_records(athlete_id)
    own = family_of(scope)
    if own is not None and not any(r.family == own and r.points > 0 for r in records):
        return None  # a sport has a series only when it has load in the history
    daily = daily_load(records, days.home_zone_of(athlete_id), day)
    if daily.days == 0:
        return None  # no workout, or the first one is after that day
    explained = contributions(daily, day, scope, key, fitness.FITNESS_SETTINGS)
    workouts = []
    for part in explained.contributions:
        if part.record.ref is None:  # every record of load_records has one
            raise RuntimeError("a workout without its activity id")
        workouts.append(WorkoutShare(part.record.ref, part.day, part.days_ago, part.weight, part.share))
    return DayContributions(day, scope, key, explained.value, explained.carried, tuple(workouts))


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


@dataclass(frozen=True)
class FitnessChart:
    first: date
    last: date
    today: date  # the athlete's local today: rest days are worked out up to it
    days: tuple[date, ...]  # every day of the range that has a number in some scope, oldest first
    lines: tuple[ChartLine, ...]  # in the order asked for (``scopes``), or every stored scope by name
    pending: bool  # as ``FitnessSeries``
    outdated: bool


def chart(athlete: Athlete | int, first: date, last: date, scopes: Iterable[str] | None = None, *,
          today: date | None = None) -> FitnessChart:
    """The values of ``scopes`` (default: every scope the athlete has rows of) for the local days ``first`` to
    ``last``, with the rest days up to today, as ``series`` gives them, without the explanations. One query
    reads the stored values (bare columns, and the two flags read from the explanation in the database)."""
    athlete_id = _athlete_id(athlete)
    wanted = None if scopes is None else tuple(dict.fromkeys(_checked_scope(scope) for scope in scopes))
    if first > last:
        raise ValueError("the first day is after the last")
    home = days.home_zone_of(athlete_id)
    if today is None:
        today = local_today(home)
    stored = MetricSnapshot.objects.of(athlete_id)
    pending, outdated = _state(athlete_id)
    rows = stored.filter(date__gte=first, date__lte=last)
    if wanted is not None:
        rows = rows.filter(scope__in=wanted)
    found: list[tuple[date, str, str, float, bool, str | None]] = [
        (day, scope, key, value, settled == "true", reason if isinstance(reason, str) else None)
        for day, scope, key, value, settled, reason in rows.values_list(
            "date", "scope", "key", "value", KT("explanation__settled"), KT("explanation__form"))]
    stored_last = stored.aggregate(last=Max("date"))["last"]
    if stored_last is not None and not outdated:
        for row in _rest_days(athlete_id, home, stored_last, max(first, stored_last + fitness.ONE_DAY),
                              min(last, today)):
            if wanted is None or row.scope in wanted:
                found.append((row.date, row.scope, row.key, row.value, row.explanation.get("settled") is True,
                              _reason(row)))
    return _chart_of(found, wanted, first, last, today, pending, outdated)


def _reason(row: MetricRow) -> str | None:
    reason = row.explanation.get("form")
    return reason if isinstance(reason, str) else None


def _chart_of(found: list[tuple[date, str, str, float, bool, str | None]], wanted: tuple[str, ...] | None,
              first: date, last: date, today: date, pending: bool, outdated: bool) -> FitnessChart:
    axis = tuple(sorted({row[0] for row in found}))
    at = {day: i for i, day in enumerate(axis)}
    order = wanted if wanted is not None else tuple(sorted({row[1] for row in found}))
    values: dict[str, dict[str, list[float | None]]] = {
        scope: {key: [None] * len(axis) for key in KEYS} for scope in order}
    settled: dict[str, dict[str, list[bool | None]]] = {
        scope: {key: [None] * len(axis) for key in SETTLED_KEYS} for scope in order}
    reasons: dict[str, list[str | None]] = {scope: [None] * len(axis) for scope in order}
    for day, scope, key, value, is_settled, reason in found:
        if key not in _KEY_ORDER:
            continue
        i = at[day]
        values[scope][key][i] = value
        if key in SETTLED_KEYS:
            settled[scope][key][i] = is_settled
        if key == KEY_FITNESS and reason is not None:
            reasons[scope][i] = reason
    lines = []
    for scope in order:
        own = values[scope]
        # A form reason only on a day without a form (the engine never writes both).
        reason_of = tuple(r if own[KEY_FORM][i] is None else None for i, r in enumerate(reasons[scope]))
        lines.append(ChartLine(
            scope=scope, load=tuple(own[KEY_LOAD]), fitness=tuple(own[KEY_FITNESS]),
            fatigue=tuple(own[KEY_FATIGUE]), form=tuple(own[KEY_FORM]), form_reason=reason_of,
            settled_from={key: _settled_from(axis, settled[scope][key]) for key in SETTLED_KEYS}))
    return FitnessChart(first, last, today, axis, tuple(lines), pending, outdated)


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
