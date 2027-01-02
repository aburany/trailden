"""The shapes the API answers and takes (the contract ``web/openapi.json`` is made from).

The rules for every shape are in ``web/README.md``, "The API": units in the names, UTC instants with the
server's ``day`` and ``local_start`` next to them, fixed codes instead of sentences.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any

from ninja import Field, Schema
from pydantic import AwareDatetime, BeforeValidator, ConfigDict, field_validator

from trailden_web.training.names import (
    HANGUL_FILLERS,
    NAME_INVISIBLE_CATEGORIES,
    NAME_REFUSED_RANGES,
    WORKOUT_NAME_MAX,
    WORKOUT_NAME_PATTERN,
    name_as_stored,
)
from trailden_web.training.zones import MAX_ZONE_NAME

__all__ = ["HANGUL_FILLERS", "NAME_INVISIBLE_CATEGORIES", "NAME_REFUSED_RANGES", "WORKOUT_NAME_MAX",
           "WORKOUT_NAME_PATTERN", "name_as_stored"]

# The one type of every float the API takes, in a body or a query: finite only. The JSON parser refuses the
# tokens NaN and Infinity, but ``1e999`` is a number to it, which Python reads as infinity, and a query (or a
# string in a body) can say "nan" or "inf": pydantic takes all of them as a float unless told not to. Stored,
# one such value would make every later read fail. A test reads every input schema for a bare ``float``.
Finite = Annotated[float, Field(allow_inf_nan=False)]


class ErrorItem(Schema):
    loc: list[str | int]  # where: "body", then the field's name (a list's index is a number)
    type: str  # which rule: a fixed code (pydantic's, or the endpoint's)


class Error(Schema):
    """Every answer other than 2xx."""

    code: str  # a fixed code: "not_found", "csrf_failed", "invalid_request", "zone_refused" ...
    detail: list[ErrorItem] | None = None  # only on a 422


class Counts(Schema):
    workouts: int  # activities stored
    files_waiting: int  # files stored and not processed yet
    files_failed: int  # files the engine refused (or that failed for another reason)


class Me(Schema):
    """Who is signed in, and what every page needs before it asks for anything else."""

    email: str
    home_zone: str  # an IANA name, such as "Europe/Budapest"
    today: date  # today in the home zone: the server says what today is, never the browser
    first_workout_day: date | None  # the local day of the first workout; None: no workouts yet
    last_workout_day: date | None
    last_line_day: date | None  # of the last workout with a line on the heatmap, which opens on its year
    counts: Counts
    release: str | None  # "vN.N.N", or None when the release file can't be read
    csrf_token: str  # send it as X-CSRFToken on every call that is not GET (the cookie is HttpOnly)


class HomeZoneIn(Schema):
    home_zone: str = Field(max_length=MAX_ZONE_NAME)


class HomeZone(Schema):
    home_zone: str
    today: date  # today in the new home zone


def responses(ok: Any, *errors: int) -> dict[int, Any]:
    """An operation's answers for the schema: ``ok`` on 200, ``Error`` on 403 (no CSRF token), 500 and
    ``errors``."""
    return {200: ok, **dict.fromkeys((403, *errors, 500), Error)}


# --- workouts (step 7a) ------------------------------------------------------------------------------------


class Sport(StrEnum):
    """The engine's sport families (``trailden_engine.load.codes.FAMILIES``, in its order; a test holds the
    two equal). An enum in the contract, so the front end's sport module must name every one (a type error
    otherwise)."""

    RIDE = "ride"
    RUN = "run"
    SWIM = "swim"
    WALK_HIKE = "walk_hike"
    SKI = "ski"
    ROW = "row"
    OTHER = "other"
    MULTISPORT = "multisport"
    STRENGTH = "strength"


class Workout(Schema):
    """One workout as a list or a calendar shows it. The numbers are the cleaned ones (the best-efforts row),
    never the file's own summary; a pending workout has none (``activities_read``)."""

    id: int
    start: datetime  # the start, UTC
    utc_offset_min: int | None  # the offset the watch recorded; None: the home zone decided the day
    day: date  # the local day it counts on: the server says, never the browser
    local_start: datetime  # the start on the athlete's clock, with its offset ("2026-03-06T23:15:00-05:00")
    sport: Sport  # the family its numbers were worked out for (an override counts)
    indoor: bool
    name: str  # the athlete's own name for it; "" none (a page shows a default by sport)
    distance_m: float | None  # None: no distance (indoors), or pending
    moving_s: int | None  # None: pending
    climb_m: float | None  # None: no altitude, or pending
    avg_speed_mps: float | None  # cleaned distance over moving time; None: no distance (or 0), or pending
    load_points: float | None  # None: pending, or no training (``not_training``): not counted
    pending: bool  # its rows wait for the worker: no numbers until they are there
    # False: a workout without a file, entered by hand (a row of Strava's list): its numbers are the list's,
    # and it has no map, no charts and no records.
    has_file: bool
    # True: he marked it "Not training" (a boat trip, a drive): in the lists and on the heatmap, and in no
    # load, fitness, record, streak or total.
    not_training: bool


class WorkoutPage(Schema):
    items: list[Workout]  # newest first
    offset: int
    limit: int
    next_offset: int | None  # the offset of the next page; None: this is the last
    year: int | None  # the year asked for; None: every year
    total: int  # how many workouts the whole list holds (of that year, sport and name)
    years: list[int]  # the years that have workouts, newest first, whatever was asked
    sport: Sport | None  # the sport asked for; None: every sport
    name: str  # the words asked for in the names; "": every workout
    sports: list[Sport]  # the sports there are workouts of, whatever was asked


MONTH_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"  # "2026-11"


class CalendarDay(Schema):
    day: date
    in_month: bool  # False: a day of the month before or after, shown to fill its week
    workouts: list[Workout]  # by start


