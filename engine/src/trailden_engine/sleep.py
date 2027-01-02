"""Sleep: which times in bed make a night, which day it belongs to, and what is usual for him.

Pure functions on what a source measured (``Stay``: one time in bed). Every moment is on the clock of the
place he slept at (the caller attaches the zone), so a day and a time are what his clock showed.

- **Of times in bed that overlap, one counts** (``one_at_a_time``): nobody is in two beds. The one its source
  still lists before one it seems to have dropped, then the one changed last.
- **A night in two parts is one**: with ``JOIN_MIN`` minutes or less between them. The time between counts as
  awake, and as getting up once more.
- **A night belongs to the day he wakes up on**: the date of its end.
- **A nap is no night**: less than ``NAP_UNDER_S`` asleep **and** over between 10:00 and midnight. Of what is
  left of a day the longest is its night; the rest is listed with the naps.
- **Usual** (``usual``): of the last ``USUAL_NIGHTS`` nights before a night that have the number, none older
  than ``USUAL_WITHIN_DAYS`` days, the middle value and the middle half (a quarter of the nights lie
  below it and a quarter above). Fewer than ``USUAL_AT_LEAST`` such nights: nothing is usual yet. A time of
  day is counted in minutes from the midnight his day begins with (23:15 the evening before is -45), so it
  never jumps at midnight.

The rule of "usual" holds for any numbers of a night (``usual_numbers``): the breathing machine's nights
(``readers.resmed``) are compared with it too. What is unusual in a night: ``unusual``, which compares with
the same nights.

Nothing here says that a number is good or bad.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from statistics import quantiles

JOIN_MIN = 60
OVERLAP_MIN = 10  # two stays may overlap by this much: two parts of a night, not two versions of one
NAP_UNDER_S = 3 * 3600
NAP_ENDS_FROM = time(10)  # until midnight
USUAL_NIGHTS = 28
USUAL_AT_LEAST = 7
USUAL_WITHIN_DAYS = 90


@dataclass(frozen=True, repr=False)
class Measured:
    """What was measured of a time in bed; None: not measured. Seconds, beats and breaths a minute, and
    milliseconds (``hrv_...``: how much the time between heartbeats varies, RMSSD, at its start and end)."""

    asleep_s: int
    in_bed_s: int | None = None
    light_s: int | None = None
    deep_s: int | None = None
    rem_s: int | None = None
    awake_s: int | None = None
    wake_ups: int | None = None  # in bed: getting up is not among them
    got_up: int | None = None
    to_sleep_s: int | None = None
    heart_rate: float | None = None
    lowest_heart_rate: float | None = None
    breathing: float | None = None
    snoring_s: int | None = None
    hrv_start: float | None = None
    hrv_end: float | None = None


@dataclass(frozen=True, repr=False)
class Stay:
    """One time in bed, as its source has it. ``changed``: when the source last changed it (any number that
    grows). ``listed``: False once a complete list of the source lacked it."""

    start: datetime
    end: datetime
    measured: Measured
    changed: int = 0
    listed: bool = True


@dataclass(frozen=True, repr=False)
class Sleep:
    """One sleep: a stay, or several with little between them."""

    start: datetime
    end: datetime
    measured: Measured
    parts: int = 1
    stays: tuple[tuple[datetime, datetime], ...] = ()  # each time in bed it is made of, by start

    @property
    def day(self) -> date:
        return self.end.date()


@dataclass(frozen=True, repr=False)
class SleepDay:
    day: date
    night: Sleep | None
    naps: tuple[Sleep, ...]  # by start: naps, and other sleeps shorter than the night


@dataclass(frozen=True)
class Usual:
    low: float
    middle: float
    high: float
    nights: int  # it is made from


# --- from stays to nights ----------------------------------------------------------------------------------
# Never one local moment minus another: with the same zone Python counts the hands of the clock, and is an
# hour off in the night the clocks change.


def seconds_between(earlier: datetime, later: datetime) -> float:
    return later.timestamp() - earlier.timestamp()


def one_at_a_time(stays: Sequence[Stay]) -> list[Stay]:
    """By start; of those that overlap, the one that counts."""
    kept: list[Stay] = []
    group: list[Stay] = []

    def settle() -> None:
        chosen: list[Stay] = []
        for one in sorted(group, reverse=True, key=lambda s: (
                s.listed, s.changed, s.measured.asleep_s, s.start.timestamp())):
            if all(_overlap(one, other) <= OVERLAP_MIN * 60 for other in chosen):
                chosen.append(one)
        kept.extend(sorted(chosen, key=lambda s: s.start.timestamp()))
        group.clear()

    until = float("-inf")
    for stay in sorted(stays, key=lambda s: (s.start.timestamp(), s.end.timestamp())):
        if stay.start.timestamp() >= until:
            settle()
        group.append(stay)
        until = max(until, stay.end.timestamp())
    settle()
    return kept


def _overlap(one: Stay, other: Stay) -> float:
    return min(one.end.timestamp(), other.end.timestamp()) - max(one.start.timestamp(),
                                                                 other.start.timestamp())


def joined(stays: Sequence[Stay]) -> list[Sleep]:
    """The sleeps they make, by start."""
    out: list[list[Stay]] = []
    for stay in one_at_a_time(stays):
        if out and seconds_between(out[-1][-1].end, stay.start) <= JOIN_MIN * 60:
            out[-1].append(stay)
        else:
            out.append([stay])
    return [_one(parts) for parts in out]


def _one(parts: Sequence[Stay]) -> Sleep:
    if len(parts) == 1:
        return Sleep(parts[0].start, parts[0].end, parts[0].measured, stays=((parts[0].start, parts[0].end),))
    all_of = [part.measured for part in parts]
    between = sum(max(0, int(seconds_between(earlier.end, later.start)))
                  for earlier, later in pairwise(parts))
    awake, got_up = _sum([m.awake_s for m in all_of]), _sum([m.got_up for m in all_of])
    lowest = [m.lowest_heart_rate for m in all_of if m.lowest_heart_rate is not None]
    asleep = sum(m.asleep_s for m in all_of)
    return Sleep(parts[0].start, max((part.end for part in parts), key=datetime.timestamp), Measured(
        asleep_s=asleep, in_bed_s=_sum([m.in_bed_s for m in all_of]),
        light_s=_sum([m.light_s for m in all_of]), deep_s=_sum([m.deep_s for m in all_of]),
        rem_s=_sum([m.rem_s for m in all_of]), awake_s=None if awake is None else awake + between,
        wake_ups=_sum([m.wake_ups for m in all_of]),
        got_up=None if got_up is None else got_up + len(parts) - 1, to_sleep_s=all_of[0].to_sleep_s,
        heart_rate=_average(all_of, lambda m: m.heart_rate), lowest_heart_rate=min(lowest, default=None),
        breathing=_average(all_of, lambda m: m.breathing), snoring_s=_sum([m.snoring_s for m in all_of]),
        hrv_start=all_of[0].hrv_start, hrv_end=all_of[-1].hrv_end), len(parts),
        tuple((part.start, part.end) for part in parts))


def _sum(values: Sequence[int | None]) -> int | None:
    """None when one part lacks it: a sum of the others would be too low."""
    there = [value for value in values if value is not None]
    return sum(there) if len(there) == len(values) else None


def _average(parts: Sequence[Measured], number: Callable[[Measured], float | None]) -> float | None:
    """Over the parts that have it, each by its time asleep."""
    there = [(value, max(1, m.asleep_s)) for m in parts if (value := number(m)) is not None]
    whole = sum(weight for _, weight in there)
    return sum(value * weight for value, weight in there) / whole if there else None


def is_nap(sleep: Sleep) -> bool:
    return sleep.measured.asleep_s < NAP_UNDER_S and sleep.end.time() >= NAP_ENDS_FROM


def by_day(stays: Sequence[Stay]) -> list[SleepDay]:
    """Every day with a sleep, oldest first."""
    days: dict[date, list[Sleep]] = {}
    for sleep in joined(stays):
        days.setdefault(sleep.day, []).append(sleep)
    out = []
    for day in sorted(days):
        night = max((sleep for sleep in days[day] if not is_nap(sleep)),
                    key=lambda sleep: sleep.measured.asleep_s, default=None)
        out.append(SleepDay(day, night, tuple(sleep for sleep in days[day] if sleep is not night)))
    return out


# --- what is usual -----------------------------------------------------------------------------------------


def clock_minutes(moment: datetime, day: date) -> float:
    """Minutes on his clock from the midnight ``day`` begins with; below 0: the evening before."""
    return (moment.replace(tzinfo=None) - datetime.combine(day, time.min)).total_seconds() / 60


# Every number of a night that can be compared.
NUMBERS: Mapping[str, Callable[[Sleep], float | None]] = {
    "start": lambda s: clock_minutes(s.start, s.day),
    "end": lambda s: clock_minutes(s.end, s.day),
    "asleep_s": lambda s: s.measured.asleep_s,
    "light_s": lambda s: s.measured.light_s,
    "deep_s": lambda s: s.measured.deep_s,
    "rem_s": lambda s: s.measured.rem_s,
    "awake_s": lambda s: s.measured.awake_s,
    "wake_ups": lambda s: s.measured.wake_ups,
    "got_up": lambda s: s.measured.got_up,
    "to_sleep_s": lambda s: s.measured.to_sleep_s,
    "heart_rate": lambda s: s.measured.heart_rate,
    "lowest_heart_rate": lambda s: s.measured.lowest_heart_rate,
    "breathing": lambda s: s.measured.breathing,
    "snoring_s": lambda s: s.measured.snoring_s,
    "hrv_start": lambda s: s.measured.hrv_start,
    "hrv_end": lambda s: s.measured.hrv_end,
}


def usual(nights: Sequence[Sleep], day: date) -> dict[str, Usual]:
    """What was usual before the night of ``day``, for each of ``NUMBERS`` that has enough nights.
    ``nights``: one a day, oldest first; later ones may be among them."""
    return usual_numbers([(night.day, night) for night in nights], NUMBERS, day)


def usual_numbers[N](nights: Sequence[tuple[date, N]], numbers: Mapping[str, Callable[[N], float | None]],
                     day: date) -> dict[str, Usual]:
    """The same for nights of any source: (the day it belongs to, the night), and how to read each number."""
    out = {}
    for name, number in numbers.items():
        found = last_before(nights, number, day)
        if len(found) >= USUAL_AT_LEAST:
            low, middle, high = quantiles(found, n=4, method="inclusive")
            out[name] = Usual(low, middle, high, len(found))
    return out


def last_before[N](nights: Sequence[tuple[date, N]], number: Callable[[N], float | None], day: date
                   ) -> list[float]:
    """The values a night of ``day`` is compared with, newest first: of the last ``USUAL_NIGHTS`` nights
    before it that have the number, none older than ``USUAL_WITHIN_DAYS`` days. ``nights``: oldest first."""
    since = day - timedelta(days=USUAL_WITHIN_DAYS)
    found: list[float] = []
    for when, night in reversed(nights):
        if when < since or len(found) == USUAL_NIGHTS:
            break
        if when < day and (value := number(night)) is not None:
            found.append(value)
    return found
