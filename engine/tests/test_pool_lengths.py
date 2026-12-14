"""A pool swim's lengths: the distance they give, the streams, the best efforts on two clocks, the records.

Every file is made up (``testing.synth``): pool swims with rests, a 50 m pool, a pool in yards, idle lengths,
a pause, missing times, a late ``timestamp`` and whole-second starts as a real watch writes them, and one
whose records also carry a (wrong) distance. Every expected number is worked out by hand from the lengths'
seconds, never by calling the code under test.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest
from records_helpers import item, made, on_day, stored

from trailden_engine import pipeline
from trailden_engine.display import chart_of
from trailden_engine.errors import EngineError
from trailden_engine.load import (
    CHANNEL_SWIM,
    LoadSettings,
    ThresholdEntry,
    build_history,
    compute_load,
    curves_of,
    prepare_activity,
    thresholds_at,
)
from trailden_engine.load.codes import Method
from trailden_engine.load.grade import top_speed_for
from trailden_engine.loading import load_bytes
from trailden_engine.model import Activity, PoolLength, PoolSwim
from trailden_engine.pipeline import read_activity, read_loaded
from trailden_engine.pool import (
    LAY_SLACK_S,
    LengthEffort,
    distance_m,
    is_laid,
    layout,
    length_effort,
    lengths_needed,
    spread,
)
from trailden_engine.readers.fit import decode_fit, pool_length_m, pool_lengths
from trailden_engine.records import (
    ActivityEfforts,
    Effort,
    RecordEntry,
    distance_code,
    effort_kind,
    efforts_of,
    records_of,
)
from trailden_engine.records.history import ranked_efforts
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit
from trailden_engine.testing.synth import pool_lengths as legs_of

START = datetime(2026, 2, 3, 7, 0, tzinfo=UTC)
T0 = START.timestamp()


def pool(parts: tuple[Leg | Pause, ...], pool_m: float | None = 25.0, **extra: Any) -> Scenario:
    """A pool swim as most real files are: lengths, a pool length, and records with no distance and no
    speed."""
    values: dict[str, Any] = {"lengths": True, "pool_length_m": pool_m, "device_distance": False,
                              "device_speed": False, **extra}
    return Scenario(parts, "swimming", "lap_swimming", start=START, origin=None, start_altitude_m=None,
                    **values)


def read(scenario: Scenario) -> Activity:
    return read_activity(to_fit(scenario))


def best(activity: Activity) -> dict[str, Effort]:
    found = efforts_of(activity)
    return {e.code.split(":")[1]: e for e in found.efforts if effort_kind(e.code) == "distance"}


# Eight lengths of 25 m in 20 s each, 30 s at the wall after the fourth: 80 s, 30 s, 80 s.
TWO_HUNDRED = pool(legs_of(8, 25.0, 20, rest_every=4, rest_s=30))


# ================================================================ the reader


def test_the_reader_takes_the_lengths_and_the_pool_length() -> None:
    messages = decode_fit(to_fit(pool(legs_of(3, 22.86, 20, rest_every=2, rest_s=15), 22.86,
                                      pool_length_unit="statute", length_stamp_late_s=12)))
    found = pool_lengths(messages["length_mesgs"])
    # Two lengths, a rest, a length: each one's start and its own two times. The late timestamp is not read.
    assert found == (PoolLength(True, T0, 20.0, 20.0), PoolLength(True, T0 + 20, 20.0, 20.0),
                     PoolLength(False, T0 + 40, 15.0, 15.0), PoolLength(True, T0 + 55, 20.0, 20.0))
    assert pool_length_m(messages["session_mesgs"]) == pytest.approx(22.86)
    activity = read(pool(legs_of(3, 22.86, 20, rest_every=2, rest_s=15), 22.86, pool_length_unit="statute"))
    assert activity.streams.pool == PoolSwim(pytest.approx(22.86), "statute", found)


def test_the_reader_never_trips_on_odd_length_values() -> None:
    odd = [{"length_type": "active", "start_time": "soon", "total_elapsed_time": float("nan"),
            "total_timer_time": -3.0},
           {"length_type": "active", "start_time": START, "total_elapsed_time": True,
            "total_timer_time": "20"},
           {"length_type": 7}, {}, {"length_type": "idle"}]
    assert pool_lengths(odd) == (PoolLength(True), PoolLength(True, T0), PoolLength(False))
    assert pool_length_m([{"pool_length": "25"}, {"pool_length": 0.0}, {"pool_length": -5}]) is None
    assert pool_length_m([{}, {"pool_length": 50.0}, {"pool_length": 25.0}]) == 50.0


@pytest.mark.parametrize("changed", [
    {"lengths": False},  # no length messages: the pool length alone changes nothing
    {"pool_length_m": None},  # lengths and no pool length
])
def test_without_lengths_or_without_a_pool_length_nothing_changes(changed: dict[str, Any]) -> None:
    # The records carry a distance and a speed here, so there is something that could change.
    parts = legs_of(8, 25.0, 20, rest_every=4, rest_s=30)
    plain = Scenario(parts, "swimming", "lap_swimming", start=START, origin=None, start_altitude_m=None)
    with_some = replace(plain, **{"lengths": True, "pool_length_m": 25.0, **changed})
    one, two = read(plain), read(with_some)
    assert two.streams.pool is None
    assert two.summary == one.summary
    assert two.summary.distance_source == "device"
    assert set(two.streams.channels) == set(one.streams.channels)
    for name, values in one.streams.channels.items():
        np.testing.assert_array_equal(two.streams.channels[name], values)
    assert efforts_of(two) == efforts_of(one)
    assert prepare_activity(two).speed_source == "device"


def test_only_a_swim_takes_its_distance_from_lengths() -> None:
    # A run whose file (oddly) has length messages and a pool length keeps its own distance.
    run = replace(TWO_HUNDRED, sport="running", sub_sport="generic", device_distance=True, device_speed=True)
    activity = read(run)
    assert activity.streams.pool is None
    assert activity.summary.distance_source == "device"
    # Only rests (no active length): nothing to count.
    resting = read(pool((Leg(30, 0.0), Leg(30, 0.0))))
    assert resting.streams.pool is None
    assert resting.summary.distance_m is None


def test_more_lengths_than_a_swim_has_are_not_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Files are untrusted: the work that grows with the number of lengths is bounded."""
    assert pipeline.MAX_POOL_LENGTHS == 20_000
    monkeypatch.setattr(pipeline, "MAX_POOL_LENGTHS", 8)
    assert read(TWO_HUNDRED).streams.pool is None  # nine length messages: as a file without them
    assert read(TWO_HUNDRED).summary.distance_m is None
    monkeypatch.setattr(pipeline, "MAX_POOL_LENGTHS", 9)
    assert read(TWO_HUNDRED).summary.distance_m == pytest.approx(200.0)


