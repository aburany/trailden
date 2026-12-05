"""The cases an independent review of step 5a found, each as a test (the review's letters A to J).

Every activity is made up. Expected numbers are worked out by hand in the test (plain arithmetic on the
scenario), never by calling the code under test. Day 0 is Monday 5 January 2026, 08:00 UTC; the weekly
estimates are made on Mondays at 00:00 UTC, so "the Monday after day d" is a date one can read off a calendar.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from load_helpers import day, manual_set, ride_day

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.load import (
    CHANNEL_GAS,
    CHANNEL_HR,
    CHANNEL_POWER,
    PLAUSIBLE_TOP_SPEED_MPS,
    ActivityCurves,
    Confidence,
    LoadPolicy,
    LoadSettings,
    ManualEntry,
    ManualThresholds,
    Method,
    Reason,
    ThresholdHistory,
    ThresholdSet,
    ThresholdSettings,
    ThresholdValue,
    build_history,
    checked_speed,
    clean_heart_rate,
    compute_load,
    curves_of,
    estimate_thresholds,
    fill_short_holes,
    grade_adjusted_speed,
    load_for_activity,
    mean_maximal,
    normalized,
    prepare_activity,
    thresholds_at,
)
from trailden_engine.load.grade import GradeResult, SpeedResult
from trailden_engine.load.thresholds import (
    BASIS_MANUAL,
    NOTE_COPIED_FROM_RIDE,
    NOTE_COPIED_FROM_RUN,
    NOTE_NO_HARD_EFFORT,
    NOTE_NOT_ESTABLISHED,
    NOTE_RISE_CAPPED,
    NOTE_SINGLE_ACTIVITY,
    _keep_order,
)
from trailden_engine.model import Activity, SourceFormat
from trailden_engine.pipeline import read_activity
from trailden_engine.sports import family
from trailden_engine.testing.arrays import active_of, blocks, make_activity
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_gpx

FTP = "ride.ftp"
CS = "run.critical_speed"
REST = "athlete.resting_hr"


def curves(activities: list[Activity]) -> list[ActivityCurves]:
    return [curves_of(prepare_activity(a)) for a in activities]


def value_at(history: ThresholdHistory, when: datetime, key: str) -> float | None:
    found = thresholds_at(history, when).get(key)
    return None if found is None else found.value


def monday(year: int, month: int, day_of_month: int) -> datetime:
    moment = datetime(year, month, day_of_month, tzinfo=UTC)
    assert moment.weekday() == 0  # a Monday, 00:00 UTC
    return moment


def honest_run(i: float) -> Activity:
    """50 minutes at 2.8 m/s with 20 minutes at 3.2 m/s inside, flat."""
    v = np.full(3000, 2.8)
    v[600:1800] = 3.2
    flat = np.full(3000, 100.0)
    return make_activity(sport="running", speed=v, altitude=flat, start=day(i))


def hr_activity(
    i: float, level: float, *, best20: float | None = None, peak: float | None = None, sport: str = "cycling"
) -> Activity:
    """An hour at heart rate ``level``; optionally 20 minutes at ``best20``, whose last 10 seconds are at
    ``peak`` (so the best 20 minutes average (1190 x best20 + 10 x peak) / 1200)."""
    n = 3600
    hr = np.full(n, float(level))
    if best20 is not None:
        hr[1000:2200] = best20
    if peak is not None:
        hr[2190:2200] = peak
    extra = {"speed": np.full(n, 3.0), "altitude": np.full(n, 100.0)} if sport == "running" else {}
    return make_activity(sport=sport, heart_rate=hr, start=day(i), **extra)


# ================================================================ A. sanity limits on speed, GPS and altitude


def test_the_top_speeds_are_the_table_in_the_readme() -> None:
    assert PLAUSIBLE_TOP_SPEED_MPS == {
        "run": 9.0, "walk_hike": 7.0, "ride": 28.0, "ski": 40.0, "row": 8.0, "swim": 2.5,
        "multisport": 28.0, "strength": 70.0, "other": 70.0,
    }


def drive_home(i: float) -> Activity:
    """40 minutes at 2.8 m/s, 2 minutes at 0.5 m/s, then the watch runs on for 15 minutes in a car at
    14 m/s."""
    v = np.concatenate([np.full(2400, 2.8), np.full(120, 0.5), np.full(900, 14.0)])
    flat = np.full(v.shape[0], 100.0)
    return make_activity(sport="running", speed=v, altitude=flat, start=day(i))


def test_a_drive_home_is_cut_out_of_the_run_and_never_reaches_the_critical_speed() -> None:
    runs = [honest_run(i) for i in range(0, 150, 3)]
    without = build_history(curves(runs))
    with_drive = build_history(curves([*runs, drive_home(31)]))
    for d in (20, 60, 100, 149):  # 0.95 x 3.2 m/s (the best 20 minutes of the honest runs): unchanged
        assert value_at(without, day(d), CS) == pytest.approx(3.04)
        assert value_at(with_drive, day(d), CS) == pytest.approx(3.04)

    prepared = prepare_activity(drive_home(31))
    assert prepared.seconds_cut == 900  # the 15 minutes at 14 m/s
    assert prepared.seconds_active == 2520  # 42 minutes of training are left
    assert prepared.counts == {"implausible_speed_cut": 900}
    marker = curves_of(prepared)
    assert marker.pace_excluded == "implausible_speed"  # what is left is not used as a pace marker
    assert marker.curves[CHANNEL_GAS].value_at(5) == pytest.approx(2.8)  # no 14 m/s best

    result = load_for_activity(drive_home(31), without)
    pace = result.method_result(Method.GRADE_ADJUSTED_PACE)
    assert pace is not None
    # By hand: 2520 training seconds. The 30-second rolling means: 2371 windows of 2.8 m/s, 29 windows across
    # the change (30-k seconds at 2.8 and k at 0.5), 91 windows of 0.5 m/s: 2491 windows.
    fourth = 2371 * 2.8**4 + sum(((2.8 * (30 - k) + 0.5 * k) / 30) ** 4 for k in range(1, 30)) + 91 * 0.5**4
    level = (fourth / 2491) ** 0.25
    expected = 2520 / 3600 * (level / 3.04) ** 2 * 100
    assert expected == pytest.approx(58.0, abs=0.1)  # "about 60 points", not the 1027 of the uncut file
    assert pace.points == pytest.approx(expected, rel=1e-9)
    assert pace.confidence is Confidence.LOW
    assert Reason.IMPLAUSIBLE_SPEED.value in pace.reasons
    assert result.seconds_active == 2520


def test_a_50_minute_run_plus_a_10_minute_drive_scores_what_the_run_alone_scores() -> None:
    speed = np.full(3000, 2.8)
    speed[600:1800] = 3.2
    heart = np.full(3000, 140.0)
    heart[600:1800] = 165.0
    alone = make_activity(sport="running", speed=speed, heart_rate=heart, altitude=np.full(3000, 100.0))
    with_drive = make_activity(
        sport="running",
        speed=np.concatenate([speed, np.full(600, 15.0)]),  # 54 km/h: a car
        heart_rate=np.concatenate([heart, np.full(600, 75.0)]),
        altitude=np.full(3600, 100.0),
    )
    thresholds = manual_set()
    a = compute_load(prepare_activity(alone), thresholds)
    b = compute_load(prepare_activity(with_drive), thresholds)
    assert b.seconds_active == a.seconds_active == 3000  # the 600 s are not training time: not a hole either
    for method in (Method.GRADE_ADJUSTED_PACE, Method.HEART_RATE, Method.FALLBACK):
        one, other = a.method_result(method), b.method_result(method)
        assert one is not None
        assert other is not None
        assert other.points == one.points  # exactly
        assert other.seconds_used == one.seconds_used == 3000
        assert Reason.SOME_SECONDS_MISSING.value not in other.reasons  # cut seconds are not "missing" ones
        assert Reason.IMPLAUSIBLE_SPEED.value in other.reasons
        assert Reason.IMPLAUSIBLE_SPEED.value not in one.reasons
    fallback = b.method_result(Method.FALLBACK)
    assert fallback is not None
    assert fallback.points == pytest.approx(50.0)  # 50 minutes x 60 points an hour, not 60 minutes
    assert b.cleaning == {"implausible_speed_cut": 600}
    # the curves of what is left are the run's own curves
    left, whole = curves_of(prepare_activity(with_drive)), curves_of(prepare_activity(alone))
    for channel in (CHANNEL_GAS, CHANNEL_HR):
        for seconds in (5, 300, 1200, 1800):
            assert left.curves[channel].value_at(seconds) == whole.curves[channel].value_at(seconds)


def test_the_80_percent_rule_is_about_the_training_time_not_the_cut_time() -> None:
    # 20 minutes of running, then 40 minutes in a car: two thirds of the file are cut, and the heart rate of
    # the 20 minutes still covers 100 % of what is left
    n = 3600
    speed = np.concatenate([np.full(1200, 3.0), np.full(2400, 20.0)])
    activity = make_activity(
        sport="running", speed=speed, heart_rate=np.full(n, 150.0), altitude=np.full(n, 100.0)
    )
    result = compute_load(prepare_activity(activity), manual_set())
    by_hr = result.method_result(Method.HEART_RATE)
    assert by_hr is not None
    assert by_hr.possible
    assert (by_hr.seconds_used, by_hr.seconds_active) == (1200, 1200)


def test_a_few_seconds_over_the_top_speed_are_a_glitch_not_a_drive() -> None:
    # 29 seconds at 12 m/s inside a run: under the 30 s that make a stretch "sustained". Dropped, not cut.
    speed = np.full(1800, 3.0)
    speed[900:929] = 12.0
    prepared = prepare_activity(make_activity(sport="running", speed=speed, altitude=np.full(1800, 100.0)))
    assert prepared.seconds_cut == 0
    assert prepared.seconds_active == 1800
    assert prepared.counts == {"speed_glitch": 29}
    assert np.nanmax(prepared.speed) == 3.0
    # exactly 30 seconds are a stretch: cut
    speed[900:930] = 12.0
    again = prepare_activity(make_activity(sport="running", speed=speed, altitude=np.full(1800, 100.0)))
    assert again.seconds_cut == 30
    assert again.seconds_active == 1770
    # the same 12 m/s (43 km/h) on a bike are nothing special
    ride = prepare_activity(make_activity(sport="cycling", speed=speed, power=np.full(1800, 200.0)))
    assert ride.seconds_cut == 0
    assert ride.counts == {}


def gps_run(jump_m: float, *, n: int = 3600, v: float = 3.0, at: int = 1800, i: float = 0) -> Activity:
    """A flat run known only by its distance (the GPX path), with one GPS point ``jump_m`` off the line: the
    summed distance gains the way out and the way back."""
    d = v * np.arange(n, dtype=np.float64)
    if jump_m:
        d[at:] += jump_m
        d[at + 1:] += jump_m
    flat = np.full(n, 100.0)
    return make_activity(
        sport="running", distance=d, altitude=flat, start=day(i), fmt=SourceFormat.GPX
    )


@pytest.mark.parametrize("jump_m", [50.0, 150.0, 300.0])
def test_a_stray_gps_point_does_not_change_an_hour_at_critical_speed(jump_m: float) -> None:
    prepared = prepare_activity(gps_run(jump_m))
    assert prepared.speed_source == "distance"
    assert prepared.counts == {"speed_glitch": 2}  # the step out and the step back
    assert prepared.seconds_cut == 0
    pace = compute_load(prepared, manual_set()).method_result(Method.GRADE_ADJUSTED_PACE)
    assert pace is not None
    assert pace.points == pytest.approx(100.0, abs=1e-6)  # an hour at 3.0 m/s = the critical speed
    best = curves_of(prepared).curves[CHANNEL_GAS]
    for seconds in (5, 180, 1200):  # was 123 m/s over 5 s for the 300 m point
        assert best.value_at(seconds) == pytest.approx(3.0, abs=1e-9)


def test_a_stray_gps_point_in_one_file_does_not_move_the_critical_speed_of_a_season() -> None:
    runs = [honest_run(i) for i in range(0, 120, 3)]
    bad = gps_run(300.0, n=3000, v=2.8, i=31)
    without, with_bad = build_history(curves(runs)), build_history(curves([*runs, bad]))
    for d in (20, 60, 119):
        assert value_at(with_bad, day(d), CS) == pytest.approx(3.04)
        assert value_at(without, day(d), CS) == pytest.approx(3.04)


def test_speed_made_from_distance_takes_its_steps_from_inside_active_time_only() -> None:
    # steps of 3 m; the first, a middle and the last second: always the mean of the steps around, never a
    # step from outside the grid
    made = checked_speed(None, 3.0 * np.arange(10.0), np.ones(10, dtype=bool), 9.0)
    assert made.source == "distance"
    assert np.allclose(made.speed, 3.0)
    assert not made.cut.any()


@pytest.mark.parametrize("step_m", [15.0, 40.0])
def test_an_altitude_step_across_a_pause_is_a_break_no_grade_is_taken_across_it(step_m: float) -> None:
    # 30 minutes at the critical speed, a 10-minute pause in which the barometer re-calibrates, then 30
    # minutes more
    n = 3600 + 600
    active = np.ones(n, dtype=bool)
    active[1800:2400] = False
    altitude = np.full(n, 100.0)
    altitude[2400:] += step_m
    activity = make_activity(
        sport="running", speed=np.where(active, 3.0, np.nan), altitude=np.where(active, altitude, np.nan),
        active=active,
    )
    prepared = prepare_activity(activity)
    assert prepared.counts == {"altitude_break": 1}
    assert np.nanmax(prepared.gas) == pytest.approx(3.0)  # was 14.7 m/s for the 40 m step
    pace = compute_load(prepared, manual_set()).method_result(Method.GRADE_ADJUSTED_PACE)
    assert pace is not None
    assert pace.points == pytest.approx(100.0, abs=1e-6)  # was 178.8


@pytest.mark.parametrize("step_m", [15.0, 40.0])
def test_an_altitude_step_with_the_timer_running_is_a_break_too(step_m: float) -> None:
    n = 3600
    altitude = np.full(n, 100.0)
    altitude[1800:] += step_m  # a wet barometer port: 15 or 40 m in one second
    speed = np.full(n, 3.0)
    prepared = prepare_activity(make_activity(sport="running", speed=speed, altitude=altitude))
    assert prepared.counts == {"altitude_break": 1}
    pace = compute_load(prepared, manual_set()).method_result(Method.GRADE_ADJUSTED_PACE)
    assert pace is not None
    assert pace.points == pytest.approx(100.0, abs=1e-6)
    # with the rule off (no vertical speed is "impossible"), the same step is read as a wall to run up
    distance = 3.0 * np.arange(n, dtype=np.float64)
    everyone = np.ones(n, dtype=bool)
    off = grade_adjusted_speed(speed, distance, altitude, everyone, indoor=False, max_vertical_speed=1e9)
    assert off.breaks == 0
    assert np.nanmax(off.gas) > 5.0
    on = grade_adjusted_speed(speed, distance, altitude, everyone, indoor=False)
    assert on.breaks == 1
    assert np.allclose(on.gas, 3.0)


def test_a_small_drift_across_a_pause_and_a_steep_honest_hill_are_no_breaks() -> None:
    # 2 m of drift over a pause: under 3 m, so the grade is still taken across it
    n = 1200
    active = np.ones(n, dtype=bool)
    active[500:700] = False
    altitude = np.full(n, 100.0)
    altitude[700:] += 2.0
    run = make_activity(
        sport="running", speed=np.where(active, 3.0, np.nan), altitude=np.where(active, altitude, np.nan),
        active=active,
    )
    assert "altitude_break" not in prepare_activity(run).counts
    # a 30 % hill run down at 5 m/s drops 1.5 m a second: honest
    t = np.arange(600, dtype=np.float64)
    steep = grade_adjusted_speed(
        np.full(600, 5.0), 5.0 * t, 500.0 - 1.5 * t, np.ones(600, dtype=bool), indoor=False
    )
    assert steep.breaks == 0
    assert np.allclose(steep.grade, -0.3, atol=1e-9)


# ================================================================ B. rises and holds


def absurd_file_season() -> list[Activity]:
    """Two years of rides every second day; an honest hard 20 minutes at 280 W every two weeks; and on day 30
    one file with 20 minutes at 520 W (someone else's power meter)."""
    rides = []
    for i in range(0, 730, 2):
        hard = 280.0 if i % 14 == 0 else None
        rides.append(ride_day(i, hard_w=520.0 if i == 30 else hard))
    return rides


def test_one_absurd_520_watt_file_never_sets_the_ftp() -> None:
    history = build_history(curves(absurd_file_season()))
    values = [s.values[FTP].value for s in history.sets]
    # 0.95 x 280 = 266; the 520 W file alone may lift it by 5 %: 1.05 x 266 = 279.3; never 0.95 x 520 = 494
    assert values == pytest.approx([266.0, 279.3, 266.0])
    assert max(values) < 280.0
    lifted, back = history.sets[1], history.sets[2]
    assert lifted.valid_from == monday(2026, 2, 9)  # the Monday after day 30
    assert lifted.values[FTP].notes == (NOTE_SINGLE_ACTIVITY, NOTE_RISE_CAPPED)
    # day 30 leaves the 90-day window after day 120: the next Monday is 11 May (day 125.67). 13 weeks.
    assert back.valid_from == monday(2026, 5, 11)
    assert back.valid_from - lifted.valid_from == timedelta(weeks=13)
    assert value_at(history, day(720), FTP) == pytest.approx(266.0)
    # An honest ride near the end is measured against 266 W, not 494 W. Its normalised power by hand: 600 s
    # at 150 W, 1200 s at 280 W, 2100 s at 150 W give 3871 windows of 30 s: 571 + 2071 at 150 W, 1171 at
    # 280 W, and 29 on each of the two changes (30-k seconds at 150 W and k at 280 W).
    across = sum(((150 * (30 - k) + 280 * k) / 30) ** 4 for k in range(1, 30))
    normalised = (((571 + 2071) * 150**4 + 1171 * 280**4 + 2 * across) / 3871) ** 0.25
    assert normalised == pytest.approx(217.6, abs=0.1)
    honest = load_for_activity(ride_day(721, hard_w=280.0), history).method_result(Method.POWER)
    assert honest is not None
    assert honest.intensity_factor == pytest.approx(normalised / 266.0, rel=1e-9)  # was 217.6 / 494


def test_the_step_one_activity_may_lift_a_value_is_not_taken_again_each_week() -> None:
    # the first 120 days: the file is in the window at every weekly estimate
    history = build_history(curves(absurd_file_season()[:60]))
    assert [s.values[FTP].value for s in history.sets] == pytest.approx([266.0, 279.3])  # one step, once


def injury_season() -> list[Activity]:
    """Hard 280 W efforts every two weeks to day 90, nothing at all for 180 days, then back: rides every
    second day from day 270 with a hard 20 minutes at 230 W every two weeks (days 280, 294, 308, ...)."""
    before = [ride_day(i, hard_w=280.0 if i % 14 == 0 else None) for i in range(0, 91, 2)]
    after = [ride_day(i, hard_w=230.0 if i % 7 == 0 else None) for i in range(270, 640, 2)]
    return before + after


def test_after_an_injury_break_the_ftp_comes_down_to_what_the_new_efforts_say() -> None:
    history = build_history(curves(injury_season()))
    assert [s.values[FTP].value for s in history.sets] == pytest.approx([266.0, 218.5])  # 0.95 x 230 = 218.5
    # held through the break (a window with no data keeps the last value) and through the first comeback weeks
    assert value_at(history, day(200), FTP) == pytest.approx(266.0)
    assert value_at(history, day(295), FTP) == pytest.approx(266.0)
    # the second hard comeback effort is on day 294; the Monday after it is 2 November (day 300.67)
    down = history.sets[1]
    assert down.valid_from == monday(2026, 11, 2)
    assert down.valid_from - day(270) < timedelta(weeks=5)  # 4.4 weeks after the first ride back
    assert value_at(history, day(630), FTP) == pytest.approx(218.5)
    back = load_for_activity(ride_day(631, hard_w=230.0), history).method_result(Method.POWER)
    held = load_for_activity(ride_day(299, hard_w=230.0), history).method_result(Method.POWER)
    assert back is not None
    assert held is not None
    # the same ride against the right FTP: (266 / 218.5)^2 times the points
    assert back.points == pytest.approx(held.points * (266.0 / 218.5) ** 2, rel=1e-9)


def test_one_hard_effort_alone_ends_a_hold_after_four_weekly_estimates() -> None:
    # after the break only ONE hard effort (day 280, Monday 12 October): no second one to agree with. The
    # weekly estimates of 19 and 26 October and of 2 and 9 November all say 218.5 W: on the fourth the value
    # follows.
    before = [ride_day(i, hard_w=280.0 if i % 14 == 0 else None) for i in range(0, 91, 2)]
    after = [ride_day(i, hard_w=230.0 if i == 280 else None) for i in range(270, 340, 2)]
    history = build_history(curves(before + after))
    assert [s.values[FTP].value for s in history.sets] == pytest.approx([266.0, 218.5])
    assert history.sets[1].valid_from == monday(2026, 11, 9)
    two = build_history(curves(before + after), settings=ThresholdSettings(hold_end_weeks=2))
    assert two.sets[1].valid_from == monday(2026, 10, 26)


def test_one_race_12_percent_over_the_weekly_efforts_does_not_freeze_the_ftp() -> None:
    # a hard 20 minutes at 250 W every week; on day 28 a race: 281 W
    rides = [
        ride_day(i, hard_w=(281.0 if i == 28 else 250.0) if i % 7 == 0 else None) for i in range(0, 400, 2)
    ]
    history = build_history(curves(rides))
    # 0.95 x 250 = 237.5; one race alone: 1.05 x 237.5 = 249.375, not 0.95 x 281 = 266.95; then back
    assert [s.values[FTP].value for s in history.sets] == pytest.approx([237.5, 249.375, 237.5])
    assert history.sets[1].valid_from == monday(2026, 2, 9)
    # the race leaves the window after day 118: Monday 4 May (day 118.67). 12 weeks, not a year.
    assert history.sets[2].valid_from == monday(2026, 5, 4)
    assert value_at(history, day(390), FTP) == pytest.approx(237.5)
    found = estimate_thresholds(curves(rides), day(390))[FTP]
    assert found.confidence is Confidence.HIGH  # was low, "no hard effort", against the frozen value
    assert found.notes == ()


def test_a_bigger_rise_is_taken_in_full_once_a_second_activity_supports_it() -> None:
    rides = [ride_day(i, hard_w={2: 280.0, 32: 280.0, 62: 300.0, 92: 300.0}.get(i)) for i in range(120)]
    history = build_history(curves(rides))
    # 300 W is 7 % over 280 W. One ride: capped at 1.05 x 266 = 279.3. Two rides that agree: 0.95 x 300 = 285.
    assert [s.values[FTP].value for s in history.sets] == pytest.approx([266.0, 279.3, 285.0])
    assert history.sets[1].valid_from == monday(2026, 3, 9)  # after day 62
    assert history.sets[2].valid_from == monday(2026, 4, 13)  # after day 92


def strap_spike_season(spike_days: tuple[float, ...]) -> list[Activity]:
    """Rides every second day at 130 bpm; every third one has 20 minutes at 165 and a true peak of 186. On
    ``spike_days`` an easy ride has a 20-second strap spike at 222 bpm in the middle (not at the start)."""
    rides = [
        hr_activity(i, 130, best20=165 if i % 6 == 0 else None, peak=186 if i % 6 == 0 else None)
        for i in range(0, 800, 2)
    ]
    for i in spike_days:
        spiked = hr_activity(i, 130)
        spiked.streams.channels["heart_rate"][1500:1520] = 222.0
        rides.append(spiked)
    return rides


def test_two_rides_with_a_strap_spike_lift_the_max_heart_rate_by_5_percent_at_most_and_not_for_ever() -> None:
    key = "ride.max_hr"
    history = build_history(curves(strap_spike_season((40.5, 44.5))))
    changes = [(s.valid_from, s.values[key].value) for s in history.sets]
    values = [v for _, v in changes]
    # 186 is the true peak. With two spike files the second highest peak is 222; the third (186) is its
    # witness, so the rise is capped: 1.05 x 186 = 195.3. Was 222, for ever.
    assert values == pytest.approx([186.0, 195.3, 186.0])
    assert changes[1][0] == monday(2026, 2, 23)  # the Monday after the second spike ride (day 44.5)
    # a year later one spike ride has left the 365-day window: the second highest peak is 186 again
    assert changes[2][0] == monday(2027, 2, 15)
    assert changes[2][0] - changes[1][0] == timedelta(weeks=51)


def test_one_ride_with_a_strap_spike_does_not_move_the_max_heart_rate_at_all() -> None:
    history = build_history(curves(strap_spike_season((40.5,))))
    assert {s.values["ride.max_hr"].value for s in history.sets} == {186.0}


def easy_winter(with_hr: bool) -> list[Activity]:
    """17 weeks with a hard 20 minutes at 280 W (172 bpm) every week, then 18 weeks (4 months) of easy rides
    only: 150 W, 120 bpm."""
    season = [
        ride_day(i, hard_w=280.0 if i % 7 == 0 else None, hard_hr=172.0 if i % 7 == 0 else None,
                 with_hr=with_hr)
        for i in range(0, 119)
    ]
    winter = [ride_day(i, with_hr=with_hr) for i in range(119, 245)]
    return season + winter


@pytest.mark.parametrize("with_hr", [True, False])
def test_an_easy_winter_after_a_season_of_hard_efforts_keeps_the_seasons_ftp(with_hr: bool) -> None:
    all_curves = curves(easy_winter(with_hr))
    history = build_history(all_curves)
    assert {s.values[FTP].value for s in history.sets} == {266.0}  # 0.95 x 280, from the first week on
    # day 240: the last hard effort (day 112) left the 90-day window 38 days ago; the easy rides say nothing
    assert value_at(history, day(240), FTP) == pytest.approx(266.0)
    found = estimate_thresholds(all_curves, day(240), reference={FTP: 266.0})[FTP]
    assert found.value == pytest.approx(142.5)  # 0.95 x 150 W: what the window alone would say
    assert found.confidence is Confidence.LOW
    assert NOTE_NO_HARD_EFFORT in found.notes
    if with_hr:  # the heart-rate values are held the same way
        assert value_at(history, day(240), "ride.threshold_hr") == pytest.approx(0.95 * 172.0)
        assert value_at(history, day(240), "ride.max_hr") == pytest.approx(172.0)


def test_honest_progress_is_followed_within_a_week_and_the_2_percent_noise_rule() -> None:
    # a hard 20 minutes every week (days 0, 7, 14, ...), each a little better: 250 W rising by 10 % over 13
    # weeks to 275 W, then level. The estimate of week k is 237.5 x (1 + k / 130).
    def watts(week: int) -> float:
        return 250.0 * (1 + 0.10 * min(week, 13) / 13)

    rides = [ride_day(i, hard_w=watts(i // 7) if i % 7 == 0 else None) for i in range(0, 120)]
    history = build_history(curves(rides))
    # a new entry needs 2 %: weeks 3, 6, 9 and 12 are the first to be 2 % over the value in force
    expected = [237.5 * (1 + k / 130) for k in (0, 3, 6, 9, 12)]
    assert [s.values[FTP].value for s in history.sets] == pytest.approx(expected)
    assert [s.valid_from for s in history.sets[1:]] == [
        day(7 * k) + timedelta(days=6, hours=16) for k in (3, 6, 9, 12)  # the Monday after that effort
    ]
    for week in range(17):
        after_monday = day(7 * week + 6.9)
        in_force = value_at(history, after_monday, FTP)
        assert in_force is not None
        best_so_far = 0.95 * watts(week)
        assert 0.98 * best_so_far < in_force <= best_so_far + 1e-9  # never ahead, never 2 % behind
    for s in history.sets[1:]:
        assert s.values[FTP].notes == ()  # last week's effort is the second witness: no cap


# ================================================================ C. threshold heart rate stays under the max


def test_threshold_heart_rate_stays_below_max_heart_rate_when_a_steady_year_follows_a_race_season() -> None:
    # days 0-119: every third ride has 20 minutes at 180 bpm and a peak of 188. Then 500 days of steady
    # riding: 20 minutes at 150, peaks of 170. Before, the max fell to 170 while the threshold was held at
    # 171, and every later ride lost its heart-rate load ("invalid_threshold").
    rides = [
        hr_activity(i, 130, best20=180 if i % 6 == 0 else None, peak=188 if i % 6 == 0 else None)
        for i in range(0, 120, 2)
    ]
    rides += [
        hr_activity(i, 125, best20=150 if i % 6 == 0 else None, peak=170 if i % 6 == 0 else None)
        for i in range(120, 620, 2)
    ]
    history = build_history(curves(rides))
    for stored in history.sets:
        assert stored.values["ride.threshold_hr"].value < stored.values["ride.max_hr"].value
    threshold = 0.95 * (1190 * 180 + 10 * 188) / 1200  # 171.06: the peak is inside the best 20 minutes
    for d in (100, 300, 480, 500, 600):
        # 150 bpm for 20 minutes is under 85 % of 188 (159.8): not a hard effort, so both values are held
        assert value_at(history, day(d), "ride.max_hr") == pytest.approx(188.0)
        assert value_at(history, day(d), "ride.threshold_hr") == pytest.approx(threshold)
        steady = load_for_activity(hr_activity(d + 0.3, 125, best20=150), history)
        assert steady.picked_method is Method.HEART_RATE
        assert Reason.INVALID_THRESHOLD.value not in steady.picked_reasons


def test_when_later_hard_efforts_are_lower_both_heart_rates_come_down_and_stay_in_order() -> None:
    rides = [
        hr_activity(i, 130, best20=180 if i % 6 == 0 else None, peak=188 if i % 6 == 0 else None)
        for i in range(0, 120, 2)
    ]
    rides += [  # 165 bpm is over 85 % of 188: hard efforts that fall short of the old values
        hr_activity(i, 125, best20=165 if i % 6 == 0 else None, peak=176 if i % 6 == 0 else None)
        for i in range(120, 620, 2)
    ]
    history = build_history(curves(rides))
    for stored in history.sets:
        assert stored.values["ride.threshold_hr"].value < stored.values["ride.max_hr"].value
    assert value_at(history, day(600), "ride.threshold_hr") == pytest.approx(
        0.95 * (1190 * 165 + 10 * 176) / 1200  # 156.84
    )
    assert value_at(history, day(600), "ride.max_hr") == pytest.approx(176.0)


def test_two_typed_in_heart_rates_that_do_not_fit_are_refused() -> None:
    manual = ManualThresholds(
        (ManualEntry("ride.threshold_hr", 172.0, day(0)), ManualEntry("ride.max_hr", 170.0, day(10)))
    )
    with pytest.raises(EngineError) as caught:
        build_history([], manual)
    assert caught.value.code is ErrorCode.INVALID_INPUT


def test_an_estimate_that_does_not_fit_a_typed_in_value_is_left_out() -> None:
    rides = [
        hr_activity(i, 130, best20=180 if i % 6 == 0 else None, peak=188 if i % 6 == 0 else None)
        for i in range(0, 60, 2)
    ]
    plain = build_history(curves(rides))
    threshold = 0.95 * (1190 * 180 + 10 * 188) / 1200  # 171.06
    assert value_at(plain, day(50), "ride.threshold_hr") == pytest.approx(threshold)
    assert value_at(plain, day(50), "ride.max_hr") == pytest.approx(188.0)
    # a typed-in max of 165 from day 20: the estimated threshold (171) can't stand next to it
    low_max = build_history(curves(rides), ManualThresholds((ManualEntry("ride.max_hr", 165.0, day(20)),)))
    assert value_at(low_max, day(10), "ride.threshold_hr") == pytest.approx(threshold)  # before that date
    after = thresholds_at(low_max, day(50))
    assert after.get("ride.max_hr").value == 165.0  # type: ignore[union-attr]
    assert after.get("ride.threshold_hr") is None
    # a typed-in threshold of 190: the estimated max (188) is the one that yields
    high_thr = build_history(
        curves(rides), ManualThresholds((ManualEntry("ride.threshold_hr", 190.0, day(20)),))
    )
    after = thresholds_at(high_thr, day(50))
    assert after.get("ride.threshold_hr").value == 190.0  # type: ignore[union-attr]
    assert after.get("ride.max_hr") is None


def test_of_two_estimates_that_do_not_fit_the_weaker_one_is_left_out() -> None:
    def estimate(value: float, confidence: Confidence, made: int) -> ThresholdValue:
        return ThresholdValue(value, confidence, "x", 3, day(made - 90), day(made))

    thr, top = "ride.threshold_hr", "ride.max_hr"
    surer = {thr: estimate(171, Confidence.HIGH, 50), top: estimate(170, Confidence.MEDIUM, 60)}
    _keep_order(surer)
    assert set(surer) == {thr}  # the less sure one goes
    newer = {thr: estimate(171, Confidence.MEDIUM, 50), top: estimate(170, Confidence.MEDIUM, 60)}
    _keep_order(newer)
    assert set(newer) == {top}  # equally sure: the older estimate goes
    fine = {thr: estimate(160, Confidence.LOW, 50), top: estimate(170, Confidence.HIGH, 60)}
    _keep_order(fine)
    assert len(fine) == 2


# ================================================================ D. copied heart rates, one resting value


def test_hiking_heart_rates_do_not_flip_to_the_ride_values_during_a_running_break() -> None:
    def block(first: int, last: int, with_runs: bool) -> list[Activity]:
        made = []
        for i in range(first, last, 2):
            hard = i % 6 == 0
            if with_runs:
                made.append(hr_activity(i, 130, sport="running", best20=175 if hard else None,
                                        peak=185 if hard else None))
            made.append(hr_activity(i + 0.5, 120, best20=160 if hard else None, peak=172 if hard else None))
        return made

    # runs and rides to day 120, rides only to day 330 (a running injury), runs again after
    history = build_history(curves(block(0, 120, True) + block(120, 330, False) + block(330, 420, True)))
    for d in (100, 200, 250, 320, 400):
        found = thresholds_at(history, day(d + 0.25))
        other, run = found.get("other.threshold_hr"), found.get("run.threshold_hr")
        assert other is not None
        assert run is not None
        # 166.33, in force all along: a window with no runs keeps the last value
        assert run.value == pytest.approx(0.95 * (1190 * 175 + 10 * 185) / 1200)
        assert other.value == run.value  # was the ride's 152 on days 250 and 320
        assert NOTE_COPIED_FROM_RUN in other.notes
        top = found.get("other.max_hr")
        assert top is not None
        assert top.value == pytest.approx(185.0)  # the higher of run (185) and ride (172)
        swim = found.get("swim.threshold_hr")
        assert swim is not None
        assert swim.value == run.value


def test_a_copied_value_is_never_missing_when_its_source_is_in_force() -> None:
    # the three highest peaks differ by more than 5 bpm, so the ride max is only "medium"; a copy is one
    # level less sure ("low"), which used to keep it out of the history: a hike then had no max at all
    peaks = {0: 190.0, 6: 183.0, 12: 176.0}
    rides = [
        hr_activity(i, 130, best20=165 if i % 6 == 0 else None,
                    peak=peaks.get(i, 170.0 if i % 6 == 0 else None))
        for i in range(0, 120, 2)
    ]
    history = build_history(curves(rides))
    found = thresholds_at(history, day(100))
    ride_max, other_max = found.get("ride.max_hr"), found.get("other.max_hr")
    assert ride_max is not None
    assert other_max is not None
    assert ride_max.value == pytest.approx(183.0)  # the second highest
    assert ride_max.confidence is Confidence.MEDIUM
    assert other_max.value == ride_max.value
    assert other_max.confidence is Confidence.LOW
    assert NOTE_COPIED_FROM_RIDE in other_max.notes
    hike = make_activity(sport="hiking", heart_rate=np.full(7200, 135.0), start=day(100) + timedelta(hours=7))
    result = load_for_activity(hike, history)
    assert result.picked_method is Method.HEART_RATE  # was the fallback, "missing_threshold"
    assert result.picked_confidence is Confidence.LOW


def test_manual_run_heart_rates_reach_hiking_and_swimming_and_resting_is_one_value() -> None:
    runs = [
        hr_activity(i, 135, sport="running", best20=150 if i % 6 == 0 else None,
                    peak=165 if i % 6 == 0 else None)
        for i in range(0, 60, 2)
    ]
    manual = ManualThresholds(tuple(
        ManualEntry(key, value, day(-1))
        for key, value in (("run.threshold_hr", 172.0), ("run.max_hr", 192.0), (REST, 48.0))
    ))
    found = thresholds_at(build_history(curves(runs), manual), day(50))
    for group in ("other", "swim"):
        thr, top = found.get(f"{group}.threshold_hr"), found.get(f"{group}.max_hr")
        assert thr is not None
        assert top is not None
        assert (thr.value, top.value) == (172.0, 192.0)  # were 142.6 and 165: the week's estimate
        assert thr.basis == top.basis == BASIS_MANUAL
        assert thr.confidence is Confidence.MEDIUM  # a copy: one level under the typed-in value
        assert NOTE_COPIED_FROM_RUN in thr.notes
    rest = found.get(REST)
    assert rest is not None
    assert (rest.value, rest.basis) == (48.0, BASIS_MANUAL)
    assert not [key for key in found.values if key.endswith("resting_hr") and key != REST]
    hike = make_activity(sport="hiking", heart_rate=np.full(3600, 135.0), start=day(50))
    by_hr = compute_load(prepare_activity(hike), found).method_result(Method.HEART_RATE)
    assert by_hr is not None
    assert Reason.ASSUMED_RESTING_HR.value not in by_hr.reasons
    # by hand: HRr = (135 - 48) / (192 - 48), threshold HRr = (172 - 48) / (192 - 48); TRIMP ratio x 100
    hrr, at_threshold = 87 / 144, 124 / 144
    expected = hrr * np.exp(1.92 * hrr) / (at_threshold * np.exp(1.92 * at_threshold)) * 100
    assert by_hr.points == pytest.approx(expected, rel=1e-9)


def test_a_value_typed_in_for_hiking_itself_wins_over_the_copy() -> None:
    manual = ManualThresholds((
        ManualEntry("run.threshold_hr", 172.0, day(0)), ManualEntry("run.max_hr", 192.0, day(0)),
        ManualEntry("other.threshold_hr", 160.0, day(0)),
    ))
    found = thresholds_at(build_history([], manual), day(5))
    other = found.get("other.threshold_hr")
    assert other is not None
    assert (other.value, other.confidence, other.notes) == (160.0, Confidence.HIGH, ())
    assert found.get("other.max_hr").value == 192.0  # type: ignore[union-attr]


def test_a_resting_heart_rate_per_group_is_no_longer_a_key() -> None:
    with pytest.raises(EngineError) as caught:
        ManualEntry("ride.resting_hr", 50.0, day(0))
    assert caught.value.code is ErrorCode.INVALID_INPUT


# ================================================================ E. confidence needs a hard effort


def test_easy_rides_alone_give_no_ftp_and_the_first_hard_effort_dates_it_back() -> None:
    # 150 W every second day; the first hard 20 minutes (280 W) on day 60
    easy = [ride_day(i) for i in range(0, 60, 2)]
    later = [ride_day(60, hard_w=280.0)] + [ride_day(i) for i in range(62, 90, 2)]
    thin = build_history(curves(easy))
    assert thin.sets == ()  # was 142.5 W at "high" confidence
    found = estimate_thresholds(curves(easy), day(59))[FTP]
    assert found.value == pytest.approx(142.5)
    assert found.confidence is Confidence.LOW
    assert NOTE_NO_HARD_EFFORT in found.notes
    early = load_for_activity(ride_day(10), thin)
    assert early.picked_method is Method.FALLBACK  # no threshold yet: not 120 points for an easy hour
    history = build_history(curves(easy + later))
    for d in (0, 30, 59, 70):
        assert value_at(history, day(d), FTP) == pytest.approx(266.0)
    power = load_for_activity(ride_day(10), history).method_result(Method.POWER)
    assert power is not None
    # 3900 s at 150 W against 266 W: 3900 / 3600 x (150 / 266)^2 x 100
    assert power.points == pytest.approx(3900 / 3600 * (150 / 266) ** 2 * 100, rel=1e-9)
    assert power.points == pytest.approx(34.45, abs=0.01)


def test_six_easy_weeks_give_no_heart_rate_thresholds() -> None:
    rides = [hr_activity(i, 125) for i in range(0, 42, 2)]
    all_curves = curves(rides)
    assert build_history(all_curves).sets == ()  # were max 127 and threshold 119, both "high"
    found = estimate_thresholds(all_curves, day(42))
    assert found["ride.max_hr"].confidence is Confidence.LOW
    assert NOTE_NOT_ESTABLISHED in found["ride.max_hr"].notes  # every ride reaches this "maximum"
    assert found["ride.threshold_hr"].confidence is Confidence.LOW
    easy = load_for_activity(hr_activity(20, 125), build_history(all_curves))
    by_hr = easy.method_result(Method.HEART_RATE)
    assert by_hr is not None
    assert not by_hr.possible  # was 131.8 points for an easy hour
    assert by_hr.reasons == (Reason.MISSING_THRESHOLD.value,)


def test_a_typed_in_max_is_what_easy_rides_are_judged_against() -> None:
    rides = [hr_activity(i, 125) for i in range(0, 42, 2)]
    manual = ManualThresholds((ManualEntry("ride.max_hr", 190.0, day(-1)), ManualEntry(REST, 50.0, day(-1))))
    history = build_history(curves(rides), manual)
    found = thresholds_at(history, day(20))
    assert found.get("ride.threshold_hr") is None  # 125 is under 85 % of 190: was 118.8 at "high"
    by_hr = load_for_activity(hr_activity(20, 125), history).method_result(Method.HEART_RATE)
    assert by_hr is not None
    assert not by_hr.possible
    # with one real hard effort (20 minutes at 174 = 92 % of 190) there is a threshold: 0.95 x 174
    hard = build_history(curves([*rides, hr_activity(30, 125, best20=174)]), manual)
    assert value_at(hard, day(40), "ride.threshold_hr") == pytest.approx(165.3)


def test_critical_speed_from_a_single_run_is_low_confidence() -> None:
    v = np.full(900, 3.0)
    v[:180] = 3.8  # a 15-minute run with a fast first 3 minutes
    one = make_activity(sport="running", speed=v, altitude=np.full(900, 100.0), start=day(0))
    found = estimate_thresholds(curves([one]), day(7))[CS]
    assert found.confidence is Confidence.LOW  # was medium
    assert found.notes == (NOTE_SINGLE_ACTIVITY,)
    assert found.activities_used == 1  # was 0
    assert build_history(curves([one])).sets == ()


def test_heart_rate_decides_when_it_is_there_a_ride_that_stands_out_at_a_low_heart_rate_is_not_hard() -> None:
    # 20 minutes at 200 W inside 120 W rides stand out by 67 %. Without heart rate that is a hard effort.
    plain = [ride_day(i, hard_w=200.0 if i % 7 == 0 else None, easy_w=120.0) for i in range(0, 42)]
    assert estimate_thresholds(curves(plain), day(42))[FTP].confidence is Confidence.HIGH
    # With a heart rate of 130 in those 20 minutes and a typed-in max of 190 (68 %), it is not.
    with_hr = [
        ride_day(i, hard_w=200.0 if i % 7 == 0 else None, hard_hr=130.0 if i % 7 == 0 else None,
                 easy_w=120.0, easy_hr=110.0, with_hr=True)
        for i in range(0, 42)
    ]
    found = estimate_thresholds(curves(with_hr), day(42), reference={"ride.max_hr": 190.0})[FTP]
    assert found.value == pytest.approx(190.0)
    assert found.confidence is Confidence.LOW


# ================================================================ F. a second removed by cleaning


def test_one_wild_power_sample_inside_a_hard_20_minutes_does_not_void_the_best_window() -> None:
    power = np.full(3000, 150.0)
    power[900:2100] = 300.0
    power[1500] = 3400.0  # over the 3000 W limit: removed by cleaning
    prepared = prepare_activity(make_activity(sport="cycling", power=power))
    assert prepared.counts == {"power_impossible": 1}
    assert np.isnan(prepared.power[1500])  # the load code still sees the hole
    best = curves_of(prepared).curves[CHANNEL_POWER]
    assert best.value_at(1200) == pytest.approx(300.0)  # was 225.0: a window shifted off the hole
    assert best.point(1200).start_s == 900  # type: ignore[union-attr]


def test_a_heart_rate_dropout_that_reads_zero_does_not_void_the_best_20_minutes() -> None:
    heart = np.full(3000, 130.0)
    heart[900:2100] = 172.0
    heart[1500] = 0.0
    activity = make_activity(sport="cycling", heart_rate=heart, power=np.where(heart > 150, 300.0, 150.0))
    best = curves_of(prepare_activity(activity)).curves[CHANNEL_HR]
    assert best.value_at(1200) == pytest.approx(172.0)  # was 151.0
    assert best.value_at(600) == pytest.approx(172.0)


def test_holes_of_up_to_5_seconds_are_filled_from_their_neighbours_and_longer_ones_are_not() -> None:
    everyone = np.ones(20, dtype=bool)
    values = np.arange(20, dtype=np.float64) * 10.0  # 0, 10, 20, ...
    five = values.copy()
    five[5:10] = np.nan
    assert np.array_equal(fill_short_holes(five, everyone), values)  # a straight line between 40 and 100
    six = values.copy()
    six[5:11] = np.nan
    assert np.isnan(fill_short_holes(six, everyone)[5:11]).all()  # too long: left alone
    edge = values.copy()
    edge[:3] = np.nan  # no value before it
    assert np.isnan(fill_short_holes(edge, everyone)[:3]).all()
    paused = everyone.copy()
    paused[10] = False  # a hole that ends at a pause has no neighbour on that side
    at_pause = values.copy()
    at_pause[8:11] = np.nan
    assert np.isnan(fill_short_holes(at_pause, paused)[8:10]).all()
    # mean_maximal itself fills nothing: a window with a hole is void
    assert mean_maximal(five, everyone, "p", "W", paused_counts_as_zero=True, durations=(20,)).points == ()


def test_a_6_second_hole_in_the_power_still_voids_the_windows_that_hold_it() -> None:
    power = np.full(1300, 300.0)
    power[645:651] = 3400.0  # six wild samples in a row
    best = curves_of(prepare_activity(make_activity(sport="cycling", power=power))).curves[CHANNEL_POWER]
    assert best.value_at(1200) is None
    assert best.value_at(600) == pytest.approx(300.0)


# ================================================================ G. swim load uses moving time


def pool_swim(rest_speed: float, *, distance_flat_in_rests: bool) -> Activity:
    """10 x 100 m at 1.0 m/s with 20 s at the wall after each, timer running: 1000 m in 1200 s."""
    length = np.concatenate([np.full(100, 1.0), np.full(20, rest_speed)])
    speed = np.tile(length, 10)
    distance = None
    if distance_flat_in_rests:  # what the file itself says: no metres at the wall
        moved = np.tile(np.concatenate([np.full(100, 1.0), np.zeros(20)]), 10)
        distance = np.concatenate(([0.0], np.cumsum(moved)[:-1]))
    return make_activity(
        sport="swimming", sub_sport="lap_swimming", speed=speed, distance=distance, has_gps=False
    )


@pytest.mark.parametrize(
    ("rest_speed", "distance_flat_in_rests"),
    [(0.0, False),  # the rest is recorded as speed 0 (the distance, made from the speed, is flat too)
     (1.0, True)],  # the speed is interpolated through the rest; only the distance shows it
)
def test_rests_at_the_wall_are_neither_slow_swimming_nor_swimming(
    rest_speed: float, distance_flat_in_rests: bool
) -> None:
    swim = pool_swim(rest_speed, distance_flat_in_rests=distance_flat_in_rests)
    pace = compute_load(prepare_activity(swim), manual_set()).method_result(Method.SWIM_PACE)
    assert pace is not None
    # 1000 m in 1000 moving seconds = 1.0 m/s = CSS: IF 1, and 1000 s of it: 1000 / 3600 x 100 = 27.78
    assert pace.intensity_factor == pytest.approx(1.0)
    assert pace.points == pytest.approx(1000 / 3600 * 100, rel=1e-9)  # were 19.3 and 33.3
    assert pace.detail["moving_seconds"] == 1000.0
    assert pace.seconds_active == 1200


def test_a_swim_whose_distance_comes_in_jumps_asks_the_speed_and_says_so_when_that_shows_no_rest() -> None:
    # 40 lengths of 25 m, each counted in one jump at its end: by the distance only 40 seconds "moved"
    n = 1000
    jumps = np.repeat(np.arange(40) * 25.0, 25)
    swim = make_activity(
        sport="swimming", sub_sport="lap_swimming", speed=np.full(n, 1.0), distance=jumps, has_gps=False
    )
    pace = compute_load(prepare_activity(swim), manual_set()).method_result(Method.SWIM_PACE)
    assert pace is not None
    assert pace.points == pytest.approx(n / 3600 * 100)  # the mean speed over the active time, as before
    assert pace.confidence is Confidence.LOW
    assert Reason.SWIM_RESTS_UNKNOWN.value in pace.reasons
    # the same jumps, but the speed drops to 0 in the rests (10 x 100 s of swimming, 20 s at the wall after
    # each): the speed shows the rests, so 1000 s at CSS = 27.78, with no warning
    length = np.concatenate([np.full(100, 1.0), np.zeros(20)])
    stepped = np.repeat(np.arange(48) * 25.0, 25)  # 1200 s of a distance that only ever jumps
    rests = make_activity(
        sport="swimming", sub_sport="lap_swimming", speed=np.tile(length, 10), distance=stepped,
        has_gps=False,
    )
    shown = compute_load(prepare_activity(rests), manual_set()).method_result(Method.SWIM_PACE)
    assert shown is not None
    assert shown.points == pytest.approx(1000 / 3600 * 100, rel=1e-9)
    assert shown.confidence is Confidence.HIGH
    assert Reason.SWIM_RESTS_UNKNOWN.value not in shown.reasons


# ================================================================ H. the weekly grid is on calendar weeks


def test_one_older_ride_no_longer_moves_every_valid_from() -> None:
    rides = [
        ride_day(i, hard_w=280.0 if i % 14 == 0 else (300.0 if i in (51, 113) else None)) for i in range(160)
    ]
    plain = build_history(curves(rides))
    older = build_history(curves([ride_day(-3), *rides]))
    # the first set is dated back to the first activity, whichever that is; every later one is a Monday 00:00
    assert [s.valid_from for s in plain.sets] == [day(0), monday(2026, 3, 2), monday(2026, 5, 4)]
    assert [s.valid_from for s in older.sets] == [day(-3), monday(2026, 3, 2), monday(2026, 5, 4)]
    probe = ride_day(54, hard_w=280.0)
    assert load_for_activity(probe, plain).picked_points == load_for_activity(probe, older).picked_points


def test_estimates_are_made_on_mondays_at_midnight_utc_whatever_the_first_activity() -> None:
    for first in (0, 1, 2.5, 6.9):  # a Monday, a Tuesday, a Wednesday evening, the next Monday morning
        hard = {2: 280.0, 30: 280.0, 60: 290.0}
        rides = [ride_day(first + i, hard_w=hard.get(i)) for i in range(80)]
        history = build_history(curves(rides))
        assert len(history.sets) == 2
        assert history.sets[0].valid_from == day(first)
        later = history.sets[1].valid_from
        assert later is not None
        assert (later.weekday(), later.hour, later.minute, later.second) == (0, 0, 0, 0)


# ================================================================ I. only EngineError leaves


def test_bad_arguments_raise_engine_error_with_a_fixed_code_and_nothing_else() -> None:
    prepared = prepare_activity(make_activity(sport="cycling", power=np.full(600, 200.0)))
    strength = prepare_activity(make_activity(sport="training", sub_sport="strength_training", seconds=600))
    empty = ThresholdSet(None, False, {})
    ones = np.ones(40)
    cases = [
        lambda: LoadSettings(fallback_points_per_hour=None),  # type: ignore[arg-type]
        lambda: LoadSettings(fallback_points_per_hour={"other": "30"}),  # type: ignore[dict-item]
        lambda: LoadPolicy("fixed", None),  # type: ignore[arg-type]
        lambda: LoadPolicy("fixed", {"ride": ["x"]}),  # type: ignore[dict-item]
        lambda: LoadPolicy(["cascade"]),  # type: ignore[arg-type]
        lambda: ThresholdHistory(None, 60.0, "x"),  # type: ignore[arg-type]
        lambda: ThresholdHistory((), "60", "x"),  # type: ignore[arg-type]
        lambda: ManualEntry(["k"], 1.0, day(0)),  # type: ignore[arg-type]
        lambda: ManualThresholds(None).to_dict(),  # type: ignore[arg-type]
        lambda: ManualThresholds(("ride.ftp",)),  # type: ignore[arg-type]
        lambda: ThresholdValue("250", Confidence.HIGH, "manual", 0, None, None),  # type: ignore[arg-type]
        lambda: ThresholdValue(250.0, "high", "manual", 0, None, None),  # type: ignore[arg-type]
        lambda: ThresholdSet(None, False, {"ride.ftp": 250.0}),  # type: ignore[dict-item]
        lambda: ThresholdSettings(witness_fraction="5 %"),  # type: ignore[arg-type]
        lambda: build_history([], settings="x"),  # type: ignore[arg-type]
        lambda: build_history([], manual="x"),  # type: ignore[arg-type]
        lambda: build_history(["x"]),  # type: ignore[list-item]
        lambda: estimate_thresholds([], day(0), reference={"ride.ftp": "x"}),  # type: ignore[dict-item]
        lambda: compute_load(prepared, empty, "x"),  # type: ignore[arg-type]
        lambda: compute_load(prepared, empty, policy="x"),  # type: ignore[arg-type]
        lambda: compute_load(strength, empty, rpe="7"),  # type: ignore[arg-type]
        lambda: compute_load(strength, empty, rpe=True),
        lambda: load_for_activity("x", build_history([])),  # type: ignore[arg-type]
        lambda: load_for_activity(make_activity(sport="cycling", seconds=60), None),  # type: ignore[arg-type]
        lambda: normalized(ones, 0),
        lambda: normalized(ones, 2.5),  # type: ignore[arg-type]
        lambda: mean_maximal(ones, np.ones(40, dtype=bool), "p", "W", paused_counts_as_zero=True,
                             durations=["a"]),  # type: ignore[list-item]
        lambda: mean_maximal(ones, np.ones(40), "p", "W", paused_counts_as_zero=True),
        lambda: thresholds_at(None, day(0)),  # type: ignore[arg-type]
        lambda: clean_heart_rate(ones, np.ones(40, dtype=bool), "x", "run"),  # type: ignore[arg-type]
        lambda: fill_short_holes(ones, np.ones(40, dtype=bool), -1),
        lambda: checked_speed(ones, None, np.ones(40, dtype=bool), 0.0),
        lambda: GradeResult("x", ones, "altitude", 0, 0),  # type: ignore[arg-type]
        lambda: SpeedResult(ones, "device", "x", 0, None),  # type: ignore[arg-type]
        lambda: curves_of("x"),  # type: ignore[arg-type]
        lambda: prepare_activity(None),  # type: ignore[arg-type]
    ]
    for case in cases:
        with pytest.raises(EngineError) as caught:
            case()
        assert caught.value.code is ErrorCode.INVALID_INPUT


def test_a_threshold_so_small_that_the_points_would_overflow_makes_the_method_impossible() -> None:
    tiny = ThresholdSet(
        day(0), False, {FTP: ThresholdValue(1e-200, Confidence.HIGH, "manual", 0, None, None)}
    )
    ride = prepare_activity(make_activity(sport="cycling", power=np.full(3600, 250.0)))
    result = compute_load(ride, tiny)  # was an EngineError "internal_error" (an OverflowError inside)
    power = result.method_result(Method.POWER)
    assert power is not None
    assert not power.possible
    assert power.reasons == (Reason.INVALID_THRESHOLD.value,)
    assert result.picked_method is Method.FALLBACK
    json.dumps(result.to_dict(), allow_nan=False)


# ================================================================ J. smaller ones


def test_a_25_minute_cadence_lock_in_a_5_hour_run_is_flagged() -> None:
    rng = np.random.default_rng(2)
    n = 5 * 3600
    t = np.arange(n)
    cadence = np.round(84 + 5 * np.sin(2 * np.pi * t / 140) + rng.normal(0, 0.5, n))
    heart = np.round(138 + 6 * np.sin(2 * np.pi * t / 1700) + rng.normal(0, 1.2, n))
    heart[6000:7500] = 2 * cadence[6000:7500]  # 25 minutes locked onto the step rate: 8 % of the run
    _, report = clean_heart_rate(heart, np.ones(n, dtype=bool), cadence, "run")
    assert report.cadence_lock_suspected  # was not: under the 10 % share
    assert report.counts["hr_cadence_lock"] >= 1400
    # 5 minutes of lock in the same run are still under both limits (10 % and 600 s)
    short = np.round(138 + 6 * np.sin(2 * np.pi * t / 1700) + rng.normal(0, 1.2, n))
    short[6000:6300] = 2 * cadence[6000:6300]
    assert not clean_heart_rate(short, np.ones(n, dtype=bool), cadence, "run")[1].cadence_lock_suspected


def test_cardio_and_hiit_are_heart_rate_work_not_strength() -> None:
    assert family("training", "cardio_training") == "other"
    assert family("training", "hiit") == "other"
    assert family("hiit", "hiit") == "other"
    for sub in ("strength_training", "yoga", "pilates"):
        assert family("training", sub) == "strength"
    cardio = make_activity(sport="training", sub_sport="cardio_training", heart_rate=np.full(1800, 160.0))
    result = compute_load(prepare_activity(cardio), manual_set(), rpe=7.0)
    assert result.picked_method is Method.HEART_RATE  # half an hour at the threshold heart rate
    assert result.picked_points == pytest.approx(50.0, abs=1e-6)
    assert result.method_result(Method.RPE) is None


def test_speed_from_distance_loses_nothing_at_the_edge_of_a_pause() -> None:
    # an hour at the critical speed in 30 pieces of 2 minutes, with 20-second stops between them (GPX: the
    # speed is made from the distance)
    parts: list[tuple[int, float | None]] = []
    for _ in range(30):
        parts += [(120, 3.0), (20, None)]
    active = active_of(parts)
    moved = np.cumsum(np.where(active, 3.0, 0.0))
    distance = np.concatenate(([0.0], moved[:-1]))
    run = make_activity(
        sport="running", distance=distance, altitude=np.where(active, 100.0, np.nan), active=active,
        fmt=SourceFormat.GPX,
    )
    prepared = prepare_activity(run)
    assert np.nanmin(prepared.speed) == pytest.approx(3.0)  # was 1.5 m/s on the first second of each piece
    pace = compute_load(prepared, manual_set()).method_result(Method.GRADE_ADJUSTED_PACE)
    assert pace is not None
    assert pace.points == pytest.approx(100.0, abs=1e-6)  # was 98.44
    assert blocks(parts).shape[0] == active.shape[0]


def test_a_gpx_file_with_pauses_loses_nothing_at_their_edges() -> None:
    """The same from a made-up GPX file (`synth`): 3 x 20 minutes at the critical speed with two pauses of
    2 minutes. A GPX file has no speed, so it is made from the distance. One hour at CS: 100 points."""
    legs = (Leg(1200, 3.0), Pause(120), Leg(1200, 3.0), Pause(120), Leg(1200, 3.0))
    scenario = Scenario(legs, sport="running")
    activity = read_activity(to_gpx(scenario))
    assert activity.identity.format is SourceFormat.GPX
    prepared = prepare_activity(activity)
    assert prepared.speed_source == "distance"
    assert prepared.seconds_active == 3600
    assert prepared.counts == {}
    assert np.nanmin(prepared.speed) == pytest.approx(3.0, abs=2e-3)  # also the seconds next to a pause
    pace = compute_load(prepared, manual_set()).method_result(Method.GRADE_ADJUSTED_PACE)
    assert pace is not None
    # GPX keeps positions to 7 decimals (about 1 cm), so the speed is right to about 1 mm/s
    assert pace.points == pytest.approx(100.0, abs=0.05)


# ================================================================ rules behind the cases above


def test_a_20_minute_heart_rate_at_or_over_the_max_in_force_is_not_used_for_the_threshold() -> None:
    # every third ride: 20 minutes at 165 and a peak of 186. One ride (a strap fault) reads 200 bpm for 20
    # minutes: 95 % of that is 190, over the max heart rate in force (186), so that ride gives no estimate.
    rides = [
        hr_activity(i, 130, best20=165 if i % 6 == 0 else None, peak=186 if i % 6 == 0 else None)
        for i in range(0, 60, 2)
    ]
    history = build_history(curves([*rides, hr_activity(31, 130, best20=200)]))
    threshold = 0.95 * (1190 * 165 + 10 * 186) / 1200  # 156.84
    assert history.sets
    for stored in history.sets:
        assert stored.values["ride.threshold_hr"].value == pytest.approx(threshold)  # not 0.95 x 200 = 190
        assert stored.values["ride.max_hr"].value == pytest.approx(186.0)


def test_standing_out_is_measured_against_the_median_of_the_rest_so_coasting_does_not_count() -> None:
    # an easy ride at 150 W in which every third second is coasting (0 W): its best 20 minutes average
    # 100 W, and the typical (median) second of the rest is a pedalling one, 150 W
    coasting = np.tile(np.array([150.0, 150.0, 0.0]), 1300)
    easy = curves_of(prepare_activity(make_activity(sport="cycling", power=coasting)))
    assert easy.standout[CHANNEL_POWER] == pytest.approx(100.0 / 150.0)
    # 20 steady minutes at 150 W, then 40 minutes of 150 W with long stops (half the seconds at 0 W, so the
    # rest averages 90 W... but its median second is still 150 W): the steady part does not "stand out"
    stops = np.concatenate([np.full(1200, 150.0), np.tile(np.array([150.0, 150.0, 150.0, 0.0, 0.0]), 480)])
    ride = curves_of(prepare_activity(make_activity(sport="cycling", power=stops)))
    assert ride.curves[CHANNEL_POWER].value_at(1200) == pytest.approx(150.0)
    assert ride.standout[CHANNEL_POWER] == pytest.approx(1.0)  # against the mean (90 W) it would be 1.67
    # a real effort does stand out: 20 minutes at 280 W in a 150 W ride
    hard = curves_of(prepare_activity(ride_day(0, hard_w=280.0)))
    assert hard.standout[CHANNEL_POWER] == pytest.approx(280.0 / 150.0)
    assert curves_of(prepare_activity(ride_day(0))).standout[CHANNEL_POWER] == pytest.approx(1.0)


def test_pool_lengths_counted_in_one_jump_take_the_time_the_other_lengths_took() -> None:
    """Seen in one public sample file: a pool watch writes the distance once per length, and for some
    lengths it can't be filled in second by second: the distance stands still and then gains 25 m. Those
    metres were swum: they add their distance at the pace of the lengths that are filled in."""
    resolved = np.concatenate([np.full(25, 1.0), np.zeros(10)])  # a length of 25 s at 1 m/s, 10 s at the wall
    jumped = np.concatenate([np.zeros(24), [25.0], np.zeros(10)])  # the same, counted in its last second
    moved = np.concatenate([np.tile(resolved, 5), np.tile(jumped, 5)])  # 10 lengths, 250 m, 350 s
    distance = np.concatenate(([0.0], np.cumsum(moved)[:-1]))
    pool = make_activity(sport="swimming", sub_sport="lap_swimming", distance=distance, has_gps=False)
    prepared = prepare_activity(pool)
    assert prepared.jump_metres == 125.0
    assert prepared.counts == {"speed_glitch": 5}
    pace = compute_load(prepare_activity(pool), manual_set()).method_result(Method.SWIM_PACE)
    assert pace is not None
    # 125 m in 125 s where the distance grows: 1.0 m/s = CSS. The other 125 m at that pace: 125 s more.
    # 250 s at CSS: 250 / 3600 x 100 = 6.94 points (the rests, 100 s, are in neither)
    assert pace.intensity_factor == pytest.approx(1.0)
    assert pace.points == pytest.approx(250 / 3600 * 100, rel=1e-9)
    # in open water such a jump is a GPS fault, not a length: it adds nothing
    lake = make_activity(sport="swimming", sub_sport="open_water", distance=distance)
    outside = compute_load(prepare_activity(lake), manual_set()).method_result(Method.SWIM_PACE)
    assert outside is not None
    assert outside.points == pytest.approx(125 / 3600 * 100, rel=1e-9)
