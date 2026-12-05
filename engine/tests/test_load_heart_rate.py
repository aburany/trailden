"""Heart-rate cleaning: impossible values, the cold-start spike, the cadence lock.

Each test that shows a rule working also shows what happens with the rule off, so a missing rule can't hide
behind a robust maximum."""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pytest
from load_helpers import day, manual_set, steady

from trailden_engine.load import (
    CHANNEL_HR,
    CleaningRule,
    Method,
    Reason,
    build_history,
    clean_heart_rate,
    compute_load,
    curves_of,
    estimate_thresholds,
    hr_key,
    mean_maximal,
    prepare_activity,
    suggest_history,
)
from trailden_engine.load.estimates import WARN_CADENCE_LOCK
from trailden_engine.model import BoolArray, FloatArray
from trailden_engine.testing.arrays import make_activity

NO_CADENCE = None


def active_all(n: int) -> BoolArray:
    return np.ones(n, dtype=bool)


def run_with(hr: FloatArray, cadence: FloatArray | None, *, start_day: int = 0, sport: str = "running"):
    n = int(hr.shape[0])
    return make_activity(
        sport=sport,
        speed=np.full(n, 3.0),
        altitude=np.full(n, 100.0),
        heart_rate=hr,
        cadence=cadence,
        start=day(start_day),
    )


# ---------------------------------------------------------------- impossible values


def test_impossible_values_are_removed_and_counted() -> None:
    hr = np.full(600, 140.0)
    hr[10], hr[11], hr[12], hr[400] = 0.0, 29.0, 231.0, 300.0
    cleaned, report = clean_heart_rate(hr, active_all(600), NO_CADENCE, "ride")
    assert report.counts == {CleaningRule.HR_IMPOSSIBLE.value: 4}
    assert np.isnan(cleaned[[10, 11, 12, 400]]).all()
    assert cleaned[13] == 140.0
    assert not report.cadence_lock_suspected


def test_the_30_and_230_limits_themselves_are_kept() -> None:
    hr = np.array([30.0, 230.0, 29.9, 230.1])
    cleaned, report = clean_heart_rate(hr, active_all(4), NO_CADENCE, "ride")
    assert cleaned[0] == 30.0
    assert cleaned[1] == 230.0
    assert np.isnan(cleaned[2:]).all()
    assert report.counts[CleaningRule.HR_IMPOSSIBLE.value] == 2


# ---------------------------------------------------------------- cold-start spike


def test_a_cold_start_spike_of_200_is_removed_and_counted() -> None:
    hr = np.full(1800, 110.0)
    hr[:25] = 200.0
    cleaned, report = clean_heart_rate(hr, active_all(1800), NO_CADENCE, "ride")
    assert report.counts == {CleaningRule.HR_COLD_START_SPIKE.value: 25}
    assert np.isnan(cleaned[:25]).all()
    assert (cleaned[25:] == 110.0).all()


def test_the_spike_does_not_reach_the_curve_the_max_hr_or_the_threshold_hr() -> None:
    def ride(i: int, spike: bool):
        hr = np.full(2400, 150.0)
        hr[1000:2200] = 170.0  # the real hard part: 20 minutes at 170
        if spike:
            hr[:25] = 200.0
        return make_activity(sport="cycling", heart_rate=hr, power=np.full(2400, 200.0), start=day(i))

    rides = [ride(i, spike=True) for i in range(4)]
    curves = [curves_of(prepare_activity(a)) for a in rides]
    own = curves[0].curves[CHANNEL_HR]
    assert own.value_at(5) == pytest.approx(170.0)  # the activity's own curve: not 200
    # the same activity, curve built from the raw heart rate (cleaning off): the spike is the best 5 seconds
    raw = rides[0].streams.channels["heart_rate"]
    off = mean_maximal(raw, rides[0].streams.active, "heart_rate", "bpm", paused_counts_as_zero=False)
    assert off.value_at(5) == 200.0

    found = estimate_thresholds(curves, day(10))
    assert found[hr_key("ride", "max_hr")].value == pytest.approx(170.0)
    assert found[hr_key("ride", "threshold_hr")].value == pytest.approx(0.95 * 170.0)  # best 20 minutes: 170