# ================================================================ the distance, second by second


def test_a_pool_swim_gets_its_distance_from_its_active_lengths() -> None:
    activity = read(TWO_HUNDRED)
    s = activity.summary
    assert s.distance_m == pytest.approx(200.0)
    assert s.distance_source == "lengths"
    assert s.timer_s == 190.0
    assert s.avg_speed_mps == pytest.approx(200.0 / 190.0)
    distance, speed = activity.streams.channels["distance"], activity.streams.channels["speed"]
    assert len(activity.streams) == 191
    # 1.25 m in each second of a length, nothing at the wall, the distance carried through the rest.
    assert distance[0] == 0.0
    assert distance[20] == pytest.approx(25.0)
    assert distance[80] == pytest.approx(100.0)
    assert distance[110] == pytest.approx(100.0)
    assert distance[111] == pytest.approx(101.25)
    assert distance[190] == pytest.approx(200.0)
    np.testing.assert_allclose(speed[:80], 1.25)
    np.testing.assert_array_equal(speed[80:110], 0.0)  # a rest is 0, never "unknown"
    np.testing.assert_allclose(speed[110:190], 1.25)
    assert np.isnan(speed[190])  # the timer has stopped
    found = efforts_of(activity)
    assert found.distance_m == pytest.approx(200.0)
    assert found.distance_source == "lengths"
    assert found.indoor
    assert found.moving_s == 160  # swim time: the 30 s at the wall are not moving time (item 12)


def test_the_sample_count_and_the_times_stay_the_records_own() -> None:
    """What the merge reads of a file must not move: the lengths add no sample and change no time."""
    with_lengths = read(TWO_HUNDRED)
    without = read(replace(TWO_HUNDRED, lengths=False, pool_length_m=None))
    for name in ("start_time", "elapsed_s", "timer_s", "sample_count", "has_gps", "avg_heart_rate"):
        assert getattr(with_lengths.summary, name) == getattr(without.summary, name), name
    assert with_lengths.summary.sample_count == 191
    assert without.summary.distance_m is None  # no record carries a distance
    np.testing.assert_array_equal(with_lengths.track.t, without.track.t)
    assert set(with_lengths.track.channels) == set(without.track.channels)
    assert with_lengths.sport_family == without.sport_family == "swim"
    assert with_lengths.indoor
    assert without.indoor


def test_lengths_win_over_a_wrong_distance_in_the_records() -> None:
    # The watch's pool setting was 25 m; its records wrote the distance of a 50 m pool (2.5 m/s for 20 s).
    wrong = pool(legs_of(8, 50.0, 20), 25.0, device_distance=True, device_speed=True)
    assert max(decode_fit(to_fit(wrong))["record_mesgs"][-1]["distance"], 0) == pytest.approx(400.0)
    activity = read(wrong)
    assert activity.summary.distance_m == pytest.approx(200.0)
    assert activity.summary.distance_source == "lengths"
    assert activity.streams.channels["distance"][160] == pytest.approx(200.0)
    np.testing.assert_allclose(activity.streams.channels["speed"][:160], 1.25)
    found = best(activity)
    assert found["100m"].value == pytest.approx(80.0)  # four lengths, not the two the records would give
    assert found["200m"].value == pytest.approx(160.0)
    assert "400m" not in found


def test_a_pool_in_yards_is_metres_already() -> None:
    # 25 yd is 22.86 m in the file (the FIT profile: pool_length in metres); "statute" is how it is shown.
    yards = read(pool(legs_of(20, 22.86, 20), 22.86, pool_length_unit="statute"))
    assert yards.summary.distance_m == pytest.approx(457.2)
    assert yards.streams.pool is not None
    assert yards.streams.pool.unit == "statute"
    found = best(yards)
    assert found["100m"].value == pytest.approx(100.0)  # 5 lengths (114.3 m): reads slow
    assert found["200m"].value == pytest.approx(180.0)  # 9 lengths
    assert found["400m"].value == pytest.approx(360.0)  # 18 lengths
    assert set(found) == {"100m", "200m", "400m"}


def test_lengths_needed_is_whole_lengths_with_the_files_rounding() -> None:
    assert [lengths_needed(m, 25.0) for m in (100, 200, 400, 800, 1500)] == [4, 8, 16, 32, 60]
    assert [lengths_needed(m, 50.0) for m in (100, 400, 1500)] == [2, 8, 30]
    assert [lengths_needed(m, 22.86) for m in (100, 400, 1500)] == [5, 18, 66]
    assert lengths_needed(100, 33.33) == 3  # 33 1/3 m, kept as 33.33
    assert lengths_needed(100, 33.32) == 4
    assert lengths_needed(1500, 33.33) == 45


# ================================================================ best efforts on two clocks


def test_swim_time_leaves_the_rests_out_and_the_race_clock_keeps_them() -> None:
    found = best(read(TWO_HUNDRED))
    assert set(found) == {"100m", "200m"}
    assert (found["100m"].value, found["100m"].race_s, found["100m"].start_s) == (80.0, 80.0, 0.0)
    assert (found["200m"].value, found["200m"].race_s, found["200m"].start_s) == (160.0, 190.0, 0.0)


def test_the_fastest_run_of_lengths_is_found_on_each_clock() -> None:
    # 25 m lengths with 10 s at the wall after each: 30, 20, 20, 20, 20 and 30 s.
    parts: list[Leg] = []
    for seconds in (30, 20, 20, 20, 20, 30):
        parts += [Leg(seconds, 25.0 / seconds), Leg(10, 0.0)]
    found = best(read(pool(tuple(parts[:-1]))))
    # The four 20 s lengths: 80 s swum, three rests between them on the race clock; they start after 40 s.
    assert (found["100m"].value, found["100m"].race_s, found["100m"].start_s) == (80.0, 110.0, 40.0)


