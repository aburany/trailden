"""The shapes the API answers and takes (the contract ``web/openapi.json`` is made from).

The rules for every shape are in ``web/README.md``, "The API": units in the names, UTC instants with the
server's ``day`` and ``local_start`` next to them, fixed codes instead of sentences.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any

from ninja import Field, Schema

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
    in the rows; the other three states are here."""

    pending: bool  # files or a recompute wait for the worker (also when stalled)
    stalled: bool  # pending, and nothing is working on it: see why
    why: list[StalledReason]  # empty unless stalled
    outdated: bool  # rows of another engine version or other settings: the next update works them out
