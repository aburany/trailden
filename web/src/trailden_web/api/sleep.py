"""The page "Sleep": last night against what is usual for him, a year of nights with each day's training load,
the nights of a month, and one night from the mat and the ResMed machine together (``training/sleep_page.py``,
``training/night_page.py``, ``training/sleep.py``; what a night, a nap and "usual" are:
``trailden_engine/sleep.py``; what is unusual: ``trailden_engine/unusual.py``).

- ``GET sleep``: the page. It says in ``now`` whether last night is here, and whether the page should ask for
  it.
- ``GET sleep/month?month=``: the nights and naps of a month, and in short the machine's nights.
- ``GET sleep/night?day=``: one night, the mat's part and the machine's. A day with neither is an answer too.
- ``POST sleep/look``: the open page asks for last night. The server decides whether anything is fetched
  (from his morning to the evening's fetch, at most every 30 minutes), and answers how it stands; the page
  then asks ``GET sleep`` again until the fetch is over.

A month or a day is in the query, never in the path: a refused call's path is logged. ``422``:
``month_refused``, ``night_refused``.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from django.http import HttpRequest
from ninja import Query, Router, Schema

from trailden_engine import sleep as engine
from trailden_engine.readers.resmed import EventKind
from trailden_engine.unusual import AT_LEAST, Sign
from trailden_web import clock
from trailden_web.api.core import ApiError, athlete
from trailden_web.api.schemas import responses
from trailden_web.training import night_page, sleep_page
from trailden_web.training.activities_read import YEARS
from trailden_web.training.sleep_page import Situation

router = Router(tags=["sleep"])

MONTH_REFUSED = "month_refused"
MONTH_PATTERN = r"^[0-9]{4}-[0-9]{2}$"
NIGHT_REFUSED = "night_refused"
DAY_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"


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


class SleepFar(Schema):
    """A number of the night that was unusual for him. ``by``: how far from the middle one of ``usual`` (below
    0: less), as both are shown: whole minutes in seconds, whole beats or breaths a minute."""

    sign: Sign
    by: int


class SleepRemark(Schema):
    """What was unusual in a night, compared with the nights that make ``usual``."""

    nights: int  # there are to compare with
    nights_needed: int
    far: list[SleepFar] | None  # null: too few nights; empty: nothing was unusual
    # Of the two days before the day he woke up on, how many were among his hardest. 0 too when nothing was
    # unusual, or while loads are still being worked out.
    hard_days: int


class SleepLatest(SleepLast):
    remark: SleepRemark | None  # null: the night has no number to compare


class SleepMonth(Schema):
    month: str  # "2026-12"
    days: int  # with a night, a nap or a night with the machine


class SleepMachine(Schema):
    """His nights with the ResMed machine, a day an entry as in the page's other lists."""

    latest: date  # the last one there is
    mask_s: list[int | None]  # how long the mask was on; null: no night with it
    # Apneas and hypopneas in an hour with the mask on; null: no night, or not everything of it could be read.
    per_hour: list[float | None]


class Sleep(Schema):
    today: date  # in his home zone
    now: SleepNow
    last: SleepLatest | None  # null: no night yet
    first: date  # the day of the first entry of the two lists; one entry a day, up to today
    asleep_s: list[int | None]  # null: no night
    load: list[float | None]  # the training load of that day, every sport, as the page Fitness has it
    months: list[SleepMonth]  # those with a night, a nap or a night with the machine, newest first
    machine: SleepMachine | None  # null: there is no night with it
    unreadable: int  # so many nights are stored but can't be read: Settings says what to do


class SleepMachineShort(Schema):
    use_s: int  # how long the mask was on; the machine's own time when recordings of the night are missing
    per_hour: float | None  # null: not everything of the night could be read


class SleepMonthDay(SleepDay):
    machine: SleepMachineShort | None  # null: no night with it


class SleepMonthDays(Schema):
    month: str
    days: list[SleepMonthDay]  # newest first


class SleepSpan(Schema):
    """Where on the line, in seconds after its start, and when."""

    at_s: int
    length_s: int
    start: datetime
    end: datetime


class SleepHour(Schema):
    at_s: int
    clock: str  # "23:00"


