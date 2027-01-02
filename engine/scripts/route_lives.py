"""Which numbers tell the same route from another one? Made-up outings whose answer is known.

    .venv/bin/python engine/scripts/route_lives.py pairs --seeds 0-19 --out pairs.json [--rough 1.5]
    .venv/bin/python engine/scripts/route_lives.py table pairs.json
    .venv/bin/python engine/scripts/route_lives.py life --seeds 0-7 [--rough 1.5] [--rules 40/90,50/85]
    .venv/bin/python engine/scripts/route_lives.py speed [--lines 3000]

``pairs``: two recordings of the same way, or of two ways that are nearly or not at all the same (``CASES``),
in a town, a forest and a valley, 5 to 40 km long: how much of each lies on the other, at each distance.
``table`` counts them for every rule of the grid. ``life``: hundreds of different runs on the streets round
one home and some routes done a known number of times, and what ``routes_done_again`` finds. ``speed``: many
lines round one home, and one route done very often. ``--workers`` (4): how many at the same time.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np

from trailden_engine.model import FloatArray
from trailden_engine.same_route import RULES, RouteRule, RouteShape, routes_done_again, shape_of, shares
from trailden_engine.testing import outings as made

NEAR = (20.0, 25.0, 30.0, 40.0, 50.0, 60.0, 80.0)
SHARE = (0.95, 0.90, 0.85, 0.80)
Random = np.random.Generator
Pair = tuple[FloatArray, FloatArray]


def length_allowed(share: float) -> float:
    return 1.0 - share + 0.05


# ---------------------------------------------------------------- pairs with a known answer

SAME, NOT, FAIR = "must be the same", "must not be", "either is fair"
AGAIN, BACK, ELSEWHERE = "again", "there and back, again", "loop begun elsewhere"
LENGTHS = ((5_000.0, "running"), (10_000.0, "running"), (20_000.0, "hiking"), (40_000.0, "cycling"))


def _any(rng: Random, metres: float) -> FloatArray:
    return made.loop(rng, metres) if rng.random() < 0.5 else made.one_way(rng, metres)


def _detour(share: float) -> Callable[[Random, float], Pair]:
    def make(rng: Random, metres: float) -> Pair:
        way = _any(rng, metres)
        return way, made.detour(way, float(rng.uniform(0.1, 0.8)), share)
    return make


def _beside(off: float) -> Callable[[Random, float], Pair]:
    def make(rng: Random, metres: float) -> Pair:
        way = _any(rng, metres)
        return way, made.beside(way, off)
    return make


def _again(way: FloatArray) -> Pair:
    return way, way


def _back(rng: Random, metres: float) -> Pair:
    return _again(made.there_and_back(made.one_way(rng, metres / 2.0)))


def _start_missing(rng: Random, metres: float) -> Pair:
    way = _any(rng, metres)
    return way, made.part(way, 300.0 / metres, 1.0)


def _reverse(way: FloatArray) -> Pair:
    return way, way[::-1]


def _twice(rng: Random, metres: float) -> Pair:
    way = made.loop(rng, metres / 2.0)
    return way, made.joined(way, way)


def _inside(first: float, last: float) -> Callable[[Random, float], Pair]:
    def make(rng: Random, metres: float) -> Pair:
        way = _any(rng, metres)
        return way, made.part(way, first, last)
    return make


def _half(rng: Random, metres: float) -> Pair:
    """The same road for the first half, then another one."""
    way = made.one_way(rng, metres)
    half = made.part(way, 0.0, 0.5)
    turn = float(rng.choice((-1.0, 1.0))) * 1.2
    other = made.part(way, 0.5, 1.0) - half[-1]
    spun = np.column_stack((np.cos(turn) * other[:, 0] - np.sin(turn) * other[:, 1],
                            np.sin(turn) * other[:, 0] + np.cos(turn) * other[:, 1]))
    return way, made.joined(half, half[-1] + spun)


def _laps(a: int, b: int) -> Callable[[Random, float], Pair]:
    def make(rng: Random, metres: float) -> Pair:
        way = made.loop(rng, metres / a)
        return made.joined(*[way] * a), made.joined(*[way] * b)
    return make


def _elsewhere(rng: Random, metres: float) -> Pair:
    way = made.loop(rng, metres)
    return way, made.begun_at(way, float(rng.uniform(0.2, 0.8)))


def _blocks(rng: Random, _metres: float) -> Pair:
    """Two walks round different blocks beside one home."""
    town = made.Town(rng, blocks=14)
    row, column = 7, 7
    turns = [(1, 1), (1, -1), (-1, 1), (-1, -1)]
    first, second = rng.permutation(4)[:2]

    def round_(way: tuple[int, int]) -> FloatArray:
        down, side = way[0] * 2, way[1]
        return town.walk(rng, [(row, column), (row + down, column), (row + down, column + side),
                               (row, column + side), (row, column)])
    return round_(turns[first]), round_(turns[second])


def _shared(way: FloatArray, other: FloatArray) -> float:
    """How much of two ways is truly the same street: the smaller share of points within 10 m of the other."""
    apart = np.hypot(way[:, None, 0] - other[None, :, 0], way[:, None, 1] - other[None, :, 1])
    return float(min((apart.min(axis=1) < 10.0).mean(), (apart.min(axis=0) < 10.0).mean()))


def _streets(rng: Random, metres: float) -> Pair:
    """Two runs from one home that share 50 to 80 % of their streets: the second turns round elsewhere."""
    blocks = 40 if metres < 30_000 else 70
    town = made.Town(rng, blocks)
    home = town.corner_near(0.0, 0.0)
    while True:
        reach, turn = metres / 3.8, rng.uniform(0.0, 2.0 * np.pi)
        spots = [(reach * np.cos(a), reach * np.sin(a)) for a in (turn, turn + rng.uniform(0.5, 1.6))]
        moved = (spots[1][0] + rng.normal(0.0, reach / 4.0), spots[1][1] + rng.normal(0.0, reach / 4.0))
        a, b, c = (town.corner_near(*spot) for spot in (*spots, moved))
        luck = int(rng.integers(1 << 30))  # the same streets liked both times
        first = town.walk(np.random.default_rng(luck), [home, a, b, home])
        second = town.walk(np.random.default_rng(luck), [home, a, c, home])
        if 0.5 < _shared(first[::2], second[::2]) <= 0.8:
            return first, second


CASES: dict[str, tuple[str, Callable[[Random, float], Pair]]] = {
    AGAIN: (SAME, lambda r, m: _again(_any(r, m))),
    BACK: (SAME, _back),
    "detour 2 %": (SAME, _detour(0.02)),
    "detour 5 %": (SAME, _detour(0.05)),
    "start 300 m later": (SAME, _start_missing),
    "watch off for 3 %": (SAME, lambda r, m: _again(_any(r, m))),
    "loop, other way round": (NOT, lambda r, m: _reverse(made.loop(r, m))),
    "one way, backwards": (NOT, lambda r, m: _reverse(made.one_way(r, m))),
    "loop twice / once": (NOT, _twice),
    "half of it": (NOT, _inside(0.25, 0.75)),
    "road 100 m beside": (NOT, _beside(100.0)),
    "half the way shared": (NOT, _half),
    "round other blocks": (NOT, _blocks),
    "a fifth elsewhere": (NOT, _detour(0.20)),
    "50-80 % of the streets": (NOT, _streets),
    "detour 10 %": (FAIR, _detour(0.10)),
    "road 30 m beside": (FAIR, _beside(30.0)),
    "road 60 m beside": (FAIR, _beside(60.0)),
    "80 % of it": (FAIR, _inside(0.1, 0.9)),
    "5 laps / 6 laps": (FAIR, _laps(5, 6)),
    ELSEWHERE: (FAIR, _elsewhere),
}


def _shape(way: FloatArray, rng: Random, sky: made.Sky, sport: str, rough: float,
           watch_off: tuple[float, float] | None = None) -> RouteShape:
    shape = shape_of(made.recorded(way, rng, sky, sport=sport, rough=rough, watch_off=watch_off))
    assert shape is not None
    return shape


def _pairs_of(job: tuple[int, int, float]) -> list[dict[str, object]]:
    """Every case once in each place, at one length."""
    seed, which, rough = job
    metres, sport = LENGTHS[which]
    found: list[dict[str, object]] = []
    for number, (case, (truth, make)) in enumerate(CASES.items()):
        for place, sky in enumerate(made.SKIES):
            rng = np.random.default_rng([seed, which, number, place])  # its own luck, whatever else is tried
            first, second = make(rng, metres)
            off = (at := float(rng.uniform(0.1, 0.8)), at + 0.03) if case == "watch off for 3 %" else None
            a = _shape(first, rng, sky, sport, rough)
            b = _shape(second, rng, sky, sport, rough, off)
            found.append({
                "case": case, "truth": truth, "place": sky.name, "km": metres / 1000.0,
                "length": abs(a.metres - b.metres) / max(a.metres, b.metres),
                "comparable": a.comparable and b.comparable,
                "shares": [shares(a, b, near) for near in NEAR]})
    return found


def passes(row: dict[str, object], near: float, share: float, shifted: bool = False, *,
           limits: bool = True) -> bool:
    if limits and not row["comparable"]:
        return False
    both = row["shares"][NEAR.index(near)]  # type: ignore[index]
    return row["length"] <= length_allowed(share) and both[1 if shifted else 0] >= share  # type: ignore[operator]


def table(files: list[Path]) -> None:
    by_case: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in (row for file in files for row in json.loads(file.read_text())):
        by_case[str(row["case"])].append(row)

    def took(case: str, near: float, share: float, *, place: str = "", **how: bool) -> float:
        """How many of a case's pairs a rule takes for the same route, in per cent."""
        return 100.0 * float(np.mean([passes(row, near, share, **how) for row in by_case[case]
                                      if place in ("", row["place"])]))

    def grid(title: str, cell: Callable[[float, float], float], digits: int = 0) -> None:
        print(f"\n{title}\n| share | " + " | ".join(f"{near:.0f} m" for near in NEAR) + " |")
        print("|---|" + "---|" * len(NEAR))
        for share in SHARE:
            print(f"| {share:.0%} | " + " | ".join(f"{cell(near, share):.{digits}f}" for near in NEAR) + " |")

    words = {SAME: "same", NOT: "not", FAIR: "either"}
    for share in SHARE:
        print(f"\nShare {share:.0%}, lengths within {length_allowed(share):.0%}: % taken for the same route")
        print(f"| {'case':33} | " + " | ".join(f"{near:.0f} m" for near in NEAR) + " |")
        print("|---|" + "---|" * len(NEAR))
        for case, (truth, _) in CASES.items():
            print(f"| {case + ' (' + words[truth] + ')':33} | "
                  + " | ".join(f"{took(case, near, share):3.0f}" for near in NEAR) + " |")
    same, never, fair = ([case for case, (truth, _) in CASES.items() if truth == one]
                         for one in (SAME, NOT, FAIR))
    grid(f"Misses and false hits, % summed over the {len(same + never)} scored cases (0 is best)",
         lambda near, share: (sum(100.0 - took(case, near, share) for case in same)
                              + sum(took(case, near, share) for case in never)), 1)
    grid("The weakest place: % of plain repeats found", lambda near, share: min(
        (took(AGAIN, near, share, place=sky.name) + took(BACK, near, share, place=sky.name)) / 2.0
        for sky in made.SKIES))
    grid('The worst case of "must not be": % taken', lambda near, share: max(
        took(case, near, share) for case in never))
    grid("Taken of all that need not be the same, % summed (the strictest rule takes the fewest)",
         lambda near, share: sum(took(case, near, share) for case in never + fair if case != ELSEWHERE))
    for case in (ELSEWHERE, "loop, other way round", "one way, backwards", "loop twice / once",
                 "5 laps / 6 laps", "half the way shared"):
        grid(f"Loops begun elsewhere joined in, {case}: % taken",
             lambda near, share, case=case: took(case, near, share, shifted=True))  # type: ignore[misc]
    grid("Without the limits of size, round other blocks: % taken",
         lambda near, share: took("round other blocks", near, share, limits=False))
    print(f"\n{sum(len(rows) for rows in by_case.values())} pairs")


