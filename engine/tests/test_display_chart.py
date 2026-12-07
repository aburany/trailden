"""The streams thinned for a chart (``trailden_engine.display.chart``).

Every activity is made up, built from arrays. Expected numbers are worked out by hand from the values and
the bucket edges, never by calling the code under test.
"""

from __future__ import annotations

import json
import math
import time

import numpy as np
import pytest
from display_helpers import refused

from trailden_engine.display import (
    CHANNEL_ALTITUDE,
    CHANNEL_CADENCE,
    CHANNEL_GAS,
    CHANNEL_HEART_RATE,
    CHANNEL_POWER,
    CHANNEL_SPEED,
    CHART_CHANNELS,
    ActivityChart,
    ChartSettings,
    bucket_width,
    chart_of,
    thin,
)
from trailden_engine.errors import Stage
from trailden_engine.load import prepare_activity
from trailden_engine.records import efforts_of
from trailden_engine.testing.arrays import active_of, blocks, make_activity
from trailden_engine.version import ENGINE_VERSION

NAN = math.nan


def listed(values: np.ndarray) -> list[float | None]:
    """An array as a list, NaN as None, so that two can be compared with ``==``."""
    return [None if math.isnan(v) else v for v in values.tolist()]


def stored(chart: ActivityChart) -> ActivityChart:
    return ActivityChart.from_dict(json.loads(json.dumps(chart.to_dict(), allow_nan=False)))


# ---------------------------------------------------------------- the thinning itself


def test_exact_means_lows_and_highs() -> None:
    mean, low, high = thin(np.arange(1.0, 11.0), 3)  # 1..10 in buckets of three: the last holds only 10
    assert listed(mean) == [2.0, 5.0, 8.0, 10.0]
    assert listed(low) == [1.0, 4.0, 7.0, 10.0]
    assert listed(high) == [3.0, 6.0, 9.0, 10.0]
    mean, low, high = thin(np.array([4.0, 0.0, -2.0, 10.0]), 4)
    assert (listed(mean), listed(low), listed(high)) == ([3.0], [-2.0], [10.0])


def test_missing_values_are_skipped_and_an_empty_bucket_is_missing() -> None:
    values = np.array([1.0, NAN, 3.0, NAN, NAN, NAN, 7.0, math.inf, -math.inf])
    mean, low, high = thin(values, 3)
    assert listed(mean) == [2.0, None, 7.0]  # (1 + 3) / 2, nothing, and 7 alone: infinity is no value
    assert listed(low) == [1.0, None, 7.0]
    assert listed(high) == [3.0, None, 7.0]


def test_a_width_of_one_is_the_stream_itself() -> None:
    values = np.array([5.0, NAN, 6.5])
    for part in thin(values, 1):
        assert listed(part) == [5.0, None, 6.5]
    for part in thin(values, 10):  # wider than the stream: one bucket
        assert part.shape == (1,)
    assert listed(thin(values, 10)[0]) == [5.75]
    assert [part.shape for part in thin(np.zeros(0), 4)] == [(0,), (0,), (0,)]


