"""Stage B of the records: streaks of days and weeks, totals per week, month and year, and how fast ten years
are.

The histories are plain stage-A results written by hand (``records_helpers.made``); expected numbers are
worked out by hand from the calendar. The speed test makes its streams one activity at a time.
"""

from __future__ import annotations

import json
import math
import random
import time
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from records_helpers import item, made, refused, stored

from trailden_engine.load import curves_of, prepare_activity
from trailden_engine.model import Activity
from trailden_engine.records import (
    NO_STREAK,
    ActivityEfforts,
    HistoryItem,
    PeriodTotal,
    Streak,
    Streaks,
    StreakSettings,
    efforts_of,
    records_of,
    streaks_of,
    totals_of,
)
from trailden_engine.testing.arrays import make_activity
from trailden_engine.version import ENGINE_VERSION

BUDAPEST = ZoneInfo("Europe/Budapest")


def at(year: int, month: int, day: int, hour: int = 8, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def workouts(*starts: datetime | tuple[datetime, int], moving_s: int = 1800) -> list[HistoryItem]:
    """One half-hour run per start; a (start, offset) pair is a workout whose watch recorded that offset."""
    found = []
    for ref, entry in enumerate(starts, start=1):
        start, offset = entry if isinstance(entry, tuple) else (entry, None)
        found.append(item(ref, made(start, "run", offset_min=offset, moving_s=moving_s)))
    return found


# ================================================================ streaks of days


def spring() -> list[HistoryItem]:
    """Six days in a row across the night the clocks go forward in Budapest (29 March 2026), each at 00:30
    on the athlete's clock; a day off; then two days on a trip to New York, on the watch's time there."""
    return workouts(
        at(2026, 3, 25, 23, 30),  # 26 March 00:30 in Budapest (UTC+1)
        at(2026, 3, 26, 23, 30),  # 27 March
        at(2026, 3, 27, 23, 30),  # 28 March
        at(2026, 3, 28, 23, 30),  # 29 March 00:30, an hour and a half before the clocks change
        at(2026, 3, 29, 22, 30),  # 30 March 00:30, now UTC+2
        at(2026, 3, 30, 22, 30),  # 31 March 00:30
        # 1 April: nothing
        (at(2026, 4, 3, 3, 30), -240),  # 2 April 23:30 in New York (it is 3 April 05:30 at home)
        (at(2026, 4, 3, 12, 0), -240),  # 3 April 08:00 in New York
    )


def test_days_in_a_row_across_a_clock_change_a_gap_and_a_trip() -> None:
    history = spring()
    found = streaks_of(history, BUDAPEST, at(2026, 4, 3, 20))  # 3 April, 22:00 at home
    assert found.today == date(2026, 4, 3)
    # Local days: with UTC days it would be 25 to 30 March; with a fixed UTC+1, 26 to 30 March (five days).
    assert found.days_longest == Streak(6, date(2026, 3, 26), date(2026, 3, 31))
    # The trip: the watch's own days, 2 and 3 April. By the home clock both would be 3 April: one day.
    assert found.days_current == Streak(2, date(2026, 4, 2), date(2026, 4, 3))
    assert found.today_counts
    assert streaks_of(list(reversed(history)), BUDAPEST, at(2026, 4, 3, 20)) == found  # any order
    assert found.engine_version == ENGINE_VERSION
    assert found.settings_version == StreakSettings().version()


def test_a_streak_that_ended_yesterday_is_still_current_and_one_that_ended_before_is_not() -> None:
    history = spring()
    next_day = streaks_of(history, BUDAPEST, at(2026, 4, 4, 10))
    assert next_day.today == date(2026, 4, 4)
    assert next_day.days_current == Streak(2, date(2026, 4, 2), date(2026, 4, 3))  # today is not over yet
    assert not next_day.today_counts
    day_after = streaks_of(history, BUDAPEST, at(2026, 4, 5, 10))
    assert day_after.days_current == NO_STREAK  # a whole day went by with nothing
    assert day_after.days_longest == Streak(6, date(2026, 3, 26), date(2026, 3, 31))
    assert streaks_of([], BUDAPEST, at(2026, 4, 5, 10)).days_longest == NO_STREAK
    # of two equally long streaks the earlier is the longest
    twice = workouts(at(2026, 5, 1), at(2026, 5, 2), at(2026, 5, 10), at(2026, 5, 11))
    both = streaks_of(twice, UTC, at(2026, 5, 11, 20))
    assert both.days_longest == Streak(2, date(2026, 5, 1), date(2026, 5, 2))
    assert both.days_current == Streak(2, date(2026, 5, 10), date(2026, 5, 11))


def test_a_short_walk_does_not_keep_a_streak_alive_and_the_minimum_is_a_setting() -> None:
    walk = item(50, made(at(2026, 4, 1, 10), "walk_hike", moving_s=180))  # three minutes, on the day off
    history = [*spring(), walk]
    now = at(2026, 4, 3, 20)
    assert streaks_of(history, BUDAPEST, now).days_longest == Streak(6, date(2026, 3, 26), date(2026, 3, 31))
    anything = StreakSettings(min_day_seconds=0)
    assert streaks_of(history, BUDAPEST, now, anything).days_current == Streak(
        9, date(2026, 3, 26), date(2026, 4, 3))
    assert anything.version() != StreakSettings().version()
    assert StreakSettings.from_dict(json.loads(json.dumps(anything.to_dict()))) == anything
    # A day's activities add up: three minutes of walking and eight of strength are a workout day (660 s).
    strength = item(51, made(at(2026, 4, 1, 18), "strength", moving_s=480, distance_m=None, climb_m=None))
    assert streaks_of([*history, strength], BUDAPEST, now).days_current.length == 9
    assert StreakSettings().min_day_seconds == 600


def test_a_workout_on_a_day_that_has_not_begun_at_home_moves_today() -> None:
    history = workouts(
        at(2026, 4, 3, 8), at(2026, 4, 4, 8),
        (at(2026, 4, 4, 16), 540),  # 5 April 01:00 in Tokyo
    )
    found = streaks_of(history, BUDAPEST, at(2026, 4, 4, 17))  # 4 April, 19:00 at home
    assert found.today == date(2026, 4, 5)
    assert found.days_current == Streak(3, date(2026, 4, 3), date(2026, 4, 5))
    assert found.today_counts


# ================================================================ streaks of weeks


def test_weeks_in_a_row_across_new_year() -> None:
    history = workouts(
        at(2025, 12, 17),  # Wednesday: the week of Monday 15 December
        at(2025, 12, 23),  # Tuesday: 22 December
        at(2025, 12, 31),  # Wednesday: 29 December, the week that holds New Year
        at(2026, 1, 11, 22, 30),  # Sunday 23:30 in Budapest: still the week of 5 January
    )
    mid_january = streaks_of(history, BUDAPEST, at(2026, 1, 14))  # Wednesday of the week of 12 January
    four = Streak(4, date(2025, 12, 15), date(2026, 1, 11))  # from its first Monday to its last Sunday
    assert mid_january.weeks_longest == four
    assert mid_january.weeks_current == four  # last week had one: this week can still go on with it
    assert not mid_january.this_week_counts
    assert mid_january.days_current == NO_STREAK
    # a week with nothing went by
    assert streaks_of(history, BUDAPEST, at(2026, 1, 19, 12)).weeks_current == NO_STREAK
    later = [*history, item(9, made(at(2026, 1, 20), "ride"))]  # Tuesday of the week of 19 January
    found = streaks_of(later, BUDAPEST, at(2026, 1, 21))
    assert found.weeks_current == Streak(1, date(2026, 1, 19), date(2026, 1, 25))
    assert found.this_week_counts
    assert found.weeks_longest == four
    # Half an hour later that Sunday run is on Monday 00:00 at home: it belongs to the next week.
    moved = [*history[:3], item(4, made(at(2026, 1, 11, 23, 0), "run"))]
    assert streaks_of(moved, BUDAPEST, at(2026, 1, 14)).weeks_longest == Streak(
        3, date(2025, 12, 15), date(2026, 1, 4))
    assert streaks_of(moved, BUDAPEST, at(2026, 1, 14)).weeks_current == Streak(
        1, date(2026, 1, 12), date(2026, 1, 18))


def test_streaks_are_strict_json_and_what_is_not_a_history_is_refused() -> None:
    found = streaks_of(spring(), BUDAPEST, at(2026, 4, 4, 10))
    text = json.dumps(found.to_dict(), allow_nan=False)
    assert Streaks.from_dict(json.loads(text)) == found
    kept = [item(i.ref, stored(i.efforts)) for i in spring()]
    assert streaks_of(kept, BUDAPEST, at(2026, 4, 4, 10)) == found  # from what was stored
    refused(lambda: streaks_of(spring(), "Europe/Budapest", at(2026, 4, 4)))  # type: ignore[arg-type]
    refused(lambda: streaks_of(spring(), BUDAPEST, datetime(2026, 4, 4, 10)))  # a naive now
    refused(lambda: streaks_of(spring(), BUDAPEST, date(2026, 4, 4)))  # type: ignore[arg-type]
    refused(lambda: streaks_of(spring(), BUDAPEST, at(2026, 4, 4), {"min_day_seconds": 0}))  # type: ignore[arg-type]
    refused(lambda: StreakSettings(min_day_seconds=-1))
    refused(lambda: StreakSettings(min_day_seconds=599.5))  # type: ignore[arg-type]
    refused(lambda: Streak(2, None, None))
    refused(lambda: Streak(0, date(2026, 1, 1), date(2026, 1, 1)))
    refused(lambda: Streak(1, at(2026, 1, 1), at(2026, 1, 1)))  # instants are not days
    refused(lambda: Streaks.from_dict({**found.to_dict(), "today": "4 April"}))
    refused(lambda: Streaks.from_dict({}))


# ================================================================ totals


def year_of_training() -> list[HistoryItem]:
    return [
        item(1, made(at(2025, 12, 31), "run", distance_m=10_100.0, moving_s=3000, climb_m=120.5), 55.5),
        item(2, made(at(2026, 1, 2), "ride", distance_m=40_200.0, moving_s=5400, climb_m=300.25), 80.1),
        item(3, made(at(2026, 1, 5), "run", distance_m=5_300.0, moving_s=1500, climb_m=None), None),
        item(4, made(at(2026, 1, 31, 12), "run", distance_m=8_700.0, moving_s=2400, climb_m=60.0), 40.2),
        item(5, made(at(2026, 2, 1), "strength", distance_m=None, moving_s=1800, climb_m=None), 30.0),
        # 23:30 UTC on 31 December, on a watch at UTC+1: Friday 1 January 2027
        item(6, made(at(2026, 12, 31, 23, 30), "run", offset_min=60, distance_m=12_000.0, moving_s=3600,
                     climb_m=10.0), 70.0),
    ]


def total(totals: tuple[PeriodTotal, ...], period: str, first_day: date, scope: str = "all") -> PeriodTotal:
    found = [t for t in totals if (t.period, t.first_day, t.scope) == (period, first_day, scope)]
    assert len(found) == 1
    return found[0]


def numbers(t: PeriodTotal) -> tuple[int, float, int, float, float, int]:
    return (t.count, t.distance_m, t.moving_s, t.climb_m, t.points, t.without_points)


def test_totals_of_weeks_months_and_years_by_hand() -> None:
    totals = totals_of(year_of_training(), UTC)
    # The week of Monday 29 December 2025 holds New Year: the run of the 31st and the ride of the 2nd.
    assert numbers(total(totals, "week", date(2025, 12, 29))) == pytest.approx(
        (2, 50_300.0, 8400, 420.75, 135.6, 0))
    assert numbers(total(totals, "week", date(2025, 12, 29), "sport:run")) == pytest.approx(
        (1, 10_100.0, 3000, 120.5, 55.5, 0))
    assert numbers(total(totals, "week", date(2025, 12, 29), "sport:ride")) == pytest.approx(
        (1, 40_200.0, 5400, 300.25, 80.1, 0))
    # The week of 26 January holds the last day of January and the first of February.
    assert numbers(total(totals, "week", date(2026, 1, 26))) == pytest.approx(
        (2, 8_700.0, 4200, 60.0, 70.2, 0))
    # January 2026: the ride and two runs; one of the runs has no points yet, and says so.
    assert numbers(total(totals, "month", date(2026, 1, 1))) == pytest.approx(
        (3, 54_200.0, 9300, 360.25, 120.3, 1))
    assert numbers(total(totals, "month", date(2026, 1, 1), "sport:run")) == pytest.approx(
        (2, 14_000.0, 3900, 60.0, 40.2, 1))
    first = (1, 10_100.0, 3000, 120.5, 55.5, 0)  # the run of 31 December 2025, alone in its month and year
    assert numbers(total(totals, "month", date(2025, 12, 1))) == pytest.approx(first)
    # A strength session has no distance and no climbing: it adds 0 to both.
    assert numbers(total(totals, "month", date(2026, 2, 1))) == pytest.approx((1, 0.0, 1800, 0.0, 30.0, 0))
    assert numbers(total(totals, "year", date(2025, 1, 1))) == pytest.approx(first)
    assert numbers(total(totals, "year", date(2026, 1, 1))) == pytest.approx(
        (4, 54_200.0, 11_100, 360.25, 150.3, 1))
    assert numbers(total(totals, "year", date(2026, 1, 1), "sport:strength")) == pytest.approx(
        (1, 0.0, 1800, 0.0, 30.0, 0))
    # The run at 00:30 on 1 January 2027 by its watch: in 2027, in January, in the week of 28 December 2026.
    last = (1, 12_000.0, 3600, 10.0, 70.0, 0)
    assert numbers(total(totals, "year", date(2027, 1, 1))) == pytest.approx(last)
    assert numbers(total(totals, "month", date(2027, 1, 1))) == pytest.approx(last)
    assert numbers(total(totals, "week", date(2026, 12, 28))) == pytest.approx(last)
    assert not [t for t in totals if t.period == "month" and t.first_day == date(2026, 12, 1)]
    # Only what holds an activity gets a total; sorted by period, day and scope ("all" first).
    assert [(t.period, t.first_day, t.scope) for t in totals][:3] == [
        ("week", date(2025, 12, 29), "all"), ("week", date(2025, 12, 29), "sport:ride"),
        ("week", date(2025, 12, 29), "sport:run")]
    assert {t.engine_version for t in totals} == {ENGINE_VERSION}
    # Sums are rounded once: ten times 0.1 is 1.0 (added one by one it is 0.9999999999999999).
    tenths = [item(i, made(at(2026, 6, 1 + i), "run", distance_m=0.1, climb_m=0.1), 0.1) for i in range(10)]
    june = total(totals_of(tenths, UTC), "month", date(2026, 6, 1))
    assert (june.distance_m, june.climb_m, june.points) == (1.0, 1.0, 1.0)


def test_a_year_is_the_sum_of_its_months_and_all_is_the_sum_of_the_sports() -> None:
    rng = random.Random(8)  # noqa: S311 (made-up test data, not a secret)
    families = ("run", "ride", "swim", "walk_hike", "strength")
    history = []
    for ref in range(1500):
        start = at(2024, 1, 1) + timedelta(minutes=rng.randrange(3 * 365 * 24 * 60))
        family = rng.choice(families)
        history.append(item(ref, made(
            start, family, offset_min=rng.choice([None, None, 60, -300, 540]),
            distance_m=None if family == "strength" else rng.uniform(500.0, 120_000.0) + 0.1,
            moving_s=rng.randrange(600, 20_000),
            climb_m=rng.choice([None, rng.uniform(0.0, 2500.0)])),
            rng.choice([None, rng.uniform(5.0, 300.0)])))
    totals = totals_of(history, BUDAPEST)
    fields = ("count", "distance_m", "moving_s", "climb_m", "points", "without_points")

    def summed(rows: list[PeriodTotal]) -> list[float]:
        return [math.fsum(getattr(r, name) for r in rows) for name in fields]

    years = [t for t in totals if t.period == "year"]
    assert {t.first_day.year for t in years} >= {2024, 2025, 2026}
    for year in years:
        months = [t for t in totals if t.period == "month" and t.scope == year.scope
                  and t.first_day.year == year.first_day.year]
        assert summed(months) == pytest.approx(summed([year]), rel=1e-12, abs=1e-9)
    for period in ("week", "month", "year"):
        for whole in (t for t in totals if t.period == period and t.scope == "all"):
            sports = [t for t in totals if t.period == period and t.first_day == whole.first_day
                      and t.scope != "all"]
            assert summed(sports) == pytest.approx(summed([whole]), rel=1e-12, abs=1e-9)
        # every activity is in exactly one week, one month and one year
        everything = summed([t for t in totals if t.period == period and t.scope == "all"])
        assert everything[0] == 1500
        in_years = summed([t for t in years if t.scope == "all"])
        assert everything == pytest.approx(in_years, rel=1e-12, abs=1e-9)
    # the order given in does not matter, to the last digit; and stored results give the same
    shuffled = history[:]
    rng.shuffle(shuffled)
    assert totals_of(shuffled, BUDAPEST) == totals
    assert totals_of([item(i.ref, stored(i.efforts), i.points) for i in history], BUDAPEST) == totals
    for row in totals:
        assert PeriodTotal.from_dict(json.loads(json.dumps(row.to_dict(), allow_nan=False))) == row
    assert all(t.first_day.weekday() == 0 for t in totals if t.period == "week")  # weeks are named by Mondays


def test_what_is_not_a_total_is_refused() -> None:
    good = total(totals_of(year_of_training(), UTC), "year", date(2026, 1, 1))
    refused(lambda: totals_of(year_of_training(), "UTC"))  # type: ignore[arg-type]
    refused(lambda: totals_of([year_of_training()[0], year_of_training()[0]], UTC))  # the same ref twice
    refused(lambda: replace(good, period="decade"))
    refused(lambda: replace(good, scope="sport:jogging"))
    refused(lambda: replace(good, distance_m=math.nan))
    refused(lambda: replace(good, without_points=good.count + 1))
    refused(lambda: replace(good, first_day="2026-01-01"))
    refused(lambda: PeriodTotal.from_dict({**good.to_dict(), "points": None}))
    refused(lambda: PeriodTotal.from_dict({}))


# ================================================================ ten years


def made_up_workout(day: int, rng: np.random.Generator) -> Activity:
    """One made-up workout of realistic length: runs, rides, a pool swim, a hike and a strength session
    take turns through the week."""
    kind = ("run", "ride", "run", "swim", "ride", "hike", "strength")[day % 7]
    start = at(2016, 1, 1, 6) + timedelta(days=day, minutes=int(rng.integers(0, 720)))
    if kind == "run":  # 40 to 100 minutes
        n = int(rng.integers(40, 100)) * 60
        return make_activity(
            sport="running", start=start, speed=np.clip(3.0 + rng.normal(0, 0.4, n), 0.5, 7.0),
            heart_rate=np.clip(150 + rng.normal(0, 8, n), 90, 195), cadence=np.full(n, 85.0),
            altitude=200 + np.cumsum(rng.normal(0, 0.15, n)))
    if kind == "ride":  # 1 to 5 hours
        n = int(rng.integers(60, 300)) * 60
        return make_activity(
            sport="cycling", start=start, speed=np.clip(8.0 + rng.normal(0, 2.0, n), 0.0, 20.0),
            power=np.clip(180 + rng.normal(0, 70, n), 0, 900),
            heart_rate=np.clip(140 + rng.normal(0, 8, n), 90, 190),
            altitude=300 + np.cumsum(rng.normal(0, 0.3, n)))
    if kind == "swim":  # 40 to 120 lengths, each counted in one jump
        length = np.concatenate([np.zeros(int(rng.integers(26, 34)) - 1), [25.0], np.zeros(8)])
        moved = np.tile(length, int(rng.integers(40, 120)))
        return make_activity(sport="swimming", sub_sport="lap_swimming", start=start, has_gps=False,
                             distance=np.concatenate(([0.0], np.cumsum(moved)[:-1])))
    if kind == "hike":  # 2 to 6 hours
        n = int(rng.integers(120, 360)) * 60
        return make_activity(
            sport="hiking", start=start, speed=np.clip(1.2 + rng.normal(0, 0.2, n), 0, 3),
            heart_rate=np.clip(115 + rng.normal(0, 8, n), 80, 170),
            altitude=600 + np.cumsum(rng.normal(0.01, 0.2, n)))
    n = 45 * 60
    return make_activity(sport="training", sub_sport="strength_training", start=start, has_gps=False,
                         heart_rate=np.clip(110 + rng.normal(0, 10, n), 70, 170))


def holds_no_array(found: ActivityEfforts) -> bool:
    plain = (str, int, float, bool, type(None), datetime)
    return (all(type(v) in plain or isinstance(v, tuple) for v in vars(found).values())
            and all(type(v) in plain for e in found.efforts for v in vars(e).values()))


def test_ten_years_of_daily_workouts_one_activity_at_a_time() -> None:
    """Ten years of a workout a day with 1 Hz streams (about 7200 hours of them): stage A for each, then
    the records, the streaks and the totals. Only one activity's streams exist at any time; what is kept of
    each is its small stage-A result."""
    rng = np.random.default_rng(1)
    days = 3650
    history: list[HistoryItem] = []
    hours = 0.0
    stage_a = 0.0
    started = time.perf_counter()
    for day in range(days):
        activity = made_up_workout(day, rng)
        hours += len(activity.streams) / 3600
        prepared = prepare_activity(activity)
        curves = curves_of(prepared)
        before = time.perf_counter()
        found = efforts_of(activity, prepared=prepared, curves=curves)
        stage_a += time.perf_counter() - before
        assert holds_no_array(found)  # nothing of the streams is kept
        history.append(HistoryItem(day, found, points=float(rng.uniform(10.0, 150.0))))
    all_of_it = time.perf_counter() - started
    assert 6000 < hours < 9000
    before = time.perf_counter()
    entries = records_of(history, BUDAPEST)
    streaks = streaks_of(history, BUDAPEST, at(2025, 12, 29))
    totals = totals_of(history, BUDAPEST)
    stage_b = time.perf_counter() - before
    assert streaks.days_longest.length == 3650
    assert streaks.weeks_longest.length == 522  # from the week of 28 Dec 2015 to that of 22 Dec 2025
    assert len(entries) > 3000
    assert sum(t.count for t in totals if t.period == "year" and t.scope == "all") == 3650
    stored_size = sum(len(json.dumps(i.efforts.to_dict(), allow_nan=False)) for i in history)
    assert stored_size < 8_000_000  # what stage B reads for ten years: a few megabytes of JSON
    # Measured on the dev box: stage A 7.3 s (2 ms an activity), stage B 0.14 s, the whole loop with making
    # the streams and step 5a's cleaning and curves 11.5 s. See the README, "Speed".
    assert stage_a < 120.0
    assert stage_b < 10.0
    assert all_of_it < 300.0
