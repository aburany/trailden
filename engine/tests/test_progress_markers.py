"""The progress markers of one workout, against numbers worked out by hand."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import numpy as np
import pytest
from progress_helpers import marked, on, steady_run

from trailden_engine.errors import EngineError, Stage
from trailden_engine.model import Activity, PoolLength, PoolSwim
from trailden_engine.pipeline import read_activity
from trailden_engine.progress.markers import (
    ActivityMarkers,
    as_e_bike,
    by_hand,
    markers_of,
    sensor_key,
    walking_cost,
)
from trailden_engine.progress.settings import (
    HIKE_CLIMB_HR,
    RIDE_CLIMB_HR,
    RIDE_POWER_HR,
    RUN_HR,
    SWIM_PACE,
    MarkerSettings,
)
from trailden_engine.readers.fit import decode_fit, hr_sensor, pool_lengths, power_meter, read_fit_messages
from trailden_engine.testing.arrays import make_activity
from trailden_engine.testing.synth import Leg, Scenario, to_fit

WAVE = 4.0 * np.sin(np.arange(2400) / 30.0)


def test_a_steady_run_is_speed_over_the_beats_above_sixty() -> None:
    made = markers_of(steady_run())
    marker = made.marker(RUN_HR)
    assert marker is not None
    assert made.reasons == {}
    # 3.0 m/s at 150 beats: ln(3) - ln(150 - 60).
    assert marker.value == pytest.approx(math.log(3.0) - math.log(90.0), abs=1e-6)
    assert marker.output == pytest.approx(3.0)
    assert marker.heart_rate == pytest.approx(150.0)
    # 2400 s, 600 of them warm-up, 30 kept for the late heart: nine stretches of 180 s fit in 1770.
    assert marker.minutes == 27.0
    assert marker.noise == pytest.approx(math.sqrt(1 + 4 / 9))
    assert marker.conditions["effort"] == pytest.approx(0.5 * (math.log(3 / 2.9) + math.log(90 / 85)))
    assert marker.conditions["hills"] == pytest.approx(0.0, abs=1e-9)


def test_five_percent_faster_at_the_same_heart_rate_is_five_percent_more() -> None:
    one, two = (markers_of(steady_run(speed=v)).marker(RUN_HR) for v in (3.0, 3.15))
    assert one
    assert two
    assert math.exp(two.value - one.value) == pytest.approx(1.05)


def test_the_warm_up_does_not_count() -> None:
    hr = np.concatenate((np.full(600, 110.0), np.full(1800, 150.0)))
    speed = np.concatenate((np.full(540, 2.0), np.full(1860, 3.0)))
    marker = markers_of(steady_run(heart_rate=hr, speed=speed)).marker(RUN_HR)
    assert marker
    assert marker.heart_rate == pytest.approx(150.0)
    assert marker.output == pytest.approx(3.0, abs=1e-6)


def test_heart_rate_is_read_half_a_minute_after_the_legs() -> None:
    """A slow rise of the speed that the heart follows 30 s later: every stretch keeps one ratio."""
    t = np.arange(3000, dtype=float)
    speed = 2.6 + 0.0002 * t
    hr = 60.0 + 30.0 * (2.6 + 0.0002 * (t - 30.0))
    marker = markers_of(steady_run(3000, speed=speed, heart_rate=hr)).marker(RUN_HR)
    assert marker
    assert marker.value == pytest.approx(-math.log(30.0), abs=1e-5)


def test_the_heart_is_given_time_after_a_stop() -> None:
    """A stop of a minute, after which the heart needs nearly three: with them, the beats would be low."""
    speed, hr = np.full(3000, 3.0), np.full(3000, 150.0)
    speed[1500:1560] = 0.0
    hr[1500:1725] = 115.0
    marker = markers_of(steady_run(3000, speed=speed, heart_rate=hr)).marker(RUN_HR)
    assert marker
    assert marker.heart_rate == pytest.approx(150.0, abs=0.5)


@pytest.mark.parametrize(("change", "why"), [
    ({"heart_rate": None}, "no_heart_rate"),
    ({"sub_sport": "treadmill"}, "indoor"),
    ({"seconds": 900}, "no_steady_stretch"),
    ({"speed": None, "altitude": None}, "no_output"),
    ({"cadence": 75.0 + WAVE, "heart_rate": 150.0 + 2 * WAVE}, "cadence_lock"),  # the beats are the steps
    ({"speed": np.where(np.arange(2400) // 60 % 2, 2.4, 3.6)}, "no_steady_stretch"),  # minutes on, off
])
def test_a_run_without_a_marker_says_why(change: dict[str, Any], why: str) -> None:
    made = markers_of(steady_run(**change))
    assert made.markers == ()
    assert made.reasons == {RUN_HR: why}


def test_a_ride_with_power_is_power_over_the_beats_above_seventy_eight() -> None:
    n = 3600
    ride = make_activity(sport="cycling", power=np.full(n, 180.0), heart_rate=np.full(n, 138.0),
                         speed=np.full(n, 8.0), altitude=np.full(n, 100.0))
    made = markers_of(ride)
    marker = made.marker(RIDE_POWER_HR)
    assert marker
    assert marker.value == pytest.approx(math.log(180.0 / 60.0))
    assert marker.conditions["indoor"] == 0.0
    assert made.reasons == {RIDE_CLIMB_HR: "has_power"}
    # 3000 s after the warm-up, less 30: nine stretches of 300 s.
    assert marker.minutes == 45.0


def test_a_ride_indoors_with_power_counts_and_says_so() -> None:
    n = 3600
    ride = make_activity(sport="cycling", sub_sport="indoor_cycling", power=np.full(n, 180.0),
                         heart_rate=np.full(n, 138.0), has_gps=False)
    marker = markers_of(ride).marker(RIDE_POWER_HR)
    assert marker
    assert marker.conditions["indoor"] == 1.0


def test_a_ride_keeps_the_word_of_its_power_meter_and_says_when_the_file_names_none() -> None:
    n = 3600
    ride = make_activity(sport="cycling", power=np.full(n, 180.0), heart_rate=np.full(n, 138.0))
    assert markers_of(ride).meter == "?"
    assert markers_of(replace(ride, power_meter="e" * 16)).meter == "e" * 16
    assert markers_of(ride, meter="f" * 16).meter == "f" * 16  # the caller's own, from its database
    assert markers_of(replace(ride, power_meter="e" * 16), meter=None).meter == "e" * 16
    assert markers_of(_climb("cycling", 4.0, 0.06)).meter == ""  # no power at all
    assert markers_of(replace(steady_run(), power_meter="e" * 16)).meter == ""


def _climb(sport: str, speed: float, grade: float, seconds: int = 3600, sub_sport: str = "generic",
           start_m: float = 200.0) -> Activity:
    along = speed * np.arange(seconds)
    return make_activity(sport=sport, sub_sport=sub_sport, speed=np.full(seconds, speed),
                         heart_rate=np.full(seconds, 140.0), altitude=start_m + grade * along)


def test_a_ride_without_power_counts_only_uphill() -> None:
    up = markers_of(_climb("cycling", 4.0, 0.06))
    marker = up.marker(RIDE_CLIMB_HR)
    # Weight up the hill, tyres, and a little air: 9.81 x 0.066 x 4 + 0.225 x 64 / 87 W per kg.
    watts = 9.81 * 0.066 * 4.0 + 0.5 * 0.45 * 4.0**3 / 87.0
    assert marker
    assert marker.output == pytest.approx(watts, rel=1e-3)
    assert marker.value == pytest.approx(math.log(watts) - math.log(62.0), abs=1e-3)
    assert marker.conditions["hills"] == pytest.approx(0.06, abs=1e-4)
    assert up.reasons == {RIDE_POWER_HR: "no_output"}
    level = markers_of(_climb("cycling", 8.0, 0.0))
    assert level.markers == ()
    assert level.reasons == {RIDE_POWER_HR: "no_output", RIDE_CLIMB_HR: "no_steady_stretch"}


@pytest.mark.parametrize(("sport", "sub_sport"), [("cycling", "e_bike_fitness"), ("e_biking", "generic"),
                                                  ("cycling", "e_bike_mountain"),
                                                  ("ebikeride", None), ("emountainbikeride", None)])
def test_a_ride_by_e_bike_is_not_read_and_says_so(sport: str, sub_sport: str | None) -> None:
    ride = replace(_climb("cycling", 4.0, 0.06), sport=sport, sub_sport=sub_sport)
    made = markers_of(ride)
    assert made.markers == ()
    assert made.reasons == {RIDE_POWER_HR: "e_bike", RIDE_CLIMB_HR: "e_bike"}


def test_nothing_is_read_above_two_thousand_metres() -> None:
    """The same climb, from 2,100 m on: thin air, not a worse athlete. From 1,700 m: only its lower part."""
    assert markers_of(_climb("hiking", 1.0, 0.15, start_m=2100.0)).reasons == {HIKE_CLIMB_HR: "too_high"}
    low = markers_of(_climb("hiking", 1.0, 0.15, start_m=1000.0)).marker(HIKE_CLIMB_HR)
    part = markers_of(_climb("hiking", 1.0, 0.15, start_m=1700.0)).marker(HIKE_CLIMB_HR)
    assert low
    assert part
    assert part.value == pytest.approx(low.value)
    assert part.minutes < low.minutes  # 300 m of climbing at 0.15 m/s are 33 minutes


def test_a_hike_counts_only_uphill_and_by_what_walking_costs() -> None:
    marker = markers_of(_climb("hiking", 1.0, 0.15)).marker(HIKE_CLIMB_HR)
    cost = float(walking_cost(np.asarray([0.15]))[0])
    # Minetti: 280.5 i^5 - 58.7 i^4 - 76.8 i^3 + 51.9 i^2 + 19.6 i + 2.5 at i = 0.15.
    assert cost == pytest.approx(6.3403, abs=1e-3)
    assert marker
    assert marker.output == pytest.approx(cost, rel=1e-3)
    assert markers_of(_climb("hiking", 1.2, 0.0)).reasons == {HIKE_CLIMB_HR: "no_steady_stretch"}


def test_a_hike_without_altitude_says_so() -> None:
    walk = make_activity(sport="hiking", speed=np.full(3600, 1.2), heart_rate=np.full(3600, 110.0))
    assert markers_of(walk).reasons == {HIKE_CLIMB_HR: "no_altitude"}


def _pool_swim(times: list[float], every: int, rest: float = 20.0, *, pool_m: float = 25.0,
               strokes: list[str | None] | None = None) -> Activity:
    """Front crawl, when ``strokes`` says nothing else."""
    lengths, at = [], 0.0
    for i, seconds in enumerate(times):
        lengths.append(PoolLength(True, at, seconds, seconds, strokes[i] if strokes else "freestyle"))
        at += seconds
        if (i + 1) % every == 0:
            lengths.append(PoolLength(False, at, rest, rest))
            at += rest
    swim = make_activity(sport="swimming", sub_sport="lap_swimming", seconds=int(at), has_gps=False)
    pool = PoolSwim(pool_m=pool_m, unit="metric", lengths=tuple(lengths))
    return replace(swim, streams=replace(swim.streams, pool=pool))


def test_a_pool_swim_is_the_pace_of_its_middle_length() -> None:
    made = markers_of(_pool_swim([40.0] * 4 + [25.0] * 28, 4))
    marker = made.marker(SWIM_PACE)
    assert marker
    assert marker.output == pytest.approx(1.0)
    assert marker.heart_rate is None
    assert marker.group == "25.00|freestyle"
    # Repeats of 100 m, 140 of 1000 s at the wall (nothing after the last length), 800 m.
    assert marker.conditions == {
        "repeat": pytest.approx(0.0), "rest": pytest.approx(0.14 - 0.2),
        "long": pytest.approx(math.log(800 / 1500))}
    assert marker.noise == pytest.approx(math.sqrt(1 + 8 / 28))
    assert markers_of(_pool_swim([25.0] * 11, 4)).reasons == {SWIM_PACE: "no_steady_stretch"}


def test_a_turn_the_watch_missed_or_counted_twice_is_not_a_slower_or_faster_swim() -> None:
    clean = markers_of(_pool_swim([25.0] * 40, 4)).marker(SWIM_PACE)
    # Three turns missed (50 s for "25 m"), two counted twice (12.5 s each half), one kickboard length.
    times = [25.0] * 20 + [50.0] * 3 + [12.5] * 4 + [45.0] + [25.0] * 12
    hurt = markers_of(_pool_swim(times, 4)).marker(SWIM_PACE)
    assert clean
    assert hurt
    assert hurt.value == pytest.approx(clean.value)
    assert hurt.noise > clean.noise  # fewer lengths to go by


def test_a_swim_whose_watch_lost_count_has_no_marker() -> None:
    lost = markers_of(_pool_swim([25.0] * 24 + [50.0] * 10, 4))
    assert lost.reasons == {SWIM_PACE: "miscounted"}
    # Every turn counted twice: 25 m in 8 s. Nobody swims that.
    assert markers_of(_pool_swim([8.0] * 40, 4)).reasons == {SWIM_PACE: "miscounted"}


def test_longer_rests_are_kept_as_a_condition() -> None:
    short, long_ = (markers_of(_pool_swim([25.0] * 40, 4, rest)).marker(SWIM_PACE) for rest in (10.0, 60.0))
    assert short
    assert long_
    assert short.value == long_.value
    assert short.conditions["rest"] == pytest.approx(90 / 1090 - 0.2)  # nine rests between 1000 s of lengths
    assert long_.conditions["rest"] == pytest.approx(540 / 1540 - 0.2)


def test_only_front_crawl_is_read_from_a_mixed_swim() -> None:
    """Crawl at 25 s, breaststroke at 34 s, drills at 45 s: the middle of all lengths would be neither."""
    strokes: list[str | None] = ["freestyle"] * 16 + ["breaststroke"] * 14 + ["drill"] * 10
    times = [25.0] * 16 + [34.0] * 14 + [45.0] * 10
    marker = markers_of(_pool_swim(times, 4, strokes=strokes)).marker(SWIM_PACE)
    assert marker
    assert marker.output == pytest.approx(1.0)
    assert marker.group == "25.00|freestyle"


def test_a_swim_in_another_stroke_is_followed_in_that_stroke() -> None:
    marker = markers_of(_pool_swim([34.0] * 40, 4, strokes=["breaststroke"] * 40)).marker(SWIM_PACE)
    assert marker
    assert marker.group == "25.00|breaststroke"
    assert marker.output == pytest.approx(25 / 34)


def test_drills_and_a_medley_have_no_marker() -> None:
    drills = markers_of(_pool_swim([45.0] * 40, 4, strokes=["drill"] * 40))
    assert drills.reasons == {SWIM_PACE: "mixed_strokes"}
    each = ["freestyle", "breaststroke", "backstroke", "butterfly", "mixed", "drill"]
    medley: list[str | None] = [each[i % 6] for i in range(40)]
    assert markers_of(_pool_swim([30.0] * 40, 4, strokes=medley)).reasons == {SWIM_PACE: "mixed_strokes"}


def test_a_file_without_strokes_gives_the_pace_of_all_lengths_in_a_group_of_its_own() -> None:
    marker = markers_of(_pool_swim([25.0] * 40, 4, strokes=[None] * 40)).marker(SWIM_PACE)
    assert marker
    assert marker.group == "25.00|?"
    yards = markers_of(_pool_swim([25.0] * 40, 4, pool_m=22.86)).marker(SWIM_PACE)
    assert yards
    assert yards.group == "22.86|freestyle"


def test_a_workout_without_a_file_is_kept_as_training() -> None:
    made = by_hand(on(0), 60, "swim")
    assert (made.family, made.markers, made.reasons) == ("swim", (), {SWIM_PACE: "by_hand"})
    assert made.settings_version == markers_of(steady_run()).settings_version
    assert ActivityMarkers.from_dict(made.to_dict()) == made


def test_strength_and_the_like_have_no_marker_and_no_reason() -> None:
    made = markers_of(make_activity(sport="training", sub_sport="strength_training",
                                    heart_rate=np.full(3000, 110.0)))
    assert made.markers == ()
    assert made.reasons == {}


def test_what_measured_the_heart_rate_comes_from_the_file() -> None:
    wrist = {"local_device_type": "whr"}
    strap = {"antplus_device_type": "heart_rate"}
    other = {"antplus_device_type": "bike_power"}
    assert hr_sensor([other, wrist]) == "wrist"
    assert hr_sensor([wrist, strap]) == "strap"
    assert hr_sensor([{"ble_device_type": "heart_rate"}]) == "strap"
    assert hr_sensor([other]) is None
    assert hr_sensor([]) is None


def test_the_power_meter_is_a_word_that_stays_the_same_and_shows_nothing() -> None:
    pedals = {"device_index": 2, "antplus_device_type": "bike_power", "manufacturer": "acme", "product": 7,
              "serial_number": 7654321}
    strap = {"device_index": 1, "antplus_device_type": "heart_rate", "serial_number": 1}
    word = power_meter([strap, pedals])
    assert word is not None
    assert len(word) == 16
    assert "7654321" not in word
    assert word == power_meter([pedals])  # the strap has no part in it
    # The battery message at the end names less: still the same meter.
    assert word == power_meter([pedals, {"device_index": 2, "antplus_device_type": "bike_power"}])
    assert word != power_meter([{**pedals, "serial_number": 7654322}])
    assert power_meter([strap]) is None
    assert power_meter([{"device_index": 2, "antplus_device_type": "bike_power"}]) is None  # without a number
    assert power_meter([]) is None


def test_the_stroke_of_a_length_comes_from_the_file() -> None:
    read = pool_lengths([
        {"length_type": "active", "swim_stroke": "breaststroke"}, {"length_type": "active"},
        {"length_type": "active", "swim_stroke": "doggy paddle"}, {"length_type": "active", "swim_stroke": 7},
        {"length_type": "idle", "swim_stroke": "freestyle"}])
    assert [length.stroke for length in read] == ["breaststroke", None, None, None, None]


def test_the_sensor_reaches_the_activity_of_a_real_read() -> None:
    """Through the reader and the pipeline: a made-up FIT file, its messages given a strap."""
    data = to_fit(Scenario((Leg(120, 3.0, heart_rate=150),)))
    messages = decode_fit(data)
    messages["device_info_mesgs"] = [{"antplus_device_type": "heart_rate"}]
    assert read_fit_messages(messages).hr_sensor == "strap"
    messages["device_info_mesgs"] = [{"antplus_device_type": "bike_power", "serial_number": 5}]
    assert read_fit_messages(messages).power_meter == power_meter([{"antplus_device_type": "bike_power",
                                                                    "serial_number": 5}])
    assert read_activity(data).hr_sensor is None
    assert "strap" not in repr(replace(read_activity(data), hr_sensor="strap"))


def test_the_sensor_word_is_the_same_for_a_pair_and_shows_what_the_file_does_not_tell() -> None:
    run = steady_run()
    named = replace(run.identity, manufacturer="acme", product=7, serial_number=1234567)
    strap = replace(run, identity=named, hr_sensor="strap")
    wrist = replace(run, identity=named, hr_sensor="wrist")
    assert sensor_key(strap) == sensor_key(replace(strap)) != sensor_key(wrist)
    assert not sensor_key(strap).endswith("?")
    assert sensor_key(replace(strap, hr_sensor=None)).endswith("?")
    assert sensor_key(run).endswith("?")
    assert "1234567" not in sensor_key(strap)
    assert "strap" not in sensor_key(strap)


def test_markers_and_settings_come_back_from_what_is_stored() -> None:
    made = markers_of(steady_run())
    told = json.loads(json.dumps(made.to_dict(), allow_nan=False))
    assert ActivityMarkers.from_dict(told) == made
    settings = MarkerSettings()
    again = MarkerSettings.from_dict(json.loads(json.dumps(settings.to_dict())))
    assert again == settings
    assert again.version() == settings.version() == made.settings_version
    assert len(settings.version()) <= 32
    assert replace(settings, few_tiles=5.0).version() != settings.version()


@pytest.mark.parametrize("hurt", [
    lambda d: d.pop("family"), lambda d: d.update(start="yesterday"), lambda d: d.update(family="flying"),
    lambda d: d["markers"][0].update(value=float("nan")), lambda d: d["markers"][0].update(kind="best"),
    lambda d: d["markers"].append(d["markers"][0]), lambda d: d.update(reasons={"run_hr": "because"}),
    lambda d: d["markers"][0]["conditions"].update(moon=1.0), lambda d: d.pop("meter"),
    lambda d: d["markers"][0].update(group="x" * 40), lambda d: d["markers"][0].pop("group"),
])
def test_damaged_markers_are_refused_with_a_code(hurt: Callable[[Any], Any]) -> None:
    told = markers_of(steady_run()).to_dict()
    hurt(told)
    with pytest.raises(EngineError) as caught:
        ActivityMarkers.from_dict(told)
    assert caught.value.stage is Stage.PROGRESS


def test_a_marker_takes_well_under_a_tenth_of_a_second() -> None:
    long_run = steady_run(4 * 3600)
    markers_of(long_run)
    best = min(_timed(lambda: markers_of(long_run)) for _ in range(3))
    assert best < 0.1


def _timed(what: Callable[[], object]) -> float:
    begun = time.perf_counter()
    what()
    return time.perf_counter() - begun


def test_a_ride_a_list_calls_an_e_bike_ride_is_training_without_a_marker() -> None:
    ride = marked(3, 1.04, kind=RIDE_POWER_HR)
    made = as_e_bike(ride)
    assert (made.markers, made.reasons) == ((), {RIDE_POWER_HR: "e_bike", RIDE_CLIMB_HR: "e_bike"})
    assert (made.start, made.family, made.settings_version) == (ride.start, "ride", ride.settings_version)
    swim = marked(3, 0.1, kind=SWIM_PACE)
    assert as_e_bike(swim) is swim
