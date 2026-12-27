"""What the calendar page reads: a month as six weeks of days, each day with its workouts, each week with its
totals (step 7a). Plain functions, no views. **The server builds the grid**, so the browser does no day
arithmetic (it lacks the home zone rule, and its own zone is wrong on a trip).

- ``month_grid(athlete, month, now=...)``: the month (``None``: the one of the athlete's today), as six
  weeks from the Monday on or before its first day (``trailden_engine.days.week_start``, the one week rule):
  42 days, each with whether it is in the month and its workouts; the athlete's today; each week's totals;
  the month before and after (None past the years a month may be asked for).

The workouts are ``activities_read.between`` of the 42 days, in one read: which sport, which day and which
numbers are decided there (the cleaned numbers; a pending workout has none). **A week's totals are the sums of
the workouts this answer lists for that week** (our choice, step 7a): distance, moving time and load points
over the workouts that have numbers, the others counted as pending. So a week adds up to what the page shows.
A workout he marked "Not training" is on its day and in no sum: the week counts those apart
(``not_training``).
The records' totals (``records_read.totals``, the engine's ``totals_of``) read the best-efforts rows instead:
the two agree whenever no workout of the week is pending, and differ when one has its best efforts but not
yet its load (the records' totals count its distance and time then; this week shows it as pending).

Two queries: the home zone (for today and the days) and the workouts. Nothing here writes, and nothing is
logged.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from trailden_engine.days import week_start
from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, days
from trailden_web.training.activities_read import YEARS, Workout

WEEKS = 6  # a month starts on any weekday and has up to 31 days: 6 + 31 = 37 days fit in six weeks
WEEK = timedelta(days=7)


@dataclass(frozen=True)
class CalendarDay:
    day: date
    in_month: bool  # False: a day of the month before or after, shown to fill a week
    workouts: tuple[Workout, ...]  # by start


@dataclass(frozen=True)
class WeekTotals:
    """The sums of the workouts the week lists (see the module's text)."""

    workouts: int  # every workout of the week that counts, pending ones included
    pending: int  # those without numbers yet: they add nothing below
    distance_m: float  # the cleaned distances (a workout without one adds nothing)
    moving_s: int
    load_points: float
    not_training: int = 0  # the ones marked "Not training": listed, and in none of the numbers above


@dataclass(frozen=True)
class CalendarWeek:
    start: date  # its Monday
    days: tuple[CalendarDay, ...]  # Monday to Sunday
    totals: WeekTotals


@dataclass(frozen=True)
class MonthGrid:
    year: int
    month: int
    today: date  # the athlete's local today (the home zone)
    weeks: tuple[CalendarWeek, ...]  # six, the first holding the month's first day
    prev: tuple[int, int] | None  # (year, month) before; None before the first year a month may be
    next: tuple[int, int] | None


def _checked(year: int, month: int) -> tuple[int, int]:
    if (type(year) is not int or not YEARS[0] <= year <= YEARS[1] or type(month) is not int
            or not 1 <= month <= 12):
        raise ValueError(f"a month is a year from {YEARS[0]} to {YEARS[1]} and a month from 1 to 12")
    return year, month


def _shifted(year: int, month: int, by: int) -> tuple[int, int] | None:
    """The month ``by`` months from ``year``-``month`` (by is -1 or 1), or None past ``YEARS``."""
    index = year * 12 + (month - 1) + by
    found = (index // 12, index % 12 + 1)
    return found if YEARS[0] <= found[0] <= YEARS[1] else None


def week_totals(workouts: tuple[Workout, ...]) -> WeekTotals:
    """The totals of a week: the sums of the numbers of the workouts that have them (``math.fsum``, as the
    engine's totals), without the ones that are no training."""
    counted = [w for w in workouts if not w.not_training]
    done = [w for w in counted if not w.pending]
    return WeekTotals(
        workouts=len(counted), pending=len(counted) - len(done), not_training=len(workouts) - len(counted),
        distance_m=math.fsum(w.distance_m for w in done if w.distance_m is not None),
        moving_s=sum(w.moving_s for w in done if w.moving_s is not None),
        load_points=math.fsum(w.load_points for w in done if w.load_points is not None))


def month_grid(athlete: Athlete | int, month: tuple[int, int] | None = None, *, now: datetime) -> MonthGrid:
    """The calendar of ``month`` (``(year, month)``; None: the month of the athlete's today), for the moment
    ``now`` (aware: ``trailden_web.clock.now()``). Raises ``ValueError`` for a month outside ``YEARS``."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must carry a time zone")
    home = days.home_zone_of(athlete)
    today = now.astimezone(home).date()
    year, number = _checked(*(month if month is not None else (today.year, today.month)))
    first = week_start(date(year, number, 1))
    found = activities_read.between(athlete, first, first + WEEK * WEEKS - timedelta(days=1), home=home)
    by_day: dict[date, list[Workout]] = {}
    for workout in found.items:
        by_day.setdefault(workout.day, []).append(workout)
    weeks = []
    for week in range(WEEKS):
        start = first + WEEK * week
        week_days = tuple(
            CalendarDay(day, (day.year, day.month) == (year, number), tuple(by_day.get(day, ())))
            for day in (start + timedelta(days=n) for n in range(7)))
        listed = tuple(w for d in week_days for w in d.workouts)
        weeks.append(CalendarWeek(start, week_days, week_totals(listed)))
    return MonthGrid(year, number, today, tuple(weeks), _shifted(year, number, -1), _shifted(year, number, 1))
