"""The made-up athlete's hiking country: a handful of trailheads in the hills, each with a few paths.

Drawn by a rule from the seed (no map, no network), in real metres, so that hikes from the same trailhead walk
on the same ground: they share the first path, then leave each other, and some come back another way. For
development and tests only, like ``madeup``.

From every trailhead one path leads to a fork. From the fork two paths go on up, each to a place of its own,
and a round goes over a top and comes back to the fork; behind that top a path goes on to a viewpoint. So a
hike is:

- **there and back**, up one of the two, as far as half its distance;
- **round**, either way about: to the fork, up one side to the top, on to the viewpoint and back for the
  metres left, and down the other side. A hike too short for that goes there and back instead.

Either way the farthest place is half way along, and the paths climb to it: ``madeup`` gives a hike as many
metres up as down, with the flat stretch round the farthest place between them.

A path bends the way a path does: between two rough points the middle is pushed aside, the middles of the two
halves too, by less, and so on down to some eighty metres (``_path``).
"""

from __future__ import annotations

import math
import random
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise

from trailden_engine.testing.synth import LOOP, OUT_AND_BACK, Course

Spot = tuple[float, float]  # metres east and north of the trailhead
Line = tuple[Spot, ...]

# Made up, in high mountains, picked without a map: nobody's address. Latitude, longitude.
TRAILHEADS = ((46.350, 13.850), (46.332, 13.935), (46.385, 13.905), (46.338, 13.768))
TO_THE_FORK_M = (1700.0, 2600.0)  # the path that every hike of a trailhead walks
ROUND_M = 5600.0  # from the fork over the top and back to the fork
UP_M = 7000.0  # from the fork on, longer than any hike needs
VIEWPOINT_M = 2800.0  # from the top on, longer than any hike needs
ROUNDS = 0.45  # how many of the hikes go round
BEND = 0.17  # how far a middle is pushed aside, as a share of the piece
SMALLEST_M = 80.0  # pieces shorter than this aren't bent any more


def _toward(start: Spot, bearing: float, metres: float) -> Spot:
    return start[0] + metres * math.sin(bearing), start[1] + metres * math.cos(bearing)


def _along(line: Line) -> list[float]:
    """How far along the line each of its points is."""
    out = [0.0]
    for a, b in pairwise(line):
        out.append(out[-1] + math.dist(a, b))
    return out


def _path(rng: random.Random, stops: list[Spot], metres: float) -> Line:
    """A path of ``metres`` from the first stop on, by the others: their shape is kept, their size is not."""
    line = list(stops)
    while max(math.dist(a, b) for a, b in pairwise(line)) > SMALLEST_M:
        finer = [line[0]]
        for a, b in pairwise(line):
            if math.dist(a, b) > SMALLEST_M:
                aside = rng.gauss(0.0, BEND)
                finer.append(((a[0] + b[0]) / 2 + aside * (b[1] - a[1]),
                              (a[1] + b[1]) / 2 - aside * (b[0] - a[0])))
            finer.append(b)
        line = finer
    # The corners cut once: a path turns, it doesn't fold.
    cut = [line[0]]
    for a, b in pairwise(line):
        cut += [(a[0] + (b[0] - a[0]) * at, a[1] + (b[1] - a[1]) * at) for at in (0.25, 0.75)]
    cut.append(line[-1])
    size = metres / _along(tuple(cut))[-1]
    (x0, y0) = cut[0]
    return tuple((x0 + (x - x0) * size, y0 + (y - y0) * size) for x, y in cut)


def _first(line: Line, metres: float) -> Line:
    """The first ``metres`` of a line."""
    along = _along(line)
    if metres >= along[-1]:
        return line
    i = bisect_right(along, metres) - 1
    (x0, y0), (x1, y1) = line[i], line[i + 1]
    f = (metres - along[i]) / (along[i + 1] - along[i])
    return (*line[:i + 1], (x0 + f * (x1 - x0), y0 + f * (y1 - y0)))


@dataclass(frozen=True)
class Trails:
    """The paths of one trailhead, each from where it starts: the trailhead, the fork or the top."""

    to_the_fork: Line
    ups: tuple[Line, Line]
    sides: tuple[Line, Line]  # the round's two ways from the fork to the top, equally long
    on: Line  # from the top to the viewpoint


@lru_cache(maxsize=32)
def trails(seed: int, number: int) -> Trails:
    """The paths of the ``number``-th trailhead. Pure: the same seed, the same paths."""
    rng = random.Random(f"made-up trails {seed} {number}")  # noqa: S311 (made-up paths, not a secret)
    ahead = rng.uniform(0.0, 2 * math.pi)
    away = _toward((0.0, 0.0), ahead, 1000.0)
    to_the_fork = _path(rng, [(0.0, 0.0), away], rng.uniform(*TO_THE_FORK_M))
    fork = to_the_fork[-1]
    ups = []
    for side in (-1, 1):
        bearing = ahead + side * rng.uniform(0.9, 1.4)
        middle = _toward(fork, bearing, 2500.0)
        end = _toward(middle, bearing - side * rng.uniform(0.3, 0.8), 2500.0)
        ups.append(_path(rng, [fork, middle, end], UP_M))
    corners = [_toward(fork, ahead + turn, far * rng.uniform(0.85, 1.15))
               for turn, far in ((-0.55, 900.0), (-0.3, 1600.0), (0.25, 1700.0), (0.6, 950.0))]
    round_ = _path(rng, [fork, *corners, fork], ROUND_M)
    side_a = _first(round_, ROUND_M / 2)
    side_b = _first(round_[::-1], ROUND_M / 2)
    top = side_a[-1]
    on = _path(rng, [top, _toward(top, ahead + rng.uniform(-0.4, 0.4), 1000.0)], VIEWPOINT_M)
    return Trails(to_the_fork, (ups[0], ups[1]), (side_a, side_b), on)


def hike(seed: int, metres: float, picks: random.Random) -> tuple[Spot, Course]:
    """Where a hike of ``metres`` starts (latitude, longitude) and the way it goes, ``metres`` long."""
    number = picks.randrange(len(TRAILHEADS))
    found = trails(seed, number)
    # Drawn for every hike, so that a hike's length changes nothing but where it turns.
    goes_round, way = picks.random() < ROUNDS, picks.randrange(2)
    start = found.to_the_fork
    beyond = metres / 2 - _along(start)[-1] - ROUND_M / 2  # past the top, on to the viewpoint
    if goes_round and beyond >= 0:
        up, down = found.sides[way], found.sides[1 - way]
        there = _first(found.on, beyond)
        line = (*start, *up[1:], *there[1:], *there[-2::-1], *down[-2::-1], *start[-2:0:-1])
        return TRAILHEADS[number], Course(LOOP, line)
    line = _first((*start, *found.ups[way][1:]), metres / 2)
    return TRAILHEADS[number], Course(OUT_AND_BACK, line)
