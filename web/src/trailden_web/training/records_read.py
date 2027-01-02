"""What the pages read of best efforts, records, streaks, totals and milestones: plain functions.

- ``family_records(athlete, family, year=None)``: a family's records, all-time or in one year: for every
  effort, today's best three (the stored entries whose rank now is 3 or better), best first.
- ``activity_entries(athlete, activity_id)``: an activity's entries, its badges ("2nd best 5 km at the time",
  all-time and in its year).
- ``new_entries(athlete, since=None)``: the entries announced as new (``records.is_fresh``), newest first.
- ``streaks(athlete, now=None)``: the current and the longest streaks of days and of weeks, for the
  athlete's local today.
- ``totals(athlete, period, first, last, scope="all")``: the totals of the weeks, months or years from the
  one holding ``first`` to the one holding ``last``, for all sports or one (``sport:<family>``).
- ``milestones(athlete, now=None)``: the round numbers reached (workouts, distance, climbing, moving time,
  explored squares), the Eddington numbers, and each sport's best month and year.
- ``milestones_since(athlete, since)``: the steps reached on ``since`` or later, most telling first (Home).
- ``records_since(athlete, since)``: today's all-time records set on ``since`` or later, each with the record
  it took the place of (Home).
- For the records page (step 7c): ``records_by_family(athlete, year=None)`` (every family's records in one
  read), ``record_years(athlete)`` (which families have entries, all-time and in which years), ``is_new``
  (the rule of ``new_entries``, for one entry) and ``last_periods`` (the first days of the last weeks, months
  or years up to a day: the server's, so a page does no day arithmetic).

**The records are stored** (``Achievement``, kept up to date by the records job). **Streaks, totals and
milestones are worked out here, on read** (our choice), by the engine's ``streaks_of``, ``totals_of`` and
``milestones_of`` over every stored stage-A row, from the row's columns (start, offset, family, distance,
moving time, climbing), never its jsonb:
- streaks depend on "now" (the athlete's local today), and a day starts at midnight in the home zone, not
  when a job runs; stored streaks would need a job every midnight, and the reader would need the rows anyway;
- totals carry the load points, which change without any stage-A write (a threshold recompute, an RPE edit).
  Read here, the points are always the stored load's (``picked_points``), with nothing to keep up to date;
- a milestone's day moves when an older workout comes in, is edited or is taken out: read here, it is always
  the one today's history gives;
- the explored squares' steps come from the squares stored beside the lines (``explored_read.ladder``), with
  all sports together only, and not at all while those are being worked out.
Ten years of a workout a day are read in tens of milliseconds (web README, "Best efforts, records, streaks
and totals").

A workout without a file (entered by hand, importer part 2) is in the streaks, the totals and the
milestones through its stage-A row (its totals only, as its list gives them: ``records.store_entered``), and
never in the records (``records.stored_items`` leaves it out).

A workout he marked "Not training" is in none of it (``models.is_training``): the records leave it out as they
do one he left out, and the streaks, totals and milestones skip its row.

Every result says whether it is up to date (``Freshness``): something that will change it may still wait for
the worker (``pending``), or stored rows are of another engine version or other settings (``outdated``: the
next update's recompute works them out again). Nothing here writes, and nothing is logged.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

from django.db.models import Exists, QuerySet
from django.utils import timezone

from trailden_engine.days import local_day
from trailden_engine.errors import EngineError
from trailden_engine.fitness import SCOPE_ALL, family_of
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.curves import CHANNEL_POWER
from trailden_engine.records import (
    EFFORT_LONGEST_DISTANCE,
    EFFORT_LONGEST_TIME,
    EFFORT_MOST_CLIMB,
    KIND_DISTANCE,
    KIND_DURATION,
    MEASURE_CLIMB,
    MEASURE_DISTANCE,
    MEASURE_MOVING_TIME,
    MEASURE_SQUARES,
    MEASURE_WORKOUTS,
    PERIOD_ALL,
    PERIOD_MONTH,
    PERIOD_WEEK,
    PERIOD_YEAR,
    ActivityEfforts,
    HistoryItem,
    Milestones,
    MilestoneStep,
    PeriodTotal,
    RecordEntry,
    Streaks,
    distance_code,
    duration_channel,
    effort_kind,
    milestones_of,
    streaks_of,
    totals_of,
    year_period,
)
from trailden_engine.records.history import YEAR_PREFIX
from trailden_engine.records.items import month_of, week_of, year_of
from trailden_engine.records.milestones import goal_name, steps_before
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import days, explored_read, records
from trailden_web.training.codes import RECORDS_AS_THEY_ARE, RECORDS_LEFT_OUT, RawFileStatus
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityEdit,
    BestEffort,
    LoadRecomputeMark,
    RawFile,
    RecordsRecomputeMark,
    is_training,
)

WHOLE_ACTIVITY = (EFFORT_LONGEST_DISTANCE, EFFORT_LONGEST_TIME, EFFORT_MOST_CLIMB)
TOTAL_PERIODS = (PERIOD_WEEK, PERIOD_MONTH, PERIOD_YEAR)
# A workout's local day is at most 14 hours from its UTC date (``trailden_engine.days``): the rows read for a
# range of totals reach two days past it, so no workout of a week, month or year at its ends is missed.
MARGIN = timedelta(days=2)
NEW_LIMIT = 50


def _athlete_id(athlete: Athlete | int) -> int:
    athlete_id = athlete.pk if isinstance(athlete, Athlete) else athlete
    if type(athlete_id) is not int:
        raise TypeError("an athlete, or the id of one")
    return athlete_id


@dataclass(frozen=True)
class Freshness:
    """Whether what was read is up to date."""

    # Something waits for the worker that will change it: the records job (a change came in), a load
    # recompute (a threshold changed: the totals' points), or files of the athlete not processed yet.
    pending: bool
    # Stored rows of another engine version or other settings: best efforts of another engine version or
    # other effort settings (or an activity without them yet), or entries of other record settings. The next
    # update's version recompute works them out again.
    outdated: bool

    @property
    def up_to_date(self) -> bool:
        return not self.pending and not self.outdated


def freshness(athlete: Athlete | int) -> Freshness:
    """Asked in one query (each part an ``EXISTS``): a page calls it with every read."""
    athlete_id = _athlete_id(athlete)
    current = Achievement.objects.of(athlete_id).filter(retired_at__isnull=True)
    found = Athlete.objects.filter(pk=athlete_id).values_list(
        Exists(RecordsRecomputeMark.objects.of(athlete_id)),
        Exists(LoadRecomputeMark.objects.of(athlete_id)),
        Exists(RawFile.objects.of(athlete_id).filter(status=RawFileStatus.WAITING.value)),
        # Stage A of another engine version or other effort settings, or an activity without it.
        Exists(BestEffort.objects.of(athlete_id).exclude(
            engine_version=ENGINE_VERSION, settings_version=records.EFFORT_SETTINGS.version())),
        Exists(Activity.objects.of(athlete_id).filter(best_efforts__isnull=True)),
        Exists(current.exclude(engine_version=ENGINE_VERSION,
                               settings_version=records.RECORD_SETTINGS.version()))).first()
    if found is None:
        return Freshness(pending=False, outdated=False)  # no such athlete: nothing of theirs is stored
    marked, loading, waiting, old_efforts, missing, old_entries = (bool(flag) for flag in found)
    return Freshness(pending=marked or loading or waiting, outdated=old_efforts or missing or old_entries)


# ------------------------------------------------------------------ records


@dataclass(frozen=True)
class Record:
    """One stored entry: the engine's ``RecordEntry`` (its ``ref`` is the activity's id), when its key was
    first found, and whether it was announced as new then."""

    entry: RecordEntry
    found_at: datetime
    announced: bool

    @property
    def activity_id(self) -> int:
        return self.entry.ref


def record_of(row: Achievement) -> Record:
    """A stored row as a ``Record``. The row must have its activity (the readers below ask only for those)."""
    if row.activity_id is None:
        raise ValueError("an entry without its activity")
    entry = RecordEntry(
        key=row.key, family=row.family, effort=row.effort, period=row.period, ref=row.activity_id,
        start=row.start, day=row.day, value=row.value, score=row.score, rank_at_time=row.rank_at_time,
        rank_now=row.rank_now, engine_version=row.engine_version, settings_version=row.settings_version,
        race_s=row.race_s)
    return Record(entry, row.found_at, row.announced)


def effort_order(family: str, effort: str) -> tuple[int, int, str]:
    """The order a page lists a family's efforts in: the distances shortest first (as the settings name
    them), then the durations shortest first, then the longest distance, the longest moving time and the most
    climbing."""
    kind = effort_kind(effort)
    if kind == KIND_DISTANCE:
        table = sorted(records.EFFORT_SETTINGS.distances.get(family, ()), key=lambda entry: entry[1])
        codes = [distance_code(name) for name, _ in table]
        return 0, codes.index(effort) if effort in codes else len(codes), effort
    if kind == KIND_DURATION:
        return 1, int(effort.rsplit(":", 1)[1]), effort
    return 2, WHOLE_ACTIVITY.index(effort) if effort in WHOLE_ACTIVITY else len(WHOLE_ACTIVITY), effort


def _current(athlete_id: int) -> QuerySet[Achievement]:
    """The entries the last pass made, with their activity: what the pages show."""
    return Achievement.objects.of(athlete_id).filter(retired_at__isnull=True, activity__isnull=False)


@dataclass(frozen=True)
class EffortRecords:
    effort: str
    records: tuple[Record, ...]  # best first (rank now; two of equal rank: the earlier)


@dataclass(frozen=True)
class FamilyRecords:
    family: str
    period: str  # "all" or "year:<year>"
    efforts: tuple[EffortRecords, ...]  # in ``effort_order``; only efforts that have an entry
    freshness: Freshness


def family_records(athlete: Athlete | int, family: str, year: int | None = None) -> FamilyRecords:
    """The records of one sport family, all-time (``year`` None) or in one calendar year (of the local day):
    for every effort, the entries whose rank now is ``RecordSettings.max_rank`` (3) or better."""
    athlete_id = _athlete_id(athlete)
    if family not in FAMILIES:
        raise ValueError("not a sport family")
    try:
        period = PERIOD_ALL if year is None else year_period(year)
    except EngineError:
        raise ValueError("a year is a whole number from 1 to 9999") from None
    rows = (_current(athlete_id).filter(family=family, period=period,
                                        rank_now__lte=records.RECORD_SETTINGS.max_rank)
            .order_by("rank_now", "start", "key"))
    by_effort: dict[str, list[Record]] = {}
    for row in rows:
        by_effort.setdefault(row.effort, []).append(record_of(row))
    efforts = tuple(EffortRecords(effort, tuple(found)) for effort, found in
                    sorted(by_effort.items(), key=lambda pair: effort_order(family, pair[0])))
    return FamilyRecords(family, period, efforts, freshness(athlete_id))


def records_by_family(athlete: Athlete | int, year: int | None = None) -> tuple[tuple[FamilyRecords, ...],
                                                                               Freshness]:
    """Every family's records (what ``family_records`` gives for each family that has an entry in the
    period), read at once: one query for the entries, in ``FAMILIES``' order. A test holds each to
    ``family_records``."""
    athlete_id = _athlete_id(athlete)
    try:
        period = PERIOD_ALL if year is None else year_period(year)
    except EngineError:
        raise ValueError("a year is a whole number from 1 to 9999") from None
    rows = (_current(athlete_id).filter(period=period, rank_now__lte=records.RECORD_SETTINGS.max_rank)
            .order_by("rank_now", "start", "key"))
    by_family: dict[str, dict[str, list[Record]]] = {}
    for row in rows:
        by_family.setdefault(row.family, {}).setdefault(row.effort, []).append(record_of(row))
    fresh = freshness(athlete_id)
    found = tuple(
        FamilyRecords(family, period, tuple(
            EffortRecords(effort, tuple(listed)) for effort, listed in
            sorted(by_family[family].items(), key=lambda pair: effort_order(family, pair[0]))), fresh)
        for family in FAMILIES if family in by_family)
    return found, fresh


@dataclass(frozen=True)
class FamilyYears:
    family: str
    years: tuple[int, ...]  # the years it has entries of, newest first (its all-time entries are not a year)


def record_years(athlete: Athlete | int) -> tuple[FamilyYears, ...]:
    """Which families have records, and of which years, in ``FAMILIES``' order: one query (the distinct
    families and periods of the entries a page shows)."""
    athlete_id = _athlete_id(athlete)
    pairs = _current(athlete_id).values_list("family", "period").distinct()
    years: dict[str, set[int]] = {}
    for family, period in pairs:
        found = years.setdefault(family, set())
        if period.startswith(YEAR_PREFIX):
            found.add(int(period.removeprefix(YEAR_PREFIX)))
    return tuple(FamilyYears(family, tuple(sorted(years[family], reverse=True)))
                 for family in FAMILIES if family in years)


def is_new(record: Record, now: datetime) -> bool:
    """Whether an entry is new now: announced when it was found, and found within ``records.FRESH_WITHIN``
    before ``now`` (the rule of ``new_entries``)."""
    return record.announced and record.found_at >= now - records.FRESH_WITHIN


def _ordered(found: Iterable[Record]) -> tuple[Record, ...]:
    """All-time first, then by year; in a period, in ``effort_order``."""
    return tuple(sorted(found, key=lambda r: (r.entry.period != PERIOD_ALL, r.entry.period,
                                               effort_order(r.entry.family, r.entry.effort))))


@dataclass(frozen=True)
class ActivityRecords:
    activity_id: int
    records: tuple[Record, ...]  # all-time first, then its year; in ``effort_order``
    freshness: Freshness


def activity_entries(athlete: Athlete | int, activity_id: int) -> ActivityRecords:
    """An activity's entries: each says its rank at the time (its badge) and its rank now."""
    athlete_id = _athlete_id(athlete)
    if type(activity_id) is not int:
        raise TypeError("the id of an activity")
    rows = _current(athlete_id).filter(activity_id=activity_id)
    return ActivityRecords(activity_id, _ordered(record_of(row) for row in rows), freshness(athlete_id))


