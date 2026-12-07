"""Stage A of the records: one activity's best efforts by distance and by duration, and its own totals.

Every activity is made up, built from arrays. Expected numbers are worked out by hand from the speeds and
the seconds, never by calling the code under test.
"""

from __future__ import annotations

import json
import math
import random
import time
from dataclasses import replace

import numpy as np
import pytest
from records_helpers import refused, stored

from trailden_engine.errors import ErrorCode
from trailden_engine.load import CHANNEL_POWER, curves_of, prepare_activity
from trailden_engine.model import Activity, PauseSource, RawTrack
from trailden_engine.records import (
    DEFAULT_DISTANCES,
    ActivityEfforts,
    Effort,
    EffortSettings,
    distance_code,
    duration_code,
    effort_kind,
    efforts_of,
    fastest_stretch,
)
from trailden_engine.summary import summarize
from trailden_engine.testing.arrays import active_of, blocks, make_activity
from trailden_engine.version import ENGINE_VERSION

PACE_5 = 1000 / 300  # 5:00 per km, in m/s
PACE_4 = 1000 / 240  # 4:00 per km


def by_distance(found: ActivityEfforts) -> dict[str, Effort]:
    return {e.code.split(":")[1]: e for e in found.efforts if effort_kind(e.code) == "distance"}


def from_moved(moved: np.ndarray, **kwargs: object) -> Activity:
    """An activity whose distance grows by ``moved`` metres in each second (and has no speed stream)."""
    distance = np.concatenate(([0.0], np.cumsum(moved)[:-1]))
    return make_activity(distance=distance, **kwargs)  # type: ignore[arg-type]


