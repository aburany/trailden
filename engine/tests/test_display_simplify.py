"""The simplifier: which points of a flat line to keep (``trailden_engine.display.simplify``).

Lines are arrays of metres and the answers are indices, so nothing here is a position. Expected indices are
read off the shape by hand (a corner is kept, a point on a straight piece is not), never from the code under
test. The random lines are checked two ways: against a plain recursive Douglas-Peucker written here, and by
measuring every left-out point's distance to the piece of line that replaced it.
"""

from __future__ import annotations

import math
import random
import time
from itertools import pairwise

import numpy as np
import pytest
from display_helpers import refused

from trailden_engine.display.simplify import WORK_PER_POINT, simplify
from trailden_engine.errors import Stage


def kept(x: list[float] | np.ndarray, y: list[float] | np.ndarray, tolerance: float) -> list[int]:
    found = simplify(np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64), tolerance)
    assert found is not None
    return [int(i) for i in found]


def to_piece(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    """The distance from a point to the straight piece from a to b (to the piece, not the endless line)."""
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    if length == 0.0:
        return math.hypot(px - ax, py - ay)
    along = min(1.0, max(0.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - ax - along * dx, py - ay - along * dy)


def furthest_left_out(x: np.ndarray, y: np.ndarray, found: list[int]) -> float:
    """The largest distance from any point to the piece between the two kept points around it."""
    worst = 0.0
    for a, b in pairwise(found):
        for i in range(a + 1, b):
            worst = max(worst, to_piece(x[i], y[i], x[a], y[a], x[b], y[b]))
    return worst


def plain_douglas_peucker(x: np.ndarray, y: np.ndarray, tolerance: float) -> list[int]:
    """Douglas-Peucker as the textbook has it: recursive, one point at a time."""
    keep = {0, len(x) - 1}

    def split(a: int, b: int) -> None:
        worst, at = -1.0, -1
        for i in range(a + 1, b):
            d = to_piece(x[i], y[i], x[a], y[a], x[b], y[b])
            if d > worst:
                worst, at = d, i
        if at >= 0 and worst > tolerance:
            keep.add(at)
            split(a, at)
            split(at, b)

    split(0, len(x) - 1)
    return sorted(keep)


# ---------------------------------------------------------------- known answers


def test_a_straight_line_becomes_its_two_ends() -> None:
    # 200 points along one line, unevenly spaced: every one of them lies on the piece between the ends.
    along = 1000.0 * (np.arange(200) / 199.0) ** 2
    assert kept(along * 0.6, along * 0.8, 1.0) == [0, 199]
    assert kept(along, np.zeros(200), 1e-6) == [0, 199]


def test_an_l_becomes_its_three_corners() -> None:
    # 100 m east, then 100 m north, a point every metre: the corner is point 100.
    x = [float(min(i, 100)) for i in range(201)]
    y = [float(max(i - 100, 0)) for i in range(201)]
    assert kept(x, y, 1.0) == [0, 100, 200]


def test_a_square_keeps_its_corners() -> None:
    # Round a 50 m square and back to the start: the chord from first to last has no length.
    x = [float(v) for v in [*range(51), *[50] * 50, *range(49, -1, -1), *[0] * 50]]
    y = [float(v) for v in [*[0] * 51, *range(1, 51), *[50] * 50, *range(49, -1, -1)]]
    assert kept(x, y, 0.5) == [0, 50, 100, 150, 200]


def test_a_small_wobble_goes_and_a_big_one_stays() -> None:
    # A straight kilometre, a point every 10 m, with point 30 standing 2 m off the line and point 70 6 m off.
    x = np.arange(0.0, 1001.0, 10.0)
    y = np.zeros(101)
    y[30], y[70] = 2.0, 6.0
    # At 3 m the spike at 70 stays, and so do its two neighbours: each is nearly 6 m from a line drawn to
    # the spike's tip. Point 30 is within 3 m of the straight piece from 0 to 69.
    assert kept(x, y, 3.0) == [0, 69, 70, 71, 100]
    assert kept(x, y, 1.0) == [0, 29, 30, 31, 69, 70, 71, 100]
    assert kept(x, y, 6.0) == [0, 100]  # exactly at the tolerance is within it


def test_an_out_and_back_keeps_its_turning_point() -> None:
    # 100 m out, 50 m back along the same line. The turn is on the endless line through the ends, 50 m past
    # the end of the piece between them: measured to the piece, it must stay.
    x = [float(i) for i in [*range(101), *range(99, 49, -1)]]
    assert kept(x, [0.0] * 151, 1.0) == [0, 100, 150]


def test_a_circle_stays_within_the_tolerance_everywhere() -> None:
    angle = np.linspace(0.0, 2.0 * math.pi, 721)
    x, y = 100.0 * np.cos(angle), 100.0 * np.sin(angle)
    for tolerance in (0.25, 1.0, 5.0):
        found = kept(x, y, tolerance)
        assert furthest_left_out(x, y, found) <= tolerance
        # A chord may cut at most `tolerance` off the circle: each spans at most 2 * acos(1 - tolerance / r).
        widest = 2.0 * math.acos(1.0 - tolerance / 100.0)
        fewest = math.ceil(2.0 * math.pi / widest) + 1
        assert fewest <= len(found) <= 3 * fewest


@pytest.mark.parametrize("count", [0, 1, 2])
def test_lines_too_short_to_simplify_are_kept_whole(count: int) -> None:
    assert kept([1.0, 5.0][:count], [2.0, 9.0][:count], 10.0) == list(range(count))


def test_no_tolerance_keeps_every_point_off_the_line() -> None:
    x = [0.0, 1.0, 2.0, 3.0, 4.0]
    assert kept(x, [0.0, 0.5, 0.0, 0.5, 0.0], 0.0) == [0, 1, 2, 3, 4]


def test_a_wider_tolerance_keeps_a_subset() -> None:
    rng = np.random.default_rng(11)
    heading = np.cumsum(rng.normal(0.0, 0.2, 5000))
    x, y = np.cumsum(3.0 * np.cos(heading)), np.cumsum(3.0 * np.sin(heading))
    fine, coarse = set(kept(x, y, 3.0)), set(kept(x, y, 25.0))
    assert coarse < fine
    assert len(coarse) < len(fine) / 2


def test_the_same_line_gives_the_same_answer() -> None:
    rng = np.random.default_rng(3)
    x, y = np.cumsum(rng.normal(0, 2, 3000)), np.cumsum(rng.normal(0, 2, 3000))
    assert kept(x, y, 4.0) == kept(x.copy(), y.copy(), 4.0)


def test_a_limit_stops_early() -> None:
    x = [float(min(i, 100)) for i in range(201)]
    y = [float(max(i - 100, 0)) for i in range(201)]
    xs, ys = np.asarray(x), np.asarray(y)
    assert simplify(xs, ys, 1.0, limit=2) is None  # the corner makes three
    found = simplify(xs, ys, 1.0, limit=3)
    assert found is not None
    assert found.tolist() == [0, 100, 200]
    assert simplify(xs[:2], ys[:2], 1.0, limit=1) is None
    assert simplify(xs[:1], ys[:1], 1.0, limit=1) is not None


# ---------------------------------------------------------------- brute force


def random_line(rng: random.Random) -> tuple[np.ndarray, np.ndarray]:
    """A made-up line: a wandering walk with stops (the same spot again), sharp turns, a loop back to an
    earlier spot now and then, and GPS-like wobble."""
    count = rng.randint(3, 160)
    x, y, heading = [0.0], [0.0], rng.uniform(0, 2 * math.pi)
    for _ in range(count - 1):
        roll = rng.random()
        if roll < 0.08:  # standing still
            x.append(x[-1])
            y.append(y[-1])
            continue
        if roll < 0.12:  # back to where the line has been
            back = rng.randrange(len(x))
            x.append(x[back])
            y.append(y[back])
            continue
        heading += rng.gauss(0, 0.3) if roll < 0.9 else rng.uniform(-math.pi, math.pi)
        step = rng.uniform(0.5, 12.0)
        x.append(x[-1] + step * math.cos(heading) + rng.gauss(0, 0.5))
        y.append(y[-1] + step * math.sin(heading) + rng.gauss(0, 0.5))
    return np.asarray(x), np.asarray(y)


def test_random_lines_against_a_plain_douglas_peucker() -> None:
    rng = random.Random(20261207)  # noqa: S311 (made-up test data, not a secret)
    cases = 0
    for _ in range(400):
        x, y = random_line(rng)
        for tolerance in (rng.uniform(0.1, 2.0), rng.uniform(2.0, 15.0), rng.uniform(15.0, 80.0)):
            found = kept(x, y, tolerance)
            assert found == plain_douglas_peucker(x, y, tolerance)
            assert found[0] == 0
            assert found[-1] == len(x) - 1
            assert furthest_left_out(x, y, found) <= tolerance
            cases += 1
    assert cases == 1200


# ---------------------------------------------------------------- speed and bounds


def ten_hour_line() -> tuple[np.ndarray, np.ndarray]:
    """A made-up 10-hour ride: 36 000 points, a wandering road with GPS wobble."""
    rng = np.random.default_rng(1)
    heading = np.cumsum(rng.normal(0.0, 0.03, 36_000))
    x = np.cumsum(8.0 * np.cos(heading)) + rng.normal(0.0, 0.8, 36_000)
    y = np.cumsum(8.0 * np.sin(heading)) + rng.normal(0.0, 0.8, 36_000)
    return x, y


def chunked_check(x: np.ndarray, y: np.ndarray, found: np.ndarray, tolerance: float) -> bool:
    """Every point is within the tolerance of the piece between the kept points around it (in one go)."""
    at = np.clip(np.searchsorted(found, np.arange(x.shape[0]), side="right") - 1, 0, found.shape[0] - 2)
    ax, ay, bx, by = x[found[at]], y[found[at]], x[found[at + 1]], y[found[at + 1]]
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    with np.errstate(invalid="ignore", divide="ignore"):
        along = np.where(length > 0, np.clip(((x - ax) * dx + (y - ay) * dy) / length, 0.0, 1.0), 0.0)
    away = np.hypot(x - ax - along * dx, y - ay - along * dy)
    return bool(away.max() <= tolerance + 1e-9)


def test_a_ten_hour_line_is_quick_and_needs_no_deep_stack() -> None:
    x, y = ten_hour_line()
    start = time.perf_counter()
    found = simplify(x, y, 3.0)
    took = time.perf_counter() - start
    assert found is not None
    assert took < 2.0  # about 0.02 s on the dev box
    assert 1000 < found.shape[0] < 6000
    assert chunked_check(x, y, found, 3.0)


def test_a_line_made_to_be_slow_is_still_quick() -> None:
    # A sawtooth that grows, a tooth every 100 m: the farthest point of every range is its last tooth, so
    # each cut peels one point off and plain Douglas-Peucker looks at 36 000 squared / 2 points (about 3 s
    # here, and an hour for a 14-day line). Past the budget the ranges are cut in the middle instead: no
    # point ends up outside the tolerance, and the time stays bounded.
    n = 36_000
    i = np.arange(n, dtype=np.float64)
    x = 100.0 * i
    y = np.where(i % 2 == 0, 0.0, 1000.0 + 10.0 * i)
    start = time.perf_counter()
    found = simplify(x, y, 3.0)
    took = time.perf_counter() - start
    assert found is not None
    assert took < 10.0  # about 0.2 s on the dev box
    assert found.shape[0] == n  # every tooth is far from the line between its neighbours: nothing can go
    assert chunked_check(x, y, found, 3.0)


def test_past_the_budget_more_points_are_kept_and_none_is_outside(monkeypatch: pytest.MonkeyPatch) -> None:
    # An L with its corner at point 130 of 201. With no budget at all, every range still outside the
    # tolerance is cut in its middle instead of at the corner.
    x = np.array([float(min(i, 130)) for i in range(201)])
    y = np.array([float(max(i - 130, 0)) for i in range(201)])
    assert kept(x, y, 1.0) == [0, 130, 200]
    monkeypatch.setattr("trailden_engine.display.simplify.WORK_PER_POINT", 0)
    monkeypatch.setattr("trailden_engine.display.simplify.WORK_BASE", 0)
    found = simplify(x, y, 1.0)
    assert found is not None
    assert found[0] == 0
    assert found[-1] == 200
    assert 3 < found.shape[0] < 20
    assert chunked_check(x, y, found, 1.0)


def test_real_shapes_stay_far_inside_the_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    # The budget only matters for a line made to be slow. With a tenth of it, a real shape still gets the
    # plain answer: it never comes near the point where ranges are cut in the middle.
    x, y = ten_hour_line()
    plain = simplify(x, y, 3.0)
    monkeypatch.setattr("trailden_engine.display.simplify.WORK_PER_POINT", WORK_PER_POINT // 10)
    monkeypatch.setattr("trailden_engine.display.simplify.WORK_BASE", 0)
    tight = simplify(x, y, 3.0)
    assert plain is not None
    assert tight is not None
    assert plain.tolist() == tight.tolist()


# ---------------------------------------------------------------- refusals


def test_bad_arguments_are_refused_without_a_value() -> None:
    line = np.array([0.0, 1.0, 2.0])
    refused(lambda: simplify(line, line[:2], 1.0), Stage.ROUTE)
    refused(lambda: simplify(line, line, -1.0), Stage.ROUTE)
    refused(lambda: simplify(line, line, math.nan), Stage.ROUTE)
    refused(lambda: simplify(line, np.array([0.0, math.nan, 2.0]), 1.0), Stage.ROUTE)
    refused(lambda: simplify(line, np.array([0.0, math.inf, 2.0]), 1.0), Stage.ROUTE)
    refused(lambda: simplify([0.0, 1.0, 2.0], line, 1.0), Stage.ROUTE)  # type: ignore[arg-type]
    refused(lambda: simplify(line, line, 1.0, limit=-1), Stage.ROUTE)
    refused(lambda: simplify(line, line, 1.0, limit=2.5), Stage.ROUTE)  # type: ignore[arg-type]
