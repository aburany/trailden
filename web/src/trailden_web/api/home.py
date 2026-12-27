"""``GET home``: the first page in one answer (``training/home_read.py``), bounded, with a fixed number of
queries. Every number is the one its own page shows (Calendar, Fitness, Records): the same readers.

The threshold suggestions are not in it: working them out reads every workout's curves (about as long as the
rest of this answer together), so the page asks for them after it has loaded (``GET thresholds/offers``)."""

from __future__ import annotations

from django.http import HttpRequest
from ninja import Router

from trailden_web import clock
from trailden_web.api.core import as_known, athlete, log_unknown
from trailden_web.api.fitness import chart_answer
from trailden_web.api.records import streak_of
from trailden_web.api.schemas import FitnessScope, Sport, responses
from trailden_web.api.schemas_home import (
    Home,
    HomeDay,
    HomeProgress,
    HomeRecord,
    HomeRecordWorkout,
    HomeSportWeek,
    HomeUsualWeek,
    HomeWeek,
)
from trailden_web.api.workout import unit_of
from trailden_web.api.workouts import workout_of
from trailden_web.training import home_read
from trailden_web.training.records_read import SetRecord

router = Router(tags=["home"])


@router.get("/home", operation_id="home", response=responses(Home))
def home(request: HttpRequest) -> Home:
    """This week next to the usual one, fitness, the latest workouts, the records of the last 30 days, the
    streak, the sports with a word on the page Progress, and how many records need a look."""
    found = home_read.home(athlete(request), now=clock.now())
    # A sport the contract no longer names (rows of an older engine) is left out, and logged.
    records = [(r, known) for r in found.records
               if (known := as_known(Sport, r.records[0].record.entry.family)) is not None]
    sports = [(s, known) for s in found.week.sports if (known := as_known(Sport, s.sport)) is not None]
    better = [(known, words) for family, words in found.progress
              if (known := as_known(Sport, family)) is not None]
    log_unknown("home", "sport", len(found.records) + len(found.week.sports) + len(found.progress)
                - len(records) - len(sports) - len(better))
    streak = found.streaks.streaks
    return Home(
        today=found.today, week=_week(found.week, sports),
        fitness=chart_answer("home", FitnessScope.ALL, found.fitness),
        latest=[workout_of(w) for w in found.latest],
        records_days=home_read.RECORD_DAYS,
        records=[HomeRecordWorkout(workout=workout_of(r.workout), best=_record(r.records[0], sport),
                                   others=len(r.records) - 1, to_check=r.to_check) for r, sport in records],
        records_more=found.records_more,
        streak_weeks=streak_of(streak.weeks_current), this_week_counts=streak.this_week_counts,
        days=[HomeDay(day=d.day, workouts=d.workouts, pending=d.pending, counts=d.counts,
                      not_training=d.not_training)
              for d in found.squares],
        progress=[HomeProgress(sport=known, words=words) for known, words in better],
        records_to_check=found.records_to_check, sync_failing=found.sync_failing,
        withings_failing=found.withings_failing,
        pending=found.pending, outdated=found.outdated)


def _week(week: home_read.Week, sports: list[tuple[home_read.SportWeek, Sport]]) -> HomeWeek:
    totals, usual = week.totals, week.usual
    return HomeWeek(
        start=week.start, through=week.through, workouts=totals.workouts, pending=totals.pending,
        distance_m=totals.distance_m, moving_s=totals.moving_s, load_points=totals.load_points,
        not_training=totals.not_training,
        sports=[HomeSportWeek(sport=known, workouts=s.workouts, distance_m=s.distance_m,
                              usual_distance_m=s.usual_distance_m) for s, known in sports],
        weeks=week.weeks, weeks_needed=home_read.USUAL_WEEKS_MIN,
        usual=None if usual is None else HomeUsualWeek(
            workouts=usual.workouts, moving_s=usual.moving_s, load_points=usual.load_points,
            pending=usual.pending))


def _record(found: SetRecord, sport: Sport) -> HomeRecord:
    entry, before, compared = found.record.entry, found.before, found.compared
    return HomeRecord(
        sport=sport, effort=entry.effort, value=entry.value, unit=unit_of(entry.effort),
        race_clock_s=entry.race_s, day=entry.day,
        before_value=None if before is None else before.entry.value,
        before_race_clock_s=None if before is None else before.entry.race_s,
        before_day=None if before is None else before.entry.day,
        compared_value=None if compared is None else compared[0],
        compared_before=None if compared is None else compared[1])