class SleepLine(Schema):
    """One time line for the mat and the machine, in seconds that really passed since ``start``."""

    start: datetime
    length_s: int
    hours: list[SleepHour]  # every full hour on the clock of the place he slept at
    in_bed: list[SleepSpan]  # the mat's; empty: it has no night
    asleep_at_s: int | None  # where he fell asleep, as the mat says; null: it doesn't
    asleep_at: datetime | None  # and when
    mask: list[SleepSpan]


class SleepEvent(Schema):
    kind: EventKind
    start: datetime
    length_s: int
    at_s: int | None  # where it begins on the line; null: with a use that isn't on it


class SleepEventKind(Schema):
    kind: EventKind
    counted: bool  # in the events an hour
    events: int
    per_hour: float | None  # null: the night isn't whole


class SleepApart(Schema):
    start: datetime
    end: datetime


class SleepMachineUsuals(Schema):
    """What was usual of the machine's nights before this one; the kinds: events an hour. null: too few."""

    use_s: SleepUsual | None
    put_on: SleepUsual | None
    per_hour: SleepUsual | None
    leak_median: SleepUsual | None
    leak_95: SleepUsual | None
    obstructive_apnea: SleepUsual | None
    central_apnea: SleepUsual | None
    apnea: SleepUsual | None
    hypopnea: SleepUsual | None
    arousal: SleepUsual | None


class SleepMachineNight(SleepMachineShort):
    """null: not on the card. ``whole`` false: not everything of the night could be read, so there may have
    been more events than these."""

    whole: bool
    read_s: int | None  # recordings are missing: so much of ``use_s`` is in the others; null: none is missing
    put_on: int | None  # how many times the mask was put on; null: recordings are missing
    overlap: bool  # two recordings lie over each other: the times of one are off
    # The card's last night, and all of it is from the afternoon before: the card was probably copied then.
    before_the_night: bool
    machine_per_hour: float | None  # the machine's own number
    leak_median: float | None  # litres a minute
    leak_95: float | None
    kinds: list[SleepEventKind]  # every kind there is
    events: list[SleepEvent]  # by start
    apart: list[SleepApart]  # when the mask was on far from the night: counted, and not on the line
    # Both have the night, and no recording is missing: the mask went on so long after the start of the time
    # in bed, and came off so long before its end (below 0: before it, after it).
    on_after_s: int | None
    off_before_s: int | None
    usual: SleepMachineUsuals


class SleepOneNight(Schema):
    """``mat`` null: it has nothing for that day (its night may be null too: only a nap)."""

    day: date
    today: date
    mat: SleepLast | None
    machine: SleepMachineNight | None
    line: SleepLine | None  # null: the machine doesn't have the night
    mat_since: date | None  # since when there are nights of the mat, about; null: there are none
    machine_until: date | None  # the last night there is of the machine; null: there is none
    unreadable: int  # so many of the mat's nights up to this one can't be read


@router.get("/sleep", operation_id="sleep", response=responses(Sleep))
def sleep_(request: HttpRequest) -> Sleep:
    found = sleep_page.read(athlete(request), now=clock.now())
    return Sleep(
        today=found.today, now=now_of(found.now),
        last=None if found.latest is None else latest_of(found.latest, found.usual, found.remark),
        first=found.first,
        asleep_s=found.asleep_s, load=found.load, unreadable=found.unreadable,
        months=[SleepMonth(month=f"{month:%Y-%m}", days=count) for month, count in found.months],
        machine=None if found.machine is None else SleepMachine(
            latest=found.machine.latest, mask_s=found.machine.mask_s,
            per_hour=[_rounded(one) for one in found.machine.per_hour]))


@router.get("/sleep/month", operation_id="sleep_month", response=responses(SleepMonthDays, 422))
def sleep_month(request: HttpRequest, month: Annotated[str, Query(pattern=MONTH_PATTERN)]) -> SleepMonthDays:
    who = athlete(request)
    year, number = int(month[:4]), int(month[5:])
    if not (YEARS[0] <= year <= YEARS[1] and 1 <= number <= 12):
        raise ApiError(422, MONTH_REFUSED, loc=("query", "month"))
    return SleepMonthDays(month=month, days=[SleepMonthDay(
        **_day(one.sleep).model_dump(), machine=None if one.machine is None else SleepMachineShort(
            use_s=one.machine.mask_s, per_hour=_rounded(one.machine.per_hour)))
        for one in sleep_page.month(who, date(year, number, 1))])


