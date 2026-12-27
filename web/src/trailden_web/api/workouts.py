"""``GET workouts`` and ``GET calendar``: the workout list, a page at a time, and a month as six weeks
(step 7a), of every year or of one (page fixes, S5).

Both read through ``training/activities_read.py`` (which sport, which day, which numbers: the cleaned ones; a
pending workout has none) and ``training/calendar_read.py`` (the grid and the week totals, built by the
server). The month and the year are query parameters, never part of the path (a path is logged).
"""

from __future__ import annotations

from typing import Annotated

from django.http import HttpRequest
from ninja import Field, Router

from trailden_web import clock
from trailden_web.api.core import ApiError, athlete
from trailden_web.api.schemas import (
    MONTH_PATTERN,
    Calendar,
    CalendarDay,
    CalendarWeek,
    Sport,
    WeekTotals,
    Workout,
    WorkoutPage,
    responses,
)
from trailden_web.training import activities_read, calendar_read

MONTH_REFUSED = "month_refused"
# The furthest a page may start: far past any history (ten years of three workouts a day is about 11,000), and
# far below what the database takes as an offset.
OFFSET_MAX = 1_000_000
YEAR_MIN, YEAR_MAX = activities_read.YEARS  # the years the list may be asked for: as the calendar's

router = Router(tags=["workouts"])


def workout_of(found: activities_read.Workout) -> Workout:
    return Workout(
        id=found.id, start=found.start, utc_offset_min=found.utc_offset_min, day=found.day,
        local_start=found.local_start, sport=Sport(found.sport), indoor=found.indoor, name=found.name,
        distance_m=found.distance_m, moving_s=found.moving_s, climb_m=found.climb_m,
        avg_speed_mps=found.avg_speed_mps, load_points=found.load_points, pending=found.pending,
        has_file=found.has_file, not_training=found.not_training)


@router.get("/workouts", operation_id="workouts", response=responses(WorkoutPage, 422))
def workouts(request: HttpRequest, offset: Annotated[int, Field(ge=0, le=OFFSET_MAX)] = 0,
             limit: Annotated[int, Field(ge=1, le=activities_read.PAGE_MAX)] = activities_read.PAGE_DEFAULT,
             year: Annotated[int, Field(ge=YEAR_MIN, le=YEAR_MAX)] | None = None, sport: Sport | None = None,
             name: Annotated[str, Field(max_length=activities_read.SEARCH_MAX)] = "") -> WorkoutPage:
    """The list from ``offset`` on, newest first: every year, or the workouts whose local day is in ``year``
    (1900 to 9998); of one ``sport``; with a name that holds every word of ``name``, whatever its case and
    accents. ``total`` is how many that list holds; ``years`` and ``sports`` which ones have workouts."""
    found = activities_read.page(athlete(request), offset, limit, year, sport, name)
    return WorkoutPage(items=[workout_of(w) for w in found.items], offset=found.offset, limit=found.limit,
                       next_offset=found.next_offset, year=found.year, total=found.total,
                       years=list(found.years), sport=sport, name=found.name,
                       sports=[Sport(family) for family in found.sports])


def _month_text(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


@router.get("/calendar", operation_id="calendar", response=responses(Calendar, 422))
def calendar(request: HttpRequest,
             month: Annotated[str, Field(pattern=MONTH_PATTERN)] | None = None) -> Calendar:
    """``month``: "YYYY-MM"; none: the month of the athlete's today. A month outside the years the calendar
    reads is ``422 month_refused``."""
    asked = None if month is None else (int(month[:4]), int(month[5:]))
    try:
        grid = calendar_read.month_grid(athlete(request), asked, now=clock.now())
    except ValueError:
        raise ApiError(422, MONTH_REFUSED, loc=("query", "month")) from None
    weeks = [CalendarWeek(
        start=week.start,
        days=[CalendarDay(day=d.day, in_month=d.in_month, workouts=[workout_of(w) for w in d.workouts])
              for d in week.days],
        totals=WeekTotals(workouts=week.totals.workouts, pending=week.totals.pending,
                          distance_m=week.totals.distance_m, moving_s=week.totals.moving_s,
                          load_points=week.totals.load_points, not_training=week.totals.not_training))
        for week in grid.weeks]
    return Calendar(month=_month_text(grid.year, grid.month), today=grid.today,
                    prev=None if grid.prev is None else _month_text(*grid.prev),
                    next=None if grid.next is None else _month_text(*grid.next), weeks=weeks)
