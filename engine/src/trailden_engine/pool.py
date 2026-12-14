"""A pool swim's lengths: the distance they give, where they lie on the clock, and the best efforts.

A pool watch counts lengths. It writes one ``length`` message per length swum (``active``) and per rest at the
wall (``idle``), and the pool's length into the session. In most files that is the only place the distance is:
the ``record`` messages carry none. ``PoolSwim`` (``model``) holds what the reader took from them.

**The distance** is the active lengths times the pool's length. The FIT profile keeps the pool's length in
metres (``session.pool_length``, scale 100, units m): a 25 yd pool is 22.86, and its unit (``statute``) only
says how the watch shows it. So nothing is converted here.

**Where a length lies on the clock** (``layout``). Seen in a real Garmin file (a public sample, a
Forerunner 735XT lap swim): a length's ``start_time`` is in whole seconds, its ``total_elapsed_time`` in
milliseconds, and the next length starts where it ends, give or take a second of rounding. Its ``timestamp``
is **not** its end: the watch writes the message 1 to 33 seconds late. So:

- a length runs from its start for its elapsed time; the message's ``timestamp`` is never read;
- a length that starts within ``LAY_SLACK_S`` of the end of the one before starts exactly there (the lengths
  then add up to the millisecond, with no second counted twice); one that starts later starts at its own
  ``start_time`` (the timer was paused in between);
- a length that starts more than ``LAY_SLACK_S`` before the end of the one before is out of order: the
  lengths of that file are not laid on the clock at all. Neither are they when an active length lacks its
  ``start_time`` or its ``total_elapsed_time``. Nothing is guessed.

**Second by second** (``spread``). Each active length adds the pool's length, spread evenly over its own
seconds of the 1 Hz grid (the seconds the timer ran). A rest adds nothing: its seconds read 0 m and 0 m/s, not
"unknown". Only for lengths that are laid on the clock. **A length the recording cuts short keeps its own
speed**: when fewer of its seconds are on the grid than it took (it starts before the first second or ends
after the last, or the records' timer was stopped inside it), the seconds that are there get the pool's
length over the length's own time (its timer time; its elapsed time when it has none, or one of 0 or above
its elapsed time), and the seconds outside carry nothing. So the grid then holds fewer metres than the watch
counted; the count (``distance_m``) stays the watch's. A length never puts more than the pool's length on the
grid.

**Best efforts by distance** (``length_effort``). A distance takes whole active lengths in a row:
``lengths_needed`` (the pool's length is kept to 0.01 m, so three lengths of a 33 1/3 m pool make 100 m; five
lengths of 25 yd, 114.3 m, make 100 m). Two clocks:

- **swim time**: the fastest such run, its lengths' own timer times added up. The rests at the wall between
  them are left out. This is the effort's value.
- **race clock**: the fastest such run from the start of its first length to the end of its last, the rests
  between them in. It may be another run. Only when the lengths are laid on the clock. A run whose race
  clock comes out below its own swim time (a length whose timer time is above its elapsed time) has none. A
  start within ``LAY_SLACK_S`` of the end before is moved onto that end, so for a watch that leaves real gaps
  under 2 s between lengths and writes no rest for them, the race clock is up to 2 s short per gap.

A swim with an active length that lacks its timer time, or has one of 0, has no effort by distance: a faster
run could hide behind the missing time.

**The one cleaning the lengths get.** The lengths are the watch's own count and are taken as they are, with
one exception: a run that holds an active length faster than the swim top speed the engine already uses for
its speed streams (``load.grade``, 2.5 m/s: 25 m in under 10 s) gives no time, on either clock. Such a
"length" is a turn the watch counted twice, and it would make a time nobody swims. The distance (the count)
stays the watch's, and the runs without it keep their times.

**Moving time** (``swim_s``; Ákos, 14 Dec: as Garmin's activity page and Strava do). A pool swim's moving time
leaves the rests at the wall out: its active lengths' own times added up (each one's own time as above: its
timer time; its elapsed time when it has none, one of 0, or one above its elapsed time). Only for lengths laid
on the clock. The records' stage A takes it as the workout's moving time, never above the timer's seconds of
the records (``records.efforts``); the load keeps its own seconds.

Everything here prints nothing and puts no value into an error.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from trailden_engine.model import BoolArray, FloatArray, PoolLength, PoolSwim

# A length may start this long before or after the end of the one before and still follow it directly: the
# start is in whole seconds, the durations in milliseconds (seen: up to 1.1 s either way).
LAY_SLACK_S = 2.0
# FIT keeps the pool length to 0.01 m: a length may be up to half a hundredth longer than it says.
POOL_ROUNDING_M = 0.005
TIE_TOLERANCE_S = 1e-9  # two runs whose times differ by less take the same time: the earlier is taken
# The race clock is worked out from epoch seconds (float steps of about 2e-7 s there), swim time from the
# times themselves: without a rest the two are the same number, give or take that. FIT keeps each length's
# two times to a millisecond, so a watch may write the timer time a tick above the elapsed time: a run may
# come out this much below its swim time for each of its lengths, and once more (``length_effort``).
CLOCK_TOLERANCE_S = 1e-3
SWIM = "swim"  # the family whose top speed is the lengths' one cleaning

Span = tuple[float, float]  # a length on the clock: [start, end) in epoch seconds


def _time(value: object) -> float | None:
    """A finite number as float, else None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _duration(value: object) -> float | None:
    """A duration of 0 or more seconds, else None."""
    number = _time(value)
    return number if number is not None and number >= 0 else None