class WeekTotals(Schema):
    """The sums of the workouts the week lists (``calendar_read``): a week adds up to what it shows, but for
    the ones marked "Not training", counted apart."""

    workouts: int  # every workout of the week that counts, pending ones included
    pending: int  # those without numbers yet: they add nothing below
    distance_m: float
    moving_s: int
    load_points: float
    not_training: int  # the workouts it lists that are marked "Not training": in none of the numbers above


class CalendarWeek(Schema):
    start: date  # its Monday (in the home zone's calendar)
    days: list[CalendarDay]  # Monday to Sunday
    totals: WeekTotals


class Calendar(Schema):
    """A month as six weeks, Monday first, built by the server: the browser does no day arithmetic."""

    month: str  # the month answered, "2026-11"
    today: date  # the athlete's today (the home zone)
    prev: str | None  # the month before, "2026-10"; None before the first month that may be asked for
    next: str | None
    weeks: list[CalendarWeek]  # six


# --- freshness (step 7a) -----------------------------------------------------------------------------------


class StalledReason(StrEnum):
    WORKER_SILENT = "worker_silent"  # the worker's heartbeat is older than 5 minutes, or never seen
    NO_JOB = "no_job"  # no job of this athlete waits or runs
    JOB_FAILED = "job_failed"  # with no_job: a job of this athlete failed (the status page lists them)


class Freshness(Schema):
    """Whether what the pages show is up to date (``training/freshness_read.py``). Not settled is per number,
    in the rows; the other three states are here. The route lines count too (step 7b): a missing or stale one
    is pending while a recompute waits or runs, outdated otherwise."""

    pending: bool  # files or a recompute wait for the worker (also when stalled)
    stalled: bool  # pending, and nothing is working on it: see why
    why: list[StalledReason]  # empty unless stalled
    outdated: bool  # rows of another engine version or other settings: the next update works them out
    changed: str  # says nothing by itself: another word than before means that something he sees has changed


# --- one workout's page (step 7b) --------------------------------------------------------------------------


class WorkoutEdit(Schema):
    """What the athlete typed in for the workout (``processing.save_edit``)."""

    name: str  # "" none
    sport_override: Sport | None  # None: the file's sport stands
    rpe: float | None  # the session's rating, CR-10


# The name rule (length, refused characters, the stored form) lives in ``training/names.py``: the edit form
# and the importers keep to the same one. Imported here under the same names, which the schemas use.
RPE_MAX = 10.0  # CR-10


class WorkoutEditIn(Schema):
    """The edit form, whole: all three every time (``processing.save_edit`` stores all three). The name is
    checked as sent (length, refused characters), then stored without white space at its ends (``""`` when
    nothing in it shows: ``name_as_stored``); a page shows it as text. The RPE is a JSON number only (strict:
    ``true`` or ``"7"`` is refused, not read as 1.0 or 7.0)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=WORKOUT_NAME_MAX, pattern=WORKOUT_NAME_PATTERN)  # "" none
    sport_override: Sport | None  # None: the file's sport stands
    # The session's rating, CR-10; None: none.
    rpe: Annotated[Finite, Field(gt=0, le=RPE_MAX, strict=True)] | None

    @field_validator("name", mode="after")
    @classmethod
    def _stored_form(cls, value: str) -> str:
        return name_as_stored(value)


class AsRecorded(Schema):
    """What the workout's file said about itself: not cleaned (a car drive is in it), never a page's main
    number. A page shows it apart, named as such. For a workout without a file (``has_file`` false): what the
    source's list said, as it read cleanly (either time may be missing), and its rating."""

    sport: str | None  # the sport and sub sport as the file names them (without a file: the list's type)
    sub_sport: str | None
    has_gps: bool
    elapsed_s: float | None  # None: a workout without a file whose list gave none
    timer_s: float | None  # the timer's time; without a file, the list's moving time (None: none)
    distance_m: float | None
    distance_source: str  # "device", "gps", "lengths" (a pool swim's counted lengths) or "none"
    ascent_m: float | None
    descent_m: float | None
    avg_speed_mps: float | None
    avg_heart_rate: float | None
    max_heart_rate: float | None
    avg_power: float | None
    max_power: float | None
    avg_cadence: float | None
    perceived_exertion: float | None  # the list's rating of a workout without a file (CR-10); None: none


class RecordUnit(StrEnum):
    SECONDS = "s"  # a distance's time, the longest moving time
    WATTS = "W"  # a duration's power
    METRES_PER_SECOND = "m/s"  # a duration's grade-adjusted or swim speed
    METRES = "m"  # the longest distance, the most climbing


class RecordBadge(Schema):
    """One of the workout's entries in a list of records, as it stood when the workout was done (step 5c)."""

    effort: str  # the engine's code: "distance:5k", "duration:power:1200", "longest:distance", "most:climb"
    year: int | None  # None: all-time; a year: that year's list
    rank_at_time: int  # 1: the best so far when it was done
    rank_now: int  # among everything today
    value: float  # as measured, in ``unit``
    unit: RecordUnit
    # A pool swim's distance entry only: ``value`` is its swim time (the rests at the wall left out), and this
    # is the race clock's time for the same distance, in seconds (the rests in). None: every other entry.
    race_clock_s: float | None


class RecordsChoice(StrEnum):
    """His word on a workout's records (swim records fix, part 2: ``ActivityEdit.records_choice``)."""

    NONE = "none"  # nothing said: its records count, and the check may list it
    FINE = "fine"  # "It's fine": he checked it, its records are real (they count; the check lists it no more)
    LEFT_OUT = "left_out"  # "Leave out": in no record ("longest" included); totals, streaks, load keep it


class RecordsChoiceIn(Schema):
    """The switch: the word, alone (the edit form's three values are left as they are)."""

    model_config = ConfigDict(extra="forbid")

    choice: RecordsChoice


class RecordsChoiceAnswer(Schema):
    """What the switch stored. Not the workout's page (that reads the streams for its averages; the switch
    never does): a page asks for what it shows again."""

    workout_id: int
    records_choice: RecordsChoice
    records_pending: bool  # the records job waits ("left out" came in or went out): the records may change


