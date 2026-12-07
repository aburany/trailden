"""The route line of one workout (``trailden_engine.display.route``).

Every activity is made up, built from arrays: a place is so many metres east and north of a made-up origin.
What a line kept is told by the **seconds** of its points, worked out by hand from the shape.

**No assert here mentions a position, an activity or a stored dict** (see ``display_helpers``): pytest
prints the values of everything named inside a failed ``assert``, also the arguments of a call. A check is
worked out into a local first (a bool, a count, metres, seconds), and the local is asserted.
"""

from __future__ import annotations

import json
import math
import random
import time

import numpy as np
import pytest
from display_helpers import (
    ORIGIN,
    furthest_from,
    joined,
    kept_are_recorded,
    kinds_of,
    longest_step_deg,
    outdoor,
    place,
    refused,
    same,
    seconds_of,
)

from trailden_engine.display import ActivityRoute, RouteLine, RouteSegment, RouteSettings, route_of
from trailden_engine.display.route import (
    COUNT_IMPOSSIBLE,
    COUNT_JUMPED,
    COUNT_OVER_LIMIT,
    COUNT_POSITIONS,
    COUNT_SINGLE,
    CUT_TOP_SPEED_MPS,
    DECIMALS,
    KIND_CUT,
    KIND_ROUTE,
    pieces_of,
)
from trailden_engine.errors import ErrorCode, Stage
from trailden_engine.geo import EARTH_RADIUS_M
from trailden_engine.load import prepare_activity
from trailden_engine.model import Activity, PauseSource, RawTrack
from trailden_engine.pipeline import read_activity
from trailden_engine.resample import to_1hz
from trailden_engine.testing.arrays import active_of, make_activity
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit, to_gpx, to_tcx
from trailden_engine.version import ENGINE_VERSION

T600 = np.arange(600, dtype=np.float64)
ZERO600 = np.zeros(600)


def stored(route: ActivityRoute) -> ActivityRoute:
    """The route as the storage part gets it back: through strict JSON text."""
    return ActivityRoute.from_dict(json.loads(json.dumps(route.to_dict(), allow_nan=False)))


# ---------------------------------------------------------------- known answers: the shapes


def test_a_straight_line_becomes_its_two_ends() -> None:
    activity = outdoor(3.0 * T600, ZERO600)  # 600 s due east at 3 m/s
    route = route_of(activity)
    assert route.has_route
    assert seconds_of(route.detail) == [(0, 599)]
    assert kinds_of(route.detail) == [KIND_ROUTE]
    assert route.detail is not None
    assert route.overview is not None
    assert route.detail.tolerance_m == 3.0
    assert route.overview.tolerance_m == 25.0
    assert [len(segment) for segment in route.overview.segments] == [2]
    assert route.overview.segments[0].seconds is None  # only the detail line says when
    assert route.counts == {COUNT_POSITIONS: 600}
    assert (route.family, route.indoor, route.seconds) == ("run", False, 600)
    recorded = kept_are_recorded(activity, route)
    assert recorded


def test_an_l_becomes_its_three_corners() -> None:
    # 300 s east, then north: the corner is second 300.
    activity = outdoor(3.0 * np.minimum(T600, 300.0), 3.0 * np.maximum(T600 - 300.0, 0.0))
    route = route_of(activity)
    assert seconds_of(route.detail) == [(0, 300, 599)]
    assert route.overview is not None
    assert [len(segment) for segment in route.overview.segments] == [3]
    recorded = kept_are_recorded(activity, route)
    assert recorded


def test_a_circle_stays_within_the_tolerance_everywhere() -> None:
    # A circle of 200 m radius at 4 m/s, a lap and a quarter: no point is a corner.
    angle = 4.0 * np.arange(400.0) / 200.0
    east, north = 200.0 * np.cos(angle), 200.0 * np.sin(angle)
    activity = outdoor(east, north)
    lat, lon = place(east, north)
    route = route_of(activity)
    assert route.detail is not None
    assert route.overview is not None
    # Within the tolerance, plus the 0.08 m a rounded point can be off (the two flat sheets differ a hair).
    far_detail, far_overview = furthest_from(route.detail, lat, lon), furthest_from(route.overview, lat, lon)
    assert far_detail <= 3.0 + 0.1
    assert far_overview <= 25.0 + 0.1
    assert far_detail > 1.0  # and it did cut the corners it was allowed to
    assert 18 <= route.detail.points < 60  # a chord may span 20 degrees of the circle at 3 m
    assert 6 <= route.overview.points < route.detail.points / 2
    recorded = kept_are_recorded(activity, route)
    assert recorded


def test_the_bounding_box_is_the_whole_line_not_the_kept_points() -> None:
    # A wide arc: its top is no corner, so the simplified line may not hold the northernmost point.
    angle = np.linspace(0.2, math.pi - 0.2, 600)
    east, north = -1000.0 * np.cos(angle), 1000.0 * np.sin(angle)  # 2.7 km in 600 s
    route = route_of(outdoor(east, north))
    lat, lon = place(east, north)
    box = route.bbox
    assert box is not None
    expected = (round(float(lat.min()), DECIMALS), round(float(lon.min()), DECIMALS),
                round(float(lat.max()), DECIMALS), round(float(lon.max()), DECIMALS))
    is_the_whole_line = same(box, expected)
    assert is_the_whole_line
    has_height, has_width = box[0] < box[2], box[1] < box[3]
    assert has_height
    assert has_width