# ---------------------------------------------------------------- a made-up life

DONE = (24, 12, 7, 5, 4, 3, 3, 2, 2, 2)  # how often each favourite route is done
ONCE = 300  # different runs, each once


def _life(job: tuple[int, float, tuple[RouteRule, ...]]) -> dict[str, object]:
    """One home in a town, a life of runs. Each favourite is now and then done with a detour or a later
    start."""
    seed, rough, rules = job
    rng = np.random.default_rng([seed, 77])
    town = made.Town(rng)
    ways: list[tuple[int, FloatArray]] = []
    for name, times in enumerate(DONE):
        way = town.run(rng, float(rng.uniform(5_000, 14_000)))
        for _ in range(times):
            luck, one = rng.random(), way
            if luck < 0.15:
                one = made.detour(way, float(rng.uniform(0.1, 0.8)), 0.04)
            elif luck < 0.25:
                one = made.part(way, 200.0 / made.length_of(way), 1.0)
            ways.append((name, one))
    ways += [(-1 - n, town.run(rng, float(rng.uniform(4_000, 15_000)))) for n in range(ONCE)]
    shapes = [_shape(way, rng, made.TOWN, "running", rough) for _, way in ways]
    names = np.asarray([name for name, _ in ways])
    told = {}
    for rule in rules:
        found = routes_done_again(shapes, rule)
        wrong = sum(len({int(names[at]) for at in route}) > 1 for route in found)
        biggest = [max((sum(names[at] == name for at in route) for route in found), default=0)
                   for name in range(len(DONE))]
        told[rule.name] = {"counts": counts(found), "mixed": wrong, "biggest": biggest}
    return {"truth": [sum(t >= least for t in DONE) for least in (2, 3, 5, 10)], "rules": told}