@dataclass(frozen=True)
class NewRecords:
    since: datetime
    records: tuple[Record, ...]  # newest found first
    freshness: Freshness


def new_entries(athlete: Athlete | int, since: datetime | None = None, *, limit: int = NEW_LIMIT,
                now: datetime | None = None) -> NewRecords:
    """The entries announced as new (``records.is_fresh``), found at or after ``since`` (default: within
    ``records.FRESH_WITHIN`` before now), newest first, at most ``limit``. An entry that was retired since is
    left out."""
    athlete_id = _athlete_id(athlete)
    if since is None:
        since = (timezone.now() if now is None else now) - records.FRESH_WITHIN
    if since.tzinfo is None or since.utcoffset() is None:
        raise ValueError("an aware time")
    if type(limit) is not int or limit < 1:
        raise ValueError("a limit is a whole number of at least 1")
    rows = (_current(athlete_id).filter(announced=True, found_at__gte=since)
            .order_by("-found_at", "-start", "key")[:limit])
    found = [record_of(row) for row in rows]
    found.sort(key=lambda r: (-r.found_at.timestamp(), -r.entry.start.timestamp(),
                              r.entry.period != PERIOD_ALL, r.entry.period,
                              effort_order(r.entry.family, r.entry.effort)))
    return NewRecords(since, tuple(found), freshness(athlete_id))


