"""What the page "Health" shows: the heart health score of the day and of 365 days before, and his Fitness.
The recipe is ``trailden_engine.heart_score``; what is typed in, ``health``. The two numbers are never added
up.

**No number is worked out in a second way here.** The moving times are ``activities_read``'s, the weight
``weight``'s, the nights ``sleep``'s, Fitness ``fitness_read.chart``'s: the pages Workouts, Weight, Sleep and
Fitness show the same.

**The day asked about** (``side``) is today, or the day a year ago. Everything is taken as it was then: the
twelve full weeks before that day, the nights up to it, the weight of it, and the typed values measured by
then.

- **Activity**: every workout that counts (``is_training``), whatever the sport. **A week the app can't know
  is left out, and named**, never counted as no training (``Activity.unknown``): one before his first workout
  (and the one it falls in, unless that was a Monday), and one that nothing reached to the end of: no complete
  run of the Garmin sync after its Sunday, and no workout of that Sunday or later. So is a week with a workout
  whose numbers still wait for the worker (``waiting``). Not seen: a hole in the middle, between the end of an
  old import and the day a first sync looked back to.
- **Sleep**: the mat's nights, time asleep, of 84 days.
- **Weight**: the smoothed weight of the last day that has one, at most 90 days back.
- **Typed in**: the newest one measured by that day decides (``Typed.state``). One that can't be opened says
  so. It is not passed over for an older one: that would show a value he has replaced.

A fixed number of queries (a test pins it). Nothing of it is stored, logged or in any report, and none of the
classes shows a value in its ``repr``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from decimal import Decimal
from enum import StrEnum

from trailden_engine import heart_score as score
from trailden_engine.days import week_start
from trailden_engine.fitness import KEY_FITNESS, SCOPE_ALL
from trailden_engine.heart_score import Part
from trailden_web.core.models import Athlete
from trailden_web.training import (
    activities_read,
    days,
    fitness_read,
    garmin_sync_state,
    health,
    sealing,
    sleep,
    weight,
)
from trailden_web.training.codes import HealthKind
from trailden_web.training.health import Entry
from trailden_web.training.health_values import (
    BloodPressure,
    BloodSugar,
    Cholesterol,
    Food,
    Height,
    SmokingAnswer,
    Value,
)
from trailden_web.training.weight import Weights

DAY = timedelta(days=1)
WEEK = timedelta(days=7)
A_YEAR = timedelta(days=365)
FOUR_WEEKS = timedelta(days=28)

KIND_OF: Mapping[Part, HealthKind] = {
    Part.BLOOD_PRESSURE: HealthKind.BLOOD_PRESSURE, Part.CHOLESTEROL: HealthKind.CHOLESTEROL,
    Part.BLOOD_SUGAR: HealthKind.BLOOD_SUGAR, Part.SMOKING: HealthKind.SMOKING, Part.FOOD: HealthKind.FOOD}


@dataclass(frozen=True, repr=False)
class Activity:
    points: int | None
    minutes: int | None  # a week, as shown; None: too few weeks are known
    weeks: int  # that are known, of the twelve
    first: date  # the Monday of the first of the twelve
    last: date  # the Sunday of the last
    unknown: list[date]  # the Mondays of the weeks the app knows nothing about
    waiting: list[date]  # of the weeks with a workout that is still being worked out


@dataclass(frozen=True, repr=False)
class Asleep:
    points: int | None
    minutes: int | None  # the mean night, as shown; None: too few nights
    nights: int
    unreadable: int


class WeightState(StrEnum):
    THERE = "there"
    NO_WEIGHT = "no_weight"  # none in the last 90 days
    NO_HEIGHT = "no_height"
    HEIGHT_UNREADABLE = "height_unreadable"


@dataclass(frozen=True, repr=False)
class Body:
    state: WeightState
    points: int | None
    bmi: Decimal | None  # as shown
    kilograms: float | None  # smoothed
    day: date | None  # of the weight
    height: Entry | None
    unreadable: int  # so many weights of the scale can't be opened


class TypedState(StrEnum):
    THERE = "there"
    ASK_AGAIN = "ask_again"  # a year old or more: it counts, and the page asks for a new one
    TOO_OLD = "too_old"  # two years or more: it no longer counts
    UNREADABLE = "unreadable"  # it can't be opened: type it in again
    MISSING = "missing"


@dataclass(frozen=True, repr=False)
class Typed:
    state: TypedState
    points: int | None
    entry: Entry | None


@dataclass(frozen=True, repr=False)
class Side:
    """The eight parts as they were on ``day``."""

    day: date
    activity: Activity
    sleep: Asleep
    weight: Body
    typed: dict[Part, Typed]

    @property
    def points(self) -> dict[Part, int | None]:
        return {Part.ACTIVITY: self.activity.points, Part.SLEEP: self.sleep.points,
                Part.WEIGHT: self.weight.points, **{part: one.points for part, one in self.typed.items()}}

    @property
    def parts_there(self) -> int:
        return sum(points is not None for points in self.points.values())

    @property
    def total(self) -> int | None:
        return score.total(self.points)


@dataclass(frozen=True, repr=False)
class Fitness:
    """The number of the page Fitness, every sport together. None: no number that day."""

    today: float | None
    four_weeks_ago: float | None
    building_up: bool  # the history behind it is still too short to trust it
    pending: bool  # something will change it: the worker has work, or an update's numbers wait
    outdated: bool


@dataclass(frozen=True, repr=False)
class Page:
    today: date
    can_store: bool  # False: the server has no key, and nothing typed in can be kept
    now: Side
    year_ago: Side
    entries: list[Entry]  # all he typed in, by day
    fitness: Fitness


def read(athlete: Athlete, *, now: datetime) -> Page:
    """The home zone; what he typed in; the weights (2); the days of the first and the newest workout and of
    the last sync; for each of the two days its workouts and its nights; and ``fitness_read.chart``'s."""
    home = days.home_zone_of(athlete)
    today = now.astimezone(home).date()
    typed = health.entries(athlete)
    weights = weight.read(athlete, home=home)
    known = _Known(activities_read.first_day(athlete, home=home),
                   activities_read.last_day(athlete, home=home),
                   garmin_sync_state.synced_to(athlete.pk))

    def side(day: date) -> Side:
        return Side(day, _activity(athlete, day, known, home), _asleep(athlete, day, home),
                    _body(weights, typed, day), {part: _typed(typed, part, day) for part in KIND_OF})

    return Page(today, sealing.sealer() is not None, side(today), side(today - A_YEAR), typed,
                _fitness(athlete, today))


