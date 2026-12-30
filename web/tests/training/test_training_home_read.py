"""What Home reads (``home_read.home``): this week and the usual one, the latest workouts, the records of the
last 30 days with the one before each, the days, and a history that is short, empty or not worked out yet. The
workouts are planted (``training_helpers``); every number expected here is worked out by hand from the plan.
Every value is made up.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_training_records_check import lengths_swim, old_swim, stored
from training_helpers import T0, Planted, days, plant_workouts

from trailden_engine.records import PERIOD_ALL, RecordEntry
from trailden_engine.records.history import KEY_LENGTH
from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, home_read, records_read
from trailden_web.training.models import Activity, ActivityEdit, ActivityLoad, BestEffort
from trailden_web.training.records_read import Record, SetRecord

MONDAY = date(2026, 3, 2)  # the first day planted
THURSDAY = MONDAY + timedelta(days=8 * 7 + 3)  # the ninth week's Thursday: 30 April


def at(day: date, hour: int = 18) -> datetime:
    return datetime.combine(day, time(hour), tzinfo=UTC)


def nine_weeks() -> list[Planted]:
    """Eight full weeks and the start of a ninth. Each full week n (0 to 7): a run on Tuesday of (n + 1) km in
    10 * (n + 1) minutes for 10 * (n + 1) points, and a long ride on Saturday, which is after Thursday. Only
    weeks 6 and 7 have a swim, on Wednesday. This week: a run of 5 km on Monday, a ride of 30 km
    today. His first workout is a week before them all (a walk), so all eight are full weeks."""
    found: list[Planted] = [(-7, "walk_hike", 5.0, 3000.0, 1800, 5.0)]
    for n in range(8):
        found.append((7 * n + 1, "run", 10.0 * (n + 1), 1000.0 * (n + 1), 600 * (n + 1), 10.0))
        found.append((7 * n + 5, "ride", 100.0, 80_000.0, 10_000, 500.0))
        if n >= 6:
            found.append((7 * n + 2, "swim", 20.0, 1500.0, 1800, 0.0))
    found.append((56, "run", 33.0, 5000.0, 1500, 12.0))
    found.append((59, "ride", 44.0, 30_000.0, 3600, 100.0))
    return found


@pytest.mark.django_db
def test_this_week_next_to_the_usual_one_up_to_the_same_weekday(athlete: Athlete) -> None:
    plant_workouts(athlete, MONDAY, nine_weeks())
    week = home_read.home(athlete, now=at(THURSDAY)).week
    assert (week.start, week.through, week.weeks) == (THURSDAY - timedelta(days=3), THURSDAY, 8)
    assert (week.totals.workouts, week.totals.moving_s, week.totals.load_points) == (2, 5100, 77.0)
    # By hand: up to Thursday the weeks have 1, 1, 1, 1, 1, 1, 2, 2 workouts; 10, 20, 30, 40, 50, 60 and then
    # 70 + 20 and 80 + 20 points; 600 to 3600 s and then 4200 + 1800 and 4800 + 1800. The Saturday rides are
    # never in it.
    assert week.usual == home_read.UsualWeek(workouts=1.0, moving_s=2700.0, load_points=45.0, pending=0)
    assert [(s.sport, s.workouts, s.distance_m, s.usual_distance_m) for s in week.sports] == [
        ("ride", 1, 30_000.0, 0.0), ("run", 1, 5000.0, 4500.0)]  # the swim: none now, and none usually


@pytest.mark.django_db
def test_on_a_sunday_the_whole_weeks_are_compared(athlete: Athlete) -> None:
    plant_workouts(athlete, MONDAY, nine_weeks())
    week = home_read.home(athlete, now=at(MONDAY + timedelta(days=62))).week
    assert week.usual is not None  # 110, 120 ... 160 points, then 190 and 200: the middle two are 140 and 150
    assert (week.usual.workouts, week.usual.load_points) == (2.0, 145.0)
    assert {s.sport: s.usual_distance_m for s in week.sports} == {"ride": 80_000.0, "run": 4500.0}


@pytest.mark.django_db
def test_a_new_week_without_a_workout_still_shows_the_usual_one(athlete: Athlete) -> None:
    plant_workouts(athlete, MONDAY, nine_weeks()[:-2])
    found = home_read.home(athlete, now=at(MONDAY + timedelta(days=57)))  # the ninth week's Tuesday
    assert (found.week.totals.workouts, found.week.totals.moving_s) == (0, 0)
    assert [(s.sport, s.distance_m, s.usual_distance_m) for s in found.week.sports] == [("run", 0.0, 4500.0)]


@pytest.mark.django_db
@pytest.mark.parametrize(("first", "weeks"), [
    (MONDAY + timedelta(days=5 * 7), 3),  # a Monday: that week counts
    (MONDAY + timedelta(days=5 * 7 + 1), 2),  # a Tuesday: the week he began in is not a full one
])
def test_weeks_before_the_first_workout_dont_count(athlete: Athlete, first: date, weeks: int) -> None:
    plant_workouts(athlete, first, [(0, "run", 10.0, 1000.0, 600, 0.0)])
    week = home_read.home(athlete, now=at(THURSDAY)).week
    assert week.weeks == weeks
    # A week off counts as 0: of 1000 m, nothing and nothing, the middle is 0. Two weeks are no "usual".
    assert week.usual == (home_read.UsualWeek(0.0, 0.0, 0.0, 0) if weeks == 3 else None)
    assert week.sports == ()


@pytest.mark.django_db
def test_a_workout_dated_tomorrow_is_in_this_week_as_in_the_calendar(athlete: Athlete) -> None:
    """A trip east: 23:30 UTC on Thursday is Friday there, while it is still 21:00 on Thursday at home."""
    plant_workouts(athlete, MONDAY, nine_weeks())
    ahead = Activity.objects.of(athlete).order_by("-start_time")[0]
    ahead.start_time, ahead.utc_offset_min = at(THURSDAY, 17), 600
    ahead.save()
    BestEffort.objects.of(athlete).filter(activity=ahead).update(start=at(THURSDAY, 17), utc_offset_min=600)
    found = home_read.home(athlete, now=at(THURSDAY, 19))
    assert found.latest[0].day == THURSDAY + timedelta(days=1)
    assert (found.today, found.week.through) == (THURSDAY, THURSDAY + timedelta(days=1))
    assert found.week.totals.workouts == 2
    assert found.fitness.last == THURSDAY + timedelta(days=1)


def no_training(athlete: Athlete, *ids: int) -> None:
    for pk in ids:
        ActivityEdit.objects.create(athlete=athlete, activity_id=pk, not_training=True)


@pytest.mark.django_db
def test_the_usual_week_leaves_out_what_is_no_training(athlete: Athlete) -> None:
    """The Saturday rides of six of the eight weeks marked: the usual ride is 0 km, and the week's other usual
    numbers are the runs' (110 to 160 points less 100, and 190 and 200)."""
    ids = plant_workouts(athlete, MONDAY, nine_weeks())
    no_training(athlete, *(pk for pk, (n, _) in ids.items() if n in {7 * week + 5 for week in range(6)}))
    week = home_read.home(athlete, now=at(MONDAY + timedelta(days=62))).week
    assert week.usual is not None
    assert (week.usual.workouts, week.usual.load_points) == (1.0, 45.0)
    assert {s.sport: s.usual_distance_m for s in week.sports} == {"ride": 0.0, "run": 4500.0}


