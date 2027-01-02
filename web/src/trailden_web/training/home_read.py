"""What Home reads: the first page of the day, in one call. Plain functions, no views.

``home(athlete, now=...)``: this week next to his usual week, fitness, the latest workouts, the records of the
last 30 days, the streak with four weeks of days, and how many records need a look.

**No number is worked out in a second way here.** The workouts are ``activities_read``'s, a week's totals
``calendar_read.week_totals``, fitness ``fitness_read.chart``, the records ``records_read.records_since``
and ``records_check``, the streak ``records_read.streaks``, progress ``progress_read.home_lines``: the readers
of the Calendar, Fitness, Records and Progress pages. Tests hold Home's numbers to those pages' answers.

- **This week** is Monday to today at home (``week``). A workout already dated later in the week (a trip east)
  is in it, as in the Calendar's week, and the week then runs up to its day (``through``).
- **His usual week** (``usual``) is the median of the last ``WEEKS_BACK`` full weeks, each counted from Monday
  up to the same weekday as this one, each number on its own. A week without a workout counts as 0. Weeks
  before his first workout don't count, nor the one it falls into unless it was a Monday; with fewer than
  ``USUAL_WEEKS_MIN`` weeks there is no usual week. A median: one race week or one week ill
  doesn't move it.
- **The records** (``records``) are one entry per workout: one good run can set ten at once. A workout's
  records stand most telling first (``_telling``): those that beat an earlier one before the first of their
  lists; one nobody doubts before one the records page has a reason for; one with a difference to show
  before one that can't be compared; then the longest distance, the fastest time over a distance (the longest
  first), the best over a duration (the longest first), the longest time, the most climbing. Workouts that
  beat an earlier record come first, the newest first within each; at most ``RECORD_WORKOUTS``.
- **Milestones** (``milestones``): the round numbers reached in the same days, the page Records' own
  (``records_read.milestones_since``): the highest of each ladder, the ``MILESTONES`` most telling.
- **The days** (``squares``): the last ``SQUARE_WEEKS`` weeks up to this week's Sunday. ``counts`` is the
  streak's own rule for a workout day (``STREAK_SETTINGS``).
- **Progress**: the sentence of each sport that has a word on that page (``progress_read.home_lines``).

- **"Not training"**: a workout he marked so is under the latest workouts, marked, and in nothing else here.
  The week and each day say how many of theirs that is (``not_training``).
- **The cards** he chose, and one suggestion about them: ``home_cards`` (its text says the rules).

A fixed, small number of queries whatever the history (a test pins it; one more with a night on the mat in the
last 90 days). Nothing here writes, and nothing is
logged.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence, Set
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from statistics import median

from trailden_engine.days import week_start
from trailden_engine.fitness import SCOPE_ALL
from trailden_engine.load.codes import FAMILIES
from trailden_engine.records import EFFORT_LONGEST_DISTANCE, EFFORT_LONGEST_TIME
from trailden_web.core.models import Athlete
from trailden_web.training import (
    activities_read,
    calendar_read,
    days,
    fitness_read,
    garmin_sync_state,
    home_cards,
    progress_read,
    records,
    records_read,
    sleep_page,
    withings_state,
)
from trailden_web.training.activities_read import Workout
from trailden_web.training.calendar_read import WeekTotals
from trailden_web.training.fitness_read import FitnessChart
from trailden_web.training.models import WithingsLink
from trailden_web.training.records_read import ReachedStep, SetRecord, StreaksNow

WEEK = timedelta(days=7)
WEEKS_BACK = 8  # the full weeks before this one that make the usual week
USUAL_WEEKS_MIN = 3  # fewer than this is no "usual"
SQUARE_WEEKS = 4  # the weeks of day squares, this one included
FITNESS_DAYS = 42  # six weeks of the fitness line
LATEST = 5
RECORD_DAYS = 30
RECORD_WORKOUTS = 4
MILESTONES = 3


@dataclass(frozen=True)
class SportWeek:
    sport: str  # the family
    workouts: int
    distance_m: float
    usual_distance_m: float | None  # None: no usual week yet


@dataclass(frozen=True)
class UsualWeek:
    """The median of ``weeks`` full weeks, each up to the same weekday, each number on its own."""

    workouts: float
    moving_s: float
    load_points: float
    pending: int  # workouts of those weeks without numbers yet: too low a usual week until then


@dataclass(frozen=True)
class Week:
    start: date  # its Monday
    through: date  # today, or a later day of the week that has a workout already
    totals: WeekTotals
    sports: tuple[SportWeek, ...]  # those with a distance this week or in a usual week, most distance first
    weeks: int  # how many full weeks there are to compare with (at most ``WEEKS_BACK``)
    usual: UsualWeek | None  # None: fewer than ``USUAL_WEEKS_MIN`` weeks


@dataclass(frozen=True)
class Day:
    day: date
    workouts: int
    pending: int
    moving_s: int
    counts: bool  # a workout day by the streak's rule
    not_training: int = 0  # the day's workouts marked "Not training": in none of the numbers above


@dataclass(frozen=True)
class RecordWorkout:
    """A workout and the all-time records it holds."""

    workout: Workout
    records: tuple[SetRecord, ...]  # at least one, the most telling first
    to_check: bool  # the records page has a reason to doubt one of them


@dataclass(frozen=True)
class Home:
    today: date
    week: Week
    fitness: FitnessChart  # the classic number's scope, the last ``FITNESS_DAYS`` days
    latest: tuple[Workout, ...]
    records_since: date
    records: tuple[RecordWorkout, ...]  # at most ``RECORD_WORKOUTS``
    records_more: int  # the workouts with records of those days not in ``records``
    progress: tuple[tuple[str, str], ...]  # (family, its sentence): the sports that have a word now
    records_to_check: int  # the workouts the records page lists under "Check these records"
    sync_failing: bool  # the Garmin sync is on and has failed for more than a day
    withings_failing: bool  # Withings is connected and its fetches have failed for more than a day,
    # or some of the scale's weights or the mat's nights can't be opened
    sleep: sleep_page.Now  # is last night there, and should the open page ask for it
    milestones: tuple[ReachedStep, ...]  # reached since ``records_since``: at most ``MILESTONES``
    streaks: StreaksNow
    squares: tuple[Day, ...]  # whole weeks, Monday to Sunday, oldest first; days after today included
    cards: home_cards.Cards
    pending: bool
    outdated: bool


def home(athlete: Athlete | int, *, now: datetime) -> Home:
    """Everything Home shows, for the moment ``now`` (aware: ``trailden_web.clock.now()``)."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must carry a time zone")
    zone = days.home_zone_of(athlete)
    today = now.astimezone(zone).date()
    this = week_start(today)
    by_week: dict[date, list[Workout]] = {}
    # One read for the usual week, the days and the cards: the cards' weeks are the most.
    recent = activities_read.between(athlete, this - (home_cards.CARD_WEEKS - 1) * WEEK,
                                     this + timedelta(days=6), home=zone).items
    for workout in recent:
        by_week.setdefault(week_start(workout.day), []).append(workout)
    latest = activities_read.latest(athlete, LATEST, home=zone)
    # Up to the newest workout's day when that is after today, as the Fitness page's range.
    end = max(today, next((w.day for w in latest if not w.not_training), today))
    chart = fitness_read.chart(athlete, end - timedelta(days=FITNESS_DAYS - 1), end, [SCOPE_ALL], today=today)
    since = today - timedelta(days=RECORD_DAYS - 1)
    check = records_read.records_check(athlete)
    looks_wrong = frozenset((suspect.activity_id, held.record.entry.effort) for suspect in check.suspects
                            for held in suspect.records if held.reasons)
    listed, more = _record_workouts(athlete, records_read.records_since(athlete, since), looks_wrong, zone)
    counted = records_read.counted_items(athlete)  # read once for the streak and the milestones
    streaks = records_read.streaks(athlete, now=now, items=counted)
    athlete_id = athlete if isinstance(athlete, int) else athlete.pk
    pending = chart.pending or streaks.freshness.pending
    sync_failing = garmin_sync_state.failing(athlete_id, now)
    link = WithingsLink.objects.of(athlete_id).first()
    connected = link if link is not None and link.mark else None
    withings_failing = connected is not None and withings_state.fails(connected, now)
    nights_failing = connected is not None and withings_state.nights_fail(connected, now)
    slept = sleep_page.for_home(athlete_id, link, home=zone, now=now, chart=chart)
    cards = home_cards.read(athlete_id, now=now, home=zone, recent=recent,
                            sure_of_sports=not (pending or sync_failing),
                            sure_of_weight=not withings_failing, sure_of_sleep=not nights_failing,
                            slept=slept)
    return Home(
        today=today, week=_week(by_week, this, today, activities_read.first_day(athlete, home=zone)),
        fitness=chart, latest=latest, records_since=since, records=listed, records_more=more,
        progress=progress_read.home_lines(athlete, now=now), records_to_check=len(check.suspects),
        sync_failing=sync_failing,
        withings_failing=nights_failing or cards.unreadable_weights > 0 or slept.unreadable > 0,
        sleep=slept.now,
        milestones=_milestones(records_read.milestones_since(athlete, since, items=counted, home=zone)),
        streaks=streaks, squares=_squares(by_week, this),
        cards=cards,
        pending=pending,
        outdated=chart.outdated or streaks.freshness.outdated)


