"""Swims whose watch was set to another pool.

A watch counts lengths and multiplies by the pool length it was given. Set to 25 m in a pool of 33 m it shows
every swim a quarter too slow, from the first length to the last, for as long as the setting stays. Nobody's
pace changes like that from one swim to the next, and the size gives it away: it is about what two pool
lengths differ by. ``NEEDED`` such swims in a row are taken for a wrong setting; a single one is left out as a
slip. After a long gap without swims nothing is claimed: then a pace may really have changed that much.

25 m against 25 yards differs by 9 % only, too near to what a hard month or a new stroke does: that is not
looked for (the two settings are never compared, so changing the setting makes no progress either)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from statistics import median

POOLS_M: tuple[float, ...] = (22.86, 25.0, 100.0 / 3.0, 50.0)
LEAST = 0.2  # ln: smaller differences between two pools aren't looked for
RATIOS: tuple[float, ...] = tuple(sorted(
    abs(math.log(a / b)) for i, a in enumerate(POOLS_M) for b in POOLS_M[:i]
    if abs(math.log(a / b)) >= LEAST))
NEEDED = 4  # swims in a row; one swim lies 5 to 7 % off the usual pace (the day, the sets), two in a row can
OFF = 0.12  # ln: how far off the usual pace each of them must be ...
NEAR = 0.1  # ... and how near their middle must come to such a difference
LAST = 8  # the swims that make the usual pace
LEAST_LAST = 3
GAP_DAYS = 90.0  # after so long without a swim the usual pace is read anew
ALONE = 99  # the setting of a single odd swim

SAME_TIME = 0.05  # ln: a length takes the same time as before


def _ratio(gap: float) -> float | None:
    """The difference between two pool lengths that ``gap`` comes near to, with its sign."""
    nearest = min(RATIOS, key=lambda ratio: abs(abs(gap) - ratio))
    return math.copysign(nearest, gap) if abs(gap) >= LEAST and abs(abs(gap) - nearest) <= NEAR else None


def settings_seen(values: Sequence[float], days: Sequence[float]) -> list[int]:
    """For each swim of one pool setting and one stroke, in time order, which real pool its pace belongs to: 0
    as at the start, another number after a jump, 0 again when it comes back, ``ALONE`` for a single odd one.
    A swim still to come can change what is said of the last ``NEEDED`` - 1 only."""
    out: list[int] = []
    last: list[float] = []  # the latest swims of the setting we are in
    odd: list[float] = []  # the swims since, when all of them are off to the same side
    moved = 0.0  # how far this setting's pace lies from the first one's
    for i, value in enumerate(values):
        if i and days[i] - days[i - 1] > GAP_DAYS:
            last, odd = [], []
        middle = median(last[-LAST:]) if len(last) >= LEAST_LAST else value
        gap = value - middle
        if abs(gap) < OFF:
            last += [v for v in odd if abs(v - middle) < LEAST] + [value]
            odd = []
            out.append(round(10 * moved))
            continue
        if odd and (odd[0] > middle) != (gap > 0):
            last += [v for v in odd if abs(v - middle) < LEAST]
            odd = []
        odd.append(value)
        out.append(ALONE if abs(gap) >= LEAST else round(10 * moved))
        jump = _ratio(median(odd) - middle) if len(odd) >= NEEDED else None
        if jump is not None:
            moved = 0.0 if abs(moved + jump) < LEAST else moved + jump
            out[-len(odd):] = [round(10 * moved)] * len(odd)
            last, odd = odd, []
        elif len(odd) >= LAST:  # it stays there, and no pool explains it: this is the pace now
            last, odd = odd, []
    return out


def same_time_other_setting(before: Sequence[float], before_m: float, after: Sequence[float],
                            after_m: float) -> bool:
    """Whether the pool setting changed and the time for one length didn't: then the pool is the same one, and
    one of the two settings is wrong. ``before`` and ``after``: ln(speed) of the last swims with the one and
    the first with the other."""
    if min(len(before), len(after)) < LEAST_LAST or abs(math.log(after_m / before_m)) < LEAST:
        return False
    took = [math.log(metres) - median(values)
            for values, metres in ((before, before_m), (after, after_m))]
    return abs(took[1] - took[0]) <= SAME_TIME
