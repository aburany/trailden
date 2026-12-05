"""Results are plain dicts that survive strict JSON (no NaN: jsonb refuses it), round-trip through
``from_dict``, and are the same every time. Bad input leaves only as `EngineError`, with no value in it."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pytest
from load_helpers import day, manual_set, ride_day, steady

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.load import (
    ActivityCurves,
    ActivityLoad,
    Dismissal,
    Estimate,
    Evidence,
    LoadPolicy,
    LoadSettings,
    MeanMaximalCurve,
    MethodCoverage,
    MethodResult,
    Suggestion,
    SuggestionRef,
    ThresholdEntry,
    ThresholdHistory,
    ThresholdSet,
    ThresholdSettings,
    ThresholdValue,
    accept,
    build_history,
    compute_load,
    curves_of,
    estimate_thresholds,
    load_for_activity,
    method_coverage,
    prepare_activity,
    suggest,
    suggest_history,
    thresholds_at,
)
from trailden_engine.model import Activity
from trailden_engine.testing.arrays import make_activity
from trailden_engine.version import ENGINE_VERSION

PLAIN = (str, int, float, bool, type(None), list, dict)


def strict(data: dict[str, Any]) -> str:
    """The text a database would get. ``allow_nan=False`` raises on NaN and infinity."""
    return json.dumps(data, allow_nan=False, sort_keys=True)


def assert_plain(value: object) -> None:
    """Only the JSON types themselves: a numpy float passes ``json.dumps``, a numpy int does not."""
    assert type(value) in PLAIN, type(value)
    if isinstance(value, dict):
        for key, item in value.items():
            assert type(key) is str
            assert_plain(item)
    elif isinstance(value, list):
        for item in value:
            assert_plain(item)


def season() -> list[Activity]:
    return [
        ride_day(
            i, hard_w=280.0 if i % 30 == 2 else None, hard_hr=175.0 if i % 30 == 2 else None, with_hr=True
        )
        for i in range(70)
    ]


def typed_in() -> ThresholdHistory:
    return build_history((ThresholdEntry("athlete.resting_hr", 52.0, day(0)),
                          ThresholdEntry("ride.max_hr", 190.0, day(0))))


def all_results() -> dict[str, dict[str, Any]]:
    activities = season()
    curves = [curves_of(prepare_activity(a)) for a in activities]
    steps = suggest_history(curves, typed_in())  # the season's FTP and threshold heart rate
    assert sorted(s.key for s in steps) == ["ride.ftp", "ride.threshold_hr"]
    history = accept(typed_in(), *steps)  # typed-in and accepted entries
    load = load_for_activity(
        activities[40], history, LoadSettings(), LoadPolicy("fixed", {"ride": "heart_rate"})
    )
    open_now = suggest(curves, typed_in(), day(60))
    estimate = estimate_thresholds(curves, day(60), typed_in())["ride.ftp"]
    return {
        "curves": curves[40].to_dict(),
        "history": history.to_dict(),
        "load": load.to_dict(),
        "set": thresholds_at(history, day(40)).to_dict(),
        "settings": LoadSettings().to_dict(),
        "policy": LoadPolicy("fixed", {"ride": "power"}).to_dict(),
        "coverage": method_coverage([load], "ride").to_dict(),
        "thresholds_settings": ThresholdSettings().to_dict(),
        "entry": next(e for e in history.entries if e.suggestion is not None).to_dict(),
        "typed_entry": next(e for e in history.entries if e.suggestion is None).to_dict(),
        "step": steps[0].to_dict(),
        "open": open_now[0].to_dict(),
        "estimate": estimate.to_dict(),
        "low_estimate": estimate_thresholds(curves, day(60))["ride.threshold_hr"].to_dict(),
        "evidence": estimate.evidence[0].to_dict(),
        "dismissal": Dismissal("ride.ftp", 266.0, day(61)).to_dict(),
        "ref": steps[0].ref.to_dict(),
    }


def test_every_result_is_plain_strict_json() -> None:
    for name, data in all_results().items():
        assert_plain(data)
        text = strict(data)
        assert json.loads(text) == data, name
        assert "NaN" not in text
        assert "Infinity" not in text


def test_results_round_trip_through_from_dict() -> None:
    results = all_results()
    curves = ActivityCurves.from_dict(json.loads(strict(results["curves"])))
    assert curves.to_dict() == results["curves"]
    history = ThresholdHistory.from_dict(json.loads(strict(results["history"])))
    assert history.to_dict() == results["history"]
    load = ActivityLoad.from_dict(json.loads(strict(results["load"])))
    assert load.to_dict() == results["load"]
    assert load.engine_version == ENGINE_VERSION
    assert ThresholdSet.from_dict(results["set"]).to_dict() == results["set"]
    assert LoadSettings.from_dict(results["settings"]) == LoadSettings()
    assert LoadPolicy.from_dict(results["policy"]) == LoadPolicy("fixed", {"ride": "power"})
    assert MethodCoverage.from_dict(results["coverage"]).to_dict() == results["coverage"]
    for cls, names in ((Suggestion, ("step", "open")), (Estimate, ("estimate", "low_estimate")),
                       (Evidence, ("evidence",)), (Dismissal, ("dismissal",)), (SuggestionRef, ("ref",)),
                       (ThresholdEntry, ("entry", "typed_entry"))):
        for name in names:
            again = cls.from_dict(json.loads(strict(results[name])))
            assert again.to_dict() == results[name]
            assert again == cls.from_dict(results[name])
    # a restored history is the same history: typed-in and accepted entries, each with its reference
    assert history == ThresholdHistory.from_dict(results["history"])
    assert sorted(e.basis for e in history.entries) == 2 * ["accepted_suggestion"] + 2 * ["manual"]
    assert all((e.suggestion is not None) == (e.basis == "accepted_suggestion") for e in history.entries)
    # a restored history is a working history
    when = day(40)
    assert (
        thresholds_at(history, when).to_dict()
        == thresholds_at(ThresholdHistory.from_dict(results["history"]), when).to_dict()
    )
    assert MethodResult.from_dict(load.methods[0].to_dict()) == load.methods[0]
    assert ThresholdValue.from_dict(thresholds_at(history, day(40)).values["athlete.resting_hr"].to_dict())
    assert MeanMaximalCurve.from_dict(curves.curves["power"].to_dict()) == curves.curves["power"]


def test_a_stream_that_is_all_nan_still_serialises() -> None:
    n = 3600
    nan = np.full(n, np.nan)
    for sport in ("cycling", "running", "swimming", "hiking", "training"):
        activity = make_activity(
            sport=sport,
            sub_sport="strength_training" if sport == "training" else "generic",
            power=nan,
            heart_rate=nan,
            speed=nan,
            cadence=nan,
            altitude=nan,
            distance=nan,
        )
        prepared = prepare_activity(activity)
        curves = curves_of(prepared)
        assert curves.curves == {}
        result = compute_load(prepared, manual_set(), rpe=6.0)
        for data in (curves.to_dict(), result.to_dict()):
            assert_plain(data)
            strict(data)
        assert result.picked_points >= 0
        assert result.picked_method.value in ("fallback", "rpe")


def test_infinity_in_a_stream_is_dropped_not_stored() -> None:
    n = 1800
    power = np.full(n, 200.0)
    power[100] = np.inf
    heart_rate = np.full(n, 140.0)
    heart_rate[200] = -np.inf
    activity = make_activity(sport="cycling", power=power, heart_rate=heart_rate)
    prepared = prepare_activity(activity)
    result = compute_load(prepared, manual_set())
    strict(result.to_dict())
    strict(curves_of(prepared).to_dict())
    assert prepared.counts["power_impossible"] == 1
    assert prepared.counts["hr_impossible"] == 1


def test_nan_and_infinity_in_a_result_become_none() -> None:
    method = MethodResult.from_dict(
        {
            "method": "power",
            "possible": True,
            "points": float("nan"),
            "intensity_factor": float("inf"),
            "seconds_used": 1,
            "seconds_active": 1,
            "confidence": "low",
            "reasons": [],
            "detail": {"x": float("nan")},
        }
    )
    assert method.points is None
    assert method.intensity_factor is None
    data = method.to_dict()
    assert data["points"] is None
    assert data["detail"] == {"x": None}
    strict(data)


def test_same_input_same_output() -> None:
    first, second = all_results(), all_results()
    assert strict(first) == strict(second)


def test_the_order_activities_and_entries_are_given_in_changes_nothing() -> None:
    curves = [curves_of(prepare_activity(a)) for a in season()]
    shuffled = list(reversed(curves))
    assert suggest_history(curves, typed_in()) == suggest_history(shuffled, typed_in())
    assert suggest(curves, typed_in(), day(60)) == suggest(shuffled, typed_in(), day(60))
    assert estimate_thresholds(curves, day(60)) == estimate_thresholds(shuffled, day(60))
    entries = typed_in().entries
    assert build_history(entries).to_dict() == build_history(tuple(reversed(entries))).to_dict()


def test_results_carry_the_engine_version() -> None:
    activity = steady("cycling", 600, power=200.0)
    prepared = prepare_activity(activity)
    assert compute_load(prepared, manual_set()).engine_version == ENGINE_VERSION
    assert curves_of(prepared).engine_version == ENGINE_VERSION
    assert build_history().engine_version == ENGINE_VERSION
    assert all_results()["open"]["engine_version"] == ENGINE_VERSION


def test_no_value_of_the_file_is_in_a_result() -> None:
    activity = make_activity(
        sport="cycling", power=np.full(1200, 200.0), sha="987650123ZZMARKERZZ" + "0" * 44
    )
    text = strict(compute_load(prepare_activity(activity), manual_set()).to_dict())
    text += strict(curves_of(prepare_activity(activity)).to_dict())
    found = estimate_thresholds([curves_of(prepare_activity(activity))], day(1))
    assert found["ride.ftp"].evidence  # the activity is the evidence: its start and its 20-minute power
    text += strict(found["ride.ftp"].to_dict())
    assert "ZZMARKERZZ" not in text
    assert "987650123" not in text


# ---------------------------------------------------------------- bad input


def test_bad_dicts_raise_engine_error_only_and_never_quote_a_value() -> None:
    good = all_results()
    marker = "ZZMARKERZZ"
    broken: list[tuple[Any, dict[str, Any]]] = []
    for cls, key in (
        (ActivityLoad, "load"),
        (ActivityCurves, "curves"),
        (ThresholdHistory, "history"),
        (ThresholdSet, "set"),
        (LoadSettings, "settings"),
        (LoadPolicy, "policy"),
        (MethodCoverage, "coverage"),
        (ThresholdSettings, "thresholds_settings"),
        (ThresholdEntry, "entry"),
        (Suggestion, "step"),
        (Estimate, "estimate"),
        (Evidence, "evidence"),
        (Dismissal, "dismissal"),
        (SuggestionRef, "ref"),
    ):
        data = good[key]
        broken.append((cls, {}))  # empty
        broken.append((cls, {k: marker for k in data}))  # every field a marker string
        broken.append((cls, {k: None for k in data}))  # every field None
        first = next(iter(data))
        broken.append((cls, {**data, first: [marker]}))
    for cls, data in broken:
        with pytest.raises(EngineError) as caught:
            cls.from_dict(data)
        assert caught.value.code is ErrorCode.INVALID_INPUT
        assert marker not in str(caught.value)
        assert marker not in json.dumps(caught.value.report())


def test_a_bad_date_in_a_dict_is_invalid_input() -> None:
    data = all_results()["load"]
    data["start"] = "2026-13-45T99:00:00+00:00"
    with pytest.raises(EngineError) as caught:
        ActivityLoad.from_dict(data)
    assert caught.value.code is ErrorCode.INVALID_INPUT
    data["start"] = "2026-01-05T08:00:00"  # no time zone
    with pytest.raises(EngineError):
        ActivityLoad.from_dict(data)


def test_a_wrong_argument_never_leaks_a_python_error() -> None:
    activity = steady("cycling", 600, power=200.0)
    with pytest.raises(EngineError):
        compute_load(prepare_activity(activity), "not a threshold set")  # type: ignore[arg-type]
    with pytest.raises(EngineError):
        prepare_activity("not an activity")  # type: ignore[arg-type]
    with pytest.raises(EngineError):
        build_history("nothing")  # type: ignore[arg-type]
    with pytest.raises(EngineError):
        estimate_thresholds([], datetime(2026, 1, 1))


def test_settings_that_make_no_sense_are_refused() -> None:
    for kwargs in (
        {"trimp_b": -1.0},
        {"trimp_a": float("nan")},
        {"rpe_at_threshold": 11.0},
        {"rpe_at_threshold": 0.0},
        {"fallback_points_per_hour": {"ride": 50.0}},
    ):
        with pytest.raises(EngineError) as caught:
            LoadSettings(**kwargs)  # type: ignore[arg-type]
        assert caught.value.code is ErrorCode.INVALID_INPUT


# ---------------------------------------------------------------- speed


def test_a_six_hour_activity_takes_well_under_100_ms_for_curves_and_load() -> None:
    n = 6 * 3600
    rng = np.random.default_rng(3)
    t = np.arange(n)
    cadence = np.round(86 + 3 * np.sin(t / 50) + rng.normal(0, 1, n))
    run = make_activity(
        sport="running",
        speed=np.clip(3 + 0.5 * np.sin(t / 200) + rng.normal(0, 0.2, n), 0.5, 6),
        heart_rate=np.clip(140 + 20 * np.sin(t / 500) + rng.normal(0, 2, n), 60, 195),
        altitude=100 + 40 * np.sin(t / 900) + rng.normal(0, 0.3, n),
        cadence=cadence,
        start=datetime(2026, 2, 1, 8, tzinfo=UTC),
    )
    ride = make_activity(
        sport="cycling",
        power=np.clip(200 + 60 * np.sin(t / 300) + rng.normal(0, 40, n), 0, 900),
        heart_rate=np.clip(140 + 20 * np.sin(t / 500) + rng.normal(0, 2, n), 60, 195),
    )
    thresholds = manual_set()
    for activity in (run, ride):
        best = 1e9
        for _ in range(5):
            started = time.perf_counter()
            prepared = prepare_activity(activity)
            curves_of(prepared)
            compute_load(prepared, thresholds)
            best = min(best, time.perf_counter() - started)
        assert best < 0.1, best  # measured: a few milliseconds


def test_the_building_blocks_also_raise_only_engine_error() -> None:
    from trailden_engine.load import clean_heart_rate, fit_critical_speed, mean_maximal, normalized, trimp

    ones = np.ones(10)
    short = np.ones(5, dtype=bool)
    with pytest.raises(EngineError):
        mean_maximal(ones, short, "power", "W", paused_counts_as_zero=True)  # lengths differ
    with pytest.raises(EngineError):
        clean_heart_rate(ones, short, None, "ride")
    with pytest.raises(EngineError):
        normalized("not an array")  # type: ignore[arg-type]
    with pytest.raises(EngineError):
        trimp(ones, 50.0, 50.0, 0.64, 1.92)  # a zero reserve: divides by zero
    with pytest.raises(EngineError):
        fit_critical_speed("nothing")  # type: ignore[arg-type]


def test_an_activity_with_no_active_seconds_or_only_a_few_does_not_crash() -> None:
    for seconds, active_seconds in ((600, 0), (600, 20), (40, 40)):
        active = np.zeros(seconds, dtype=bool)
        active[:active_seconds] = True
        activity = make_activity(
            sport="cycling", power=np.full(seconds, 200.0), heart_rate=np.full(seconds, 140.0), active=active
        )
        prepared = prepare_activity(activity)
        result = compute_load(prepared, manual_set())
        assert result.seconds_active == active_seconds
        assert result.picked_method.value == "fallback"  # under a minute of data: no real method is possible
        strict(result.to_dict())
        strict(curves_of(prepared).to_dict())