# --- the parts ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Known:
    first: date | None  # his first workout
    last: date | None  # the newest one
    synced_to: date | None  # the day of the sync's last complete run

    def week(self, monday: date) -> bool:
        if self.first is None or monday < self.first:
            return False
        sunday = monday + WEEK - DAY
        return ((self.last is not None and sunday <= self.last)
                or (self.synced_to is not None and sunday < self.synced_to))


def _activity(athlete: Athlete, day: date, known: _Known, home: tzinfo) -> Activity:
    weeks = score.full_weeks(day)
    last = weeks[-1] + WEEK - DAY
    found = activities_read.between(athlete, weeks[0], last, home=home)
    moving = dict.fromkeys(weeks, 0)
    waits = set()
    for one in found.items:
        if one.not_training:
            continue
        monday = week_start(one.day)
        if one.pending:
            waits.add(monday)
        moving[monday] += one.moving_s or 0
    unknown = [monday for monday in weeks if not known.week(monday)]
    waiting = [monday for monday in weeks if monday in waits and monday not in unknown]
    counted = [moving[monday] for monday in weeks if monday not in unknown and monday not in waiting]
    minutes = score.minutes_a_week(counted)
    return Activity(None if minutes is None else score.activity_points(minutes), minutes, len(counted),
                    weeks[0], last, unknown, waiting)


def _asleep(athlete: Athlete, day: date, home: tzinfo) -> Asleep:
    found = sleep.read(athlete, home=home, first=day - timedelta(days=score.NIGHT_DAYS - 1), last=day)
    nights = [one.measured.asleep_s for one in found.with_a_night]
    minutes = score.minutes_asleep(nights)
    return Asleep(None if minutes is None else score.sleep_points(minutes), minutes, len(nights),
                  found.unreadable)


def _body(weights: Weights, typed: Sequence[Entry], day: date) -> Body:
    height = health.height(typed)
    since = day - timedelta(days=score.WEIGHT_DAYS)
    at = next((n for n in range(len(weights.days) - 1, -1, -1) if weights.days[n] <= day), None)
    if at is None or weights.days[at] < since:
        return Body(WeightState.NO_WEIGHT, None, None, None, None, height, weights.unreadable)
    kilograms, when = weights.smoothed[at], weights.days[at]
    if height is None or not isinstance(height.value, Height):
        state = WeightState.NO_HEIGHT if height is None else WeightState.HEIGHT_UNREADABLE
        return Body(state, None, None, kilograms, when, height, weights.unreadable)
    bmi = score.bmi(kilograms, height.value.centimetres)
    return Body(WeightState.THERE, score.bmi_points(bmi), bmi, kilograms, when, height, weights.unreadable)


def _typed(typed: Sequence[Entry], part: Part, day: date) -> Typed:
    found = health.newest(typed, KIND_OF[part], day)
    if found is None:
        return Typed(TypedState.MISSING, None, None)
    if found.value is None:
        return Typed(TypedState.UNREADABLE, None, found)
    if not score.counts(found.day, day):
        return Typed(TypedState.TOO_OLD, None, found)
    state = TypedState.ASK_AGAIN if score.ask_again(found.day, day) else TypedState.THERE
    return Typed(state, _points(found.value, day), found)


def _points(value: Value, day: date) -> int:
    match value:
        case BloodPressure():
            return score.blood_pressure_points(value.upper, value.lower, value.treated)
        case Cholesterol():
            return score.cholesterol_points(value.non_hdl, value.unit, value.treated)
        case BloodSugar():
            return score.blood_sugar_points(value.value, value.unit, value.diabetes)
        case SmokingAnswer():
            return score.smoking_points(value.smoking, value.smoke_at_home, value.stopped, day)
        case Food():
            return score.food_points(value.answers)
        case Height():
            raise ValueError("a height has no points")


def _fitness(athlete: Athlete, today: date) -> Fitness:
    chart = fitness_read.chart(athlete, today - FOUR_WEEKS, today, [SCOPE_ALL], today=today)
    line = chart.lines[0]
    by_day = dict(zip(chart.days, line.fitness, strict=True))
    settled = line.settled_from[KEY_FITNESS]
    return Fitness(by_day.get(today), by_day.get(today - FOUR_WEEKS), settled is None or settled > today,
                   chart.pending, chart.outdated)
