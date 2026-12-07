"""What the pages read of the workouts themselves (step 7 makes the pages): plain functions, no views.

- ``overview(athlete)``: how many workouts, the first and the last workout's day, files waiting or refused.
- ``page(athlete, offset=0, limit=50)``: one page of the list, newest first.
- ``month(athlete, year, month)``: the workouts whose local day is in one calendar month (the calendar).
- ``detail(athlete, activity_id)``: one workout, with what its file said as an extra.

Three things are decided here once, so no page decides them again (design review, M5a):

- **Which sport**: the family the derived rows were worked out for (an edit's sport override counts there):
  the best efforts' family, else the load's; a workout with neither yet takes the rule those rows will use
  (the override, else the file's family).
- **Which day and which local time**: only ``days.py`` says (``local_start_of``; its date is the day).
- **Which numbers** (Ákos, 7 Dec): **the cleaned ones everywhere**: the best-efforts row's distance, moving
  time and climbing, the numbers the totals add up. A workout whose best efforts (or load) are not there yet
  is ``pending``, with no numbers: it never falls back to the file's summary. The summary is only on the
  detail, as ``as_recorded``.

A list is read in one query (the activity with its edit, load and best efforts, joined), plus the home zone:
two queries for any size of page or month. Nothing here writes, and nothing is logged.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Count, Max, Min, Q, QuerySet

from trailden_web.core.models import Athlete
from trailden_web.training import days
from trailden_web.training.codes import RawFileStatus
from trailden_web.training.models import Activity, ActivityEdit, ActivityLoad, BestEffort, RawFile

PAGE_DEFAULT = 50
PAGE_MAX = 200
# A workout's local day is at most 14 hours from its UTC start (``trailden_engine.days``): a month's rows are
# read with two days to spare at each end, then kept by their local day.
MARGIN = timedelta(days=2)
YEARS = (1900, 9998)  # the years a month may be asked for (the margin must not leave the calendar)

def _athlete_id(athlete: Athlete | int) -> int:
    athlete_id = athlete.pk if isinstance(athlete, Athlete) else athlete
    if type(athlete_id) is not int:
        raise TypeError("an athlete, or the id of one")
    return athlete_id


@dataclass(frozen=True)
class Workout:
    """One workout as a list, a calendar or a detail shows it."""

    id: int
    start: datetime  # the start, UTC
    utc_offset_min: int | None  # the offset the watch recorded; None: the home zone decided the day
    day: date  # the local day it counts on (``days.py``)
    local_start: datetime  # the start on the athlete's clock (aware; ``days.py``)
    sport: str  # the family its numbers were worked out for (see the module's text)
    indoor: bool
    name: str  # the athlete's own name for it; "" none
    distance_m: float | None  # cleaned; None: no distance (indoors, a pool without one) or pending
    moving_s: int | None  # moving time, cleaned; None: pending
    climb_m: float | None  # cleaned; None: no altitude, or pending
    load_points: float | None  # the stored load's points; None: no load row (pending)
    pending: bool  # its best efforts or its load wait for the worker: the numbers come then


@dataclass(frozen=True)
class WorkoutPage:
    items: tuple[Workout, ...]  # newest first
    offset: int
    limit: int
    next_offset: int | None  # the offset of the next page; None: this is the last one


@dataclass(frozen=True)
class WorkoutMonth:
    year: int
    month: int
    items: tuple[Workout, ...]  # by local day, then start


@dataclass(frozen=True)
class AsRecorded:
    """What the workout's file said about itself (the engine's summary of the raw track). Never a page's main
    number: it is not cleaned (a car drive is in it), so it doesn't add up to the totals."""

    elapsed_s: float
    timer_s: float
    distance_m: float | None
    distance_source: str
    ascent_m: float | None
    descent_m: float | None
    avg_speed_mps: float | None
    avg_heart_rate: float | None
    max_heart_rate: float | None
    avg_power: float | None
    max_power: float | None
    avg_cadence: float | None


@dataclass(frozen=True)
class WorkoutDetail:
    workout: Workout
    file_sport: str | None  # the sport and sub sport as the file names them
    file_sub_sport: str | None
    has_gps: bool
    sport_override: str  # the athlete's override ("" none): ``workout.sport`` already follows it
    rpe: float | None
    load_method: str | None  # which method gave the points; None: no load row
    load_confidence: str | None
    as_recorded: AsRecorded


@dataclass(frozen=True)
class Overview:
    workouts: int
    first_day: date | None  # the local day of the first workout; None: none yet
    last_day: date | None
    files_waiting: int  # stored, not processed yet
    files_failed: int  # refused by the engine, or failed for a reason no one expected


def _rows(athlete_id: int) -> QuerySet[Activity]:
    """The activity with what a list shows of its edit, load and best efforts: one query (joins), not one per
    workout. The engine's jsonb results are not read."""
    return (Activity.objects.of(athlete_id).select_related("edit", "load", "best_efforts")
            .defer("load__data", "best_efforts__data"))


def _related[R: (ActivityEdit, ActivityLoad, BestEffort)](activity: Activity, name: str,
                                                          kind: type[R]) -> R | None:
    """A one-to-one row joined by ``select_related``; None when there is none (no query either way)."""
    try:
        found = getattr(activity, name)
    except ObjectDoesNotExist:
        return None
    return found if isinstance(found, kind) else None