# ---------------------------------------------------------------- what breaks the line


def test_a_pause_splits_the_line() -> None:
    # 300 s running, the timer stopped for 60 s (carried 500 m north meanwhile), 300 s running.
    parts = [(300, 3.0), (60, None), (300, 3.0)]
    east = joined([3.0 * np.arange(300.0), np.full(60, 900.0), 900.0 + 3.0 * np.arange(300.0)])
    north = joined([np.zeros(300), np.full(60, 250.0), np.full(300, 500.0)])
    activity = outdoor(east, north, active=active_of(parts))
    route = route_of(activity)
    assert seconds_of(route.detail) == [(0, 299), (360, 659)]
    assert kinds_of(route.detail) == [KIND_ROUTE, KIND_ROUTE]
    assert route.overview is not None
    assert len(route.overview.segments) == 2
    assert route.counts == {COUNT_POSITIONS: 600}


def test_a_pause_splits_the_line_even_when_nothing_moved() -> None:
    parts = [(300, 3.0), (5, None), (300, 3.0)]
    east = joined([3.0 * np.arange(300.0), np.full(5, 897.0), 897.0 + 3.0 * np.arange(300.0)])
    route = route_of(outdoor(east, np.zeros(605), active=active_of(parts)))
    assert seconds_of(route.detail) == [(0, 299), (305, 604)]


def test_a_long_gap_in_the_positions_splits_the_line_and_a_short_one_does_not() -> None:
    east = 3.0 * T600
    long_gap = east.copy()
    long_gap[200:240] = np.nan  # 40 s without a position, running on: the two ends are 123 m apart
    route = route_of(outdoor(long_gap, ZERO600))
    assert seconds_of(route.detail) == [(0, 199), (240, 599)]
    short_gap = east.copy()
    short_gap[200:220] = np.nan  # 20 s: missing data, bridged as the 1 Hz grid itself bridges it
    route = route_of(outdoor(short_gap, ZERO600))
    assert seconds_of(route.detail) == [(0, 599)]
    assert route.counts == {COUNT_POSITIONS: 580}


def test_a_long_gap_is_bridged_when_its_ends_are_close() -> None:
    # Standing still for 40 s while the watch writes no position (smart recording), then on: 3 m apart.
    east = joined([3.0 * np.arange(200.0), np.full(40, np.nan), 600.0 + 3.0 * np.arange(360.0)])
    activity = outdoor(east, ZERO600)
    bridged = route_of(activity)
    assert seconds_of(bridged.detail) == [(0, 599)]
    # With the width set to nothing, any hole of more than 30 s breaks the line.
    strict = route_of(activity, RouteSettings(max_gap_m=0.0))
    assert seconds_of(strict.detail) == [(0, 199), (240, 599)]


def test_a_single_fix_between_two_pauses_is_dropped() -> None:
    parts = [(300, 3.0), (60, None), (1, 3.0), (60, None), (300, 3.0)]
    route = route_of(outdoor(3.0 * np.arange(721.0), np.zeros(721), active=active_of(parts)))
    assert seconds_of(route.detail) == [(0, 299), (421, 720)]
    assert route.counts == {COUNT_POSITIONS: 601, COUNT_SINGLE: 1}


@pytest.mark.parametrize("fmt", ["fit", "gpx", "tcx"])
def test_a_file_with_a_pause_gives_two_straight_segments(fmt: str) -> None:
    # Through the real readers: 600 s north, the timer stopped for 120 s, 600 s north, a fix every 3 s.
    # The grid's last second before the pause (600) and its very last one (1320) are no timer seconds.
    scenario = Scenario((Leg(600, 3.0), Pause(120), Leg(600, 3.0)), record_every_s=3)
    activity = read_activity({"fit": to_fit, "gpx": to_gpx, "tcx": to_tcx}[fmt](scenario))
    route = route_of(activity)
    assert seconds_of(route.detail) == [(0, 599), (720, 1319)]
    assert kinds_of(route.detail) == [KIND_ROUTE, KIND_ROUTE]
    assert route.counts == {COUNT_POSITIONS: 1200}
    recorded = kept_are_recorded(activity, route)
    assert recorded
    box = route.bbox
    assert box is not None
    no_width = box[1] == box[3]  # due north
    height = box[2] - box[0]
    assert no_width
    assert 0.03 < height < 0.035  # 3.6 km is 0.0324 degrees of latitude


# ---------------------------------------------------------------- jumps


def test_a_stray_point_is_left_out_and_the_line_goes_on() -> None:
    north = ZERO600.copy()
    north[300] = 500.0  # one fix 500 m off
    route = route_of(outdoor(3.0 * T600, north))
    assert seconds_of(route.detail) == [(0, 599)]
    assert route.counts == {COUNT_POSITIONS: 600, COUNT_JUMPED: 1}
    north[301] = 505.0  # two in a row, near each other: still nowhere the runner can have been
    route = route_of(outdoor(3.0 * T600, north))
    assert seconds_of(route.detail) == [(0, 599)]
    assert route.counts == {COUNT_POSITIONS: 600, COUNT_JUMPED: 2}