def _milestones(reached: Sequence[ReachedStep]) -> tuple[ReachedStep, ...]:
    """The most telling ones, one of a ladder: who swam past 25 km and 50 km in a month reads of the 50."""
    highest: dict[tuple[str, str], ReachedStep] = {}
    for one in reached:
        ladder = (one.scope, one.measure)
        if ladder not in highest or one.step.goal > highest[ladder].step.goal:
            highest[ladder] = one
    return tuple(one for one in reached if highest[(one.scope, one.measure)] is one)[:MILESTONES]


def _record_workouts(athlete: Athlete | int, found: Sequence[SetRecord], looks_wrong: Set[tuple[int, str]],
                     zone: tzinfo) -> tuple[tuple[RecordWorkout, ...], int]:
    """``found`` (newest day first) by workout, and how many workouts are left out of the list."""
    by_workout: dict[int, list[SetRecord]] = {}
    for one in found:
        by_workout.setdefault(one.record.activity_id, []).append(one)
    ids = sorted(by_workout, key=lambda pk: all(r.before is None for r in by_workout[pk]))  # stable
    workouts = activities_read.some(athlete, ids[:RECORD_WORKOUTS], home=zone)
    out = []
    for pk in (pk for pk in ids[:RECORD_WORKOUTS] if pk in workouts):
        doubted = {r.record.entry.effort for r in by_workout[pk]
                   if (pk, r.record.entry.effort) in looks_wrong}
        out.append(RecordWorkout(workouts[pk], tuple(sorted(
            by_workout[pk], key=lambda r: _telling(r, r.record.entry.effort in doubted))), bool(doubted)))
    return tuple(out), len(ids) - len(out)


