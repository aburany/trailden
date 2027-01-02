"""One workout's page (step 7b): ``GET workouts/{workout_id}`` (the workout, its edit, his word on its
records, what its file said, its records at the time, whether its rows are out of date), ``GET
workouts/{workout_id}/route`` (the line for its map), ``GET workouts/{workout_id}/chart`` (its thinned
streams, for its charts), ``PUT workouts/{workout_id}/edit`` (the edit form: name, sport, RPE, through
``processing.save_edit``), ``PUT workouts/{workout_id}/records-choice`` (the switch, swim records fix
part 2) and ``PUT workouts/{workout_id}/not-training`` (the switch "Not training").

**The edit is a PUT of the whole edit**, on a path of its own: ``save_edit`` stores all three values at once,
as a form sends them, so the call replaces the edit (and asking twice changes nothing more). It answers the
workout's page as ``GET`` does: when the sport or the RPE changed, the rows are worked out again in the same
request (the new sport, the new load), and the records and the fitness rows wait for the worker (the
freshness answer says "pending"); a new name alone is written and nothing else (``processing.save_edit``).
It waits a few seconds at most for the athlete's lock (a recompute may hold it for minutes): ``409 busy``.

**The switch** (``PUT .../records-choice``, ``processing.set_records_choice``): his word on the workout's
records, alone: ``none``, ``fine`` ("It's fine") or ``left_out`` ("Leave out of records"). The records page's
list and the workout page both set it. It answers a small answer (the word stored, and whether the records job
waits), never the page: the page reads the streams for its averages, and the switch never reads them. The same
wait for the lock (``409 busy``); another athlete's workout is a 404.

**"Not training"** (``PUT .../not-training``, ``processing.set_not_training``) works the same way: yes or no,
alone, a small answer, the same wait for the lock. Any workout can have it, one without a file too.

A workout without a file (entered by hand, importer part 2) answers the same: its numbers are its list's, its
route is ``none`` and its chart is ``null`` with no problem (it has no streams: never an error), and the edit
form works (his own RPE counts for its load over the list's).

Through the readers only (``activities_read.detail``, ``records_read.activity_entries``, ``display_read``).
Another athlete's workout is a 404, the same as no such workout. The id is the one value in the path: a
number, never a date, a name or a place (a path is logged). **The route answer holds positions**: it is the
one door they leave the server through, to the page; nothing here logs one.
"""

from __future__ import annotations

import logging
import math
from typing import Annotated

from django.http import HttpRequest
from ninja import Field, Path, Router

from trailden_engine.display import CHART_CHANNELS, KIND_CUT
from trailden_engine.display.chart import DEFAULT_MAX_POINTS
from trailden_engine.display.chart import ChartSeries as EngineSeries
from trailden_engine.errors import EngineError
from trailden_engine.load.curves import CHANNEL_POWER
from trailden_engine.records import (
    EFFORT_LONGEST_TIME,
    KIND_DISTANCE,
    KIND_DURATION,
    PERIOD_ALL,
    duration_channel,
    effort_kind,
)
from trailden_engine.track import MAX_DURATION_S
from trailden_web import clock
from trailden_web.api.core import INTERNAL_ERROR, NOT_FOUND, ApiError, athlete
from trailden_web.api.schemas import (
    AsRecorded,
    ChartChannels,
    ChartData,
    ChartSeries,
    NotTrainingAnswer,
    NotTrainingIn,
    RecordBadge,
    RecordsChoice,
    RecordsChoiceAnswer,
    RecordsChoiceIn,
    RecordUnit,
    RouteBox,
    RouteSegment,
    RouteState,
    SegmentKind,
    Sport,
    WorkoutChart,
    WorkoutDetail,
    WorkoutEdit,
    WorkoutEditIn,
    WorkoutRoute,
    responses,
)
from trailden_web.api.workouts import workout_of
from trailden_web.core.models import Athlete
from trailden_web.training import (
    activities_read,
    display_read,
    explored_read,
    files,
    freshness_read,
    locks,
    processing,
    records_read,
)
from trailden_web.training.codes import RECORDS_AS_THEY_ARE, RECORDS_FINE, RECORDS_LEFT_OUT

LOGGER = logging.getLogger("trailden_web.api")