def test_a_hard_start_is_real_and_is_kept() -> None:
    hr = np.concatenate([np.full(600, 175.0), np.full(1200, 165.0)])
    cleaned, report = clean_heart_rate(hr, active_all(1800), NO_CADENCE, "ride")
    assert report.counts == {}
    assert np.isfinite(cleaned).all()


def test_a_long_burst_is_not_a_cold_start_spike() -> None:
    hr = np.concatenate([np.full(120, 190.0), np.full(1500, 120.0)])  # 120 s over the 90 s limit
    cleaned, report = clean_heart_rate(hr, active_all(1620), NO_CADENCE, "ride")
    assert CleaningRule.HR_COLD_START_SPIKE.value not in report.counts
    assert np.isfinite(cleaned).all()


def test_a_short_activity_is_left_alone() -> None:
    hr = np.concatenate(
        [np.full(20, 200.0), np.full(100, 110.0)]
    )  # too short to know what 'later' looks like
    cleaned, report = clean_heart_rate(hr, active_all(120), NO_CADENCE, "ride")
    assert report.counts == {}
    assert cleaned[0] == 200.0


def test_the_spike_is_found_in_active_seconds_not_in_the_pause_before_them() -> None:
    n = 2000
    active = np.ones(n, dtype=bool)
    active[:100] = False  # the timer starts 100 s into the recording
    hr = np.full(n, 110.0)
    hr[100:120] = 200.0
    cleaned, report = clean_heart_rate(hr, active, NO_CADENCE, "ride")
    assert report.counts == {CleaningRule.HR_COLD_START_SPIKE.value: 20}
    assert np.isnan(cleaned[:120]).all()


# ---------------------------------------------------------------- cadence lock


def locked_run(n: int = 1800) -> tuple[FloatArray, FloatArray]:
    """A run whose wrist heart rate follows the step rate: cadence 82..90 per leg, so 164..180 steps a minute,
    and the heart rate is exactly the step rate."""
    t = np.arange(n)
    cadence = np.round(86 + 4 * np.sin(2 * np.pi * t / 120))
    return 2 * cadence, cadence


def test_a_cadence_locked_run_is_flagged() -> None:
    hr, cadence = locked_run()
    cleaned, report = clean_heart_rate(hr, active_all(1800), cadence, "run")
    assert report.cadence_lock_checked
    assert report.cadence_lock_suspected
    assert report.counts[CleaningRule.HR_CADENCE_LOCK.value] >= 1500
    assert np.isfinite(cleaned).all()  # flagged, not removed


def test_a_steady_heart_rate_near_a_steady_step_rate_is_not_a_lock() -> None:
    # A threshold run: 170 beats and 170 steps (cadence 85 per leg), both flat. The heart rate does not move.
    hr = np.full(1800, 170.0)
    cadence = np.full(1800, 85.0)
    _, report = clean_heart_rate(hr, active_all(1800), cadence, "run")
    assert not report.cadence_lock_suspected
    assert report.counts == {}


def test_a_real_heart_rate_that_does_not_follow_the_step_rate_is_not_a_lock() -> None:
    t = np.arange(1800)
    cadence = np.round(86 + 4 * np.sin(2 * np.pi * t / 120))
    hr = 150 + 10 * np.sin(2 * np.pi * t / 600)  # slow, smooth, nowhere near 164..180
    _, report = clean_heart_rate(hr, active_all(1800), cadence, "run")
    assert not report.cadence_lock_suspected


def test_the_flat_negative_control_would_fire_without_the_heart_rate_range_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trailden_engine.load import heart_rate

    monkeypatch.setattr(heart_rate, "LOCK_MIN_RANGE_BPM", 0.0)
    _, report = clean_heart_rate(np.full(1800, 170.0), active_all(1800), np.full(1800, 85.0), "run")
    assert report.cadence_lock_suspected  # so it is the range rule that keeps the real flat run clear


def test_the_lock_check_is_for_runs_only() -> None:
    hr, cadence = locked_run()
    _, report = clean_heart_rate(hr, active_all(1800), cadence, "ride")
    assert not report.cadence_lock_checked
    assert not report.cadence_lock_suspected


def test_cadence_given_in_steps_already_is_not_doubled() -> None:
    t = np.arange(1800)
    steps = np.round(172 + 8 * np.sin(2 * np.pi * t / 120))
    _, report = clean_heart_rate(steps.copy(), active_all(1800), steps, "run")  # a source that gave steps
    assert report.cadence_lock_suspected


