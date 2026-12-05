"""Which method an activity's points come from: `cascade`, `fixed`, and the coverage count."""

from __future__ import annotations

import numpy as np
import pytest
from load_helpers import FTP, HR_THRESHOLD, manual_set, steady

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.load import (
    CASCADE,
    ActivityLoad,
    LoadPolicy,
    LoadSettings,
    Method,
    Reason,
    ThresholdSet,
    compute_load,
    method_coverage,
    prepare_activity,
)
from trailden_engine.testing.arrays import make_activity

CASCADE_POLICY = LoadPolicy()


def load(activity, policy: LoadPolicy | None = None, rpe: float | None = None) -> ActivityLoad:
    return compute_load(prepare_activity(activity), manual_set(), LoadSettings(), policy, rpe=rpe)


def fixed(family: str, method: Method) -> LoadPolicy:
    return LoadPolicy("fixed", {family: method.value})


def test_the_cascade_order_per_family_is_the_one_in_the_plan() -> None:
    assert CASCADE["ride"] == (Method.POWER, Method.HEART_RATE, Method.FALLBACK)
    assert CASCADE["run"] == (Method.GRADE_ADJUSTED_PACE, Method.HEART_RATE, Method.FALLBACK)
    assert CASCADE["swim"] == (Method.SWIM_PACE, Method.HEART_RATE, Method.FALLBACK)
    for family in ("walk_hike", "ski", "row", "other", "multisport"):
        assert CASCADE[family] == (Method.HEART_RATE, Method.FALLBACK)
    assert CASCADE["strength"] == (Method.RPE, Method.FALLBACK)


def test_the_default_policy_is_the_cascade() -> None:
    assert LoadPolicy().mode == "cascade"


@pytest.mark.parametrize(
    ("sport", "sub", "channels", "expected"),
    [
        ("cycling", "road", {"power": FTP, "hr": HR_THRESHOLD}, Method.POWER),
        ("cycling", "road", {"hr": HR_THRESHOLD}, Method.HEART_RATE),
        ("cycling", "road", {}, Method.FALLBACK),
        ("running", "generic", {"speed": 3.0, "altitude": 100.0, "hr": 150.0}, Method.GRADE_ADJUSTED_PACE),
        ("running", "generic", {"hr": 150.0}, Method.HEART_RATE),
        ("swimming", "open_water", {"speed": 1.0, "hr": 140.0}, Method.SWIM_PACE),
        ("swimming", "open_water", {"hr": 140.0}, Method.HEART_RATE),
        ("hiking", "generic", {"hr": 130.0}, Method.HEART_RATE),
        ("hiking", "generic", {}, Method.FALLBACK),
        ("cross_country_skiing", "generic", {"hr": 150.0}, Method.HEART_RATE),
        ("rowing", "generic", {}, Method.FALLBACK),
        ("multisport", "generic", {"hr": 150.0}, Method.HEART_RATE),
        ("training", "strength_training", {"hr": 150.0}, Method.RPE),
    ],
)
def test_cascade_takes_the_first_possible_method(
    sport: str, sub: str, channels: dict[str, float], expected: Method
) -> None:
    activity = steady(sport, 1800, sub_sport=sub, **channels)  # type: ignore[arg-type]
    result = load(activity, rpe=6.0)
    assert result.picked_method is expected
    assert Reason.NOT_THE_SPORT_METHOD.value not in result.picked_reasons
    assert result.policy_mode == "cascade"


def test_every_possible_method_is_worked_out_not_only_the_picked_one() -> None:
    result = load(steady("cycling", 3600, power=0.8 * FTP, hr=HR_THRESHOLD))
    by = {m.method: m for m in result.methods}
    assert by[Method.POWER].points == pytest.approx(64.0, abs=1e-6)
    assert by[Method.HEART_RATE].points == pytest.approx(
        100.0, abs=1e-6
    )  # an interval-less ride: they differ
    assert by[Method.FALLBACK].points == pytest.approx(50.0, abs=1e-9)
    assert result.picked_method is Method.POWER


def test_methods_that_were_not_possible_say_why() -> None:
    result = load(steady("cycling", 1800))
    power, hr = result.methods[0], result.methods[1]
    assert not power.possible
    assert power.points is None
    assert power.reasons == (Reason.NO_POWER_DATA.value,)
    assert not hr.possible
    assert hr.reasons == (Reason.NO_HEART_RATE_DATA.value,)
    assert result.picked_method is Method.FALLBACK


def test_a_missing_threshold_is_a_reason_not_a_crash() -> None:
    activity = steady("cycling", 1800, power=200.0)
    result = compute_load(prepare_activity(activity), manual_set({}, with_hr=False))
    power = result.method_result(Method.POWER)
    assert power is not None
    assert power.possible
    bare = compute_load(prepare_activity(activity), ThresholdSet(None, False, {}))
    missing = bare.method_result(Method.POWER)
    assert missing is not None
    assert not missing.possible
    assert missing.reasons == (Reason.MISSING_THRESHOLD.value,)
    assert bare.picked_method is Method.FALLBACK


# ---------------------------------------------------------------- fixed


