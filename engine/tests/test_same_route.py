"""The same route again (``trailden_engine.same_route``): what counts as the same and what doesn't, in the
plain cases one can answer without a table; the order along the line against a plain search; that the cubes
never lose a pair; and that the order of the list changes nothing. The numbers themselves were chosen with
``engine/scripts/route_lives.py`` (README, "The same route again").

Every place is made up. No position in a failure message (``display_helpers``): shapes print as counts, and
what is asserted is a word, a count or a yes/no.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from functools import lru_cache
from itertools import combinations, pairwise

import numpy as np
import pytest
from display_helpers import refused

from trailden_engine.display.route import KIND_CUT, ActivityRoute, RouteLine, RouteSegment
from trailden_engine.errors import Stage
from trailden_engine.model import FloatArray
from trailden_engine.same_route import (
    CHECKS,
    LOOSE,
    MIDDLE,
    RULES,
    TIGHT,
    Likeness,
    RouteRule,
    RouteShape,
    _Cubes,
    _in_order,
    _near,
    likeness,
    routes_done_again,
    shape_of,
    shares,
)
from trailden_engine.testing import outings as made

SAME, ELSEWHERE, OTHER = Likeness.SAME, Likeness.BEGUN_ELSEWHERE, Likeness.OTHER
Way = Callable[[np.random.Generator, float], FloatArray]


def luck(seed: int) -> np.random.Generator:
    return np.random.default_rng([2027, seed])


def shape(way: FloatArray, seed: int = 0, sky: made.Sky = made.OPEN, **how: object) -> RouteShape:
    found = shape_of(made.recorded(way, luck(seed), sky, **how))  # type: ignore[arg-type]
    assert found is not None
    return found


def line_of(*segments: tuple[list[float], list[float]], kinds: tuple[str, ...] = ()) -> ActivityRoute:
    """A stored route from segments of latitudes and longitudes."""
    parts = tuple(RouteSegment(kind, tuple(lat), tuple(lon), tuple(range(len(lat))))
                  for (lat, lon), kind in zip(segments, kinds or ("route",) * len(segments), strict=True))
    lats = [v for lat, _ in segments for v in lat]
    lons = [v for _, lon in segments for v in lon]
    return ActivityRoute("run", False, 100, RouteLine(3.0, parts), RouteLine(25.0, parts),
                         (min(lats), min(lons), max(lats), max(lons)))


# ---------------------------------------------------------------- two lines


@pytest.mark.parametrize("sky", made.SKIES, ids=lambda sky: sky.name)
@pytest.mark.parametrize("make", [made.loop, made.one_way], ids=["loop", "one way"])
def test_the_same_way_twice_is_the_same_route(make: Way, sky: made.Sky) -> None:
    for seed in range(5):
        way = make(luck(seed), 8_000.0)
        assert likeness(shape(way, seed, sky), shape(way, seed + 100, sky)) is SAME


def test_the_direction_counts_but_not_there_and_back() -> None:
    for seed in range(5):
        ring, road = made.loop(luck(seed), 8_000.0), made.one_way(luck(seed), 8_000.0)
        for way in (ring, road):
            for rule in RULES:
                assert likeness(shape(way, 1), shape(way[::-1], 2), rule) is OTHER
        both = made.there_and_back(road)
        assert likeness(shape(both, 1), shape(both[::-1], 2)) is SAME
        assert likeness(shape(both, 1), shape(road, 2), LOOSE) is OTHER


@pytest.mark.parametrize(("share", "tight", "middle"), [(0.02, SAME, SAME), (0.10, OTHER, SAME),
                                                        (0.20, OTHER, OTHER)])
def test_a_detour_counts_by_its_share_of_the_way(share: float, tight: Likeness, middle: Likeness) -> None:
    way = made.one_way(luck(3), 10_000.0)
    one, other = shape(way, 1), shape(made.detour(way, 0.4, share), 2)
    assert likeness(one, other, TIGHT) is tight
    assert likeness(one, other, MIDDLE) is middle


@pytest.mark.parametrize(("metres", "answer"), [(0.0, SAME), (30.0, SAME), (70.0, OTHER), (100.0, OTHER)])
def test_a_road_beside_all_along(metres: float, answer: Likeness) -> None:
    way = made.one_way(luck(4), 8_000.0)
    assert likeness(shape(way, 1), shape(made.beside(way, metres), 2)) is answer


def test_a_later_start_a_stopped_watch_and_parts() -> None:
    way = made.loop(luck(5), 8_000.0)
    whole = shape(way, 1)
    assert likeness(whole, shape(made.part(way, 300.0 / 8_000.0, 1.0), 2)) is SAME
    assert likeness(whole, shape(way, 3, watch_off=(0.5, 0.56))) is SAME
    assert likeness(whole, shape(way, 3, watch_off=(0.5, 0.75)), LOOSE) is OTHER
    assert likeness(whole, shape(made.part(way, 0.2, 0.7), 4), LOOSE) is OTHER  # a short one inside it
    assert likeness(whole, shape(made.joined(way, way), 5), LOOSE) is OTHER  # twice round


def test_each_line_must_lie_on_the_other() -> None:
    """With the watch off for a sixth of the way all of the short line lies on the long one, but not the other
    way round. And who turns back for a while and then goes on did more than the way, though never off it."""
    way = made.one_way(luck(5), 8_000.0)
    whole, holed = shape(way, 1), shape(way, 2, watch_off=(0.4, 0.58))
    assert abs(whole.metres - holed.metres) < MIDDLE.length * whole.metres
    assert likeness(whole, holed) is OTHER
    assert likeness(holed, whole) is OTHER
    back = made.joined(made.part(way, 0.0, 0.61), made.part(way, 0.5, 0.61)[::-1], made.part(way, 0.5, 1.0))
    turned = shape(back, 3)
    assert abs(whole.metres - turned.metres) < MIDDLE.length * turned.metres
    assert likeness(whole, turned) is OTHER


def test_a_loop_begun_elsewhere_is_told_apart() -> None:
    way = made.loop(luck(6), 8_000.0)
    whole, shifted = shape(way, 1), shape(made.begun_at(way, 0.4), 2)
    assert likeness(whole, shifted) is ELSEWHERE
    assert likeness(whole, shifted, anywhere=False) is OTHER
    assert likeness(whole, shape(made.begun_at(way, 0.4)[::-1], 3)) is OTHER
    road = made.one_way(luck(6), 8_000.0)  # not closed: its end isn't its start
    moved = np.concatenate((made.part(road, 0.4, 1.0), made.part(road, 0.0, 0.4)))
    assert likeness(shape(road, 1), shape(moved, 2)) is OTHER
    assert likeness(shape(moved, 2), shape(road, 1)) is OTHER


def test_the_lengths_must_fit() -> None:
    """Five laps are in order on six, and five in six of those on the five: for a loose share only the length
    tells them apart."""
    ring = made.loop(luck(7), 2_000.0)
    five, six = (shape(made.joined(*[ring] * laps), laps) for laps in (5, 6))
    assert shares(five, six, MIDDLE.near_m)[0] > 0.8
    assert likeness(five, six, RouteRule("long", 50.0, 0.8, 0.20)) is SAME
    assert likeness(five, six, RouteRule("short", 50.0, 0.8, 0.10)) is OTHER


def test_too_small_to_compare() -> None:
    small = shape(made.loop(luck(8), 900.0))
    track = shape(made.joined(*[made.loop(luck(9), 400.0)] * 12), 1)  # 4.8 km, never 400 m across
    for one in (small, track):
        assert not one.comparable
        assert likeness(one, one) is OTHER
        assert routes_done_again([one, one]) == []


def test_neither_the_date_line_nor_a_pole_matters() -> None:
    way = made.loop(luck(10), 8_000.0)
    for origin in ((52.0, 179.98), (-16.0, -179.99), (85.0, 12.0)):
        one = made.recorded(way, luck(1), origin=origin)
        assert likeness(shape_of(one), shape(way, 2, origin=origin)) is SAME  # type: ignore[arg-type]
        assert likeness(shape_of(one), shape(way[::-1], 2, origin=origin)) is OTHER  # type: ignore[arg-type]
    # The same place written a whole turn away.
    here = ([52.0, 52.02, 52.04], [179.9, 180.0, 180.1])
    there = ([52.0, 52.02, 52.04], [-180.1, -180.0, -179.9])
    assert likeness(shape_of(line_of(here)), shape_of(line_of(there))) is SAME  # type: ignore[arg-type]


# ---------------------------------------------------------------- a line made ready


def test_a_shape_is_the_training_segments_evenly() -> None:
    """A gap between two segments and a cut one have no length and no points."""
    first, second = ([46.0, 46.01], [7.0, 7.0]), ([46.02, 46.03], [7.0, 7.0])
    car = ([46.01, 46.02], [7.0, 7.0])
    found = shape_of(line_of(first, car, second, kinds=("route", KIND_CUT, "route")))
    assert found is not None
    kilometre = 2.0 * math.radians(0.01) * 6_371_008.8
    assert found.metres == pytest.approx(kilometre, rel=1e-6)
    assert len(found) == round(kilometre / 20.0)
    steps = np.hypot.reduce(np.diff(found.points, axis=0), axis=1)
    assert sorted(np.round(steps).tolist())[:-1] == [20.0] * (len(found) - 2)
    assert round(float(steps.max())) == 1132  # over the gap: one jump, no points in it
    assert found.across_m == pytest.approx(3 * kilometre / 2.0, rel=0.02)


def test_no_line_and_only_a_car_are_no_shape() -> None:
    assert shape_of(line_of(([46.0, 46.1], [7.0, 7.0]), kinds=(KIND_CUT,))) is None
    assert shape_of(ActivityRoute("run", False, 100, None, None, None)) is None


def test_a_line_over_500_km_is_not_compared_and_costs_no_more() -> None:
    found = shape_of(line_of(([0.0, 60.0], [7.0, 7.0])))
    assert found is not None
    assert not found.comparable
    assert len(found) == 25_000


# ---------------------------------------------------------------- the order along the line


def test_in_order_against_a_plain_search() -> None:
    rng = luck(11)
    for _ in range(200):
        near = rng.random((int(rng.integers(1, 9)), int(rng.integers(1, 9)))) < rng.uniform(0.1, 0.8)

        @lru_cache(None)
        def best(row: int, column: int, grid: bytes, wide: int) -> int:
            if row * wide >= len(grid):
                return 0
            line = grid[row * wide:(row + 1) * wide]
            return max([best(row + 1, column, grid, wide)]
                       + [1 + best(row + 1, j, grid, wide) for j in range(column, wide) if line[j]])

        asked = best(0, 0, near.tobytes(), near.shape[1]) / near.shape[0]
        assert _in_order(near) == asked


def test_near_measures_every_point_that_counts() -> None:
    """Piece by piece, against every distance worked out. A long line is asked at ``CHECKS`` points."""
    one, other = shape(made.loop(luck(12), 30_000.0), 1, made.VALLEY), shape(made.loop(luck(12), 30_000.0), 2)
    for a, b in ((one, other), (other, one)):
        assert len(a) > 2 * CHECKS
        asked = a.asked()
        assert CHECKS / 2 <= len(asked) <= CHECKS
        apart = np.sqrt(((asked[:, None, :] - b.points[None, :, :]) ** 2).sum(axis=2))
        half = b.metres / len(b) / 2.0
        as_measured = bool((_near(a, b, 50.0) == (apart <= math.hypot(50.0, half))).all())
        assert as_measured


# ---------------------------------------------------------------- many lines


def town_runs(seed: int, times: tuple[int, ...], once: int) -> tuple[list[RouteShape], list[int]]:
    """Favourite routes done ``times`` times and other runs, from one home; and which is which (-1: once)."""
    rng = luck(seed)
    town = made.Town(rng)
    ways = [(name, town.run(rng, float(rng.uniform(4_000, 9_000)))) for name in range(len(times))]
    every = [(name, way) for name, way in ways for _ in range(times[name])]
    every += [(-1, town.run(rng, float(rng.uniform(4_000, 9_000)))) for _ in range(once)]
    return [shape(way, n, made.TOWN) for n, (_, way) in enumerate(every)], [name for name, _ in every]


def test_routes_are_found_and_counted() -> None:
    shapes, names = town_runs(20, (9, 5, 3, 2), 40)
    found = routes_done_again(shapes)
    assert [len(route) for route in found] == [9, 5, 3, 2]
    assert [sorted({names[at] for at in route}) for route in found] == [[0], [1], [2], [3]]


def test_the_order_of_the_list_changes_nothing() -> None:
    shapes, _ = town_runs(21, (6, 4, 2), 30)
    shapes += shapes[:2]  # the same line twice
    road = made.one_way(luck(28), 5_000.0)  # which three belong together is a matter of who is asked first
    shapes += [shape(made.beside(road, 30.0 * n), n) for n in range(8)]
    for rule in RULES:
        first = {frozenset(route) for route in routes_done_again(shapes, rule)}
        for seed in range(4):
            order = luck(seed).permutation(len(shapes)).tolist()
            again = routes_done_again([shapes[at] for at in order], rule)
            # A line and its double are the same line: either may stand for the other.
            as_first = {frozenset(shapes[order[at]].content for at in route) for route in again}
            assert as_first == {frozenset(shapes[at].content for at in route) for route in first}
            assert sorted(len(route) for route in again) == sorted(len(route) for route in first)


def test_a_route_never_drifts() -> None:
    """Seven roads 30 m from each other: neighbours are the same route, and the two outer ones are 180 m
    apart. Everybody in a route is the same as its middle one, so it can't grow into all seven."""
    way = made.one_way(luck(22), 6_000.0)
    shapes = [shape(made.beside(way, 30.0 * n), n) for n in range(7)]
    assert all(likeness(a, b) is SAME for a, b in pairwise(shapes))
    found = routes_done_again(shapes)
    assert max(len(route) for route in found) == 3
    for middle, *others in found:
        assert all(likeness(shapes[middle], shapes[other]) is SAME for other in others)


