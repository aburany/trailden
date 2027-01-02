"""Made-up outings with a known answer, for the rule "the same route again" (``trailden_engine.same_route``).

A **way** is where somebody truly went: points in metres east and north of a made-up place, a few metres
apart. ``recorded`` walks it at a steady speed with a made-up watch, second by second, and gives the line the
app would store: it goes through ``route_of``.

**What a watch gets wrong** (``Sky``): an offset of its own on each outing, a slow drift that comes and goes
over a minute or two, a little jitter, and in a town now and then a stretch thrown far off. The numbers are
our guesses, on the pessimistic side. ``rough`` makes all of them larger.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from itertools import pairwise

import numpy as np

from trailden_engine.display.route import ActivityRoute, route_of
from trailden_engine.geo import EARTH_RADIUS_M
from trailden_engine.model import FloatArray
from trailden_engine.testing.arrays import make_activity

ORIGIN = (46.0, 7.0)  # made up
APART_M = 5.0  # a way's points
Random = np.random.Generator


@dataclass(frozen=True)
class Sky:
    """How wrong a watch is there, in metres to each side (one standard deviation)."""

    name: str
    offset: float  # of the whole outing
    drift: float
    drift_s: float  # how long the drift takes to change
    jitter: float
    throws_an_hour: float = 0.0  # stretches of 20 to 40 s thrown 30 to 60 m off


OPEN = Sky("open", 1.5, 2.5, 60.0, 0.5)
TOWN = Sky("town", 2.0, 7.0, 40.0, 1.0, 6.0)
FOREST = Sky("forest", 3.0, 6.0, 90.0, 1.0)
VALLEY = Sky("valley", 5.0, 9.0, 180.0, 1.0)
SKIES = (TOWN, FOREST, VALLEY)
SPEEDS = {"running": 3.0, "cycling": 7.5, "hiking": 1.2}


# ---------------------------------------------------------------- ways


def length_of(way: FloatArray) -> float:
    return float(np.hypot(*np.diff(way, axis=0).T).sum())


def evenly(way: FloatArray, apart: float = APART_M) -> FloatArray:
    """The same way with its points ``apart`` metres from each other."""
    along = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(way, axis=0).T))))
    at = np.linspace(0.0, along[-1], max(2, round(along[-1] / apart) + 1))
    return np.column_stack([np.interp(at, along, way[:, side]) for side in (0, 1)])


def part(way: FloatArray, first: float, last: float) -> FloatArray:
    """From one share of its length to another."""
    even = evenly(way)
    top = len(even) - 1
    return even[round(first * top):round(last * top) + 1]


def loop(rng: Random, metres: float) -> FloatArray:
    """A crooked ring that ends where it begins."""
    turn = np.linspace(0.0, 2.0 * math.pi, 2000)
    radius = np.ones_like(turn)
    for wave in range(2, 9):
        radius += rng.normal(0.0, 0.5 / wave) * np.cos(wave * turn + rng.uniform(0.0, 2.0 * math.pi))
    radius = np.maximum(radius, 0.35)
    way = np.column_stack((radius * np.cos(turn), radius * np.sin(turn)))
    return evenly((way - way[0]) * metres / length_of(way))


def one_way(rng: Random, metres: float) -> FloatArray:
    """A winding road from one place to another."""
    count = max(8, round(metres / 150.0))
    heading = np.cumsum(rng.normal(0.0, 0.35, count))
    heading -= np.linspace(0.0, heading[-1], count) * 0.7  # it gets somewhere
    steps = np.column_stack((np.cos(heading), np.sin(heading)))
    way = np.concatenate((np.zeros((1, 2)), np.cumsum(steps, axis=0)))
    return evenly(way * metres / length_of(way))


def joined(*ways: FloatArray) -> FloatArray:
    return evenly(np.concatenate(ways))


def there_and_back(way: FloatArray) -> FloatArray:
    return joined(way, way[::-1])


def beside(way: FloatArray, metres: float) -> FloatArray:
    """A road that keeps ``metres`` to one side all along."""
    along = np.gradient(way, axis=0)
    wide = 15  # round the corners, or the road beside a sharp bend would cross itself
    smooth = np.column_stack([np.convolve(np.pad(along[:, side], wide, mode="edge"),
                                          np.full(2 * wide + 1, 1.0 / (2 * wide + 1)), "valid")
                              for side in (0, 1)])
    smooth /= np.hypot(*smooth.T)[:, None]
    return evenly(way + metres * np.column_stack((-smooth[:, 1], smooth[:, 0])))


def detour(way: FloatArray, at: float, share: float, off: float = 150.0) -> FloatArray:
    """``share`` of the way, from ``at`` on, is not walked: a road ``off`` metres or more beside it is."""
    even = evenly(way)
    first = round(at * (len(even) - 1))
    last = min(len(even) - 1, first + max(2, round(share * (len(even) - 1))))
    return joined(even[:first + 1], beside(even[first:last + 1], off), even[last:])


def begun_at(way: FloatArray, share: float) -> FloatArray:
    """A loop begun ``share`` of the way round."""
    even = evenly(way)
    first = round(share * (len(even) - 1))
    return np.concatenate((even[first:], even[1:first + 1]))


# ---------------------------------------------------------------- a town


class Town:
    """Streets in crooked blocks: corners, and the ways between two of them. Different runs here share
    streets, as real ones do."""

    def __init__(self, rng: Random, blocks: int = 40, block_m: float = 130.0) -> None:
        self.blocks = blocks
        grid = np.stack(np.meshgrid(np.arange(blocks), np.arange(blocks), indexing="ij"), axis=-1)
        self.corners = (grid - blocks / 2.0) * block_m + rng.normal(0.0, block_m * 0.12, (blocks, blocks, 2))

    def corner_near(self, east: float, north: float) -> tuple[int, int]:
        apart = np.hypot(self.corners[..., 0] - east, self.corners[..., 1] - north)
        row, column = np.unravel_index(int(apart.argmin()), apart.shape)
        return int(row), int(column)

    def walk(self, rng: Random, stops: list[tuple[int, int]]) -> FloatArray:
        """Through the stops in order, each time by a way that somebody likes today."""
        liked = rng.uniform(1.0, 1.8, (self.blocks, self.blocks))
        corners = [stops[0]]
        for first, last in pairwise(stops):
            corners += self._way(first, last, liked)[1:]
        return evenly(np.asarray([self.corners[corner] for corner in corners]))

    def _way(self, first: tuple[int, int], last: tuple[int, int], liked: FloatArray) -> list[tuple[int, int]]:
        best = {first: 0.0}
        came: dict[tuple[int, int], tuple[int, int]] = {}
        waiting = [(0.0, first)]
        while waiting:
            cost, corner = heapq.heappop(waiting)
            if corner == last:
                break
            if cost > best[corner]:
                continue
            for row, column in ((0, 1), (1, 0), (0, -1), (-1, 0)):
                there = (corner[0] + row, corner[1] + column)
                if not (0 <= there[0] < self.blocks and 0 <= there[1] < self.blocks):
                    continue
                more = cost + math.dist(self.corners[corner], self.corners[there]) * float(liked[there])
                if more < best.get(there, math.inf):
                    best[there], came[there] = more, corner
                    heapq.heappush(waiting, (more, there))
        found = [last]
        while found[-1] != first:
            found.append(came[found[-1]])
        return found[::-1]

    def run(self, rng: Random, metres: float) -> FloatArray:
        """From home (the middle) through two places and back, about ``metres`` long."""
        reach = metres / 3.8
        turn = rng.uniform(0.0, 2.0 * math.pi)
        wide = rng.uniform(0.5, 1.6)
        home = self.corner_near(0.0, 0.0)
        places = [self.corner_near(reach * math.cos(a), reach * math.sin(a)) for a in (turn, turn + wide)]
        return self.walk(rng, [home, *places, home])


# ---------------------------------------------------------------- the watch


def wrong_by(rng: Random, seconds: int, sky: Sky, rough: float = 1.0) -> FloatArray:
    """How far off the watch is each second, east and north."""
    off = np.zeros((seconds, 2))
    keep = math.exp(-1.0 / sky.drift_s)
    for side in (0, 1):
        pushes = rng.normal(0.0, sky.drift * math.sqrt(1.0 - keep * keep), seconds)
        value = rng.normal(0.0, sky.drift)
        drift = np.empty(seconds)
        for second, push in enumerate(pushes):
            value = keep * value + push
            drift[second] = value
        off[:, side] = rng.normal(0.0, sky.offset) + drift + rng.normal(0.0, sky.jitter, seconds)
    for _ in range(int(rng.poisson(sky.throws_an_hour * seconds / 3600.0))):
        first, lasts = int(rng.integers(0, seconds)), int(rng.integers(20, 41))
        far, turn = rng.uniform(30.0, 60.0), rng.uniform(0.0, 2.0 * math.pi)
        rise = np.minimum(1.0, np.minimum(np.arange(lasts), np.arange(lasts)[::-1]) / 8.0)  # out and back
        stretch = off[first:first + lasts]
        stretch += far * rise[:len(stretch), None] * np.asarray([math.cos(turn), math.sin(turn)])
    return off * rough


def recorded(way: FloatArray, rng: Random, sky: Sky = OPEN, *, sport: str = "running", rough: float = 1.0,
             watch_off: tuple[float, float] | None = None,
             origin: tuple[float, float] = ORIGIN) -> ActivityRoute:
    """The line the app stores of this way. ``watch_off``: the watch is stopped from one share of the way to
    another (he goes on)."""
    speed = SPEEDS[sport] * float(rng.uniform(0.9, 1.1))
    even = evenly(way, speed)
    seconds = len(even)
    spots = even + wrong_by(rng, seconds, sky, rough)
    active = np.ones(seconds, dtype=bool)
    if watch_off is not None:
        active[round(watch_off[0] * seconds):round(watch_off[1] * seconds)] = False
    lat = origin[0] + np.degrees(spots[:, 1] / EARTH_RADIUS_M)
    lon = origin[1] + np.degrees(spots[:, 0] / (EARTH_RADIUS_M * math.cos(math.radians(origin[0]))))
    return route_of(make_activity(sport=sport, active=active, lat=lat, lon=lon,
                                  speed=np.full(seconds, speed)))


__all__ = [
    "FOREST", "OPEN", "ORIGIN", "SKIES", "SPEEDS", "TOWN", "VALLEY", "Sky", "Town", "begun_at", "beside",
    "detour", "evenly", "joined", "length_of", "loop", "one_way", "part", "recorded", "there_and_back",
    "wrong_by",
]
