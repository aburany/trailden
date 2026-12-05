"""Known answers for the load maths. Every expected number is worked out by hand here, never by calling the
code under test: a threshold hour is 100 points, half an hour is 50, IF 0.8 is 64 (swimming: 51.2)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from load_helpers import (
    CS,
    CSS,
    FTP,
    HR_MAX,
    HR_REST,
    HR_THRESHOLD,
    manual_set,
    steady,
)

from trailden_engine.load import (
    BANISTER_FEMALE,
    BANISTER_MALE,
    LoadSettings,
    Method,
    Reason,
    compute_load,
    cost_ratio,
    minetti_cost,
    normalized,
    prepare_activity,
    trimp,
)
from trailden_engine.pipeline import read_activity
from trailden_engine.testing.arrays import active_of, blocks, make_activity
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit


def points(sport: str, method: Method, seconds: int, **channels: float | None) -> float:
    activity = steady(sport, seconds, **channels)  # type: ignore[arg-type]
    result = compute_load(prepare_activity(activity), manual_set(), rpe=7.0)
    found = result.method_result(method)
    assert found is not None
    assert found.possible, found.reasons
    assert found.points is not None
    return found.points


# ---------------------------------------------------------------- one hour at threshold = 100


def test_one_hour_at_ftp_is_100_points() -> None:
    assert points("cycling", Method.POWER, 3600, power=FTP) == pytest.approx(100.0, abs=1e-6)


def test_one_hour_flat_run_at_critical_speed_is_100_points() -> None:
    # flat: an altitude that never changes, so the grade is 0 and the grade-adjusted speed is the speed
    assert points("running", Method.GRADE_ADJUSTED_PACE, 3600, speed=CS, altitude=100.0) == pytest.approx(
        100.0, abs=1e-6
    )


def test_one_hour_swim_at_css_is_100_points() -> None:
    assert points("swimming", Method.SWIM_PACE, 3600, speed=CSS) == pytest.approx(100.0, abs=1e-6)


def test_one_hour_at_threshold_heart_rate_is_100_points() -> None:
    assert points("cycling", Method.HEART_RATE, 3600, hr=HR_THRESHOLD) == pytest.approx(100.0, abs=1e-6)


def test_one_hour_of_strength_at_rpe_7_is_100_points() -> None:
    activity = steady("training", 3600, sub_sport="strength_training")
    result = compute_load(prepare_activity(activity), manual_set(), rpe=7.0)
    assert result.family == "strength"
    rpe = result.method_result(Method.RPE)
    assert rpe is not None
    assert rpe.points == pytest.approx(100.0, abs=1e-6)  # 60 min x RPE 7 x 100 / (60 x 7)


def test_one_hour_at_the_fallback_rate_is_the_rate() -> None:
    activity = steady("cycling", 3600)
    default = compute_load(prepare_activity(activity), manual_set())
    fallback = default.method_result(Method.FALLBACK)
    assert fallback is not None
    assert fallback.points == pytest.approx(50.0, abs=1e-9)  # the table says 50 points an hour for a ride
    custom = LoadSettings(fallback_points_per_hour={"other": 30.0, "ride": 100.0})
    again = compute_load(prepare_activity(activity), manual_set(), custom)
    assert again.method_result(Method.FALLBACK).points == pytest.approx(100.0, abs=1e-9)  # type: ignore[union-attr]


def test_half_an_hour_at_threshold_is_50_points() -> None:
    assert points("cycling", Method.POWER, 1800, power=FTP) == pytest.approx(50.0, abs=1e-6)
    assert points("cycling", Method.HEART_RATE, 1800, hr=HR_THRESHOLD) == pytest.approx(50.0, abs=1e-6)


def test_an_hour_at_intensity_factor_0_8_is_64_points() -> None:
    # 0.8 x 250 W = 200 W; IF 0.8, IF squared 0.64, one hour: 64
    assert points("cycling", Method.POWER, 3600, power=0.8 * FTP) == pytest.approx(64.0, abs=1e-6)


def test_swimming_uses_the_cube_of_the_intensity_factor() -> None:
    # IF 0.8: 0.8 x 0.8 x 0.8 = 0.512, one hour: 51.2 (the square would give 64)
    assert points("swimming", Method.SWIM_PACE, 3600, speed=0.8 * CSS) == pytest.approx(51.2, abs=1e-6)


def test_same_steady_threshold_hour_is_100_by_power_and_by_heart_rate() -> None:
    """The scale's anchor only: it says nothing about interval sessions."""
    activity = steady("cycling", 3600, power=FTP, hr=HR_THRESHOLD)
    result = compute_load(prepare_activity(activity), manual_set())
    by_power, by_hr = result.method_result(Method.POWER), result.method_result(Method.HEART_RATE)
    assert by_power is not None
    assert by_hr is not None
    assert by_power.points == pytest.approx(100.0, abs=1e-6)
    assert by_hr.points == pytest.approx(100.0, abs=1e-6)


