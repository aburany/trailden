"""The records page's calls (step 7c, phase B), over ``training/records_read.py`` only:

- ``GET records`` (``records``): each sport's records, all-time or in one year: for every effort today's best
  three, each with its day and its workout's id (a page links to it), and whether it is new; and which sports
  have records of which years (a page's choices). A pool swim's distance entry has two clocks: ``value`` is
  its swim time (the rests at the wall left out), ``race_clock_s`` the race clock's time for the same distance
  (the rests in; null when the file doesn't say when its lengths were swum, and for every other entry).
- ``GET records/new`` (``records_new``): the entries announced as new in the last 7 days, newest first.
- ``GET records/check`` (``records_check``, swim records fix part 2): the all-time swim record holders that
  look wrong (``records_read.records_check``: why, and the records each holds with the next best), and the
  workouts he left out of the records, any sport. A call of its own, not a part of ``records``: it is
  all-time and swims only whatever the sport and year asked for there, and the page asks for it again alone
  after the switch.
- ``GET records/milestones`` (``records_milestones``): the round numbers reached, of all sports together and
  of each sport (every step with its day and its workout's id), the next ones, the Eddington numbers, and each
  sport's best month and year. No parameter: all of it comes from the same rows, and the page picks the sport.
- ``GET streaks`` (``streaks``): the current and the longest streaks of days and of weeks, for the athlete's
  today.
- ``GET totals`` (``totals``): the last weeks, months or years up to the athlete's today (and the next one
  when a trip east dates a workout there already), all sports or one, every period listed (one without a
  workout as zeros: the server says which periods there are, so a page does no day arithmetic). At most
  ``TOTALS_MAX`` periods (and that next one). With ``skip``, the periods before those (page fixes, S5).

Every answer says ``pending`` and ``outdated`` (``records_read.Freshness``). "Now" and "today" are the one
clock's. A year is a query parameter, never part of the path; nothing sent comes back in an error or a log.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from django.http import HttpRequest
from ninja import Field, Router

from trailden_engine.fitness import family_of
from trailden_engine.records import PERIOD_ALL, Bests, Eddington, MilestoneLadder, Streak
from trailden_engine.records import BestPeriod as EngineBestPeriod
from trailden_engine.records.history import YEAR_PREFIX
from trailden_engine.records.milestones import goal_name
from trailden_web import clock
from trailden_web.api import schemas
from trailden_web.api.core import as_known, athlete, log_unknown
from trailden_web.api.schemas import (
    CheckedRecord,
    CheckReason,
    EffortRecords,
    FitnessScope,
    LeftOutWorkout,
    MilestoneMeasure,
    MilestoneName,
    Milestones,
    NewRecord,
    NewRecords,
    NextMilestone,
    PeriodTotals,
    RecordRow,
    Records,
    RecordsCheck,
    Sport,
    SportMilestones,
    SportRecords,
    SportYears,
    StreakDays,
    Streaks,
    SuspectWorkout,
    Totals,
    TotalsPeriod,
    responses,
)
from trailden_web.api.workout import unit_of
from trailden_web.training import days, records_read

# The years a records list may be asked for: as the calendar's (api/workouts.py).
YEAR_MIN, YEAR_MAX = 1900, 9998
# The most periods one totals answer lists: 1000 weeks are 19 years. Measured on ten made-up years (web
# README, "The records page"): the cost is the history's workouts, the answer one row a period.
TOTALS_MAX = 1000
NEW_MAX = records_read.NEW_LIMIT  # 50
# The furthest back a page of totals may start, in periods: 10,000 weeks are 191 years.
TOTALS_SKIP_MAX = records_read.SKIP_MAX

router = Router(tags=["records"])


def _year(period: str) -> int | None:
    return None if period == PERIOD_ALL else int(period.removeprefix(YEAR_PREFIX))


def _row(record: records_read.Record, now: datetime) -> RecordRow:
    entry = record.entry
    return RecordRow(rank_now=entry.rank_now, rank_at_time=entry.rank_at_time, value=entry.value,
                     unit=unit_of(entry.effort), race_clock_s=entry.race_s, day=entry.day,
                     workout_id=record.activity_id, new=records_read.is_new(record, now))


@router.get("/records", operation_id="records", response=responses(Records, 422))
def records(request: HttpRequest, sport: Sport | None = None,
            year: Annotated[int, Field(ge=YEAR_MIN, le=YEAR_MAX)] | None = None) -> Records:
    """The records of ``sport`` (none: every sport that has some), all-time or in ``year`` (1900 to 9998)."""
    who = athlete(request)
    now = clock.now()
    if sport is None:
        found, fresh = records_read.records_by_family(who, year)
    else:
        one = records_read.family_records(who, sport.value, year)
        found, fresh = ((one,) if one.efforts else ()), one.freshness
    # A sport the contract no longer names (rows of an older engine) is left out, and logged (review of 7c,
    # C3). The reader names the engine's families only, so this holds for the contract's enum too.
    sports = [(listed, known) for listed in found if (known := as_known(Sport, listed.family)) is not None]
    years = [(item, known) for item in records_read.record_years(who)
             if (known := as_known(Sport, item.family)) is not None]
    log_unknown("records", "sport", len(found) - len(sports))
    return Records(
        sport=sport, year=year,
        sports=[SportRecords(sport=known, efforts=[
            EffortRecords(effort=effort.effort, entries=[_row(r, now) for r in effort.records])
            for effort in listed.efforts]) for listed, known in sports],
        index=[SportYears(sport=known, years=list(item.years)) for item, known in years],
        pending=fresh.pending, outdated=fresh.outdated)


@router.get("/records/new", operation_id="records_new", response=responses(NewRecords, 422))
def records_new(request: HttpRequest,
                limit: Annotated[int, Field(ge=1, le=NEW_MAX)] = NEW_MAX) -> NewRecords:
    """The entries announced as new, found in the last 7 days, newest first (at most ``limit``)."""
    found = records_read.new_entries(athlete(request), limit=limit, now=clock.now())
    named = [(r, known) for r in found.records if (known := as_known(Sport, r.entry.family)) is not None]
    log_unknown("records_new", "sport", len(found.records) - len(named))
    return NewRecords(
        since=found.since,
        records=[NewRecord(sport=known, effort=r.entry.effort, year=_year(r.entry.period),
                           rank_at_time=r.entry.rank_at_time, rank_now=r.entry.rank_now, value=r.entry.value,
                           unit=unit_of(r.entry.effort), race_clock_s=r.entry.race_s, day=r.entry.day,
                           workout_id=r.activity_id, found_at=r.found_at) for r, known in named],
        pending=found.freshness.pending, outdated=found.freshness.outdated)


@router.get("/records/check", operation_id="records_check", response=responses(RecordsCheck))
def records_check(request: HttpRequest) -> RecordsCheck:
    """The check of the records: the holders that look wrong, newest first, and the workouts left out."""
    found = records_read.records_check(athlete(request))
    suspects = [(s, known) for s in found.suspects if (known := as_known(Sport, s.family)) is not None]
    left_out = [(w, known) for w in found.left_out if (known := as_known(Sport, w.family)) is not None]
    log_unknown("records_check", "sport", len(found.suspects) + len(found.left_out) - len(suspects)
                - len(left_out))
    return RecordsCheck(
        sports=[Sport(family) for family in records_read.CHECKED_FAMILIES],
        suspects=[SuspectWorkout(
            workout_id=s.activity_id, sport=known, day=s.day, reasons=[CheckReason(r) for r in s.reasons],
            records=[CheckedRecord(effort=r.record.entry.effort, place=r.place, value=r.record.entry.value,
                                   unit=unit_of(r.record.entry.effort), race_clock_s=r.record.entry.race_s,
                                   next_value=r.next_value, next_race_clock_s=r.next_race_s,
                                   reasons=[CheckReason(reason) for reason in r.reasons]) for r in s.records])
            for s, known in suspects],
        left_out=[LeftOutWorkout(workout_id=w.activity_id, sport=known, day=w.day) for w, known in left_out],
        pending=found.freshness.pending, outdated=found.freshness.outdated)


def _name(measure: str, goal: int) -> MilestoneName | None:
    name = goal_name(measure, goal)
    return None if name is None else MilestoneName(name)


def _ladder(found: MilestoneLadder) -> schemas.MilestoneLadder:
    following = None
    if found.next_goal is not None and found.missing is not None:
        following = NextMilestone(goal=found.next_goal, name=_name(found.measure, found.next_goal),
                                  missing=found.missing)
    return schemas.MilestoneLadder(
        measure=MilestoneMeasure(found.measure), total=found.total, next=following,
        steps=[schemas.MilestoneStep(goal=s.goal, name=_name(found.measure, s.goal), day=s.day,
                                     workout_id=s.ref) for s in found.steps])


def _eddington(found: Eddington | None) -> schemas.EddingtonNumber | None:
    return None if found is None else schemas.EddingtonNumber(number=found.number, unit_m=found.unit_m,
                                                              days_missing=found.days_missing)


def _best(found: Bests | None) -> schemas.BestPeriods | None:
    if found is None:
        return None

    def period(one: EngineBestPeriod) -> schemas.BestPeriod:
        return schemas.BestPeriod(first_day=one.first_day, value=one.value)

    return schemas.BestPeriods(measure=MilestoneMeasure(found.measure), month=period(found.month),
                               year=period(found.year), this_month=period(found.this_month),
                               this_year=period(found.this_year))


@router.get("/records/milestones", operation_id="records_milestones", response=responses(Milestones))
def records_milestones(request: HttpRequest) -> Milestones:
    """What the training adds up to: the round numbers reached and the next ones, the Eddington numbers, and
    each sport's best month and year, with this month and this year."""
    found = records_read.milestones(athlete(request), now=clock.now())
    listed = []
    for one in found.milestones.sports:
        family = family_of(one.scope)
        sport = None if family is None else as_known(Sport, family)
        if family is not None and sport is None:
            continue
        listed.append(SportMilestones(sport=sport, ladders=[_ladder(ladder) for ladder in one.ladders],
                                      eddington=_eddington(one.eddington), best=_best(one.bests)))
    log_unknown("records_milestones", "sport", len(found.milestones.sports) - len(listed))
    return Milestones(today=found.milestones.today, sports=listed, pending=found.freshness.pending,
                      outdated=found.freshness.outdated)