@dataclass(frozen=True)
class SetRecord:
    """An all-time record (rank 1 now) and the one it took the place of."""

    record: Record
    # The best of the same list among the workouts that started earlier; None: the first of its list.
    before: Record | None
    # The two numbers they are compared on, like with like (``compared_values``): the record's, the earlier
    # one's. None: no earlier one, or no verdict (a pool swim from its lengths against the watch's distance,
    # without a race clock).
    compared: tuple[float, float] | None


def records_since(athlete: Athlete | int, since: date) -> tuple[SetRecord, ...]:
    """The all-time records of today (the records page's first of each list) whose workout's local day is
    ``since`` or later, newest day first, then by sport and in ``effort_order``. Two or three queries whatever
    the history: today's records of those days; every all-time entry of the same lists; and, for a pool swim's
    times, how the two workouts' distances were measured.

    The record before is among the stored entries: the best of the workouts before a record was itself in the
    best three when it was done."""
    athlete_id = _athlete_id(athlete)
    entries = _current(athlete_id).filter(period=PERIOD_ALL)
    now = [record_of(row) for row in entries.filter(rank_now=1, day__gte=since)]
    if not now:
        return ()
    lists = {(r.entry.family, r.entry.effort): r for r in now}
    before: dict[tuple[str, str], Achievement] = {}
    for row in (entries.filter(family__in=sorted({family for family, _ in lists}),
                               effort__in=sorted({effort for _, effort in lists}))
                .order_by("rank_now", "start", "key")):
        holder = lists.get((row.family, row.effort))
        if holder is not None and row.start < holder.entry.start:
            before.setdefault((row.family, row.effort), row)
    pairs = [(r, before.get((r.entry.family, r.entry.effort))) for r in now]
    # Only a pool swim's times have two clocks: how each of the two was measured decides what is compared.
    swims = {pk for r, row in pairs if row is not None and _has_clocks(r.entry)
             for pk in (r.activity_id, row.activity_id) if pk is not None}
    kinds = {} if not swims else {
        pk: _kind(data) for pk, data in BestEffort.objects.of(athlete_id)
        .filter(activity_id__in=sorted(swims)).values_list("activity_id", "data")}

    def compared(record: Record, row: Achievement | None) -> tuple[float, float] | None:
        if row is None:
            return None
        if not _has_clocks(record.entry):
            return record.entry.value, row.value
        mine, other = kinds.get(record.activity_id), kinds.get(row.activity_id or 0)
        return compared_values(
            (None if mine is None else mine.lengths, record.entry.value, record.entry.race_s),
            (None if other is None else other.lengths, row.value, row.race_s))

    found = [SetRecord(r, None if row is None else record_of(row), compared(r, row)) for r, row in pairs]
    return tuple(sorted(found, key=lambda one: (
        -one.record.entry.day.toordinal(), FAMILIES.index(one.record.entry.family)
        if one.record.entry.family in FAMILIES else len(FAMILIES),
        effort_order(one.record.entry.family, one.record.entry.effort))))