def test_a_bad_first_fix_is_dropped() -> None:
    north = ZERO600.copy()
    north[0] = 2000.0  # the GPS had not found itself yet
    route = route_of(outdoor(3.0 * T600, north))
    assert seconds_of(route.detail) == [(1, 599)]
    assert route.counts == {COUNT_POSITIONS: 600, COUNT_SINGLE: 1}


def test_a_gps_that_moves_for_good_starts_a_new_line() -> None:
    north = np.where(T600 < 300, 0.0, 5000.0)  # from second 300 on, everything is 5 km further north
    route = route_of(outdoor(3.0 * T600, north))
    assert seconds_of(route.detail) == [(0, 299), (300, 599)]
    assert route.counts == {COUNT_POSITIONS: 600}  # nothing is lost: both lines are whole


def fast_stretch(seconds: int) -> np.ndarray:
    """A run at 2.9 m/s with ``seconds`` at 13 m/s from second 100 on: metres east at each second. The
    speed stream says 3 m/s throughout (a foot pod), so the cleaning sees nothing."""
    speed = np.full(600, 2.9)
    speed[99:99 + seconds] = 13.0  # the step from second 99 to 100 is the first fast one
    east: np.ndarray = np.concatenate(([0.0], np.cumsum(speed)[:-1]))
    return east


def test_a_short_fast_stretch_is_left_out_and_bridged() -> None:
    # 10 s at 13 m/s (a run's top speed is 9). The points of the stretch cannot be reached. Normal point m
    # after it is 130 + 2.9 m metres and 10 + m seconds from second 99: reachable from m = 7 (150.3 m in
    # 17 s; m = 6 is 147.4 m in 16 s, 3.4 m too far). So 10 fast points and 6 normal ones are left out.
    route = route_of(outdoor(fast_stretch(10), ZERO600))
    assert seconds_of(route.detail) == [(0, 599)]
    assert route.counts == {COUNT_POSITIONS: 600, COUNT_JUMPED: 16}


def test_a_longer_fast_stretch_breaks_the_line_where_it_cannot_be_bridged() -> None:
    # 25 s at 13 m/s. From second 99 nothing can be reached within 30 s, so the line ends there and a new
    # one is tried from each fast point in turn. From fast point i (18 fast seconds still ahead when
    # i = 7), normal point m is 13 * 18 + 2.9 m metres and 18 + m seconds away: m = 12 is 268.8 m in 30 s
    # (270 m allowed). From fast point 6 it would take 32 s: too long. So the new line starts at second
    # 106 and goes on at second 136. Left out: fast points 1-6 and 8-25, and 11 normal points.
    route = route_of(outdoor(fast_stretch(25), ZERO600))
    assert seconds_of(route.detail) == [(0, 99), (106, 599)]
    assert route.counts == {COUNT_POSITIONS: 600, COUNT_JUMPED: 35}


def test_impossible_positions_are_no_positions() -> None:
    lat, lon = place(3.0 * T600, ZERO600)
    lat[100:103], lon[100:103] = 0.0, 0.0  # a GPS that reports (0, 0)
    lat[200] = 95.0  # no such latitude
    lon[210] = 200.0  # no such longitude
    activity = make_activity(sport="running", lat=lat, lon=lon, speed=np.full(600, 3.0))
    route = route_of(activity)
    assert seconds_of(route.detail) == [(0, 599)]
    assert route.counts == {COUNT_POSITIONS: 595, COUNT_IMPOSSIBLE: 5}
    nowhere = make_activity(sport="running", lat=np.zeros(600), lon=np.zeros(600), speed=np.full(600, 3.0))
    route = route_of(nowhere)
    assert not route.has_route
    assert route.counts == {COUNT_POSITIONS: 0, COUNT_IMPOSSIBLE: 600}


# ---------------------------------------------------------------- cut stretches


