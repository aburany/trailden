"""The shapes the API answers and takes (the contract ``web/openapi.json`` is made from).

The rules for every shape are in ``web/README.md``, "The API": units in the names, UTC instants with the
server's ``day`` and ``local_start`` next to them, fixed codes instead of sentences.
"""

from __future__ import annotations

import unicodedata
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any

from ninja import Field, Schema
from pydantic import ConfigDict, field_validator

from trailden_web.training.zones import MAX_ZONE_NAME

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
    load_points: float | None  # None: pending
    pending: bool  # its rows wait for the worker: no numbers until they are there


class WorkoutPage(Schema):
    items: list[Workout]  # newest first
    offset: int
    limit: int
    next_offset: int | None  # the offset of the next page; None: this is the last


MONTH_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"  # "2026-11"


class CalendarDay(Schema):
    day: date
    in_month: bool  # False: a day of the month before or after, shown to fill its week
    workouts: list[Workout]  # by start


class WeekTotals(Schema):
    """The sums of the workouts the week lists (``calendar_read``): a week adds up to what it shows."""

    workouts: int  # every workout of the week, pending ones included
    pending: int  # those without numbers yet: they add nothing below
    distance_m: float
    moving_s: int
    load_points: float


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


# --- one workout's page (step 7b) --------------------------------------------------------------------------


class WorkoutEdit(Schema):
    """What the athlete typed in for the workout (``processing.save_edit``)."""

    name: str  # "" none
    sport_override: Sport | None  # None: the file's sport stands
    rpe: float | None  # the session's rating, CR-10


# The longest name a workout may get (the column has no limit; this is the form's): long enough for any real
# name, and for the 7a check's long one. Counted on the text as sent.
WORKOUT_NAME_MAX = 300
# A name is one line of text (review of 7b, S5). Refused anywhere in it, on the text as sent (pydantic's
# ``string_pattern_mismatch``): the control characters (Cc: C0, DEL and C1; a NUL can't even be stored), the
# line and paragraph separators (Zl, Zp), and the bidi controls (the marks ALM, LRM and RLM, the embeddings,
# overrides and isolates: U+202E turns the rest of a line around on a page). Not all of Cf: the zero-width
# joiner of a joined emoji and the tags of a flag must pass. A test derives each group from ``unicodedata``
# and holds the pattern to them over every code point. As code points, so the pattern is plain ASCII.
NAME_REFUSED_RANGES = (
    (0x00, 0x1F), (0x7F, 0x9F),  # Cc
    (0x061C, 0x061C), (0x200E, 0x200F),  # the bidi marks: ALM; LRM and RLM
    (0x2028, 0x2029),  # Zl, Zp
    (0x202A, 0x202E), (0x2066, 0x2069),  # the bidi embeddings and overrides; the isolates
)


def _escaped(code: int) -> str:
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


WORKOUT_NAME_PATTERN = "^[^" + "".join(
    _escaped(first) if first == last else f"{_escaped(first)}-{_escaped(last)}"
    for first, last in NAME_REFUSED_RANGES) + "]*$"
# Shown as nothing on their own: white space, the format characters (Cf: a zero-width space, a joiner), the
# marks that sit on another character (Mn, Me: a variation selector) and the Hangul fillers (letters that draw
# nothing). A name of only these is stored as "": no name, so a page shows the sport's own (a blank heading
# and an empty link otherwise).
NAME_INVISIBLE_CATEGORIES = frozenset({"Cf", "Mn", "Me"})
HANGUL_FILLERS = frozenset({0x115F, 0x1160, 0x3164, 0xFFA0})
RPE_MAX = 10.0  # CR-10


def name_as_stored(text: str) -> str:
    """A name as it is stored: without white space at its ends, and ``""`` when nothing in it shows (the
    format characters at its ends stay: a flag ends with one)."""
    stripped = text.strip()
    if all(char.isspace() or unicodedata.category(char) in NAME_INVISIBLE_CATEGORIES
           or ord(char) in HANGUL_FILLERS for char in stripped):
        return ""
    return stripped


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
    number. A page shows it apart, named as such."""

    sport: str | None  # the sport and sub sport as the file names them
    sub_sport: str | None
    has_gps: bool
    elapsed_s: float
    timer_s: float
    distance_m: float | None
    distance_source: str  # "device", "gps" or "none"
    ascent_m: float | None
    descent_m: float | None
    avg_speed_mps: float | None
    avg_heart_rate: float | None
    max_heart_rate: float | None
    avg_power: float | None
    max_power: float | None
    avg_cadence: float | None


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


class WorkoutDetail(Schema):
    """One workout's page. The numbers are the cleaned ones (``workout``); a pending workout has none. The
    averages of heart rate and power are the chart reader's whole-workout mean of the cleaned streams, on the
    training seconds (no other formula); None without the stream, or while pending."""

    workout: Workout
    edit: WorkoutEdit
    as_recorded: AsRecorded
    avg_heart_rate: float | None
    avg_power: float | None
    load_method: str | None  # which method gave the load points; None: no load row yet
    load_confidence: str | None
    # Its rows are out of date: another engine version or settings, or worked out for another sport than its
    # own now (then ``workout`` names its own sport, with no numbers). The next recompute works them out
    # again.
    outdated: bool
    records: list[RecordBadge]  # all-time first, then its year; by effort
    records_pending: bool  # the records job waits: the badges may change
    records_outdated: bool  # entries of another version: the next update works them out again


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
    chart: ChartData | None  # None when the streams can't be read: see problem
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


class NewRecord(Schema):
    sport: Sport
    effort: str
    year: int | None  # None: all-time
    rank_at_time: int
    rank_now: int
    value: float
    unit: RecordUnit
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
    """The last ``count`` weeks, months or years up to the athlete's today, oldest first, every one listed."""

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


class Heatmap(Schema):
    """The light (25 m) lines of one year's outdoor workouts (``display_read.heatmap``), oldest first.
    Positions: where the athlete trains; this answer is the one door they leave the server through, to the
    heatmap page."""

    year: int
    sport: Sport | None  # None: every sport
    lines: list[HeatmapLine]
    points: int  # the points of every line answered
    capped: bool  # the year held more points than one answer does: its oldest lines are left out
    pending: bool  # a workout's line isn't worked out yet, and a recompute waits or runs: ask again soon
    missing: bool  # a workout's line isn't worked out, and nothing will make it before the next update
    outdated: bool  # a line of another engine version or other settings: drawn as it is
