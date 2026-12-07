"""Fitness, fatigue and form: the daily load, the classic number, the per-sport numbers, contributions and
continuing a series from a stored day.

Every record is made up. Expected numbers are worked out by hand from the recursion

    value_today = value_yesterday + (load_today - value_yesterday) / days     (days: 42 fitness, 7 fatigue)

and written here as plain numbers; none is made by calling the engine. A single workout of ``p`` points on
day 0 therefore leaves ``p/42 x (41/42)^d`` of fitness and ``p/7 x (6/7)^d`` of fatigue on day ``d``, and
``n`` days of a constant load ``L`` give ``L x (1 - (41/42)^n)``.
"""

from __future__ import annotations

import math
import random
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from itertools import pairwise
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from fitness_helpers import DAY0, day, rec, ten_years

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.fitness import (
    FORM_TODAY,
    GAIN_EXPONENTIAL,
    KEY_FATIGUE,
    KEY_FITNESS,
    KEY_FORM,
    KEY_LOAD,
    REASON_NOT_ENOUGH_FITNESS,
    DailyLoad,
    FitnessRun,
    FitnessSettings,
    LoadRecord,
    ModelState,
    continue_model,
    contributions,
    daily_load,
    first_moved_day,
    rows_of,
    run_model,
    state_from_rows,
)
from trailden_engine.load import build_history, load_for_activity
from trailden_engine.load.codes import FAMILIES
from trailden_engine.testing.arrays import make_activity

BUDAPEST = ZoneInfo("Europe/Budapest")
ALL = "all"
RUN, RIDE, STRENGTH = "sport:run", "sport:ride", "sport:strength"
EXACT = 1e-9


def refused(make: object) -> None:
    with pytest.raises(EngineError) as failure:
        make()  # type: ignore[operator]
    assert failure.value.code is ErrorCode.INVALID_INPUT
    assert failure.value.stage is Stage.FITNESS


def column(daily: DailyLoad, family: str) -> list[float]:
    return [float(v) for v in daily.of_family(family)]


def series(run: FitnessRun, scope: str, key: str) -> list[float | None]:
    return [run.value(run.first_day + timedelta(days=d), scope, key) for d in range(run.days)]


# ================================================================ part 1: which day, and the daily sums


def test_a_workout_counts_on_the_local_day_it_starts() -> None:
    # 23:30 UTC on 31 December is 00:30 on 1 January in Budapest: no offset in the file, so home decides.
    new_year = LoadRecord(datetime(2025, 12, 31, 23, 30, tzinfo=UTC), None, "run", 40.0)
    daily = daily_load([new_year], BUDAPEST, date(2026, 1, 2))
    assert daily.first_day == date(2026, 1, 1)
    assert column(daily, "run") == [40.0, 0.0]
    # 04:15 UTC with a watch at UTC-5: 23:15 the evening before. The watch's day, not Budapest's (05:15).
    trip = LoadRecord(datetime(2026, 1, 16, 4, 15, tzinfo=UTC), -300, "run", 55.0)
    daily = daily_load([trip], BUDAPEST, date(2026, 1, 16))
    assert daily.first_day == date(2026, 1, 15)
    assert column(daily, "run") == [55.0, 0.0]
    # The same instant written in another zone is the same workout: only the instant counts.
    same = replace(trip, start=trip.start.astimezone(timezone(timedelta(hours=9))))
    assert daily_load([same], BUDAPEST, date(2026, 1, 16)).first_day == date(2026, 1, 15)
    # An offset that is not plausible counts as none (the day rule's own words): Budapest's 05:15.
    broken = replace(trip, utc_offset_min=-301)
    assert daily_load([broken], BUDAPEST, date(2026, 1, 16)).first_day == date(2026, 1, 16)