def test_the_cubes_never_lose_a_pair() -> None:
    """They may only say "surely not": every pair the rule takes is close by them too. And they are of use:
    they say no to most of the others."""
    shapes, _ = town_runs(23, (5, 4, 3), 30)
    long = made.one_way(luck(24), 25_000.0)  # asked at every third point
    shapes += [shape(long, n, made.VALLEY) for n in range(3)] + [shape(long[::-1], 9)]
    road = made.one_way(luck(29), 6_000.0)  # as far apart as each rule lets go
    shapes += [shape(made.beside(road, off), 10 + n) for n, off in enumerate((0.0, 32.0, 44.0, 72.0))]
    for rule in RULES:
        cubes = _Cubes(shapes, rule)
        close = [cubes.close_to(line) for line in range(len(shapes))]
        kept = taken = 0
        for a, b in combinations(range(len(shapes)), 2):
            assert close[a][b] == close[b][a]
            kept += bool(close[a][b])
            if likeness(shapes[a], shapes[b], rule) is not OTHER:
                taken += 1
                assert close[a][b] > 0
        assert taken >= 10 + 6 + 3 + 3 + 1
        assert kept < len(shapes) * (len(shapes) - 1) / 2 / 4


def test_loops_begun_elsewhere_join_only_when_asked() -> None:
    way = made.loop(luck(25), 7_000.0)
    elsewhere = made.begun_at(way, 0.5)
    shapes = [shape(way, 1), shape(way, 2), shape(elsewhere, 3), shape(elsewhere, 4), shape(way[::-1], 5)]
    assert {frozenset(route) for route in routes_done_again(shapes)} == {frozenset({0, 1}), frozenset({2, 3})}
    assert {frozenset(r) for r in routes_done_again(shapes, anywhere=True)} == {frozenset({0, 1, 2, 3})}


def test_few_and_none() -> None:
    one = shape(made.loop(luck(26), 5_000.0))
    assert routes_done_again([]) == []
    assert routes_done_again([one]) == []
    assert routes_done_again([one, one]) in ([(0, 1)], [(1, 0)])


def test_wrong_input_is_refused_with_a_fixed_code() -> None:
    one = shape(made.loop(luck(27), 5_000.0))
    for call in (lambda: shape_of("47.123456"), lambda: likeness(one, None), lambda: likeness(one, one, 47.1),
                 lambda: routes_done_again([one, 47.123456]), lambda: RouteRule("x", 50.0, 1.5, 0.1),
                 lambda: RouteRule("x", 5.0, 0.9, 0.1), lambda: RouteRule("x", 50.0, 0.9, math.nan)):
        refused(call, Stage.ROUTE)  # type: ignore[arg-type]