def _telling(found: SetRecord, doubted: bool) -> tuple[bool, bool, bool, int, int, str]:
    """The most telling record of a workout first (the module's docstring)."""
    effort = found.record.entry.effort
    kind, place, _ = records_read.effort_order(found.record.entry.family, effort)
    if effort == EFFORT_LONGEST_DISTANCE:
        rank = 0
    elif kind < 2:
        rank = 1 + kind  # a distance's time, then a duration's best; within each the longest first
    else:
        rank = 3 if effort == EFFORT_LONGEST_TIME else 4
    return found.before is None, doubted, found.compared is None, rank, -place, effort


def _week(by_week: dict[date, list[Workout]], this: date, today: date, first: date | None) -> Week:
    listed_now = tuple(by_week.get(this, ()))
    current = tuple(w for w in listed_now if not w.not_training)
    through = max([today, *(w.day for w in current)])
    starts = [start for n in range(WEEKS_BACK, 0, -1)
              if first is not None and (start := this - n * WEEK) >= first]
    # Each week before, up to the same weekday as this one.
    past = [tuple(w for w in by_week.get(start, ()) if not w.not_training
                  and w.day <= start + (through - this)) for start in starts]
    totals = [calendar_read.week_totals(listed) for listed in past]
    enough = len(past) >= USUAL_WEEKS_MIN
    usual = UsualWeek(
        workouts=_middle(totals, lambda t: t.workouts), moving_s=_middle(totals, lambda t: t.moving_s),
        load_points=_middle(totals, lambda t: t.load_points),
        pending=sum(t.pending for t in totals)) if enough else None
    sports = []
    for family in dict.fromkeys(w.sport for listed in (current, *past) for w in listed):
        own = [w for w in current if w.sport == family]
        distance = _distance(own)
        middle = median(_distance([w for w in listed if w.sport == family]) for listed in past) if enough \
            else None
        if distance > 0 or (middle is not None and middle > 0):
            sports.append(SportWeek(family, len(own), distance, middle))
    order = {family: n for n, family in enumerate(FAMILIES)}
    sports.sort(key=lambda s: (-s.distance_m, -(s.usual_distance_m or 0.0), order.get(s.sport, len(order))))
    return Week(this, through, calendar_read.week_totals(listed_now), tuple(sports), len(past), usual)


def _middle(totals: Sequence[WeekTotals], number: Callable[[WeekTotals], float]) -> float:
    return float(median(number(t) for t in totals))


def _distance(workouts: Sequence[Workout]) -> float:
    """The cleaned distances added up, as ``week_totals`` adds them."""
    return math.fsum(w.distance_m for w in workouts if w.distance_m is not None)


def _squares(by_week: dict[date, list[Workout]], this: date) -> tuple[Day, ...]:
    out = []
    for n in range(SQUARE_WEEKS - 1, -1, -1):
        start = this - n * WEEK
        for day in (start + timedelta(days=i) for i in range(7)):
            of_day = [w for w in by_week.get(start, ()) if w.day == day]
            listed = [w for w in of_day if not w.not_training]
            moving = sum(w.moving_s for w in listed if w.moving_s is not None)
            out.append(Day(day, len(listed), sum(w.pending for w in listed), moving,
                           bool(listed) and moving >= records.STREAK_SETTINGS.min_day_seconds,
                           len(of_day) - len(listed)))
    return tuple(out)
