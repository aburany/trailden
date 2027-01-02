"""Explored areas (``trailden_engine.display.explored``): which squares of the map a line was in, the largest
block, and who was in a square first.

Every line is made up. Most are given in **columns and rows** (``at``: 2.5 is the middle of the third column),
which the tests turn into degrees by the web map's own formula, so the squares can be read off by hand.

**No assert here mentions a position or a square's number** (see ``display_helpers``): a check is worked out
into a local first. A square is named by where it lies from a made-up corner (``CORNER``). """

from __future__ import annotations

import math
import random
import time
from collections.abc import Iterable
from itertools import pairwise

import numpy as np
import pytest
from display_helpers import outdoor, refused

from trailden_engine.display import (
    KIND_CUT,
    KIND_ROUTE,
    RouteLine,
    RouteSegment,
    Visits,
    columns_and_rows,
    largest_block,
    packed,
    route_of,
    squares_along,
    squares_of,
    unpacked,
    visits_of,
)
from trailden_engine.display.explored import GRID_SIDE, GRID_VERSION, GRID_ZOOM, NOTHING, SquareArray
from trailden_engine.errors import ErrorCode, Stage
from trailden_engine.geo import EARTH_RADIUS_M

CORNER = (8500, 5800)  # a column and a row in the middle of Europe (made up)
Square = tuple[int, int]


def degrees(column: float, row: float) -> tuple[float, float]:
    """Where a column and a row (with their fractions) lie: the web map's formula backwards."""
    lon = column / GRID_SIDE * 360.0 - 180.0
    return math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * row / GRID_SIDE)))), lon


def line(*spots: tuple[float, float], corner: Square = CORNER) -> tuple[list[float], list[float]]:
    """The latitudes and longitudes of spots given in columns and rows from ``corner``."""
    found = [degrees(corner[0] + x, corner[1] + y) for x, y in spots]
    return [lat for lat, _ in found], [lon for _, lon in found]


def seen(squares: SquareArray, corner: Square = CORNER) -> set[Square]:
    """The squares as columns and rows from ``corner``."""
    columns, rows = columns_and_rows(squares)
    return {(c - corner[0], r - corner[1]) for c, r in zip(columns.tolist(), rows.tolist(), strict=True)}


def made(squares: Iterable[Square], corner: Square = CORNER) -> SquareArray:
    return np.array(sorted((corner[0] + c) * GRID_SIDE + corner[1] + r for c, r in squares), dtype=np.int64)


# ---------------------------------------------------------------- the squares of a line


def test_the_grid_is_the_web_maps() -> None:
    """Two squares worked out by the tile formula everyone publishes, in its secant form (another one than the
    code's), at the corners of the world and for a place."""
    assert (GRID_ZOOM, GRID_SIDE, GRID_VERSION) == (14, 16384, "z14-1")
    for lat, lon in ((0.0, 0.0), (47.5, 19.05), (-33.9, 151.2), (64.1, -21.9), (85.0, 179.99)):
        phi = math.radians(lat)
        by_hand = (math.floor((lon + 180.0) / 360.0 * 16384),
                   math.floor((1.0 - math.log(math.tan(phi) + 1.0 / math.cos(phi)) / math.pi) / 2.0 * 16384))
        right = seen(squares_along([lat], [lon]), (0, 0)) == {by_hand}
        assert right