def drive_home() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A run of 300 s east at 3 m/s, then 100 s north at 20 m/s with the watch still running (a car)."""
    speed = joined([np.full(300, 3.0), np.full(100, 20.0)])
    along = np.concatenate(([0.0], np.cumsum(speed)[:-1]))
    east = np.minimum(along, 900.0)
    north = np.maximum(along - 900.0, 0.0)
    return east, north, speed


def test_a_car_drive_is_its_own_marked_segment() -> None:
    east, north, speed = drive_home()
    activity = outdoor(east, north, speed=speed)
    prepared = prepare_activity(activity)
    cut_speed = prepared.seconds_cut
    assert cut_speed == 100  # step 5a cut the drive out of the training time
    route = route_of(activity, prepared=prepared)
    # The step from second 299 to 300 was still run; the drive is the steps from second 300 on. The two
    # segments share the point of second 300, so a dimmed line meets the solid one.
    assert seconds_of(route.detail) == [(0, 300), (300, 399)]
    assert kinds_of(route.detail) == [KIND_ROUTE, KIND_CUT]
    assert kinds_of(route.overview) == [KIND_ROUTE, KIND_CUT]
    # The box is the run's: the drive went 2 km north of it.
    lat, _ = place(east, north)
    box = route.bbox
    assert box is not None
    ends_at_the_run = same(box[2], round(float(lat[300]), DECIMALS))
    leaves_the_drive_out = bool(box[2] < lat[399] - 0.01)
    assert ends_at_the_run
    assert leaves_the_drive_out
    assert route.counts == {COUNT_POSITIONS: 400}


def test_a_cut_stretch_can_be_left_out() -> None:
    east, north, speed = drive_home()
    route = route_of(outdoor(east, north, speed=speed), RouteSettings(keep_cut=False))
    assert seconds_of(route.detail) == [(0, 300)]
    assert kinds_of(route.detail) == [KIND_ROUTE]
    assert route.counts == {COUNT_POSITIONS: 400, COUNT_SINGLE: 99}


def test_a_drive_in_the_middle_gives_three_segments() -> None:
    speed = joined([np.full(300, 3.0), np.full(60, 20.0), np.full(300, 3.0)])
    east = np.concatenate(([0.0], np.cumsum(speed)[:-1]))
    activity = outdoor(east, np.zeros(660), speed=speed)
    route = route_of(activity)
    assert seconds_of(route.detail) == [(0, 300), (300, 360), (360, 659)]
    assert kinds_of(route.detail) == [KIND_ROUTE, KIND_CUT, KIND_ROUTE]
    without = route_of(activity, RouteSettings(keep_cut=False))
    assert seconds_of(without.detail) == [(0, 300), (360, 659)]


def test_a_car_is_not_a_jump_but_a_wild_point_in_it_is() -> None:
    east, north, speed = drive_home()
    north[350] += 5000.0  # 5 km in a second: faster than anything recorded
    assert CUT_TOP_SPEED_MPS == 70.0
    route = route_of(outdoor(east, north, speed=speed))
    assert seconds_of(route.detail) == [(0, 300), (300, 399)]
    assert route.counts == {COUNT_POSITIONS: 400, COUNT_JUMPED: 1}


def test_a_lift_on_a_hike_is_a_cut_segment() -> None:
    # 300 s walking, 120 s on a gondola (1.5 m of height a second), 300 s walking.
    speed = joined([np.full(300, 1.2), np.full(120, 3.0), np.full(300, 1.2)])
    altitude = 1000.0 + np.concatenate(([0.0], np.cumsum(joined(
        [np.zeros(300), np.full(120, 1.5), np.zeros(300)]))[:-1]))
    east = np.concatenate(([0.0], np.cumsum(speed)[:-1]))
    activity = outdoor(east, np.zeros(720), sport="hiking", speed=speed, altitude=altitude)
    prepared = prepare_activity(activity)
    cut_speed, cut_climb = prepared.seconds_cut, prepared.seconds_cut_climb
    assert cut_speed == 0
    assert 120 <= cut_climb <= 140  # found on altitude smoothed over 15 s, so a little more than 120
    route = route_of(activity, prepared=prepared)
    assert kinds_of(route.detail) == [KIND_ROUTE, KIND_CUT, KIND_ROUTE]
    before, lift, after = seconds_of(route.detail)
    assert before[0] == 0
    assert after[-1] == 719
    assert before[-1] == lift[0]  # the segments meet
    assert lift[-1] == after[0]
    assert abs(lift[0] - 300) <= 10  # the lift is found on smoothed altitude: its ends are near, not exact
    assert abs(lift[-1] - 420) <= 10


# ---------------------------------------------------------------- the date line


def date_line_ride(step_s: int, eastward: bool = True) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A ride of 600 s at 8 m/s along a parallel that crosses 180° half way, recorded every ``step_s``
    seconds: times, latitudes and longitudes as a file has them (longitudes inside -180..180)."""
    t = np.arange(0.0, 601.0, step_s)
    lat = np.full(t.shape[0], -17.0)  # made up
    per_metre = math.degrees(1.0 / (EARTH_RADIUS_M * math.cos(math.radians(-17.0))))
    offset = 8.0 * (t - 301.0) * per_metre  # 301: no sample sits on the line itself
    lon = 180.0 + (offset if eastward else -offset)
    return t, lat, (lon + 180.0) % 360.0 - 180.0


def from_samples(t: np.ndarray, lat: np.ndarray, lon: np.ndarray) -> Activity:
    """The samples put on the 1 Hz grid by the engine's own resampler, as an activity."""
    streams = to_1hz(RawTrack(t=1_800_000_000.0 + t, channels={"lat": lat, "lon": lon},
                              active=((1_800_000_000.0, 1_800_000_600.0),), pause_source=PauseSource.NONE))
    return make_activity(sport="cycling", active=streams.active, lat=streams.channels["lat"],
                         lon=streams.channels["lon"], speed=np.full(len(streams), 8.0))


def test_crossing_the_date_line_does_not_wrap_the_map() -> None:
    activity = from_samples(*date_line_ride(1))
    lon = activity.streams.channels["lon"]
    holds_both_sides = bool(np.nanmin(lon) < -179.9 and np.nanmax(lon) > 179.9)
    assert holds_both_sides  # the recording does hold both sides of the line
    route = route_of(activity)
    assert seconds_of(route.detail) == [(0, 599)]
    assert route.counts == {COUNT_POSITIONS: 600}
    step = longest_step_deg(route.detail)
    assert step < 0.1  # 4.8 km is 0.045 degrees there: no jump of 360
    box = route.bbox
    assert box is not None
    carries_on_past_180, width = box[1] < 180.0 < box[3], box[3] - box[1]
    assert carries_on_past_180
    assert width < 0.1
    recorded = kept_are_recorded(activity, route)
    assert recorded