def _workout(activity: Activity, home: tzinfo) -> Workout:
    edit = _related(activity, "edit", ActivityEdit)
    load = _related(activity, "load", ActivityLoad)
    efforts = _related(activity, "best_efforts", BestEffort)
    if efforts is not None:
        sport = efforts.family
    elif load is not None:
        sport = load.family
    else:
        sport = edit.sport_override if edit is not None and edit.sport_override else activity.family
    local = days.local_start_of(activity, home)
    return Workout(
        id=activity.pk, start=activity.start_time, utc_offset_min=activity.utc_offset_min, day=local.date(),
        local_start=local, sport=sport, indoor=activity.indoor, name=edit.name if edit is not None else "",
        distance_m=efforts.distance_m if efforts is not None else None,
        moving_s=efforts.moving_s if efforts is not None else None,
        climb_m=efforts.climb_m if efforts is not None else None,
        load_points=load.picked_points if load is not None else None,
        pending=efforts is None or load is None)


def page(athlete: Athlete | int, offset: int = 0, limit: int = PAGE_DEFAULT) -> WorkoutPage:
    """The workouts from ``offset`` on (0: the newest), at most ``limit`` (1 to ``PAGE_MAX``), newest
    first."""
    athlete_id = _athlete_id(athlete)
    if type(offset) is not int or offset < 0:
        raise ValueError("an offset is a whole number from 0")
    if type(limit) is not int or not 1 <= limit <= PAGE_MAX:
        raise ValueError(f"a limit is a whole number from 1 to {PAGE_MAX}")
    home = days.home_zone_of(athlete_id)
    # One more than asked: whether a next page exists, without counting every workout.
    found = list(_rows(athlete_id).order_by("-start_time", "-id")[offset:offset + limit + 1])
    items = tuple(_workout(activity, home) for activity in found[:limit])
    return WorkoutPage(items, offset, limit, offset + limit if len(found) > limit else None)


def month(athlete: Athlete | int, year: int, month: int) -> WorkoutMonth:
    """The workouts whose local day is in ``year``-``month``, by day and start."""
    athlete_id = _athlete_id(athlete)
    if (type(year) is not int or not YEARS[0] <= year <= YEARS[1] or type(month) is not int
            or not 1 <= month <= 12):
        raise ValueError(f"a month is a year from {YEARS[0]} to {YEARS[1]} and a month from 1 to 12")
    first = date(year, month, 1)
    after = (first + timedelta(days=32)).replace(day=1)
    home = days.home_zone_of(athlete_id)
    rows = _rows(athlete_id).filter(start_time__gte=datetime.combine(first, time.min, tzinfo=UTC) - MARGIN,
                                    start_time__lt=datetime.combine(after, time.min, tzinfo=UTC) + MARGIN)
    found = [_workout(activity, home) for activity in rows.order_by("start_time", "id")]
    items = sorted((w for w in found if first <= w.day < after), key=lambda w: (w.day, w.start, w.id))
    return WorkoutMonth(year, month, tuple(items))


def detail(athlete: Athlete | int, activity_id: int) -> WorkoutDetail | None:
    """One workout of the athlete; None when the athlete has no such workout (another athlete's id too)."""
    athlete_id = _athlete_id(athlete)
    if type(activity_id) is not int:
        raise TypeError("the id of an activity")
    activity = _rows(athlete_id).filter(pk=activity_id).first()
    if activity is None:
        return None
    workout = _workout(activity, days.home_zone_of(athlete_id))
    edit = _related(activity, "edit", ActivityEdit)
    load = _related(activity, "load", ActivityLoad)
    recorded = AsRecorded(
        elapsed_s=activity.elapsed_s, timer_s=activity.timer_s, distance_m=activity.distance_m,
        distance_source=activity.distance_source, ascent_m=activity.ascent_m, descent_m=activity.descent_m,
        avg_speed_mps=activity.avg_speed_mps, avg_heart_rate=activity.avg_heart_rate,
        max_heart_rate=activity.max_heart_rate, avg_power=activity.avg_power, max_power=activity.max_power,
        avg_cadence=activity.avg_cadence)
    return WorkoutDetail(
        workout=workout, file_sport=activity.sport, file_sub_sport=activity.sub_sport,
        has_gps=activity.has_gps,
        sport_override=edit.sport_override if edit is not None else "",
        rpe=edit.rpe if edit is not None else None,
        load_method=load.picked_method if load is not None else None,
        load_confidence=load.picked_confidence if load is not None else None, as_recorded=recorded)


def overview(athlete: Athlete | int) -> Overview:
    """What a page needs before it asks for anything: whether there are workouts, and the range of their days
    (the default range of a chart, the empty state of a list)."""
    athlete_id = _athlete_id(athlete)
    activities = Activity.objects.of(athlete_id)
    found = activities.aggregate(count=Count("id"), first=Min("start_time"), last=Max("start_time"))
    files = RawFile.objects.of(athlete_id).aggregate(
        waiting=Count("id", filter=Q(status=RawFileStatus.WAITING.value)),
        failed=Count("id", filter=Q(status=RawFileStatus.FAILED.value)))
    first_day = last_day = None
    if found["count"]:
        # The first and the last local day are among the workouts near the first and the last start: a day is
        # at most 14 hours from the UTC start.
        near = (activities.filter(Q(start_time__lte=found["first"] + MARGIN)
                                  | Q(start_time__gte=found["last"] - MARGIN))
                .only("athlete", "start_time", "utc_offset_min"))
        found_days = days.days_of(athlete_id, near).values()
        first_day, last_day = min(found_days), max(found_days)
    return Overview(found["count"], first_day, last_day, files["waiting"], files["failed"])
