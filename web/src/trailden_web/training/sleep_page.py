"""What the page "Sleep" and its card on Home show (``sleep`` reads the nights; ``trailden_engine.sleep``
decides what a night is and what is usual, ``trailden_engine.unusual`` what is unusual).

**The day's load beside a night** is the page Fitness' own (``fitness_read.chart``, every sport): the points
of the day he woke up on, so the training that came after the night. Never good or bad, and no word of what
one does to the other.

**The line about the night shown** (``Remark``): what was unusual in it, and how many hard days there were
before it, by the same load of each day. No word of the training while its numbers wait for the worker or for
an update. Nothing of it is stored, logged or in any report: it is worked out when the page is read.

**The machine's nights** (``nights``) stand beside the mat's in the months and have two lists of their own.
"Last night" is the mat's alone: he copies the card every month or two. A night's own view: ``night_page``.

**Last night isn't here yet** (``Now.look``): from 4 on his clock until the evening's fetch, when he has slept
on the mat within the last 30 days. The open page then asks once (``look``), and the worker fetches
(``withings_state.look``: at most every 30 minutes). Until 12 the page says that it may still come. Reading a
page never fetches by itself.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from enum import StrEnum

from trailden_engine.fitness import SCOPE_ALL
from trailden_engine.sleep import USUAL_WITHIN_DAYS, SleepDay, Usual
from trailden_engine.unusual import TRAINING_WITHIN_DAYS, Unusual, hard_days, unusual
from trailden_web.core.models import Athlete
from trailden_web.training import days, fitness_read, nights, sleep, withings_state, withings_sync
from trailden_web.training.models import WithingsLink
from trailden_web.training.nights import Short

MORNING = (time(4), time(12))
ASKS_UNTIL = withings_sync.SLOTS[-1]
LATELY = timedelta(days=30)  # no night for so long: the mat isn't in use, and nothing is waited for
CHART_DAYS = 365
# Home's card shows no older night. It reads twice as far back: what was usual before the oldest of them.
CARD_DAYS = USUAL_WITHIN_DAYS


class Situation(StrEnum):
    """What the page says about last night: a sentence each."""

    HERE = "here"
    WAITING = "waiting"  # it is his morning, and it isn't here yet
    NONE = "none"  # none has come for today
    NEVER = "never"  # connected and read, and there is no night at all
    FIRST = "first"  # connected; the nights have not been read yet
    REFUSED = "refused"  # connected, and Withings doesn't allow sleep: he left it out when he signed in
    NOT_CONNECTED = "not_connected"


@dataclass(frozen=True)
class Now:
    situation: Situation
    running: bool = False  # a fetch runs, or will in a moment
    look: bool = False  # the open page should ask for last night now (``look``)
    failing: bool = False  # the nights could not be fetched for a day or more


def now_of(link: WithingsLink | None, nights: Sequence[SleepDay], *, home: tzinfo, now: datetime) -> Now:
    """``nights``: those of the last ``LATELY`` at least. No query."""
    here = now.astimezone(home)
    connected = link is not None and bool(link.mark)
    last = max((one.day for one in nights if one.night is not None), default=None)
    if link is None or not connected:
        return Now(Situation.HERE if last is not None and last >= here.date() else Situation.NOT_CONNECTED)
    running, failing = withings_state.is_coming(link, now), withings_state.nights_fail(link, now)
    if last is not None and last >= here.date():
        return Now(Situation.HERE, running, failing=failing)
    if withings_state.since_connected(link, link.nights_refused_at, now) is not None:
        return Now(Situation.REFUSED, running, failing=failing)
    if not nights:
        read = withings_state.since_connected(link, link.nights_whole_at, now) is not None
        return Now(Situation.NEVER if read else Situation.FIRST, running, failing=failing)
    at = here.time().replace(tzinfo=None)
    if last is None or here.date() - last > LATELY or not MORNING[0] <= at < ASKS_UNTIL:
        return Now(Situation.NONE, running, failing=failing)
    return Now(Situation.WAITING if at < MORNING[1] else Situation.NONE, running,
               look=withings_state.may_look(link, now), failing=failing)


@dataclass(frozen=True, repr=False)
class Remark:
    unusual: Unusual
    hard_days: int  # before the night; 0 too when nothing was unusual, or while the loads aren't all there


def remark_of(athlete: Athlete | int, found: sleep.Nights, latest: SleepDay, *, loads_known: bool
              ) -> Remark | None:
    """One query, whatever the answer. None: the night has nothing to compare."""
    assert latest.night is not None
    loads = fitness_read.loads(athlete, latest.day - timedelta(days=TRAINING_WITHIN_DAYS),
                               latest.day - timedelta(days=1))
    said = unusual(found.with_a_night, latest.night)
    if said is None:
        return None
    return Remark(said, hard_days(loads, latest.day) if said.far and loads_known else 0)


@dataclass(frozen=True)
class Machine:
    """His nights with the ResMed machine, on the days of the page's lists."""

    latest: date  # the last night on the card
    mask_s: list[int | None]  # None: no night with it
    per_hour: list[float | None]  # None: the same, or the night isn't whole