WINDOW_REFUSED = "window_refused"
EDIT_REFUSED = "edit_refused"
BUSY = "busy"  # the athlete's lock was not free within the edit's wait: ask again in a moment
NO_RECORDS = "no_records"  # a word on the records of a workout without a file: it has none
# The storage's codes that are the workout's own state (its streams gone or broken: a 409 with the code). Any
# other (no data folder, a failed write, a bad path) is the server's: logged by its code, a 500.
STREAMS_PROBLEMS = frozenset({"streams_missing", "streams_unreadable"})
# The largest id the database holds (a bigint): a larger one is refused before any query (a 422 on the path).
ID_MAX = 2**63 - 1
# The most buckets a chart may ask for: about two per pixel of a wide chart. Without a cap one call would send
# the whole 1 Hz stream (a 10-hour ride is 36,000 seconds a channel).
CHART_POINTS_MAX = 2000
# The longest grid a workout has: the engine reads at most 14 days (``trailden_engine.track``), plus the last
# second. A window ends at most here; the endpoint then holds it to the workout's own length.
GRID_MAX_S = int(MAX_DURATION_S) + 1
YEAR_PREFIX = "year:"

WorkoutId = Annotated[int, Path(ge=1, le=ID_MAX)]
# His word on a workout's records: the API's word and the stored one ("" is nothing said).
STORED_CHOICE: dict[RecordsChoice, str] = {RecordsChoice.NONE: RECORDS_AS_THEY_ARE,
                                           RecordsChoice.FINE: RECORDS_FINE,
                                           RecordsChoice.LEFT_OUT: RECORDS_LEFT_OUT}
CHOICE_OF: dict[str, RecordsChoice] = {stored: choice for choice, stored in STORED_CHOICE.items()}

router = Router(tags=["workout"])


def _found[T](value: T | None) -> T:
    if value is None:
        raise ApiError(404, NOT_FOUND)
    return value


def unit_of(effort: str) -> RecordUnit:
    """What an entry's ``value`` is measured in, from its effort code (the engine's)."""
    kind = effort_kind(effort)
    if kind == KIND_DISTANCE:
        return RecordUnit.SECONDS  # the time it took
    if kind == KIND_DURATION:
        return RecordUnit.WATTS if duration_channel(effort) == CHANNEL_POWER else RecordUnit.METRES_PER_SECOND
    return RecordUnit.SECONDS if effort == EFFORT_LONGEST_TIME else RecordUnit.METRES


def _badge(record: records_read.Record) -> RecordBadge:
    entry = record.entry
    year = None if entry.period == PERIOD_ALL else int(entry.period.removeprefix(YEAR_PREFIX))
    return RecordBadge(effort=entry.effort, year=year, rank_at_time=entry.rank_at_time,
                       rank_now=entry.rank_now, value=entry.value, unit=unit_of(entry.effort),
                       race_clock_s=entry.race_s)


@router.get("/workouts/{int:workout_id}", operation_id="workout", response=responses(WorkoutDetail, 404, 422))
def workout(request: HttpRequest, workout_id: WorkoutId) -> WorkoutDetail:
    return _page(athlete(request), workout_id)


@router.put("/workouts/{int:workout_id}/edit", operation_id="set_workout_edit",
            response=responses(WorkoutDetail, 404, 409, 422))
def set_workout_edit(request: HttpRequest, workout_id: WorkoutId, body: WorkoutEditIn) -> WorkoutDetail:
    """Stores the athlete's name, sport and RPE for the workout (its rows worked out again when the sport or
    the RPE changed); answers its page. Nothing stored on any refusal: a sport the engine can't work the load
    out for, ``422 edit_refused``; the athlete's lock not free within a few seconds, ``409 busy``; its streams
    gone or broken (``streams_missing``, ``streams_unreadable``), or its file's row gone (``no_source``), a
    ``409`` with that code. Any other storage failure is the server's: a 500, logged with its code."""
    who = athlete(request)
    sport = "" if body.sport_override is None else body.sport_override.value
    try:
        found = processing.edit_workout(who.pk, workout_id, name=body.name, sport_override=sport,
                                        rpe=body.rpe)
    except EngineError:
        raise ApiError(422, EDIT_REFUSED, loc=("body", "sport_override")) from None
    except locks.AthleteBusy:
        raise ApiError(409, BUSY) from None
    except processing.ProcessingRefused as exc:
        raise ApiError(409, exc.code) from None
    except files.StorageError as exc:
        if exc.code in STREAMS_PROBLEMS:
            raise ApiError(409, exc.code) from None
        # A fixed code, never a path or the OS's text (StorageError holds neither).
        LOGGER.error("api: set_workout_edit failed (storage: %s)", exc.code)
        raise ApiError(500, INTERNAL_ERROR) from None
    if not found:
        raise ApiError(404, NOT_FOUND)
    return _page(who, workout_id)


