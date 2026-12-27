"""How right are the progress answers? Made-up athletes whose truth is known
(``trailden_engine.testing.lives``).

    .venv/bin/python engine/scripts/progress_lives.py run --seeds 0-9 --out part1.json [--lives injury]
    .venv/bin/python engine/scripts/progress_lives.py table part1.json part2.json

``run`` takes about a second per life and seed on one core (4 processes; ``--workers``). ``--rough 1.6`` makes
everything that is not progress 1.6 times as large as we guess: what happens if life is messier than we think.
Every answer is asked every two weeks and held against the truth of the same two days.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Any

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np

from trailden_engine.progress.answer import AGAINST, follow
from trailden_engine.testing.lives import LIVES, MIXED, make_life

FLAT, REAL = 0.005, 0.04  # ln: a truth under the first is no change, over the second a real one
Row = list[Any]  # life, sport, seed, day, days back, verdict, why not, change, low, high, truth


def one(job: tuple[str, int, float]) -> list[Row]:
    name, seed, rough = job
    made = make_life(name, seed, rough=rough)
    followed = follow(made.markers)
    rows: list[Row] = []
    for family, truth in made.truth.items():
        for day in range(120, made.days, 14):
            for against, back in AGAINST.items():
                if day - back < 20:
                    continue
                told = followed.compare(family, made.first + timedelta(days=day), against, reasons=False)
                rows.append([name, family, seed, day, back, told.verdict, told.why_not, told.change, told.low,
                             told.high, float(truth[day] - truth[day - back])])
    return rows


def _share(mask: Any, of: Any) -> str:
    return f"{100 * float(np.mean(mask[of])):.1f}" if bool(of.any()) else "-"


def table(rows: Iterable[Row]) -> None:
    groups: dict[tuple[str, str, int], list[Row]] = defaultdict(list)
    for row in rows:
        groups[(row[0], row[1], row[4])].append(row)
    print("| life | sport | against | asks | had a range | range held | flat: better | flat: worse "
          "| flat: same | athletes ever told wrong | real 4 %+: said so | real: said the opposite "
          "| real: said same | half range |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    total = np.zeros(4)
    for (life, family, back), found in groups.items():
        verdict = np.asarray([r[5] for r in found])
        ranged = np.asarray([r[7] is not None for r in found])
        change, low, high = (np.asarray([math.nan if r[i] is None else math.log1p(r[i] / 100) for r in found])
                             for i in (7, 8, 9))
        truth, seed = np.asarray([r[10] for r in found]), np.asarray([r[2] for r in found])
        flat, real = np.abs(truth) < FLAT, np.abs(truth) >= REAL
        better, worse, same = verdict == "better", verdict == "worse", verdict == "same"
        right = (better & (truth > 0)) | (worse & (truth < 0))
        wrong = (better & (truth < FLAT)) | (worse & (truth > -FLAT))
        del change
        athletes = {int(s) for s in seed}
        fooled = {int(s) for s in seed[wrong]}
        print(f"| {life} | {family} | {back} d | {len(found)} | {_share(ranged, truth == truth)} "
              f"| {_share((low <= truth) & (truth <= high), ranged)} | {_share(better, flat)} "
              f"| {_share(worse, flat)} | {_share(same, flat)} | {len(fooled)} of {len(athletes)} "
              f"| {_share(right, real)} | {_share((better | worse) & ~right, real)} | {_share(same, real)} "
              f"| {100 * float(np.nanmean((high - low) / 2)) if ranged.any() else math.nan:.1f} |")
        total += [flat.sum(), (better & flat).sum(), (worse & flat).sum(), (same & flat).sum()]
    if total[0]:
        print(f"\nAll {total[0]:.0f} asks with a flat truth: better {100 * total[1] / total[0]:.2f} %, "
              f"worse {100 * total[2] / total[0]:.2f} %, same {100 * total[3] / total[0]:.0f} %.")


# The lives with a change over six weeks: when it starts, and which way it goes.
SHIFTS = {("swim_better", "swim"): (1100, 1), ("his_mix_moves", "swim"): (1100, 1),
          ("ride_better", "ride"): (1100, 1), ("his_mix_moves", "ride"): (1100, -1),
          ("ride_climbs_better", "ride"): (1100, 1), ("hike_better", "walk_hike"): (1100, 1),
          ("run_five_percent", "run"): (700, 1), ("two_sports", "run"): (700, 1),
          ("two_sports", "ride"): (700, -1), ("ride_partly_power", "ride"): (800, 1),
          ("ride_no_power", "ride"): (800, 1), ("ride_no_power_far", "ride"): (800, 1),
          ("hikes_better", "walk_hike"): (900, 1), ("pool_better", "swim"): (900, 1)}


def noticed(rows: Iterable[Row]) -> None:
    """How long until a change is called, counted from the middle of the six weeks it took."""
    when: dict[tuple[str, str], dict[int, float]] = defaultdict(dict)
    for life, family, seed, day, _back, verdict, *_ in rows:
        shift = SHIFTS.get((life, family))
        if shift is None:
            continue
        after = when[(life, family)]
        after.setdefault(seed, math.inf)
        middle = shift[0] + 21
        if middle <= day <= middle + 365 and verdict == ("better" if shift[1] > 0 else "worse"):
            after[seed] = min(after[seed], day - middle)
    print("\n| life | sport | athletes | told within half a year | within a year | half of them after |")
    print("|---|---|---|---|---|---|")
    for (life, family), after in when.items():
        days = np.asarray(sorted(after.values()))
        middle_one = float(np.median(days))
        print(f"| {life} | {family} | {len(days)} | {100 * float(np.mean(days <= 183)):.0f} % "
              f"| {100 * float(np.mean(days <= 365)):.0f} % "
              f"| {'not within a year' if math.isinf(middle_one) else f'{middle_one / 7:.0f} weeks'} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parts = parser.add_subparsers(dest="what", required=True)
    run = parts.add_parser("run")
    run.add_argument("--seeds", default="0-5")
    run.add_argument("--lives", nargs="*", default=list(MIXED), choices=LIVES)
    run.add_argument("--rough", type=float, default=1.0)
    run.add_argument("--workers", type=int, default=4)
    run.add_argument("--out", type=Path, required=True)
    shown = parts.add_parser("table")
    shown.add_argument("files", nargs="+", type=Path)
    asked = parser.parse_args()
    if asked.what == "run":
        first, last = (int(part) for part in asked.seeds.split("-"))
        jobs = [(name, seed, asked.rough) for name in asked.lives for seed in range(first, last + 1)]
        with ProcessPoolExecutor(asked.workers) as pool:
            rows = [row for found in pool.map(one, jobs, chunksize=2) for row in found]
        asked.out.write_text(json.dumps(rows))
        print(f"{len(jobs)} athletes, {len(rows)} asks")
        return
    rows = [row for file in asked.files for row in json.loads(file.read_text())]
    table(rows)
    noticed(rows)


if __name__ == "__main__":
    main()