def test_fixed_uses_the_named_method_when_it_is_possible() -> None:
    activity = steady("cycling", 3600, power=0.8 * FTP, hr=HR_THRESHOLD)
    result = load(activity, fixed("ride", Method.HEART_RATE))
    assert result.picked_method is Method.HEART_RATE
    assert result.picked_points == pytest.approx(100.0, abs=1e-6)
    assert Reason.NOT_THE_SPORT_METHOD.value not in result.picked_reasons
    assert result.policy_mode == "fixed"


def test_fixed_goes_on_down_the_cascade_and_marks_the_activity() -> None:
    # fixed on power, an activity with heart rate only: the next method after power is heart rate
    hr_only = load(steady("cycling", 1800, hr=HR_THRESHOLD), fixed("ride", Method.POWER))
    assert hr_only.picked_method is Method.HEART_RATE
    assert Reason.NOT_THE_SPORT_METHOD.value in hr_only.picked_reasons
    # fixed on power, nothing else at all: the fallback
    nothing = load(steady("cycling", 1800), fixed("ride", Method.POWER))
    assert nothing.picked_method is Method.FALLBACK
    assert Reason.NOT_THE_SPORT_METHOD.value in nothing.picked_reasons


def test_fixed_on_heart_rate_never_goes_back_up_to_power() -> None:
    """Continue downward from the fixed method: a ride with power but no heart rate, under a fixed heart-rate
    policy, gets the fallback, not its power (restarting from the top would give a different number)."""
    result = load(steady("cycling", 3600, power=FTP), fixed("ride", Method.HEART_RATE))
    assert result.picked_method is Method.FALLBACK
    assert result.picked_points == pytest.approx(50.0, abs=1e-9)
    assert result.method_result(Method.POWER).points == pytest.approx(100.0, abs=1e-6)  # type: ignore[union-attr]
    assert Reason.NOT_THE_SPORT_METHOD.value in result.picked_reasons


def test_a_family_without_a_fixed_entry_follows_the_cascade() -> None:
    policy = fixed("ride", Method.HEART_RATE)
    run = load(steady("running", 1800, speed=3.0, altitude=100.0, hr=150.0), policy)
    assert run.picked_method is Method.GRADE_ADJUSTED_PACE


def test_fixed_on_the_fallback_always_works() -> None:
    result = load(steady("running", 1800, speed=3.0, altitude=100.0), fixed("run", Method.FALLBACK))
    assert result.picked_method is Method.FALLBACK
    assert Reason.NOT_THE_SPORT_METHOD.value not in result.picked_reasons


def test_a_policy_that_names_an_impossible_method_is_refused_without_the_value() -> None:
    with pytest.raises(EngineError) as caught:
        LoadPolicy("fixed", {"ride": "swim_pace"})
    assert caught.value.code is ErrorCode.INVALID_INPUT
    assert "swim_pace" not in str(caught.value)
    with pytest.raises(EngineError):
        LoadPolicy("fixed", {"cycling": "power"})  # a family name, not a sport name
    with pytest.raises(EngineError):
        LoadPolicy("sometimes")
    with pytest.raises(EngineError):
        LoadPolicy("fixed", {"strength": "heart_rate"})  # strength never uses heart rate


# ---------------------------------------------------------------- coverage


def test_the_coverage_helper_counts_what_each_method_covers() -> None:
    rides = [
        steady("cycling", 1800, power=200.0, hr=140.0),
        steady("cycling", 1800, power=210.0),
        steady("cycling", 1800, hr=150.0),
        steady("cycling", 1800, hr=150.0),
        steady("cycling", 1800),
    ]
    run = steady("running", 1800, speed=3.0, altitude=100.0)
    results = [load(a) for a in (*rides, run)]
    cover = method_coverage(results, "ride")
    assert cover.family == "ride"
    assert cover.activities == 5
    assert cover.possible == {"power": 2, "heart_rate": 3, "fallback": 5}
    assert cover.picked == {"power": 2, "heart_rate": 2, "fallback": 1}
    assert cover.not_the_sport_method == 0

    # the same rides under a fixed power policy: three of the five can't use it
    under_fixed = [load(a, fixed("ride", Method.POWER)) for a in rides]
    again = method_coverage(under_fixed, "ride")
    assert again.possible == cover.possible  # what each method could cover does not depend on the policy
    assert again.picked == {"power": 2, "heart_rate": 2, "fallback": 1}
    assert again.not_the_sport_method == 3
    assert method_coverage(results, "run").possible == {
        "grade_adjusted_pace": 1,
        "heart_rate": 0,
        "fallback": 1,
    }
    assert method_coverage(results, "swim").activities == 0


def test_nothing_is_picked_from_data_that_is_mostly_missing() -> None:
    n = 1000
    power = np.full(n, 200.0)
    power[100:900] = np.nan  # a power meter that dropped out for most of the ride
    activity = make_activity(sport="cycling", power=power)
    result = load(activity)
    power_result = result.method_result(Method.POWER)
    assert power_result is not None
    assert not power_result.possible
    assert power_result.reasons == (Reason.TOO_FEW_VALID_SECONDS.value,)
    assert result.picked_method is Method.FALLBACK
