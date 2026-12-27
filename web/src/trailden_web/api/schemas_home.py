"""The shape of ``GET home`` (the rules for every shape: ``schemas.py``)."""

from __future__ import annotations

from datetime import date

from ninja import Schema

from trailden_web.api.schemas import FitnessChart, RecordUnit, Sport, StreakDays, Workout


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


class Home(Schema):
    """The first page: this week, fitness, the latest workouts, new records, the streak, what needs a look."""

    today: date
    week: HomeWeek
    fitness: FitnessChart  # all sports, the last 6 weeks: the numbers of ``GET fitness``
    latest: list[Workout]  # newest first, at most 5
    records_days: int  # how many days ``records`` goes back, today included
    records: list[HomeRecordWorkout]  # at most 4; those that beat an earlier record first, newest first
    records_more: int  # how many workouts with records of those days are not listed
    streak_weeks: StreakDays  # the current streak of weeks, as ``GET streaks`` says it
    this_week_counts: bool  # this week is in it already
    days: list[HomeDay]  # four whole weeks, Monday to Sunday, oldest first: days after today too
    progress: list[HomeProgress]  # the sports that have a word now, the most trained first; mostly none
    records_to_check: int  # workouts under "Check these records" on the records page
    sync_failing: bool  # the Garmin sync has failed for more than a day (Settings says why)
    withings_failing: bool  # the fetches from Withings have failed for more than a day (Settings says why)
    pending: bool  # something that will change these numbers waits for the worker
    outdated: bool  # rows of other settings or another engine version: the next update works them out again
