"""Grade and grade-adjusted speed, from arrays and from made-up files (FIT and GPX)."""

from __future__ import annotations

import numpy as np
import pytest
from load_helpers import CS, manual_set

from trailden_engine.load import Confidence, Method, Reason, compute_load, prepare_activity
from trailden_engine.load.grade import (
    SOURCE_ALTITUDE,
    SOURCE_FLAT_INDOOR,
    SOURCE_FLAT_NO_ALTITUDE,
    grade_adjusted_speed,
    smooth_centered,
    speed_stream,
)
from trailden_engine.model import SourceFormat
from trailden_engine.pipeline import read_activity
from trailden_engine.testing.arrays import make_activity
from trailden_engine.testing.synth import Leg, Scenario, to_fit, to_gpx

# C(0.1) / C(0) from the hand sum in test_load_known_answers: 5.968214 / 3.6
RATIO_10_PERCENT = 5.968214 / 3.6


def ramp(n: int, speed: float, grade: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = np.arange(n, dtype=np.float64)
    distance = speed * t
    return np.full(n, speed), distance, 100.0 + grade * distance


def test_a_steady_10_percent_climb_is_speed_times_cost_ratio_everywhere_even_at_the_ends() -> None:
    speed, distance, altitude = ramp(1000, 2.0, 0.10)
    result = grade_adjusted_speed(speed, distance, altitude, np.ones(1000, dtype=bool), indoor=False)
    assert result.source == SOURCE_ALTITUDE
    assert result.clamped_seconds == 0
    expected = 2.0 * RATIO_10_PERCENT  # 3.3157 m/s: the flat speed that costs the same
    assert np.allclose(result.grade, 0.10, atol=1e-9)
    assert np.allclose(result.gas, expected, atol=1e-6)  # including the first and last seconds


def test_a_gentle_descent_is_slower_in_grade_adjusted_terms() -> None:
    speed, distance, altitude = ramp(1000, 3.0, -0.10)
    result = grade_adjusted_speed(speed, distance, altitude, np.ones(1000, dtype=bool), indoor=False)
    assert np.allclose(result.gas, 3.0 * 2.151706 / 3.6, atol=1e-6)  # about 1.79 m/s


def test_the_smoothing_window_shrinks_symmetrically_so_a_ramp_stays_a_ramp() -> None:
    line = 5.0 + 0.3 * np.arange(200, dtype=np.float64)
    assert np.allclose(smooth_centered(line, 7), line, atol=1e-9)
    noisy = line.copy()
    noisy[100] += 3.0
    assert smooth_centered(noisy, 7)[100] == pytest.approx(line[100] + 3.0 / 15)


def test_a_grade_over_the_limit_is_clamped_and_counted() -> None:
    speed, distance, altitude = ramp(300, 1.0, 0.8)
    result = grade_adjusted_speed(speed, distance, altitude, np.ones(300, dtype=bool), indoor=False)
    assert result.clamped_seconds == 300
    assert np.allclose(result.grade, 0.45)
    # C(0.45) by hand (the sum is written out in test_load_known_answers): 19.4260145625 J/kg/m, so the
    # grade-adjusted speed is 1.0 x 19.4260145625 / 3.6 = 5.3961 m/s
    assert np.allclose(result.gas, 1.0 * 19.4260145625 / 3.6, atol=1e-9)
    assert result.gas[150] == pytest.approx(5.3961, abs=1e-4)


def test_standing_still_has_no_grade() -> None:
    n = 600
    distance = np.concatenate([np.arange(300, dtype=np.float64) * 2.0, np.full(300, 598.0)])
    altitude = np.concatenate([100 + 0.05 * distance[:300], np.full(300, 130.0)])
    speed = np.concatenate([np.full(300, 2.0), np.zeros(300)])
    result = grade_adjusted_speed(speed, distance, altitude, np.ones(n, dtype=bool), indoor=False)
    assert np.isfinite(result.grade).all()  # no NaN: a stop has a grade (or 0), never a hole
    assert (result.gas[350:] == 0.0).all()  # speed 0 stays 0 whatever the grade


def test_indoor_and_missing_altitude_mean_grade_zero_and_say_so() -> None:
    speed = np.full(300, 3.0)
    active = np.ones(300, dtype=bool)
    indoor = grade_adjusted_speed(speed, None, None, active, indoor=True)
    assert indoor.source == SOURCE_FLAT_INDOOR
    assert np.array_equal(indoor.gas, speed)
    flat = grade_adjusted_speed(speed, np.cumsum(speed), None, active, indoor=False)
    assert flat.source == SOURCE_FLAT_NO_ALTITUDE
    assert np.array_equal(flat.gas, speed)


def test_indoor_run_points_say_the_grade_was_assumed() -> None:
    activity = make_activity(sport="running", sub_sport="treadmill", speed=np.full(3600, CS), has_gps=False)
    result = compute_load(prepare_activity(activity), manual_set())
    gap = result.method_result(Method.GRADE_ADJUSTED_PACE)
    assert gap is not None
    assert gap.points == pytest.approx(100.0, abs=1e-6)
    assert gap.reasons == (Reason.INDOOR_GRADE_FLAT.value,)
    assert gap.confidence is Confidence.MEDIUM


def test_a_run_without_altitude_is_low_confidence() -> None:
    activity = make_activity(sport="running", speed=np.full(3600, CS))
    gap = compute_load(prepare_activity(activity), manual_set()).method_result(Method.GRADE_ADJUSTED_PACE)
    assert gap is not None
    assert gap.reasons == (Reason.GRADE_ASSUMED_FLAT.value,)
    assert gap.confidence is Confidence.LOW


def test_speed_comes_from_distance_when_the_file_has_no_speed() -> None:
    n = 600
    distance = 3.0 * np.arange(n, dtype=np.float64)
    stream, source = speed_stream(None, distance, np.ones(n, dtype=bool))
    assert source == "distance"
    assert stream is not None
    assert np.allclose(stream, 3.0)
    none, source = speed_stream(None, None, np.ones(n, dtype=bool))
    assert none is None
    assert source == "none"


# ---------------------------------------------------------------- made-up files


def hill_scenario(grade: float, cs: float = CS, seconds: int = 3600) -> Scenario:
    """A run up a constant grade, at the speed whose grade-adjusted speed is exactly ``cs``."""
    # C(0.05) = 155.4 x 0.05^5 - 30.4 x 0.05^4 - 43.3 x 0.05^3 + 46.3 x 0.05^2 + 19.5 x 0.05 + 3.6, by hand:
    cost = 0.0000485625 - 0.00019 - 0.0054125 + 0.11575 + 0.975 + 3.6
    assert grade == 0.05
    assert cost == pytest.approx(4.6851960625, abs=1e-12)
    speed = cs * 3.6 / cost
    return Scenario((Leg(seconds, speed_mps=speed, climb_m=grade * speed * seconds),), sport="running")


def test_a_made_up_hill_run_at_the_grade_adjusted_critical_speed_is_about_100_points() -> None:
    """Built with `synth`: an hour up a 5 % hill at the speed whose grade-adjusted speed is the critical
    speed. Expected: 100. The tolerance is 0.2 point (measured: 99.99). It can't be exact: a FIT file keeps
    altitude in steps of 0.2 m (up to 0.2 % of grade over the 100 m window, which the 15-second smoothing
    mostly averages out) and speed in steps of 1 mm/s."""
    activity = read_activity(to_fit(hill_scenario(0.05)))
    assert activity.sport_family == "run"
    prepared = prepare_activity(activity)
    assert prepared.grade_source == SOURCE_ALTITUDE
    assert not prepared.altitude_from_gpx
    result = compute_load(prepared, manual_set())
    gap = result.method_result(Method.GRADE_ADJUSTED_PACE)
    assert gap is not None
    assert gap.points == pytest.approx(100.0, abs=0.2)
    assert gap.confidence is Confidence.HIGH  # barometric altitude from a FIT file, manual threshold
    # the same hour with the grade ignored would be far lower: that is the whole point of the adjustment
    speed = CS * 3.6 / (0.0000485625 - 0.00019 - 0.0054125 + 0.11575 + 0.975 + 3.6)
    assert (speed / CS) ** 2 * 100 == pytest.approx(59.0, abs=0.1)  # 2.305 / 3.0, squared


def test_a_gpx_run_gets_its_speed_from_distance_and_low_confidence_for_its_altitude() -> None:
    activity = read_activity(to_gpx(hill_scenario(0.05, seconds=1800)))
    assert activity.identity.format is SourceFormat.GPX
    assert "speed" not in activity.streams.channels  # a GPX file has no speed
    prepared = prepare_activity(activity)
    assert prepared.speed_source == "distance"
    assert prepared.altitude_from_gpx
    result = compute_load(prepared, manual_set())
    gap = result.method_result(Method.GRADE_ADJUSTED_PACE)
    assert gap is not None
    assert gap.possible
    assert gap.points == pytest.approx(50.0, abs=0.2)  # half an hour at the critical speed
    assert gap.reasons == (Reason.GPX_ALTITUDE.value,)
    assert gap.confidence is Confidence.LOW
