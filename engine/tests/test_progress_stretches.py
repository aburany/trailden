"""The trial rule for climbs: whole stretches, their flat bits and short stops in the mean."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import numpy as np
import pytest

from trailden_engine.errors import EngineError
from trailden_engine.load import prepare_activity
from trailden_engine.model import Activity
from trailden_engine.progress.markers import Marker, markers_of, walking_cost
from trailden_engine.progress.settings import HIKE_CLIMB_HR, RIDE_CLIMB_HR, SWIM_PACE
from trailden_engine.progress.stretches import WholeRule, whole_climb
from trailden_engine.testing.arrays import make_activity


def hike(pace: float = 1.0, *, seconds: int = 7200, up: float = 0.14, flat: float = 0.01, stop_s: int = 40,
         beats: Any = 125.0, start_m: float = 300.0, **more: Any) -> Activity:
    """Uphill as hikes are: three minutes of slope, one nearly level, and a stop every five minutes."""
    at = np.arange(seconds)
    speed = np.where(at % 300 < stop_s, 0.0, pace)
    slope = np.where(at % 240 < 180, up, flat)
    heart = np.broadcast_to(beats, seconds).astype(float)
    return make_activity(sport="hiking", speed=speed, heart_rate=heart,
                         altitude=start_m + np.cumsum(speed * slope), **more)


def read(activity: Activity, rule: WholeRule | None = None, kind: str = HIKE_CLIMB_HR) -> Marker | None:
    return whole_climb(kind, activity, prepare_activity(activity), rule or WholeRule())


def test_a_hike_with_stops_and_flat_bits_is_read_where_todays_rule_reads_nothing() -> None:
    walk = hike()
    assert markers_of(walk).reasons == {HIKE_CLIMB_HR: "no_steady_stretch"}
    marker = read(walk)
    assert marker is not None
    # 260 of 300 seconds walking, three quarters of them on the slope; the grade is taken over a minute, so
    # the corners between the two are rounded: a few percent at most.
    costs = walking_cost(np.asarray([0.14, 0.01]))
    by_hand = 260 / 300 * float(0.75 * costs[0] + 0.25 * costs[1])
    assert marker.output == pytest.approx(by_hand, rel=0.03)
    assert marker.heart_rate == pytest.approx(125.0)
    assert marker.conditions["hills"] == pytest.approx(0.75 * 0.14 + 0.25 * 0.01, abs=0.01)
    assert marker.minutes == 100.0  # 7200 s, 600 of them warm-up and 30 for the late heart: ten of 600


def test_more_output_at_the_same_heart_rate_is_as_much_more_here_too() -> None:
    one, two = read(hike(1.0)), read(hike(1.05))
    assert one
    assert two
    assert two.value - one.value == pytest.approx(math.log(1.05), abs=0.01)


def test_a_steady_climb_says_the_same_under_both_rules() -> None:
    steady = make_activity(sport="hiking", speed=np.full(5400, 1.0), heart_rate=np.full(5400, 130.0),
                           altitude=200.0 + 0.15 * np.arange(5400))
    today, whole = markers_of(steady).marker(HIKE_CLIMB_HR), read(steady)
    assert today
    assert whole
    assert whole.value == pytest.approx(today.value, abs=1e-3)
    ride = make_activity(sport="cycling", speed=np.full(5400, 4.0), heart_rate=np.full(5400, 140.0),
                         altitude=200.0 + 0.06 * 4.0 * np.arange(5400))
    today, whole = markers_of(ride).marker(RIDE_CLIMB_HR), read(ride, kind=RIDE_CLIMB_HR)
    assert today
    assert whole
    assert whole.value == pytest.approx(today.value, abs=1e-3)


@pytest.mark.parametrize(("walk", "rule"), [
    (lambda: hike(stop_s=120), WholeRule()),  # two minutes of five standing: over a quarter
    (lambda: hike(up=0.03), WholeRule()),  # not uphill enough as a whole ...
    (lambda: hike(up=-0.10, start_m=1500.0), WholeRule(grade=-0.01)),  # ... nor when it goes down
    (lambda: hike(seconds=1500), WholeRule()),  # one stretch after the warm-up, not two
    (lambda: hike(seconds=300), WholeRule()),
    (lambda: hike(start_m=2100.0), WholeRule()),  # thin air
    (lambda: hike(beats=80.0), WholeRule()),  # hardly above the heart rate at rest: says nothing
])
def test_what_is_not_read(walk: Callable[[], Activity], rule: WholeRule) -> None:
    assert read(hike(), rule) is not None
    assert read(walk(), rule) is None


def test_stretches_that_say_nothing_are_left_out_and_the_others_read() -> None:
    marker = read(hike(beats=np.where(np.arange(7200) < 5400, 80.0, 125.0)))
    assert marker is not None
    assert marker.minutes == 20.0
    assert marker.heart_rate == pytest.approx(125.0, abs=3.0)


def test_a_gentler_rule_reads_the_gentler_hike() -> None:
    assert read(hike(up=0.05), WholeRule()) is None
    assert read(hike(up=0.05), WholeRule(grade=0.03)) is not None


def test_nothing_to_read_from() -> None:
    walk = hike()
    for gone in ("altitude", "heart_rate"):
        left = {k: v for k, v in walk.streams.channels.items() if k != gone}
        assert read(replace(walk, streams=replace(walk.streams, channels=left))) is None
    with pytest.raises(EngineError):
        read(walk, kind=SWIM_PACE)
    with pytest.raises(EngineError):
        WholeRule(still=1.0)