# ---------------------------------------------------------------- only active seconds count


def test_a_threshold_ride_with_a_20_minute_pause_is_still_100_points_from_arrays() -> None:
    parts = [(1800, FTP), (1200, None), (1800, FTP)]
    activity = make_activity(sport="cycling", power=blocks(parts), active=active_of(parts))
    result = compute_load(prepare_activity(activity), manual_set())
    assert result.seconds_active == 3600
    assert result.picked_method is Method.POWER
    assert result.picked_points == pytest.approx(100.0, abs=1e-6)


def test_a_threshold_ride_with_a_20_minute_pause_is_still_100_points_from_a_fit_file() -> None:
    scenario = Scenario(
        (Leg(1800, 8.0, power=250), Pause(1200), Leg(1800, 8.0, power=250)), sport="cycling", sub_sport="road"
    )
    activity = read_activity(to_fit(scenario))
    assert activity.summary.elapsed_s == 4800  # the pause is in the recording
    assert activity.summary.timer_s == 3600  # and not in the timer
    result = compute_load(prepare_activity(activity), manual_set())
    assert result.picked_points == pytest.approx(100.0, abs=1e-6)


# ---------------------------------------------------------------- normalised power


def test_normalised_power_of_constant_power_is_that_power() -> None:
    assert normalized(np.full(600, 250.0)) == pytest.approx(250.0, rel=1e-12)


def test_normalised_power_is_never_under_average_power() -> None:
    rng = np.random.default_rng(7)
    for _ in range(20):
        watts = rng.integers(0, 500, size=900).astype(np.float64)
        value = normalized(watts)
        assert value is not None
        assert value >= watts.mean() - 1e-9


def test_normalised_power_small_case_worked_by_hand() -> None:
    # 31 seconds: thirty 0 W, then one 300 W. Two 30-second windows: [0..29] = 0 W, [1..30] = 300/30 = 10 W.
    # Mean of the 4th powers = (0 + 10^4) / 2 = 5000; 4th root of 5000 = 8.409.
    watts = np.array([0.0] * 30 + [300.0])
    assert normalized(watts) == pytest.approx(5000.0**0.25, rel=1e-12)
    assert normalized(watts) == pytest.approx(8.4090, abs=1e-4)


def test_normalised_power_of_a_step_worked_by_hand() -> None:
    # 30 s at 100 W then 30 s at 200 W: 31 windows, window k has mean 100 + 100 k / 30
    watts = np.array([100.0] * 30 + [200.0] * 30)
    expected = (sum((100 + 100 * k / 30) ** 4 for k in range(31)) / 31) ** 0.25
    assert normalized(watts) == pytest.approx(expected, rel=1e-12)


def test_normalised_value_needs_a_full_window() -> None:
    assert normalized(np.full(29, 200.0)) is None


# ---------------------------------------------------------------- Minetti


def test_minetti_cost_on_the_flat_is_3_6() -> None:
    assert float(minetti_cost(0.0)) == pytest.approx(3.6, abs=1e-12)