def test_crossing_the_date_line_westward_goes_below_minus_180() -> None:
    activity = from_samples(*date_line_ride(1, eastward=False))
    route = route_of(activity)
    assert seconds_of(route.detail) == [(0, 599)]
    step = longest_step_deg(route.detail)
    assert step < 0.1
    box = route.bbox
    assert box is not None
    goes_below_minus_180 = box[1] < -180.0 < box[3]  # it started just east of the line
    assert goes_below_minus_180
    assert route.detail is not None
    went_west = route.detail.segments[0].lon[-1] < route.detail.segments[0].lon[0]
    assert went_west


def test_a_sparse_recording_across_the_date_line_loses_only_the_made_up_points() -> None:
    # A fix every 5 s. Between the fix before the line and the one after it, the 1 Hz grid fills in four
    # seconds in a straight line of longitude: the long way round, through the middle of the world.
    activity = from_samples(*date_line_ride(5))
    lon = activity.streams.channels["lon"]
    filled_in = int((np.abs(lon) < 170.0).sum())
    assert filled_in == 4  # the made-up points really are there
    route = route_of(activity)
    assert seconds_of(route.detail) == [(0, 599)]
    assert route.counts == {COUNT_POSITIONS: 600, COUNT_JUMPED: 4}
    step = longest_step_deg(route.detail)
    assert step < 0.1
    box = route.bbox
    assert box is not None
    carries_on_past_180, width = box[1] < 180.0 < box[3], box[3] - box[1]
    assert carries_on_past_180
    assert width < 0.1


# ---------------------------------------------------------------- no route


def test_no_position_is_no_route_not_an_error() -> None:
    indoor = make_activity(sport="cycling", sub_sport="indoor_cycling", power=np.full(600, 200.0),
                           has_gps=False)
    pool = make_activity(sport="swimming", sub_sport="lap_swimming", speed=np.full(600, 1.0), has_gps=False)
    for activity in (indoor, pool):
        route = route_of(activity)
        assert not route.has_route
        nothing = route.detail is None and route.overview is None and route.bbox is None
        assert nothing
        assert route.counts == {}
        assert route.indoor
        assert route.seconds == 600
        assert route.to_dict()["detail"] is None
        comes_back = same(stored(route), route)
        assert comes_back


def test_half_a_position_or_none_that_is_a_number_is_no_route() -> None:
    lat, lon = place(3.0 * T600, ZERO600)
    only_lat = make_activity(sport="running", lat=lat, speed=np.full(600, 3.0))
    route = route_of(only_lat)
    assert not route.has_route
    assert route.counts == {}
    blank = make_activity(sport="running", lat=np.full(600, np.nan), lon=np.full(600, np.nan),
                          speed=np.full(600, 3.0))
    route = route_of(blank)
    assert not route.has_route
    assert route.counts == {COUNT_POSITIONS: 0}
    one_fix = np.full(600, np.nan)
    one_fix[10] = 1.0
    single = make_activity(sport="running", lat=lat + 0 * one_fix, lon=lon + 0 * one_fix,
                           speed=np.full(600, 3.0))
    route = route_of(single)
    assert not route.has_route
    assert route.counts == {COUNT_POSITIONS: 1, COUNT_SINGLE: 1}
    route = route_of(make_activity(sport="running", seconds=0))
    assert not route.has_route


def test_an_indoor_activity_with_positions_has_a_route_and_says_it_is_indoors() -> None:
    lat, lon = place(8.0 * T600, ZERO600)
    virtual = make_activity(sport="cycling", sub_sport="virtual_activity", lat=lat, lon=lon,
                            speed=np.full(600, 8.0))
    route = route_of(virtual)
    assert route.has_route
    assert route.indoor  # a heatmap leaves it out


# ---------------------------------------------------------------- the result


def winding() -> tuple[np.ndarray, np.ndarray]:
    """A made-up winding run of an hour with GPS wobble: metres east and north."""
    rng = np.random.default_rng(7)
    heading = np.cumsum(rng.normal(0.0, 0.08, 3600))
    east = np.cumsum(3.0 * np.cos(heading)) + rng.normal(0.0, 0.6, 3600)
    north = np.cumsum(3.0 * np.sin(heading)) + rng.normal(0.0, 0.6, 3600)
    return east, north


def test_the_same_activity_gives_the_same_route() -> None:
    east, north = winding()
    first = route_of(outdoor(east, north))
    second = route_of(outdoor(east.copy(), north.copy()))
    equal = same(first, second)
    same_text = same(json.dumps(first.to_dict(), sort_keys=True),
                     json.dumps(second.to_dict(), sort_keys=True))
    assert equal
    assert same_text


