"""``GET home``: the first page in one answer (``training/home_read.py``), bounded, with a fixed number of
queries. Every number is the one its own page shows (Calendar, Fitness, Records): the same readers.

The threshold suggestions are not in it: working them out reads every workout's curves (about as long as the
rest of this answer together), so the page asks for them after it has loaded (``GET thresholds/offers``).

**His cards** (``training/home_cards.py``) are in the same answer. Two calls write, both safe to repeat, and
both answer whether the card is shown now (the page then asks for Home again, for its numbers):

- ``PUT home/cards/{key}``: shows or hides a card.
- ``POST home/suggestions/{key}/not-now``: nothing is suggested about that card for 90 days.

A key the app doesn't know is a ``404``."""

from __future__ import annotations

from django.http import HttpRequest
from ninja import Router

from trailden_engine.fitness import family_of
from trailden_web import clock
from trailden_web.api.core import NOT_FOUND, ApiError, as_known, athlete, log_unknown
from trailden_web.api.fitness import chart_answer
from trailden_web.api.records import streak_of
from trailden_web.api.schemas import FitnessScope, MilestoneMeasure, MilestoneName, Sport, responses
from trailden_web.api.schemas_home import (
    Home,
    HomeCard,
    HomeCardChoice,
    HomeCardIn,
    HomeCardKey,
    HomeCards,
    HomeCardWeek,
    HomeCardYear,
    HomeDay,
    HomeMeasure,
    HomeMilestone,
    HomeProgress,
    HomeRecord,
    HomeRecordWorkout,
    HomeSportCard,
    HomeSportWeek,
    HomeSuggestion,
    HomeUsualWeek,
    HomeWeek,
    HomeWeightCard,
)
from trailden_web.api.sleep import latest_of, now_of
from trailden_web.api.weight import change_of
from trailden_web.api.workout import unit_of
from trailden_web.api.workouts import workout_of
from trailden_web.training import home_cards, home_read
from trailden_web.training.records_read import ReachedStep, SetRecord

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
    steps = [_milestone(step) for step in found.milestones]
    log_unknown("home", "sport", len(found.records) + len(found.week.sports) + len(found.progress)
                + len(steps) - len(records) - len(sports) - len(better) - sum(s is not None for s in steps))
    streak = found.streaks.streaks
    return Home(
        today=found.today, week=_week(found.week, sports),
        fitness=chart_answer("home", FitnessScope.ALL, found.fitness),
        latest=[workout_of(w) for w in found.latest],
        records_days=home_read.RECORD_DAYS,
        records=[HomeRecordWorkout(workout=workout_of(r.workout), best=_record(r.records[0], sport),
                                   others=len(r.records) - 1, to_check=r.to_check) for r, sport in records],
        records_more=found.records_more, milestones=[step for step in steps if step is not None],
        streak_weeks=streak_of(streak.weeks_current), this_week_counts=streak.this_week_counts,
        days=[HomeDay(day=d.day, workouts=d.workouts, pending=d.pending, counts=d.counts,
                      not_training=d.not_training)
              for d in found.squares],
        cards=_cards(found.cards),
        progress=[HomeProgress(sport=known, words=words) for known, words in better],
        records_to_check=found.records_to_check, sync_failing=found.sync_failing,
        withings_failing=found.withings_failing, sleep=now_of(found.sleep),
        pending=found.pending, outdated=found.outdated)


def _milestone(found: ReachedStep) -> HomeMilestone | None:
    """None: a sport the contract no longer names."""
    family = family_of(found.scope)
    sport = None if family is None else as_known(Sport, family)
    if family is not None and sport is None:
        return None
    return HomeMilestone(sport=sport, measure=MilestoneMeasure(found.measure), goal=found.step.goal,
                         name=None if found.name is None else MilestoneName(found.name), day=found.step.day,
                         workout_id=found.activity_id)


@router.put("/home/cards/{key}", operation_id="set_home_card", response=responses(HomeCardChoice, 404, 422))
def set_home_card(request: HttpRequest, key: str, body: HomeCardIn) -> HomeCardChoice:
    """Shows a card on Home (after the ones already there), or hides it. Asked again it changes nothing."""
    who, known = athlete(request), _key(key)
    home_cards.set_card(who, known.value, body.shown, now=clock.now())
    return HomeCardChoice(key=known, shown=body.shown)


@router.post("/home/suggestions/{key}/not-now", operation_id="home_not_now",
             response=responses(HomeCardChoice, 404))
def home_not_now(request: HttpRequest, key: str) -> HomeCardChoice:
    """"Not now" to the suggestion about a card: none about it for 90 days from now. The card stays as it
    is."""
    who, known = athlete(request), _key(key)
    home_cards.not_now(who, known.value, now=clock.now())
    return HomeCardChoice(key=known, shown=home_cards.is_shown(who, known.value))


def _key(text: str) -> HomeCardKey:
    """The card's key, or a 404: like any address that isn't there."""
    known = as_known(HomeCardKey, text)
    if known is None:
        raise ApiError(404, NOT_FOUND)
    return known


def _cards(found: home_cards.Cards) -> HomeCards:
    cards = []
    for one in found.cards:
        if isinstance(one, home_cards.WeightCard):
            cards.append(HomeCard(key=HomeCardKey.WEIGHT, sport=None, sleep=None, weight=HomeWeightCard(
                day=one.day, kilograms=one.kilograms, four_weeks=change_of(one.four_weeks),
                twelve_weeks=change_of(one.twelve_weeks))))
        elif isinstance(one, home_cards.SleepCard):
            cards.append(HomeCard(key=HomeCardKey.SLEEP, sport=None, weight=None,
                                  sleep=latest_of(one.of.night, one.of.usual, one.of.remark)))
        else:
            cards.append(HomeCard(key=HomeCardKey(one.sport), weight=None, sleep=None, sport=HomeSportCard(
                sport=Sport(one.sport), measure=HomeMeasure(one.measure),
                weeks=[HomeCardWeek(start=start, workouts=w.workouts, pending=w.pending,
                                    distance_m=w.distance_m, moving_s=w.moving_s) for start, w in one.weeks],
                this_year=_year(one.this_year), last_year=_year(one.last_year),
                latest=workout_of(one.latest))))
    about = found.suggestion
    return HomeCards(
        cards=cards,
        choices=[HomeCardChoice(key=HomeCardKey(key), shown=shown) for key, shown in found.choices],
        suggestion=None if about is None else HomeSuggestion(
            key=HomeCardKey(about.key), show=about.show, count=about.count,
            of_weeks=home_cards.ROUTINE_WEEKS))


def _year(found: home_cards.YearSoFar) -> HomeCardYear:
    return HomeCardYear(year=found.year, through=found.through, workouts=found.workouts,
                        distance_m=found.distance_m, moving_s=found.moving_s)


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