def test_a_day_across_a_clock_change_counts_once() -> None:
    """Budapest: 29 March 2026 has 23 hours, 25 October 2026 has 25. Each is one day of the series."""
    spring = [
        LoadRecord(datetime(2026, 3, 28, 10, 0, tzinfo=UTC), None, "ride", 10.0),  # 11:00 on the 28th
        LoadRecord(datetime(2026, 3, 28, 23, 30, tzinfo=UTC), None, "ride", 20.0),  # 00:30 on the 29th
        LoadRecord(datetime(2026, 3, 29, 21, 30, tzinfo=UTC), None, "ride", 30.0),  # 23:30 on the 29th
        LoadRecord(datetime(2026, 3, 29, 22, 30, tzinfo=UTC), None, "ride", 40.0),  # 00:30 on the 30th
    ]
    daily = daily_load(spring, BUDAPEST, date(2026, 3, 30))
    assert (daily.first_day, daily.days) == (date(2026, 3, 28), 3)
    assert column(daily, "ride") == [10.0, 50.0, 40.0]
    autumn = [
        LoadRecord(datetime(2026, 10, 24, 21, 30, tzinfo=UTC), None, "ride", 10.0),  # 23:30 on the 24th
        LoadRecord(datetime(2026, 10, 24, 22, 30, tzinfo=UTC), None, "ride", 20.0),  # 00:30 on the 25th
        LoadRecord(datetime(2026, 10, 25, 22, 30, tzinfo=UTC), None, "ride", 30.0),  # 23:30 on the 25th
        LoadRecord(datetime(2026, 10, 25, 23, 30, tzinfo=UTC), None, "ride", 40.0),  # 00:30 on the 26th
    ]
    daily = daily_load(autumn, BUDAPEST, date(2026, 10, 26))
    assert (daily.first_day, daily.days) == (date(2026, 10, 24), 3)
    assert column(daily, "ride") == [10.0, 50.0, 40.0]


