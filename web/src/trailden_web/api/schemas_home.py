"""The shape of ``GET home`` (the rules for every shape: ``schemas.py``)."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from ninja import Schema
from pydantic import ConfigDict

from trailden_web.api.schemas import (
    FitnessChart,
    MilestoneMeasure,
    MilestoneName,
    RecordUnit,
    Sport,
    StreakDays,
    Workout,
)
from trailden_web.api.sleep import SleepLatest, SleepNow
from trailden_web.api.weight import WeightChange


class HomeSportWeek(Schema):
    sport: Sport
    workouts: int
    distance_m: float  # this week, cleaned
    usual_distance_m: float | None  # his usual week's up to the same weekday; None: no usual week yet


class HomeUsualWeek(Schema):
    """The median of the last full weeks, each from Monday up to the same weekday as this one, each number on
    its own (so half a workout is possible)."""

    workouts: float
    moving_s: float
    load_points: float
    pending: int  # workouts of those weeks without numbers yet: too low a usual week until then


class HomeWeek(Schema):
    start: date  # its Monday
    through: date  # today, or a later day of this week that has a workout already (a trip east)
    workouts: int  # those that count, pending ones included
    pending: int  # those without numbers yet: they add nothing below
    distance_m: float
    moving_s: int
    load_points: float
    not_training: int  # workouts of this week marked "Not training": in none of these numbers
    sports: list[HomeSportWeek]  # those with a distance this week or in the usual week, most distance first
    weeks: int  # how many full weeks there are to compare with, at most 8
    weeks_needed: int  # how many a usual week needs
    usual: HomeUsualWeek | None  # None: fewer weeks than that


class HomeRecord(Schema):
    """An all-time record (the best of its list today) set in the last days."""

    sport: Sport
    effort: str  # the engine's code: "distance:5k", "duration:power:1200", "longest:distance", "most:climb"
    value: float  # as measured, in ``unit``
    unit: RecordUnit
    race_clock_s: float | None  # a pool swim's distance entry only (``RecordBadge.race_clock_s``)
    day: date
    before_value: float | None  # the record it took the place of, in ``unit``; None: the first of its list
    before_race_clock_s: float | None
    before_day: date | None
    # The two numbers they are compared on, like with like (a pool swim's race clock against the watch's
    # time); None: no record before it, or the two can't be compared.
    compared_value: float | None
    compared_before: float | None


class HomeRecordWorkout(Schema):
    """A workout of the last days and the all-time records it holds."""

    workout: Workout  # its page: /workouts/<id>
    best: HomeRecord  # the most telling of them (``home_read._telling``: one that beat an earlier one first)
    others: int  # how many more it holds
    to_check: bool  # the records page has a reason to doubt one of them ("Check these records")


class HomeDay(Schema):
    day: date
    workouts: int  # those that count
    pending: int  # those without numbers yet
    counts: bool  # a workout day by the streak's rule: 10 minutes of moving time, all sports together
    not_training: int  # the day's workouts marked "Not training": in none of the numbers above


class HomeProgress(Schema):
    """A sport that has a word on the page "Progress"."""

    sport: Sport
    words: str  # "Faster than a year ago."


class HomeCardKey(StrEnum):
    """The cards he can have on Home: ``codes.HOME_CARD_KEYS``, in its order (a test holds the two equal)."""

    RIDE = "ride"
    RUN = "run"
    SWIM = "swim"
    WALK_HIKE = "walk_hike"
    SKI = "ski"
    ROW = "row"
    MULTISPORT = "multisport"
    STRENGTH = "strength"
    WEIGHT = "weight"
    SLEEP = "sleep"


class HomeMeasure(StrEnum):
    """What a sport's card counts: its distance, or the time of a sport whose workouts have none."""

    DISTANCE = "distance"
    MOVING_TIME = "moving_time"


class HomeCardWeek(Schema):
    start: date  # its Monday
    workouts: int  # those that count, pending ones included
    pending: int  # those without numbers yet: they add nothing below
    distance_m: float
    moving_s: int


class HomeCardYear(Schema):
    year: int
    through: date  # today; for last year, the same day of it
    workouts: int
    distance_m: float
    moving_s: int


class HomeSportCard(Schema):
    sport: Sport
    measure: HomeMeasure
    weeks: list[HomeCardWeek]  # the last 12, oldest first: the last one is this week
    this_year: HomeCardYear
    last_year: HomeCardYear
    latest: Workout  # its newest workout that counts


class HomeWeightCard(Schema):
    day: date  # of the last weight
    kilograms: float
    four_weeks: WeightChange | None  # as on the page Weight: how much the smoothed weight changed
    twelve_weeks: WeightChange | None  # None: no weight around then


class HomeCard(Schema):
    """One of the three is there: ``weight`` and ``sleep`` for those keys, ``sport`` for every other one."""

    key: HomeCardKey
    sport: HomeSportCard | None
    weight: HomeWeightCard | None
    sleep: SleepLatest | None  # the last night there is, as on the page Sleep


class HomeCardChoice(Schema):
    """A card he can have (there is data for it), or has."""

    key: HomeCardKey
    shown: bool


class HomeSuggestion(Schema):
    key: HomeCardKey
    show: bool  # to show this card; False: to hide it
    count: int  # to show: how many of ``of_weeks`` weeks have a workout, or the days with a weight or a night
    of_weeks: int


class HomeCards(Schema):
    cards: list[HomeCard]  # in the order he added them
    choices: list[HomeCardChoice]
    suggestion: HomeSuggestion | None  # at most one at a time


class HomeCardIn(Schema):
    model_config = ConfigDict(extra="forbid", strict=True)

    shown: bool


class HomeMilestone(Schema):
    """A round number reached in the days of ``Home.records_days`` (all: ``GET records/milestones``)."""

    sport: Sport | None  # null: all sports together
    measure: MilestoneMeasure
    goal: int  # a count, metres or seconds
    name: MilestoneName | None
    day: date
    workout_id: int


class Home(Schema):
    """The first page: this week, fitness, the latest workouts, new records, the streak, what needs a look."""

    today: date
    week: HomeWeek
    fitness: FitnessChart  # all sports, the last 6 weeks: the numbers of ``GET fitness``
    latest: list[Workout]  # newest first, at most 5
    records_days: int  # how many days ``records`` goes back, today included
    records: list[HomeRecordWorkout]  # at most 4; those that beat an earlier record first, newest first
    records_more: int  # how many workouts with records of those days are not listed
    milestones: list[HomeMilestone]  # of those days too: one a ladder, at most 3, the most telling first
    streak_weeks: StreakDays  # the current streak of weeks, as ``GET streaks`` says it
    this_week_counts: bool  # this week is in it already
    days: list[HomeDay]  # four whole weeks, Monday to Sunday, oldest first: days after today too
    cards: HomeCards  # what he chose to have on Home, and what the app suggests
    progress: list[HomeProgress]  # the sports that have a word now, the most trained first; mostly none
    records_to_check: int  # workouts under "Check these records" on the records page
    sync_failing: bool  # the Garmin sync has failed for more than a day (Settings says why)
    # Whether last night is there, as on the page Sleep. With ``look``, the open page sends ``POST
    # sleep/look``.
    sleep: SleepNow
    # The fetches from Withings have failed for more than a day, or some of its weights or nights can't be
    # read (Settings says why).
    withings_failing: bool
    pending: bool  # something that will change these numbers waits for the worker
    outdated: bool  # rows of other settings or another engine version: the next update works them out again
