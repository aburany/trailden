"""What the pages read of the workouts (step 7.0): a page of the list, a month, one workout, the overview.

The made-up history (``api_helpers.history_plan``) holds the cases: a trip west, a file without an offset, a
sport override, a workout whose rows are not there yet, a workout whose UTC date is in March and local day in
April. Its rows were written straight into the tables, with the file's summary different from the cleaned
numbers, so a reader that showed the summary would fail here.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from api_helpers import History, history_plan, load_history
from pytest_django import DjangoAssertNumQueries
from training_helpers import T0, run, store_and_process

from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, days
from trailden_web.training.models import Activity, BestEffort

BUDAPEST = ZoneInfo("Europe/Budapest")


@pytest.mark.django_db
def test_a_page_shows_the_cleaned_numbers_the_derived_rows_sport_and_the_local_day(history: History) -> None:
    found = activities_read.page(history.athlete, 0, 50)
    by_id = {w.id: w for w in found.items}
    assert [w.id for w in found.items] == [history.ids[w.key] for w in sorted(
        history.workouts, key=lambda w: w.start, reverse=True)]  # newest first
    assert found.next_offset is None
    for planned in history.workouts:
        workout = by_id[history.ids[planned.key]]
        assert workout.day == planned.day, planned.key
        assert workout.local_start.date() == planned.day
        assert workout.start == planned.start
        assert workout.name == planned.name
        if planned.pending:
            assert (workout.distance_m, workout.moving_s, workout.climb_m, workout.load_points) == (
                None, None, None, None)
            assert workout.pending
        else:
            assert (workout.distance_m, workout.moving_s, workout.climb_m, workout.load_points) == (
                planned.distance_m, planned.moving_s, planned.climb_m, planned.points)
            assert not workout.pending
        assert workout.distance_m != planned.summary_distance_m  # never the file's own number
        assert workout.sport == (planned.override or planned.family)
    trip = by_id[history.ids["trip"]]
    assert trip.local_start == datetime(2026, 3, 6, 23, 15, tzinfo=timezone(timedelta(hours=-5)))
    indoor = by_id[history.ids["indoor"]]  # no offset: the home zone's clock (winter time)
    assert indoor.utc_offset_min is None
    assert indoor.local_start.replace(tzinfo=None) == datetime(2026, 3, 4, 18, 0)
    assert indoor.local_start.utcoffset() == timedelta(hours=1)


@pytest.mark.django_db
def test_a_pending_workout_takes_the_sport_its_rows_will_have(owner: Athlete) -> None:
    plan = tuple(w for w in history_plan() if w.key == "override")
    history = load_history(owner, plan)
    BestEffort.objects.of(owner).delete()
    from trailden_web.training.models import ActivityLoad

    ActivityLoad.objects.of(owner).delete()
    workout = activities_read.page(owner).items[0]
    assert workout.pending
    assert workout.sport == "other"
    assert workout.id == history.ids["override"]


@pytest.mark.django_db
def test_paging(history: History) -> None:
    newest = sorted(history.workouts, key=lambda w: w.start, reverse=True)
    first = activities_read.page(history.athlete, 0, 3)
    assert [w.id for w in first.items] == [history.ids[w.key] for w in newest[:3]]
    assert first.next_offset == 3
    second = activities_read.page(history.athlete, first.next_offset, 3)
    assert [w.id for w in second.items] == [history.ids[w.key] for w in newest[3:6]]
    last = activities_read.page(history.athlete, 6, 3)
    assert len(last.items) == 1
    assert last.next_offset is None
    assert activities_read.page(history.athlete, 7, 3).items == ()
    for offset, limit in ((-1, 3), (0, 0), (0, activities_read.PAGE_MAX + 1), (True, 3)):
        with pytest.raises(ValueError, match="whole number"):
            activities_read.page(history.athlete, offset, limit)
    with pytest.raises(ValueError, match="families"):
        activities_read.page(history.athlete, sport="dance")
    with pytest.raises(ValueError, match="characters"):
        activities_read.page(history.athlete, name="x" * (activities_read.SEARCH_MAX + 1))


@pytest.mark.django_db
@pytest.mark.parametrize("size", [1, 7])
def test_a_page_is_one_query_for_the_workouts_whatever_its_size(
        history: History, django_assert_num_queries: DjangoAssertNumQueries, size: int) -> None:
    """Measured by the review: read naively, a page of 50 was 101 queries. Here: the home zone, and one query
    that reads the workouts with their edit, load and best efforts joined."""
    # And the sports, and the years with their counts (page fixes, S5).
    with django_assert_num_queries(4) as context:
        found = activities_read.page(history.athlete, 0, size)
    assert len(found.items) == size
    counted, sports, listed = [q["sql"] for q in context.captured_queries
                               if '"training_activity"' in q["sql"]]
    assert "GROUP BY" in counted
    assert "JOIN" not in counted
    assert "DISTINCT" in sports
    assert '"training_besteffort"' in listed
    assert '"training_activityload"' in listed
    assert '"data"' not in listed.split("FROM")[0]  # the engine's jsonb is not read
    with django_assert_num_queries(4):  # one year: the same four
        activities_read.page(history.athlete, 0, size, year=2026)


def new_years(owner: Athlete) -> History:
    """Workouts around two New Years, home Budapest; the days worked out by hand. Also one far from any."""
    from dataclasses import replace

    base = next(w for w in history_plan() if w.key == "run")
    rows: tuple[tuple[str, datetime, int | None, date], ...] = (
        ("summer", datetime(2024, 7, 1, 8, 0, tzinfo=UTC), 120, date(2024, 7, 1)),
        # 23:30 UTC on 31 December is 00:30 on 1 January at home (no offset recorded: the home zone).
        ("home_new", datetime(2024, 12, 31, 23, 30, tzinfo=UTC), None, date(2025, 1, 1)),
        ("home_old", datetime(2024, 12, 31, 22, 30, tzinfo=UTC), None, date(2024, 12, 31)),
        # In New York at that moment, and until 05:00 UTC, it is still 31 December.
        ("west_old", datetime(2025, 1, 1, 4, 59, tzinfo=UTC), -300, date(2024, 12, 31)),
        ("west_new", datetime(2025, 1, 1, 5, 0, tzinfo=UTC), -300, date(2025, 1, 1)),
        # UTC+14: 1 January from 10:00 UTC on the 31st.
        ("east_new", datetime(2025, 12, 31, 10, 0, tzinfo=UTC), 840, date(2026, 1, 1)),
        ("east_old", datetime(2025, 12, 31, 9, 59, tzinfo=UTC), 840, date(2025, 12, 31)),
        ("spring", datetime(2026, 3, 2, 7, 0, tzinfo=UTC), 60, date(2026, 3, 2)),
    )
    return load_history(owner, tuple(replace(base, key=key, start=start, offset=offset, day=day, name="")
                                     for key, start, offset, day in rows))


@pytest.mark.django_db
def test_a_year_of_the_list_is_its_local_days(owner: Athlete) -> None:
    """Page fixes, S5: the workouts of a year are the ones ``days.py`` puts there, also around New Year, with
    a recorded offset or without; the years and their counts are the same workouts, counted once each."""
    history = new_years(owner)
    # Another athlete's workouts of the same days are in no count.
    load_history(Athlete.objects.create(email="two@example.invalid"), history.workouts[:3])
    whole = activities_read.page(owner)
    assert (whole.year, whole.total, whole.years) == (None, len(history.workouts), (2026, 2025, 2024))
    for year in (2024, 2025, 2026):
        newest = sorted((w for w in history.workouts if w.day.year == year), key=lambda w: w.start,
                        reverse=True)
        found = activities_read.page(owner, year=year)
        assert [w.id for w in found.items] == [history.ids[w.key] for w in newest], year
        assert (found.year, found.total, found.years) == (year, len(newest), whole.years)
        assert {w.day.year for w in found.items} == {year}
        paged = [w.id for offset in range(0, len(newest), 2)
                 for w in activities_read.page(owner, offset, 2, year=year).items]
        assert paged == [w.id for w in found.items]
    none = activities_read.page(owner, year=2019)
    assert (none.items, none.total, none.next_offset, none.years) == ((), 0, None, whole.years)
    for bad in (1899, 9999, True, "2025"):
        with pytest.raises(ValueError, match="a year is"):
            activities_read.page(owner, year=bad)  # type: ignore[arg-type]
    for edge in activities_read.YEARS:
        assert activities_read.page(owner, year=edge).items == ()


@pytest.mark.django_db
def test_a_year_follows_a_change_of_the_home_zone(owner: Athlete) -> None:
    history = new_years(owner)
    days.set_home_zone(owner, "America/New_York")
    ids = {w.id for w in activities_read.page(owner, year=2025).items}
    assert history.ids["home_new"] not in ids  # 18:30 on 31 December there
    assert history.ids["west_new"] in ids  # a recorded offset stays what it was
    assert activities_read.page(owner, year=2024).total == 4


@pytest.mark.django_db
def test_a_month_holds_the_workouts_of_its_local_days(
        history: History, django_assert_num_queries: DjangoAssertNumQueries) -> None:
    by_month: dict[tuple[int, int], list[str]] = {}
    for w in sorted(history.workouts, key=lambda w: (w.day, w.start)):
        by_month.setdefault((w.day.year, w.day.month), []).append(w.key)
    for (year, month), keys in by_month.items():
        with django_assert_num_queries(2):
            found = activities_read.month(history.athlete, year, month)
        assert [w.id for w in found.items] == [history.ids[k] for k in keys], (year, month)
    assert "boundary" in by_month[(2026, 4)]  # 31 March in UTC, 1 April at home
    assert activities_read.month(history.athlete, 2026, 5).items == ()
    for bad in ((2026, 13), (2026, 0), (1899, 1), (9999, 12)):
        with pytest.raises(ValueError, match="a month is"):
            activities_read.month(history.athlete, *bad)


@pytest.mark.django_db
def test_a_home_zone_change_moves_the_day_of_a_file_without_an_offset(history: History) -> None:
    days.set_home_zone(history.athlete, "Pacific/Kiritimati")  # UTC+14
    indoor = activities_read.detail(history.athlete, history.ids["indoor"])
    assert indoor is not None
    assert indoor.workout.day == date(2026, 3, 5)
    run_ = activities_read.detail(history.athlete, history.ids["run"])
    assert run_ is not None
    assert run_.workout.day == date(2026, 3, 2)


@pytest.mark.django_db
def test_a_detail_has_the_file_summary_as_an_extra_only(
        history: History, django_assert_num_queries: DjangoAssertNumQueries) -> None:
    with django_assert_num_queries(2):
        found = activities_read.detail(history.athlete, history.ids["override"])
    assert found is not None
    assert found.workout.distance_m == 10_000.0
    assert found.as_recorded.distance_m == 11_500.0
    assert (found.sport_override, found.workout.sport, found.file_sport) == ("other", "other", "ride")
    assert (found.load_method, found.load_confidence) == ("heart_rate", "medium")


@pytest.mark.django_db
def test_another_athletes_workout_is_not_there(history: History) -> None:
    other = Athlete.objects.create(email="two@example.invalid")
    theirs = load_history(other, history_plan()[:2])
    assert activities_read.detail(history.athlete, theirs.ids["run"]) is None
    assert activities_read.detail(history.athlete, max(history.ids.values()) + 1000) is None
    assert len(activities_read.page(history.athlete).items) == len(history.workouts)
    assert len(activities_read.page(other).items) == 2
    with pytest.raises(TypeError):
        activities_read.detail(history.athlete, "1")  # type: ignore[arg-type]


@pytest.mark.django_db
def test_the_overview(history: History, owner: Athlete) -> None:
    found = activities_read.overview(history.athlete)
    assert (found.workouts, found.first_day, found.last_day) == (
        len(history.workouts), date(2026, 2, 27), date(2026, 4, 1))
    assert (found.files_waiting, found.files_failed) == (1, 1)
    empty = activities_read.overview(Athlete.objects.create(email="three@example.invalid"))
    assert (empty.workouts, empty.first_day, empty.last_day) == (0, None, None)


@pytest.mark.django_db
def test_the_last_day_is_a_local_day_not_the_last_utc_start(owner: Athlete) -> None:
    """The latest start is not always the latest day: a workout late at night on a trip west starts later in
    UTC than one early the next morning at home, a day after it."""
    plan = history_plan()
    trip, = (w for w in plan if w.key == "trip")  # 04:15 UTC on 7 March, day 6 March (New York)
    from dataclasses import replace

    home_morning = replace(trip, key="early", start=datetime(2026, 3, 7, 0, 30, tzinfo=UTC), offset=60,
                           day=date(2026, 3, 7))  # earlier in UTC, a day later locally
    load_history(owner, (home_morning, trip))
    found = activities_read.overview(owner)
    assert (found.first_day, found.last_day) == (date(2026, 3, 6), date(2026, 3, 7))


@pytest.mark.django_db
def test_a_real_file_reads_as_its_stored_best_efforts(athlete: Athlete) -> None:
    """One file through the real store and jobs: the reader gives the best-efforts row's numbers and the day
    of ``days.py``."""
    store_and_process(athlete, run(T0, minutes=30))
    activity = Activity.objects.of(athlete).get()
    efforts = BestEffort.objects.of(athlete).get()
    workout = activities_read.page(athlete).items[0]
    assert not workout.pending
    assert (workout.distance_m, workout.moving_s, workout.climb_m) == (
        efforts.distance_m, efforts.moving_s, efforts.climb_m)
    assert workout.day == days.days_of(athlete, [activity])[activity.pk]
    assert workout.sport == "run"
    detail = activities_read.detail(athlete, activity.pk)
    assert detail is not None
    assert detail.as_recorded.distance_m == activity.distance_m


# --- step 7a: half-made workouts, the average speed, a range of days ----------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("missing", ["load", "best_efforts"])
def test_a_half_made_workout_is_pending_with_no_numbers_at_all(owner: Athlete, missing: str) -> None:
    """Ákos (7 Dec): a workout still being worked out shows as pending, with no numbers. Also when one of its
    two rows is there: a distance without points (or points without a distance) is never shown, so a week
    never adds up a number its own list doesn't show."""
    from trailden_web.training.models import ActivityLoad

    plan = tuple(w for w in history_plan() if w.key == "run")
    history = load_history(owner, plan)
    (ActivityLoad if missing == "load" else BestEffort).objects.of(owner).delete()
    workout = activities_read.page(owner).items[0]
    assert workout.id == history.ids["run"]
    assert workout.pending
    assert (workout.distance_m, workout.moving_s, workout.climb_m, workout.avg_speed_mps,
            workout.load_points) == (None, None, None, None, None)
    assert workout.sport == "run"


