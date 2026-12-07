"""The calendar's month (step 7a): six weeks from the Monday on or before the first day, each day with its
workouts on their local day, the athlete's today, each week's totals (the sums of what the week lists).

The made-up history (``api_helpers.history_plan``): March 2026 starts on a Sunday, so its grid runs from
Monday 23 February to Sunday 5 April and holds every workout of the history, the trip's (its local day the day
before its UTC date) and the one of 31 March in UTC that is 1 April at home included.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from api_helpers import History, history_plan, load_history
from pytest_django import DjangoAssertNumQueries

from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, calendar_read, days, records_read
from trailden_web.training.models import ActivityLoad

NOW = datetime(2026, 3, 20, 12, 0, tzinfo=UTC)


@pytest.mark.django_db
def test_six_weeks_monday_first_around_the_month(history: History) -> None:
    grid = calendar_read.month_grid(history.athlete, (2026, 3), now=NOW)
    assert (grid.year, grid.month, grid.today) == (2026, 3, date(2026, 3, 20))
    assert len(grid.weeks) == 6
    every = [d for week in grid.weeks for d in week.days]
    assert [d.day for d in every] == [date(2026, 2, 23) + timedelta(days=n) for n in range(42)]
    assert all(week.start.weekday() == 0 and week.days[0].day == week.start for week in grid.weeks)
    assert all(d.in_month == (d.day.month == 3) for d in every)
    assert sum(d.in_month for d in every) == 31


@pytest.mark.django_db
@pytest.mark.parametrize(("year", "month", "first", "last"), [
    (2026, 2, date(2026, 1, 26), date(2026, 3, 8)),  # 1 February is a Sunday: the 1st is in the first week
    (2026, 6, date(2026, 6, 1), date(2026, 7, 12)),  # 1 June is a Monday: the grid starts on it
    (2026, 8, date(2026, 7, 27), date(2026, 9, 6)),  # 31 days from a Saturday: the sixth week is needed
])
def test_the_grid_starts_on_the_monday_of_the_first_day(owner: Athlete, year: int, month: int, first: date,
                                                         last: date) -> None:
    grid = calendar_read.month_grid(owner, (year, month), now=NOW)
    assert (grid.weeks[0].start, grid.weeks[-1].days[-1].day) == (first, last)
    in_month = [d.day for week in grid.weeks for d in week.days if d.in_month]
    assert (in_month[0], in_month[-1]) == (date(year, month, 1), (date(year, month, 28) + timedelta(days=4))
                                           .replace(day=1) - timedelta(days=1))


@pytest.mark.django_db
def test_each_workout_is_on_its_local_day(history: History) -> None:
    grid = calendar_read.month_grid(history.athlete, (2026, 3), now=NOW)
    placed = {w.id: d.day for week in grid.weeks for d in week.days for w in d.workouts}
    assert placed == {history.ids[w.key]: w.day for w in history.workouts}
    assert placed[history.ids["trip"]] == date(2026, 3, 6)  # 04:15 UTC on 7 March, in New York
    assert placed[history.ids["boundary"]] == date(2026, 4, 1)  # 22:30 UTC on 31 March, at home
    april = calendar_read.month_grid(history.athlete, (2026, 4), now=NOW)
    boundary, = (d for week in april.weeks for d in week.days if d.workouts)
    assert (boundary.day, boundary.in_month) == (date(2026, 4, 1), True)


@pytest.mark.django_db
def test_a_weeks_totals_are_the_sums_of_what_it_lists(owner: Athlete) -> None:
    """Every number of the history differs from the file's summary, one workout is pending (no rows) and one
    is half made (best efforts, no load): the totals add the cleaned numbers of the workouts that have them,
    and count the others as pending."""
    plan = history_plan()
    half = replace(next(w for w in plan if w.key == "run"), key="half",
                   start=datetime(2026, 3, 3, 7, 0, tzinfo=UTC), day=date(2026, 3, 3))
    history = load_history(owner, (*plan, half))
    ActivityLoad.objects.of(owner).filter(activity_id=history.ids["half"]).delete()
    grid = calendar_read.month_grid(owner, (2026, 3), now=NOW)
    for week in grid.weeks:
        listed = [w for d in week.days for w in d.workouts]
        done = [w for w in listed if not w.pending]
        assert week.totals == calendar_read.WeekTotals(
            workouts=len(listed), pending=len(listed) - len(done),
            distance_m=math.fsum(w.distance_m for w in done if w.distance_m is not None),
            moving_s=sum(w.moving_s for w in done if w.moving_s is not None),
            load_points=math.fsum(w.load_points for w in done if w.load_points is not None))
    by_start = {week.start: week.totals for week in grid.weeks}
    second = by_start[date(2026, 3, 2)]  # run, half (pending), indoor, trip, override
    assert (second.workouts, second.pending) == (5, 1)
    assert second.distance_m == 10_000.0 + 10_000.0 + 10_000.0  # run, trip, override: the cleaned 10 km each
    assert second.moving_s == 4 * 3_000  # the indoor ride's time counts, its missing distance doesn't
    assert second.load_points == 60.0 + 70.0 + 60.0 + 60.0
    assert by_start[date(2026, 3, 9)].pending == 1  # the pending workout of the history: no rows at all


@pytest.mark.django_db
def test_the_week_totals_agree_with_the_records_totals_unless_a_workout_is_half_made(owner: Athlete) -> None:
    """The records' totals (the engine's ``totals_of``) read the best-efforts rows. They agree with the
    calendar's for every week of the history (its pending workout has no rows at all); a workout with best
    efforts and no load yet is where they differ: the records count its distance and time, the calendar shows
    it as pending and adds nothing."""
    plan = history_plan()
    history = load_history(owner, plan)
    grid = calendar_read.month_grid(owner, (2026, 3), now=NOW)
    found = records_read.totals(owner, "week", grid.weeks[0].start, grid.weeks[-1].start).totals
    theirs = {t.first_day: t for t in found if t.scope == "all"}
    for week in grid.weeks:
        mine, other = week.totals, theirs.get(week.start)
        if other is None:
            assert mine.workouts == mine.pending
            assert (mine.distance_m, mine.moving_s, mine.load_points) == (0, 0, 0)
            continue
        assert (other.count, other.distance_m, other.moving_s, other.points) == (
            mine.workouts - mine.pending, mine.distance_m, mine.moving_s, mine.load_points), week.start
    ActivityLoad.objects.of(owner).filter(activity_id=history.ids["run"]).delete()
    grid = calendar_read.month_grid(owner, (2026, 3), now=NOW)
    week = next(w for w in grid.weeks if w.start == date(2026, 3, 2))
    other = next(t for t in records_read.totals(owner, "week", week.start, week.start).totals
                 if t.scope == "all")
    assert other.distance_m - week.totals.distance_m == 10_000.0  # the half-made run: in theirs, not in mine
    assert other.without_points == 1
    assert week.totals.pending == 1


@pytest.mark.django_db
def test_today_and_the_default_month_are_the_home_zones(history: History) -> None:
    late = datetime(2026, 3, 31, 22, 30, tzinfo=UTC)  # 00:30 on 1 April in Budapest
    grid = calendar_read.month_grid(history.athlete, None, now=late)
    assert (grid.year, grid.month, grid.today) == (2026, 4, date(2026, 4, 1))
    days.set_home_zone(history.athlete, "America/New_York")  # 18:30 on 31 March there
    grid = calendar_read.month_grid(history.athlete, None, now=late)
    assert (grid.year, grid.month, grid.today) == (2026, 3, date(2026, 3, 31))
    with pytest.raises(ValueError, match="time zone"):
        calendar_read.month_grid(history.athlete, None, now=late.replace(tzinfo=None))


@pytest.mark.django_db
def test_the_month_before_and_after(owner: Athlete) -> None:
    low, high = activities_read.YEARS
    for month, prev, after in (((2026, 3), (2026, 2), (2026, 4)), ((2026, 1), (2025, 12), (2026, 2)),
                               ((2026, 12), (2026, 11), (2027, 1)), ((low, 1), None, (low, 2)),
                               ((high, 12), (high, 11), None)):
        grid = calendar_read.month_grid(owner, month, now=NOW)
        assert (grid.prev, grid.next) == (prev, after), month
    for bad in ((low - 1, 12), (high + 1, 1), (2026, 0), (2026, 13)):
        with pytest.raises(ValueError, match="a month is"):
            calendar_read.month_grid(owner, bad, now=NOW)


@pytest.mark.django_db
def test_a_month_is_two_queries(history: History, django_assert_num_queries: DjangoAssertNumQueries) -> None:
    with django_assert_num_queries(2) as context:  # the home zone (today and the days), the workouts
        grid = calendar_read.month_grid(history.athlete, (2026, 3), now=NOW)
    assert sum(len(d.workouts) for week in grid.weeks for d in week.days) == len(history.workouts)
    reads = [q["sql"] for q in context.captured_queries if '"training_activity"' in q["sql"]]
    assert len(reads) == 1