def test_a_winding_run_is_within_the_tolerance_and_much_smaller() -> None:
    east, north = winding()
    activity = outdoor(east, north)
    lat, lon = place(east, north)
    route = route_of(activity)
    assert route.detail is not None
    assert route.overview is not None
    assert seconds_of(route.detail)[0][0] == 0
    assert seconds_of(route.detail)[0][-1] == 3599
    far_detail, far_overview = furthest_from(route.detail, lat, lon), furthest_from(route.overview, lat, lon)
    assert far_detail <= 3.0 + 0.1
    assert far_overview <= 25.0 + 0.1
    assert route.overview.points < route.detail.points < 3600 / 4
    recorded = kept_are_recorded(activity, route)
    assert recorded
    # The overview's points are among the detail's.
    detail = set(zip(route.detail.segments[0].lat, route.detail.segments[0].lon, strict=True))
    overview = set(zip(route.overview.segments[0].lat, route.overview.segments[0].lon, strict=True))
    among = overview <= detail
    assert among


def test_a_route_goes_through_strict_json_and_back() -> None:
    east, north, speed = drive_home()
    route = route_of(outdoor(east, north, speed=speed))
    data = route.to_dict()
    text = json.dumps(data, allow_nan=False)
    comes_back = same(ActivityRoute.from_dict(json.loads(text)), route)
    assert comes_back
    # Only names, seconds and kinds are looked at inside an assert: never the dict with its places.
    keys, line_keys = set(data), set(data["detail"])
    detail_keys, overview_keys = set(data["detail"]["segments"][0]), set(data["overview"]["segments"][0])
    assert keys == {"family", "indoor", "seconds", "detail", "overview", "bbox", "counts", "engine_version",
                    "settings_version"}
    assert line_keys == {"tolerance_m", "segments"}
    assert detail_keys == {"kind", "lat", "lon", "t"}
    assert overview_keys == {"kind", "lat", "lon"}
    seconds = data["detail"]["segments"][0]["t"]
    kinds = [segment["kind"] for segment in data["detail"]["segments"]]
    versions = (data["engine_version"], data["settings_version"])
    assert seconds == [0, 300]
    assert kinds == ["route", "cut"]
    assert versions == (ENGINE_VERSION, RouteSettings().version())
    # Six decimals and no more: the text of a coordinate is never longer than that.
    longest = max(len(repr(value).split(".")[1]) for segment in data["detail"]["segments"]
                  for value in (*segment["lat"], *segment["lon"]))
    assert longest <= DECIMALS


def test_coordinates_come_as_geojson_wants_them() -> None:
    route = route_of(outdoor(3.0 * T600, ZERO600))
    assert route.detail is not None
    segment = route.detail.segments[0]
    pairs = segment.coordinates()
    count = len(pairs)
    in_order = same(pairs, [[segment.lon[0], segment.lat[0]], [segment.lon[1], segment.lat[1]]])
    longitude_first = abs(pairs[0][0] - ORIGIN[1]) < 1e-6 and abs(pairs[0][1] - ORIGIN[0]) < 1e-6
    assert count == 2
    assert in_order
    assert longitude_first


def test_a_route_prints_as_counts_never_as_places() -> None:
    east, north, speed = drive_home()
    route = route_of(outdoor(east, north, speed=speed))
    assert route.detail is not None
    assert repr(route) == (
        "ActivityRoute(family='run', indoor=False, seconds=400, "
        "detail=RouteLine(tolerance_m=3.0, segments=2, points=4), "
        "overview=RouteLine(tolerance_m=25.0, segments=2, points=4), bbox=set, counts={'positions': 400})")
    assert str(route) == repr(route)
    assert repr(route.detail.segments[1]) == "RouteSegment(kind='cut', points=2)"
    assert f"{route.detail}" == "RouteLine(tolerance_m=3.0, segments=2, points=4)"
    shown = repr(route_of(make_activity(sport="running", seconds=10)))
    assert "bbox=None" in shown


def test_settings_have_a_version_and_refuse_nonsense() -> None:
    default = RouteSettings()
    assert (default.detail_m, default.overview_m, default.max_gap_s, default.max_gap_m, default.keep_cut,
            default.detail_points, default.overview_points) == (3.0, 25.0, 30, 100.0, True, 20_000, 2_000)
    version = default.version()
    assert version.startswith(f"{ENGINE_VERSION}+")
    assert len(version) <= 32
    assert RouteSettings.from_dict(json.loads(json.dumps(default.to_dict()))) == default
    others = [RouteSettings(detail_m=2.0), RouteSettings(overview_m=50.0), RouteSettings(max_gap_s=60),
              RouteSettings(max_gap_m=50.0), RouteSettings(keep_cut=False),
              RouteSettings(detail_points=1000), RouteSettings(overview_points=500)]
    assert len({version, *(other.version() for other in others)}) == 8
    made = route_of(outdoor(3.0 * T600, ZERO600), others[0])
    assert made.settings_version == others[0].version()
    for bad in ({"detail_m": -1.0}, {"overview_m": math.nan}, {"max_gap_s": 0}, {"max_gap_s": 2.5},
                {"max_gap_m": -1.0}, {"keep_cut": 1}, {"detail_points": 1}, {"overview_points": True}):
        refused(lambda bad=bad: RouteSettings(**bad), Stage.ROUTE)  # type: ignore[arg-type]
    refused(lambda: RouteSettings.from_dict({"detail_m": 3.0}), Stage.ROUTE)