def _timer(value: object) -> float | None:
    """A length's timer time when it is above 0; else None: a time of 0 says as little as none."""
    number = _duration(value)
    return number if number is not None and number > 0 else None


def swim_top_mps() -> float:
    """The swim top speed the engine cleans its speed streams with (``load.grade``): the one number."""
    from trailden_engine.load.grade import top_speed_for  # here: the load package imports this module

    return top_speed_for(SWIM)


def active_count(pool: PoolSwim) -> int:
    return sum(1 for length in pool.lengths if length.active)


def distance_m(pool: PoolSwim) -> float:
    """The distance the watch counted: the active lengths times the pool's length."""
    return active_count(pool) * float(pool.pool_m)


def lengths_needed(metres: float, pool_m: float) -> int:
    """The whole active lengths that make ``metres`` in a pool of ``pool_m`` (as FIT keeps it, to 0.01 m)."""
    return math.ceil(metres / (pool_m + POOL_ROUNDING_M) - 1e-9)


def layout(pool: PoolSwim) -> tuple[Span | None, ...] | None:
    """Where each length lies on the clock (the module text), in file order: its ``(start, end)`` in epoch
    seconds, or None for a rest the file gives no times for. None for the whole swim when its lengths can't be
    laid: an active length without its times, or lengths out of order."""
    spans: list[Span | None] = []
    before: float | None = None
    for length in pool.lengths:
        start, elapsed = _time(length.start), _duration(length.elapsed_s)
        if start is None or elapsed is None:
            if length.active:
                return None
            spans.append(None)
            continue
        if before is not None:
            if start < before - LAY_SLACK_S:
                return None
            if start <= before + LAY_SLACK_S:
                start = before
        before = start + elapsed
        spans.append((start, before))
    return tuple(spans)


def is_laid(pool: PoolSwim) -> bool:
    """Whether the lengths are laid on the clock: then the streams' distance and speed are theirs."""
    return layout(pool) is not None


def _own_s(length: PoolLength, span: Span) -> float:
    """A length's own time (the module text): its timer time; its elapsed time on the clock when it has none,
    one of 0, or one above its elapsed time."""
    elapsed = span[1] - span[0]
    timer = _timer(length.timer_s)
    return timer if timer is not None and timer <= elapsed else elapsed


def swim_s(pool: PoolSwim) -> float | None:
    """A pool swim's moving time (the module text): its active lengths' own times added up, the rests at the
    wall left out. None: the lengths can't be laid on the clock."""
    spans = layout(pool)
    if spans is None:
        return None
    return math.fsum(_own_s(length, span) for length, span in zip(pool.lengths, spans, strict=True)
                     if length.active and span is not None)