def test_the_race_clocks_best_run_may_be_another_one() -> None:
    # Four fast lengths (20 s) with a minute at the wall after each, then four slower ones (25 s) in a row.
    fast = [part for _ in range(4) for part in (Leg(20, 1.25), Leg(60, 0.0))]
    found = best(read(pool((*fast, *legs_of(4, 25.0, 25)))))
    assert found["100m"].value == 80.0  # the fast four, the rests left out
    assert found["100m"].start_s == 0.0
    assert found["100m"].race_s == 100.0  # the slower four, swum without a rest
    assert (found["200m"].value, found["200m"].race_s) == (180.0, 420.0)


def test_a_fifty_metre_pool_with_rests() -> None:
    # 30 lengths of 50 m in 40 s, 30 s at the wall after every tenth.
    found = best(read(pool(legs_of(30, 50.0, 40, rest_every=10, rest_s=30), 50.0)))
    assert {name: (e.value, e.race_s) for name, e in found.items()} == {
        "100m": (80.0, 80.0), "200m": (160.0, 160.0), "400m": (320.0, 320.0),
        "800m": (640.0, 670.0),  # 16 lengths: one rest inside
        "1500m": (1200.0, 1260.0)}  # all 30: two rests


def test_the_race_clock_runs_through_a_pause_and_swim_time_does_not() -> None:
    paused = read(pool((*legs_of(4, 25.0, 20), Pause(60), *legs_of(4, 25.0, 20))))
    assert paused.summary.timer_s == 160.0
    found = best(paused)
    assert (found["100m"].value, found["100m"].race_s) == (80.0, 80.0)
    assert (found["200m"].value, found["200m"].race_s) == (160.0, 220.0)
    speed, distance = paused.streams.channels["speed"], paused.streams.channels["distance"]
    assert np.isnan(speed[80:140]).all()  # the timer was stopped
    assert distance[100] == pytest.approx(100.0)
    assert distance[220] == pytest.approx(200.0)


def test_lengths_as_a_real_watch_writes_them() -> None:
    """Whole-second starts, times in milliseconds, the message written 12 s late (``pool.py``)."""
    times = (19.563, 20.437, 20.2, 19.8, 30.25, 20.9, 19.1, 20.6, 19.4)  # the fifth is a rest
    parts = (*legs_of(4, 25.0, 20), Leg(30, 0.0), *legs_of(4, 25.0, 20))
    scenario = pool(parts, length_times_s=times, length_stamp_late_s=12)
    lengths = decode_fit(to_fit(scenario))["length_mesgs"]
    # As written: each start a whole second, each timestamp 12 s after the end (so after the next start).
    assert [(m["start_time"] - START).total_seconds() for m in lengths] == [0, 20, 40, 60, 80, 110, 131, 150,
                                                                           171]
    assert lengths[0]["timestamp"] == START + timedelta(seconds=32)
    assert lengths[0]["timestamp"] > lengths[1]["start_time"]
    activity = read(scenario)
    assert activity.streams.pool is not None
    spans = layout(activity.streams.pool)
    assert spans is not None
    # Laid end to end on their own times: 0, 19.563, 40, 60.2, 80 (the rest), 110.25, 131.15, 150.25, 170.85.
    assert [round(span[0] - T0, 3) for span in spans if span is not None] == [
        0.0, 19.563, 40.0, 60.2, 80.0, 110.25, 131.15, 150.25, 170.85]
    found = best(activity)
    assert found["100m"].value == pytest.approx(80.0)  # the first four; the last four take the same 80 s
    assert found["100m"].race_s == pytest.approx(80.0)
    assert found["100m"].start_s == 0.0
    assert found["200m"].value == pytest.approx(160.0)
    assert found["200m"].race_s == pytest.approx(190.25)  # 80 + 30.25 + 80
    distance = activity.streams.channels["distance"]
    assert distance[80] == pytest.approx(100.0)
    assert distance[110] == pytest.approx(100.0)
    assert distance[190] == pytest.approx(200.0, abs=0.5)  # the last length ends a quarter second later
    assert efforts_of(activity).distance_m == pytest.approx(200.0)
    assert float(np.nanmax(activity.streams.channels["speed"])) < 1.4  # no second counted twice


@pytest.mark.parametrize(("missing", "laid", "swim", "race"), [
    (("timestamp",), True, 80.0, 80.0),  # never read
    (("total_timer_time",), True, None, None),  # no swim time: no effort at all
    (("start_time",), False, 80.0, None),  # swim time, and no race clock
    (("total_elapsed_time",), False, 80.0, None),
    (("start_time", "total_elapsed_time", "total_timer_time"), False, None, None),
])
def test_a_file_that_lacks_a_time_gets_what_its_lengths_can_say_and_no_guess(
        missing: tuple[str, ...], laid: bool, swim: float | None, race: float | None) -> None:
    activity = read(replace(TWO_HUNDRED, lengths_without=missing))
    assert activity.streams.pool is not None
    assert is_laid(activity.streams.pool) is laid
    # The count needs no time: the distance is the lengths' either way.
    assert activity.summary.distance_m == pytest.approx(200.0)
    assert activity.summary.distance_source == "lengths"
    assert efforts_of(activity).distance_m == pytest.approx(200.0)
    # Second by second only when the lengths are laid on the clock; else as the records gave it (nothing).
    assert ("distance" in activity.streams.channels) is laid
    assert ("speed" in activity.streams.channels) is laid
    assert prepare_activity(activity).speed_source == ("lengths" if laid else "none")
    found = best(activity)
    if swim is None:
        assert found == {}
    else:
        assert (found["100m"].value, found["100m"].race_s, found["100m"].start_s) == (swim, race, 0.0)


Length = tuple[bool, float | None, float | None, float | None]  # active, start, elapsed, timer


def by_hand(*lengths: Length, pool_m: float = 25.0) -> PoolSwim:
    return PoolSwim(pool_m, "metric", tuple(PoolLength(*length) for length in lengths))


