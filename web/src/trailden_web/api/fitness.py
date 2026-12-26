"""``GET fitness`` and ``GET fitness/day`` (step 7c): the form chart's numbers, and one day of them explained.

- **The chart** (``fitness_chart``): one scope's load, fitness, fatigue and form for a range of local days,
  one value a day, lean, as ``fitness_read.chart`` reads them (rest days up to today included); a sport's
  usual level of form next to it (Ákos' rule C, ``slow``; the classic number has none: its usual level is
  always 0). The scope is one of a fixed set (``all`` and ``sport:<family>``). The range is capped
  (``RANGE_DAYS_MAX``).
- **One day explained** (``fitness_day``): that day's rows of the scope (``series``), what each workout adds
  to its fitness and its fatigue, largest first, each with its id (a page links to it), the rest summed so
  the numbers still add up, and the usual level with what it is made from (``fitness_read.explain_day``).

Both say ``pending`` and ``outdated`` (``fitness_read``'s state). Days are query parameters, never part of the
path (a path is logged), and none reaches a log or an error. "Today" is the athlete's, from the one clock.
Nothing here names a band, a zone or a risk: the numbers are shown as they are stored.
"""

from __future__ import annotations

import logging
import math
from datetime import date, timedelta
from typing import Annotated, Any

from django.http import HttpRequest
from ninja import Field, Router

from trailden_engine.errors import EngineError
from trailden_engine.fitness import (
    FORM_YESTERDAY,
    KEY_FATIGUE,
    KEY_FITNESS,
    KEY_FORM,
    KEY_LOAD,
    MetricRow,
    explain_en,
)
from trailden_web import clock
from trailden_web.api.core import ApiError, as_known, athlete, log_unknown
from trailden_web.api.schemas import (
    DAY_PATTERN,
    Contributions,
    DayAverage,
    DayForm,
    DayLoad,
    DayUsual,
    FitnessChart,
    FitnessDay,
    FitnessScope,
    FormReason,
    FormUnit,
    SettledFrom,
    Sport,
    UsualReason,
    WorkoutShare,
    responses,
)
from trailden_web.core.models import Athlete
from trailden_web.training import days, fitness_read

LOGGER = logging.getLogger("trailden_web.api")

DAY_REFUSED = "day_refused"  # a day that isn't one (30 February), or outside the years below
RANGE_REFUSED = "range_refused"  # the last day before the first, or a range longer than the cap
# The years a day may be in: as the calendar's (api/workouts.py), far past any history.
YEAR_MIN, YEAR_MAX = 1900, 9998
# The longest range one chart answer holds: 20 years and a few days (7320 days). Measured on ten made-up years
# of the classic number's scope with a sport's usual level (web/README.md, "The form chart"): one answer is
# one value a day, so this bounds its size and its time; "everything" over a longer history shows its last
# 20 years.
RANGE_DAYS_MAX = 7320
# The workouts a day's number lists by name: a fitness counts every workout of the last months (and every one
# before them a little), so the list is cut, largest first, and the rest summed (``others``).
SHARES_DEFAULT = 20
SHARES_MAX = 200

Day = Annotated[str, Field(pattern=DAY_PATTERN)]

router = Router(tags=["fitness"])


def _day(text: str, field: str) -> date:
    """A day of the query, "YYYY-MM-DD": a real date of the years above, else ``422 day_refused`` on the
    field (never the value sent)."""
    try:
        found = date.fromisoformat(text)
    except ValueError:
        raise ApiError(422, DAY_REFUSED, loc=("query", field)) from None
    if not YEAR_MIN <= found.year <= YEAR_MAX:
        raise ApiError(422, DAY_REFUSED, loc=("query", field))
    return found


def _today(who: Athlete) -> date:
    return clock.today_in(days.home_zone_of(who))


def _unit(scope: FitnessScope) -> FormUnit:
    return FormUnit.POINTS if scope is FitnessScope.ALL else FormUnit.PERCENT