@pytest.mark.parametrize(("seconds", "most", "width"), [
    (3600, 1000, 4),  # 900 buckets
    (1000, 1000, 1),
    (1001, 1000, 2),  # one second too many for a width of 1
    (36_000, 1000, 36),
    (5, 1000, 1),  # more room than seconds
    (0, 1000, 1),
    (600, 1, 600),  # one point: the whole activity
    (10, 3, 4),
])
def test_the_bucket_width(seconds: int, most: int, width: int) -> None:
    assert bucket_width(seconds, most) == width
    assert -(-seconds // width) <= most


# ---------------------------------------------------------------- a whole activity


def ten_second_ride() -> tuple[np.ndarray, np.ndarray]:
    """Ten seconds of a ride: power 100, 200 ... 1000 W and heart rate 100, 101 ... 109."""
    return np.arange(100.0, 1001.0, 100.0), np.arange(100.0, 110.0)


def test_the_bucket_edges_and_both_axes() -> None:
    power, heart_rate = ten_second_ride()
    activity = make_activity(sport="cycling", power=power, heart_rate=heart_rate, speed=np.full(10, 2.0))
    chart = chart_of(activity, ChartSettings(max_points=3))
    # Ten seconds in at most three buckets: a width of 4, so seconds 0-3, 4-7 and 8-9.
    assert (chart.bucket_s, len(chart), chart.seconds, chart.first_s, chart.last_s) == (4, 3, 10, 0, 10)
    assert listed(chart.channels[CHANNEL_POWER].mean) == [250.0, 650.0, 950.0]
    assert listed(chart.channels[CHANNEL_POWER].low) == [100.0, 500.0, 900.0]
    assert listed(chart.channels[CHANNEL_POWER].high) == [400.0, 800.0, 1000.0]
    assert listed(chart.channels[CHANNEL_HEART_RATE].mean) == [101.5, 105.5, 108.5]
    assert listed(chart.channels[CHANNEL_SPEED].mean) == [2.0, 2.0, 2.0]
    # The middle of each bucket: the mean of its seconds.
    assert listed(chart.elapsed_s) == [1.5, 5.5, 8.5]
    # At 2 m/s second i starts 2 i metres in: the mean over the bucket's seconds.
    assert chart.distance_m is not None
    assert listed(chart.distance_m) == [3.0, 11.0, 17.0]
    assert chart.distance_total_m == 20.0
    assert list(chart.channels) == [CHANNEL_SPEED, CHANNEL_HEART_RATE, CHANNEL_POWER]
    assert chart.family == "ride"
    assert chart.engine_version == ENGINE_VERSION
    assert chart.settings_version == ChartSettings(max_points=3).version()


def test_more_room_than_seconds_gives_the_stream_itself() -> None:
    power, heart_rate = ten_second_ride()
    activity = make_activity(sport="cycling", power=power, heart_rate=heart_rate, speed=np.full(10, 2.0))
    chart = chart_of(activity)  # 1000 points allowed
    assert (chart.bucket_s, len(chart)) == (1, 10)
    assert listed(chart.channels[CHANNEL_POWER].mean) == power.tolist()
    assert listed(chart.channels[CHANNEL_POWER].low) == power.tolist()
    assert listed(chart.channels[CHANNEL_POWER].high) == power.tolist()
    assert listed(chart.elapsed_s) == [float(i) for i in range(10)]
    assert chart.distance_m is not None
    assert listed(chart.distance_m) == [2.0 * i for i in range(10)]


def test_one_point_is_the_whole_activity() -> None:
    power, heart_rate = ten_second_ride()
    chart = chart_of(make_activity(sport="cycling", power=power, heart_rate=heart_rate),
                     ChartSettings(max_points=1))
    assert (chart.bucket_s, len(chart)) == (10, 1)
    assert listed(chart.channels[CHANNEL_POWER].mean) == [550.0]
    assert listed(chart.elapsed_s) == [4.5]
    assert chart.distance_m is None  # no speed and no distance: no distance axis
    assert chart.distance_total_m is None


def test_a_pause_is_missing_and_the_distance_stands_still() -> None:
    # 4 s at 3 m/s, 4 s paused, 4 s at 3 m/s, in buckets of 2 s.
    parts = [(4, 3.0), (4, None), (4, 3.0)]
    activity = make_activity(sport="running", speed=blocks(parts), active=active_of(parts),
                             heart_rate=blocks([(4, 150.0), (4, None), (4, 160.0)]))
    chart = chart_of(activity, ChartSettings(max_points=6))
    assert chart.bucket_s == 2
    assert listed(chart.channels[CHANNEL_SPEED].mean) == [3.0, 3.0, None, None, 3.0, 3.0]
    assert listed(chart.channels[CHANNEL_HEART_RATE].mean) == [150.0, 150.0, None, None, 160.0, 160.0]
    assert listed(chart.channels[CHANNEL_HEART_RATE].low) == [150.0, 150.0, None, None, 160.0, 160.0]
    assert listed(chart.elapsed_s) == [0.5, 2.5, 4.5, 6.5, 8.5, 10.5]  # the wall clock runs on
    # Metres covered at seconds 0..11: 0 3 6 9 12 12 12 12 12 15 18 21.
    assert chart.distance_m is not None
    assert listed(chart.distance_m) == [1.5, 7.5, 12.0, 12.0, 13.5, 19.5]
    assert chart.distance_total_m == 24.0


def test_a_bucket_half_in_a_pause_is_the_mean_of_what_is_there() -> None:
    parts = [(3, 200.0), (3, None)]
    activity = make_activity(sport="cycling", power=blocks(parts), active=active_of(parts))
    chart = chart_of(activity, ChartSettings(max_points=2))
    assert chart.bucket_s == 3
    assert listed(chart.channels[CHANNEL_POWER].mean) == [200.0, None]
    activity = make_activity(sport="cycling", power=np.array([100.0, 300.0, NAN, NAN, 500.0, NAN]),
                             active=np.array([True, True, False, False, True, True]))
    chart = chart_of(activity, ChartSettings(max_points=2))
    assert listed(chart.channels[CHANNEL_POWER].mean) == [200.0, 500.0]
    assert listed(chart.channels[CHANNEL_POWER].high) == [300.0, 500.0]


def test_a_car_drive_is_not_in_the_chart() -> None:
    # A run: 60 s at 3 m/s, 60 s at 20 m/s (a car: cut out of the training time), 60 s at 3 m/s.
    speed = np.concatenate((np.full(60, 3.0), np.full(60, 20.0), np.full(60, 3.0)))
    activity = make_activity(sport="running", speed=speed, heart_rate=np.full(180, 140.0),
                             cadence=np.full(180, 85.0), altitude=np.full(180, 250.0))
    prepared = prepare_activity(activity)
    cut = prepared.seconds_cut
    assert cut == 60
    chart = chart_of(activity, ChartSettings(max_points=3), prepared=prepared)
    assert chart.bucket_s == 60
    for name in (CHANNEL_SPEED, CHANNEL_HEART_RATE, CHANNEL_CADENCE, CHANNEL_ALTITUDE, CHANNEL_GAS):
        series = chart.channels[name]
        assert listed(series.mean)[1] is None, name  # every channel is blank in the drive
        assert listed(series.mean)[0] is not None, name
    assert listed(chart.channels[CHANNEL_SPEED].mean) == [3.0, None, 3.0]
    assert listed(chart.channels[CHANNEL_HEART_RATE].mean) == [140.0, None, 140.0]
    assert listed(chart.channels[CHANNEL_ALTITUDE].mean) == [250.0, None, 250.0]
    # The distance is the cleaned one: 180 m, a standstill, 180 m. The drive's 1200 m are not in it.
    assert chart.distance_m is not None
    assert listed(chart.distance_m) == [88.5, 180.0, 268.5]
    assert chart.distance_total_m == 360.0
    assert chart.distance_total_m == efforts_of(activity, prepared=prepared).distance_m


def test_which_channels_a_sport_gets() -> None:
    every = {"speed": np.full(60, 3.0), "heart_rate": np.full(60, 150.0), "power": np.full(60, 250.0),
             "altitude": np.full(60, 100.0), "cadence": np.full(60, 88.0)}
    run = chart_of(make_activity(sport="running", **every))
    assert list(run.channels) == list(CHART_CHANNELS)  # in the order a page stacks them
    assert CHART_CHANNELS == (CHANNEL_SPEED, CHANNEL_GAS, CHANNEL_HEART_RATE, CHANNEL_POWER,
                              CHANNEL_ALTITUDE, CHANNEL_CADENCE)
    ride = chart_of(make_activity(sport="cycling", **every))
    assert CHANNEL_GAS not in ride.channels  # grade-adjusted speed is a run's
    assert len(ride.channels) == 5
    strength = chart_of(make_activity(sport="training", sub_sport="strength_training",
                                      heart_rate=np.full(60, 110.0), has_gps=False))
    assert list(strength.channels) == [CHANNEL_HEART_RATE]
    assert strength.distance_m is None
    # A channel with no value at all is left out, not sent as a row of nothing.
    blank = chart_of(make_activity(sport="cycling", power=np.full(60, NAN), heart_rate=np.full(60, 120.0)))
    assert list(blank.channels) == [CHANNEL_HEART_RATE]


def test_values_are_rounded_to_what_a_chart_shows() -> None:
    activity = make_activity(sport="cycling", speed=np.array([1.0, 2.0, 2.0]),
                             power=np.array([100.0, 100.0, 101.0]), heart_rate=np.full(3, 150.0))
    chart = chart_of(activity, ChartSettings(max_points=1))
    assert listed(chart.channels[CHANNEL_SPEED].mean) == [1.667]  # 5 / 3 m/s, to a mm/s
    assert listed(chart.channels[CHANNEL_POWER].mean) == [100.3]  # 301 / 3 W, to a tenth
    assert chart.distance_m is not None
    assert listed(chart.distance_m) == [1.3]  # (0 + 1 + 3) / 3 m, to a tenth
    assert chart.distance_total_m == 5.0


def test_a_window_thins_a_part_with_finer_buckets() -> None:
    power = np.arange(1000.0)  # second i holds i W
    activity = make_activity(sport="cycling", power=power, speed=np.full(1000, 5.0))
    whole = chart_of(activity, ChartSettings(max_points=100))
    assert (whole.bucket_s, len(whole)) == (10, 100)
    assert listed(whole.channels[CHANNEL_POWER].mean)[:2] == [4.5, 14.5]
    part = chart_of(activity, ChartSettings(max_points=100), first_s=400, last_s=600)
    assert (part.bucket_s, len(part), part.first_s, part.last_s, part.seconds) == (2, 100, 400, 600, 1000)
    assert listed(part.channels[CHANNEL_POWER].mean)[:2] == [400.5, 402.5]
    assert listed(part.elapsed_s)[:2] == [400.5, 402.5]  # still counted from the activity's start
    assert listed(part.elapsed_s)[-1] == 598.5
    assert part.distance_m is not None
    assert listed(part.distance_m)[:2] == [2002.5, 2012.5]  # and so is the distance
    assert part.distance_total_m == 5000.0  # the whole activity's
    close = chart_of(activity, ChartSettings(max_points=100), first_s=400, last_s=450)
    assert (close.bucket_s, len(close)) == (1, 50)  # down to the seconds themselves
    assert listed(close.channels[CHANNEL_POWER].mean) == [float(i) for i in range(400, 450)]
    empty = chart_of(activity, first_s=500, last_s=500)
    assert (len(empty), empty.bucket_s) == (0, 1)
    assert list(empty.channels) == [CHANNEL_SPEED, CHANNEL_POWER]  # the channels stay; the window is empty


def test_an_empty_activity_gives_an_empty_chart() -> None:
    chart = chart_of(make_activity(sport="running", seconds=0))
    assert (len(chart), chart.bucket_s, chart.seconds, chart.channels) == (0, 1, 0, {})
    assert chart.distance_m is None
    assert chart.to_dict()["elapsed_s"] == []


def test_a_chart_goes_through_strict_json_and_back() -> None:
    parts = [(4, 3.0), (4, None), (4, 3.0)]
    activity = make_activity(sport="running", speed=blocks(parts), active=active_of(parts),
                             heart_rate=blocks([(4, 150.0), (4, None), (4, 160.0)]))
    chart = chart_of(activity, ChartSettings(max_points=6))
    data = chart.to_dict()
    text = json.dumps(data, allow_nan=False)  # NaN would be refused here
    assert set(data) == {"family", "seconds", "first_s", "last_s", "bucket_s", "elapsed_s", "distance_m",
                         "distance_total_m", "channels", "engine_version", "settings_version"}
    assert data["channels"]["heart_rate"] == {"mean": [150.0, 150.0, None, None, 160.0, 160.0],
                                              "low": [150.0, 150.0, None, None, 160.0, 160.0],
                                              "high": [150.0, 150.0, None, None, 160.0, 160.0]}
    assert data["elapsed_s"] == [0.5, 2.5, 4.5, 6.5, 8.5, 10.5]
    assert data["distance_m"] == [1.5, 7.5, 12.0, 12.0, 13.5, 19.5]
    assert stored(chart).to_dict() == data
    assert json.dumps(stored(chart).to_dict(), allow_nan=False) == text
    assert list(json.loads(text)["channels"]) == ["speed", "grade_adjusted_speed", "heart_rate"]


def test_a_chart_prints_as_counts_never_as_values() -> None:
    power, heart_rate = ten_second_ride()
    chart = chart_of(make_activity(sport="cycling", power=power, heart_rate=heart_rate),
                     ChartSettings(max_points=3))
    assert repr(chart) == ("ActivityChart(family='ride', seconds=10, window=(0, 10), buckets=3, bucket_s=4, "
                           "channels=['heart_rate', 'power'])")
    assert repr(chart.channels[CHANNEL_POWER]) == "ChartSeries(buckets=3)"
    assert str(chart) == repr(chart)


def test_the_same_activity_gives_the_same_chart() -> None:
    rng = np.random.default_rng(4)
    power = rng.uniform(0.0, 400.0, 5000)
    first = chart_of(make_activity(sport="cycling", power=power, speed=np.full(5000, 7.0)))
    second = chart_of(make_activity(sport="cycling", power=power.copy(), speed=np.full(5000, 7.0)))
    assert json.dumps(first.to_dict()) == json.dumps(second.to_dict())
    assert (first.bucket_s, len(first)) == (5, 1000)


def test_settings_have_a_version_and_refuse_nonsense() -> None:
    default = ChartSettings()
    assert default.max_points == 1000
    assert default.version().startswith(f"{ENGINE_VERSION}+")
    assert len(default.version()) <= 32
    assert default.version() != ChartSettings(max_points=500).version()
    assert ChartSettings.from_dict(json.loads(json.dumps(default.to_dict()))) == default
    for bad in (0, -5, 2.5, True, "1000"):
        refused(lambda bad=bad: ChartSettings(max_points=bad), Stage.CHART)  # type: ignore[arg-type]
    refused(lambda: ChartSettings.from_dict({}), Stage.CHART)


def test_bad_arguments_and_bad_stored_charts_are_refused_without_a_value() -> None:
    power, heart_rate = ten_second_ride()
    activity = make_activity(sport="cycling", power=power, heart_rate=heart_rate)
    other = prepare_activity(make_activity(sport="cycling", power=np.full(20, 100.0)))
    refused(lambda: chart_of(None), Stage.CHART)  # type: ignore[arg-type]
    refused(lambda: chart_of(activity, {"max_points": 3}), Stage.CHART)  # type: ignore[arg-type]
    refused(lambda: chart_of(activity, prepared=other), Stage.CHART)
    for first, last in ((-1, 5), (6, 5), (0, 11), (2.5, 5), (0, True)):
        refused(lambda first=first, last=last: chart_of(activity, first_s=first, last_s=last),  # type: ignore[arg-type]
                Stage.CHART)
    refused(lambda: thin(np.zeros(4), 0), Stage.CHART)
    refused(lambda: thin([1.0, 2.0], 1), Stage.CHART)  # type: ignore[arg-type]
    good = chart_of(activity).to_dict()
    for broken in (
        {**good, "family": "flying"},
        {**good, "bucket_s": 0},
        {**good, "last_s": 11},
        {**good, "elapsed_s": [1.0]},  # not as long as the channels
        {**good, "elapsed_s": "0, 1, 2"},
        {**good, "distance_total_m": 5.0},  # a total without an axis
        {**good, "channels": {"mood": good["channels"]["power"]}},
        {**good, "channels": {"power": {"mean": [1.0], "low": [1.0], "high": [1.0]}}},
        {**good, "channels": {"power": {"mean": good["channels"]["power"]["mean"]}}},
        {key: value for key, value in good.items() if key != "bucket_s"},
        None,
    ):
        refused(lambda broken=broken: ActivityChart.from_dict(broken), Stage.CHART)  # type: ignore[arg-type]


def test_a_ten_hour_ride_takes_milliseconds() -> None:
    rng = np.random.default_rng(2)
    n = 36_000
    activity = make_activity(sport="cycling", speed=8.0 + rng.normal(0, 0.5, n),
                             power=rng.uniform(0, 400, n), heart_rate=rng.uniform(100, 170, n),
                             altitude=500 + np.cumsum(rng.normal(0, 0.1, n)), cadence=rng.uniform(60, 100, n))
    prepared = prepare_activity(activity)
    start = time.perf_counter()
    chart = chart_of(activity, prepared=prepared)
    took = time.perf_counter() - start
    assert took < 1.0  # about 2 ms on the dev box
    assert (chart.bucket_s, len(chart)) == (36, 1000)
    assert len(chart.channels) == 5
    # What a page is sent for a 10-hour ride, with the low and the high of every bucket.
    assert len(json.dumps(chart.to_dict(), separators=(",", ":"))) < 150_000
