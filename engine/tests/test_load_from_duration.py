"""The load of a workout without a recording (entered by hand, importer part 2): from its rating by the
strength method, else from its time alone. Known answers, worked out by hand."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from trailden_engine.errors import EngineError
from trailden_engine.load import (
    DEFAULT_FALLBACK_POINTS_PER_HOUR,
    FAMILIES,
    ActivityLoad,
    Confidence,
    LoadPolicy,
    LoadSettings,
    Method,
    Reason,
    cascade_for,
    load_from_duration,
)
from trailden_engine.version import ENGINE_VERSION

START = datetime(2031, 7, 16, 7, 0, tzinfo=UTC)


def test_a_rated_hour_at_the_threshold_rating_is_100_points() -> None:
    found = load_from_duration(START, "run", 3600, rpe=7.0)
    assert found.picked_method is Method.RPE
    assert found.picked_points == pytest.approx(100.0)
    assert found.picked_confidence is Confidence.LOW
    assert found.picked_reasons == (Reason.RPE_CALIBRATION_GUESS.value,)


@pytest.mark.parametrize(("family", "seconds", "rpe", "points"), [
    ("run", 2950, 6.0, 2950 / 60 * 6 * 100 / (60 * 7)),  # 42.14...
    ("strength", 1800, 7.0, 50.0),
    ("swim", 2100, 10.0, 2100 / 60 * 10 * 100 / (60 * 7)),
    ("other", 1800, 8.5, 30 * 8.5 * 100 / 420),
])
def test_with_a_rating_the_points_are_minutes_times_the_rating(family: str, seconds: int, rpe: float,
                                                               points: float) -> None:
    found = load_from_duration(START, family, seconds, rpe=rpe)
    assert (found.picked_method, found.family, found.seconds_active) == (Method.RPE, family, seconds)
    assert found.picked_points == pytest.approx(points)
    rated = found.method_result(Method.RPE)
    assert rated is not None
    assert rated.detail == {"minutes": pytest.approx(seconds / 60), "rpe": rpe}


@pytest.mark.parametrize("family", FAMILIES)
def test_without_a_rating_the_points_are_the_time_alone(family: str) -> None:
    found = load_from_duration(START, family, 5400)
    assert found.picked_method is Method.FALLBACK
    assert found.picked_points == pytest.approx(1.5 * DEFAULT_FALLBACK_POINTS_PER_HOUR[family])
    assert found.picked_confidence is Confidence.LOW
    assert found.picked_reasons == (Reason.FALLBACK_DEFAULT_RATE.value,)
    rated = found.method_result(Method.RPE)
    assert rated is not None
    assert (rated.possible, rated.reasons) == (False, (Reason.NO_RPE.value,))


@pytest.mark.parametrize("family", FAMILIES)
def test_every_method_is_named_and_those_that_read_samples_are_not_possible(family: str) -> None:
    found = load_from_duration(START, family, 600, rpe=5.0)
    order = [m.method for m in found.methods]
    assert order == [Method.RPE, *(m for m in cascade_for(family) if m is not Method.RPE)]
    for result in found.methods:
        if result.method in (Method.RPE, Method.FALLBACK):
            assert result.possible
        else:
            assert (result.possible, result.points, result.reasons) == (False, None,
                                                                         (Reason.NO_RECORDING.value,))


def test_no_threshold_is_read_and_no_cleaning_ran() -> None:
    found = load_from_duration(START, "ride", 4400)
    assert found.thresholds_valid_from is None
    assert found.cleaning == {}
    assert found.start == START
    assert found.engine_version == ENGINE_VERSION
    assert found.policy_mode == "cascade"


def test_a_rating_out_of_range_is_no_rating() -> None:
    for rpe in (0.0, 11.0, float("nan"), -1.0):
        found = load_from_duration(START, "run", 1800, rpe=rpe)
        assert found.picked_method is Method.FALLBACK
        rated = found.method_result(Method.RPE)
        assert rated is not None
        assert rated.reasons == (Reason.RPE_OUT_OF_RANGE.value,)


def test_the_settings_count_as_for_a_recorded_workout() -> None:
    settings = LoadSettings(rpe_at_threshold=6.0, rpe_calibrated=True,
                            fallback_points_per_hour={"other": 10.0, "run": 80.0})
    rated = load_from_duration(START, "run", 3600, settings, rpe=6.0)
    assert rated.picked_points == pytest.approx(100.0)
    assert (rated.picked_confidence, rated.picked_reasons) == (Confidence.MEDIUM, ())
    assert load_from_duration(START, "run", 1800, settings).picked_points == pytest.approx(40.0)
    assert load_from_duration(START, "ski", 3600, settings).picked_points == pytest.approx(10.0)  # "other"


def test_a_fixed_policy_cannot_be_followed_and_says_so() -> None:
    fixed = LoadPolicy("fixed", {"run": "grade_adjusted_pace", "strength": "rpe"})
    run = load_from_duration(START, "run", 1800, policy=fixed, rpe=6.0)
    assert run.picked_method is Method.RPE
    assert Reason.NOT_THE_SPORT_METHOD.value in run.picked_reasons
    assert run.policy_mode == "fixed"
    strength = load_from_duration(START, "strength", 1800, policy=fixed, rpe=6.0)
    assert Reason.NOT_THE_SPORT_METHOD.value not in strength.picked_reasons
    unrated = load_from_duration(START, "strength", 1800, policy=fixed)
    assert Reason.NOT_THE_SPORT_METHOD.value in unrated.picked_reasons
    ride = load_from_duration(START, "ride", 1800, policy=fixed)  # no fixed method for rides: nothing to say
    assert Reason.NOT_THE_SPORT_METHOD.value not in ride.picked_reasons


def test_zero_seconds_is_zero_points() -> None:
    assert load_from_duration(START, "walk_hike", 0, rpe=5.0).picked_points == 0.0
    assert load_from_duration(START, "walk_hike", 0).picked_points == 0.0


def test_the_result_round_trips_as_any_load_does() -> None:
    found = load_from_duration(START, "swim", 2100, rpe=4.0)
    data = found.to_dict()
    assert ActivityLoad.from_dict(json.loads(json.dumps(data, allow_nan=False))) == found


@pytest.mark.parametrize(("args", "kwargs"), [
    ((datetime(2031, 7, 16, 7, 0), "run", 60), {}),  # a naive start
    ((START, "football", 60), {}),  # not a family
    ((START, "run", -1), {}),
    ((START, "run", 60.5), {}),  # whole seconds
    ((START, "run", True), {}),
    ((START, "run", 60), {"rpe": True}),
    ((START, "run", 60), {"rpe": "7"}),
])
def test_invalid_input_is_refused_with_the_engines_code(args: tuple[object, ...],
                                                        kwargs: dict[str, object]) -> None:
    with pytest.raises(EngineError) as raised:
        load_from_duration(*args, **kwargs)  # type: ignore[arg-type]
    assert raised.value.code.value == "invalid_input"