@router.get("/fitness", operation_id="fitness_chart", response=responses(FitnessChart, 422))
def fitness_chart(request: HttpRequest, first: Day, last: Day,
                  scope: FitnessScope = FitnessScope.ALL) -> FitnessChart:
    """The scope's numbers for the local days ``first`` to ``last`` ("YYYY-MM-DD", both included; at most
    ``RANGE_DAYS_MAX`` days). A day that isn't one: ``422 day_refused``; ``last`` before ``first`` or a range
    too long: ``422 range_refused`` (on ``last``, on ``first``)."""
    begin, end = _day(first, "first"), _day(last, "last")
    if end < begin:
        raise ApiError(422, RANGE_REFUSED, loc=("query", "last"))
    if (end - begin).days + 1 > RANGE_DAYS_MAX:
        raise ApiError(422, RANGE_REFUSED, loc=("query", "first"))
    who = athlete(request)
    return chart_answer("fitness_chart", scope,
                        fitness_read.chart(who, begin, end, [scope.value], today=_today(who)))


def chart_answer(operation: str, scope: FitnessScope, found: fitness_read.FitnessChart) -> FitnessChart:
    """The reader's chart of the one ``scope`` as the API says it: this page's answer and Home's
    (``home.py``), so the two can't say a number in two ways. ``operation``: whose log lines they are."""
    line = found.lines[0]
    # Stored strings the contract no longer names (rows of an older engine) are left out, and logged.
    scopes = [known for s in found.stored_scopes if (known := as_known(FitnessScope, s)) is not None]
    log_unknown(operation, "scope", len(found.stored_scopes) - len(scopes))
    reasons = [None if r is None else as_known(FormReason, r) for r in line.form_reason]
    log_unknown(operation, "form reason",
                sum(r is not None and k is None for r, k in zip(line.form_reason, reasons, strict=True)))
    return FitnessChart(
        scope=scope, form_unit=_unit(scope), first=found.first, last=found.last, today=found.today,
        days=list(found.days), load=list(line.load), fitness=list(line.fitness), fatigue=list(line.fatigue),
        form=list(line.form), form_reason=reasons,
        settled_from=SettledFrom(fitness=line.settled_from[KEY_FITNESS],
                                 fatigue=line.settled_from[KEY_FATIGUE], form=line.settled_from[KEY_FORM]),
        usual=None if line.usual is None else list(line.usual),
        usual_reason=None if line.usual_reason is None else [
            None if r is None else UsualReason(r) for r in line.usual_reason],
        scopes=scopes, form_floor=found.form_floor, pending=found.pending, outdated=found.outdated)


@router.get("/fitness/day", operation_id="fitness_day", response=responses(FitnessDay, 422))
def fitness_day(request: HttpRequest, day: Day, scope: FitnessScope = FitnessScope.ALL,
                limit: Annotated[int, Field(ge=1, le=SHARES_MAX)] = SHARES_DEFAULT) -> FitnessDay:
    """The local ``day`` of the scope explained: its numbers, and what makes each one (the workouts of its
    fitness and its fatigue, at most ``limit`` each, largest first; the rest summed). A day without numbers
    (before the first workout, after today) answers with none. A day that isn't one: ``422 day_refused``."""
    asked = _day(day, "day")
    who = athlete(request)
    found = fitness_read.explain_day(who, asked, scope.value, today=_today(who))
    rows = found.found
    if rows is None:
        return FitnessDay(day=asked, scope=scope, form_unit=_unit(scope), today=found.today, stored=None,
                          load=None, fitness=None, fatigue=None, form=None, usual=None,
                          form_floor=found.form_floor, pending=found.pending, outdated=found.outdated)
    usual = found.usual
    return FitnessDay(
        day=asked, scope=scope, form_unit=_unit(scope), today=found.today, stored=rows.stored,
        load=_load(rows.row(KEY_LOAD)),
        fitness=_average(rows, KEY_FITNESS, found.fitness_by, found.fitness_adds_up, limit),
        fatigue=_average(rows, KEY_FATIGUE, found.fatigue_by, found.fatigue_adds_up, limit),
        form=_form(rows, asked),
        usual=None if usual is None else DayUsual(
            value=usual.value, reason=None if usual.reason is None else UsualReason(usual.reason),
            fitness=usual.fitness, slow_fatigue=usual.slow_fatigue),
        form_floor=found.form_floor, pending=found.pending, outdated=found.outdated)