def _has_clocks(entry: RecordEntry) -> bool:
    """A swim's time over a distance: the one entry that can have two clocks (``Achievement.race_s``)."""
    return entry.family == "swim" and effort_kind(entry.effort) == KIND_DISTANCE


# ------------------------------------------------------------------ the check of the records


# Only swims are checked for now (Ákos, 14 Dec: other sports later).
CHECKED_FAMILIES: tuple[str, ...] = ("swim",)
# Why a holder looks wrong: fixed codes, in this order; the page says them in words.
REASON_WATCH_DISTANCE = "watch_distance"  # an indoor swim whose distance did not come from its lengths
REASON_FAR_AHEAD = "far_ahead"  # far ahead of the next best on a speed-like record (``far_ahead``)
REASONS: tuple[str, ...] = (REASON_WATCH_DISTANCE, REASON_FAR_AHEAD)
FAR_AHEAD = 1.10  # at least 10 % faster than the next best (Ákos, 14 Dec)
_RATIO_SLACK = 1e-9  # a ratio a float puts a hair under 1.10 is 1.10
# ``ActivityEfforts.distance_source`` of a pool swim worked out from its lengths.
DISTANCE_FROM_LENGTHS = "lengths"


def far_ahead(effort: str, value: float, second: float | None) -> bool:
    """Whether an all-time best ``value`` is at least ``FAR_AHEAD`` faster than ``second`` (the next best of
    the same list): a distance's time (lower is better) or a speed or pace over a duration (higher is
    better). Never a longest or a most (one long workout is no error) or power. False without a second."""
    if second is None or not value > 0 or not second > 0:
        return False
    kind = effort_kind(effort)
    if kind == KIND_DISTANCE:
        ratio = second / value
    elif kind == KIND_DURATION and duration_channel(effort) != CHANNEL_POWER:
        ratio = value / second
    else:
        return False
    return ratio + _RATIO_SLACK >= FAR_AHEAD


def uses_distance(effort: str) -> bool:
    """Whether a record is made from the workout's distance: a distance's time, a speed or pace over a
    duration, the longest distance. Not the longest time, not the most climbing, not power."""
    kind = effort_kind(effort)
    if kind == KIND_DISTANCE:
        return True
    if kind == KIND_DURATION:
        return duration_channel(effort) != CHANNEL_POWER
    return effort == EFFORT_LONGEST_DISTANCE


