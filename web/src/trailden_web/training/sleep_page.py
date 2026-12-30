"""What the page "Sleep" and its card on Home show (``sleep`` reads the nights; ``trailden_engine.sleep``
decides what a night is and what is usual).

**The day's load beside a night** is the page Fitness' own (``fitness_read.chart``, every sport): the points
of the day he woke up on, so the training that came after the night. Never good or bad, and no word of what
one does to the other.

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
from trailden_web.core.models import Athlete
from trailden_web.training import days, fitness_read, sleep, withings_state, withings_sync
from trailden_web.training.models import WithingsLink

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


@dataclass(frozen=True)
class Page:
    today: date
    now: Now
    latest: SleepDay | None  # the last day with a night
    usual: dict[str, Usual]  # before that night: ``trailden_engine.sleep.NUMBERS``
    first: date  # the first day of the two lists
    asleep_s: list[int | None]  # each of the last ``CHART_DAYS`` days; None: no night
    load: list[float | None]  # None: before his first workout, or not worked out yet
    months: list[tuple[date, int]]  # its first day, and how many days with a sleep; newest first
    unreadable: int


def read(athlete: Athlete, *, now: datetime) -> Page:
    """The home zone, the connection, every night, and the queries of ``fitness_read.chart``."""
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
    months: dict[date, int] = {}
    for one in reversed(found.days):
        month = one.day.replace(day=1)
        months[month] = months.get(month, 0) + 1
    return Page(today, now_of(link, found.days, home=home, now=now), latest,
                {} if latest is None else found.usual_before(latest.day), first,
                [asleep.get(day) for day in axis], [loads.get(day) for day in axis], list(months.items()),
                found.unreadable)


def month(athlete: Athlete, first: date) -> list[SleepDay]:
    """The month's days with a sleep, newest first. Two queries."""
    last = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)
    return sleep.read(athlete, first=first, last=last).days[::-1]


def look(athlete: Athlete, *, now: datetime) -> Now:
    """The open page asks for last night. Whether it should is decided here again, not by the page."""
    home = days.home_zone_of(athlete)
    since = now.astimezone(home).date() - LATELY - timedelta(days=1)

    def found() -> Now:
        return now_of(WithingsLink.objects.of(athlete).first(), nights, home=home, now=now)

    nights = sleep.read(athlete, home=home, first=since).days
    before = found()
    if not before.look:
        return before
    withings_state.look(athlete, now)
    return found()


@dataclass(frozen=True)
class Card:
    """Last night, or the last one there is, and what was usual before it."""

    night: SleepDay
    usual: dict[str, Usual]


@dataclass(frozen=True)
class ForHome:
    now: Now
    card: Card | None  # None: no night in the last ``CARD_DAYS`` days
    slept: list[date]  # the days with a night
    unreadable: int


def for_home(athlete_id: int, link: WithingsLink | None, *, home: tzinfo, now: datetime) -> ForHome:
    """One query."""
    since = now.astimezone(home).date() - timedelta(days=CARD_DAYS)
    found = sleep.read(athlete_id, home=home, first=since - timedelta(days=USUAL_WITHIN_DAYS))
    latest = next((one for one in reversed(found.days) if one.night is not None and one.day >= since), None)
    return ForHome(now_of(link, found.days, home=home, now=now),
                   None if latest is None else Card(latest, found.usual_before(latest.day)),
                   [one.day for one in found.days if one.night is not None], found.unreadable)