@pytest.mark.django_db
def test_the_average_speed_is_the_cleaned_distance_over_the_moving_time(history: History) -> None:
    by_key = {w.key: w for w in history.workouts}
    for workout in activities_read.page(history.athlete).items:
        planned = next(p for p in history.workouts if history.ids[p.key] == workout.id)
        if planned.pending or planned.distance_m is None:
            assert workout.avg_speed_mps is None, planned.key
        else:
            assert workout.avg_speed_mps == planned.distance_m / planned.moving_s, planned.key
    assert by_key["indoor"].distance_m is None  # the indoor ride has no distance: no speed either


@pytest.mark.django_db
def test_a_distance_of_zero_has_no_speed(owner: Athlete) -> None:
    """Indoors the cleaned distance can be 0 (the made-up indoor rides'): no speed of 0 km/h."""
    from dataclasses import replace

    plan = tuple(replace(w, distance_m=0.0) for w in history_plan() if w.key == "indoor")
    load_history(owner, plan)
    workout = activities_read.page(owner).items[0]
    assert (workout.distance_m, workout.avg_speed_mps) == (0.0, None)


@pytest.mark.django_db
def test_a_range_holds_the_workouts_of_its_local_days(
        history: History, django_assert_num_queries: DjangoAssertNumQueries) -> None:
    every = activities_read.page(history.athlete).items
    for first, last in ((date(2026, 2, 23), date(2026, 4, 5)), (date(2026, 4, 1), date(2026, 4, 1)),
                        (date(2026, 3, 1), date(2026, 3, 31)), (date(2026, 3, 6), date(2026, 3, 7))):
        with django_assert_num_queries(2):  # the home zone and one read
            found = activities_read.between(history.athlete, first, last)
        expected = sorted((w for w in every if first <= w.day <= last), key=lambda w: (w.day, w.start, w.id))
        assert found.items == tuple(expected), (first, last)
        assert (found.first, found.last) == (first, last)
    # 31 March in UTC, 1 April at home: only in a range that holds 1 April.
    first_of_april = activities_read.between(history.athlete, date(2026, 4, 1), date(2026, 4, 1))
    assert [w.id for w in first_of_april.items] == [history.ids["boundary"]]
    assert history.ids["boundary"] not in {
        w.id for w in activities_read.between(history.athlete, date(2026, 3, 1), date(2026, 3, 31)).items}
    # On the trip: 04:15 UTC on 7 March is 6 March in New York.
    sixth = activities_read.between(history.athlete, date(2026, 3, 6), date(2026, 3, 6))
    assert [w.id for w in sixth.items] == [history.ids["trip"]]
    home = days.home_zone_of(history.athlete)
    with django_assert_num_queries(1):  # the caller has the home zone: one read
        activities_read.between(history.athlete, date(2026, 3, 1), date(2026, 3, 31), home=home)


@pytest.mark.django_db
def test_a_range_has_a_cap_and_bounds(history: History) -> None:
    first = date(2026, 1, 1)
    longest = activities_read.between(history.athlete, first,
                                      first + timedelta(days=activities_read.RANGE_MAX_DAYS - 1))
    assert len(longest.items) == len(history.workouts)
    low, high = activities_read.RANGE_BOUNDS
    for bad in ((first, first + timedelta(days=activities_read.RANGE_MAX_DAYS)),  # one day too many
                (date(2026, 3, 2), date(2026, 3, 1)),  # the first after the last
                (low - timedelta(days=1), low + timedelta(days=5)),
                (high - timedelta(days=5), high + timedelta(days=1))):
        with pytest.raises(ValueError, match="a range is"):
            activities_read.between(history.athlete, *bad)
    with pytest.raises(TypeError):
        activities_read.between(history.athlete, datetime(2026, 3, 1, tzinfo=UTC), date(2026, 3, 2))  # type: ignore[arg-type]
    # The month of every year a month may be asked for fits the bounds with its six weeks around it.
    assert activities_read.between(history.athlete, low, low).items == ()
    assert activities_read.between(history.athlete, high, high).items == ()
