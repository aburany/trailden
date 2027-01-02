"""Is this the same route again? Two stored route lines compared, and many put into routes done again.

**Two lines are the same route** when nearly all of each lies near the other, **in the order it was done**:

- Each line becomes points every ``STEP_M`` metres (``shape_of``: its training segments; a car or a lift is no
  part of it). At most ``CHECKS`` of them, evenly spread, are looked for on the other line.
- **In order**: the largest number of a line's points that can each be given a near point of the other line,
  with those never going back. As a share of the points looked for, it says how much of the line was done
  again. Both lines must reach ``RouteRule.share``.
- That one number covers the direction (a loop the other way round hardly meets itself in order), a detour, a
  loop done twice and a short route inside a long one. There and back on one road is its own reverse: it
  stays the same route.
- **A loop begun elsewhere**: one line is begun anew where the other one begins (its first part put behind its
  last), and the same question asked again. Same in that way only is ``Likeness.BEGUN_ELSEWHERE``. Nobody asks
  whether a line is closed: one that isn't has a jump in its middle then, which nobody walks.
- **The lengths** differ by at most ``RouteRule.length`` of the longer one.
- **Too small to compare** (``RouteShape.comparable``): a line shorter than ``LEAST_M``, or nowhere further
  than ``LEAST_ACROSS_M`` across. A watch stopped at the gate, a track, a walk round the block: they lie near
  anything that passes there. (Nor is a line over ``MOST_M`` compared.)

**Distances are straight lines between points on the globe**, in metres: no flat sheet, so a line across the
date line or near a pole is a line like any other.

**Routes** (``routes_done_again``): the line with the most others close to it is the middle one. Every line
that is the same as **it** is that route; the two furthest members may differ by more, but never through a
chain. Then the same with the lines that are left. The lines are put in an order of their own content first,
so the order they come in changes nothing. How many others are close is worked out from cubes of the globe,
which can only say "surely not" (``_Cubes``); the rule itself is then asked of the middle line and each of
those.

**Privacy.** A shape holds where the athlete trains. It prints as counts, no error names a value, and what
leaves here are words and places in the list that was given.

Every number is our choice, measured on made-up routes (README, "The same route again").
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
import numpy.typing as npt

from trailden_engine.display.route import KIND_ROUTE, ActivityRoute
from trailden_engine.errors import Stage
from trailden_engine.geo import EARTH_RADIUS_M, haversine_steps
from trailden_engine.load.serial import expect, guard, is_number
from trailden_engine.model import BoolArray, FloatArray

IntArray = npt.NDArray[np.int64]

# The sports it is asked of. A trail run is a run and a walk is a hike, as everywhere in the app. Not open
# water: a watch's position is too rough there.
SPORTS: tuple[str, ...] = ("run", "ride", "walk_hike")

STEP_M = 20.0  # a line's points are this far apart (a little more or less, so that they come out even)
MOST_M = 500_000.0  # a longer line isn't compared (its points would be too many, or too far apart)
PIECE = 64  # points of a line that are measured against at a time: only speed
CHECKS = 500  # so many of a line's points are looked for on the other line, at most
LEAST_M = 1_000.0
LEAST_ACROSS_M = 400.0


@dataclass(frozen=True)
class RouteRule:
    """What "the same route" asks for."""

    name: str
    near_m: float  # a point lies on the other line when it is this near
    share: float  # so much of each line must lie on the other, in order
    length: float  # the lengths differ by at most this share of the longer one

    def __post_init__(self) -> None:
        expect(isinstance(self.name, str) and is_number(self.near_m) and self.near_m >= STEP_M
               and is_number(self.share) and 0.5 <= self.share <= 1.0
               and is_number(self.length) and 0.0 <= self.length < 1.0, Stage.ROUTE)


TIGHT = RouteRule("tight", 40.0, 0.95, 0.10)
MIDDLE = RouteRule("middle", 50.0, 0.85, 0.20)
LOOSE = RouteRule("loose", 80.0, 0.85, 0.20)
RULES: tuple[RouteRule, ...] = (TIGHT, MIDDLE, LOOSE)


class Likeness(StrEnum):
    SAME = "same"  # the same route, begun at the same end
    BEGUN_ELSEWHERE = "begun_elsewhere"  # the same loop, the same way round, begun at another place on it
    OTHER = "other"


@dataclass(frozen=True, repr=False, eq=False)
class RouteShape:
    """One line, ready to be compared. ``points``: metres from the middle of the Earth, in the order of
    time. It holds positions: it prints as counts, and is compared with ``likeness``, never with ``==``."""

    points: FloatArray  # (n, 3)
    metres: float  # the length of the line
    across_m: float  # twice the distance from its middle to the point furthest from that
    content: bytes  # a hash of it: what puts lines into an order that no list can change

    @property
    def comparable(self) -> bool:
        return LEAST_M <= self.metres <= MOST_M and self.across_m >= LEAST_ACROSS_M

    def asked(self) -> FloatArray:
        """The points that are looked for on another line: all, or at most ``CHECKS`` evenly spread."""
        every = _every(self)
        return self.points[every // 2::every]

    def __len__(self) -> int:
        return int(self.points.shape[0])

    def __repr__(self) -> str:  # never a position or a length: this may end up in a log or a failed test
        return f"RouteShape(points={len(self)})"


@guard(Stage.ROUTE)
def shape_of(route: ActivityRoute) -> RouteShape | None:
    """The line of a stored route, its training segments only. None: there is nothing of it."""
    expect(isinstance(route, ActivityRoute), Stage.ROUTE)
    segments = [] if route.detail is None else [s for s in route.detail.segments if s.kind == KIND_ROUTE]
    if not segments:
        return None
    lat = np.concatenate([np.asarray(s.lat, dtype=np.float64) for s in segments])
    lon = np.concatenate([np.asarray(s.lon, dtype=np.float64) for s in segments])
    steps = haversine_steps(lat, lon)
    # From the end of a segment to the start of the next one nothing is known: it has no length and no points.
    steps[np.cumsum([len(s) for s in segments])[:-1] - 1] = 0.0
    along = np.concatenate(([0.0], np.cumsum(steps)))
    metres = float(along[-1])
    count = max(1, round(min(metres, MOST_M) / STEP_M))
    at = (np.arange(count) + 0.5) * metres / count
    phi, lam = np.radians(np.interp(at, along, lat)), np.radians(np.interp(at, along, lon))
    points: FloatArray = EARTH_RADIUS_M * np.column_stack(
        (np.cos(phi) * np.cos(lam), np.cos(phi) * np.sin(lam), np.sin(phi)))
    across = 2.0 * float(np.sqrt(((points - points.mean(axis=0)) ** 2).sum(axis=1).max()))
    return RouteShape(points, metres, across, hashlib.sha256(points.tobytes()).digest())


def _every(shape: RouteShape) -> int:
    """One in how many of its points is looked for on another line."""
    return -(-len(shape) // CHECKS)


def _spacing(shape: RouteShape) -> float:
    return shape.metres / len(shape)


def _near(a: RouteShape, b: RouteShape, near_m: float) -> BoolArray:
    """Which points of ``b`` are near each of the points of ``a`` that are looked for: a row per point. A
    point of ``b`` stands for the line half a step to either side of it. ``b`` is taken a kilometre or so at a
    time, and only the points of ``a`` that can be near that piece are measured against it."""
    asked, most = a.asked(), near_m ** 2 + (_spacing(b) / 2.0) ** 2
    found: BoolArray = np.zeros((len(asked), len(b)), dtype=bool)
    for first in range(0, len(b), PIECE):
        piece = b.points[first:first + PIECE]
        middle = piece[len(piece) // 2]  # small numbers keep their millimetres
        there, here = piece - middle, asked - middle
        far, wide = (here ** 2).sum(axis=1), (there ** 2).sum(axis=1)
        rows = np.flatnonzero(far <= (math.sqrt(most) + math.sqrt(float(wide.max())) + 1.0) ** 2)
        if len(rows):
            apart = far[rows, None] + wide[None, :] - 2.0 * (here[rows] @ there.T)
            found[rows, first:first + PIECE] = apart <= most
    return found


def _in_order(near: BoolArray) -> float:
    """The largest share of the rows that can each be given a near column, the columns never going back.
    ``best[j]``: how many of the rows so far can be, with columns up to ``j``."""
    best = np.zeros(near.shape[1], dtype=np.int32)
    for row in near:
        best = np.maximum.accumulate(best + row)
    return int(best[-1]) / len(near)


def lengths_fit(a: float, b: float, most: float) -> bool:
    return abs(a - b) <= most * max(a, b)


def _begun_where(near: BoolArray, every: int) -> list[int]:
    """Where on the second line (its points) the first one may begin: where its first point that is near at
    all lies, less the way it had done by then. A line that passes there twice gives two places."""
    first = int(np.argmax(near.any(axis=1)))
    there = np.flatnonzero(near[first])
    runs = np.split(there, np.flatnonzero(np.diff(there) > 1) + 1)
    done = every // 2 + first * every
    return [(int(run[len(run) // 2]) - done) % near.shape[1] for run in runs if len(run)]


def shares(a: RouteShape, b: RouteShape, near_m: float, *, least: float = 0.0,
           elsewhere: bool = True) -> tuple[float, float]:
    """How much of each line lies on the other in order, the smaller of the two shares: as the lines are, and
    with one of them begun where the other one begins (never less than the first). Below ``least`` only
    "below" is right, and from ``least`` on the second is the first: it stops early. ``elsewhere`` off: the
    second isn't worked out."""
    if (b.metres, b.content) < (a.metres, a.content):
        a, b = b, a  # the answer is the same whichever is named first
    of_a, of_b = _near(a, b, near_m), _near(b, a, near_m)
    at_all = min(float(grid.any(axis=1).mean()) for grid in (of_a, of_b))  # in any order: never less
    if at_all < least:
        return at_all, at_all
    plain = min(_in_order(of_a), _in_order(of_b))
    if not elsewhere or plain >= at_all or (least > 0.0 and plain >= least):
        return plain, plain
    shifted = plain
    every = _every(b)
    for start in _begun_where(of_a, _every(a)):
        rows = -(-(start - every // 2) // every)  # the first point of b that is asked from there on
        shifted = max(shifted, min(_in_order(np.roll(of_a, -start, axis=1)),
                                   _in_order(np.roll(of_b, -rows, axis=0))))
    return plain, shifted


@guard(Stage.ROUTE)
def likeness(a: RouteShape, b: RouteShape, rule: RouteRule = MIDDLE, *, anywhere: bool = True) -> Likeness:
    """Whether two lines are the same route by ``rule``. ``anywhere`` off: a loop begun elsewhere isn't looked
    for, and is ``OTHER``."""
    expect(isinstance(a, RouteShape) and isinstance(b, RouteShape) and isinstance(rule, RouteRule),
           Stage.ROUTE)
    if not (a.comparable and b.comparable and lengths_fit(a.metres, b.metres, rule.length)):
        return Likeness.OTHER
    plain, shifted = shares(a, b, rule.near_m, least=rule.share, elsewhere=anywhere)
    if plain >= rule.share:
        return Likeness.SAME
    return Likeness.BEGUN_ELSEWHERE if shifted >= rule.share else Likeness.OTHER


class _Cubes:
    """Which lines can be the same at all, for all lines at once: the globe cut into cubes of four times
    ``near_m``. A point within ``near_m`` of a line lies in a cube that the line touches or nearly touches, so
    the share of a line's points in such cubes is never less than the true share, in any order or in order."""

    def __init__(self, shapes: Sequence[RouteShape], rule: RouteRule) -> None:
        self.count, self.rule = len(shapes), rule
        self.metres = np.asarray([shape.metres for shape in shapes])
        self.asked = np.asarray([len(shape.asked()) for shape in shapes], dtype=np.int64)
        size = 4.0 * rule.near_m
        corners = np.asarray([(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], dtype=np.float64)
        # The cubes of each line's points that are looked for, and how many of them are in each.
        self.own: list[tuple[IntArray, IntArray]] = []
        self.touched: list[IntArray] = []  # each line's cubes and those within reach of it
        for shape in shapes:
            cubes, inside = np.unique(_cube_of(shape.asked(), size), return_counts=True)
            self.own.append((cubes, inside.astype(np.int64)))
            reach = math.hypot(rule.near_m, _spacing(shape) / 2.0) + 1e-3
            self.touched.append(np.unique(np.concatenate(
                [_cube_of(shape.points + reach * corner, size) for corner in corners])))
        ones = [np.ones(len(cubes), dtype=np.int64) for cubes in self.touched]
        self._touched = _index(self.touched, ones)
        self._own = _index([cubes for cubes, _ in self.own], [inside for _, inside in self.own])

    def close_to(self, line: int) -> IntArray:
        """For every line: 0 when it can't be the same route as ``line``, else how close the two can be at
        most, from 1 to 1000."""
        cubes, inside = self.own[line]
        mine = _sums(self._touched, cubes, inside, self.count) / self.asked[line]
        theirs = _sums(self._own, self.touched[line], np.ones(len(self.touched[line]), dtype=np.int64),
                       self.count) / self.asked
        share = np.minimum(mine, theirs)
        longer, apart = np.maximum(self.metres, self.metres[line]), np.abs(self.metres - self.metres[line])
        fits = (share >= self.rule.share) & (apart <= self.rule.length * longer)
        fits[line] = False
        found: IntArray = np.where(fits, np.maximum(1, np.floor(1000.0 * share)), 0.0).astype(np.int64)
        return found


def _cube_of(points: FloatArray, size: float) -> IntArray:
    """The cube each point lies in, as one whole number."""
    x, y, z = (np.floor(points[:, axis] / size).astype(np.int64) + (1 << 20) for axis in range(3))
    found: IntArray = (x << 42) | (y << 21) | z
    return found


Index = tuple[IntArray, IntArray, IntArray]  # the cubes in order, the line of each, its weight


def _index(cubes: Sequence[IntArray], weights: Sequence[IntArray]) -> Index:
    lines = np.repeat(np.arange(len(cubes)), [len(one) for one in cubes])
    every = np.concatenate(cubes)
    order = np.argsort(every, kind="stable")
    return every[order], lines[order], np.concatenate(weights)[order]


def _sums(index: Index, cubes: IntArray, weights: IntArray, count: int) -> FloatArray:
    """For every line of the index: the sum of both weights over the cubes it shares with ``cubes``."""
    every, lines, theirs = index
    first, last = np.searchsorted(every, cubes, "left"), np.searchsorted(every, cubes, "right")
    many = last - first
    at = np.repeat(first - np.concatenate(([0], np.cumsum(many)[:-1])), many) + np.arange(int(many.sum()))
    found: FloatArray = np.bincount(lines[at], weights=theirs[at] * np.repeat(weights, many), minlength=count)
    return found


@guard(Stage.ROUTE)
def routes_done_again(shapes: Sequence[RouteShape], rule: RouteRule = MIDDLE, *,
                      anywhere: bool = False) -> list[tuple[int, ...]]:
    """The routes done at least twice among ``shapes`` (of one sport): for each the places of its lines in
    the list, the middle one first and the others in order; the route done most often first. ``anywhere``: a
    loop begun elsewhere belongs to the route too. A line too small to compare is in none."""
    expect(all(isinstance(shape, RouteShape) for shape in shapes) and isinstance(rule, RouteRule),
           Stage.ROUTE)
    places = sorted((at for at, shape in enumerate(shapes) if shape.comparable),
                    key=lambda at: (shapes[at].metres, shapes[at].content))
    if len(places) < 2:
        return []
    mine = [shapes[at] for at in places]
    cubes = _Cubes(mine, rule)
    closeness = np.asarray([int(cubes.close_to(line).sum()) for line in range(len(mine))], dtype=np.int64)
    left = np.ones(len(mine), dtype=bool)
    wanted = {Likeness.SAME, Likeness.BEGUN_ELSEWHERE} if anywhere else {Likeness.SAME}
    found = []
    while True:
        middle = int(np.argmax(np.where(left, closeness, 0)))
        if not left[middle] or closeness[middle] <= 0:
            break
        others = np.flatnonzero((cubes.close_to(middle) > 0) & left).tolist()
        same = [other for other in others
                if likeness(mine[middle], mine[other], rule, anywhere=anywhere) in wanted]
        for line in (middle, *same):
            left[line] = False
            closeness -= cubes.close_to(line)
        if same:
            found.append((places[middle], *sorted(places[other] for other in same)))
    return sorted(found, key=lambda route: (-len(route), route))


__all__ = [
    "CHECKS", "LEAST_ACROSS_M", "LEAST_M", "LOOSE", "MIDDLE", "MOST_M", "RULES", "SPORTS", "STEP_M", "TIGHT",
    "Likeness", "RouteRule", "RouteShape", "lengths_fit", "likeness", "routes_done_again", "shape_of",
    "shares",
]