# A holder's or a second's entry of a distance's record: (whether it is a pool swim worked out from its
# lengths, None: not known; its value; its race clock, None: none).
Clocks = tuple[bool | None, float, float | None]


def compared_values(holder: Clocks, second: Clocks) -> tuple[float, float] | None:
    """The two times a distance's record is compared on, like with like. A lengths swim's value is its swim
    time (the rests at the wall left out); the watch's distance gives a time with every rest in it. Two of one
    kind: their values. A lengths swim against the watch's: the lengths swim's race clock (the rests in) for
    it; without one (a file whose lengths can't be laid) no verdict. A kind not known (a row of best efforts
    that doesn't read, or none): no verdict. None: no verdict."""
    holder_lengths, holder_value, holder_race = holder
    second_lengths, second_value, second_race = second
    if holder_lengths is None or second_lengths is None:
        return None
    if holder_lengths == second_lengths:
        return holder_value, second_value
    if holder_lengths:
        return None if holder_race is None else (holder_race, second_value)
    return None if second_race is None else (holder_value, second_race)


@dataclass(frozen=True)
class HeldRecord:
    """One all-time place a checked workout holds in a list (1: the record, 2 or 3: the places the records
    page shows), why it looks wrong (``REASONS``; none: it doesn't), and for the record the next best of the
    same list."""

    record: Record
    place: int  # its all-time rank now: 1, 2 or 3
    next_value: float | None  # the record's: the all-time second's value, in the same unit; None: none
    next_race_s: float | None  # the second's race clock (a lengths swim's distance time); None: none
    reasons: tuple[str, ...]

    @property
    def far_ahead(self) -> bool:
        return REASON_FAR_AHEAD in self.reasons


@dataclass(frozen=True)
class SuspectRecords:
    """A workout whose all-time records or places look wrong: why (``REASONS``, those of its records and
    places, at least one), every record it holds, and its places 2 and 3 that have a reason, each with its own
    reasons."""

    activity_id: int
    family: str
    start: datetime
    day: date
    reasons: tuple[str, ...]
    records: tuple[HeldRecord, ...]  # in ``effort_order``


@dataclass(frozen=True)
class LeftOut:
    """A workout he left out of the records ("Leave out"), any sport."""

    activity_id: int
    family: str  # the family its records would be in (his sport change counts)
    start: datetime
    day: date


@dataclass(frozen=True)
class RecordsCheck:
    suspects: tuple[SuspectRecords, ...]  # newest first
    left_out: tuple[LeftOut, ...]  # newest first
    freshness: Freshness


@dataclass(frozen=True)
class _Kind:
    """What a workout's stored best efforts say of its distance."""

    lengths: bool  # a pool swim worked out from its lengths
    watch_distance: bool  # an indoor swim whose distance did not come from its lengths (reason 1)


def _kind(data: Any) -> _Kind | None:
    """From a stored row of best efforts. None: the row doesn't read (the version recompute reads its file
    again): no reason from it, and its kind not known."""
    try:
        found = ActivityEfforts.from_dict(data)
    except EngineError:
        return None
    lengths = found.distance_source == DISTANCE_FROM_LENGTHS
    return _Kind(lengths, found.family == "swim" and found.indoor and not lengths)


def _reasons(record: Record, kind: _Kind | None, second: Achievement | None,
             second_kind: _Kind | None) -> tuple[str, ...]:
    """Why one held record looks wrong (the module text of ``records_check``)."""
    entry = record.entry
    found: list[str] = []
    if kind is not None and kind.watch_distance and uses_distance(entry.effort):
        found.append(REASON_WATCH_DISTANCE)
    if second is not None:
        if effort_kind(entry.effort) == KIND_DISTANCE:
            values = compared_values(
                (None if kind is None else kind.lengths, entry.value, entry.race_s),
                (None if second_kind is None else second_kind.lengths, second.value, second.race_s))
            ahead = values is not None and far_ahead(entry.effort, *values)
        else:
            ahead = far_ahead(entry.effort, entry.value, second.value)
        if ahead:
            found.append(REASON_FAR_AHEAD)
    return tuple(found)