def test_minetti_cost_at_plus_and_minus_10_percent_by_hand() -> None:
    # 155.4 i^5 - 30.4 i^4 - 43.3 i^3 + 46.3 i^2 + 19.5 i + 3.6, term by term
    up = 155.4e-5 - 30.4e-4 - 43.3e-3 + 46.3e-2 + 19.5e-1 + 3.6
    down = -155.4e-5 - 30.4e-4 + 43.3e-3 + 46.3e-2 - 19.5e-1 + 3.6
    assert up == pytest.approx(5.968214, abs=1e-9)
    assert down == pytest.approx(2.151706, abs=1e-9)
    assert float(minetti_cost(0.1)) == pytest.approx(5.968214, abs=1e-9)
    assert float(minetti_cost(-0.1)) == pytest.approx(2.151706, abs=1e-9)
    assert float(cost_ratio(0.1)) == pytest.approx(5.968214 / 3.6, abs=1e-9)


def test_the_grade_is_clamped_to_minettis_range() -> None:
    # The cost at the two ends of the range, by hand: i = 0.45 has i^2 0.2025, i^3 0.091125, i^4 0.04100625,
    # i^5 0.0184528125, so C = 2.8675670625 - 1.24659 - 3.9457125 + 9.37575 + 8.775 + 3.6 = 19.4260145625;
    # i = -0.45 turns the odd terms round:
    # -2.8675670625 - 1.24659 + 3.9457125 + 9.37575 - 8.775 + 3.6 = 4.0323054375
    top, bottom = 19.4260145625, 4.0323054375
    assert float(minetti_cost(0.45)) == pytest.approx(top, abs=1e-9)
    assert float(minetti_cost(-0.45)) == pytest.approx(bottom, abs=1e-9)
    assert float(cost_ratio(0.45)) == pytest.approx(top / 3.6, abs=1e-9)
    assert float(cost_ratio(0.8)) == pytest.approx(top / 3.6, abs=1e-9)  # over the range: cut to 0.45
    assert float(cost_ratio(-0.9)) == pytest.approx(bottom / 3.6, abs=1e-9)  # and to -0.45


# ---------------------------------------------------------------- TRIMP


def test_trimp_worked_by_hand() -> None:
    # rest 50, max 190, heart rate 120 for 30 minutes: HRr = (120 - 50) / (190 - 50) = 0.5
    # per minute: 0.5 x 0.64 x e^(1.92 x 0.5); 30 minutes
    expected = 30 * 0.5 * 0.64 * math.exp(1.92 * 0.5)
    got = trimp(np.full(1800, 120.0), 50.0, 190.0, 0.64, 1.92)
    assert got == pytest.approx(expected, rel=1e-12)
    assert got == pytest.approx(25.07, abs=0.01)


def test_trimp_clamps_the_heart_rate_reserve_to_0_and_1() -> None:
    assert trimp(np.full(60, 40.0), 50.0, 190.0, 0.64, 1.92) == 0.0  # under resting: nothing
    top = trimp(np.full(60, 250.0), 50.0, 190.0, 0.64, 1.92)  # over max counts as max
    assert top == pytest.approx(1 * 0.64 * math.exp(1.92), rel=1e-12)


def test_the_constant_a_cancels_so_only_b_moves_the_points() -> None:
    activity = steady("cycling", 1800, hr=130.0)
    male = compute_load(prepare_activity(activity), manual_set(), LoadSettings(trimp_a=0.64, trimp_b=1.92))
    doubled = compute_load(prepare_activity(activity), manual_set(), LoadSettings(trimp_a=1.28, trimp_b=1.92))
    other_b = compute_load(prepare_activity(activity), manual_set(), LoadSettings(trimp_a=0.64, trimp_b=1.67))
    hr = Method.HEART_RATE
    assert male.method_result(hr).points == pytest.approx(doubled.method_result(hr).points, rel=1e-12)  # type: ignore[union-attr]
    assert male.method_result(hr).points != pytest.approx(other_b.method_result(hr).points, rel=1e-3)  # type: ignore[union-attr]