@pytest.mark.django_db
def test_one_dated_tomorrow_that_is_no_training_moves_no_day(athlete: Athlete) -> None:
    """The trip east again, marked: the week and the chart end today, as if it wasn't there."""
    plant_workouts(athlete, MONDAY, nine_weeks())
    ahead = Activity.objects.of(athlete).order_by("-start_time")[0]
    ahead.start_time, ahead.utc_offset_min = at(THURSDAY, 17), 600
    ahead.save()
    BestEffort.objects.of(athlete).filter(activity=ahead).update(start=at(THURSDAY, 17), utc_offset_min=600)
    no_training(athlete, ahead.pk)
    found = home_read.home(athlete, now=at(THURSDAY, 19))
    assert found.latest[0].day == THURSDAY + timedelta(days=1)  # shown
    assert (found.week.through, found.fitness.last) == (THURSDAY, THURSDAY)
    assert (found.week.totals.workouts, found.week.totals.not_training) == (1, 1)


@pytest.mark.django_db
def test_workouts_without_numbers_are_counted_apart(athlete: Athlete) -> None:
    ids = plant_workouts(athlete, MONDAY, nine_weeks())
    today_, last_tuesday = (next(pk for pk, (n, _) in ids.items() if n == day) for day in (59, 50))
    for pk in (today_, last_tuesday):
        ActivityLoad.objects.of(athlete).filter(activity_id=pk).delete()
        BestEffort.objects.of(athlete).filter(activity_id=pk).delete()
    found = home_read.home(athlete, now=at(THURSDAY))
    assert (found.week.totals.workouts, found.week.totals.pending, found.week.totals.moving_s) == (2, 1, 1500)
    assert found.week.usual is not None
    assert found.week.usual.pending == 1
    today = next(d for d in found.squares if d.day == THURSDAY)
    assert (today.workouts, today.pending, today.counts) == (1, 1, False)
    assert found.outdated  # rows are missing