class NotTrainingIn(Schema):
    """The switch "Not training", alone (the edit form's values and his word on the records stay)."""

    model_config = ConfigDict(extra="forbid")

    not_training: Annotated[bool, Field(strict=True)]  # true or false only: never 1 or "yes"


class NotTrainingAnswer(Schema):
    """What the switch stored. Not the workout's page (as ``RecordsChoiceAnswer``)."""

    workout_id: int
    not_training: bool
    pending: bool  # the fitness rows and the records wait for the worker (``Freshness.pending``)


class WorkoutDetail(Schema):
    """One workout's page. The numbers are the cleaned ones (``workout``); a pending workout has none. The
    averages of heart rate and power are the chart reader's whole-workout mean of the cleaned streams, on the
    training seconds (no other formula); None without the stream, or while pending."""

    workout: Workout
    edit: WorkoutEdit
    source_name: str  # the title it came with ("" none): its name while ``edit.name`` is empty
    records_choice: RecordsChoice  # his word on its records (the switch, apart from the edit form)
    as_recorded: AsRecorded
    avg_heart_rate: float | None
    avg_power: float | None
    load_method: str | None  # which method gave the load points; None: no load row yet, or no training
    load_confidence: str | None
    # Its rows are out of date: another engine version or settings, or worked out for another sport than its
    # own now (then ``workout`` names its own sport, with no numbers). The next recompute works them out
    # again.
    outdated: bool
    records: list[RecordBadge]  # all-time first, then its year; by effort
    records_pending: bool  # the records job waits: the badges may change
    records_outdated: bool  # entries of another version: the next update works them out again
    # In how many squares of the map (``Explored``) he was for the first time with this workout. None: it has
    # none that count, or not known yet.
    new_squares: int | None


class RouteState(StrEnum):
    ROUTE = "route"  # worked out: a line to draw
    NONE = "none"  # worked out: nothing to draw (no positions)
    PENDING = "pending"  # not worked out yet, and a recompute waits or runs: ask again in a moment
    MISSING = "missing"  # not worked out, and nothing will make it before the next update: don't ask again


class SegmentKind(StrEnum):
    ROUTE = "route"  # training
    CUT = "cut"  # cut out of the training time (a car drive, a lift): drawn dimmed


class RouteBox(Schema):
    """Degrees. East can be past 180 (or west below -180) when the route crosses the date line."""

    south: float
    west: float
    north: float
    east: float


class RouteSegment(Schema):
    kind: SegmentKind
    coordinates: list[list[float]]  # [longitude, latitude] pairs in degrees: GeoJSON's order
    seconds: list[int]  # when each point was recorded: seconds after the workout's first second


class WorkoutRoute(Schema):
    """The workout's line for its map (the 3 m detail line): its segments in the order of time. Positions:
    where the athlete trains, so this answer is the one place they leave the server for a page."""

    state: RouteState
    outdated: bool  # made by another engine version or other settings: drawn as it is, made again later
    indoor: bool | None  # a virtual ride or a treadmill with positions; None without a row (pending, missing)
    box: RouteBox | None  # of the training segments; None without a line
    segments: list[RouteSegment]  # empty without a line


class ChartSeries(Schema):
    """One channel: the mean, the lowest and the highest value of each bucket; None: no value in it."""

    mean: list[float | None]
    low: list[float | None]
    high: list[float | None]


class ChartChannels(Schema):
    """The channels a chart can show; one the workout has no value of is None."""

    speed: ChartSeries | None = None  # m/s (a page shows pace as 1 / the mean speed)
    grade_adjusted_speed: ChartSeries | None = None  # m/s, runs only
    heart_rate: ChartSeries | None = None  # bpm
    power: ChartSeries | None = None  # W
    altitude: ChartSeries | None = None  # m
    cadence: ChartSeries | None = None  # per minute


class ChartData(Schema):
    """The engine's thinned streams (``chart_of``): equal buckets of whole seconds over the window."""

    seconds: int  # the length of the workout's 1 Hz grid
    first_s: int  # the window: the grid's seconds from first_s up to, not including, last_s
    last_s: int
    bucket_s: int  # the width of a bucket (the last can be shorter)
    elapsed_s: list[float]  # the middle of each bucket, in seconds after the first second
    distance_m: list[float | None] | None  # the cleaned distance by then; None: the workout has none
    distance_total_m: float | None  # the cleaned distance of the whole workout: where a distance axis ends
    channels: ChartChannels


class WorkoutChart(Schema):
    """None, with no problem: a workout without a file (it has no streams). None with a problem: its streams
    can't be read."""

    chart: ChartData | None  # None when the streams can't be read (see problem), or there are none
    problem: str | None  # a fixed code, such as "streams_missing"


# --- fitness, fatigue and form (step 7c) -------------------------------------------------------------------


class FitnessScope(StrEnum):
    """A fixed set: the classic number (``all``, every sport together) and each sport family (``Sport``, with
    ``sport:`` in front; a test holds the two equal)."""

    ALL = "all"
    RIDE = "sport:ride"
    RUN = "sport:run"
    SWIM = "sport:swim"
    WALK_HIKE = "sport:walk_hike"
    SKI = "sport:ski"
    ROW = "sport:row"
    OTHER = "sport:other"
    MULTISPORT = "sport:multisport"
    STRENGTH = "sport:strength"


class FormUnit(StrEnum):
    POINTS = "points"  # the classic number's form: fitness minus fatigue
    PERCENT = "percent"  # a sport's form: as a percentage of its fitness


class FormReason(StrEnum):
    NOT_ENOUGH_FITNESS = "not_enough_fitness"  # a sport's fitness is under the floor: no form that day


class UsualReason(StrEnum):
    """Why a day of a sport has no usual level (``training/fitness_read.py``, ``USUAL_REASONS``)."""

    NOT_SETTLED = "not_settled"  # the day's form is not settled: the history is still building up
    NOT_ENOUGH_FITNESS = "not_enough_fitness"  # the day's form has no value
    OUTDATED = "outdated"  # the rows are of other settings or another engine version: the next update
    NO_ROWS = "no_rows"  # a number it is made from isn't there
    REFUSED = "refused"  # the engine refused the numbers (logged by its code)


