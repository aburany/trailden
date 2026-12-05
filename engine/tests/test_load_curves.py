"""Mean-maximal curves: contiguous windows, and what a pause or a hole inside a window does."""

from __future__ import annotations

import numpy as np
import pytest
from load_helpers import day, manual_set

from trailden_engine.load import (
    CHANNEL_GAS,
    CHANNEL_HR,
    CHANNEL_POWER,
    CHANNEL_SWIM,
    DURATIONS_S,
    Method,
    compute_load,
    curves_of,
    mean_maximal,
    prepare_activity,
)
from trailden_engine.testing.arrays import active_of, blocks, make_activity
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit


def power_curve(parts: list[tuple[int, float | None]]):
    activity = make_activity(sport="cycling", power=blocks(parts), active=active_of(parts))
    return curves_of(prepare_activity(activity)).curves[CHANNEL_POWER]


def test_the_durations_are_the_fixed_ones() -> None:
    assert DURATIONS_S == (5, 60, 180, 300, 600, 1200, 1800, 3600)


def test_two_10_minute_efforts_around_a_30_minute_pause_do_not_make_a_20_minute_best() -> None:
    parts = [(600, 300.0), (1800, None), (600, 300.0)]
    curve = power_curve(parts)
    # the best 20 minutes hold one effort (10 min at 300 W) and 10 minutes of the stopped timer: 150 W
    assert curve.value_at(1200) == pytest.approx(150.0)
    assert curve.value_at(1200) != pytest.approx(300.0)
    assert curve.value_at(600) == pytest.approx(300.0)
    assert curve.value_at(1800) == pytest.approx(100.0)  # 600 s x 300 W / 1800 s
    assert curve.value_at(3600) is None  # the activity is only 3000 s long: no window of an hour


def test_a_pause_shorter_than_the_window_is_still_zero_watts_inside_it() -> None:
    # 10 min, a 5-minute pause, 10 min: the best 20 minutes include 5 minutes of pause (0 W)
    parts = [(600, 300.0), (300, None), (600, 300.0)]
    curve = power_curve(parts)
    assert curve.value_at(1200) == pytest.approx((600 + 300) * 300 / 1200)  # 225 W, not 300 W
    assert curve.value_at(300) == pytest.approx(300.0)


def test_the_same_curves_come_from_a_fit_file_with_a_pause() -> None:
    scenario = Scenario((Leg(600, 8.0, power=300), Pause(1800), Leg(600, 8.0, power=300)), sport="cycling")
    from trailden_engine.pipeline import read_activity

    curve = curves_of(prepare_activity(read_activity(to_fit(scenario)))).curves[CHANNEL_POWER]
    assert curve.value_at(1200) == pytest.approx(150.0, abs=1.0)
    assert curve.value_at(600) == pytest.approx(300.0, abs=1.0)


def test_a_hole_inside_the_active_time_voids_every_window_that_holds_it() -> None:
    # 1300 s of 300 W with a 10 s hole (a sensor dropout, timer running) in the middle. Every 20-minute window
    # holds the hole: void, so there is no 20-minute point. The same 10 s with a stopped
    # timer are only zero watts.
    n = 1300
    power = np.full(n, 300.0)
    power[645:655] = np.nan
    active = np.ones(n, dtype=bool)
    hole = mean_maximal(power, active, "power", "W", paused_counts_as_zero=True)
    assert hole.value_at(1200) is None
    assert hole.value_at(600) == pytest.approx(300.0)  # a window clear of the hole

    paused = np.ones(n, dtype=bool)
    paused[645:655] = False
    stopped = mean_maximal(np.where(paused, 300.0, np.nan), paused, "power", "W", paused_counts_as_zero=True)
    assert stopped.value_at(1200) == pytest.approx(1190 * 300 / 1200)  # 297.5


def test_heart_rate_windows_with_a_pause_are_void() -> None:
    parts_hr = [(600, 150.0), (300, None), (600, 150.0)]
    activity = make_activity(sport="cycling", heart_rate=blocks(parts_hr), active=active_of(parts_hr))
    curve = curves_of(prepare_activity(activity)).curves[CHANNEL_HR]
    assert curve.value_at(1200) is None  # every 20-minute window holds the pause
    assert curve.value_at(600) == pytest.approx(150.0)
    assert curve.value_at(5) == pytest.approx(150.0)


