"""The page "Sleep": last night against what is usual for him, a year of nights with each day's training load,
and the nights of a month (``training/sleep_page.py``, ``training/sleep.py``; what a night, a nap and "usual"
are: ``trailden_engine/sleep.py``).

- ``GET sleep``: the page. It says in ``now`` whether last night is here, and whether the page should ask for
  it.
- ``GET sleep/month?month=``: the nights and naps of a month.
- ``POST sleep/look``: the open page asks for last night. The server decides whether anything is fetched
  (from his morning to the evening's fetch, at most every 30 minutes), and answers how it stands; the page
  then asks ``GET sleep`` again until the fetch is over.

A month is in the query, never in the path: a refused call's path is logged. ``422``: ``month_refused``.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from django.http import HttpRequest
from ninja import Query, Router, Schema

from trailden_engine import sleep as engine
from trailden_web import clock
from trailden_web.api.core import ApiError, athlete
from trailden_web.api.schemas import responses
from trailden_web.training import sleep_page
from trailden_web.training.activities_read import YEARS
from trailden_web.training.sleep_page import Situation

router = Router(tags=["sleep"])

MONTH_REFUSED = "month_refused"
MONTH_PATTERN = r"^[0-9]{4}-[0-9]{2}$"


class SleepNow(Schema):
    """``situation``: ``here`` (last night is there), ``waiting`` (it is his morning, and it isn't yet),
    ``none`` (none has come for today), ``never`` (connected, and no night at all), ``first`` (connected, and
    not read yet), ``refused`` (Withings doesn't allow it), ``not_connected``."""

    situation: Situation
    running: bool  # a fetch runs, or will in a moment
    look: bool  # the page should send ``POST sleep/look`` now
    failing: bool  # the nights could not be fetched for more than a day


class SleepPart(Schema):
    """Moments are on the clock of the place he slept at."""

    start: datetime
    end: datetime
    asleep_s: int


class SleepNight(SleepPart):
    """null: not measured. Seconds; beats and breaths a minute; ``hrv_...``: milliseconds (RMSSD)."""

    parts: int  # 2 or more: he was up for a while in between, and it is one night
    in_bed_s: int | None
    light_s: int | None
    deep_s: int | None
    rem_s: int | None
    awake_s: int | None
    wake_ups: int | None  # in bed
    got_up: int | None
    to_sleep_s: int | None
    heart_rate: float | None
    lowest_heart_rate: float | None
    breathing: float | None
    snoring_s: int | None
    hrv_start: float | None
    hrv_end: float | None


class SleepBeside(SleepPart):
    """Another sleep of the day, not counted in its night. ``nap`` false: too long or too early for a nap, and
    too far from the night to be a part of it."""

    nap: bool


class SleepUsual(Schema):
    """The middle half of his nights, from ``low`` to ``high``, and the middle one."""

    low: float
    middle: float
    high: float
    nights: int  # it is made from


class SleepUsuals(Schema):
    """What was usual before a night, number by number; null: fewer than 7 nights have it. ``start`` and
    ``end``: minutes on his clock from the midnight the night's day begins with (-45: 23:15 the evening
    before)."""

    start: SleepUsual | None
    end: SleepUsual | None
    asleep_s: SleepUsual | None
    light_s: SleepUsual | None
    deep_s: SleepUsual | None
    rem_s: SleepUsual | None
    awake_s: SleepUsual | None
    wake_ups: SleepUsual | None
    got_up: SleepUsual | None
    to_sleep_s: SleepUsual | None
    heart_rate: SleepUsual | None
    lowest_heart_rate: SleepUsual | None
    breathing: SleepUsual | None
    snoring_s: SleepUsual | None
    hrv_start: SleepUsual | None
    hrv_end: SleepUsual | None


class SleepDay(Schema):
    day: date  # the day he woke up on
    night: SleepNight | None  # null: he only slept in the day
    naps: list[SleepBeside]  # and every other sleep of the day that is not in the night


class SleepLast(Schema):
    """The last night there is, with what was usual before it."""

    day: SleepDay
    usual: SleepUsuals


class SleepMonth(Schema):
    month: str  # "2026-12"
    days: int  # with a night or a nap


class Sleep(Schema):
    today: date  # in his home zone
    now: SleepNow
    last: SleepLast | None  # null: no night yet
    first: date  # the day of the first entry of the two lists; one entry a day, up to today
    asleep_s: list[int | None]  # null: no night
    load: list[float | None]  # the training load of that day, every sport, as the page Fitness has it
    months: list[SleepMonth]  # those with a night or a nap, newest first
    unreadable: int  # so many nights are stored but can't be read: Settings says what to do


class SleepMonthDays(Schema):
    month: str
    days: list[SleepDay]  # newest first


@router.get("/sleep", operation_id="sleep", response=responses(Sleep))
def sleep_(request: HttpRequest) -> Sleep:
    found = sleep_page.read(athlete(request), now=clock.now())
    return Sleep(
        today=found.today, now=now_of(found.now),
        last=None if found.latest is None else last_of(found.latest, found.usual), first=found.first,
        asleep_s=found.asleep_s, load=found.load, unreadable=found.unreadable,
        months=[SleepMonth(month=f"{month:%Y-%m}", days=count) for month, count in found.months])


@router.get("/sleep/month", operation_id="sleep_month", response=responses(SleepMonthDays, 422))
def sleep_month(request: HttpRequest, month: Annotated[str, Query(pattern=MONTH_PATTERN)]) -> SleepMonthDays:
    who = athlete(request)
    year, number = int(month[:4]), int(month[5:])
    if not (YEARS[0] <= year <= YEARS[1] and 1 <= number <= 12):
        raise ApiError(422, MONTH_REFUSED, loc=("query", "month"))
    return SleepMonthDays(month=month, days=[_day(one) for one in sleep_page.month(who, date(year, number,
    1))])


@router.post("/sleep/look", operation_id="look_for_sleep", response=responses(SleepNow))
def look_for_sleep(request: HttpRequest) -> SleepNow:
    return now_of(sleep_page.look(athlete(request), now=clock.now()))


def now_of(found: sleep_page.Now) -> SleepNow:
    return SleepNow(situation=found.situation, running=found.running, look=found.look, failing=found.failing)


def last_of(day: engine.SleepDay, usual: dict[str, engine.Usual]) -> SleepLast:
    return SleepLast(day=_day(day), usual=SleepUsuals(**{
        name: None if one is None else SleepUsual(low=round(one.low, 1), middle=round(one.middle, 1),
                                                  high=round(one.high, 1), nights=one.nights)
        for name, one in ((name, usual.get(name)) for name in SleepUsuals.model_fields)}))


def _day(found: engine.SleepDay) -> SleepDay:
    return SleepDay(day=found.day, night=None if found.night is None else _night(found.night),
                    naps=[SleepBeside(start=nap.start, end=nap.end, asleep_s=nap.measured.asleep_s,
                                      nap=engine.is_nap(nap)) for nap in found.naps])


def _night(found: engine.Sleep) -> SleepNight:
    of = found.measured
    return SleepNight(
        start=found.start, end=found.end, parts=found.parts, asleep_s=of.asleep_s, in_bed_s=of.in_bed_s,
        light_s=of.light_s, deep_s=of.deep_s, rem_s=of.rem_s, awake_s=of.awake_s, wake_ups=of.wake_ups,
        got_up=of.got_up, to_sleep_s=of.to_sleep_s, heart_rate=_rounded(of.heart_rate),
        lowest_heart_rate=_rounded(of.lowest_heart_rate), breathing=_rounded(of.breathing),
        snoring_s=of.snoring_s, hrv_start=_rounded(of.hrv_start), hrv_end=_rounded(of.hrv_end))


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)
