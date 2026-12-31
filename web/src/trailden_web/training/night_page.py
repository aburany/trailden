"""One night's own view on the page "Sleep": what the mat measured and what the ResMed machine noted, on one
time line (``api/sleep.py``, ``GET sleep/night``).

**The mat's part** is ``sleep``'s, with what was usual before that night. **The machine's** is its stored row
(``nights``), with what was usual of its own nights by the same rule (``trailden_engine.sleep``).

**The line** counts seconds that really passed from its start, and its hours are read from the clock of the
place he slept at (the mat's night says it, else his home zone): a clock change moves nothing. It holds the
mat's night (without one: the machine's longest use), every use with ``APART`` or less to that or to the next
one, and whatever else falls between the two ends. A use far from that, a nap in the afternoon before, is
named and not drawn: the night would be too small to read. It counts in the machine's hours all the same.

**An event runs from its start to its end.** The machine writes its end; ``resmed.event_start_s`` says when it
began. One between the line's ends is on it. Any other belongs to the use nearest to it: a recording counts in
whole minutes, so an event of its last seconds lies just after it. With a use that isn't on the line, or far
from the line because its own recording is lost, it is counted and not drawn.

**A night that isn't whole** has no events an hour of ours (``MachineNight.per_hour``), nor by kind. The
machine's own number for it is given when the card has one. When whole recordings are missing, its hours are
the machine's own (``MachineNight.mask_s``), and nobody knows how often the mask was put on, or when it came
off for the last time.

**Recordings that overlap** (``Machine.overlap``): the mask can't have been on twice at once, so the machine's
clock was set in between. The hours count each recording, as the machine does; the times of one are off.

Nothing here says that a number is good or bad, or which of the two is right. Nothing is logged.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from django.db.models import Max, Min

from trailden_engine import sleep as engine
from trailden_engine.readers.resmed import COUNTED_KINDS, EventKind, event_start_s
from trailden_engine.sleep import USUAL_WITHIN_DAYS, SleepDay, Usual
from trailden_web.core.models import Athlete
from trailden_web.training import days, nights, sleep
from trailden_web.training.models import MachineNight, MatNight

APART = timedelta(hours=3)
EVENING = time(18)  # a card whose last use ended before it was probably copied before that night
STEP = timedelta(minutes=15)  # the line begins and ends on one; every zone's full hours are on them


@dataclass(frozen=True, repr=False)
class Span:
    """Where on the line, in seconds after its start, and when."""

    at_s: int
    length_s: int
    start: datetime
    end: datetime


@dataclass(frozen=True, repr=False)
class Event:
    kind: EventKind
    start: datetime
    length_s: int
    at_s: int | None  # where it begins on the line; None: in a use that isn't on it


@dataclass(frozen=True, repr=False)
class Line:
    start: datetime
    length_s: int
    hours: list[tuple[int, str]]  # the full hours: where, and what the clock said
    in_bed: list[Span]  # each time in bed of the mat's night
    asleep: tuple[int, datetime] | None  # where and when the mat says he fell asleep
    mask: list[Span]


@dataclass(frozen=True, repr=False)
class Machine:
    row: MachineNight
    usual: dict[str, Usual]  # ``NUMBERS``
    kinds: dict[EventKind, tuple[int, float | None]]  # how many, and how many an hour (None: not whole)
    events: list[Event]  # by start
    apart: list[tuple[datetime, datetime]]  # the uses that are not on the line
    overlap: bool
    before_the_night: bool  # the card's last night, and all of it is from the afternoon before
    # Both have the night: how long after the start of the time in bed the mask went on, and how long before
    # its end it came off for the last time (below 0: before, after). Of the uses on the line.
    on_after_s: int | None
    off_before_s: int | None


@dataclass(frozen=True, repr=False)
class NightPage:
    day: date
    today: date
    mat: SleepDay | None
    usual: dict[str, Usual]
    machine: Machine | None
    line: Line | None  # when the machine has the night
    mat_since: date | None  # his first night on the mat, about; None: he has none
    machine_until: date | None  # the last night of the card; None: there is none
    unreadable: int  # so many of the mat's nights up to this one can't be opened


def _of_kind(kind: EventKind) -> Callable[[MachineNight], float | None]:
    return lambda row: len(row.events.get(kind.value, ())) * 3600 / row.use_s if row.whole else None


# Every number of the machine's that is compared with the usual one.
NUMBERS: Mapping[str, Callable[[MachineNight], float | None]] = {
    "use_s": lambda row: row.mask_s,
    "put_on": lambda row: len(row.uses) if row.mask_s == row.use_s else None,
    "per_hour": lambda row: row.per_hour,
    "leak_median": lambda row: row.leak_median,
    "leak_95": lambda row: row.leak_95,
    **{kind.value: _of_kind(kind) for kind in EventKind},
}


def read(athlete: Athlete, day: date) -> NightPage:
    """Five queries: the home zone, the mat's nights and the machine's up to this one as far back as "usual"
    looks, since when there are any of the mat's, and until when of the machine's."""
    home = days.home_zone_of(athlete)
    since = day - timedelta(days=USUAL_WITHIN_DAYS)
    found = sleep.read(athlete, home=home, first=since, last=day)
    mat = found.days[-1] if found.days and found.days[-1].day == day else None
    rows = nights.whole_between(athlete, since, day)
    row = rows[-1] if rows and rows[-1].day == day else None
    until = MachineNight.objects.of(athlete).aggregate(last=Max("day"))["last"]
    line, machine = None, None
    if row is not None:
        line, machine = _together(row, None if mat is None else mat.night, rows, home, until)
    return NightPage(
        day, found.today, mat, {} if mat is None or mat.night is None else found.usual_before(day), machine,
        line, MatNight.objects.of(athlete).aggregate(first=Min("ended_on"))["first"], until, found.unreadable)


def main_stretch(uses: Sequence[tuple[datetime, datetime]], bed: tuple[datetime, datetime] | None
                 ) -> tuple[datetime, datetime]:
    """From when to when the time in bed goes (None: the longest use), with every use that has ``APART`` or
    less to it."""
    first, last = bed or max(uses, key=lambda use: use[1] - use[0])
    for start, end in sorted(uses, reverse=True):
        if start <= last and first - end <= APART:
            first = min(first, start)
    for start, end in sorted(uses):
        if end >= first and start - last <= APART:
            last = max(last, end)
    return first, last


def _together(row: MachineNight, night: engine.Sleep | None, rows: Sequence[MachineNight], home: tzinfo,
              until: date | None) -> tuple[Line, Machine]:
    zone = home if night is None or night.start.tzinfo is None else night.start.tzinfo
    began = row.began_at.astimezone(UTC)
    uses = [(began + timedelta(seconds=start), began + timedelta(seconds=start + length))
            for start, length in row.uses]
    stays = [] if night is None else [(start.astimezone(UTC), end.astimezone(UTC))
                                      for start, end in night.stays]
    first, last = main_stretch(uses, (stays[0][0], max(end for _, end in stays)) if stays else None)
    on_line = [start < last and end > first for start, end in uses]
    drawn = [use for use, on in zip(uses, on_line, strict=True) if on]
    happened = []  # each event: its kind, when it began, how long it was, whether its use is on the line
    for kind in EventKind:
        for ended, length in row.events.get(kind.value, ()):
            start_s = event_start_s(ended, length)
            when, over = began + timedelta(seconds=start_s), began + timedelta(seconds=ended)
            on = (first <= over and when <= last) or (
                on_line[_nearest(row.uses, start_s, ended)] and max(first - over, when - last) <= APART)
            happened.append((kind, when, length, on))
    ends = [*drawn, *((when, when + timedelta(seconds=length)) for _, when, length, on in happened if on)]
    first, last = min([first, *(one for one, _ in ends)]), max([last, *(other for _, other in ends)])
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    start = first - (first - epoch) % STEP
    end = last + (epoch - last) % STEP

    def at(moment: datetime) -> int:
        return round((moment - start).total_seconds())

    def spans(of: Sequence[tuple[datetime, datetime]]) -> list[Span]:
        return [Span(at(one), at(other) - at(one), one.astimezone(zone), other.astimezone(zone))
                for one, other in of]

    hours: list[tuple[int, str]] = []
    moment = start
    while moment <= end or not hours:  # a short nap alone: on to the next full hour
        clock = moment.astimezone(zone)
        if clock.minute == 0:
            hours.append((at(moment), f"{clock:%H:%M}"))
        moment += STEP
    end = max(end, moment - STEP)
    asleep = None
    if night is not None and night.measured.to_sleep_s is not None:
        fell = stays[0][0] + timedelta(seconds=night.measured.to_sleep_s)
        asleep = at(fell), fell.astimezone(zone)
    line = Line(start.astimezone(zone), at(end), hours, spans(stays), asleep, spans(drawn))
    events = [Event(kind, when.astimezone(zone), length, at(when) if on else None)
              for kind, when, length, on in happened]
    events.sort(key=lambda event: (event.start.timestamp(), event.kind))
    both = night is not None and bool(drawn) and row.mask_s == row.use_s
    evening = datetime.combine(row.day - timedelta(days=1), EVENING, home)
    return line, Machine(
        row, engine.usual_numbers([(one.day, one) for one in rows], NUMBERS, row.day),
        {kind: (len(row.events.get(kind.value, ())), NUMBERS[kind.value](row)) for kind in EventKind},
        events, [(one.astimezone(zone), other.astimezone(zone))
                 for (one, other), on in zip(uses, on_line, strict=True) if not on],
        _overlap(uses), row.day == until and max(over for _, over in uses) < evening,
        at(min(one for one, _ in drawn)) - at(stays[0][0]) if both else None,
        at(max(other for _, other in stays)) - at(max(other for _, other in drawn)) if both else None)


def _nearest(uses: Sequence[Sequence[int]], start_s: int, ended_s: int) -> int:
    """Which use an event belongs to."""
    return min(range(len(uses)), key=lambda n: max(0, uses[n][0] - ended_s, start_s - sum(uses[n])))


def _overlap(uses: Sequence[tuple[datetime, datetime]]) -> bool:
    """More than a minute of two uses at once."""
    until = uses[0][0]
    for start, end in sorted(uses):
        if until - start > timedelta(minutes=1):
            return True
        until = max(until, end)
    return False


def is_counted(kind: EventKind) -> bool:
    return kind in COUNTED_KINDS