@pytest.mark.django_db
def test_an_athlete_without_workouts(athlete: Athlete) -> None:
    found = home_read.home(athlete, now=at(THURSDAY))
    assert (found.latest, found.records, found.records_to_check) == ((), (), 0)
    assert (found.week.totals.workouts, found.week.sports) == (0, ())
    assert (found.week.weeks, found.week.usual) == (0, None)
    assert found.fitness.days == ()
    assert found.streaks.streaks.weeks_current.length == 0
    assert len(found.squares) == 28
    assert not any(d.workouts for d in found.squares)
    assert not found.pending
    assert not found.outdated


@pytest.mark.django_db
def test_the_latest_workouts_are_the_lists_first(athlete: Athlete, other_athlete: Athlete) -> None:
    plant_workouts(athlete, MONDAY, nine_weeks())
    plant_workouts(other_athlete, MONDAY, [(59, "run", 1.0, 99.0, 99, 0.0)])
    found = home_read.home(athlete, now=at(THURSDAY))
    assert found.latest == activities_read.page(athlete, 0, 5).items
    assert activities_read.first_day(athlete, home=UTC) == activities_read.overview(athlete).first_day == \
        MONDAY - timedelta(days=7)


@pytest.mark.django_db
def test_four_whole_weeks_of_days_with_the_streaks_rule(athlete: Athlete) -> None:
    short = (57, "walk_hike", 1.0, 300.0, 300, 0.0)  # five minutes: a workout, not a workout day
    plant_workouts(athlete, MONDAY, [*nine_weeks(), short])
    found = home_read.home(athlete, now=at(THURSDAY))
    assert [d.day for d in found.squares] == [MONDAY + timedelta(days=35 + n) for n in range(28)]
    assert [(d.day - MONDAY).days for d in found.squares if d.counts] == [
        36, 40, 43, 44, 47, 50, 51, 54, 56, 59]
    five = next(d for d in found.squares if d.day == MONDAY + timedelta(days=57))
    assert (five.workouts, five.moving_s, five.counts) == (1, 300, False)
    weeks = {d.day - timedelta(days=d.day.weekday()) for d in found.squares if d.counts}
    assert len(weeks) == 4
    assert found.streaks.streaks.weeks_current.length == 10


# --- the records of the last days ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_records_of_the_last_days_and_the_ones_before(athlete: Athlete) -> None:
    plant_workouts(athlete, MONDAY, [
        (0, "run", 10.0, 9000.0, 3000, 90.0), (10, "run", 10.0, 12_000.0, 2900, 80.0),
        (30, "run", 10.0, 11_000.0, 3900, 70.0),  # the longest time; 11 km is 2nd to the 12 km before it
        (58, "run", 10.0, 15_000.0, 3500, 60.0),  # the longest: 3 km more than the best before it
        (59, "ride", 10.0, 20_000.0, 3600, 0.0),  # the first ride: nothing before it
    ])
    since = THURSDAY - timedelta(days=29)
    found = {(r.record.entry.family, r.record.entry.effort): r
             for r in records_read.records_since(athlete, since)}
    longest = found[("run", "longest:distance")]
    assert (longest.record.entry.value, longest.compared) == (15_000.0, (15_000.0, 12_000.0))
    assert longest.before is not None
    assert longest.before.entry.day == MONDAY + timedelta(days=10)
    first = found[("ride", "longest:distance")]
    assert (first.before, first.compared) == (None, None)
    # The climb of day 0 is older than the 30 days; the longest time is day 30's, exactly the first day in it.
    assert ("run", "most:climb") not in found
    assert found[("run", "longest:moving_time")].record.entry.day == since
    assert ("run", "longest:moving_time") not in {
        (r.record.entry.family, r.record.entry.effort)
        for r in records_read.records_since(athlete, since + timedelta(days=1))}
    # Newest day first, and the records page's own holders.
    listed = records_read.records_since(athlete, since)
    assert [r.record.entry.day for r in listed] == sorted((r.record.entry.day for r in listed), reverse=True)
    pages, _ = records_read.records_by_family(athlete)
    holders = {effort.records[0].entry.key for family in pages for effort in family.efforts}
    assert {r.record.entry.key for r in listed} <= holders