def test_how_lengths_are_laid_on_the_clock() -> None:
    assert LAY_SLACK_S == 2.0
    # Within the slack either way: the next one starts where the one before ended.
    close = by_hand((True, 100.0, 20.4, 20.4), (True, 122.4, 20.0, 20.0), (True, 138.4, 20.0, 20.0))
    assert layout(close) == ((100.0, 120.4), (120.4, 140.4), (140.4, 160.4))
    # Later than that: a real gap (the timer was paused), it starts on its own start.
    gap = by_hand((True, 100.0, 20.0, 20.0), (True, 122.001, 20.0, 20.0))
    assert layout(gap) == ((100.0, 120.0), (122.001, 142.001))
    # Earlier than that: out of order, nothing is laid.
    assert layout(by_hand((True, 100.0, 20.0, 20.0), (True, 117.999, 20.0, 20.0))) is None
    assert layout(by_hand((True, 100.0, 20.0, 20.0), (True, 118.0, 20.0, 20.0))) is not None
    # A rest without times is skipped; an active length without them lays nothing.
    rest = by_hand((True, 100.0, 20.0, 20.0), (False, None, None, 30.0), (True, 150.0, 20.0, 20.0))
    assert layout(rest) == ((100.0, 120.0), None, (150.0, 170.0))
    assert layout(by_hand((True, 100.0, 20.0, 20.0), (True, None, 20.0, 20.0))) is None
    assert layout(by_hand((True, 100.0, None, 20.0))) is None
    assert layout(by_hand((True, float("nan"), 20.0, 20.0))) is None
    assert layout(by_hand((True, 100.0, -1.0, 20.0))) is None


def test_length_efforts_by_hand() -> None:
    # (Lengths a swimmer can swim: 50 m in under 20 s is over the swim top speed, and such a run has no time.)
    swim = by_hand((True, 0.0, 43.0, 43.0), (True, 43.0, 40.5, 40.5), (False, 83.5, 90.0, 90.0),
                   (True, 173.5, 39.5, 39.5), (True, 213.0, 41.0, 41.0), (True, 254.0, 39.0, 39.0),
                   pool_m=50.0)
    assert distance_m(swim) == 250.0
    hundred = length_effort(swim, 100.0)  # two lengths in a row: 83.5, 80.0 (over the rest), 80.5, 80.0
    assert hundred is not None
    assert hundred.swim_s == pytest.approx(80.0)
    assert hundred.starts_at == pytest.approx(43.0)  # the earlier of the two 80.0 s runs
    assert hundred.race_s == pytest.approx(80.0)  # the last two, swum without a rest
    two_hundred = length_effort(swim, 200.0)  # four in a row: 164.0 from the first, 160.0 from the second
    assert two_hundred is not None
    assert (two_hundred.swim_s, two_hundred.starts_at) == (pytest.approx(160.0), pytest.approx(43.0))
    assert two_hundred.race_s == pytest.approx(250.0)  # 43.0 to 293.0: the rest is in it
    assert length_effort(swim, 400.0) is None  # eight lengths: there are five
    # A swim whose every length took no time has no effort.
    assert length_effort(by_hand((True, 0.0, 0.0, 0.0), (True, 0.0, 0.0, 0.0), pool_m=50.0), 100.0) is None


def test_spread_puts_each_lengths_metres_on_its_own_timer_seconds() -> None:
    swim = by_hand((True, 1000.5, 20.0, 20.0), (False, 1020.5, 9.5, 9.5), (True, 1030.0, 10.0, 10.0))
    active = np.ones(50, dtype=bool)
    active[35:] = False  # the timer stops halfway through the second length
    found = spread(swim, 1000, active)
    assert found is not None
    distance, speed = found
    assert speed[0] == pytest.approx(0.625)  # half a second of the first length
    assert speed[1] == pytest.approx(1.25)
    assert speed[20] == pytest.approx(0.625)
    assert distance[21] == pytest.approx(25.0)
    np.testing.assert_array_equal(speed[21:30], 0.0)
    # The second length (25 m in 10 s) has five timer seconds on the grid: they keep its own speed, 2.5 m a
    # second, and the five seconds with the timer stopped carry nothing (the review's S1: it was 5 m/s).
    np.testing.assert_allclose(speed[30:35], 2.5)
    assert np.isnan(speed[35:]).all()
    assert distance[-1] == pytest.approx(37.5)
    # A length that lies outside the grid adds nothing to it.
    assert spread(by_hand((True, 5000.0, 20.0, 20.0)), 1000, active)[0][-1] == 0.0  # type: ignore[index]
    assert spread(by_hand((True, None, 20.0, 20.0)), 1000, active) is None


# ================================================================ speed, curves, load


def test_the_lengths_speed_is_a_real_swim_speed_for_the_curves() -> None:
    activity = read(TWO_HUNDRED)
    ready = prepare_activity(activity)
    assert ready.speed_source == "lengths"
    assert ready.jump_metres == 0.0
    curve = curves_of(ready).curve(CHANNEL_SWIM)
    assert curve is not None
    assert curve.value_at(5) == pytest.approx(1.25)
    assert curve.value_at(60) == pytest.approx(1.25)
    assert curve.value_at(180) == pytest.approx(150 * 1.25 / 180)  # the 30 s at the wall are in the window
    # The same file without its lengths: no distance, no speed, no swim curve (as before the fix).
    bare = prepare_activity(read(replace(TWO_HUNDRED, lengths=False)))
    assert (bare.speed, bare.speed_source) == (None, "none")
    assert curves_of(bare).curve(CHANNEL_SWIM) is None
    # The duration efforts are the curve's points.
    efforts = {e.code: e.value for e in efforts_of(activity).efforts}
    assert efforts["duration:swim_speed:60"] == pytest.approx(1.25)
    # And the charts: a speed to draw (so a pace line), on a distance axis that ends at the lengths' total.
    chart = chart_of(activity, prepared=ready)
    assert "speed" in chart.channels
    assert chart.distance_total_m == pytest.approx(200.0)
    assert "speed" not in chart_of(read(replace(TWO_HUNDRED, lengths=False))).channels