DAY_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$"  # "2026-11-05"


class SettledFrom(Schema):
    """The first day of the answer from which every number of the key is settled (the history behind it is
    long enough to trust it); None: not settled on the last day that has one. Before it: still building up."""

    fitness: date | None
    fatigue: date | None
    form: date | None


class FitnessChart(Schema):
    """One scope's fitness, fatigue and form for a range of local days, lean, one value a day
    (``fitness_read.chart``); with a sport's usual level of form. The lists are as long as ``days``."""

    scope: FitnessScope
    form_unit: FormUnit
    first: date  # the range asked for
    last: date
    today: date  # the athlete's: days after it have no numbers
    days: list[date]  # every day of the range with a number: from the first workout's day to today
    load: list[float | None]  # points
    fitness: list[float | None]  # points
    fatigue: list[float | None]  # points
    form: list[float | None]  # in form_unit; None: no form that day (form_reason says why)
    form_reason: list[FormReason | None]
    settled_from: SettledFrom
    # A sport's usual level of form (rule C, "slow": the form it would have if its fatigue were counted as
    # slowly as its fitness), in percent like its form; None: why in usual_reason. For "all": both None (its
    # usual level is always 0, the zero line).
    usual: list[float | None] | None
    usual_reason: list[UsualReason | None] | None
    scopes: list[FitnessScope]  # every scope the athlete has numbers of (a page's choices)
    form_floor: float  # points: under this fitness a sport's form has no value (``not_enough_fitness``)
    pending: bool  # something that will change these numbers waits for the worker
    outdated: bool  # rows of other settings or another engine version: the next update works them out again


class WorkoutShare(Schema):
    """One workout's part of a day's fitness or fatigue."""

    workout_id: int  # its page: /workouts/<id>
    day: date  # the local day it counts on
    days_ago: int  # 0: the day explained
    sport: Sport  # the family its load was worked out for (an override counts)
    load_points: float  # its load
    weight: float  # 1 for the sport itself and for "all"; the cross weight for another sport
    share: float  # what it adds to the number, in points


class Contributions(Schema):
    """A day's fitness or fatigue as a sum: value = carried + the listed shares + others_share. Worked out
    from the workouts' loads as they are now, with today's settings."""

    value: float
    carried: float  # what is left of the state the series started from (0: a whole history)
    workouts: list[WorkoutShare]  # largest first, at most ``limit``
    others: int  # the workouts not listed: smaller than the last one listed, or of a sport no longer named
    others_share: float  # what they add together
    # Whether value is the number shown (the stored row's, within about 1e-9): false while a new workout or an
    # edit waits for the worker (pending), or the rows come from other settings (outdated).
    adds_up: bool


class DayLoad(Schema):
    value: float  # the day's load, points
    workouts: int  # how many workouts it is from
    fitness_input: float | None  # a sport: what the day counts as for its fitness (others at their weight)
    fatigue_input: float | None  # a sport: ... and for its fatigue
    explain_en: str | None  # the engine's sentence (an extra: the numbers are the answer)


class DayAverage(Schema):
    """The day's fitness or fatigue: an average of the daily load, recent days counting more."""

    value: float
    settled: bool
    previous: float | None  # the day before's
    input: float | None  # what the day counts as (a sport: its own load plus the others at their weight)
    time_constant_days: float | None
    explain_en: str | None
    by: Contributions | None  # which workouts make it, and by how much


class DayForm(Schema):
    value: float | None  # in the answer's form_unit; None: reason says why
    settled: bool | None  # None: no form that day
    reason: FormReason | None
    made_from_day: date | None  # the day whose fitness and fatigue make it (the day before, by default)
    fitness: float | None  # that day's fitness and fatigue
    fatigue: float | None
    explain_en: str | None


class DayUsual(Schema):
    """A sport's usual level of form that day: 100 x (fitness - slow_fatigue) / fitness, the fitness being the
    one its form is made from; slow_fatigue is its fatigue input averaged as slowly as its fitness."""

    value: float | None
    reason: UsualReason | None
    fitness: float | None
    slow_fatigue: float | None


class FitnessDay(Schema):
    """One day of one scope, explained (``fitness_read.explain_day``): every number with what makes it."""

    day: date
    scope: FitnessScope
    form_unit: FormUnit
    today: date
    stored: bool | None  # False: a rest day after the last workout, worked out when read; None: no numbers
    load: DayLoad | None  # None: no numbers that day (before the first workout, or after today)
    fitness: DayAverage | None
    fatigue: DayAverage | None
    form: DayForm | None
    usual: DayUsual | None  # None for "all" (always 0) and without numbers
    form_floor: float  # points: under this fitness a sport's form has no value
    pending: bool
    outdated: bool


# --- records, streaks and totals (step 7c) -----------------------------------------------------------------


class RecordRow(Schema):
    """One entry of a list of records: a workout's place in it."""

    rank_now: int  # 1: the best of the list today
    rank_at_time: int  # its place when it was done
    value: float  # as measured, in ``unit``
    unit: RecordUnit
    race_clock_s: float | None  # a pool swim's distance entry only (``RecordBadge.race_clock_s``)
    day: date  # the workout's local day
    workout_id: int  # its page: /workouts/<id>
    new: bool  # announced as new, and found within the last 7 days


class EffortRecords(Schema):
    effort: str  # the engine's code: "distance:5k", "duration:power:1200", "longest:distance", "most:climb"
    entries: list[RecordRow]  # today's best three, best first


class SportRecords(Schema):
    sport: Sport
    efforts: list[EffortRecords]  # distances shortest first, then durations, then the whole-workout ones


class SportYears(Schema):
    sport: Sport
    years: list[int]  # the years it has records of, newest first