def streak_of(found: Streak) -> StreakDays:
    return StreakDays(length=found.length, first_day=found.first_day, last_day=found.last_day)


@router.get("/streaks", operation_id="streaks", response=responses(Streaks))
def streaks(request: HttpRequest) -> Streaks:
    found = records_read.streaks(athlete(request), now=clock.now())
    s = found.streaks
    return Streaks(today=s.today, days_current=streak_of(s.days_current),
                   days_longest=streak_of(s.days_longest),
                   weeks_current=streak_of(s.weeks_current), weeks_longest=streak_of(s.weeks_longest),
                   today_counts=s.today_counts, this_week_counts=s.this_week_counts,
                   pending=found.freshness.pending, outdated=found.freshness.outdated)


@router.get("/totals", operation_id="totals", response=responses(Totals, 422))
def totals(request: HttpRequest, period: TotalsPeriod,
           count: Annotated[int, Field(ge=1, le=TOTALS_MAX)] = 12,
           scope: FitnessScope = FitnessScope.ALL,
           skip: Annotated[int, Field(ge=0, le=TOTALS_SKIP_MAX)] = 0) -> Totals:
    """The totals of the last ``count`` weeks, months or years up to the athlete's today (at most 1000), and
    of the one after it when a workout is dated there already (a trip east; ``records_read.recent_totals``),
    all sports or one, oldest first; every period is listed, one without a workout as zeros. ``skip``: the
    ``count`` periods before the last ``skip`` ones (at most 10,000; a page goes back 12 at a time)."""
    who = athlete(request)
    today = clock.today_in(days.home_zone_of(who))
    starts, found = records_read.recent_totals(who, period.value, today, count, scope.value,
                                               skip=skip)
    by_start = {t.first_day: t for t in found.totals}
    rows = []
    for first_day in starts:
        t = by_start.get(first_day)
        rows.append(PeriodTotals(first_day=first_day, workouts=0, distance_m=0.0, moving_s=0, climb_m=0.0,
                                 load_points=0.0, without_points=0) if t is None else PeriodTotals(
            first_day=first_day, workouts=t.count, distance_m=t.distance_m, moving_s=t.moving_s,
            climb_m=t.climb_m, load_points=t.points, without_points=t.without_points))
    return Totals(period=period, scope=scope, today=today, totals=rows, pending=found.freshness.pending,
                  outdated=found.freshness.outdated)
