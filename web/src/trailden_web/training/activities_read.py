"""What the pages read of the workouts themselves (step 7 makes the pages): plain functions, no views.

- ``overview(athlete)``: how many workouts, the first and the last workout's day, files waiting or refused.
- ``page(athlete, offset=0, limit=50, year=None, sport=None, name="")``: one page of the list, newest first,
  of every year or of one (its local days), of every sport or one, and of the workouts with a name that holds
  the words; with how many workouts that list holds, and which years and sports there are.
- ``between(athlete, first, last)``: the workouts whose local day is from ``first`` to ``last`` (the
  calendar's six weeks: ``calendar_read``), at most ``RANGE_MAX_DAYS`` days.
- ``month(athlete, year, month)``: the workouts whose local day is in one calendar month (``between`` of its
  days).
- ``latest(athlete, count, home=...)``: the newest workouts, in the list's order, and nothing else (Home).
- ``latest_of_each_sport(athlete, home=...)``: the newest workout that counts of each sport (Home's cards).
- ``first_day(athlete, home=...)``: the local day of the first workout that counts, and nothing else (Home).
- ``last_day(athlete, home=...)``: the local day of the newest workout, whether it counts or not (Health).
- ``detail(athlete, activity_id)``: one workout, with what its file said as an extra, and whether its rows are
  out of date (step 7b: the version recompute's own rule).

Three things are decided here once, so no page decides them again (design review, M5a):

- **Which sport**: the family the derived rows were worked out for (an edit's sport override counts there):
  the best efforts' family, else the load's; a workout with neither yet takes the rule those rows will use
  (the override, else the file's family).
- **Which day and which local time**: only ``days.py`` says (``local_start_of``; its date is the day).
- **Which name**: Ákos' own (``ActivityEdit.name``) when he gave one, else the source's
  (``SourceRecord.name``, a Strava title): of the source records that name **any** of the workout's files
  (its primary or another: the merge, part 4a, gives a workout the files of both sources) or, for a workout
  without a file, the records of the entries that share it, the one with the smallest source id that has a
  name (Strava ids are whole numbers, compared as numbers: the first upload of a recording that was uploaded
  twice), **Strava's records first** (Ákos: the name comes from Strava when a workout is in both).
  Fixed, whatever the order of a CSV or of the imports.
- **Which numbers** (Ákos, 7 Dec): **the cleaned ones everywhere**: the best-efforts row's distance, moving
  time and climbing, the numbers the totals add up, and the average speed worked out from those two. A
  workout whose best efforts or load are not there yet is ``pending``, with **no numbers at all** (step 7a:
  also when one of the two rows is there; a page shows a workout whole or not at all): it never falls back to
  the file's summary. The summary is only on the detail, as ``as_recorded``.
- **A workout without a file** (``has_file`` False: entered by hand, importer part 2) is read the same way:
  its stage-A row holds its totals as the source's list gives them (``processing.derive_entered``), so its
  numbers, its sport and its day come out as any workout's. ``as_recorded`` is then what the source's list
  said (its elapsed and moving time, either may be missing; its distance; its climbing; its rating).

- **A workout he marked "Not training"** (``ActivityEdit.not_training``) is in every list, marked
  (``Workout.not_training``), with its distance and time and **no load**: it counts for nothing, so whoever
  adds workouts up leaves it out (``calendar_read.week_totals``, ``home_read``). ``first_day`` is of the first
  workout that counts; ``overview`` is of the whole list.

A list is read in one query (the activity with its edit, load and best efforts, joined), plus the home zone:
two queries for any size of month or range (one when the caller has the home zone already), and four for a
page (the years with their counts, the sports); one more for a sport (its count) or for a name (which
workouts have it: the names are compared here, not in the database, which can't leave accents out without an
extension). Nothing here writes, and nothing is logged.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import (
    Case,
    Count,
    Exists,
    F,
    IntegerField,
    Max,
    Min,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
    Window,
)
from django.db.models.functions import (
    Coalesce,
    ExtractDay,
    ExtractMonth,
    ExtractYear,
    Length,
    NullIf,
    RowNumber,
)

from trailden_engine.days import local_day
from trailden_engine.load.codes import FAMILIES
from trailden_web.core.models import Athlete
from trailden_web.training import days, names, processing, recompute
from trailden_web.training.codes import ConnectionKind, RawFileStatus
from trailden_web.training.models import (
    Activity,
    ActivityEdit,
    ActivityLoad,
    BestEffort,
    RawFile,
    SourceRecord,
    is_training,
)

PAGE_DEFAULT = 50
PAGE_MAX = 200
SEARCH_MAX = 100  # the longest text the names are searched for
# A workout's local day is at most 14 hours from its UTC start (``trailden_engine.days``): a month's rows are
# read with two days to spare at each end, then kept by their local day.
MARGIN = timedelta(days=2)
YEARS = (1900, 9998)  # the years a month or a list may be asked for (the margin must not leave the calendar)
# The longest range ``between`` reads: a quarter (the calendar asks for six weeks, 42 days). A list of any
# length is paged (``page``); a range is not, so it has a cap.
RANGE_MAX_DAYS = 92
# The days a range may start and end on: a month of ``YEARS`` and the weeks around it.
RANGE_BOUNDS = (date(YEARS[0] - 1, 12, 1), date(YEARS[1] + 1, 1, 31))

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
    avg_speed_mps: float | None  # cleaned distance over moving time; None: no distance (or 0), or pending
    load_points: float | None  # the stored load's points; None: pending, or no training
    pending: bool  # its best efforts or its load wait for the worker: no numbers until both are there
    has_file: bool = True  # False: entered by hand (no file: no map, no charts, no records)
    not_training: bool = False  # he marked it so: it is in no sum, and its load is not counted


@dataclass(frozen=True)
class WorkoutPage:
    items: tuple[Workout, ...]  # newest first
    offset: int
    limit: int
    next_offset: int | None  # the offset of the next page; None: this is the last one
    year: int | None  # the year asked for; None: every year
    total: int  # how many workouts the whole list holds (of that year, sport and name)
    years: tuple[int, ...]  # the years that have workouts (by local day), newest first, whatever was asked
    sport: str | None = None  # the sport asked for; None: every sport
    name: str = ""  # the words asked for; "": every workout
    sports: tuple[str, ...] = ()  # the sports there are workouts of, whatever was asked


@dataclass(frozen=True)
class WorkoutRange:
    first: date
    last: date
    items: tuple[Workout, ...]  # by local day, then start


@dataclass(frozen=True)
class WorkoutMonth:
    year: int
    month: int
    items: tuple[Workout, ...]  # by local day, then start


@dataclass(frozen=True)
class AsRecorded:
    """What the workout's file said about itself (the engine's summary of the raw track). Never a page's main
    number: it is not cleaned (a car drive is in it), so it doesn't add up to the totals. For a workout
    without a file: what the source's list said (the times may be missing; no heart rate, power or cadence),
    and its rating (``perceived_exertion``)."""

    elapsed_s: float | None  # None: only a workout without a file whose list gave none
    timer_s: float | None  # the timer's time; without a file, the list's moving time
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
    perceived_exertion: float | None = None  # the source's rating of a workout without a file (CR-10)


@dataclass(frozen=True)
class WorkoutDetail:
    workout: Workout
    file_sport: str | None  # the sport and sub sport as the file names them
    file_sub_sport: str | None
    has_gps: bool
    sport_override: str  # the athlete's override ("" none): ``workout.sport`` already follows it
    rpe: float | None
    own_name: str  # the athlete's own name for it ("" none): ``workout.name`` falls back to the source's
    source_name: str  # the title it came with ("" none), also while his own name hides it
    load_method: str | None  # which method gave the points; None: no load row, or no training
    load_confidence: str | None
    as_recorded: AsRecorded
    # Its rows are there but out of date (step 7b): read by another engine, a row of another engine version or
    # settings, or worked out for another sport than its own now (``recompute.outdated_rows``, the version
    # recompute's rule): the next recompute works them out again. A missing row is ``workout.pending`` (the 7a
    # meaning), not this. Worked out for another sport: ``workout`` names its own sport now, with no numbers.
    outdated: bool = False
    # His word on its records (``ActivityEdit.records_choice``, swim records fix part 2): "" nothing said.
    records_choice: str = ""


@dataclass(frozen=True)
class Overview:
    workouts: int
    first_day: date | None  # the local day of the first workout; None: none yet
    last_day: date | None
    files_waiting: int  # stored, not processed yet
    files_failed: int  # refused by the engine, or failed for a reason no one expected


def source_name(athlete_id: int) -> Subquery:
    """The source's name a workout shows when Ákos gave it none (the module's text), as a column of the
    activity's own query."""
    names = _given_names(athlete_id).filter(Q(raw_file__source__activity=OuterRef("pk"))
                                            | Q(activity=OuterRef("pk")))
    return Subquery(names.values("name")[:1])