def test_the_series_runs_from_the_first_workout_to_until_and_empty_days_are_zero() -> None:
    records = [rec(0, "run", 60.0), rec(0, "run", 25.0, hour=18), rec(0, "ride", 80.0), rec(3, "swim", 30.0)]
    daily = daily_load(records, UTC, day(5))
    assert (daily.first_day, daily.last_day, daily.days) == (DAY0, day(5), 6)
    assert column(daily, "run") == [85.0, 0.0, 0.0, 0.0, 0.0, 0.0]  # two runs on one day are added up
    assert column(daily, "ride") == [80.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    assert column(daily, "swim") == [0.0, 0.0, 0.0, 30.0, 0.0, 0.0]
    assert daily.counts[0].tolist() == [1 if f == "ride" else 2 if f == "run" else 0 for f in FAMILIES]
    assert (daily.records_before, daily.records_after) == (0, 0)
    # A workout after ``until`` is left out, and counted.
    short = daily_load(records, UTC, day(2))
    assert (short.days, short.records_after) == (3, 1)
    assert column(short, "swim") == [0.0, 0.0, 0.0]
    # ``since``: a series that goes on from a stored day. Workouts before it are left out, and counted.
    later = daily_load(records, UTC, day(5), since=day(2))
    assert (later.first_day, later.days, later.records_before) == (day(2), 4, 3)
    assert column(later, "swim") == [0.0, 30.0, 0.0, 0.0]
    # Nothing at all, or nothing up to ``until``: an empty series.
    assert daily_load([], UTC, day(5)).days == 0
    assert daily_load(records, UTC, day(-1)).days == 0
    assert daily_load(records, UTC, day(-1)).records_after == 4


def test_the_order_of_the_records_does_not_matter() -> None:
    records = [rec(0, "run", 0.1), rec(0, "run", 0.2, hour=9), rec(0, "run", 0.3, hour=10),
               rec(0, "run", 1e16, hour=11), rec(0, "run", -0.0, hour=12), rec(2, "ride", 33.3)]
    first = daily_load(records, UTC, day(3))
    rng = random.Random(3)  # noqa: S311 (a test's shuffle, not a secret)
    for _ in range(20):
        mixed = records[:]
        rng.shuffle(mixed)
        again = daily_load(mixed, UTC, day(3))
        assert np.array_equal(again.points, first.points)  # to the last bit
        assert again.entries == first.entries
    # A day's sum is the exact sum, rounded once: adding 1e16 + 1 + 1 one by one would lose both ones.
    huge = [rec(0, "run", 1e16), rec(0, "run", 1.0, hour=9), rec(0, "run", 1.0, hour=10)]
    assert column(daily_load(huge, UTC, day(0)), "run") == [10000000000000002.0]


def test_a_record_is_made_from_a_workouts_load_and_its_offset() -> None:
    start = datetime(2026, 2, 3, 6, 0, tzinfo=UTC)
    activity = make_activity(sport="running", seconds=3600, speed=np.full(3600, 3.0), start=start)
    load = load_for_activity(activity, build_history())  # no threshold set: the fallback, 60 points an hour
    record = LoadRecord.of(load, 120, ref=41)
    assert record == LoadRecord(start, 120, "run", 60.0, 41)
    assert LoadRecord.of(load, None).utc_offset_min is None
    refused(lambda: LoadRecord.of("load", None))


def test_what_is_not_a_record_or_a_day_is_refused() -> None:
    start = datetime(2026, 1, 5, 8, tzinfo=UTC)
    refused(lambda: LoadRecord(start, None, "jogging", 10.0))  # not a sport family
    refused(lambda: LoadRecord(start, None, "run", -1.0))
    refused(lambda: LoadRecord(start, None, "run", math.nan))
    refused(lambda: LoadRecord(start, None, "run", math.inf))
    refused(lambda: LoadRecord(start, None, "run", True))
    refused(lambda: LoadRecord(datetime(2026, 1, 5, 8), None, "run", 10.0))  # a naive start
    refused(lambda: LoadRecord(start, 60.0, "run", 10.0))  # an offset is whole minutes
    refused(lambda: LoadRecord(start, None, "run", 10.0, ref="a"))
    good = [rec(0, "run", 10.0)]
    refused(lambda: daily_load(good, "Europe/Budapest", day(1)))  # a name is not a zone
    refused(lambda: daily_load(good, None, day(1)))
    refused(lambda: daily_load(good, UTC, datetime(2026, 1, 6, tzinfo=UTC)))  # an instant is not a day
    refused(lambda: daily_load(good, UTC, day(1), since="2026-01-05"))
    refused(lambda: daily_load(["run"], UTC, day(1)))
    refused(lambda: run_model("daily"))
    refused(lambda: run_model(daily_load(good, UTC, day(1)), settings="s"))


# ================================================================ part 2: the classic number


def test_one_workout_of_100_points_fades_by_the_recursion() -> None:
    run = run_model(daily_load([rec(0, "run", 100.0)], UTC, day(42)))
    fitness, fatigue = series(run, ALL, KEY_FITNESS), series(run, ALL, KEY_FATIGUE)
    # fitness: 100/42 x (41/42)^d.        fatigue: 100/7 x (6/7)^d.
    assert fitness[0] == pytest.approx(2.380952380952, abs=1e-10)
    assert fatigue[0] == pytest.approx(14.285714285714, abs=1e-10)
    assert fitness[1] == pytest.approx(2.324263038549, abs=1e-10)
    assert fatigue[1] == pytest.approx(12.244897959184, abs=1e-10)
    assert fitness[7] == pytest.approx(2.011373267913, abs=1e-10)
    assert fatigue[7] == pytest.approx(4.855952529844, abs=1e-10)
    assert fitness[42] == pytest.approx(0.865371314694, abs=1e-10)
    assert fatigue[42] == pytest.approx(0.022036204573, abs=1e-10)
    assert series(run, ALL, KEY_LOAD) == [100.0] + [0.0] * 42


def test_a_constant_load_is_approached_and_42_days_of_it_give_the_closed_form() -> None:
    forty_two = run_model(daily_load([rec(d, "ride", 100.0) for d in range(42)], UTC, day(41)))
    # 100 x (1 - (41/42)^42) and 100 x (1 - (6/7)^42)
    assert forty_two.value(day(41), ALL, KEY_FITNESS) == pytest.approx(63.654404782840, abs=1e-9)
    assert forty_two.value(day(41), ALL, KEY_FATIGUE) == pytest.approx(99.845746567986, abs=1e-9)
    long = run_model(daily_load([rec(d, "ride", 100.0) for d in range(3000)], UTC, day(2999)))
    fitness = series(long, ALL, KEY_FITNESS)
    assert all(a < b for a, b in pairwise(fitness[:1001]))  # rising all the way
    assert fitness[-1] == pytest.approx(100.0, abs=1e-9)  # short of 100 by 100 x (41/42)^3000: nothing
    assert long.value(day(2999), ALL, KEY_FATIGUE) == pytest.approx(100.0, abs=1e-9)
    assert max(v for v in fitness if v is not None) <= 100.0


def test_form_of_a_day_is_made_from_the_day_before() -> None:
    """Our convention: form on day d = fitness - fatigue of day d-1 (how fresh the day starts)."""
    records = [rec(0, "run", 100.0)]
    run = run_model(daily_load(records, UTC, day(2)))
    form = series(run, ALL, KEY_FORM)
    assert form[0] == 0.0  # nothing before the first day: 0 - 0
    assert form[1] == pytest.approx(-11.904761904762, abs=1e-10)  # 100/42 - 100/7, the numbers of day 0
    assert form[2] == pytest.approx(-9.920634920635, abs=1e-10)  # 100/42 x 41/42 - 100/7 x 6/7
    # The other convention is a setting: the same series, one day earlier.
    today = run_model(daily_load(records, UTC, day(2)), FitnessSettings(form_day=FORM_TODAY))
    same_day = series(today, ALL, KEY_FORM)
    assert same_day[0] == pytest.approx(-11.904761904762, abs=1e-10)
    assert same_day[1] == pytest.approx(-9.920634920635, abs=1e-10)
    assert same_day[:2] == form[1:]
    assert series(today, ALL, KEY_FITNESS) == series(run, ALL, KEY_FITNESS)  # nothing else moves


def test_the_exponential_gain_is_a_setting() -> None:
    run = run_model(daily_load([rec(0, "run", 100.0)], UTC, day(1)), FitnessSettings(gain=GAIN_EXPONENTIAL))
    # gain = 1 - e^(-1/42) = 0.0235283133..., and 1 - e^(-1/7) = 0.1331221002...
    assert run.value(day(0), ALL, KEY_FITNESS) == pytest.approx(2.35283133477, abs=1e-9)
    assert run.value(day(0), ALL, KEY_FATIGUE) == pytest.approx(13.31221002498, abs=1e-9)
    assert run.value(day(1), ALL, KEY_FITNESS) == pytest.approx(2.35283133477 * math.exp(-1 / 42), abs=1e-9)


# ================================================================ part 3: per sport


def mixed_two_days() -> FitnessRun:
    """Day 0: a run of 100 and a ride of 80. Day 1: a strength session of 50."""
    return run_model(daily_load([rec(0, "run", 100.0), rec(0, "ride", 80.0, hour=17),
                                 rec(1, "strength", 50.0)], UTC, day(1)))


def test_each_sport_counts_its_own_load_and_part_of_the_others() -> None:
    run = mixed_two_days()
    assert run.scopes == (ALL, RIDE, RUN, STRENGTH)  # only the sports that have load, in the family order
    j = {scope: run.column(scope) for scope in run.scopes}
    # Run. Fitness counts 100 + 0.25 x 80 (the ride) = 120; strength adds nothing. Fatigue counts
    # 100 + 0.6 x 80 = 148, and the next day 0.6 x 50 (the strength session) = 30.
    assert run.fitness_input[:, j[RUN]].tolist() == [120.0, 0.0]
    assert run.fatigue_input[:, j[RUN]].tolist() == [148.0, 30.0]
    assert series(run, RUN, KEY_LOAD) == [100.0, 0.0]
    assert series(run, RUN, KEY_FITNESS) == pytest.approx([2.857142857143, 2.789115646259], abs=1e-10)
    assert series(run, RUN, KEY_FATIGUE) == pytest.approx([21.142857142857, 22.408163265306], abs=1e-10)
    # Ride. Fitness 80 + 0.25 x 100 = 105; fatigue 80 + 0.6 x 100 = 140, then 30.
    assert run.fitness_input[:, j[RIDE]].tolist() == [105.0, 0.0]
    assert run.fatigue_input[:, j[RIDE]].tolist() == [140.0, 30.0]
    assert series(run, RIDE, KEY_FITNESS) == pytest.approx([2.5, 2.440476190476], abs=1e-10)
    assert series(run, RIDE, KEY_FATIGUE) == pytest.approx([20.0, 21.428571428571], abs=1e-10)
    # Strength stands alone in fitness: 0, then 50. Its fatigue follows the rule of every sport:
    # 0.6 x (100 + 80) = 108, then 50.
    assert run.fitness_input[:, j[STRENGTH]].tolist() == [0.0, 50.0]
    assert run.fatigue_input[:, j[STRENGTH]].tolist() == [108.0, 50.0]
    assert series(run, STRENGTH, KEY_FITNESS) == pytest.approx([0.0, 1.190476190476], abs=1e-10)
    assert series(run, STRENGTH, KEY_FATIGUE) == pytest.approx([15.428571428571, 20.367346938776], abs=1e-10)
    # The classic number: everything summed, no weights. 180, then 50.
    assert series(run, ALL, KEY_LOAD) == [180.0, 50.0]
    assert run.fitness_input[:, j[ALL]].tolist() == run.fatigue_input[:, j[ALL]].tolist() == [180.0, 50.0]
    assert series(run, ALL, KEY_FITNESS) == pytest.approx([4.285714285714, 5.374149659864], abs=1e-10)
    assert series(run, ALL, KEY_FATIGUE) == pytest.approx([25.714285714286, 29.183673469388], abs=1e-10)


def test_multisport_and_other_are_endurance_and_strength_is_not() -> None:
    records = [rec(0, "ride", 100.0), rec(0, "multisport", 40.0), rec(0, "other", 20.0),
               rec(0, "strength", 30.0)]
    run = run_model(daily_load(records, UTC, day(0)))
    assert run.scopes == (ALL, "sport:ride", "sport:other", "sport:multisport", STRENGTH)

    def counted(scope: str) -> tuple[float, float]:
        j = run.column(scope)
        return float(run.fitness_input[0, j]), float(run.fatigue_input[0, j])

    assert counted("sport:ride") == (100 + 0.25 * (40 + 20), 100 + 0.6 * (40 + 20 + 30))  # 115, 154
    assert counted("sport:multisport") == (40 + 0.25 * (100 + 20), 40 + 0.6 * (100 + 20 + 30))  # 70, 130
    assert counted("sport:other") == (20 + 0.25 * (100 + 40), 20 + 0.6 * (100 + 40 + 30))  # 55, 122
    assert counted(STRENGTH) == (30.0, 30 + 0.6 * (100 + 40 + 20))  # 30, 126
    assert counted(ALL) == (190.0, 190.0)
    refused(lambda: run.value(day(0), "sport:run", KEY_FITNESS))  # no run in the history: no such series
    refused(lambda: run.value(day(0), "run", KEY_FITNESS))
    refused(lambda: run.value(day(1), ALL, KEY_FITNESS))  # not a day of the run
    refused(lambda: run.value(day(0), ALL, "freshness"))


def test_the_cross_weights_and_time_constants_are_settings() -> None:
    settings = FitnessSettings(fitness_days=30.0, fatigue_days=5.0, cross_fitness=0.5, cross_fatigue=1.0)
    run = run_model(daily_load([rec(0, "run", 100.0), rec(0, "ride", 80.0)], UTC, day(0)), settings)
    assert run.value(day(0), RUN, KEY_FITNESS) == pytest.approx((100 + 0.5 * 80) / 30)
    assert run.value(day(0), RUN, KEY_FATIGUE) == pytest.approx((100 + 1.0 * 80) / 5)
    for bad in ({"fitness_days": 0.5}, {"fatigue_days": 0.0}, {"cross_fitness": -0.1}, {"cross_fatigue": 1.5},
                {"gain": "fast"}, {"form_day": "tomorrow"}, {"min_fitness_for_form": 0.0},
                {"settle_time_constants": 0.0}, {"fitness_days": math.nan}, {"cross_fitness": True}):
        refused(lambda bad=bad: FitnessSettings(**bad))  # type: ignore[misc]
    assert FitnessSettings.from_dict(settings.to_dict()) == settings
    refused(lambda: FitnessSettings.from_dict({"fitness_days": 42}))


def test_a_sports_form_is_a_percentage_and_has_no_value_under_the_floor() -> None:
    # 100 points of running every day. Run fitness and the classic number are the same series here.
    run = run_model(daily_load([rec(d, "run", 100.0) for d in range(44)], UTC, day(43)))
    # Day 42 is made from day 41, after 42 days of 100: fitness 63.654404782840, fatigue 99.845746567986.
    assert run.value(day(42), ALL, KEY_FORM) == pytest.approx(-36.191341785146, abs=1e-9)  # in points
    assert run.value(day(42), RUN, KEY_FORM) == pytest.approx(-56.855989634362, abs=1e-9)  # in percent
    # Day 43, from day 42: fitness 64.519776097534, fatigue 99.867782772559.
    assert run.value(day(43), RUN, KEY_FORM) == pytest.approx(-54.786313302746, abs=1e-9)
    # The floor is 5 points of fitness. Fitness after n days is 100 x (1 - (41/42)^n): 2.38, 4.70, 6.97.
    # So the form of days 0, 1 and 2 (made from "nothing", day 0 and day 1) has no value; day 3 has one.
    assert [run.value(day(d), RUN, KEY_FORM) is None for d in range(4)] == [True, True, True, False]
    assert [run.form_reason(day(d), RUN) for d in range(4)] == [REASON_NOT_ENOUGH_FITNESS] * 3 + [None]
    assert run.value(day(0), ALL, KEY_FORM) == 0.0  # the classic form is a difference: it always has a value
    # A sport with no fitness at all: never a division by zero, just no value.
    idle = run_model(daily_load([rec(0, "strength", 0.0), rec(0, "run", 50.0)], UTC, day(30)))
    assert idle.scopes == (ALL, RUN)  # a workout of 0 points is no load: no strength series
    rest = run_model(daily_load([rec(0, "run", 50.0), rec(1, "strength", 20.0)], UTC, day(30)))
    assert series(rest, STRENGTH, KEY_FORM) == [None] * 31
    assert not np.isfinite(rest.form[:, rest.column(STRENGTH)]).any()
    # Exactly at the floor counts: with a floor equal to the fitness of day 0, day 1 has a form.
    at_floor = FitnessSettings(min_fitness_for_form=float(run.fitness[0, run.column(RUN)]))
    edge = run_model(daily_load([rec(d, "run", 100.0) for d in range(3)], UTC, day(2)), at_floor)
    assert [edge.value(day(d), RUN, KEY_FORM) is None for d in range(3)] == [True, False, False]


# ================================================================ part 4: settled


def test_a_number_is_settled_once_the_history_is_three_time_constants_long() -> None:
    run = run_model(daily_load([rec(0, "run", 50.0)], UTC, day(130)))
    # Fitness: 3 x 42 = 126 days of history. Day 125 is the 126th day.
    assert [run.settled(day(d), KEY_FITNESS) for d in (0, 124, 125, 130)] == [False, False, True, True]
    # Fatigue: 3 x 7 = 21 days. Day 20 is the 21st.
    assert [run.settled(day(d), KEY_FATIGUE) for d in (0, 19, 20)] == [False, False, True]
    # Form is made from the day before, and needs the longer of the two: one day later than fitness.
    assert [run.settled(day(d), KEY_FORM) for d in (125, 126)] == [False, True]
    assert run.settled(day(0), KEY_LOAD)  # a day's load is a fact
    assert (run.history_days(day(0)), run.history_days(day(125))) == (1, 126)
    today = run_model(daily_load([rec(0, "run", 50.0)], UTC, day(130)), FitnessSettings(form_day=FORM_TODAY))
    assert [today.settled(day(d), KEY_FORM) for d in (124, 125)] == [False, True]
    quick = run_model(daily_load([rec(0, "run", 50.0)], UTC, day(130)),
                      FitnessSettings(settle_time_constants=1.0))
    assert [quick.settled(day(d), KEY_FITNESS) for d in (40, 41)] == [False, True]


# ================================================================ part 5: contributions


def test_the_contributions_of_the_workouts_add_up_to_the_value() -> None:
    records = [rec(0, "run", 100.0, ref=1), rec(0, "ride", 80.0, hour=17, ref=2),
               rec(1, "strength", 50.0, ref=3)]
    daily = daily_load(records, UTC, day(1))
    run = run_model(daily)
    # Run fitness on day 1: the run adds 100/42 x 41/42, the ride 0.25 x 80/42 x 41/42, strength nothing.
    found = contributions(daily, day(1), RUN, KEY_FITNESS)
    assert [(c.record.ref, c.weight, c.days_ago) for c in found.contributions] == [(1, 1.0, 1), (2, 0.25, 1)]
    assert [c.share for c in found.contributions] \
        == pytest.approx([2.324263038549, 0.464852607710], abs=1e-10)
    assert found.carried == 0.0  # a full history starts from nothing
    assert found.value == pytest.approx(run.value(day(1), RUN, KEY_FITNESS), abs=EXACT)
    assert math.fsum(c.share for c in found.contributions) == pytest.approx(found.value, abs=EXACT)
    # Run fatigue on day 1: the run 100/7 x 6/7 = 12.24, the ride 0.6 x 80/7 x 6/7 = 5.88, and today's
    # strength session 0.6 x 50/7 = 4.29. Largest first.
    fatigue = contributions(daily, day(1), RUN, KEY_FATIGUE)
    assert [(c.record.ref, c.weight, c.days_ago) for c in fatigue.contributions] \
        == [(1, 1.0, 1), (2, 0.6, 1), (3, 0.6, 0)]
    assert [c.share for c in fatigue.contributions] \
        == pytest.approx([12.244897959184, 5.877551020408, 4.285714285714], abs=1e-10)
    assert fatigue.value == pytest.approx(run.value(day(1), RUN, KEY_FATIGUE), abs=EXACT)
    # The classic number has no weights; strength fitness counts strength only.
    assert [c.weight for c in contributions(daily, day(1), ALL, KEY_FITNESS).contributions] == [1.0, 1.0, 1.0]
    assert [c.record.ref for c in contributions(daily, day(1), STRENGTH, KEY_FITNESS).contributions] == [3]
    # A day before a workout does not know it.
    assert [c.record.ref for c in contributions(daily, day(0), ALL, KEY_FATIGUE).contributions] == [1, 2]
    refused(lambda: contributions(daily, day(2), ALL, KEY_FITNESS))  # not a day of the series
    refused(lambda: contributions(daily, day(1), ALL, KEY_FORM))
    refused(lambda: contributions(daily, day(1), "sport:golf", KEY_FITNESS))


def test_the_contributions_add_up_over_ten_years_too() -> None:
    records = ten_years()
    daily = daily_load(records, UTC, day(3649))
    run = run_model(daily)
    rng = random.Random(11)  # noqa: S311 (a test's picks, not a secret)
    for _ in range(12):
        when = day(rng.randrange(0, 3650))
        scope = rng.choice(run.scopes)
        key = rng.choice((KEY_FITNESS, KEY_FATIGUE))
        found = contributions(daily, when, scope, key)
        assert found.value == pytest.approx(run.value(when, scope, key), abs=EXACT)
        shares = [c.share for c in found.contributions]
        assert shares == sorted(shares, reverse=True)
        assert math.fsum(shares) + found.carried == pytest.approx(run.value(when, scope, key), abs=EXACT)
    last = contributions(daily, day(3649), "sport:swim", KEY_FITNESS)
    assert last.contributions[0].share >= last.contributions[-1].share > 0


# ================================================================ part 7: going on from a stored day


def test_a_series_continued_from_a_stored_day_is_the_full_run() -> None:
    records = ten_years(days=400)
    until = day(399)
    full = run_model(daily_load(records, UTC, until))
    full_rows = rows_of(full)
    for split in (1, 2, 57, 200, 399):
        state = full.state_at(day(split - 1))
        later = continue_model(state, daily_load(records, UTC, until, since=day(split)))
        assert later.scopes == full.scopes
        assert (later.first_day, later.days) == (day(split), 400 - split)
        for name in ("load", "fitness_input", "fatigue_input", "fitness", "fatigue", "form"):
            whole, part = getattr(full, name)[split:], getattr(later, name)
            assert np.allclose(part, whole, rtol=0.0, atol=EXACT, equal_nan=True), name
            assert np.array_equal(part, whole, equal_nan=True), name  # and in fact to the last bit
        # The rows are the same rows, explanations and all; the state can be read back from stored rows.
        assert rows_of(later) == [row for row in full_rows if row.date >= day(split)]
        day_before = [row for row in full_rows if row.date == day(split - 1)]
        assert state_from_rows(day_before) == state
        assert ModelState.from_dict(state.to_dict()) == state
    # Only the records from the stored day on are needed (with a day's margin: see the README).
    late_only = [r for r in records if r.start >= datetime(2026, 1, 5, tzinfo=UTC) + timedelta(days=199)]
    again = continue_model(full.state_at(day(199)), daily_load(late_only, UTC, until, since=day(200)))
    assert np.array_equal(again.fitness, full.fitness[200:])
    # A sport with no workout after the stored day keeps its series: it fades, and still gets tired.
    one_swim = [*(rec(d, "run", 50.0) for d in range(30)), rec(3, "swim", 40.0)]
    whole = run_model(daily_load(one_swim, UTC, day(29)))
    rest = continue_model(whole.state_at(day(9)), daily_load(one_swim, UTC, day(29), since=day(10)))
    assert rest.scopes == whole.scopes == (ALL, RUN, "sport:swim")
    assert np.array_equal(rest.fitness, whole.fitness[10:])
    assert np.array_equal(rest.form, whole.form[10:], equal_nan=True)
    # Contributions of a continued series: what is left of the state, plus the workouts since.
    since_200 = daily_load(records, UTC, until, since=day(200))
    found = contributions(since_200, day(260), "sport:run", KEY_FITNESS, state=full.state_at(day(199)))
    assert found.carried > 0
    assert found.value == pytest.approx(full.value(day(260), "sport:run", KEY_FITNESS), abs=EXACT)
    # A state that is not of the day before the series would leave days out of the sum: refused.
    for wrong in (198, 200):
        refused(lambda wrong=wrong: contributions(since_200, day(260), "sport:run", KEY_FITNESS,
                                                  state=full.state_at(day(wrong))))
    other = FitnessSettings(fatigue_days=8.0)  # a state of other settings
    refused(lambda: contributions(since_200, day(260), "sport:run", KEY_FITNESS, other,
                                  state=full.state_at(day(199))))


def test_what_cannot_be_continued_is_refused() -> None:
    records = [rec(d, "run", 50.0) for d in range(10)]
    full = run_model(daily_load(records, UTC, day(9)))
    state = full.state_at(day(4))
    refused(lambda: continue_model(state, daily_load(records, UTC, day(9), since=day(6))))  # a day is missing
    refused(lambda: continue_model(state, daily_load(records, UTC, day(9))))  # not a continuation
    other = FitnessSettings(cross_fatigue=0.5)
    refused(lambda: continue_model(state, daily_load(records, UTC, day(9), since=day(5)), other))
    # A sport the state does not know: its series starts on the first day of the history, so the whole
    # history is run again.
    with_swim = [*records, rec(7, "swim", 30.0)]
    refused(lambda: continue_model(state, daily_load(with_swim, UTC, day(9), since=day(5))))
    assert "sport:swim" in run_model(daily_load(with_swim, UTC, day(9))).scopes
    # Rows of two days, or of two models, are not one state.
    rows = rows_of(full)
    refused(lambda: state_from_rows(rows))
    refused(lambda: state_from_rows([]))
    one_day = [row for row in rows if row.date == day(4)]
    refused(lambda: state_from_rows([replace(one_day[1], model_version="0.0.0+other"), *one_day[2:]]))
    refused(lambda: state_from_rows([row for row in one_day if row.key != KEY_FATIGUE]))
    refused(lambda: ModelState(day(4), day(6), {}, "v"))  # the history can't start after the day after
    refused(lambda: ModelState(day(4), day(0), {"sport:run": (1.0, 1.0)}, "v"))  # no "all"
    refused(lambda: ModelState(day(4), day(0), {ALL: (1.0, -1.0)}, "v"))


def test_which_day_moves_when_the_home_zone_changes() -> None:
    late = LoadRecord(datetime(2026, 2, 10, 23, 30, tzinfo=UTC), None, "run", 40.0)  # 00:30 in Budapest
    noon = LoadRecord(datetime(2026, 2, 3, 12, 0, tzinfo=UTC), None, "run", 40.0)  # the same day in both
    watch = LoadRecord(datetime(2026, 1, 20, 23, 30, tzinfo=UTC), 0, "run", 40.0)  # its own offset: stays
    assert first_moved_day([noon, late, watch], UTC, BUDAPEST) == date(2026, 2, 10)  # the earlier of 10, 11
    assert first_moved_day([noon, late, watch], BUDAPEST, UTC) == date(2026, 2, 10)
    assert first_moved_day([noon, watch], UTC, BUDAPEST) is None
    assert first_moved_day([], UTC, BUDAPEST) is None
    refused(lambda: first_moved_day([late], UTC, "Europe/Budapest"))