@pytest.mark.django_db
@pytest.mark.parametrize(("days_ago", "shown"), [(29, True), (30, False)])
def test_home_shows_the_records_of_30_days_today_included(athlete: Athlete, days_ago: int,
                                                          shown: bool) -> None:
    first = THURSDAY - timedelta(days=days_ago)
    plant_workouts(athlete, first, [(0, "run", 10.0, 9000.0, 3000, 90.0)])
    found = home_read.home(athlete, now=at(THURSDAY))
    assert (found.records_since, bool(found.records)) == (THURSDAY - timedelta(days=29), shown)


def codes(row: home_read.RecordWorkout) -> list[str]:
    return [r.record.entry.effort for r in row.records]


@pytest.mark.django_db
def test_a_workouts_records_are_one_row_the_most_telling_first(athlete: Athlete) -> None:
    """Three runs: the first sets every list, the second beats two of them, the third one, on its last day."""
    old, long_, climb = plant_workouts(athlete, THURSDAY - timedelta(days=40), [
        (0, "run", 10.0, 9000.0, 3000, 90.0), (20, "run", 10.0, 9500.0, 3600, 50.0),
        (40, "run", 10.0, 4000.0, 1500, 200.0)])
    found = home_read.home(athlete, now=at(THURSDAY))
    assert [(row.workout.id, codes(row)) for row in found.records] == [
        (climb, ["most:climb"]), (long_, ["longest:distance", "longest:moving_time"])]
    assert old not in {row.workout.id for row in found.records}
    assert (found.records_more, [row.to_check for row in found.records]) == (0, [False, False])