def _given_names(athlete_id: int) -> QuerySet[SourceRecord]:
    """The source records with a name, the one a workout shows first."""
    return (SourceRecord.objects.of(athlete_id).exclude(name="")
            .order_by(Case(When(connection__kind=ConnectionKind.STRAVA_ARCHIVE.value, then=Value(0)),
                           default=Value(1), output_field=IntegerField()),
                      Length("source_id"), "source_id", "id"))


def _source_names(athlete_id: int) -> dict[int, str]:
    """``source_name`` of every workout that has one, in one read of the records: a search looks at them all,
    and the column's subquery reads the records once for each workout (170 ms with five years of them)."""
    found: dict[int, str] = {}
    for own, by_file, name in _given_names(athlete_id).values_list(
            "activity_id", "raw_file__source__activity_id", "name"):
        for activity_id in (own, by_file):
            if activity_id is not None:
                found.setdefault(activity_id, name)
    return found


def _rows(athlete_id: int) -> QuerySet[Activity]:
    """The activity with what a list shows of its edit, load and best efforts, and the source's name: one
    query (joins and a subquery), not one per workout. The engine's jsonb results are not read."""
    return (Activity.objects.of(athlete_id).select_related("edit", "load", "best_efforts")
            .defer("load__data", "best_efforts__data").annotate(source_name=source_name(athlete_id)))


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
    own_name = edit.name if edit is not None else ""
    name = own_name or getattr(activity, "source_name", None) or ""
    not_training = edit is not None and edit.not_training
    if efforts is None or load is None:
        # Pending: no numbers at all, also when one of the two rows is there (a half-made workout would show a
        # distance with no load, or points with no distance, and a week would add up what it can't show).
        return Workout(
            id=activity.pk, start=activity.start_time, utc_offset_min=activity.utc_offset_min,
            day=local.date(), local_start=local, sport=sport, indoor=activity.indoor, name=name,
            distance_m=None, moving_s=None, climb_m=None, avg_speed_mps=None, load_points=None, pending=True,
            has_file=activity.has_file, not_training=not_training)
    # No distance (indoors, the cleaned distance is 0 or none): no speed either, never a speed of 0.
    speed = (efforts.distance_m / efforts.moving_s
             if efforts.distance_m is not None and efforts.distance_m > 0 and efforts.moving_s > 0 else None)
    return Workout(
        id=activity.pk, start=activity.start_time, utc_offset_min=activity.utc_offset_min, day=local.date(),
        local_start=local, sport=sport, indoor=activity.indoor, name=name, distance_m=efforts.distance_m,
        moving_s=efforts.moving_s, climb_m=efforts.climb_m, avg_speed_mps=speed,
        load_points=None if not_training else load.picked_points, pending=False, has_file=activity.has_file,
        not_training=not_training)