def spread(pool: PoolSwim, start_epoch: int, active: BoolArray) -> tuple[FloatArray, FloatArray] | None:
    """The distance and the speed of the 1 Hz grid, from the lengths (the module text): the cumulative
    distance at each second of the grid, and the metres swum during it (NaN while the timer was stopped).
    ``active`` is the grid's timer seconds. None when the lengths are not laid on the clock."""
    spans = layout(pool)
    if spans is None:
        return None
    n = int(active.shape[0])
    moved: FloatArray = np.zeros(n, dtype=np.float64)
    pool_m = float(pool.pool_m)
    for length, span in zip(pool.lengths, spans, strict=True):
        if not length.active or span is None:
            continue
        low, high = span[0] - start_epoch, span[1] - start_epoch  # on the grid: second i is [i, i + 1)
        first, last = max(math.floor(low), 0), min(math.ceil(high), n)
        if last <= first:
            continue
        seconds = np.arange(first, last, dtype=np.float64)
        share = np.clip(np.minimum(high, seconds + 1.0) - np.maximum(low, seconds), 0.0, None)
        share[~active[first:last]] = 0.0
        total = float(share.sum())
        if total > 0:
            # Never fewer seconds than the length's own time take its metres (the module text).
            moved[first:last] += pool_m * share / max(total, _own_s(length, span))
    distance: FloatArray = np.concatenate(([0.0], np.cumsum(moved)[:-1])) if n else moved.copy()
    speed: FloatArray = np.where(active, moved, np.nan)
    return distance, speed


@dataclass(frozen=True, repr=False)
class LengthEffort:
    """A pool swim's best effort over one distance (the module text). It prints no time."""

    swim_s: float  # the fastest run of lengths on swim time: the effort's value
    starts_at: float | None  # where that run starts on the clock (epoch seconds); None: lengths not laid
    race_s: float | None  # the fastest run on the race clock; None: no run has one

    def __repr__(self) -> str:
        return f"LengthEffort(laid={self.starts_at is not None}, race_clock={self.race_s is not None})"


def length_effort(pool: PoolSwim, metres: float) -> LengthEffort | None:
    """The best effort over ``metres``, or None: too few active lengths, an active length without its timer
    time (or with one of 0), or no run without a length faster than a swimmer (the module text)."""
    numbers = [number for number, length in enumerate(pool.lengths) if length.active]
    pool_m = float(pool.pool_m)
    needed = lengths_needed(float(metres), pool_m)
    if needed < 1 or needed > len(numbers):
        return None
    timers = [_timer(pool.lengths[number].timer_s) for number in numbers]
    if any(timer is None for timer in timers):
        return None
    times = np.asarray(timers, dtype=np.float64)
    summed = np.concatenate(([0.0], np.cumsum(times)))
    swim = summed[needed:] - summed[:-needed]  # the run that starts at each active length
    # The runs with a length no swimmer swims: out, on both clocks.
    fast = np.concatenate(([0], np.cumsum(pool_m > swim_top_mps() * times)))
    clean = (fast[needed:] - fast[:-needed]) == 0
    usable = (swim > 0) & clean
    if not bool(usable.any()):
        return None
    best = float(swim[usable].min())
    first = int(np.flatnonzero(usable & (swim <= best + TIE_TOLERANCE_S))[0])
    spans = layout(pool)
    starts_at: float | None = None
    race_s: float | None = None
    if spans is not None:
        laid = [spans[number] for number in numbers]
        begins = np.asarray([span[0] if span is not None else math.nan for span in laid], dtype=np.float64)
        ends = np.asarray([span[1] if span is not None else math.nan for span in laid], dtype=np.float64)
        race = ends[needed - 1:] - begins[:len(numbers) - needed + 1]
        # A run's race clock is never below its own swim time: one that comes out so (by more than a tick a
        # length, review 2 K1) has none. Inside that margin the two are one time worked out two ways, and the
        # race clock is the swim time (else a page that rounds each to whole seconds could show it faster).
        floor = swim - CLOCK_TOLERANCE_S * (needed + 1)
        keep = np.isfinite(race) & (race > 0) & clean & (race >= floor)
        taken = np.maximum(race, swim)[keep]
        race_s = float(taken.min()) if taken.shape[0] else None
        starts_at = float(begins[first]) if math.isfinite(float(begins[first])) else None
    return LengthEffort(best, starts_at, race_s)


__all__ = ["CLOCK_TOLERANCE_S", "LAY_SLACK_S", "POOL_ROUNDING_M", "LengthEffort", "Span", "active_count",
           "distance_m", "is_laid", "layout", "length_effort", "lengths_needed", "spread", "swim_s",
           "swim_top_mps"]