def records_check(athlete: Athlete | int) -> RecordsCheck:
    """The check of the records (swim records fix, part 2), worked out live from the stored rows, so it
    follows every change: the all-time record holders of ``CHECKED_FAMILIES`` that look wrong, and the
    workouts he left out of the records.

    A workout is checked unless he said "It's fine" or "Leave out" for it (``ActivityEdit.records_choice``):
    a left-out one is off the list at once, while its records wait for their job (``freshness`` says pending);
    once they are worked out, the next holder is checked the same way. One marked "Not training" is in neither
    list (its word is kept, and counts again when the mark goes). **Each all-time place it holds has its
    own reasons**, from rows already stored; the workout is listed when one of them has one:

    - ``watch_distance``, on **every place the records page shows** (1 to ``RecordSettings.max_rank``, 3;
      Ákos, 15 Dec): a record made from the distance (``uses_distance``: a distance's time, a speed or pace
      over a duration, the longest distance), held by an indoor swim whose distance did not come from its
      lengths (its stored best efforts' ``distance_source``): the watch's own distance of an old pool file. So
      an old watch swim second or third behind a holder is listed too: once he leaves it out, the holder is
      compared with a next best he can trust.
    - ``far_ahead``, on the record only: at least 10 % faster than the all-time second of the same list
      (``far_ahead``), like with like. A distance's time of a lengths swim is its swim time (the rests out),
      the watch's has the rests in: a lengths swim against a watch swim is compared on the lengths swim's race
      clock (the rests in), and gives no verdict without one (``compared_values``). A speed or pace over a
      duration is taken on the wall clock for both (a second at the wall counts 0 m/s, the watch's speed there
      is 0 too): as stored.

    **A list may lack its holder** while the records wait for their job: the merge deleted the holder's row,
    and its entries keep their key with no workout until the job retires them (``_current`` leaves them
    out). Its other places are still checked; the record's "far ahead" then waits for the job.

    A few queries whatever the history: the entries of rank 1 to 3, his words, their workouts' best efforts,
    the left-out workouts, the home zone (their days), the freshness."""
    athlete_id = _athlete_id(athlete)
    rows = (_current(athlete_id).filter(family__in=CHECKED_FAMILIES, period=PERIOD_ALL,
                                        rank_now__lte=records.RECORD_SETTINGS.max_rank)
            .order_by("rank_now", "start", "key"))
    places: dict[tuple[str, str], dict[int, Achievement]] = {}
    for row in rows:
        places.setdefault((row.family, row.effort), {})[row.rank_now] = row
    edits = (ActivityEdit.objects.of(athlete_id)
             .exclude(records_choice=RECORDS_AS_THEY_ARE, not_training=False))
    words: dict[int, str] = {}
    not_training: set[int] = set()  # in no record and in neither list, whatever he said of its records
    for activity_id, word, marked in edits.values_list("activity_id", "records_choice", "not_training"):
        if marked:
            not_training.add(activity_id)
        else:
            words[activity_id] = word
    seen = {row.activity_id for ranked in places.values() for row in ranked.values()}
    efforts = (BestEffort.objects.of(athlete_id).filter(activity_id__in=sorted(pk for pk in seen if pk))
               .values_list("activity_id", "data"))
    kinds = {activity_id: _kind(data) for activity_id, data in efforts}
    held: dict[int, list[HeldRecord]] = {}
    for ranked in places.values():
        second = ranked.get(2)
        for place, row in sorted(ranked.items()):
            if row.activity_id is None or row.activity_id in words or row.activity_id in not_training:
                continue  # his word on it: not checked
            record = record_of(row)
            kind = kinds.get(row.activity_id)
            if place == 1:
                other_kind = None if second is None or second.activity_id is None else kinds.get(
                    second.activity_id)
                held.setdefault(row.activity_id, []).append(HeldRecord(
                    record, place, None if second is None else second.value,
                    None if second is None else second.race_s, _reasons(record, kind, second, other_kind)))
                continue
            # Only the watch's distance here: "far ahead" is the record's.
            reasons = _reasons(record, kind, None, None)
            if reasons:
                held.setdefault(row.activity_id, []).append(HeldRecord(record, place, None, None, reasons))
    suspects = []
    for activity_id, found in held.items():
        reasons = tuple(reason for reason in REASONS if any(reason in one.reasons for one in found))
        if not reasons:
            continue
        found.sort(key=lambda one: effort_order(one.record.entry.family, one.record.entry.effort))
        first = found[0].record.entry
        suspects.append(SuspectRecords(activity_id, first.family, first.start, first.day, reasons,
                                       tuple(found)))
    suspects.sort(key=lambda suspect: (suspect.start, suspect.activity_id), reverse=True)
    return RecordsCheck(tuple(suspects), _left_out(athlete_id, words), freshness(athlete_id))


def _left_out(athlete_id: int, words: dict[int, str]) -> tuple[LeftOut, ...]:
    """The workouts he left out, newest first, with the family their records would be in: their best efforts'
    (his sport change counts there), else his sport change, else their own."""
    ids = sorted(activity_id for activity_id, word in words.items() if word == RECORDS_LEFT_OUT)
    if not ids:
        return ()
    home = days.home_zone_of(athlete_id)
    found = (Activity.objects.of(athlete_id).filter(pk__in=ids)
             .values_list("id", "start_time", "utc_offset_min", "family", "best_efforts__family",
                          "edit__sport_override"))
    out = [LeftOut(pk, efforts_family or override or family, start, local_day(start, offset, home))
           for pk, start, offset, family, efforts_family, override in found]
    return tuple(sorted(out, key=lambda one: (one.start, one.activity_id), reverse=True))


# ------------------------------------------------------------------ streaks and totals, worked out on read


def _items(rows: Iterable[tuple[Any, ...]]) -> list[HistoryItem]:
    """Stage-A rows read from their columns (``_COLUMNS``, and the load's points when asked for), as the
    engine's items: start, offset, family, the activity's own totals and its versions. The efforts and the
    marks only the records read (indoor, cut, GPS height, the distance's source) are left empty: streaks and
    totals never read them (a test holds the results to the engine's over the full rows)."""
    return [HistoryItem(row[0], ActivityEfforts(
        start=row[1], utc_offset_min=row[2], family=row[3], indoor=False, cut=None, gpx_altitude=False,
        distance_source="", distance_m=row[5], moving_s=row[4], climb_m=row[6], efforts=(),
        engine_version=row[7], settings_version=row[8]), row[9] if len(row) > len(_COLUMNS) else None)
        for row in rows]