class Records(Schema):
    """Each sport's records, all-time or in one year (``records_read``)."""

    sport: Sport | None  # the sport asked for; None: every sport that has records
    year: int | None  # None: all-time
    sports: list[SportRecords]  # in the order of ``Sport``; only sports with an entry in the period
    index: list[SportYears]  # every sport with records, and of which years (a page's choices)
    pending: bool  # the records job (or files, or a load recompute) waits: these may change
    outdated: bool  # rows of another engine version or other settings: the next update works them out again


class CheckReason(StrEnum):
    """Why an all-time record looks wrong (``records_read.REASONS``, in that order)."""

    # A record made from the distance (a distance's time, a pace, the longest distance) of a pool swim whose
    # distance came from the watch, not its lengths.
    WATCH_DISTANCE = "watch_distance"
    # At least 10 % faster than the next best, like with like (a lengths swim against the watch's: on its race
    # clock), on a time or a speed or pace.
    FAR_AHEAD = "far_ahead"


class CheckedRecord(Schema):
    """One all-time place a checked workout holds in a list (the record, or 2nd or 3rd with a reason), and why
    it looks wrong (none: it doesn't)."""

    effort: str  # the engine's code
    place: int  # 1: the record; 2 or 3: the places the records page shows
    value: float  # as measured, in ``unit``
    unit: RecordUnit
    race_clock_s: float | None  # a pool swim's distance entry only (``RecordBadge.race_clock_s``)
    next_value: float | None  # the record's: the all-time 2nd of the same list, in ``unit``; None: none
    next_race_clock_s: float | None  # the next best's race clock (a pool swim's distance entry); None: none
    reasons: list[CheckReason]  # this record's own; empty: it looks right


class SuspectWorkout(Schema):
    """An all-time record holder that looks wrong (``records_read.records_check``)."""

    workout_id: int  # its page: /workouts/<id>
    sport: Sport  # the family of its records (his sport change counts)
    day: date
    reasons: list[CheckReason]  # its records' and places' reasons, together: at least one
    records: list[CheckedRecord]  # every record it holds, its 2nd and 3rd places with a reason; page order


class LeftOutWorkout(Schema):
    workout_id: int
    sport: Sport  # the family its records would be in
    day: date


class RecordsCheck(Schema):
    """The check of the records (swim records fix, part 2), worked out live: the holders to check and the
    workouts he left out. A holder he said "It's fine" or "Leave out" for is not checked."""

    sports: list[Sport]  # the sports checked: swimming for now
    suspects: list[SuspectWorkout]  # newest first
    left_out: list[LeftOutWorkout]  # newest first, any sport
    pending: bool  # the records job waits: a holder left out is off the list, and the next one comes then
    outdated: bool


class NewRecord(Schema):
    sport: Sport
    effort: str
    year: int | None  # None: all-time
    rank_at_time: int
    rank_now: int
    value: float
    unit: RecordUnit
    race_clock_s: float | None  # a pool swim's distance entry only (``RecordBadge.race_clock_s``)
    day: date
    workout_id: int
    found_at: datetime  # when it was found (UTC)


class NewRecords(Schema):
    since: datetime  # what "new" means: found at or after this (UTC; 7 days before now)
    records: list[NewRecord]  # newest found first, at most ``limit``
    pending: bool
    outdated: bool


class StreakDays(Schema):
    """Days (or weeks) in a row; an empty one has length 0 and no days. Of weeks: from the Monday of its first
    week to the Sunday of its last."""

    length: int
    first_day: date | None
    last_day: date | None


class Streaks(Schema):
    """The streaks for the athlete's today (a workout day: 10 minutes of moving time, all sports together)."""

    today: date
    days_current: StreakDays
    days_longest: StreakDays
    weeks_current: StreakDays
    weeks_longest: StreakDays
    today_counts: bool  # today is a workout day already
    this_week_counts: bool  # this week has a workout day already
    pending: bool
    outdated: bool


class MilestoneMeasure(StrEnum):
    """What a milestone counts, and so the unit of its numbers."""

    WORKOUTS = "workouts"  # a count
    DISTANCE = "distance"  # metres
    CLIMB = "climb"  # metres
    MOVING_TIME = "moving_time"  # seconds
    SQUARES = "squares"  # a count of the map's squares; only with all sports together, and never a ``next``


class MilestoneName(StrEnum):
    """The steps that have a name."""

    EVEREST = "everest"  # 8,849 m of climbing


class MilestoneStep(Schema):
    """A step reached: the workout that brought the sum to it, and that workout's local day."""

    goal: int
    name: MilestoneName | None
    day: date
    workout_id: int


class NextMilestone(Schema):
    goal: int
    name: MilestoneName | None
    missing: float  # how much more it takes (over 0)


class MilestoneLadder(Schema):
    """One measure's sum so far, the steps reached (lowest first) and the next one (null: none left, or none
    told)."""

    measure: MilestoneMeasure
    total: float
    steps: list[MilestoneStep]
    next: NextMilestone | None


class EddingtonNumber(Schema):
    """``number`` days with at least ``number`` units each, a unit being ``unit_m`` metres."""

    number: int
    unit_m: int  # 1000; swims: 100
    days_missing: int  # days of at least ``number + 1`` units still missing to the next number


class BestPeriod(Schema):
    first_day: date  # the 1st of the month, 1 January of the year
    value: float  # metres or seconds (``BestPeriods.measure``)


class BestPeriods(Schema):
    """A sport's best month and best year, and this month and this year (0 with nothing in them yet)."""

    measure: MilestoneMeasure  # distance, or moving_time for a sport without distances
    month: BestPeriod
    year: BestPeriod
    this_month: BestPeriod
    this_year: BestPeriod


class SportMilestones(Schema):
    sport: Sport | None  # null: all sports together
    ladders: list[MilestoneLadder]
    eddington: EddingtonNumber | None  # rides, runs, walks and hikes, swims
    best: BestPeriods | None  # null for all sports together, and for a sport with nothing to add up


class Milestones(Schema):
    """What the training adds up to: all sports together, then each sport that has a workout."""

    today: date  # the day this month and this year are of
    sports: list[SportMilestones]
    pending: bool
    outdated: bool