@router.put("/workouts/{int:workout_id}/records-choice", operation_id="set_workout_records_choice",
            response=responses(RecordsChoiceAnswer, 404, 409, 422))
def set_workout_records_choice(request: HttpRequest, workout_id: WorkoutId,
                               body: RecordsChoiceIn) -> RecordsChoiceAnswer:
    """Stores his word on the workout's records: ``none``, ``fine`` or ``left_out`` ("left out" in or out
    marks the records for their job; "fine" changes no record). Nothing stored on a refusal: the athlete's
    lock not free within a few seconds, ``409 busy``; a workout without a file ("fine" or "left out": it has
    no records), ``409 no_records``; no such workout of his, ``404``."""
    who = athlete(request)
    try:
        done = processing.set_records_choice(who.pk, workout_id, STORED_CHOICE[body.choice])
    except locks.AthleteBusy:
        raise ApiError(409, BUSY) from None
    if done is None:
        raise ApiError(404, NOT_FOUND)
    if done == processing.CHOICE_NO_RECORDS:
        raise ApiError(409, NO_RECORDS)
    return RecordsChoiceAnswer(workout_id=workout_id, records_choice=body.choice,
                               records_pending=records_read.freshness(who).pending)


@router.put("/workouts/{int:workout_id}/not-training", operation_id="set_workout_not_training",
            response=responses(NotTrainingAnswer, 404, 409, 422))
def set_workout_not_training(request: HttpRequest, workout_id: WorkoutId,
                             body: NotTrainingIn) -> NotTrainingAnswer:
    """Marks the workout as no training, or takes the mark away: it then counts for no load, fitness, record,
    streak or total, or for all of them again. A change marks the fitness rows and the records for their jobs.
    Nothing stored on a refusal: the athlete's lock not free within a few seconds, ``409 busy``; no such
    workout of his, ``404``."""
    who = athlete(request)
    try:
        done = processing.set_not_training(who.pk, workout_id, body.not_training)
    except locks.AthleteBusy:
        raise ApiError(409, BUSY) from None
    if done is None:
        raise ApiError(404, NOT_FOUND)
    return NotTrainingAnswer(workout_id=workout_id, not_training=body.not_training,
                             pending=freshness_read.freshness(who, now=clock.now()).pending)


def _page(who: Athlete, workout_id: int) -> WorkoutDetail:
    found = _found(activities_read.detail(who, workout_id))
    entries = records_read.activity_entries(who, workout_id)
    heart_rate = power = None
    if not found.workout.pending and found.workout.has_file:
        # The whole workout as one bucket: the mean of its cleaned streams on the training seconds. A chart
        # the engine refuses costs the page its averages, never the page itself.
        try:
            whole = display_read.chart(who, workout_id, max_points=1)
        except EngineError as exc:
            LOGGER.warning("api: workout page without its averages (%s)", exc.code.value)
            whole = None
        if whole is not None and whole.chart is not None:
            heart_rate = _first_mean(whole.chart.channels.get("heart_rate"))
            power = _first_mean(whole.chart.channels.get("power"))
    recorded = found.as_recorded
    return WorkoutDetail(
        workout=workout_of(found.workout),
        edit=WorkoutEdit(name=found.own_name,  # his own only: the source's name is never an edit
                         sport_override=Sport(found.sport_override) if found.sport_override else None,
                         rpe=found.rpe),
        source_name=found.source_name,
        records_choice=CHOICE_OF[found.records_choice],
        as_recorded=AsRecorded(
            sport=found.file_sport, sub_sport=found.file_sub_sport, has_gps=found.has_gps,
            elapsed_s=recorded.elapsed_s, timer_s=recorded.timer_s, distance_m=recorded.distance_m,
            distance_source=recorded.distance_source, ascent_m=recorded.ascent_m,
            descent_m=recorded.descent_m, avg_speed_mps=recorded.avg_speed_mps,
            avg_heart_rate=recorded.avg_heart_rate, max_heart_rate=recorded.max_heart_rate,
            avg_power=recorded.avg_power, max_power=recorded.max_power, avg_cadence=recorded.avg_cadence,
            perceived_exertion=recorded.perceived_exertion),
        avg_heart_rate=heart_rate, avg_power=power, load_method=found.load_method,
        load_confidence=found.load_confidence, outdated=found.outdated,
        records=[_badge(record) for record in entries.records],
        records_pending=entries.freshness.pending, records_outdated=entries.freshness.outdated,
        new_squares=explored_read.new_squares(who, workout_id) if found.has_gps else None)