def test_speed_counts_a_pause_as_zero_like_power() -> None:
    parts = [(600, 1.0), (300, None), (600, 1.0)]  # 1 m/s: a speed a swimmer has (the top speed is 2.5)
    activity = make_activity(sport="swimming", speed=blocks(parts), active=active_of(parts))
    curve = curves_of(prepare_activity(activity)).curves[CHANNEL_SWIM]
    assert curve.value_at(1200) == pytest.approx(900 * 1.0 / 1200)  # 0.75 m/s


def test_a_window_is_a_run_of_consecutive_seconds_and_the_curve_says_where_it_starts() -> None:
    power = np.concatenate([np.full(100, 100.0), np.full(300, 250.0), np.full(100, 100.0)])
    curve = mean_maximal(power, np.ones(500, dtype=bool), "power", "W", paused_counts_as_zero=True)
    point = curve.point(300)
    assert point is not None
    assert point.value == pytest.approx(250.0)
    assert point.start_s == 100  # seconds after the first grid second
    five = curve.point(5)
    assert five is not None
    assert five.start_s == 100  # a tie goes to the earliest window


def test_a_short_activity_has_no_point_at_a_longer_duration() -> None:
    curve = power_curve([(299, 200.0)])
    assert curve.value_at(180) == pytest.approx(200.0)
    assert curve.value_at(300) is None


def test_the_best_window_in_a_varying_ride_is_found_by_hand() -> None:
    # 100 s at 100 W, 60 s at 400 W, 100 s at 100 W: the best 60 s is the effort, the best 5 s is inside it
    power = np.concatenate([np.full(100, 100.0), np.full(60, 400.0), np.full(100, 100.0)])
    curve = mean_maximal(power, np.ones(260, dtype=bool), "power", "W", paused_counts_as_zero=True)
    assert curve.value_at(5) == pytest.approx(400.0)
    assert curve.value_at(60) == pytest.approx(400.0)
    assert curve.value_at(180) == pytest.approx((60 * 400 + 120 * 100) / 180)  # 60 s effort plus 120 s easy


def test_treadmill_pace_is_left_out_but_a_pool_swim_is_not() -> None:
    n = 1500
    treadmill = make_activity(sport="running", sub_sport="treadmill", speed=np.full(n, 3.5), has_gps=False)
    run = curves_of(prepare_activity(treadmill))
    assert CHANNEL_GAS not in run.curves
    assert run.pace_excluded == "indoor"
    pool = make_activity(sport="swimming", sub_sport="lap_swimming", speed=np.full(n, 1.0), has_gps=False)
    swim = curves_of(prepare_activity(pool))
    assert pool.indoor
    assert swim.curves[CHANNEL_SWIM].value_at(600) == pytest.approx(1.0)
    outdoor = make_activity(sport="running", speed=np.full(n, 3.5), altitude=np.full(n, 10.0))
    assert CHANNEL_GAS in curves_of(prepare_activity(outdoor)).curves


def test_a_swim_speed_made_from_distance_is_not_a_speed_stream_for_the_curves() -> None:
    n = 1500
    distance = np.arange(n, dtype=np.float64)  # 1 m/s, but only as a distance
    swim = make_activity(sport="swimming", sub_sport="open_water", distance=distance)
    prepared = prepare_activity(swim)
    assert prepared.speed_source == "distance"
    assert CHANNEL_SWIM not in curves_of(prepared).curves  # the CSS rule: a real speed stream only
    pace = compute_load(prepared, manual_set()).method_result(Method.SWIM_PACE)  # the load may use it
    assert pace is not None
    assert pace.points == pytest.approx(
        1500 / 3600 * 100, abs=0.1
    )  # 1 m/s is the CSS: 25 minutes, 41.7 points
    real = make_activity(sport="swimming", sub_sport="open_water", speed=np.full(n, 1.0))
    assert curves_of(prepare_activity(real)).curves[CHANNEL_SWIM].value_at(600) == pytest.approx(1.0)


def test_start_is_the_activitys_start_instant() -> None:
    activity = make_activity(sport="cycling", power=np.full(400, 200.0), start=day(3))
    curves = curves_of(prepare_activity(activity))
    assert curves.start == day(3)
    assert curves.start_epoch == int(day(3).timestamp())