@dataclass(frozen=True)
class _Years:
    """How many workouts each year holds, by local day, and which of the ones near a New Year are whose."""

    counts: dict[int, int]
    near: dict[int, list[int]]  # by year: the ids of its workouts that start near a New Year (in UTC)


def _years(athlete_id: int, home: tzinfo) -> _Years:
    """The years of the athlete's workouts. A local day is at most 14 hours from its UTC start, so a workout
    that starts (UTC) from 3 January to 29 December is of that year, and the database counts those. Only the
    ones of the four days around a New Year are read one by one, and ``days.py`` says their year: nothing
    here decides a day. One query, a row for each year and for each workout near a New Year."""
    near = Q(utc_month=12, utc_day__gte=30) | Q(utc_month=1, utc_day__lte=2)
    rows = (Activity.objects.of(athlete_id)
            .annotate(utc_year=ExtractYear("start_time", tzinfo=UTC),
                      utc_month=ExtractMonth("start_time", tzinfo=UTC),
                      utc_day=ExtractDay("start_time", tzinfo=UTC))
            .annotate(near_id=Case(When(near, then=F("pk"))),
                      near_start=Case(When(near, then=F("start_time"))),
                      near_offset=Case(When(near, then=F("utc_offset_min"))))
            .order_by().values_list("utc_year", "near_id", "near_start", "near_offset")
            .annotate(found=Count("pk")))
    counts: dict[int, int] = {}
    ids: dict[int, list[int]] = {}
    for utc_year, near_id, start, offset, found in rows:
        year = utc_year
        if near_id is not None:
            year = local_day(start, offset, home).year
            ids.setdefault(year, []).append(near_id)
        counts[year] = counts.get(year, 0) + found
    return _Years(counts, ids)