@dataclass(frozen=True)
class Page:
    today: date
    now: Now
    latest: SleepDay | None  # the last day with a night
    usual: dict[str, Usual]  # before that night: ``trailden_engine.sleep.NUMBERS``
    remark: Remark | None  # about that night
    first: date  # the first day of the two lists
    asleep_s: list[int | None]  # each of the last ``CHART_DAYS`` days; None: no night
    load: list[float | None]  # None: before his first workout, or not worked out yet
    # Its first day, and how many days have a sleep or a night with the machine; newest first.
    months: list[tuple[date, int]]
    unreadable: int
    machine: Machine | None  # None: he has no night with it


def read(athlete: Athlete, *, now: datetime) -> Page:
    """The home zone, the connection, every night of the mat and of the machine, and the queries of
    ``fitness_read.chart``; and, with a night, the one of ``remark_of``."""
    home = days.home_zone_of(athlete)
    link = WithingsLink.objects.of(athlete).first()
    found = sleep.read(athlete, home=home)
    today = now.astimezone(home).date()
    latest = next((one for one in reversed(found.days) if one.night is not None), None)
    first = today - timedelta(days=CHART_DAYS - 1)
    asleep = {one.day: one.night.measured.asleep_s for one in found.days if one.night is not None}
    chart = fitness_read.chart(athlete, first, today, [SCOPE_ALL], today=today)
    loads = dict(zip(chart.days, chart.lines[0].load, strict=True)) if chart.lines else {}
    axis = [first + timedelta(days=n) for n in range(CHART_DAYS)]
    # A nap with the mask this afternoon is the machine's night of tomorrow: it shows then.
    machine = {one.day: one for one in nights.in_short(athlete) if one.day <= today}
    months: dict[date, int] = {}
    for day in sorted({one.day for one in found.days} | set(machine), reverse=True):
        months[day.replace(day=1)] = months.get(day.replace(day=1), 0) + 1
    on_axis = [machine.get(day) for day in axis]
    remark = None if latest is None else remark_of(athlete, found, latest, loads_known=_known(chart))
    return Page(today, now_of(link, found.days, home=home, now=now), latest,
                {} if latest is None else found.usual_before(latest.day), remark, first,
                [asleep.get(day) for day in axis], [loads.get(day) for day in axis], list(months.items()),
                found.unreadable, Machine(
                    max(machine), [None if one is None else one.mask_s for one in on_axis],
                    [None if one is None else one.per_hour for one in on_axis]) if machine else None)


def _known(chart: fitness_read.FitnessChart) -> bool:
    return not chart.pending and not chart.outdated


@dataclass(frozen=True)
class MonthDay:
    """A day with a sleep, with a night of the machine, or with both."""

    sleep: SleepDay
    machine: Short | None


def month(athlete: Athlete, first: date) -> list[MonthDay]:
    """The month's days up to today, newest first. Three queries."""
    last = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)
    found = sleep.read(athlete, first=first, last=last)
    slept = {one.day: one for one in found.days}
    machine = {row.day: Short(row.day, row.mask_s, row.per_hour)
               for row in nights.between(athlete, first, min(last, found.today))}
    return [MonthDay(slept.get(day, SleepDay(day, None, ())), machine.get(day))
            for day in sorted(slept.keys() | machine.keys(), reverse=True)]


def look(athlete: Athlete, *, now: datetime) -> Now:
    """The open page asks for last night. Whether it should is decided here again, not by the page."""
    home = days.home_zone_of(athlete)
    since = now.astimezone(home).date() - LATELY - timedelta(days=1)

    def found() -> Now:
        return now_of(WithingsLink.objects.of(athlete).first(), slept, home=home, now=now)

    slept = sleep.read(athlete, home=home, first=since).days
    before = found()
    if not before.look:
        return before
    withings_state.look(athlete, now)
    return found()


@dataclass(frozen=True)
class Card:
    """Last night, or the last one there is, what was usual before it, and the line about it."""

    night: SleepDay
    usual: dict[str, Usual]
    remark: Remark | None


@dataclass(frozen=True)
class ForHome:
    now: Now
    card: Card | None  # None: no night in the last ``CARD_DAYS`` days
    slept: list[date]  # the days with a night
    unreadable: int


def for_home(athlete_id: int, link: WithingsLink | None, *, home: tzinfo, now: datetime,
             chart: fitness_read.FitnessChart) -> ForHome:
    """``chart``: any chart of his fitness, for whether its numbers are up to date. One query, and with a
    night the one of ``remark_of``."""
    since = now.astimezone(home).date() - timedelta(days=CARD_DAYS)
    found = sleep.read(athlete_id, home=home, first=since - timedelta(days=USUAL_WITHIN_DAYS))
    latest = next((one for one in reversed(found.days) if one.night is not None and one.day >= since), None)
    return ForHome(now_of(link, found.days, home=home, now=now),
                   None if latest is None else Card(
                       latest, found.usual_before(latest.day),
                       remark_of(athlete_id, found, latest, loads_known=_known(chart))),
                   [one.day for one in found.days if one.night is not None], found.unreadable)