def test_banister_constants_are_the_ones_named_in_the_readme() -> None:
    assert BANISTER_MALE == (0.64, 1.92)
    assert BANISTER_FEMALE == (0.86, 1.67)
    assert LoadSettings().trimp_a == 0.64
    assert LoadSettings().trimp_b == 1.92


def test_the_trimp_points_use_the_threshold_hour_as_the_scale() -> None:
    # rest 50, max 190, threshold 160: HRr at threshold = 110/140. An hour there is the 100-point mark.
    # 30 minutes at HR 120 (HRr 0.5) against that hour:
    hrr_threshold = (160 - 50) / (190 - 50)
    one_hour = 60 * hrr_threshold * 0.64 * math.exp(1.92 * hrr_threshold)
    thirty_minutes = 30 * 0.5 * 0.64 * math.exp(1.92 * 0.5)
    expected = thirty_minutes / one_hour * 100
    assert points("cycling", Method.HEART_RATE, 1800, hr=120.0) == pytest.approx(expected, rel=1e-9)
    assert (HR_THRESHOLD, HR_MAX, HR_REST) == (160.0, 190.0, 50.0)


# ---------------------------------------------------------------- strength: never heart rate


def test_strength_points_follow_the_rating_and_never_the_heart_rate() -> None:
    activity = steady("training", 2400, hr=170.0, sub_sport="strength_training")  # 40 minutes, high HR
    result = compute_load(prepare_activity(activity), manual_set(), rpe=5.0)
    assert result.picked_method is Method.RPE
    assert result.picked_points == pytest.approx(40 * 5 * 100 / (60 * 7), abs=1e-9)  # 47.619
    assert result.method_result(Method.HEART_RATE) is None  # not even worked out
    assert [m.method for m in result.methods] == [Method.RPE, Method.FALLBACK]


def test_strength_without_a_rating_falls_back_and_says_why() -> None:
    activity = steady("training", 3600, hr=170.0, sub_sport="strength_training")
    result = compute_load(prepare_activity(activity), manual_set())
    assert result.picked_method is Method.FALLBACK
    rpe = result.method_result(Method.RPE)
    assert rpe is not None
    assert not rpe.possible
    assert rpe.reasons == (Reason.NO_RPE.value,)
    bad = compute_load(prepare_activity(activity), manual_set(), rpe=11.0)
    assert bad.method_result(Method.RPE).reasons == (Reason.RPE_OUT_OF_RANGE.value,)  # type: ignore[union-attr]


def test_the_rpe_calibration_is_a_setting_and_marked_a_guess() -> None:
    activity = steady("training", 3600, sub_sport="strength_training")
    guess = compute_load(prepare_activity(activity), manual_set(), rpe=6.0)
    assert Reason.RPE_CALIBRATION_GUESS.value in guess.picked_reasons
    assert guess.picked_confidence.value == "low"
    settings = LoadSettings(rpe_at_threshold=8.0, rpe_calibrated=True)
    checked = compute_load(prepare_activity(activity), manual_set(), settings, rpe=6.0)
    assert checked.picked_points == pytest.approx(60 * 6 * 100 / (60 * 8), abs=1e-9)  # 75
    assert checked.picked_confidence.value == "medium"


def test_nothing_is_counted_for_a_paused_timer_in_any_method() -> None:
    parts = [(1800, 8.0), (3000, None), (1800, 8.0)]  # an hour moving and a long pause
    activity = make_activity(
        sport="running",
        speed=blocks(parts),
        heart_rate=blocks([(1800, 160.0), (3000, None), (1800, 160.0)]),
        altitude=blocks([(1800, 100.0), (3000, None), (1800, 100.0)]),
        active=active_of(parts),
    )
    result = compute_load(prepare_activity(activity), manual_set(), LoadSettings())
    assert result.seconds_active == 3600
    fallback = result.method_result(Method.FALLBACK)
    assert fallback is not None
    assert fallback.points == pytest.approx(60.0, abs=1e-9)  # one hour x 60 points, not 1.6 hours