def _first_mean(series: EngineSeries | None) -> float | None:
    """The one bucket's mean of a whole-workout chart (None: no value in it)."""
    if series is None or len(series.mean) == 0:
        return None
    value = float(series.mean[0])
    return value if math.isfinite(value) else None


@router.get("/workouts/{int:workout_id}/route", operation_id="workout_route",
            response=responses(WorkoutRoute, 404, 422))
def workout_route(request: HttpRequest, workout_id: WorkoutId) -> WorkoutRoute:
    found = _found(display_read.route(athlete(request), workout_id))
    line = found.route.detail if found.route is not None else None
    box = found.route.bbox if found.route is not None else None
    segments = [] if line is None else [
        RouteSegment(kind=SegmentKind.CUT if segment.kind == KIND_CUT else SegmentKind.ROUTE,
                     coordinates=segment.coordinates(), seconds=list(segment.seconds or ()))
        for segment in line.segments]
    return WorkoutRoute(
        state=RouteState(found.state), outdated=found.outdated,
        indoor=None if found.route is None else found.route.indoor,
        box=None if box is None else RouteBox(south=box[0], west=box[1], north=box[2], east=box[3]),
        segments=segments)


@router.get("/workouts/{int:workout_id}/chart", operation_id="workout_chart",
            response=responses(WorkoutChart, 404, 422))
def workout_chart(request: HttpRequest, workout_id: WorkoutId,
                  max_points: Annotated[int, Field(ge=1, le=CHART_POINTS_MAX)] = DEFAULT_MAX_POINTS,
                  first_s: Annotated[int, Field(ge=0, le=GRID_MAX_S - 1)] = 0,
                  last_s: Annotated[int, Field(ge=1, le=GRID_MAX_S)] | None = None) -> WorkoutChart:
    """The workout's streams thinned to at most ``max_points`` buckets (up to 2000) of the window from
    ``first_s`` up to, not including, ``last_s`` (the end when left out). A window must hold a second of the
    workout, else ``422 window_refused`` on the bound at fault: ``last_s`` not after ``first_s`` (checked
    here, before any query) or after the workout's end, ``first_s`` at or after it (the reader checks those
    two: only it reads the workout's length, from its streams)."""
    if last_s is not None and last_s <= first_s:
        raise ApiError(422, WINDOW_REFUSED, loc=("query", display_read.LAST_S))
    try:
        found = _found(display_read.chart(athlete(request), workout_id, max_points=max_points,
                                          first_s=first_s, last_s=last_s))
    except display_read.WindowRefused as exc:  # only the window: any other error is a 500
        raise ApiError(422, WINDOW_REFUSED, loc=("query", exc.field)) from None
    if found.chart is None:
        return WorkoutChart(chart=None, problem=found.problem or None)
    data = found.chart.to_dict()
    channels = ChartChannels(**{name: ChartSeries(**data["channels"][name]) for name in CHART_CHANNELS
                                if name in data["channels"]})
    return WorkoutChart(chart=ChartData(
        seconds=data["seconds"], first_s=data["first_s"], last_s=data["last_s"], bucket_s=data["bucket_s"],
        elapsed_s=data["elapsed_s"], distance_m=data["distance_m"], distance_total_m=data["distance_total_m"],
        channels=channels), problem=None)