_COLUMNS = ("activity_id", "start", "utc_offset_min", "family", "moving_s", "distance_m", "climb_m",
            "engine_version", "settings_version")
_POINTS = "activity__load__picked_points"  # a left join: None when the activity has no load row


def _counted_rows(athlete_id: int) -> QuerySet[BestEffort]:
    """The stage-A rows the streaks, the totals and the milestones are made of: every workout's that is
    training."""
    return BestEffort.objects.of(athlete_id).filter(is_training("activity__"))


@dataclass(frozen=True)
class StreaksNow:
    streaks: Streaks  # the engine's: today, the current and the longest streaks of days and of weeks
    freshness: Freshness


def counted_items(athlete: Athlete | int) -> list[HistoryItem]:
    """Every workout that is training, as the streaks and the milestones read it (no load points), in one
    query: for a page that shows both (Home)."""
    return _items(_counted_rows(_athlete_id(athlete)).values_list(*_COLUMNS))


def streaks(athlete: Athlete | int, *, now: datetime | None = None,
            items: Sequence[HistoryItem] | None = None) -> StreaksNow:
    """The streaks for the athlete's local today (``now``: the moment to work them out for, default now),
    from every stored stage-A row. Rules: the engine's ``streaks_of`` (a workout day is 10 minutes of moving
    time, all sports together). ``items``: his ``counted_items``, when the caller has them already."""
    athlete_id = _athlete_id(athlete)
    found = streaks_of(counted_items(athlete_id) if items is None else items, days.home_zone_of(athlete_id),
                       timezone.now() if now is None else now, records.STREAK_SETTINGS)
    return StreaksNow(found, freshness(athlete_id))


def period_start(period: str, day: date) -> date:
    """The first day of the week (its Monday), the month or the year that holds ``day``."""
    if period == PERIOD_WEEK:
        return week_of(day)
    if period == PERIOD_MONTH:
        return month_of(day)
    if period == PERIOD_YEAR:
        return year_of(day)
    raise ValueError("a period is 'week', 'month' or 'year'")


def _next_start(period: str, first: date) -> date:
    """The first day of the period after the one that starts on ``first``."""
    if period == PERIOD_WEEK:
        return first + timedelta(days=7)
    if period == PERIOD_MONTH:
        return (first + timedelta(days=32)).replace(day=1)
    return first.replace(year=first.year + 1)


def _previous_start(period: str, first: date) -> date:
    """The first day of the period before the one that starts on ``first``."""
    if period == PERIOD_WEEK:
        return first - timedelta(days=7)
    if period == PERIOD_MONTH:
        return (first - timedelta(days=1)).replace(day=1)
    return first.replace(year=first.year - 1)


# The most periods a page of totals may skip (``recent_totals``): 191 years of weeks.
SKIP_MAX = 10_000


def last_periods(period: str, last: date, count: int) -> tuple[date, ...]:
    """The first days of the ``count`` weeks, months or years up to the one holding ``last``, oldest first.
    None before 1 January of the year 1 (the calendar's first day)."""
    if type(count) is not int or count < 1:
        raise ValueError("a count is a whole number of at least 1")
    found = [period_start(period, last)]
    while len(found) < count:
        try:
            found.append(_previous_start(period, found[-1]))
        except (OverflowError, ValueError):
            break  # before the calendar's first day
    return tuple(reversed(found))


@dataclass(frozen=True)
class Totals:
    period: str  # "week", "month" or "year"
    first: date  # the first day of the first period of the range
    last: date  # the first day of the last period of the range
    scope: str
    totals: tuple[PeriodTotal, ...]  # the engine's, oldest first; only periods that hold an activity
    freshness: Freshness


def totals(athlete: Athlete | int, period: str, first: date, last: date, scope: str = SCOPE_ALL) -> Totals:
    """The totals of ``scope`` (``all`` or ``sport:<family>``) for every week, month or year from the one that
    holds the local day ``first`` to the one that holds ``last``. Periods with no activity have no total (as
    the engine's ``totals_of``): a page shows them as zero. The points are the stored loads' picked points; an
    activity without a load row adds none and is counted in ``without_points``."""
    athlete_id = _athlete_id(athlete)
    if period not in TOTAL_PERIODS:
        raise ValueError("a period is 'week', 'month' or 'year'")
    try:
        family_of(scope)
    except EngineError:
        raise ValueError("a scope is 'all' or 'sport:<family>'") from None
    if first > last:
        raise ValueError("the first day is after the last")
    low, high = period_start(period, first), period_start(period, last)
    # The margin must not leave the calendar (a page of totals far back, ``SKIP_MAX``).
    since = datetime.combine(max(low, date.min + MARGIN), time.min, tzinfo=UTC) - MARGIN
    until = datetime.combine(_next_start(period, high), time.min, tzinfo=UTC) + MARGIN
    rows = _counted_rows(athlete_id).filter(start__gte=since, start__lt=until)
    if scope != SCOPE_ALL:
        rows = rows.filter(family=family_of(scope))  # one sport's totals need only its own rows
    found = tuple(t for t in totals_of(_items(rows.values_list(*_COLUMNS, _POINTS)),
                                       days.home_zone_of(athlete_id))
                  if t.period == period and t.scope == scope and low <= t.first_day <= high)
    return Totals(period, low, high, scope, found, freshness(athlete_id))