def _of_year(year: int, years: _Years) -> Q:
    """The workouts of ``year``: the ones that start from 3 January to 29 December (UTC), and its own of the
    ones near a New Year (at most four days' workouts at each end)."""
    return (Q(start_time__gte=datetime(year, 1, 3, tzinfo=UTC),
              start_time__lt=datetime(year, 12, 30, tzinfo=UTC))
            | Q(pk__in=years.near.get(year, [])))


def _shown_sport() -> Coalesce:
    """The sport a workout shows, as ``_workout`` decides it (the module's text)."""
    return Coalesce("best_efforts__family", "load__family", NullIf("edit__sport_override", Value("")),
                    "family")


def page(athlete: Athlete | int, offset: int = 0, limit: int = PAGE_DEFAULT, year: int | None = None,
         sport: str | None = None, name: str = "") -> WorkoutPage:
    """The workouts from ``offset`` on (0: the newest), at most ``limit`` (1 to ``PAGE_MAX``), newest first:
    every year's, or the ones whose local day is in ``year`` (one of ``YEARS``); of one ``sport`` (a family);
    with a name (his own or the source's, also while his own hides it) that holds every word of ``name``
    (``names.holds_words``)."""
    athlete_id = _athlete_id(athlete)
    if type(offset) is not int or offset < 0:
        raise ValueError("an offset is a whole number from 0")
    if type(limit) is not int or not 1 <= limit <= PAGE_MAX:
        raise ValueError(f"a limit is a whole number from 1 to {PAGE_MAX}")
    if year is not None and (type(year) is not int or not YEARS[0] <= year <= YEARS[1]):
        raise ValueError(f"a year is one from {YEARS[0]} to {YEARS[1]}")
    if sport is not None and sport not in FAMILIES:
        raise ValueError("a sport is one of the engine's families")
    if len(name) > SEARCH_MAX:
        raise ValueError(f"a name is searched for with at most {SEARCH_MAX} characters")
    home = days.home_zone_of(athlete_id)
    years = _years(athlete_id, home)
    sports = set(Activity.objects.of(athlete_id).order_by().values_list(_shown_sport(), flat=True).distinct())
    which = Q() if year is None else _of_year(year, years)
    total = sum(years.counts.values()) if year is None else years.counts.get(year, 0)
    asked = Activity.objects.of(athlete_id).annotate(shown_sport=_shown_sport()).filter(which)
    if sport is not None:
        asked = asked.filter(shown_sport=sport)
    wanted = names.folded(name).split()
    if wanted:
        given = _source_names(athlete_id)
        named = [pk for pk, own in asked.values_list("pk", "edit__name")
                 if names.holds_words(wanted, own, given.get(pk))]
        which, total = Q(pk__in=named), len(named)
    elif sport is not None:
        which, total = Q(pk__in=asked.values("pk")), asked.count()
    # One more than asked: whether a next page exists, without counting every workout.
    found = list(_rows(athlete_id).filter(which).order_by("-start_time", "-id")[offset:offset + limit + 1])
    items = tuple(_workout(activity, home) for activity in found[:limit])
    return WorkoutPage(items, offset, limit, offset + limit if len(found) > limit else None, year, total,
                       tuple(sorted(years.counts, reverse=True)), sport, name.strip(),
                       tuple(family for family in FAMILIES if family in sports))