def test_a_line_never_holds_more_points_than_it_may() -> None:
    angle = 4.0 * np.arange(400.0) / 200.0
    east, north = 200.0 * np.cos(angle), 200.0 * np.sin(angle)
    lat, lon = place(east, north)
    route = route_of(outdoor(east, north), RouteSettings(detail_points=8))
    assert route.detail is not None
    assert route.overview is not None
    assert route.detail.points <= 8
    assert route.detail.tolerance_m in (6.0, 12.0, 24.0, 48.0, 96.0)  # doubled until it fitted, and said so
    far = furthest_from(route.detail, lat, lon)
    assert far <= route.detail.tolerance_m + 0.1
    assert route.overview.tolerance_m == 25.0  # the overview had room
    # More pieces than a line may hold points: there is no such line, and that is not an error.
    parts = [(300, 3.0), (60, None), (300, 3.0)]
    paused = outdoor(3.0 * np.arange(660.0), np.zeros(660), active=active_of(parts))
    none = route_of(paused, RouteSettings(overview_points=3))
    assert not none.has_route
    assert none.counts == {COUNT_POSITIONS: 600, COUNT_OVER_LIMIT: 1}
    fits = route_of(paused, RouteSettings(overview_points=4))
    assert fits.has_route


def test_bad_arguments_and_bad_stored_routes_are_refused_without_a_value() -> None:
    activity = outdoor(3.0 * T600, ZERO600)
    other = prepare_activity(outdoor(3.0 * np.arange(500.0), np.zeros(500)))
    hike = prepare_activity(outdoor(3.0 * T600, ZERO600, sport="hiking"))
    refused(lambda: route_of(None), Stage.ROUTE)  # type: ignore[arg-type]
    refused(lambda: route_of(activity, {"detail_m": 3.0}), Stage.ROUTE)  # type: ignore[arg-type]
    refused(lambda: route_of(activity, prepared=other), Stage.ROUTE)  # another activity's
    refused(lambda: route_of(activity, prepared=hike), Stage.ROUTE)  # another sport's
    good = route_of(activity).to_dict()
    for broken in (
        {**good, "family": "flying"},
        {**good, "seconds": -1},
        {**good, "bbox": None},  # a line without a box
        {**good, "bbox": [good["bbox"][2] + 1.0, *good["bbox"][1:]]},  # south above north
        {**good, "bbox": [*good["bbox"], 0.0]},  # five numbers
        {**good, "overview": None},
        {**good, "counts": {"positions": 1.5}},
        {**good, "detail": {**good["detail"], "segments": []}},
        {**good, "detail": {"tolerance_m": 3.0, "segments": [{"kind": "route", "lat": [1.0], "lon": [1.0]}]}},
        {**good, "detail": {"tolerance_m": 3.0, "segments": [
            {"kind": "road", "lat": [1.0, 2.0], "lon": [1.0, 2.0]}]}},
        {**good, "detail": {"tolerance_m": 3.0, "segments": [
            {"kind": "route", "lat": [1.0, 91.0], "lon": [1.0, 2.0]}]}},
        {**good, "detail": {"tolerance_m": 3.0, "segments": [
            {"kind": "route", "lat": [1.0, 2.0], "lon": [1.0, 2.0], "t": [5, 5]}]}},
        {**good, "detail": {"tolerance_m": 3.0, "segments": [
            {"kind": "route", "lat": [1.0, "2.0"], "lon": [1.0, 2.0]}]}},
        {key: value for key, value in good.items() if key != "settings_version"},
        [],
    ):
        refused(lambda broken=broken: ActivityRoute.from_dict(broken), Stage.ROUTE)  # type: ignore[arg-type]
    refused(lambda: RouteSegment(KIND_ROUTE, (1.0,), (1.0,)), Stage.ROUTE)
    refused(lambda: RouteSegment(KIND_ROUTE, (1.0, 2.0), (1.0, math.nan)), Stage.ROUTE)
    refused(lambda: RouteLine(3.0, ()), Stage.ROUTE)


def test_an_unexpected_failure_leaves_as_an_internal_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise ValueError("a library's message, which could quote a place")

    monkeypatch.setattr("trailden_engine.display.route.simplify", broken)
    error = refused(lambda: route_of(outdoor(3.0 * T600, ZERO600)), Stage.ROUTE, ErrorCode.INTERNAL)
    assert error.cause_type == "ValueError"


# ---------------------------------------------------------------- the walk, against a plain one


