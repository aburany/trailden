"""A hike is read in whole stretches, their flat bits and short stops in the mean."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import numpy as np
import pytest

from trailden_engine.errors import EngineError
from trailden_engine.model import Activity
from trailden_engine.progress.answer import too_few, too_few_en
from trailden_engine.progress.markers import Marker, by_hand, markers_of, walking_cost
from trailden_engine.progress.settings import HIKE_CLIMB_HR, MarkerSettings, WholeRule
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


def read(activity: Activity, **rule: Any) -> Marker | None:
    return markers_of(activity, MarkerSettings(hike=WholeRule(**rule))).marker(HIKE_CLIMB_HR)


def why_not(activity: Activity) -> str | None:
    return markers_of(activity).reasons.get(HIKE_CLIMB_HR)


def test_a_hike_with_stops_and_flat_bits_is_read() -> None:
    marker = read(hike())
    assert marker is not None
    # 260 of 300 seconds walking, three quarters of them on the slope; the grade is taken over a minute, so
    # the corners between the two are rounded: a few percent at most.
    costs = walking_cost(np.asarray([0.14, 0.01]))
    by_hand = 260 / 300 * float(0.75 * costs[0] + 0.25 * costs[1])
    assert marker.output == pytest.approx(by_hand, rel=0.03)
    assert marker.heart_rate == pytest.approx(125.0)
    assert marker.conditions["hills"] == pytest.approx(0.75 * 0.14 + 0.25 * 0.01, abs=0.01)
    assert marker.minutes == 105.0  # 7200 s, 600 of them warm-up and 30 for the late heart: 21 of 300
    assert marker.noise == pytest.approx(math.sqrt(1 + 4 / 21))


def test_more_output_at_the_same_heart_rate_is_as_much_more() -> None:
    one, two = read(hike(1.0)), read(hike(1.05))
    assert one
    assert two
    assert two.value - one.value == pytest.approx(math.log(1.05), abs=0.01)


def test_a_steady_climb_is_its_cost_over_the_beats() -> None:
    steady = make_activity(sport="hiking", speed=np.full(5400, 1.0), heart_rate=np.full(5400, 130.0),
                           altitude=200.0 + 0.15 * np.arange(5400))
    marker = read(steady)
    assert marker
    cost = float(walking_cost(np.asarray([0.15]))[0])
    assert marker.value == pytest.approx(math.log(cost) - math.log(130.0 - 65.0), abs=1e-3)


@pytest.mark.parametrize(("walk", "why"), [
    (lambda: hike(stop_s=120), "no_steady_stretch"),  # two minutes of five standing: over a quarter
    (lambda: hike(up=0.03), "no_steady_stretch"),  # not uphill enough as a whole ...
    (lambda: hike(up=-0.10, start_m=1500.0), "no_steady_stretch"),  # ... nor when it goes down
    (lambda: hike(up=0.70, flat=0.70, start_m=0.0, seconds=2700), "no_steady_stretch"),  # a ladder
    (lambda: hike(seconds=1200), "no_steady_stretch"),  # one stretch after the warm-up, not two
    (lambda: hike(seconds=300), "no_steady_stretch"),
    (lambda: hike(start_m=2100.0), "too_high"),  # thin air
    (lambda: hike(beats=80.0), "no_steady_stretch"),  # hardly above the heart rate at rest: says nothing
])
def test_what_is_not_read(walk: Callable[[], Activity], why: str) -> None:
    assert why_not(hike()) is None
    assert why_not(walk()) == why


def test_two_stretches_are_enough() -> None:
    marker = read(hike(seconds=1290))
    assert marker is not None
    assert marker.minutes == 10.0


def test_nothing_late_in_a_long_hike() -> None:
    marker = read(hike(seconds=14400, up=0.08))
    assert marker is not None
    # The middle of a stretch by three hours: from 600 s on, 34 of 300 (the 35th would have it at 10,950 s).
    assert marker.minutes == 170.0


def test_stretches_that_say_nothing_are_left_out_and_the_others_read() -> None:
    marker = read(hike(beats=np.where(np.arange(7200) < 5400, 80.0, 125.0)))
    assert marker is not None
    assert marker.minutes == 25.0
    assert marker.heart_rate == pytest.approx(125.0, abs=3.0)


def test_a_gentle_hike_is_read_only_by_a_gentler_rule() -> None:
    s = MarkerSettings()
    gentle = MarkerSettings(climb_grade={**s.climb_grade, HIKE_CLIMB_HR: (0.03, 0.40)})
    assert why_not(hike(up=0.05)) == "no_steady_stretch"
    assert markers_of(hike(up=0.05), gentle).marker(HIKE_CLIMB_HR) is not None


def test_nothing_to_read_from() -> None:
    walk = hike()
    for gone in ("altitude", "heart_rate"):
        left = {k: v for k, v in walk.streams.channels.items() if k != gone}
        assert why_not(replace(walk, streams=replace(walk.streams, channels=left))) == f"no_{gone}"


def test_the_rule_is_in_the_version_and_survives_the_store() -> None:
    now = MarkerSettings()
    assert MarkerSettings.from_dict(now.to_dict()) == now
    assert MarkerSettings(hike=WholeRule(length_s=600)).version() != now.version()
    for wrong in ({"still": 1.0}, {"fewest": 0}, {"length_s": 0}, {"until_s": 600}):
        with pytest.raises(EngineError):
            WholeRule(**wrong)  # type: ignore[arg-type]


def test_too_few_hikes_says_it_is_the_uphill_that_is_missing() -> None:
    flat, none = markers_of(hike(up=0.0)), by_hand(markers_of(hike()).start, 60, "walk_hike")
    told = too_few_en("walk_hike", too_few([flat] * 13 + [none], "walk_hike"))
    assert "none of 14 can be compared. Most have no ten minutes that go uphill. It takes twelve" in told
    some = too_few_en("walk_hike", too_few([markers_of(hike()), *[flat] * 13], "walk_hike"))
    assert "Most of the others have no ten minutes that go uphill." in some