def between(athlete: Athlete | int, first: date, last: date, *, home: tzinfo | None = None) -> WorkoutRange:
    """The workouts whose local day is from ``first`` to ``last`` (both included), by day and start. The range
    is at most ``RANGE_MAX_DAYS`` days, within ``RANGE_BOUNDS``. ``home``: the athlete's home zone
    (``days.home_zone_of``), when the caller has it already (one query less); else it is looked up."""
    athlete_id = _athlete_id(athlete)
    if type(first) is not date or type(last) is not date:
        raise TypeError("a range is two dates")
    if not RANGE_BOUNDS[0] <= first <= last <= RANGE_BOUNDS[1] or (last - first).days >= RANGE_MAX_DAYS:
        raise ValueError(f"a range is a first day on or before the last, at most {RANGE_MAX_DAYS} days, from "
                         f"{RANGE_BOUNDS[0]} to {RANGE_BOUNDS[1]}")
    if home is None:
        home = days.home_zone_of(athlete_id)
    after = first + timedelta(days=(last - first).days + 1)
    rows = _rows(athlete_id).filter(start_time__gte=datetime.combine(first, time.min, tzinfo=UTC) - MARGIN,
                                    start_time__lt=datetime.combine(after, time.min, tzinfo=UTC) + MARGIN)
    found = [_workout(activity, home) for activity in rows.order_by("start_time", "id")]
    items = sorted((w for w in found if first <= w.day <= last), key=lambda w: (w.day, w.start, w.id))
    return WorkoutRange(first, last, tuple(items))


def month(athlete: Athlete | int, year: int, month: int) -> WorkoutMonth:
    """The workouts whose local day is in ``year``-``month``, by day and start (``between`` of its days)."""
    if (type(year) is not int or not YEARS[0] <= year <= YEARS[1] or type(month) is not int
            or not 1 <= month <= 12):
        raise ValueError(f"a month is a year from {YEARS[0]} to {YEARS[1]} and a month from 1 to 12")
    first = date(year, month, 1)
    after = (first + timedelta(days=32)).replace(day=1)
    return WorkoutMonth(year, month, between(athlete, first, after - timedelta(days=1)).items)


def detail(athlete: Athlete | int, activity_id: int) -> WorkoutDetail | None:
    """One workout of the athlete; None when the athlete has no such workout (another athlete's id too)."""
    athlete_id = _athlete_id(athlete)
    if type(activity_id) is not int:
        raise TypeError("the id of an activity")
    # The version recompute's rule, as one more column of the same query (``recompute.outdated_rows``).
    stale = Exists(Activity.objects.of(athlete_id).filter(recompute.outdated_rows(), pk=OuterRef("pk")))
    activity = _rows(athlete_id).filter(pk=activity_id).annotate(stale=stale).first()
    if activity is None:
        return None
    workout = _workout(activity, days.home_zone_of(athlete_id))
    edit = _related(activity, "edit", ActivityEdit)
    load = _related(activity, "load", ActivityLoad)
    efforts = _related(activity, "best_efforts", BestEffort)
    own = edit.sport_override if edit is not None and edit.sport_override else activity.family
    worked_out_for = efforts.family if efforts is not None else load.family if load is not None else own
    if worked_out_for != own:
        # Its rows were worked out for the sport it had before (an override changed since): its own sport now,
        # and no numbers until they are worked out again (step 7b; a list shows the rows' sport until then).
        workout = replace(workout, sport=own, distance_m=None, moving_s=None, climb_m=None,
                          avg_speed_mps=None, load_points=None, pending=True)
    shown_load = None if workout.not_training else load
    # A simple workout two sources' entries share shows one rating: the one its load counts (Strava's).
    rating = None if activity.has_file else processing.entered_rating(activity)
    recorded = AsRecorded(
        elapsed_s=activity.elapsed_s, timer_s=activity.timer_s, distance_m=activity.distance_m,
        distance_source=activity.distance_source, ascent_m=activity.ascent_m, descent_m=activity.descent_m,
        avg_speed_mps=activity.avg_speed_mps, avg_heart_rate=activity.avg_heart_rate,
        max_heart_rate=activity.max_heart_rate, avg_power=activity.avg_power, max_power=activity.max_power,
        avg_cadence=activity.avg_cadence, perceived_exertion=rating)
    return WorkoutDetail(
        workout=workout, file_sport=activity.sport, file_sub_sport=activity.sub_sport,
        has_gps=activity.has_gps,
        sport_override=edit.sport_override if edit is not None else "",
        rpe=edit.rpe if edit is not None else None, own_name=edit.name if edit is not None else "",
        source_name=getattr(activity, "source_name", None) or "",
        load_method=shown_load.picked_method if shown_load is not None else None,
        load_confidence=shown_load.picked_confidence if shown_load is not None else None,
        as_recorded=recorded,
        outdated=bool(getattr(activity, "stale", False)) or worked_out_for != own,
        records_choice=edit.records_choice if edit is not None else "")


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