def counts(found: list[tuple[int, ...]]) -> list[int]:
    return [sum(len(route) >= least for route in found) for least in (2, 3, 5, 10)]


def life(seeds: list[int], rough: float, workers: int, rules: tuple[RouteRule, ...]) -> None:
    with ProcessPoolExecutor(workers) as pool:
        lives = list(pool.map(_life, [(seed, rough, rules) for seed in seeds]))
    print(f"{len(lives)} lives, {sum(DONE)} runs on {len(DONE)} favourite routes and {ONCE} different ones "
          f"each; rough {rough}")
    print("| rule | routes done 2+ | 3+ | 5+ | 10+ | with a wrong run in them | a favourite's runs in one |")
    print("|---|---|---|---|---|---|---|")
    truth = lives[0]["truth"]
    print("| truth | " + " | ".join(str(n) for n in truth) + " | 0 | 100 % |")  # type: ignore[attr-defined]
    for rule in rules:
        mine = [one["rules"][rule.name] for one in lives]  # type: ignore[index]
        every = np.mean([m["counts"] for m in mine], axis=0)
        held = np.sum([m["biggest"] for m in mine]) / (sum(DONE) * len(lives))
        print(f"| {rule.name} | " + " | ".join(f"{n:.1f}" for n in every)
              + f" | {np.mean([m['mixed'] for m in mine]):.1f} | {held:.0%} |")