def test_a_square_is_as_big_as_the_page_says() -> None:
    def side_km(row: int) -> float:
        north, south = degrees(0, row)[0], degrees(0, row + 1)[0]
        return math.radians(north - south) * EARTH_RADIUS_M / 1000.0

    at_47 = round((1.0 - math.asinh(math.tan(math.radians(47.0))) / math.pi) / 2.0 * GRID_SIDE)
    assert round(side_km(GRID_SIDE // 2), 1) == 2.4
    assert round(side_km(at_47), 2) == 1.67


def test_a_square_only_crossed_between_two_points_counts() -> None:
    along = seen(squares_along(*line((0.5, 0.5), (3.5, 0.5))))
    assert along == {(0, 0), (1, 0), (2, 0), (3, 0)}
    # Down two and across one: the row is left at a third and two thirds of the way.
    slanted = seen(squares_along(*line((0.9, 0.5), (1.5, 2.3))))
    assert slanted == {(0, 0), (1, 0), (1, 1), (1, 2)}
    back = seen(squares_along(*line((1.5, 2.3), (0.9, 0.5))))
    assert back == slanted


def test_one_point_is_enough_and_none_is_none() -> None:
    assert seen(squares_along(*line((0.2, 0.9)))) == {(0, 0)}
    assert squares_along([], []).shape == (0,)


def test_an_edge_belongs_to_the_square_east_or_south_of_it() -> None:
    """On an edge the numbers are whole, which degrees can't always say: the equator and the middle meridian
    can."""
    middle = GRID_SIDE // 2
    on = seen(squares_along([0.0], [0.0]), (middle, middle))
    assert on == {(0, 0)}
    east_along_it = seen(squares_along([0.0, 0.0], [0.001, 0.05]), (middle, middle))
    assert east_along_it == {(0, 0), (1, 0), (2, 0)}
    from_the_west = seen(squares_along([-0.001, -0.001], [-0.001, 0.0]), (middle, middle))
    assert from_the_west == {(-1, 0), (0, 0)}  # it ends on the edge: in the square east of it too


def test_a_corner_gone_through_adds_neither_square_beside_it() -> None:
    middle = GRID_SIDE // 2
    for sign in (1.0, -1.0):
        lat, lon = degrees(middle + 0.25, middle + 0.25)
        through = seen(squares_along([-sign * lat, sign * lat], [-lon, lon]), (middle, middle))
        wanted = {(-1, -1), (0, 0)} if sign > 0 else {(-1, 0), (0, -1)}
        assert through == wanted


def test_the_date_line_is_no_edge_of_the_world() -> None:
    row = CORNER[1]
    east = squares_along(*line((-1.5, 0.5), (1.5, 0.5), corner=(GRID_SIDE, row)))  # longitudes past 180
    west = squares_along(*line((1.5, 0.5), (-1.5, 0.5), corner=(0, row)))  # and below -180
    columns = sorted(columns_and_rows(east)[0].tolist())
    assert columns == [0, 1, GRID_SIDE - 2, GRID_SIDE - 1]
    same = east.tolist() == west.tolist()
    assert same


def test_past_the_end_of_the_grid_there_is_no_square() -> None:
    assert squares_along([85.06, 89.0, 90.0], [10.0, 10.0, 10.0]).shape == (0,)
    assert squares_along([-85.06, -90.0], [10.0, 10.0]).shape == (0,)
    up = squares_along([84.9, 85.2], [10.01, 10.01])  # out over the top: the squares up to it
    rows = columns_and_rows(up)[1].tolist()
    assert rows == list(range(len(rows)))
    assert len(rows) > 5


def test_a_random_line_has_every_square_it_touches_and_no_other() -> None:
    """Against two rules of the test's own: every spot along a line, a thousand to a piece, is in a square
    that was found; and every square found is touched by some piece (cut by the square's four sides)."""
    rng = random.Random(14)  # noqa: S311 (made-up lines, not a secret)

    def touches(a: tuple[float, float], b: tuple[float, float], square: Square) -> bool:
        low, high = 0.0, 1.0
        for start, end, side in ((a[0], b[0], square[0]), (a[1], b[1], square[1])):
            if start == end:
                if not side <= start <= side + 1:
                    return False
                continue
            one, two = sorted(((side - start) / (end - start), (side + 1 - start) / (end - start)))
            low, high = max(low, one), min(high, two)
        return low <= high + 1e-9

    missed = made_up = 0
    for _ in range(150):
        spots = [(rng.uniform(0, 3), rng.uniform(0, 3))]
        for _ in range(rng.randint(1, 6)):
            far = rng.choice((0.2, 2.0, 9.0))
            spots.append((spots[-1][0] + rng.uniform(-far, far), spots[-1][1] + rng.uniform(-far, far)))
        found = seen(squares_along(*line(*spots)))
        pieces = list(pairwise(spots))
        for a, b in pieces:
            for n in range(1001):
                t = n / 1000
                spot = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
                near_edge = any(abs(v - round(v)) < 1e-6 for v in spot)
                missed += not near_edge and (math.floor(spot[0]), math.floor(spot[1])) not in found
        made_up += sum(not any(touches(a, b, one) for a, b in pieces) for one in found)
    assert (missed, made_up) == (0, 0)


def test_only_training_segments_count_and_never_a_gap() -> None:
    def segment(kind: str, *spots: tuple[float, float]) -> RouteSegment:
        lat, lon = line(*spots)
        return RouteSegment(kind, tuple(lat), tuple(lon))

    route = RouteLine(3.0, (segment(KIND_ROUTE, (0.5, 0.5), (1.5, 0.5)),
                            segment(KIND_CUT, (1.5, 0.5), (4.5, 0.5)),
                            segment(KIND_ROUTE, (6.5, 0.5), (7.5, 0.5)),
                            segment(KIND_ROUTE, (1.2, 0.5), (1.4, 0.5))))
    assert seen(squares_of(route)) == {(0, 0), (1, 0), (6, 0), (7, 0)}
    assert squares_of(None).shape == (0,)
    assert squares_of(RouteLine(3.0, (segment(KIND_CUT, (0.5, 0.5), (4.5, 0.5)),))).shape == (0,)


def test_bad_input_is_refused_without_a_value() -> None:
    for lat, lon in (([91.0], [0.0]), ([math.nan], [0.0]), ([0.0], [math.inf]), ([0.0], [1e9]),
                     ([0.0, 1.0], [0.0])):
        refused(lambda lat=lat, lon=lon: squares_along(lat, lon), Stage.ROUTE)  # type: ignore[misc]
    refused(lambda: squares_along("47.123456 N", "19.6 E"), Stage.ROUTE, ErrorCode.INTERNAL)  # type: ignore[arg-type]
    refused(lambda: unpacked(b"\x01\x02\x03"), Stage.ROUTE)
    refused(lambda: unpacked(b"\xff\xff\xff\xff"), Stage.ROUTE)


def test_stored_squares_come_back() -> None:
    squares = squares_along(*line((0.5, 0.5), (3.5, 2.1)))
    there = unpacked(packed(squares)).tolist() == squares.tolist()
    assert there
    assert len(packed(squares)) == 4 * squares.shape[0]
    assert unpacked(b"").shape == (0,)


# ---------------------------------------------------------------- the largest block


def test_the_largest_block_by_hand() -> None:
    assert largest_block(NOTHING) == 0
    assert largest_block(made([(0, 0)])) == 1
    assert largest_block(made([(0, 0), (1, 0), (2, 0), (0, 1), (1, 1)])) == 2
    full = {(c, r) for c in range(7) for r in range(8)}
    assert largest_block(made(full)) == 7
    assert largest_block(made(full - {(3, 3)})) == 4  # a hole: the biggest square beside it
    assert largest_block(made({(0, 0), (1, 1), (2, 2)})) == 1  # touching by a corner is no block


def test_the_largest_block_as_a_plain_search_finds_it() -> None:
    rng = random.Random(7)  # noqa: S311 (made-up squares, not a secret)
    for share in (0.3, 0.6, 0.8, 0.95):
        for _ in range(20):
            squares = {(c, r) for c in range(9) for r in range(9) if rng.random() < share}
            by_search = max((n for n in range(1, 10) for c in range(10 - n) for r in range(10 - n)
                             if all((c + i, r + j) in squares for i in range(n) for j in range(n))),
                            default=0)
            assert largest_block(made(squares)) == by_search


def test_the_grids_edges_join_nothing() -> None:
    """The last row of a column and the first of the next have neighbouring numbers, and are far apart; and a
    block across the date line counts as its two parts."""
    bottom = made([(0, GRID_SIDE - 1), (1, GRID_SIDE - 1), (1, 0), (2, 0)], corner=(100, 0))
    assert largest_block(bottom) == 1
    corner_of_the_world = made([(0, 0), (0, 1), (1, 0), (1, 1)], corner=(0, 0))
    assert largest_block(corner_of_the_world) == 2
    across = made([(c % GRID_SIDE, r) for c in range(-2, 2) for r in range(4)], corner=(0, 50))
    assert largest_block(across) == 2


# ---------------------------------------------------------------- who was first


def test_first_newest_and_how_many() -> None:
    found = visits_of([made([(0, 0), (1, 0)]), NOTHING, made([(1, 0), (2, 0)]), made([(1, 0)])])
    assert seen(found.squares) == {(0, 0), (1, 0), (2, 0)}
    assert found.passes.tolist() == [1, 3, 1]
    assert (found.first.tolist(), found.newest.tolist()) == ([0, 0, 2], [0, 3, 2])
    assert (len(found), repr(found)) == (3, "Visits(squares=3)")
    for nothing in (visits_of([]), visits_of([NOTHING, NOTHING])):
        assert isinstance(nothing, Visits)
        assert len(nothing) == 0


# ---------------------------------------------------------------- what a GPS jump adds, and what it costs


def ten_minutes(throw_m: float, *, sport: str, away_s: int = 1, silent_s: int = 0) -> int:
    """How many squares ten minutes standing in the middle of one add to it, when the GPS says ``throw_m``
    north of there for ``away_s`` seconds, with ``silent_s`` seconds without a position before and after."""
    north = np.zeros(600)
    north[300 - silent_s:300 + away_s + silent_s] = math.nan
    north[300:300 + away_s] = throw_m
    east = np.where(np.isfinite(north), 0.0, math.nan)
    route = route_of(outdoor(east, north, sport=sport, origin=degrees(CORNER[0] + 0.5, CORNER[1] + 0.5)))
    return len(squares_of(route.detail)) - 1


def test_what_a_gps_jump_adds() -> None:
    """The route leaves out a fix that can't be reached at the sport's top speed, so a stray fix adds nothing,
    however far off. Two kinds of jump stay in the route, and so make squares (written down, no filter of our
    own: the heatmap draws the same lines):

    - a fix just within reach. Half a square is about 850 m here: on foot (9 m/s at most) 29 seconds of
      silence don't get there, on a ride (28 m/s) neither; where the sport is "other" (70 m/s) they do;
    - a GPS that is somewhere else for longer than 30 seconds: the route takes it for the truth."""
    for sport in ("running", "cycling", "generic"):
        assert ten_minutes(50_000.0, sport=sport) == 0  # one stray fix
        assert ten_minutes(50_000.0, sport=sport, away_s=25) == 0
        assert ten_minutes(50_000.0, sport=sport, away_s=40) == 1  # 40 seconds somewhere else
    within_reach = {sport: ten_minutes(0.99 * speed * 30, sport=sport, silent_s=29)
                    for sport, speed in (("running", 9.0), ("cycling", 28.0), ("generic", 70.0))}
    assert within_reach == {"running": 0, "cycling": 0, "generic": 1}


def test_a_long_ride_and_many_years_are_quick() -> None:
    rng = np.random.default_rng(3)
    steps = np.cumsum(rng.normal(0.0, 0.02, (20_000, 2)), axis=0)  # the longest line a route holds
    lat, lon = line(*[(x, y) for x, y in steps.tolist()])
    began = time.perf_counter()
    squares_along(lat, lon)
    one = time.perf_counter() - began
    years = [made({(int(c), int(r)) for c, r in rng.integers(0, 120, (30, 2))}) for _ in range(5000)]
    began = time.perf_counter()
    found = visits_of(years)
    largest_block(found.squares)
    all_of_them = time.perf_counter() - began
    assert one < 2.0
    assert all_of_them < 2.0


@pytest.mark.parametrize("text", [repr(visits_of([made([(0, 0)])])), str(visits_of([made([(3, 4)])]))])
def test_visits_print_as_a_count(text: str) -> None:
    assert text == "Visits(squares=1)"