class TotalsPeriod(StrEnum):
    WEEK = "week"  # Monday to Sunday
    MONTH = "month"
    YEAR = "year"


class PeriodTotals(Schema):
    """The sums of one week, month or year: the cleaned numbers of its workouts (0 for one with none)."""

    first_day: date  # its Monday, its 1st, its 1 January
    workouts: int
    distance_m: float
    moving_s: int
    climb_m: float
    load_points: float
    without_points: int  # workouts with no load yet: they add no points


class Totals(Schema):
    """``count`` weeks, months or years up to the athlete's today, or up to ``skip`` periods before it, oldest
    first, every one listed."""

    period: TotalsPeriod
    scope: FitnessScope  # all sports, or one
    today: date
    totals: list[PeriodTotals]
    pending: bool
    outdated: bool


# --- the heatmap (step 7c) ---------------------------------------------------------------------------------


class HeatmapLine(Schema):
    """One outdoor workout on the heatmap: its training segments (never a cut one: a car drive or a lift)."""

    workout_id: int  # its page: /workouts/<id>
    sport: Sport  # the family its line was made for (an override counts)
    segments: list[list[list[float]]]  # each a list of [longitude, latitude] pairs, degrees: GeoJSON's order


# The years a heatmap answers, as the calendar's (api/workouts.py); api/heatmap.py's query takes the same.
HEATMAP_YEAR_MIN, HEATMAP_YEAR_MAX = 1900, 9998
Latitude = Annotated[Finite, Field(ge=-90.0, le=90.0, strict=True)]
# A map that wraps can say a longitude past 180 (the page moves its box's west within -180 to 180 first).
Longitude = Annotated[Finite, Field(ge=-360.0, le=360.0, strict=True)]


class HeatmapDetailIn(Schema):
    """A zoomed-in heatmap's view (heatmap round 2): its box in degrees, the year (None: every year) and the
    sport (None: every sport). In the body of a POST, never in a URL: a position never goes into an address.
    Numbers only (strict: ``true`` or ``"10"`` is refused); nothing else (an unknown field is refused)."""

    model_config = ConfigDict(extra="forbid")

    south: Latitude
    west: Longitude
    north: Latitude
    east: Longitude
    year: Annotated[int, Field(ge=HEATMAP_YEAR_MIN, le=HEATMAP_YEAR_MAX, strict=True)] | None = None
    sport: Sport | None = None


class HeatmapBox(Schema):
    """A box in degrees: south, west, north, east (east may be past 180, across the date line)."""

    south: float
    west: float
    north: float
    east: float


class HeatmapDetail(Schema):
    """The detailed (3 m) lines of the outdoor workouts that pass through a zoomed-in map's box, each clipped
    to ``box`` (``display_read.heatmap_detail``: the pieces that meet it, every point a stored one), oldest
    first. Positions: where the athlete trains, to the heatmap page only."""

    year: int | None  # None: every year
    sport: Sport | None  # None: every sport
    box: HeatmapBox  # what the lines are clipped to: the box asked, grown by a margin on every side
    lines: list[HeatmapLine]
    points: int  # the points of every line answered
    # A line was left out (the lines read or the points answered hit their cap): the newest are kept.
    capped: bool


class Heatmap(Schema):
    """The light (25 m) lines of one year's outdoor workouts, or of every year's (``display_read.heatmap``),
    oldest first. Positions: where the athlete trains; this answer and the detailed one (``HeatmapDetail``)
    are the doors they leave the server through, to the heatmap page."""

    year: int | None  # None: every year
    sport: Sport | None  # None: every sport
    lines: list[HeatmapLine]
    points: int  # the points of every line answered
    capped: bool  # the year (every year) held more points than one answer does: its oldest lines are left out
    pending: bool  # a workout's line isn't worked out yet, and a recompute waits or runs: ask again soon
    missing: bool  # a workout's line isn't worked out, and nothing will make it before the next update
    outdated: bool  # a line of another engine version or other settings: drawn as it is


class ExploredSquares(Schema):
    """Squares of the web map at zoom 14, as columns of equal length: the first value of each is the first
    square's. Positions, as the heatmap's lines."""

    column: list[int]
    row: list[int]
    workouts: list[int]  # how many passed, in all years
    in_year: list[int]  # and in the year asked for (the same number without one)
    first: list[int]  # the first visit ever: its place in ``Explored.visits``
    newest: list[int]  # the newest


class ExploredVisit(Schema):
    workout_id: int
    day: date  # its local day


class Explored(Schema):
    """The squares he was in in a year, or ever (``explored_read.explored``). With a sport everything is of
    that sport alone, also what is new."""

    year: int | None  # None: every year
    sport: Sport | None  # None: every sport
    squares: ExploredSquares
    visits: list[ExploredVisit]  # the workouts the squares name
    total: int  # how many squares, those left out of ``squares`` too
    new: int | None  # of them, those he was in in no year before; None: every year
    block: int  # the side of the largest block: 7 for 7 x 7 squares, all visited
    sports: list[Sport]  # the sports with a square in the year, whatever sport was asked for
    capped: bool  # more squares than one answer holds: those not visited for longest are left out
    pending: bool  # some workouts aren't in it yet: a job makes their squares or their line; ask again
    missing: bool  # some aren't in it: no line, and nothing makes it now, or one that can't be read


# --- thresholds --------------------------------------------------------------------------------------------


class ThresholdKey(StrEnum):
    """The values the load is worked out with (the engine's ``ALL_KEYS``, in its order; a test holds the two
    equal). In SI units: W, m/s, beats per minute."""

    RIDE_FTP = "ride.ftp"  # W
    RUN_CRITICAL_SPEED = "run.critical_speed"  # m/s, on the flat
    SWIM_CSS = "swim.css"  # m/s
    RESTING_HR = "athlete.resting_hr"  # beats per minute, as every heart rate
    RUN_THRESHOLD_HR = "run.threshold_hr"
    RUN_MAX_HR = "run.max_hr"
    RIDE_THRESHOLD_HR = "ride.threshold_hr"
    RIDE_MAX_HR = "ride.max_hr"
    SWIM_THRESHOLD_HR = "swim.threshold_hr"
    SWIM_MAX_HR = "swim.max_hr"
    OTHER_THRESHOLD_HR = "other.threshold_hr"
    OTHER_MAX_HR = "other.max_hr"


class ThresholdConfidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ThresholdSource(StrEnum):
    """Where a value in force came from (``thresholds_read.Source``)."""

    TYPED = "typed"
    ACCEPTED = "accepted"
    COPIED_FROM_RUN = "copied_from_run"  # a heart rate of swims or other sports: the run's
    COPIED_FROM_RIDE = "copied_from_ride"
    ASSUMED = "assumed"  # the resting heart rate until one is typed in or accepted


class ThresholdInForce(Schema):
    value: float
    source: ThresholdSource
    confidence: ThresholdConfidence
    since: date | None  # the day it counts from; None: all his past workouts (``assumed``: always)
    back_dated: bool  # accepted as a first value: it counts from his first workout on


class ThresholdStored(Schema):
    """One value he typed in or accepted."""

    id: int
    value: float
    since: date | None  # the day it counts from, until the next one's; None: all his past workouts
    accepted: bool  # False: typed in
    confidence: ThresholdConfidence
    back_dated: bool
    made_on: date | None  # accepted: the Monday it was suggested


class ThresholdValues(Schema):
    key: ThresholdKey
    low: float  # what may be typed in, both ends included
    high: float
    in_force: ThresholdInForce | None  # today's; None: the load is worked out without it
    entries: list[ThresholdStored]  # everything set for it, oldest first


class Thresholds(Schema):
    today: date  # in his home zone: the last day a value may be typed in from
    keys: list[ThresholdValues]  # every key, in the order of ``ThresholdKey``


def _day_text(value: object) -> object:
    """A day as the contract writes it. Pydantic would also read a number (0: 1970) and a midnight."""
    if value is not None and not (isinstance(value, str) and len(value) == len("2026-03-01")):
        raise ValueError("a day is YYYY-MM-DD")
    return value


class ThresholdValueIn(Schema):
    model_config = ConfigDict(extra="forbid")

    key: ThresholdKey
    value: Annotated[Finite, Field(gt=0, strict=True)]


class ThresholdValuesIn(Schema):
    """Values typed in, in one change: those that belong together (a threshold heart rate and its max) are
    checked together. ``since``: the day in his home zone they count from; null: all his past workouts."""

    model_config = ConfigDict(extra="forbid")

    since: Annotated[date | None, BeforeValidator(_day_text)]
    values: Annotated[list[ThresholdValueIn], Field(min_length=1, max_length=len(ThresholdKey))]


class ThresholdRemoveIn(Schema):
    """One value of a key's ``entries``, with the value he saw: another one there now is a 409."""

    model_config = ConfigDict(extra="forbid")

    id: Annotated[int, Field(ge=1, le=2**63 - 1, strict=True)]
    value: Annotated[Finite, Field(gt=0, strict=True)]


class RestingFiles(StrEnum):
    """How far the files are read for the resting heart rate the watch wrote. Only ``read`` gives a suggestion
    for that value: half of the files could name another."""

    READ = "read"
    READING = "reading"  # a recompute of this athlete waits or runs (after the update that brought this)
    UNREAD = "unread"  # some are left and nothing reads them now: the look of every hour goes on


class ThresholdOffers(StrEnum):
    """The two lists of suggestions (``thresholds.Offers``)."""

    OPEN = "open"  # suggested now
    STEPS = "steps"  # what his past would have suggested, week by week


class ThresholdOfferRef(Schema):
    """Which suggestion: its three values as the list gave them."""

    model_config = ConfigDict(extra="forbid")

    key: ThresholdKey
    made_at: AwareDatetime
    value: Annotated[Finite, Field(gt=0, strict=True)]


class ThresholdAcceptIn(Schema):
    """One suggestion, or a threshold heart rate with the max it needs."""

    model_config = ConfigDict(extra="forbid")

    offers: ThresholdOffers
    accept: Annotated[list[ThresholdOfferRef], Field(min_length=1, max_length=2)]


class ThresholdDismissIn(Schema):
    model_config = ConfigDict(extra="forbid")

    offers: ThresholdOffers
    dismiss: ThresholdOfferRef


class ThresholdWarning(StrEnum):
    """What to look at before accepting (the engine's ``WARN_*`` that a suggestion can carry, and ours)."""

    FIRST_MAX_HR = "first_max_hr"  # ours: the highest one recorded may be under his real one
    SINGLE_ACTIVITY = "single_activity"
    POSSIBLE_HR_SPIKE = "possible_hr_spike"
    SHORT_HR_WINDOW = "short_hr_window"
    CADENCE_LOCK_NEARBY = "cadence_lock_nearby"
    GPX_ALTITUDE = "gpx_altitude"
    ACCEPT_WITH_MAX_HR = "accept_with_max_hr"
    FEW_DAYS = "few_days"  # a resting heart rate from fewer than two weeks of days
    WATCH_HARDLY_CHANGES = "watch_hardly_changes"  # it may be a setting of the watch, not a measurement
    WATCHES_DIFFER = "watches_differ"  # two watches worn in that time don't agree


class ThresholdBasis(StrEnum):
    """How a suggested value was worked out (the engine's ``BASIS_*`` of a suggestion)."""

    BEST_20MIN_POWER = "best_20min_power_x095"
    CRITICAL_SPEED_FIT = "critical_speed_2param_3to20min"
    BEST_20MIN_SPEED = "best_20min_speed_x095"
    BEST_20MIN_HR = "best_20min_hr_x095"
    MAX_5S_HR = "robust_max_5s_hr"
    WATCH_RESTING_HR = "median_watch_resting_hr"  # the middle one of the watch's own numbers, one a day