def test_the_swim_load_from_lengths() -> None:
    ready = prepare_activity(read(TWO_HUNDRED))
    # No threshold set: the fallback, the time alone (190 s at 50 points an hour), as before the lengths.
    no_thresholds = compute_load(ready, thresholds_at(build_history(), ready.start), LoadSettings())
    assert no_thresholds.picked_method is Method.FALLBACK
    assert no_thresholds.picked_points == pytest.approx(190 / 3600 * 50)
    bare = prepare_activity(read(replace(TWO_HUNDRED, lengths=False)))
    before = compute_load(bare, thresholds_at(build_history(), bare.start), LoadSettings())
    assert before.picked_points == pytest.approx(no_thresholds.picked_points)
    # With a critical swim speed of 1.25 m/s: 160 s swum at exactly that, the 30 s at the wall left out.
    history = build_history((ThresholdEntry("swim.css", 1.25, START - timedelta(days=1)),))
    with_css = compute_load(ready, thresholds_at(history, ready.start), LoadSettings())
    assert with_css.picked_method is Method.SWIM_PACE
    assert with_css.picked_points == pytest.approx(160 / 3600 * 100)
    swim = next(m for m in with_css.methods if m.method is Method.SWIM_PACE)
    assert swim.detail == {"mean": pytest.approx(1.25), "moving_seconds": 160.0}
    assert "swim_rests_unknown" not in swim.reasons
    # Without the lengths the same threshold can't be used: the file shows no speed.
    old = compute_load(bare, thresholds_at(history, bare.start), LoadSettings())
    assert old.picked_method is Method.FALLBACK


# ================================================================ stored, and the records


def test_the_race_clock_is_stored_with_the_effort_and_old_rows_still_read() -> None:
    found = efforts_of(read(TWO_HUNDRED))
    data = json.loads(json.dumps(found.to_dict(), allow_nan=False))
    by_code = {raw["code"]: raw for raw in data["efforts"]}
    assert by_code["distance:200m"] == {"code": "distance:200m", "value": 160.0, "start_s": 0.0,
                                        "race_s": 190.0}
    assert "race_s" not in by_code["duration:swim_speed:60"]  # only a pool swim's distance efforts
    assert stored(found) == found
    # A row stored before the race clock has no such key: it reads, with none.
    for raw in data["efforts"]:
        raw.pop("race_s", None)
    old = ActivityEfforts.from_dict(data)
    assert old.effort("distance:200m") == Effort("distance:200m", 160.0, 0.0)
    # Only a distance effort may carry one.
    with pytest.raises(EngineError):
        Effort("duration:swim_speed:60", 1.2, 0.0, 61.0)
    with pytest.raises(EngineError):
        Effort("distance:100m", 80.0, 0.0, 0.0)


def test_a_swim_with_gps_sets_no_distance_record_and_keeps_its_longest() -> None:
    efforts = {distance_code("100m"): 70.0, "duration:swim_speed:60": 1.4}
    lake = made(on_day(0), "swim", efforts, indoor=False, distance_m=1900.0, moving_s=2400)
    in_pool = made(on_day(1), "swim", {distance_code("100m"): 95.0}, indoor=True, distance_m=1500.0,
                   moving_s=2000)
    assert [code for code, _, _ in ranked_efforts(lake)] == [
        "duration:swim_speed:60", "longest:distance", "longest:moving_time", "most:climb"]
    assert [code for code, _, _ in ranked_efforts(in_pool)] == [
        "distance:100m", "longest:distance", "longest:moving_time"]
    # A run with GPS still sets its distance records: the rule is the swim's.
    run = made(on_day(2), "run", {"distance:1k": 240.0}, indoor=False)
    assert "distance:1k" in [code for code, _, _ in ranked_efforts(run)]
    entries = records_of([item(1, lake), item(2, in_pool)], UTC)
    hundred = [e for e in entries if e.effort == "distance:100m" and e.period == "all"]
    assert [(e.ref, e.value, e.rank_now) for e in hundred] == [(2, 95.0, 1)]  # the faster GPS one is not in
    longest = [e for e in entries if e.effort == "longest:distance" and e.period == "all"]
    assert [(e.ref, e.rank_now) for e in longest] == [(1, 1), (2, 2)]


def test_a_lap_swim_that_carries_positions_is_still_a_pool_swim() -> None:
    """The rule's "with GPS" is a swim that is not indoor: positions, and no lap swimming said. A file that
    says lap swimming is a pool swim whatever else it carries (the swim check's kinds)."""
    odd = read(replace(TWO_HUNDRED, origin=(47.5, 19.05)))
    assert odd.summary.has_gps
    assert odd.indoor
    found = efforts_of(odd)
    assert found.effort("distance:100m") == Effort("distance:100m", 80.0, 0.0, 80.0)  # from its lengths
    assert "distance:100m" in [code for code, _, _ in ranked_efforts(found)]
    # The same seconds as open water with positions: efforts by today's rule, and no place in a distance list.
    lake = read(replace(TWO_HUNDRED, sub_sport="open_water", origin=(47.5, 19.05), device_distance=True,
                        device_speed=True))
    assert not lake.indoor
    lake_found = efforts_of(lake)
    assert lake_found.effort("distance:100m") is not None
    ranked = [code for code, _, _ in ranked_efforts(lake_found)]
    assert not [code for code in ranked if code.startswith("distance:")]
    assert "longest:distance" in ranked
    assert "longest:moving_time" in ranked


def test_a_record_carries_the_race_clock_and_ranks_on_swim_time() -> None:
    def swim(day: int, value: float, race: float | None) -> ActivityEfforts:
        base = made(on_day(day), "swim", {}, indoor=True, distance_m=400.0)
        return replace(base, efforts=(Effort("distance:100m", value, 0.0, race),))

    # The second swim is slower on the race clock and faster on swim time: it holds the record.
    entries = [e for e in records_of([item(1, swim(0, 90.0, 92.0)), item(2, swim(1, 85.0, 140.0)),
                                      item(3, swim(2, 88.0, None))], UTC)
               if e.effort == "distance:100m" and e.period == "all"]
    assert [(e.ref, e.value, e.race_s, e.rank_now) for e in entries] == [
        (1, 90.0, 92.0, 3), (2, 85.0, 140.0, 1), (3, 88.0, None, 2)]
    again = [RecordEntry.from_dict(json.loads(json.dumps(e.to_dict(), allow_nan=False))) for e in entries]
    assert again == entries
    # An entry stored before the race clock reads, with none; the whole-workout entries never have one.
    old = entries[0].to_dict()
    del old["race_s"]
    assert RecordEntry.from_dict(old) == replace(entries[0], race_s=None)
    others = [e for e in records_of([item(1, swim(0, 90.0, 92.0))], UTC) if e.effort != "distance:100m"]
    assert others
    assert all(e.race_s is None for e in others)