@pytest.mark.django_db
def test_a_record_that_beat_one_stands_before_first_ones_and_only_four_workouts_show(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """A swim's first records are newer than the runs': its row comes after theirs. Within a workout a beaten
    longest time comes before a first longest distance."""
    planted = plant_workouts(athlete, THURSDAY - timedelta(days=20), [
        (0, "run", 10.0, None, 3000, 90.0), (2, "walk_hike", 5.0, 3000.0, 1800, 5.0),
        (5, "run", 10.0, 9000.0, 3600, None),
        (10, "ride", 10.0, 20_000.0, 3000, None), (15, "swim", 10.0, 1000.0, 1500, None)])
    _, walk, run, ride, swim = planted
    found = home_read.home(athlete, now=at(THURSDAY))
    assert [row.workout.id for row in found.records] == [run, swim, ride, walk]
    assert codes(found.records[0]) == ["longest:moving_time", "longest:distance"]
    assert found.records_more == 0
    monkeypatch.setattr(home_read, "RECORD_WORKOUTS", 2)
    found = home_read.home(athlete, now=at(THURSDAY))
    assert ([row.workout.id for row in found.records], found.records_more) == ([run, swim], 2)


def set_record(effort: str, *, beat: bool = True, comparable: bool = True) -> SetRecord:
    entry = RecordEntry(
        key="0" * KEY_LENGTH, family="run", effort=effort, period=PERIOD_ALL, ref=1, start=at(MONDAY),
        day=MONDAY, value=2.0, score=2, rank_at_time=1, rank_now=1, engine_version="1", settings_version="1")
    record = Record(entry, at(MONDAY), False)
    return SetRecord(record, record if beat else None, (2.0, 1.0) if beat and comparable else None)


def test_the_order_of_what_a_record_tells() -> None:
    codes = ["longest:distance", "distance:10k", "distance:5k", "duration:power:3600", "duration:power:60",
             "longest:moving_time", "most:climb"]
    shuffled = sorted(codes)
    assert shuffled != codes
    assert sorted(shuffled, key=lambda code: home_read._telling(set_record(code), False)) == codes
    # A first one, a doubted one and one that can't be compared, each after a lesser record without that.
    least = home_read._telling(set_record("most:climb"), False)
    best = "longest:distance"
    assert home_read._telling(set_record(best, comparable=False), False) > least
    assert home_read._telling(set_record(best), True) > home_read._telling(
        set_record("most:climb", comparable=False), False)
    assert home_read._telling(set_record(best, beat=False), False) > home_read._telling(
        set_record("most:climb"), True)


@pytest.mark.django_db
def test_a_swim_from_its_lengths_is_compared_on_its_race_clock_with_a_watch_swim(athlete: Athlete) -> None:
    stored(athlete, old_swim(T0, 1.2, 600), lengths_swim(T0 + days(3), 40, rest_every=4, rest_s=5))
    since = T0.date() + timedelta(days=2)
    found = {r.record.entry.effort: r for r in records_read.records_since(athlete, since)}
    record = found["distance:400m"]  # 320 s of swimming, 335 s on the race clock: three rests
    assert record.before is not None
    assert record.compared is not None
    assert record.record.entry.race_s is not None
    assert record.record.entry.race_s > record.record.entry.value
    assert record.compared == (record.record.entry.race_s, record.before.entry.value)
    # Without a readable row of one of the two, no difference is claimed.
    BestEffort.objects.of(athlete).filter(activity_id=record.before.activity_id).update(data={})
    again = {r.record.entry.effort: r for r in records_read.records_since(athlete, since)}
    assert again["distance:400m"].compared is None


@pytest.mark.django_db
def test_the_milestones_of_the_last_days_one_a_ladder_the_most_telling_first(athlete: Athlete) -> None:
    plant_workouts(athlete, MONDAY, nine_weeks())
    found = home_read.home(athlete, now=at(THURSDAY)).milestones
    # Rides of 80 km on Saturdays: 500 km with the seventh, on day 47 (250 km was day 26: over 30 days ago);
    # 500 m up each, so 2,500 m with the fifth, on day 33. All sports: after that seventh ride 19.4 h of
    # riding, 4.7 h of running, half an hour each of swimming and walking: 25 h. The 10 workouts of day 33
    # stand fourth, so they are left out.
    assert [(m.scope, m.measure, m.step.goal, (m.step.day - MONDAY).days) for m in found] == [
        ("sport:ride", "distance", 500_000, 47), ("sport:ride", "climb", 2500, 33),
        ("all", "moving_time", 25 * 3600, 47)]
    assert set(found) <= set(records_read.milestones_since(athlete, THURSDAY - timedelta(days=29)))
    # A swimmer's month: 10 km, 25 km and 50 km in it are one line, the 50.
    plant_workouts(athlete, MONDAY, [(40 + n, "swim", 1.0, 6000.0, 3600, 0.0) for n in range(9)])
    swims = [m for m in home_read.home(athlete, now=at(THURSDAY)).milestones if m.scope == "sport:swim"]
    assert [m.step.goal for m in swims if m.measure == "distance"] == [50_000]
    assert home_read.home(athlete, now=at(THURSDAY + timedelta(days=60))).milestones == ()


@pytest.mark.django_db
def test_home_asks_the_same_few_queries_for_a_long_history(athlete: Athlete) -> None:
    def asked() -> int:
        with CaptureQueriesContext(connection) as queries:
            home_read.home(athlete, now=at(THURSDAY))
        return len(queries.captured_queries)

    record: Planted = (58, "run", 10.0, 90_000.0, 30_000, 900.0)  # the longest of both histories
    plant_workouts(athlete, MONDAY, [*nine_weeks()[-6:], record])
    few = asked()
    plant_workouts(athlete, MONDAY - timedelta(days=280), nine_weeks())
    plant_workouts(athlete, MONDAY, nine_weeks()[1:-6])
    assert asked() == few == QUERIES


# The home zone (once here and once in the chart and the streaks), the twelve weeks, the latest, the first
# day, the chart, today's records, the ones before and their workouts, their check, the workouts of the
# streaks and the milestones, the freshness reads, the Garmin sync, whether files are left for the page
# Progress, his nights, and six for the cards. The API test (``test_api_home``) pins the most there can be:
# with fitness rows to continue to today, with swims, and with all files read for it.
QUERIES = 31