class ThresholdEvidence(Schema):
    """A workout a suggestion rests on, with the numbers that count (null: not of this workout, or not what
    this value rests on)."""

    workout_id: int | None  # None: the workout is gone since
    day: date  # its local day
    sport: Sport
    hard: bool  # it counted as a hard effort (max heart rate: not judged, always False)
    best_20min_power_w: float | None
    best_20min_hr_bpm: float | None
    best_hr_bpm: float | None  # over ``best_hr_window_s``, when it has no 20 minutes of heart rate
    best_hr_window_s: float | None
    peak_5s_hr_bpm: float | None
    best_3min_speed_mps: float | None
    best_5min_speed_mps: float | None
    best_10min_speed_mps: float | None
    best_20min_speed_mps: float | None


class ThresholdDay(Schema):
    """A day a suggested resting heart rate rests on, with what the watch wrote that day."""

    day: date
    bpm: float


class ThresholdReworks(Schema):
    """Workouts of a sport whose load comes from heart rate, so changes with the resting one."""

    sport: Sport
    workouts: int


class ThresholdOffer(Schema):
    """A suggestion. It changes nothing until he accepts it."""

    key: ThresholdKey
    made_at: datetime  # with key and value: its name (``ThresholdOfferRef``)
    value: float
    made_on: date  # the Monday it was made, in his home zone
    since: date  # the day it would count from
    back_dated: bool  # a first value: from his first workout on
    in_force: float | None  # the value set that it would take the place of (None: a first value)
    step_before: float | None  # a step of the past: the value of the step before it (None: the first)
    confidence: ThresholdConfidence
    basis: ThresholdBasis | None  # None: a way this release has no word for
    warnings: list[ThresholdWarning]
    needs: ThresholdOfferRef | None  # the max heart rate of the same list it is accepted with
    fits: bool  # False: it can't be accepted now (not under his max heart rate)
    evidence: list[ThresholdEvidence]  # the most telling first; empty for the resting heart rate
    days: list[ThresholdDay]  # the resting heart rate's: every day it rests on, oldest first; else empty
    # The resting heart rate's: the workouts whose load accepting it works out again, most first (empty: none
    # has its load from heart rate). null for every other value.
    reworks: list[ThresholdReworks] | None


class ThresholdOfferList(Schema):
    offers: ThresholdOffers
    items: list[ThresholdOffer]  # ``open``: at most one a key; ``steps``: oldest first
    resting_hr_files: RestingFiles


# --- the Garmin sync (session 1.6) -------------------------------------------------------------------------


class GarminSyncResult(StrEnum):
    """How the last run ended (``training.codes.SyncResult``; a test holds the two equal)."""

    NEVER = ""  # no run yet
    OK = "ok"
    MORE = "more"  # fine so far: the next run, minutes later, goes on
    STOPPED = "stopped"  # the worker was stopped halfway, or the sync turned off
    INTERNAL = "internal_error"
    NO_KEY = "no_key"
    KEY_REJECTED = "key_rejected"
    TOKEN_REJECTED = "token_rejected"  # noqa: S105 (a result code)
    FORBIDDEN = "forbidden"
    RATE_LIMITED = "rate_limited"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "service_unavailable"
    HTTP_ERROR = "http_error"
    NETWORK = "network_error"
    BAD_TOKEN = "bad_token"  # noqa: S105 (a result code)
    BAD_RESPONSE = "bad_response"
    RESPONSE_TOO_LARGE = "response_too_large"
    DOWNLOAD_NOT_A_FILE = "download_not_a_file"
    DOWNLOAD_TOO_LARGE = "download_too_large"


class GarminSyncReason(StrEnum):
    """Why a workout didn't come (``training.codes.SYNC_ITEM_CODES``; a test holds the two equal)."""

    INTERNAL = "internal_error"
    KEY_REJECTED = "key_rejected"
    TOKEN_REJECTED = "token_rejected"  # noqa: S105 (a reason code)
    FORBIDDEN = "forbidden"
    RATE_LIMITED = "rate_limited"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "service_unavailable"
    HTTP_ERROR = "http_error"
    NETWORK = "network_error"
    BAD_TOKEN = "bad_token"  # noqa: S105 (a reason code)
    BAD_RESPONSE = "bad_response"
    RESPONSE_TOO_LARGE = "response_too_large"
    DOWNLOAD_NOT_A_FILE = "download_not_a_file"
    DOWNLOAD_TOO_LARGE = "download_too_large"
    NOT_THE_WORKOUT = "not_the_workout"
    NO_WORKOUT_FILE = "no_workout_file"
    BY_HAND = "by_hand"
    NO_SAMPLES = "no_samples"


class GarminSyncCounts(Schema):
    """What the last run did (``training.codes.SYNC_COUNTS``)."""

    listed: int  # workouts in Garmin's list, in the days it looked at
    came: int
    had: int  # downloaded, and the same file was here already
    unread: int  # stored, but the engine can't read the file
    simple: int  # came as a workout without a file
    failed: int
    outside: int  # of other days than the sync asked for: left out


class GarminSyncMissed(Schema):
    id: int
    local_start: datetime | None  # on the home zone's clock, with its offset
    name: str | None
    reason: GarminSyncReason | None


class GarminSync(Schema):
    """The Garmin sync. Every moment is on the home zone's clock, with its offset."""

    enabled: bool
    running: bool
    asked: bool  # asked for, and the worker hasn't begun
    result: GarminSyncResult | None  # None: a word this release doesn't know
    last_run: datetime | None
    last_ok: datetime | None
    failing_since: datetime | None
    next_run: datetime | None  # None: off, or as soon as the worker looks
    hold_until: datetime | None  # Garmin made us wait until then: "Sync now" is refused
    counts: GarminSyncCounts
    came_total: int  # workouts that came since the sync was first turned on
    retrying: int  # workouts that didn't come and are tried again
    given_up: int  # tried several times: "Sync now" tries them once more
    no_file: int  # workouts without a recording that are only counted
    missed: list[GarminSyncMissed]  # the given-up ones, newest first (at most 20)


class GarminSyncIn(Schema):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(strict=True)