def test_a_sport_change_away_from_swimming_keeps_todays_rule() -> None:
    """His own sport change counts: a pool file worked out as another sport is not measured in lengths."""
    activity = replace(read(TWO_HUNDRED), sport_family="other")
    found = efforts_of(activity)
    assert found.family == "other"
    assert all(e.race_s is None for e in found.efforts)
    assert found.distance_m == pytest.approx(200.0)  # the streams' distance, as for any workout


# ================================================================ the fix round after the review (14 Dec)


def swum(pool_swim: PoolSwim, on: np.ndarray) -> tuple[float, float]:
    """The fastest second of the lengths' speed, and the metres they put on the grid."""
    found = spread(pool_swim, int(T0), on)
    assert found is not None
    return float(np.nanmax(found[1])), float(np.nansum(found[1]))


def forty(start: float, count: int = 4, elapsed: float = 40.0, timer: float | None = 40.0) -> PoolSwim:
    """Lengths of 25 m in 40 s each (0.625 m/s), one after the other from ``start``."""
    return PoolSwim(25.0, "metric", tuple(PoolLength(True, start + elapsed * i, elapsed, timer)
                                          for i in range(count)))


def test_a_length_cut_short_by_the_recording_is_not_squeezed_into_the_seconds_left() -> None:
    """Review S1 (its probe 2): a length that starts before the first second of the grid, ends after the
    last, or holds seconds with the timer stopped keeps its own speed. The seconds outside carry nothing."""
    on = np.ones(200, dtype=bool)
    assert swum(forty(T0), on) == (pytest.approx(0.625), pytest.approx(100.0))  # all inside: as before
    # The first length started 28 s before the first record: 12 of its 40 s are on the grid.
    top, metres = swum(forty(T0 - 28.0), on)
    assert (top, metres) == (pytest.approx(0.625), pytest.approx(100.0 - 28 * 0.625))
    # A length ends 12 s after the last record.
    assert swum(forty(T0 + 172.0, 1), on) == (pytest.approx(0.625), pytest.approx(28 * 0.625))
    # The records' timer was stopped for 28 of the second length's 40 s.
    paused = on.copy()
    paused[45:73] = False
    assert swum(forty(T0), paused) == (pytest.approx(0.625), pytest.approx(100.0 - 28 * 0.625))
    # The count stays the watch's.
    assert distance_m(forty(T0 - 28.0)) == 100.0


def test_a_length_never_puts_more_than_the_pool_length_on_the_grid() -> None:
    on = np.ones(200, dtype=bool)
    # Its elapsed time (60 s) holds a pause its timer time (40 s) leaves out, and the records' timer ran all
    # the 60 s: 25 m over those 60 s, never 25 m in 40 s' worth of each (37.5 m).
    assert swum(forty(T0, 1, 60.0, 40.0), on) == (pytest.approx(25.0 / 60), pytest.approx(25.0))
    # The same with the records' timer stopped for those 20 s: 25 m over the 40 s it ran, as before the fix.
    stopped = on.copy()
    stopped[20:40] = False
    assert swum(forty(T0, 1, 60.0, 40.0), stopped) == (pytest.approx(0.625), pytest.approx(25.0))
    # A timer time above the elapsed time, of 0, or none: the length loses no metres for that.
    for timer in (55.0, 0.0, None):
        assert swum(forty(T0, 1, 40.0, timer), on) == (pytest.approx(0.625), pytest.approx(25.0))


def test_an_active_length_with_a_timer_time_of_0_counts_as_missing() -> None:
    """Review S2a (its probe 4c): 100 m came out in three lengths' time (75 s for 100 s)."""
    zero = PoolSwim(25.0, "metric", tuple(PoolLength(True, T0 + 25.0 * i, 25.0, 0.0 if i == 1 else 25.0)
                                          for i in range(5)))
    missing = PoolSwim(25.0, "metric", tuple(PoolLength(True, T0 + 25.0 * i, 25.0, None if i == 1 else 25.0)
                                             for i in range(5)))
    assert length_effort(missing, 100.0) is None
    assert length_effort(zero, 100.0) is None
    assert distance_m(zero) == 125.0  # the count stays


def test_a_run_with_a_length_no_swimmer_swims_gives_no_time_on_either_clock() -> None:
    """Review S2b (its probe 5): a watch's miscounted length (25 m in 2 s, 12.5 m/s) made 100 m in 77 s and
    200 m in 177 s. The one cleaning the lengths get: the swim top speed the engine already has."""
    assert top_speed_for("swim") == 2.5
    seconds = (25, 25, 2, 25, 25, 25, 25, 25, 25)
    activity = read(pool(tuple(Leg(s, 25.0 / s) for s in seconds)))
    assert activity.summary.distance_m == pytest.approx(225.0)  # the count is the watch's
    found = best(activity)
    # 100 m: the runs without the 2 s length (the last six lengths), 100 s on both clocks.
    assert (found["100m"].value, found["100m"].race_s, found["100m"].start_s) == (100.0, 100.0, 52.0)
    assert "200m" not in found  # every run of eight lengths holds it
    ranked = {code: value for code, value, _ in ranked_efforts(efforts_of(activity))}
    assert ranked["distance:100m"] == 100.0
    assert "distance:200m" not in ranked
    # Exactly the top speed is not over it: 25 m in 10 s counts.
    edge = PoolSwim(25.0, "metric", tuple(PoolLength(True, T0 + 10.0 * i, 10.0, 10.0) for i in range(4)))
    assert length_effort(edge, 100.0) == LengthEffort(40.0, T0, 40.0)
    over = PoolSwim(25.0, "metric", tuple(PoolLength(True, T0 + 9.9 * i, 9.9, 9.9) for i in range(4)))
    assert length_effort(over, 100.0) is None