def plain_metres(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> float:
    """The distance between two places, written another way than the engine's (the atan2 form)."""
    phi_a, phi_b = math.radians(lat_a), math.radians(lat_b)
    half_lat, half_lon = (phi_b - phi_a) / 2.0, math.radians(lon_b - lon_a) / 2.0
    a = math.sin(half_lat) ** 2 + math.cos(phi_a) * math.cos(phi_b) * math.sin(half_lon) ** 2
    return 2.0 * EARTH_RADIUS_M * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def plain_walk(lat: list[float], lon: list[float], second: list[int], timer: list[bool], cut: list[bool],
               top: float, max_gap_s: int, max_gap_m: float,
               keep_cut: bool) -> tuple[list[tuple[str, list[int]]], int, int]:
    """The rules of the walk, one point at a time, with nothing worked out ahead."""
    m = len(second)
    pieces: list[tuple[str, list[int]]] = []
    left, used = set(), set()
    start = 0
    while start < m:
        last, kind, points, following, first_left = start, "", [start], m, None
        for q in range(start + 1, m):
            between = range(second[last], second[q])
            is_cut = any(cut[s] for s in between)
            if not all(timer[s] for s in between) or (is_cut and not keep_cut):
                following = q
                break
            seconds = second[q] - second[last]
            apart = plain_metres(lat[last], lon[last], lat[q], lon[q])
            reachable = apart <= (max(top, 70.0) if is_cut else top) * seconds
            if seconds > max_gap_s and not (reachable and apart <= max_gap_m):
                following = q if first_left is None else first_left
                break
            if not reachable:
                first_left = q if first_left is None else first_left
                left.add(q)
                continue
            here = KIND_CUT if is_cut else KIND_ROUTE
            if kind and here != kind:
                pieces.append((kind, points))
                points = [last]
            kind = here
            points.append(q)
            last, first_left = q, None
        if len(points) >= 2:
            pieces.append((kind, points))
        start = following
    for _, points in pieces:
        used.update(points)
    out = set(range(m)) - used
    return pieces, len(out & left), len(out - left)


def made_up_recording(rng: random.Random) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Positions, timer and cut seconds of a made-up recording with everything that breaks a line: pauses,
    holes, stray points, a GPS that moves for good, and cut stretches."""
    n = rng.randint(2, 260)
    timer = np.ones(n, dtype=bool)
    cut = np.zeros(n, dtype=bool)
    for _ in range(rng.randint(0, 3)):
        a = rng.randrange(n)
        timer[a:a + rng.randint(1, 40)] = False
    for _ in range(rng.randint(0, 2)):
        a = rng.randrange(n)
        cut[a:a + rng.randint(1, 50)] = True
    cut &= timer
    east, north, heading = np.zeros(n), np.zeros(n), rng.uniform(0, 2 * math.pi)
    x = y = shift = 0.0
    for i in range(n):
        heading += rng.gauss(0, 0.3)
        step = rng.uniform(15.0, 40.0) if cut[i] else rng.uniform(0.0, 7.0)
        x += step * math.cos(heading)
        y += step * math.sin(heading)
        if rng.random() < 0.01:
            shift += rng.uniform(300.0, 3000.0)  # the GPS moves for good
        stray = rng.uniform(30.0, 4000.0) if rng.random() < 0.04 else 0.0
        east[i], north[i] = x + stray, y + shift
    for _ in range(rng.randint(0, 3)):
        a = rng.randrange(n)
        east[a:a + rng.randint(1, 70)] = np.nan  # a hole in the positions
    east[~timer] = np.nan
    north[np.isnan(east)] = np.nan
    return east, north, timer, cut


def test_the_walk_against_a_plain_one_on_random_recordings() -> None:
    rng = random.Random(7_12_2026)  # noqa: S311 (made-up test data, not a secret)
    pieces_seen = left_seen = 0
    for case in range(600):
        east, north, timer, cut = made_up_recording(rng)
        origin = (rng.uniform(-70, 70), rng.choice([7.0, 179.9995, -179.9995]))
        lat_all, lon_all = place(east, north, origin)
        lon_all = (lon_all + 180.0) % 360.0 - 180.0
        second = np.flatnonzero(np.isfinite(lat_all)).astype(np.int64)
        lat, lon = lat_all[second], lon_all[second]
        top, gap_m, keep = rng.choice([7.0, 9.0, 28.0]), rng.choice([0.0, 100.0]), rng.random() < 0.7
        stopped = np.concatenate(([0], np.cumsum(~timer))).astype(np.int64)
        cut_before = np.concatenate(([0], np.cumsum(cut))).astype(np.int64)
        found = pieces_of(lat, lon, second, stopped, cut_before, top, 30, gap_m, keep)
        expected, jumped, single = plain_walk(lat.tolist(), lon.tolist(), second.tolist(), timer.tolist(),
                                              cut.tolist(), top, 30, gap_m, keep)
        assert [(kind, index.tolist()) for kind, index in found.pieces] == expected, f"case {case}"
        assert (found.jumped, found.single) == (jumped, single), f"case {case}"
        pieces_seen += len(expected)
        left_seen += jumped + single
    assert pieces_seen > 1500  # the recordings really did fall into pieces
    assert left_seen > 1500


# ---------------------------------------------------------------- speed


def test_a_ten_hour_ride_takes_a_fraction_of_a_second() -> None:
    rng = np.random.default_rng(1)
    heading = np.cumsum(rng.normal(0.0, 0.03, 36_000))
    east = np.cumsum(8.0 * np.cos(heading)) + rng.normal(0.0, 0.8, 36_000)
    north = np.cumsum(8.0 * np.sin(heading)) + rng.normal(0.0, 0.8, 36_000)
    activity = outdoor(east, north, sport="cycling", speed=np.full(36_000, 8.0))
    prepared = prepare_activity(activity)
    start = time.perf_counter()
    route = route_of(activity, prepared=prepared)
    took = time.perf_counter() - start
    assert took < 3.0  # about 0.04 s on the dev box
    assert route.detail is not None
    assert route.overview is not None
    assert 1500 < route.detail.points < 5000
    assert 200 < route.overview.points < 1000
    # What the storage part will hold for a ride of 288 km: well under 150 kB of JSON text.
    size = len(json.dumps(route.to_dict(), separators=(",", ":")))
    assert size < 150_000