def recent_totals(athlete: Athlete | int, period: str, today: date, count: int, scope: str = SCOPE_ALL,
                  *, skip: int = 0) -> tuple[tuple[date, ...], Totals]:
    """The last ``count`` weeks, months or years up to the one holding ``today`` (the athlete's), and the one
    after it too when it holds a workout of ``scope`` already, and their totals: the first days of the
    periods (oldest first) and ``totals`` of them. A workout can be dated after home's today (a trip east: its
    local day is tomorrow already), and at a week's, month's or year's end its period is the next one (review
    of 7c, C2): that period is read by the same query, and listed when it holds one. Nothing is left out.

    ``skip`` (page fixes, S5): the ``count`` periods before the last ``skip`` ones, so pages of 12 (0, 12, 24)
    leave no period out and list none twice; the period after today's is on the first page only."""
    if type(skip) is not int or not 0 <= skip <= SKIP_MAX:
        raise ValueError(f"the periods to skip are a whole number from 0 to {SKIP_MAX}")
    if skip > 0:
        starts = last_periods(period, last_periods(period, today, skip + 1)[0], count)
        return starts, totals(athlete, period, starts[0], starts[-1], scope)
    starts = last_periods(period, today, count)
    try:
        following: date | None = _next_start(period, starts[-1])
    except (OverflowError, ValueError):
        following = None  # today's period is the calendar's last
    if following is None:
        return starts, totals(athlete, period, starts[0], starts[-1], scope)
    found = totals(athlete, period, starts[0], following, scope)
    if any(t.first_day == following for t in found.totals):
        return (*starts, following), found
    kept = tuple(t for t in found.totals if t.first_day <= starts[-1])
    return starts, Totals(found.period, starts[0], starts[-1], scope, kept, found.freshness)


# ------------------------------------------------------------------ milestones, worked out on read


@dataclass(frozen=True)
class MilestonesNow:
    milestones: Milestones  # the engine's: all sports together, then each sport that has a workout
    freshness: Freshness


def _milestones(athlete_id: int, now: datetime | None, items: Sequence[HistoryItem] | None = None,
                home: tzinfo | None = None) -> Milestones:
    """The engine's milestones, and the explored squares' steps with all sports together (once he has
    reached one)."""
    zone = days.home_zone_of(athlete_id) if home is None else home
    found = milestones_of(counted_items(athlete_id) if items is None else items, zone,
                          timezone.now() if now is None else now)
    squares = explored_read.ladder(athlete_id, home=zone)
    if squares is None or not squares.steps:
        return found
    return replace(found, sports=tuple(
        replace(one, ladders=(*one.ladders, squares)) if one.scope == SCOPE_ALL else one
        for one in found.sports))


def milestones(athlete: Athlete | int, *, now: datetime | None = None) -> MilestonesNow:
    """The milestones, the Eddington numbers and the best months and years, from every stored stage-A row (the
    engine's ``milestones_of``); this month and this year are ``now``'s, the athlete's local ones. Two
    queries, the explored squares' two at most and the freshness', whatever the history."""
    athlete_id = _athlete_id(athlete)
    return MilestonesNow(_milestones(athlete_id, now), freshness(athlete_id))


@dataclass(frozen=True)
class ReachedStep:
    """A step reached: what of, how far, when, and by which workout."""

    scope: str  # "all" or "sport:<family>"
    measure: str  # "workouts", "distance", "climb", "moving_time" or "squares"
    step: MilestoneStep  # its goal (a count, metres or seconds), its local day, its workout (``ref``)
    name: str | None  # a step with a name: "everest"

    @property
    def activity_id(self) -> int:
        return self.step.ref


# Of two steps equally far up, the one that says more.
_TELLING = (MEASURE_DISTANCE, MEASURE_CLIMB, MEASURE_WORKOUTS, MEASURE_MOVING_TIME, MEASURE_SQUARES)


def milestones_since(athlete: Athlete | int, since: date, *, items: Sequence[HistoryItem] | None = None,
                     home: tzinfo | None = None) -> tuple[ReachedStep, ...]:
    """The steps reached on the local day ``since`` or later, **most telling first** (our choice): a step
    with a name (Everest), then the further up its ladder the better (the 1,000th swim before the first 100
    km), then distance, climbing, workouts, time and explored squares in that order, then the newest. Two
    queries whatever the history, none when the caller has his ``counted_items`` and his home zone, and
    two at most for the squares. A workout that came in late counts with its own day, not with the day it
    came in."""
    found = _milestones(_athlete_id(athlete), None, items, home)  # "now": only for this month and year
    order = [one.scope for one in found.sports]
    reached = [(steps_before(one.scope, ladder.measure, step.goal),
                ReachedStep(one.scope, ladder.measure, step, goal_name(ladder.measure, step.goal)))
               for one in found.sports for ladder in one.ladders for step in ladder.steps
               if step.day >= since]
    reached.sort(key=lambda pair: (pair[1].name is None, -pair[0], _TELLING.index(pair[1].measure),
                                   -pair[1].step.day.toordinal(), order.index(pair[1].scope)))
    return tuple(step for _, step in reached)