def summary_ascent(activity: Activity) -> float | None:
    """The climbing the workout's own summary would state for these 1 Hz values (``summary.summarize``)."""
    streams = activity.streams
    n = len(streams)
    edges = np.flatnonzero(np.diff(np.concatenate(([False], streams.active, [False])).astype(np.int8)))
    track = RawTrack(t=np.arange(n, dtype=np.float64), channels=dict(streams.channels),
                     active=tuple((float(a), float(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)),
                     pause_source=PauseSource.NONE)
    return summarize(track, streams).ascent_m


# ================================================================ best efforts by distance


def test_a_steady_run_at_five_minutes_a_kilometre() -> None:
    # 10.5 km at 5:00 /km: 3150 s
    run = make_activity(sport="running", speed=np.full(3150, PACE_5))
    found = efforts_of(run)
    best = by_distance(found)
    assert set(best) == {"400m", "1k", "1mile", "5k", "10k"}  # no half marathon, no marathon
    assert best["400m"].value == pytest.approx(120.0, abs=1e-6)  # 0.4 x 300
    assert best["1k"].value == pytest.approx(300.0, abs=1e-6)
    assert best["1mile"].value == pytest.approx(482.8032, abs=1e-6)  # 1.609344 x 300
    assert best["5k"].value == pytest.approx(1500.0, abs=1e-6)
    assert best["10k"].value == pytest.approx(3000.0, abs=1e-6)
    assert all(e.start_s == 0.0 for e in best.values())  # every stretch is as fast: the earliest is taken
    assert found.distance_m == pytest.approx(10_500.0, abs=1e-6)
    assert found.moving_s == 3150
    assert (found.family, found.indoor, found.cut, found.climb_m) == ("run", False, None, None)
    assert found.engine_version == ENGINE_VERSION
    assert found.settings_version == EffortSettings().version()


def test_the_clock_of_a_stretch_runs_through_a_pause() -> None:
    # 1 km at 5:00, 1 km at 4:00, 1 km at 5:00, then a kilometre run in two fast halves (500 m in 100 s
    # each) with a 60 s pause between them, then 1 km at 5:00.
    parts = [(300, PACE_5), (240, PACE_4), (300, PACE_5), (100, 5.0), (60, None), (100, 5.0), (300, PACE_5)]
    run = make_activity(sport="running", speed=blocks(parts), active=active_of(parts))
    best = by_distance(efforts_of(run))
    # Elapsed time: the two halves took 100 + 60 + 100 = 260 s, so the 4:00 kilometre (240 s) is the best.
    # By moving time the halves would be a 200 s kilometre, and this would fail.
    assert best["1k"].value == pytest.approx(240.0, abs=1e-6)
    assert best["1k"].start_s == pytest.approx(300.0, abs=1e-6)
    # Inside one half nothing is paused: 400 m at 5 m/s is 80 s, first in the half that starts at 840 s.
    assert best["400m"].value == pytest.approx(80.0, abs=1e-6)
    assert best["400m"].start_s == pytest.approx(840.0, abs=1e-6)
    # 5 km is the whole run, pause included: 5000 m in 300 + 240 + 300 + 260 + 300 s.
    assert best["5k"].value == pytest.approx(1400.0, abs=1e-6)


def test_a_stretch_can_start_and_end_inside_a_second() -> None:
    moved = blocks([(100, 3.0), (100, 7.0), (100, 3.0)])  # 300 m, 700 m, 300 m
    # 400 m inside the fast part: 400 / 7 s. Any start from 100 to 142.86 s is as fast: the earliest.
    assert fastest_stretch(moved, 400.0) == pytest.approx((400 / 7, 100.0), abs=1e-9)
    # 800 m: the 700 fast metres and 100 m at 3 m/s: 100 + 33.33 s, starting 33.33 s before the fast part.
    assert fastest_stretch(moved, 800.0) == pytest.approx((100 + 100 / 3, 100 - 100 / 3), abs=1e-9)
    assert fastest_stretch(moved, 1000.0) == pytest.approx((200.0, 0.0), abs=1e-9)  # 700 m and 300 m
    assert fastest_stretch(moved, 1300.0) == pytest.approx((300.0, 0.0), abs=1e-9)  # all of it
    assert fastest_stretch(moved, 1301.0) is None
    # A paused or unknown second adds no metres and still takes its time.
    holed = blocks([(10, 5.0), (5, None), (10, 5.0)])
    assert fastest_stretch(holed, 100.0) == pytest.approx((25.0, 0.0), abs=1e-9)
    assert fastest_stretch(holed, 50.0) == pytest.approx((10.0, 0.0), abs=1e-9)
    assert fastest_stretch(np.zeros(0), 10.0) is None
    assert fastest_stretch(np.zeros(50), 10.0) is None


def test_a_repeat_of_exactly_the_distance_is_not_missed_by_rounding() -> None:
    # 400 m in 77 s: 77 steps of 400/77 m add up to a hair under 400 in floating point
    steps = np.full(77, 400 / 77)
    assert float(np.cumsum(steps)[-1]) != 400.0  # the sum really is off: this is what the tolerance is for
    track = make_activity(sport="running", speed=steps)
    best = by_distance(efforts_of(track))
    assert set(best) == {"400m"}
    assert best["400m"].value == pytest.approx(77.0, abs=1e-6)
    assert fastest_stretch(steps, 400.0 + 1e-3) is None  # a real shortfall is one


def test_a_gps_jump_cannot_make_a_fast_kilometre() -> None:
    # 3 km at 5:00 /km, and in second 450 the position jumps 500 m ahead
    moved = np.full(900, PACE_5)
    moved[450] += 500.0
    run = from_moved(moved, sport="running")
    # Taken as written, the jump is half of a kilometre covered in 150 s: 500 m in a second, 500 m run.
    as_written = fastest_stretch(moved, 1000.0)
    assert as_written is not None
    assert as_written[0] == pytest.approx(1 + (500 - PACE_5) / PACE_5, abs=1e-6)  # 150 s
    found = efforts_of(run)
    best = by_distance(found)
    assert best["1k"].value == pytest.approx(300.0, abs=1e-6)  # the honest pace
    assert best["400m"].value == pytest.approx(120.0, abs=1e-6)
    # The jump's second is dropped: no metres, but its time counts. 899 seconds of running are left.
    assert found.distance_m == pytest.approx(899 * PACE_5, abs=1e-6)
    assert found.cut is None  # one second is a glitch, not a stretch


def test_a_car_drive_adds_no_distance_and_marks_the_activity() -> None:
    # 30 minutes at 5:00 /km (6 km), then the watch keeps running for 10 minutes in a car at 72 km/h
    parts = [(1800, PACE_5), (600, 20.0)]
    run = make_activity(sport="running", speed=blocks(parts))
    found = efforts_of(run)
    best = by_distance(found)
    assert found.cut == "implausible_speed"
    assert set(best) == {"400m", "1k", "1mile", "5k"}  # no 10 km: the 12 km of the drive are not run
    assert best["1k"].value == pytest.approx(300.0, abs=1e-6)
    assert best["5k"].value == pytest.approx(1500.0, abs=1e-6)
    assert found.distance_m == pytest.approx(6000.0, abs=1e-6)
    assert found.moving_s == 1800


def test_the_slow_part_of_a_drive_survives_the_cut_so_the_mark_is_what_protects_the_records() -> None:
    # the same run, then 5 minutes at 72 km/h, 2 minutes in town at 8 m/s (under the run limit), 5 more
    parts = [(1800, PACE_5), (300, 20.0), (120, 8.0), (300, 20.0)]
    found = efforts_of(make_activity(sport="running", speed=blocks(parts)))
    # Stage A measures what is left: 400 m in 50 s, in the car. It says so with the mark; stage B
    # (test_records_history.py) gives a marked activity no distance record.
    assert by_distance(found)["400m"].value == pytest.approx(50.0, abs=1e-6)
    assert found.cut == "implausible_speed"


def test_treadmill_efforts_are_measured_and_marked_indoor() -> None:
    belt = make_activity(sport="running", sub_sport="treadmill", speed=np.full(900, PACE_5), has_gps=False)
    found = efforts_of(belt)
    assert found.indoor
    assert by_distance(found)["1k"].value == pytest.approx(300.0, abs=1e-6)
    assert not [e for e in found.efforts if effort_kind(e.code) == "duration"]  # no treadmill pace curve


# ================================================================ pool swims


def test_a_pool_swim_recorded_second_by_second() -> None:
    # 10 x 100 m at 1.0 m/s with 20 s at the wall after each, the timer running
    moved = np.tile(np.concatenate([np.full(100, 1.0), np.zeros(20)]), 10)
    pool = from_moved(moved, sport="swimming", sub_sport="lap_swimming", has_gps=False)
    found = efforts_of(pool)
    best = by_distance(found)
    assert found.indoor
    assert set(best) == {"100m", "200m", "400m", "800m"}  # 1000 m swum: no 1500
    assert best["100m"].value == pytest.approx(100.0, abs=1e-6)
    assert best["200m"].value == pytest.approx(220.0, abs=1e-6)  # one rest inside
    assert best["400m"].value == pytest.approx(460.0, abs=1e-6)  # three rests
    assert best["800m"].value == pytest.approx(940.0, abs=1e-6)  # seven
    assert found.distance_m == pytest.approx(1000.0, abs=1e-6)


def test_pool_lengths_counted_in_one_jump_cannot_make_a_fast_hundred() -> None:
    # 8 lengths of 25 m, 30 s each, 10 s at the wall after each; the distance gains 25 m in the last second
    # of each length and stands still otherwise
    moved = np.tile(np.concatenate([np.zeros(29), [25.0], np.zeros(10)]), 8)
    pool = from_moved(moved, sport="swimming", sub_sport="lap_swimming", has_gps=False)
    assert prepare_activity(pool).jump_metres == 200.0  # the cleaning drops every length: too fast
    # As written, a window catches four jumps in the time of three lengths and their rests, plus a second.
    as_written = fastest_stretch(moved, 100.0)
    assert as_written is not None
    assert as_written[0] == pytest.approx(121.0, abs=1e-6)
    found = efforts_of(pool)
    best = by_distance(found)
    # Spread over the seconds since the distance last moved: the first length over its 30 s, each later one
    # over its 40 s (the rest before it and the length). 100 m: 30 + 3 x 40. What was swum: 4 x 30 + 3 x 10.
    assert best["100m"].value == pytest.approx(150.0, abs=1e-6)
    assert best["100m"].start_s == pytest.approx(0.0, abs=1e-6)
    assert best["200m"].value == pytest.approx(310.0, abs=1e-6)  # 30 + 7 x 40
    assert found.distance_m == pytest.approx(200.0, abs=1e-6)
    # In open water such a jump is a GPS fault: it adds nothing at all.
    lake = from_moved(moved, sport="swimming", sub_sport="open_water")
    assert efforts_of(lake).efforts == ()


def test_a_pool_jump_with_no_time_before_it_is_left_out() -> None:
    # 100 s of swimming at 1 m/s, then 50 m appear in the very next second
    moved = np.concatenate([np.full(100, 1.0), [50.0], np.full(100, 1.0)])
    pool = from_moved(moved, sport="swimming", sub_sport="lap_swimming", has_gps=False)
    found = efforts_of(pool)
    assert found.distance_m == pytest.approx(200.0, abs=1e-6)
    # the second of the jump still takes its time
    assert by_distance(found)["200m"].value == pytest.approx(201.0, abs=1e-6)


# ================================================================ best efforts by duration


def test_duration_efforts_are_the_points_of_the_curves() -> None:
    # 10 minutes at 200 W, 5 at 300 W, 10 at 200 W
    ride = make_activity(sport="cycling", power=blocks([(600, 200.0), (300, 300.0), (600, 200.0)]))
    prepared = prepare_activity(ride)
    curves = curves_of(prepared)
    found = efforts_of(ride, prepared=prepared, curves=curves)
    power = {e.code: e for e in found.efforts}
    assert set(power) == {duration_code(CHANNEL_POWER, d) for d in (5, 60, 180, 300, 600, 1200)}
    assert power["duration:power:300"].value == pytest.approx(300.0)
    assert power["duration:power:300"].start_s == 600.0
    assert power["duration:power:600"].value == pytest.approx(250.0)  # 5 min at 300 and 5 at 200
    assert power["duration:power:1200"].value == pytest.approx(225.0)  # 5 min at 300 and 15 at 200
    curve = curves.curve(CHANNEL_POWER)
    assert curve is not None
    for point in curve.points:  # never worked out a second way: the very numbers of the curve
        effort = power[duration_code(CHANNEL_POWER, point.duration_s)]
        assert (effort.value, effort.start_s) == (point.value, float(point.start_s))
    assert found.distance_m is None  # a ride with no distance: no distance efforts
    assert efforts_of(ride) == found  # made here when not handed in: the same result


def test_runs_take_grade_adjusted_speed_and_swims_their_speed_stream() -> None:
    run = efforts_of(make_activity(sport="running", speed=np.full(700, 3.0)))
    codes = [e.code for e in run.efforts if effort_kind(e.code) == "duration"]
    assert codes == [f"duration:grade_adjusted_speed:{d}" for d in (5, 60, 180, 300, 600)]
    five_minutes = "duration:grade_adjusted_speed:300"
    assert run.effort(five_minutes) == Effort(five_minutes, 3.0, 0.0)
    swim = efforts_of(make_activity(sport="swimming", sub_sport="lap_swimming", speed=np.full(400, 1.25),
                                    has_gps=False))
    assert [e.code for e in swim.efforts if effort_kind(e.code) == "duration"] == [
        f"duration:swim_speed:{d}" for d in (5, 60, 180, 300)]
    # a ride's heart rate and a run's power are not best efforts
    hr_ride = efforts_of(make_activity(sport="cycling", heart_rate=np.full(700, 150.0)))
    assert hr_ride.efforts == ()
    assert efforts_of(make_activity(sport="running", power=np.full(700, 250.0))).efforts == ()


# ================================================================ the activity's own totals


def test_climbing_follows_the_summarys_rule_on_the_training_seconds() -> None:
    rng = random.Random(5)  # noqa: S311 (made-up test data, not a secret)
    for _ in range(20):
        n = rng.randint(200, 2000)
        altitude = 500.0 + np.cumsum([rng.uniform(-0.6, 0.65) for _ in range(n)])
        active = np.ones(n, dtype=bool)
        a = rng.randrange(n - 60)
        active[a:a + rng.randint(1, 50)] = False  # a pause
        walk = make_activity(sport="hiking", speed=np.full(n, 1.3), altitude=altitude, active=active)
        ours = efforts_of(walk).climb_m
        theirs = summary_ascent(walk)
        assert ours is not None
        assert theirs is not None
        assert ours == pytest.approx(theirs, abs=1e-9)
    assert efforts_of(make_activity(sport="hiking", speed=np.full(300, 1.3))).climb_m is None  # no altitude


def test_the_height_a_lift_gained_is_not_climbed() -> None:
    # 20 min flat at 1000 m, 5 min on a chairlift (1.5 m of height a second, to 1450 m), a minute flat,
    # 10 min climbing 0.1 m a second (60 m, to 1510 m), 10 min flat
    speed = blocks([(1200, 1.2), (300, 2.5), (60, 1.2), (600, 1.2), (600, 1.2)])
    altitude = np.concatenate([np.full(1200, 1000.0), 1000.0 + 1.5 * np.arange(1, 301), np.full(60, 1450.0),
                               1450.0 + 0.1 * np.arange(1, 601), np.full(600, 1510.0)])
    hike = make_activity(sport="hiking", speed=speed, altitude=altitude)
    found = efforts_of(hike)
    assert found.cut == "implausible_climb"
    assert found.climb_m == pytest.approx(60.0, abs=1e-6)  # not 510
    assert summary_ascent(hike) == pytest.approx(510.0, abs=1e-6)  # the summary's own number
    assert 2760 - 320 <= found.moving_s <= 2760 - 300  # the lift and the 7 s the smoothing blurs each side
    # the walked metres only: 2460 s at 1.2 m/s, less the few blurred seconds
    assert found.distance_m is not None
    assert 2440 * 1.2 <= found.distance_m <= 2460 * 1.2


# ================================================================ stored results, settings, refusals


def test_a_result_is_strict_json_and_comes_back_the_same() -> None:
    parts = [(300, PACE_5), (60, None), (900, PACE_4)]
    altitude = 200.0 + 0.05 * np.arange(1260)
    run = make_activity(sport="running", speed=blocks(parts), active=active_of(parts), altitude=altitude)
    run = replace(run, utc_offset_min=-300, summary=replace(run.summary, distance_source="gps"))
    found = efforts_of(run)
    assert found.utc_offset_min == -300
    assert found.distance_source == "gps"
    text = json.dumps(found.to_dict(), allow_nan=False)
    assert stored(found) == found
    assert json.dumps(stored(found).to_dict(), allow_nan=False) == text
    # nothing of the file is in it: no hash, no path, no position
    assert set(found.to_dict()) == {
        "start", "utc_offset_min", "family", "indoor", "cut", "gpx_altitude", "distance_source",
        "distance_m", "moving_s", "climb_m", "efforts", "engine_version", "settings_version"}
    # NaN and infinity never reach the dict: they become null, and such an effort is not read back
    odd = stored(found)  # a copy: new objects all the way down
    object.__setattr__(odd, "distance_m", math.nan)
    object.__setattr__(odd, "climb_m", math.inf)
    object.__setattr__(odd.efforts[0], "value", math.nan)
    data = json.loads(json.dumps(odd.to_dict(), allow_nan=False))
    assert data["distance_m"] is None
    assert data["climb_m"] is None
    assert data["efforts"][0]["value"] is None
    back = ActivityEfforts.from_dict(data)
    assert back.distance_m is None
    assert len(back.efforts) == len(found.efforts) - 1


def test_the_settings_decide_the_distances_and_show_in_the_version() -> None:
    assert [name for name, _ in DEFAULT_DISTANCES["run"]] == [
        "400m", "1k", "1mile", "5k", "10k", "half_marathon", "marathon"]
    assert dict(DEFAULT_DISTANCES["run"])["half_marathon"] == 21_097.5
    assert dict(DEFAULT_DISTANCES["run"])["marathon"] == 42_195.0
    assert [metres for _, metres in DEFAULT_DISTANCES["ride"]] == [10e3, 20e3, 40e3, 50e3, 100e3]
    assert [metres for _, metres in DEFAULT_DISTANCES["swim"]] == [100.0, 200.0, 400.0, 800.0, 1500.0]
    assert [metres for _, metres in DEFAULT_DISTANCES["walk_hike"]] == [1e3, 5e3, 10e3]
    default = EffortSettings()
    assert default.version().startswith(f"{ENGINE_VERSION}+")
    assert len(default.version()) <= 32
    assert EffortSettings.from_dict(json.loads(json.dumps(default.to_dict(), allow_nan=False))) == default
    mine = EffortSettings(distances={"run": (("3k", 3000.0), ("1k", 1000.0))})
    assert mine.version() != default.version()
    assert EffortSettings(duration_channels={"ride": "power"}).version() != default.version()
    run = make_activity(sport="running", speed=np.full(1200, PACE_5))
    found = efforts_of(run, mine)
    assert [e.code for e in found.efforts if effort_kind(e.code) == "distance"] == [
        distance_code("1k"), distance_code("3k")]  # shortest first
    assert found.settings_version == mine.version()
    assert by_distance(found)["3k"].value == pytest.approx(900.0, abs=1e-6)


def test_what_is_not_an_activity_or_a_result_is_refused_without_a_value_in_the_message() -> None:
    run = make_activity(sport="running", speed=np.full(600, PACE_5))
    ride = make_activity(sport="cycling", power=np.full(600, 200.0))
    refused(lambda: efforts_of("activity"))  # type: ignore[arg-type]
    refused(lambda: efforts_of(run, {"distances": {}}))  # type: ignore[arg-type]
    refused(lambda: efforts_of(run, prepared=prepare_activity(ride)))  # another activity's streams
    refused(lambda: efforts_of(run, curves=curves_of(prepare_activity(ride))))
    refused(lambda: fastest_stretch(np.full(10, 1.0), 0.0))
    refused(lambda: fastest_stretch(np.full(10, 1.0), math.nan))
    refused(lambda: fastest_stretch([1.0, 2.0], 1.0))  # type: ignore[arg-type]
    refused(lambda: EffortSettings(distances={"jogging": (("1k", 1000.0),)}))
    refused(lambda: EffortSettings(distances={"run": (("1k", -1000.0),)}))
    refused(lambda: EffortSettings(distances={"run": (("1 K", 1000.0),)}))
    refused(lambda: EffortSettings(distances={"run": (("1k", 1000.0), ("1k", 1001.0))}))
    refused(lambda: EffortSettings(duration_channels={"ride": "heart_rate"}))
    refused(lambda: EffortSettings.from_dict({"distances": {"run": [["1k"]]}}))
    refused(lambda: Effort("distance:1k", -5.0, 0.0))
    refused(lambda: Effort("distance:1k", math.nan, 0.0))
    refused(lambda: Effort("fastest:1k", 300.0, 0.0))
    refused(lambda: Effort("duration:heart_rate:300", 150.0, 0.0))
    refused(lambda: distance_code("5 km"))
    refused(lambda: duration_code("power", 0))
    good = efforts_of(run)
    refused(lambda: replace(good, family="jogging"))
    refused(lambda: replace(good, moving_s=-1))
    refused(lambda: replace(good, distance_m=math.nan))
    refused(lambda: replace(good, cut="tired"))
    refused(lambda: replace(good, start=good.start.replace(tzinfo=None)))
    refused(lambda: replace(good, efforts=(good.efforts[0], good.efforts[0])))  # the same effort twice
    for bad in ({}, {**good.to_dict(), "moving_s": 61.5}, {**good.to_dict(), "start": "5 January"},
                {**good.to_dict(), "efforts": [{"code": "distance:1k"}]},
                {**good.to_dict(), "family": 7}, "text"):
        refused(lambda bad=bad: ActivityEfforts.from_dict(bad))  # type: ignore[misc]
    # A made-up value planted where it is wrong never shows in the error.
    marker = 31337.25
    error = refused(lambda: ActivityEfforts.from_dict({**good.to_dict(), "distance_m": str(marker)}))
    assert "31337" not in str(error)
    assert "31337" not in json.dumps(error.report())
    assert error.code is ErrorCode.INVALID_INPUT


# ================================================================ speed


def test_a_six_hour_ride_is_quick() -> None:
    n = 6 * 3600
    rng = np.random.default_rng(3)
    speed = np.clip(8.3 + rng.normal(0.0, 1.5, n), 0.0, 20.0)  # about 30 km/h: 179 km
    power = np.clip(190.0 + rng.normal(0.0, 60.0, n), 0.0, 900.0)
    altitude = 300.0 + np.cumsum(rng.normal(0.0, 0.3, n))
    ride = make_activity(sport="cycling", speed=speed, power=power, altitude=altitude,
                         heart_rate=np.full(n, 140.0))
    prepared = prepare_activity(ride)
    curves = curves_of(prepared)
    best = math.inf
    for _ in range(5):
        started = time.perf_counter()
        found = efforts_of(ride, prepared=prepared, curves=curves)
        best = min(best, time.perf_counter() - started)
    assert set(by_distance(found)) == {"10k", "20k", "40k", "50k", "100k"}
    assert best < 0.5  # measured: see the README, "Speed"