def latest(athlete: Athlete | int, count: int, *, home: tzinfo) -> tuple[Workout, ...]:
    """The newest ``count`` workouts (1 to ``PAGE_MAX``), in ``page``'s order, in one query: without its count
    of every year. ``home``: the athlete's home zone (``days.home_zone_of``)."""
    if type(count) is not int or not 1 <= count <= PAGE_MAX:
        raise ValueError(f"a count is a whole number from 1 to {PAGE_MAX}")
    rows = _rows(_athlete_id(athlete)).order_by("-start_time", "-id")[:count]
    return tuple(_workout(activity, home) for activity in rows)


def some(athlete: Athlete | int, ids: Sequence[int], *, home: tzinfo) -> dict[int, Workout]:
    """These workouts (at most ``PAGE_MAX``) by their id, in one query (none without ids). An id he doesn't
    have is not in the answer. ``home``: the athlete's home zone."""
    if len(ids) > PAGE_MAX:
        raise ValueError(f"at most {PAGE_MAX} workouts")
    if not ids:
        return {}
    rows = _rows(_athlete_id(athlete)).filter(pk__in=ids)
    return {activity.pk: _workout(activity, home) for activity in rows}


def latest_of_each_sport(athlete: Athlete | int, *, home: tzinfo) -> tuple[Workout, ...]:
    """The newest workout that counts of each sport he has one of (Home's cards), in one query."""
    athlete_id = _athlete_id(athlete)
    newest = (Activity.objects.of(athlete_id).filter(is_training())
              .annotate(place=Window(RowNumber(), partition_by=_shown_sport(),
                                     order_by=("-start_time", "-id")))
              .filter(place=1).order_by())
    return tuple(_workout(activity, home)
                 for activity in _rows(athlete_id).filter(pk__in=newest.values("pk")).order_by("id"))


def first_day(athlete: Athlete | int, *, home: tzinfo) -> date | None:
    """The local day of the first workout that counts (``is_training``), in one query; None: none yet."""
    activities = Activity.objects.of(_athlete_id(athlete)).filter(is_training())
    first = activities.order_by("start_time").values("start_time")[:1]
    near = (activities.annotate(first=Subquery(first)).filter(start_time__lte=F("first") + MARGIN)
            .values_list("start_time", "utc_offset_min"))
    return min((local_day(start, offset, home) for start, offset in near), default=None)


def last_day(athlete: Athlete | int, *, home: tzinfo) -> date | None:
    """The local day of the newest workout there is, training or not, in one query; None: none yet."""
    activities = Activity.objects.of(_athlete_id(athlete))
    last = activities.order_by("-start_time").values("start_time")[:1]
    near = (activities.annotate(last=Subquery(last)).filter(start_time__gte=F("last") - MARGIN)
            .values_list("start_time", "utc_offset_min"))
    return max((local_day(start, offset, home) for start, offset in near), default=None)