def test_a_short_lock_is_not_enough() -> None:
    t = np.arange(1800)
    cadence = np.round(86 + 4 * np.sin(2 * np.pi * t / 120))
    hr = 150 + 10 * np.sin(2 * np.pi * t / 600)
    hr[600:700] = 2 * cadence[600:700]  # 100 s: under the 180 s the rule asks for
    _, report = clean_heart_rate(hr, active_all(1800), cadence, "run")
    assert not report.cadence_lock_suspected


def test_a_locked_run_is_kept_out_of_the_thresholds_and_its_heart_rate_load_has_low_confidence() -> None:
    hr, cadence = locked_run(2400)
    locked = run_with(hr, cadence, start_day=3)
    prepared = prepare_activity(locked)
    assert prepared.cadence_lock
    curves = curves_of(prepared)
    assert curves.hr_cadence_lock
    # its heart rate is a high 5-second value and a 20-minute value; neither may reach the estimates
    found = estimate_thresholds([curves], day(10))
    assert hr_key("run", "max_hr") not in found
    assert hr_key("run", "threshold_hr") not in found
    assert suggest_history([curves], build_history()) == ()  # so nothing is suggested from it
    # the heart-rate load is still worked out, but is not trusted
    result = compute_load(prepared, manual_set())
    by_hr = result.method_result(Method.HEART_RATE)
    assert by_hr is not None
    assert by_hr.possible
    assert by_hr.confidence is not None
    assert by_hr.confidence.value == "low"
    assert Reason.CADENCE_LOCK.value in by_hr.reasons
    assert result.cleaning[CleaningRule.HR_CADENCE_LOCK.value] > 0


def test_a_locked_run_in_the_window_is_a_warning_on_the_run_heart_rates_found_next_to_it() -> None:
    hr, cadence = locked_run(2400)
    locked = curves_of(prepare_activity(run_with(hr, cadence, start_day=3)))
    clean = []
    for i, peak in enumerate((178.0, 177.0, 176.0, 140.0, 140.0, 140.0, 140.0)):  # three hard runs, four easy
        beats = np.full(2400, 140.0)
        beats[1000:2200] = peak
        clean.append(curves_of(prepare_activity(run_with(beats, np.full(2400, 80.0), start_day=4 + i))))
    alone = estimate_thresholds(clean, day(12))[hr_key("run", "max_hr")]
    assert (alone.value, alone.warnings) == (177.0, ())
    nearby = estimate_thresholds([locked, *clean], day(12))[hr_key("run", "max_hr")]
    # the locked run gives no number, but the same watch recorded the others: he is told to look
    assert (nearby.value, nearby.warnings) == (177.0, (WARN_CADENCE_LOCK,))
    assert locked.start not in [e.start for e in nearby.evidence]
    # a ride's heart rate is not in doubt because a run was locked
    ride = curves_of(prepare_activity(make_activity(sport="cycling", heart_rate=np.full(2400, 150.0),
                                                    start=day(5))))
    found = estimate_thresholds([locked, ride], day(12))
    assert WARN_CADENCE_LOCK not in found[hr_key("ride", "max_hr")].warnings


def test_an_unlocked_run_does_feed_the_thresholds() -> None:
    clean = run_with(np.full(2400, 175.0), np.full(2400, 80.0), start_day=3)  # 160 steps a minute, 175 beats
    curves = curves_of(prepare_activity(clean))
    assert not curves.hr_cadence_lock
    found = estimate_thresholds([curves], day(10))
    assert found[hr_key("run", "max_hr")].value == pytest.approx(175.0)


def test_the_threshold_hour_fixtures_do_not_trip_the_lock() -> None:
    # the made-up athlete's flat runs (heart rate 160, cadence 90 per leg = 180 steps): nowhere near
    run = steady("running", 3600, hr=160.0, speed=3.0, cadence=90.0, altitude=100.0)
    assert not prepare_activity(run).cadence_lock


def test_sample_dates_are_the_activitys_start_not_a_date() -> None:
    hr, cadence = locked_run(600)
    start = day(5)
    prepared = prepare_activity(run_with(hr, cadence, start_day=5))
    assert prepared.start == start
    assert prepared.start.utcoffset() == timedelta(0)
