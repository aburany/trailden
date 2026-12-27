"""How right are the progress answers? Made-up athletes whose truth is known, from two generators.

    .venv/bin/python engine/scripts/progress_lives.py run --seeds 0-9 --out part1.json [--lives his_flat]
    .venv/bin/python engine/scripts/progress_lives.py run --review --seeds 0-9 --out part2.json
    .venv/bin/python engine/scripts/progress_lives.py table part1.json part2.json
    .venv/bin/python engine/scripts/progress_lives.py year --seeds 0-9

The first generator is ours (``trailden_engine.testing.lives``: second by second, through the engine's own
cleaning). The second (``review_lives.py``, ``--review``) was written by the reviewer without knowing ours,
and is kept unchanged; ``Review`` below only sets its calendar to his real number of workouts a year
(``HIS_YEARS``), adds the lives it lacks, and says what a file would say (strokes, power meters). ``--sparse``
keeps the reviewer's own calendar (37 swims, 20 rides, 15 hikes a year).

Asked every four weeks: over the last three years, or from the change on (early 2025). ``--rough 1.6`` makes
everything in ours that is not progress 1.6 times as large as we guess.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np
import review_lives as theirs

from trailden_engine.model import PoolLength
from trailden_engine.progress import AGAINST, ActivityMarkers, AnswerSettings, by_hand, follow, verdict_en
from trailden_engine.testing.lives import HIS, HIS_FIRST, LIVES, MIXED, his_days, make_life

FLAT, REAL = 0.005, 0.04  # ln: a truth under the first is no change, over the second a real one
EVERY = 28
UP, DOWN = ("better", "faster"), ("worse", "slower")
Row = dict[str, Any]

# When things happen, in days since the first: what is asked before that says nothing about it.
_AT = (datetime(2025, 2, 1, tzinfo=HIS_FIRST.tzinfo) - HIS_FIRST).days
_ILL = (datetime(2025, 8, 1, tzinfo=HIS_FIRST.tzinfo) - HIS_FIRST).days
_END = (datetime(2026, 12, 27, tzinfo=HIS_FIRST.tzinfo) - HIS_FIRST).days


# ---------------------------------------------------------------- the reviewer's generator

_REAL_LENGTH = PoolLength
_NAMED = {"free": "freestyle", "pull": "freestyle", "breast": "breaststroke"}


def _length_named(active: bool, start: float, elapsed: float, timer: float) -> PoolLength:
    """A length as his generator makes it, with the stroke a watch would have written: right for crawl (a
    pull buoy can't be told from it) and breaststroke, anything for a drill."""
    inside = sys._getframe(1).f_locals
    kind = inside["k"] if inside["by"] is None else inside["kind"]
    guess = ("drill", "mixed", "freestyle")[int(elapsed * 1000) % 3]
    return _REAL_LENGTH(active, start, elapsed, timer, _NAMED.get(kind, guess) if active else None)


MORE_SWIM = {"drift3": "nothing changes, the effort drifts by 3 %", "drift4": "nothing changes, 4.5 %",
             "ill": "12 weeks ill from summer 2025, 8 % lost, back after four months",
             "gain6": "better by 6 % in a month from E"}
MORE_RIDE = {"ill": "the same", "gain8_slow": "better by 2 % a year"}
MORE_HIKE = {"gain_slow": "better by 2 % a year"}


def review_names() -> list[tuple[str, str]]:
    return [(sport, name) for sport, own, more in (
        ("swim", theirs.SWIM, MORE_SWIM), ("ride", theirs.RIDE, MORE_RIDE), ("climb", theirs.CLIMB, {}),
        ("hike", theirs.HIKE, MORE_HIKE)) for name in (*own, *more)]


def review(sport: str, name: str, seed: int, sparse: bool, named: bool) -> tuple[list[ActivityMarkers], Any]:
    """One life of the reviewer's generator. ``named``: with what a file says of strokes and meters."""
    typed: set[int] = set()
    ill = (_ILL, _ILL + 84)
    if not sparse:
        theirs.FIRST, theirs.DAYS, theirs.E = HIS_FIRST, _END, _AT
        done, typed = his_days(seed, {"swim": 0, "ride": 1, "climb": 1, "hike": 2}[sport])
        if name == "ill":
            done = {d for d in done if not ill[0] <= d < ill[1] or d % 25 == 0}
            typed = {d for d in typed if not ill[0] <= d < ill[1]}
        theirs.schedule = lambda *_: sorted(d for d in done if d < theirs.DAYS)
        theirs.ou.__defaults__ = (theirs.DAYS + 1,)
    theirs.PoolLength = _length_named if named else _REAL_LENGTH
    days = np.arange(theirs.DAYS)
    lost = np.interp(days, [ill[0], ill[1], ill[1] + 120], [0, -0.08, 0])
    if sport == "swim" and name in MORE_SWIM:
        rng = np.random.default_rng([79, seed])
        who = {"v": rng.uniform(.75, 1.1), "breast": rng.uniform(0, .25), "drill": rng.uniform(0, .15),
               "pull": rng.uniform(0, .1), "style": str(rng.choice(["steady", "sets", "mixed", "mixed"]))}
        habit = theirs.ou(rng, {"drift3": 0.03, "drift4": 0.045}.get(name, 0.015), 75)
        form = theirs.ou(rng, 0.008, 10)
        truth = {"ill": lost, "gain6": np.interp(days, [theirs.E, theirs.E + 30], [0, 0.06])}.get(
            name, np.zeros(theirs.DAYS))
        markers = [theirs.swim(rng, d, "flat", who, float(truth[d]) + form[d], habit[d])
                   for d in theirs.schedule(rng, 37, -0.3)]
    elif name in ("ill", "gain8_slow", "gain_slow"):
        markers, _ = theirs.life(sport, "flat", seed)
        truth = lost if name == "ill" else days / 365.25 * 0.02
        markers = [replace(m, markers=tuple(
            replace(k, value=k.value + float(truth[(m.start - theirs.FIRST).days])) for k in m.markers))
            for m in markers]
    else:
        markers, truth = theirs.life(sport, name, seed)
    if named and sport == "ride":
        after = theirs.FIRST + timedelta(days=theirs.E)
        markers = [replace(m, meter="m2" if m.start >= after and (
            name == "new_meter" or (name == "new_trainer" and m.markers[0].conditions["indoor"])) else "m1")
            for m in markers]
    if named and name == "altitude_week":  # over 2,500 m: the engine reads nothing there
        markers = [m for m in markers if m.markers[0].conditions["hills"] != 0.16]
    markers += [by_hand(theirs.FIRST + timedelta(days=d, hours=8), None, "swim") for d in typed]
    return markers, truth


FAMILY = {"swim": "swim", "ride": "ride", "climb": "ride", "hike": "walk_hike"}


# ---------------------------------------------------------------- asking


def _ask(life: str, seed: int, family: str, markers: list[ActivityMarkers], truth: Any, first: datetime,
         begin: int, settings: AnswerSettings | None) -> list[Row]:
    followed = follow(markers, settings)
    rows: list[Row] = []
    last = len(truth) - 1
    for day in range(begin, last, EVERY):
        when = first + timedelta(days=day)
        for against, back in AGAINST.items():
            if day - back < 0:
                continue
            told = followed.compare(family, when, against, reasons=False)
            rows.append({"life": life, "seed": seed, "sport": family, "day": day, "against": against,
                         "word": told.verdict, "why": told.why_not, "low": told.low, "high": told.high,
                         "truth": float(truth[day] - truth[day - back]),
                         "can": told.change is not None and followed.can_answer(family, when, against)})
    level = followed.years(family, first + timedelta(days=last))
    if level is not None:
        end = min((level.now - first).days, last)
        for point in level.points[:-1]:
            if point.change is not None:
                at = max((point.day - first).days, 0)
                rows.append({"life": life, "seed": seed, "sport": family, "years": round((end - at) / 365.25),
                             "low": point.low, "high": point.high, "truth": float(truth[at] - truth[end])})
    return rows


def one(job: tuple[Any, ...]) -> list[Row]:
    which, name, seed, rough, sparse, named, settings = job
    if which == "review":
        sport, life = name
        markers, truth = review(sport, life, seed, sparse, named)
        moved = life not in ("flat", "drift3", "drift4", "slow2", "gain8_slow", "gain_slow", "summer_fit",
                             "winter_trainer", "snow_winters")
        begin = theirs.E + 28 if moved else theirs.DAYS - 3 * 365
        return _ask(f"{sport} {life}", seed, FAMILY[sport], markers, truth, theirs.FIRST, begin, settings)
    made = make_life(name, seed, rough=rough)
    begin = made.days - 3 * 365 if name in ("his_flat", "his_slowly", "his_summer_form") else _AT + 28 \
        if name in HIS else 730
    return [row for family, truth in made.truth.items()
            for row in _ask(name, seed, family, made.markers, truth, made.first, begin, settings)]


def last_year(job: tuple[Any, ...]) -> list[Row]:
    """One athlete's last year, asked every week: what he would see today, and for how many weeks a word."""
    which, name, seed = job[:3]
    if which == "review":
        life = name[1]
        markers, truth = review(name[0], life, seed, False, True)
        of, first = {FAMILY[name[0]]: truth}, theirs.FIRST
    else:
        made = make_life(name, seed)
        markers, of, first, life = made.markers, made.truth, made.first, name
    followed = follow(markers)
    rows: list[Row] = []
    for family, truth in of.items():
        last = first + timedelta(days=len(truth) - 1)
        answers = [followed.answer(family, last - timedelta(days=7 * week)) for week in range(52)]
        words = [[c.verdict for c in a.comparisons if c.verdict != "cant_say"] for a in answers]
        halves = {c.against: (c.high - c.low) / 2 for c in answers[0].comparisons
                  if c.high is not None and c.low is not None}
        level = answers[0].level
        if level is not None:
            halves["line"] = float(np.mean([(p.high - p.low) / 2 for p in level.points[:-1]
                                            if p.high is not None and p.low is not None] or [math.nan]))
        told = None  # weeks from the change until a word says so
        for week in range(100 if name in ("his_better", "his_worse") else 0):
            answer = followed.answer(family, first + timedelta(days=_AT + 7 * week))
            if any(c.verdict in (UP if name == "his_better" else DOWN) for c in answer.comparisons):
                told = week
                break
        rows.append({"life": f"{which}: {life}", "sport": family, "level": level is not None,
                     "weeks": sum(map(bool, words)),
                     "not_same": sum(any(w != "same" for w in week) for week in words),
                     "today": bool(words[0]), "halves": halves, "told": told,
                     "said": [verdict_en(c) for c in answers[0].comparisons]})
    return rows


def show_last_year(rows: list[Row]) -> None:
    print("| life | sport | athletes with a level | half of the range today: 1 / 3 / 5 years / the line "
          "| a word today | weeks of the last year with a word | of them not only \"the same\" "
          "| told after (half of the athletes) |")
    print("|" + "---|" * 8)
    by: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for row in rows:
        by[row["life"], row["sport"]].append(row)
    for (life, sport), found in by.items():
        halves = [[r["halves"][a] for r in found if not math.isnan(r["halves"].get(a, math.nan))]
                  for a in (*ASKED, "line")]
        half = " / ".join(f"{float(np.median(some)):.1f} %" if some else "-" for some in halves)
        late = sorted(10**6 if r["told"] is None else r["told"] for r in found)[(len(found) - 1) // 2]
        moved = life.endswith(("_better", "_worse"))
        after = "-" if not moved or sport == "walk_hike" else "not told" if late == 10**6 else f"{late} weeks"
        print(f"| {life} | {sport} | {sum(r['level'] for r in found)} of {len(found)} | {half} "
              f"| {sum(r['today'] for r in found)} | {np.mean([r['weeks'] for r in found]):.0f} "
              f"| {np.mean([r['not_same'] for r in found]):.0f} | {after} |")
    said = Counter(text for row in rows for text in row["said"])
    print("\nWhat stood there today:", ", ".join(f"{text} ({n})" for text, n in said.most_common()))


# ---------------------------------------------------------------- the tables


def _in_percent(count: float, of: float) -> str:
    return f"{100 * count / of:.1f}" if of else "-"


def _held(rows: list[Row]) -> float:
    return sum(r["low"] <= 100 * math.expm1(r["truth"]) <= r["high"] for r in rows)


ASKED = ("a_year", "three_years", "five_years")


def _cells(found: dict[str, list[Row]]) -> list[str]:
    """One line of the table: each cell for a year, three and five years ago."""
    told: list[list[str]] = [[] for _ in range(7)]
    fooled: set[int] = set()
    for against in ASKED:
        rows = found.get(against, [])
        ranged = [r for r in rows if r["low"] is not None]
        still = [r for r in rows if abs(r["truth"]) < FLAT]
        real = [r for r in rows if abs(r["truth"]) >= REAL]
        wrong = [r for r in still if r["word"] in UP + DOWN]
        turned = [r for r in rows if abs(r["truth"]) > FLAT
                  and r["word"] in (DOWN if r["truth"] > 0 else UP)]
        fooled |= {r["seed"] for r in wrong + turned}
        right = [r for r in real if r["word"] in (UP if r["truth"] > 0 else DOWN)]
        for cell, (count, of) in zip(told, (
                (len(ranged), len(rows)), (_held(ranged), len(ranged)), (len(wrong), len(still)),
                (sum(r["word"] == "same" for r in still), len(still)), (len(right), len(real)),
                (sum(r["word"] != "cant_say" for r in rows), len(rows))), strict=False):
            cell.append(f"{100 * count / of:.0f}" if of else "-")
        half = sum(r["high"] - r["low"] for r in ranged) / 2 / len(ranged) if ranged else math.nan
        told[6].append("-" if math.isnan(half) else f"{half:.1f}")
    seeds = {r["seed"] for rows in found.values() for r in rows}
    had, held, wrong_, same, right_, any_, half_ = (" / ".join(cell) for cell in told)
    return [had, held, half_, wrong_, f"{len(fooled)} of {len(seeds)}", same, right_, any_]


def table(rows: Iterable[Row]) -> None:
    asked: dict[tuple[str, str], dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
    seen: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for row in rows:
        if "years" in row:
            seen[row["life"], row["sport"]].append(row)
        else:
            asked[row["life"], row["sport"]][row["against"]].append(row)
    print("Percent of the times asked, against a year / three / five years ago.\n")
    print("| life | sport | had a range | range held | half of the range | false word | athletes ever told "
          "wrong | flat: the same | real 4 %+: right word | any word |")
    print("|" + "---|" * 10)
    for (life, sport), found in asked.items():
        print(f"| {life} | {sport} | {' | '.join(_cells(found))} |")
    print("\nAgainst 90 days ago: how often there are enough workouts to ask at all, and a false word if it "
          "were asked anyway")
    print("| life | sport | enough | false word | real 4 %+: right word |")
    print("|---|---|---|---|---|")
    for (life, sport), found in asked.items():
        some = found.get("90_days", [])
        still = [r for r in some if abs(r["truth"]) < FLAT]
        real = [r for r in some if abs(r["truth"]) >= REAL]
        print(f"| {life} | {sport} | {_in_percent(sum(r['can'] for r in some), len(some))} "
              f"| {_in_percent(sum(r['word'] in UP + DOWN for r in still), len(still))} "
              f"| {_in_percent(sum(r['word'] in (UP if r['truth'] > 0 else DOWN) for r in real), len(real))} "
              "|")
    print("\nThe level over the years, seen from the last day, by years back: how often the 80 % range held "
          "the truth / how often it lay wholly over or under today's level")
    print("| life | sport | athletes with a level | 1 | 2 | 3 | 4 | 5 | half of the range |")
    print("|" + "---|" * 9)
    for (life, sport), rows_ in seen.items():
        cells = []
        for back in range(1, 6):
            some = [r for r in rows_ if r["years"] == back]
            clear = sum(r["low"] > 0 or r["high"] < 0 for r in some)
            cells.append(f"{100 * _held(some) / len(some):.0f} / {100 * clear / len(some):.0f}"
                         if some else "-")
        half = sum(r["high"] - r["low"] for r in rows_) / 2 / len(rows_)
        print(f"| {life} | {sport} | {len({r['seed'] for r in rows_})} | {' | '.join(cells)} | {half:.1f} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parts = parser.add_subparsers(dest="what", required=True)
    run = parts.add_parser("run")
    run.add_argument("--seeds", default="0-5")
    run.add_argument("--lives", nargs="*", default=None, help=f"ours: {', '.join(LIVES)}; or sport:name")
    run.add_argument("--few", action="store_true", help="ours: the lives with few workouts, and the runners")
    run.add_argument("--review", action="store_true")
    run.add_argument("--sparse", action="store_true")
    run.add_argument("--unnamed", action="store_true", help="the reviewer's: files name no stroke, no meter")
    run.add_argument("--rough", type=float, default=1.0)
    run.add_argument("--workers", type=int, default=4)
    run.add_argument("--out", type=Path, required=True)
    year = parts.add_parser("year", help="what he would see today, and in how many weeks of the last year")
    year.add_argument("--seeds", default="0-5")
    year.add_argument("--workers", type=int, default=4)
    shown = parts.add_parser("table")
    shown.add_argument("files", nargs="+", type=Path)
    asked = parser.parse_args()
    if asked.what == "table":
        table([row for file in asked.files for row in json.loads(file.read_text())])
        return
    first, last = (int(part) for part in asked.seeds.split("-"))
    if asked.what == "year":
        wanted: list[tuple[str, Any]] = [("ours", n) for n in ("his_flat", "his_better", "his_worse",
                                                               "his_slowly")]
        wanted += [("review", n) for n in (("swim", "flat"), ("swim", "gain6"), ("ride", "flat"),
                                           ("ride", "real8"), ("hike", "flat"))]
        with ProcessPoolExecutor(asked.workers) as pool:
            show_last_year([row for found in pool.map(last_year, [
                (*life, seed) for life in wanted for seed in range(first, last + 1)]) for row in found])
        return
    names: list[Any] = asked.lives or list(MIXED if asked.few else HIS)
    if asked.review:
        names = [tuple(n.split(":")) for n in asked.lives] if asked.lives else review_names()
    jobs = [("review" if asked.review else "ours", name, seed, asked.rough, asked.sparse, not asked.unnamed,
             None) for name in names for seed in range(first, last + 1)]
    with ProcessPoolExecutor(asked.workers) as pool:
        rows = [row for found in pool.map(one, jobs, chunksize=2) for row in found]
    asked.out.write_text(json.dumps(rows))
    print(f"{len(jobs)} athletes, {len(rows)} rows")


if __name__ == "__main__":
    main()