def test_no_race_clock_below_the_swim_time() -> None:
    """Review C1 (its probe 4a): lengths whose timer time is above their elapsed time gave "swim time 120,
    race clock 80"."""
    odd = PoolSwim(25.0, "metric", tuple(PoolLength(True, T0 + 20.0 * i, 20.0, 30.0) for i in range(4)))
    found = length_effort(odd, 100.0)
    assert found is not None
    assert (found.swim_s, found.race_s) == (120.0, None)
    # One such length among honest ones: the runs with it have no race clock, the others keep theirs.
    mixed = PoolSwim(25.0, "metric", tuple(PoolLength(True, T0 + 20.0 * i, 20.0, 30.0 if i == 0 else 20.0)
                                           for i in range(5)))
    found = length_effort(mixed, 100.0)
    assert found is not None
    assert (found.swim_s, found.race_s) == (80.0, 80.0)
    # Times in milliseconds and no rest: the two clocks are the same number worked out two ways (one from
    # epoch seconds), and the race clock stays.
    times = (19.563, 20.437, 20.201, 19.799, 20.903, 19.097, 20.611, 19.389)
    starts = np.concatenate(([0.0], np.cumsum(times)[:-1]))
    real = PoolSwim(25.0, "metric", tuple(PoolLength(True, T0 + float(at), seconds, seconds)
                                          for at, seconds in zip(starts, times, strict=True)))
    for metres, count in ((100.0, 4), (200.0, 8)):
        found = length_effort(real, metres)
        assert found is not None
        assert found.race_s == pytest.approx(found.swim_s, abs=1e-6)
        assert found.swim_s == pytest.approx(min(sum(times[i:i + count]) for i in range(9 - count)))


def test_a_timer_one_tick_above_its_elapsed_time_keeps_the_race_clock() -> None:
    """Review 2, K1: FIT keeps each length's two times to the millisecond, so a watch may write the timer time
    one tick above the elapsed time. Over a run that adds up to a tick a length, and the run is still swum
    without a rest: it keeps its race clock. Two ticks a length is no rounding, and such a run has none."""
    def lengths(timer: Callable[[int], float], count: int) -> PoolSwim:
        return PoolSwim(25.0, "metric",
                        tuple(PoolLength(True, T0 + 20.0 * i, 20.0, timer(i)) for i in range(count)))

    for every in (1, 10):  # every length one tick over, or one in ten
        swim = lengths(lambda i, every=every: 20.001 if i % every == 0 else 20.0, 60)
        for metres in (100.0, 200.0, 400.0, 800.0, 1500.0):
            found = length_effort(swim, metres)
            assert found is not None
            assert found.race_s is not None, (every, metres)
            # Inside the margin the two are one time: the race clock (rests in) is never below the swim time
            # (rests out), or a page that rounds each to whole seconds could show it a second faster.
            assert found.race_s >= found.swim_s, (every, metres)
            assert found.race_s == pytest.approx(found.swim_s, abs=1e-9)
    found = length_effort(lengths(lambda i: 20.002, 8), 100.0)
    assert found is not None
    assert (found.swim_s, found.race_s) == (pytest.approx(80.008), None)


def test_a_race_clock_inside_the_margin_is_stored_as_the_swim_time() -> None:
    """The same through ``efforts_of`` and the stored row: a lap swim read from a file, its lengths' timer
    times then a tick above their elapsed times."""
    activity = read(pool(legs_of(60, 25.0, 20)))
    counted = activity.streams.pool
    assert isinstance(counted, PoolSwim)
    ticked = tuple(replace(one, timer_s=one.timer_s + 0.001)
                   if one.active and one.timer_s is not None else one for one in counted.lengths)
    activity = replace(activity, streams=replace(activity.streams, pool=replace(counted, lengths=ticked)))
    found = efforts_of(activity)
    for name, value in (("100m", 80.004), ("400m", 320.016), ("1500m", 1200.06)):
        effort = found.effort(f"distance:{name}")
        assert effort is not None
        assert (effort.value, effort.race_s) == (pytest.approx(value), pytest.approx(value, abs=1e-9))
        assert effort.race_s is not None
        assert effort.race_s >= effort.value
    assert stored(found) == found


def test_only_an_indoor_swim_with_one_session_takes_its_distance_from_lengths() -> None:
    """Review C2 (its probe 3): anything else reads as it did before the lengths were read."""
    # Open water with GPS whose file also names a pool and has lengths: the device's 320 m, not 8 x 25 m.
    legs = tuple(Leg(40, 1.0) for _ in range(8))
    lake = Scenario(legs, "swimming", "open_water", start=START, pool_length_m=25.0, lengths=True)
    plain = read(replace(lake, pool_length_m=None, lengths=False))
    found = read(lake)
    assert not found.indoor
    assert found.streams.pool is None
    assert found.summary == plain.summary
    assert found.summary.distance_m == pytest.approx(320.0)
    for name, values in plain.streams.channels.items():
        np.testing.assert_array_equal(found.streams.channels[name], values)
    # A pool swim (100 m in lengths), then open water (400 m), as two swim sessions of one file.
    both = Scenario((*(Leg(40, 0.625) for _ in range(4)), *(Leg(100, 1.0) for _ in range(4))), "swimming",
                    "lap_swimming", start=START, origin=None, start_altitude_m=None, pool_length_m=25.0,
                    lengths=True)
    data = to_fit(both)

    def two_sessions(lengths: bool) -> Activity:
        messages = decode_fit(data)
        messages["length_mesgs"] = messages["length_mesgs"][:4] if lengths else []
        second = {key: value for key, value in messages["session_mesgs"][0].items()
                  if key not in ("pool_length", "pool_length_unit")}
        messages["session_mesgs"] = [messages["session_mesgs"][0], {**second, "sub_sport": "open_water"}]
        return read_loaded(load_bytes(data), messages)

    found, plain = two_sessions(True), two_sessions(False)
    assert found.sport_family == "swim"
    assert found.streams.pool is None
    assert found.summary == plain.summary
    assert found.summary.distance_m == pytest.approx(500.0)
    # One session, indoors by its sub sport (also with positions in it), or a swim without positions: taken.
    assert read(TWO_HUNDRED).streams.pool is not None
    with_positions = read(replace(TWO_HUNDRED, origin=(47.5, 19.05)))
    assert (with_positions.indoor, with_positions.summary.has_gps) == (True, True)
    assert with_positions.summary.distance_source == "lengths"
    generic = read(replace(TWO_HUNDRED, sub_sport="generic"))
    assert (generic.indoor, generic.summary.distance_source) == (True, "lengths")


@pytest.mark.parametrize(("metres", "taken"), [(9.99, False), (10.0, True), (25.0, True), (150.0, True),
                                               (150.01, False), (0.01, False), (655.35, False)])