def _number(told: dict[str, Any], name: str) -> float | None:
    """A number of a row's explanation (the engine's; None when it isn't there)."""
    value = told.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _sentence(row: MetricRow) -> str | None:
    """The engine's English for a row: an extra, never the only form. A row it can't say costs the sentence,
    never the answer (logged by its code)."""
    try:
        return explain_en(row)
    except EngineError as exc:
        LOGGER.warning("api: fitness_day: a row without its sentence (%s)", exc.code.value)
        return None


def _load(row: MetricRow | None) -> DayLoad | None:
    if row is None:
        return None
    told = row.explanation
    count = told.get("activities")
    workouts = count if isinstance(count, int) and not isinstance(count, bool) else 0
    return DayLoad(value=row.value, workouts=workouts, fitness_input=_number(told, "fitness_input"),
                   fatigue_input=_number(told, "fatigue_input"), explain_en=_sentence(row))


def _average(rows: fitness_read.FitnessDay, key: str, by: fitness_read.DayContributions | None,
             by_adds_up: bool | None, limit: int) -> DayAverage | None:
    row = rows.row(key)
    if row is None:
        return None
    told = row.explanation
    return DayAverage(value=row.value, settled=rows.settled(key) is True, previous=_number(told, "previous"),
                      input=_number(told, "input"), time_constant_days=_number(told, "time_constant_days"),
                      explain_en=_sentence(row), by=_by(by, by_adds_up is True, limit))


def _by(found: fitness_read.DayContributions | None, adds_up: bool, limit: int) -> Contributions | None:
    """The day's workouts, largest first: the first ``limit`` of them listed, the rest counted and summed. A
    workout of a sport the contract no longer names (rows of an older engine) is counted with the rest, so the
    shares still add up, and logged (review of 7c, C3)."""
    if found is None:
        return None
    named = [(w, sport) for w in found.workouts if (sport := as_known(Sport, w.family)) is not None]
    log_unknown("fitness_day", "sport", len(found.workouts) - len(named))
    listed = named[:limit]
    shown = {w.activity_id for w, _ in listed}
    rest = [w for w in found.workouts if w.activity_id not in shown]
    return Contributions(
        value=found.value, carried=found.carried,
        workouts=[WorkoutShare(workout_id=w.activity_id, day=w.day, days_ago=w.days_ago,
                               sport=sport, load_points=w.points, weight=w.weight, share=w.share)
                  for w, sport in listed],
        others=len(rest), others_share=math.fsum(w.share for w in rest), adds_up=adds_up)


def _form(rows: fitness_read.FitnessDay, asked: date) -> DayForm:
    row = rows.row(KEY_FORM)
    if row is None:
        reason = rows.form_reason
        known = None if reason is None else as_known(FormReason, reason)
        log_unknown("fitness_day", "form reason", int(reason is not None and known is None))
        return DayForm(value=None, settled=None, reason=known, made_from_day=None, fitness=None, fatigue=None,
                       explain_en=None)
    told = row.explanation
    made = asked - timedelta(days=1) if told.get("from") == FORM_YESTERDAY else asked
    return DayForm(value=row.value, settled=rows.settled(KEY_FORM) is True, reason=None, made_from_day=made,
                   fitness=_number(told, "fitness"), fatigue=_number(told, "fatigue"),
                   explain_en=_sentence(row))