# ---------------------------------------------------------------- speed


def speed(lines: int) -> None:
    rng = np.random.default_rng(5)
    town = made.Town(rng)
    ways = [town.run(rng, float(rng.uniform(4_000, 25_000))) for _ in range(60)]
    often = [_shape(ways[0], rng, made.TOWN, "running", 1.0) for _ in range(40)]
    begin = time.perf_counter()
    for route in (made.recorded(ways[0], rng, made.TOWN) for _ in range(5)):
        shape_of(route)
    print(f"made ready (with its recording): {(time.perf_counter() - begin) / 5:.3f} s a line")
    others = (town.run(rng, float(rng.uniform(4_000, 25_000))) for _ in range(min(lines, 400)))
    many = [_shape(way, rng, made.OPEN, "running", 1.0) for way in others]
    # More lines than are worth making: the same ones, each a little to the side.
    varied = [_moved(many[n % len(many)], 30.0 * (n // len(many))) for n in range(lines)]
    same = [_moved(often[n % len(often)], 0.01 * n) for n in range(1000)]
    for name, those in ((f"{lines} lines round one home", varied), ("one route 1000 times", same)):
        for rule in RULES:
            for anywhere in (False, True):
                begin = time.perf_counter()
                found = routes_done_again(those, rule, anywhere=anywhere)
                print(f"{name}, {rule.name}{', loops joined' if anywhere else ''}: "
                      f"{time.perf_counter() - begin:.1f} s, {len(found)} routes")


def _moved(shape: RouteShape, metres: float) -> RouteShape:
    points = shape.points + np.asarray([metres, 0.0, 0.0])
    return RouteShape(points, shape.metres, shape.across_m, points[:3].tobytes())


def _seeds(text: str) -> list[int]:
    first, _, last = text.partition("-")
    return list(range(int(first), int(last or first) + 1))


def _rules(text: str) -> tuple[RouteRule, ...]:
    if not text:
        return RULES
    found = []
    for one in text.split(","):
        near, share = (float(number) for number in one.split("/"))
        found.append(RouteRule(f"{near:.0f} m, {share:.0f} %", near, share / 100.0,
                               length_allowed(share / 100.0)))
    return tuple(found)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("what", choices=("pairs", "table", "life", "speed"))
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--seeds", type=_seeds, default=_seeds("0-9"))
    parser.add_argument("--rough", type=float, default=1.0)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--rules", default="", help="instead of the engine's: 40/90,50/85 (metres/share)")
    parser.add_argument("--lines", type=int, default=3000)
    asked = parser.parse_args()
    if asked.what == "pairs":
        jobs = [(seed, which, asked.rough) for seed in asked.seeds for which in range(len(LENGTHS))]
        with ProcessPoolExecutor(asked.workers) as pool:
            rows = [row for part in pool.map(_pairs_of, jobs) for row in part]
        asked.out.write_text(json.dumps(rows))
        print(f"{len(rows)} pairs")
    elif asked.what == "table":
        table(asked.files)
    elif asked.what == "life":
        life(asked.seeds, asked.rough, asked.workers, _rules(asked.rules))
    else:
        speed(asked.lines)
    return 0


if __name__ == "__main__":
    sys.exit(main())