def test_a_pool_length_is_taken_only_from_10_to_150_m(metres: float, taken: bool) -> None:
    """Review C5: outside it the file names no pool length, and reads as before."""
    assert (pool_length_m([{"pool_length": metres}]) is not None) == taken
    activity = read(pool(legs_of(4, metres, 20), metres))
    assert (activity.streams.pool is not None) == taken
    assert activity.summary.distance_source == ("lengths" if taken else "none")
    # The unit goes with the length it belongs to.
    messages = decode_fit(to_fit(pool(legs_of(4, metres, 20), metres, pool_length_unit="statute")))
    again = read_loaded(load_bytes(to_fit(pool(legs_of(4, metres, 20), metres, pool_length_unit="statute"))),
                        messages)
    assert (again.streams.pool is not None) == taken


def test_a_length_effort_prints_no_time() -> None:
    """Review C4."""
    effort = LengthEffort(1229.4, T0 + 52.0, 1423.6)
    text = f"{effort!r} {effort}"
    assert text == "LengthEffort(laid=True, race_clock=True) LengthEffort(laid=True, race_clock=True)"
    assert repr(LengthEffort(80.0, None, None)) == "LengthEffort(laid=False, race_clock=False)"
    assert LengthEffort(80.0, T0, 90.0) == LengthEffort(80.0, T0, 90.0)  # still compared by its values


# ================================================================ item 12: moving time is swim time (14 Dec)


def test_a_pool_swims_moving_time_is_its_swim_time() -> None:
    """Ákos, 14 Dec: as on Garmin's page and Strava, a pool swim's moving time leaves the rests at the wall
    out. TWO_HUNDRED: eight lengths of 20 s (160 s swum) and 30 s at the wall, 190 s on the timer."""
    activity = read(TWO_HUNDRED)
    found = efforts_of(activity)
    assert found.moving_s == 160
    # Everything that reads the moving time reads it: the longest time, and with it the pace (200 m in 160 s).
    ranked = {code: value for code, value, _ in ranked_efforts(found)}
    assert ranked["longest:moving_time"] == 160.0
    # What the file says stays its own (the "as recorded" numbers), and so do the seconds the load uses.
    assert (activity.summary.elapsed_s, activity.summary.timer_s) == (190.0, 190.0)
    assert prepare_activity(activity).seconds_active == 190
    # A length without its timer time counts its elapsed time (its own time, as the speed stream takes it).
    no_timer = efforts_of(read(replace(TWO_HUNDRED, lengths_without=("total_timer_time",))))
    assert no_timer.moving_s == 160


def test_moving_time_stays_todays_without_lengths_laid_on_the_clock() -> None:
    """A pool swim without lengths, whose lengths can't be laid on the clock, or his sport change away from
    swimming: the timer's seconds, the rests in (as before)."""
    assert efforts_of(read(replace(TWO_HUNDRED, lengths=False))).moving_s == 190
    unlaid = read(replace(TWO_HUNDRED, lengths_without=("start_time",)))
    assert unlaid.streams.pool is not None
    assert not is_laid(unlaid.streams.pool)
    assert efforts_of(unlaid).moving_s == 190
    assert efforts_of(replace(read(TWO_HUNDRED), sport_family="other")).moving_s == 190
    # Never more than the timer's seconds (190 here): lengths that took longer (8 x 40 s, 320 s, most of them
    # past the recording's end) are not counted beyond them.
    longer = PoolSwim(25.0, "metric", tuple(PoolLength(True, T0 + 40.0 * i, 40.0, 40.0) for i in range(8)))
    activity = read(TWO_HUNDRED)
    assert efforts_of(replace(activity, streams=replace(activity.streams, pool=longer))).moving_s == 190


def test_moving_time_moves_no_load() -> None:
    """Item 12 moves no load: the methods keep the seconds they used (the timer's for the time-based ones,
    the seconds swum for the swim pace). Pinned with the numbers of the code before item 12."""
    swim = pool(legs_of(8, 25.0, 20, rest_every=4, rest_s=30, heart_rate=150))
    ready = prepare_activity(read(swim))
    assert efforts_of(read(swim)).moving_s == 160
    none = compute_load(ready, thresholds_at(build_history(), ready.start), LoadSettings())
    assert (none.picked_method, none.picked_points) == (Method.FALLBACK, pytest.approx(190 / 3600 * 50))
    day = START - timedelta(days=1)
    hr = build_history((ThresholdEntry("athlete.resting_hr", 50.0, day),
                        ThresholdEntry("run.max_hr", 190.0, day),
                        ThresholdEntry("run.threshold_hr", 170.0, day)))
    by_hr = compute_load(ready, thresholds_at(hr, ready.start), LoadSettings())
    assert by_hr.picked_method is Method.HEART_RATE
    assert by_hr.picked_points == pytest.approx(HR_POINTS_BEFORE_ITEM_12, rel=1e-12)
    css = build_history((ThresholdEntry("swim.css", 1.25, day),))
    by_css = compute_load(ready, thresholds_at(css, ready.start), LoadSettings())
    assert (by_css.picked_method, by_css.picked_points) == (Method.SWIM_PACE, pytest.approx(160 / 3600 * 100))


# Worked out by the code before item 12 (``11e84f5`` and the fix round's items 1 to 11; NOTES.md).
HR_POINTS_BEFORE_ITEM_12 = 3.3430978015198862


# ================================================================ nothing prints a time


def test_a_pool_swim_prints_as_counts() -> None:
    activity = read(pool(legs_of(3, 22.86, 20, rest_every=2, rest_s=15), 22.86, pool_length_unit="statute"))
    swim = activity.streams.pool
    assert swim is not None
    assert repr(swim) == "PoolSwim(lengths=4, active=3)"
    assert repr(swim.lengths[0]) == "PoolLength(active=True)"
    assert "pool_lengths=4" in repr(activity.streams)
    texts = " ".join((repr(swim), repr(swim.lengths), f"{swim}", repr(activity), repr(activity.streams),
                      str(activity.streams)))
    for marker in (str(int(T0)), "20.0", "15.0", "22.86", "2026", "statute"):
        assert marker not in texts
    # Not even with broken parts.
    assert repr(PoolSwim(25.0, None, 7)) == "PoolSwim(lengths=-1, active=0)"  # type: ignore[arg-type]