@router.get("/sleep/night", operation_id="sleep_night", response=responses(SleepOneNight, 422))
def sleep_night(request: HttpRequest, day: Annotated[str, Query(pattern=DAY_PATTERN)]) -> SleepOneNight:
    who = athlete(request)
    try:
        when = date.fromisoformat(day)
    except ValueError:
        when = date.min
    if not YEARS[0] <= when.year <= YEARS[1]:
        raise ApiError(422, NIGHT_REFUSED, loc=("query", "day"))
    found = night_page.read(who, when)
    line = found.line
    return SleepOneNight(
        day=found.day, today=found.today, mat=None if found.mat is None else last_of(found.mat, found.usual),
        machine=None if found.machine is None else _machine(found.machine),
        line=None if line is None else SleepLine(
            start=line.start, length_s=line.length_s, in_bed=_spans(line.in_bed), mask=_spans(line.mask),
            asleep_at_s=None if line.asleep is None else line.asleep[0],
            asleep_at=None if line.asleep is None else line.asleep[1],
            hours=[SleepHour(at_s=at_s, clock=clock_) for at_s, clock_ in line.hours]),
        mat_since=found.mat_since, machine_until=found.machine_until, unreadable=found.unreadable)


@router.post("/sleep/look", operation_id="look_for_sleep", response=responses(SleepNow))
def look_for_sleep(request: HttpRequest) -> SleepNow:
    return now_of(sleep_page.look(athlete(request), now=clock.now()))


def now_of(found: sleep_page.Now) -> SleepNow:
    return SleepNow(situation=found.situation, running=found.running, look=found.look, failing=found.failing)


def last_of(day: engine.SleepDay, usual: dict[str, engine.Usual]) -> SleepLast:
    return SleepLast(day=_day(day), usual=SleepUsuals(**_usuals(SleepUsuals, usual)))


def latest_of(day: engine.SleepDay, usual: dict[str, engine.Usual], remark: sleep_page.Remark | None
              ) -> SleepLatest:
    return SleepLatest(**last_of(day, usual).model_dump(), remark=None if remark is None else _remark(remark))


def _remark(found: sleep_page.Remark) -> SleepRemark:
    far = found.unusual.far
    return SleepRemark(nights=found.unusual.nights, nights_needed=AT_LEAST, hard_days=found.hard_days,
                       far=None if far is None else [SleepFar(sign=one.sign, by=one.by) for one in far])


def _usuals(into: type[Schema], usual: dict[str, engine.Usual]) -> dict[str, SleepUsual | None]:
    return {name: None if one is None else SleepUsual(low=round(one.low, 1), middle=round(one.middle, 1),
                                                      high=round(one.high, 1), nights=one.nights)
            for name, one in ((name, usual.get(name)) for name in into.model_fields)}


def _spans(of: list[night_page.Span]) -> list[SleepSpan]:
    return [SleepSpan(at_s=one.at_s, length_s=one.length_s, start=one.start, end=one.end) for one in of]


def _machine(found: night_page.Machine) -> SleepMachineNight:
    row = found.row
    return SleepMachineNight(
        use_s=row.mask_s, per_hour=_rounded(row.per_hour), whole=row.whole,
        read_s=None if row.mask_s == row.use_s else row.use_s,
        put_on=len(row.uses) if row.mask_s == row.use_s else None, overlap=found.overlap,
        before_the_night=found.before_the_night,
        machine_per_hour=_rounded(row.machine_per_hour), leak_median=_rounded(row.leak_median),
        leak_95=_rounded(row.leak_95),
        kinds=[SleepEventKind(kind=kind, counted=night_page.is_counted(kind), events=count,
                              per_hour=_rounded(per_hour))
               for kind, (count, per_hour) in found.kinds.items()],
        events=[SleepEvent(kind=one.kind, start=one.start, length_s=one.length_s, at_s=one.at_s)
                for one in found.events],
        apart=[SleepApart(start=start, end=end) for start, end in found.apart],
        on_after_s=found.on_after_s, off_before_s=found.off_before_s,
        usual=SleepMachineUsuals(**_usuals(SleepMachineUsuals, found.usual)))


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
