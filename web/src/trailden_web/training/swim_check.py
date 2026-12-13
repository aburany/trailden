"""The swim check (``trailden-web swim_check``): what the stored files of the athlete's swims hold, in counts.

**Why.** His swim records look wrong: 100, 200 and 400 m tops no one swims (likely swims recorded with GPS,
an old watch, 2015 to 2020), and his recent pool 1500 m swims (36 to 38 minutes) missing, an older and slower
one shown instead. The code says why it could be: the FIT reader takes the distance from the ``record``
messages only and never reads the ``length`` messages, which is where a pool watch keeps its distance
(``readers.fit``); the distance efforts run on the race clock (the rests at the wall count) and spread a pool
swim's distance jumps (``records.efforts``); and indoor and GPS swims set the same distance records
(``records.history``). We can't see his files: this check, run on the NAS before the fix, says which of these
holds, and prints counts only.

**It reads only.** No row is written, no job queued, no lock taken: the rows are read in one transaction
that is read-only when it is the outermost one (on the NAS it always is), and each workout's **primary file**
(``ActivitySource.primary``: the one its values come from) is read again from the stored copy, one file at a
time, the way the processing reads it (``files.read_bytes``, the engine's loader, its FIT decoder). At most
``MAX_FILES`` files are read, newest workout first; a file over the limit is counted as not read
(``over_the_limit``). A file that can't be read is counted under its fixed code (the engine's, or the store's:
``raw_file_missing``, ``raw_file_changed`` ...), never named.

**Which workouts.** The swims as the records see them: the family the best efforts are worked out for
(``BestEffort.family``: his own sport change when he made one, else the engine's). Swims only by his change,
and swims he changed to another sport (left out), are counted in the header.

**Kinds**, from the stored row. ``pool``: a swim from a file that says lap swimming (``sub_sport``
``lap_swimming``). ``with GPS``: a swim from another file whose positions are there. ``other``: a swim
without a file (a row of a source's list), or a file that is neither (no lap swimming, no positions: an old
watch's "generic" swim, say). Note: the efforts treat every swim without positions as a pool swim
(``Activity.indoor``, ``records.efforts``), so such a file is one in the records; it is apart here so the
check can tell it from a real lap swim.

**What is counted**, for each kind, each year (of the workout's local day, ``days.day_of``) and each source
and format of the primary (``merge_store.sources_of``: every export that holds the file, joined by ``+``):
the workouts; the files read and not read (by code); the FIT files whose ``record`` messages carry a distance
(one number at least) and those that carry none; the FIT files with ``length`` messages, and their lengths in
total, active and idle (a rest at the wall); the FIT files whose session names a pool length, by size (25 m,
50 m, 25 yd, other); the workouts with a stored best effort for 100, 400 and 1500 m (read from
``BestEffort``, never worked out); and, for the pool swims read, their times from the ``length`` messages
against their stored efforts.

**Times from the lengths** (``fit_facts``: what a reader that took a pool swim's distance from its lengths
would see). A distance takes whole active lengths in a row (``lengths_needed``: the pool length as FIT keeps
it, to 0.01 m, so 3 lengths of a 33 1/3 m pool make 100 m; 5 lengths of 25 yd, 114.3 m, make 100 m, so a
yard pool's times read slow). A swim **makes** a distance when it has that many active lengths and names a
pool length, whatever time fields they carry. Its time on **swim time** is the fastest such run's own timer
times added up (the rests out); on the **race clock**, from its first length's start to its last length's end
(the rests between them in; the stored efforts' clock). A clock gives no time when an active length lacks its
fields, when the lengths are out of order on it, or when the run takes no time.

**The comparisons**, counts and fixed words only: per group, the pool swims that make a distance and have no
stored effort for it; and of the pool swims with both a stored effort and a time from the lengths, per clock,
how many have that time faster, the same (``against``: at most ``SAME_WITHIN_S`` apart) or slower. Over all
the swims: which kind holds each **stored record** (the all-time entry the records page shows: rank 1, period
``all``, not retired; ``none`` without one), whether the records are up to date, and whether the best time
from the lengths of all the pool swims read beats it on each clock (``beats``: as the records compare times,
fewer whole seconds, rounded half up; equalling is not beating), with the pool swims whose files were not read
(left out of those times).

Nothing it prints or logs holds a time, a pace, a distance, a date finer than the year, a name or an id: fixed
words and counts only, safe to paste. The times live in memory only, for the comparisons.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from django.db import connection, transaction
from django.db.models import Q

from trailden_engine.errors import EngineError
from trailden_engine.loading import MAX_INPUT_BYTES, load_bytes
from trailden_engine.model import SourceFormat
from trailden_engine.readers.common import number
from trailden_engine.readers.fit import decode_fit
from trailden_engine.records import PERIOD_ALL, ActivityEfforts, distance_code
from trailden_engine.records.history import STEP_TIME_S
from trailden_engine.version import ENGINE_VERSION
from trailden_web.training import days, files, merge_store, records_read
from trailden_web.training.codes import FORMATS, ConnectionKind, StoreError
from trailden_web.training.models import Achievement, Activity, ActivityEdit, ActivitySource, BestEffort

LOGGER = logging.getLogger("trailden_web.training")

TITLE = "TRAILDEN SWIM CHECK"
SWIM = "swim"
LAP_SWIMMING = "lap_swimming"  # the FIT profile's sub sport of a pool swim
KIND_POOL, KIND_GPS, KIND_OTHER = "pool", "with GPS", "other"
KINDS: tuple[str, ...] = (KIND_POOL, KIND_GPS, KIND_OTHER)
NO_FILE = "no file"
MAX_FILES = 500  # the most files one run reads (newest workout first): a few minutes on the NAS at most
PROGRESS_EVERY = 50  # a progress line after every this many files read
# The distances: (the words printed, the distance's name in the efforts' settings, metres).
EFFORTS: tuple[tuple[str, str, float], ...] = (
    ("100 m", "100m", 100.0), ("400 m", "400m", 400.0), ("1500 m", "1500m", 1500.0))
# FIT keeps the pool length to 0.01 m: a length may be up to half a hundredth longer than it says.
POOL_ROUNDING_M = 0.005
SWIM_TIME, RACE_CLOCK = "swim", "race"
FASTER, SAME, SLOWER = "faster", "same", "slower"
OUTCOMES: tuple[str, ...] = (FASTER, SAME, SLOWER)
SAME_WITHIN_S = 1.0  # a time from the lengths at most this far from the stored one is the same
ORDER_SLACK_S = 1.0  # a length may start this much before the one before it ends (whole-second stamps)
YES, NO = "yes", "no"
NO_RECORD = "no stored best"
NO_LENGTHS_TIME = "no time from lengths"
NO_HOLDER = "none"
# The pool sizes told apart, by the session's pool length (metres: 25 yd is 22.86 m), and how near counts.
POOLS: tuple[tuple[str, float], ...] = (("25 m", 25.0), ("50 m", 50.0), ("25 yd", 22.86))
POOL_OTHER = "other"
POOL_TOLERANCE_M = 0.05
ACTIVE, IDLE = "active", "idle"  # a length message's ``length_type`` (the FIT profile's words)
# Why a file was not read, next to the engine's codes and the store's (``files.StorageError``).
NO_PRIMARY = "no_primary"  # a workout from a file without a primary (the database allows none)
NOT_STORED = "not_stored"  # the primary's row keeps no stored file
OVER_THE_LIMIT = "over_the_limit"  # beyond ``MAX_FILES``: not read
INTERNAL = "internal_error"  # anything else: its class name is logged, never its text
UNKNOWN_SOURCE = "unknown_source"
UNKNOWN_FORMAT = "unknown"
_SOURCES = frozenset(kind.value for kind in ConnectionKind)
_CHUNK = 1000


# ------------------------------------------------------------------ one FIT file


@dataclass(frozen=True)
class FitFacts:
    """What the check counts of one FIT file (``fit_facts``). The times are for the comparisons only: never
    printed, logged or put into an error."""

    record_distance: bool  # a ``record`` message carries a distance (one number at least)
    with_lengths: bool  # it has ``length`` messages
    active: int  # of them, active lengths
    idle: int  # and idle ones (a rest at the wall)
    pool: str | None  # the session's pool length: a ``POOLS`` name or ``POOL_OTHER``; None: it names none
    makes: tuple[bool, ...]  # per ``EFFORTS``: enough active lengths in a row (and a pool length)
    swim_time: tuple[float | None, ...]  # per ``EFFORTS``: the time from the lengths, rests out (None: none)
    race_clock: tuple[float | None, ...]  # the same, the rests in


def pool_length_m(sessions: Iterable[Mapping[str, Any]]) -> float | None:
    """The pool length the first session that names one gives, in metres. None: none names one."""
    for session in sessions:
        value = number(session.get("pool_length"))
        if value is not None and value > 0:
            return value
    return None


def pool_size(metres: float) -> str:
    """A ``POOLS`` name, or ``POOL_OTHER``."""
    for name, size in POOLS:
        if abs(metres - size) <= POOL_TOLERANCE_M:
            return name
    return POOL_OTHER


def lengths_needed(metres: float, pool_m: float) -> int:
    """The whole active lengths that make ``metres`` in a pool of ``pool_m`` (as FIT keeps it, to 0.01 m)."""
    return math.ceil(metres / (pool_m + POOL_ROUNDING_M) - 1e-9)


def fit_facts(messages: Mapping[str, Sequence[Mapping[str, Any]]]) -> FitFacts:
    """What the check counts of one decoded FIT file (``readers.fit.decode_fit``), and its times from the
    lengths (the module text). Never raises on odd values: a value not of the expected type is no value."""
    records = messages.get("record_mesgs") or ()
    record_distance = any(number(record.get("distance")) is not None for record in records)
    lengths = list(messages.get("length_mesgs") or ())
    active = [length for length in lengths if length.get("length_type") == ACTIVE]
    idle = sum(1 for length in lengths if length.get("length_type") == IDLE)
    metres = pool_length_m(messages.get("session_mesgs") or ())
    needed = [lengths_needed(distance, metres) if metres is not None else 0 for _, _, distance in EFFORTS]
    makes = tuple(0 < count <= len(active) for count in needed)
    race_runs, swim_runs = _race_runs(active), _swim_runs(active)
    return FitFacts(
        record_distance=record_distance, with_lengths=bool(lengths), active=len(active), idle=idle,
        pool=None if metres is None else pool_size(metres), makes=makes,
        swim_time=tuple(_fastest(swim_runs, count) if made else None for count, made in zip(needed, makes,
                                                                                             strict=True)),
        race_clock=tuple(_fastest(race_runs, count) if made else None for count, made in zip(needed, makes,
                                                                                              strict=True)))


def _race_runs(active: Sequence[Mapping[str, Any]]) -> list[tuple[float, float]] | None:
    """Each active length's start and end on the race clock (seconds); None: a length lacks one, or the
    lengths are out of order."""
    runs: list[tuple[float, float]] = []
    for length in active:
        start, end = length.get("start_time"), length.get("timestamp")
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            return None
        begins, ends = start.timestamp(), end.timestamp()
        if ends < begins or (runs and begins + ORDER_SLACK_S < runs[-1][1]):
            return None
        runs.append((begins, ends))
    return runs


def _swim_runs(active: Sequence[Mapping[str, Any]]) -> list[tuple[float, float]] | None:
    """Each active length's start and end on swim time: its timer time, the lengths one after the other
    with no rest between them. None: a length lacks its timer time."""
    runs: list[tuple[float, float]] = []
    at = 0.0
    for length in active:
        seconds = number(length.get("total_timer_time"))
        if seconds is None or seconds < 0:
            return None
        runs.append((at, at + seconds))
        at += seconds
    return runs


def _fastest(runs: Sequence[tuple[float, float]] | None, count: int) -> float | None:
    """The shortest time ``count`` lengths in a row take, from the first one's start to the last one's end.
    None: no clock, or no run takes any time."""
    if runs is None or count < 1:
        return None
    times = [runs[first + count - 1][1] - runs[first][0] for first in range(len(runs) - count + 1)]
    taken = [seconds for seconds in times if seconds > 0]
    return min(taken) if taken else None


def against(lengths_s: float, stored_s: float) -> str:
    """A time from the lengths against the stored effort: ``faster``, ``same`` (at most ``SAME_WITHIN_S``
    apart) or ``slower``."""
    if lengths_s < stored_s - SAME_WITHIN_S:
        return FASTER
    return SLOWER if lengths_s > stored_s + SAME_WITHIN_S else SAME


def _whole_seconds(seconds: float) -> int:
    """A time as the records compare it (``records.history``): whole seconds, rounded half up."""
    return math.floor(seconds / STEP_TIME_S + 0.5)


def beats(best_s: float | None, record_s: float | None) -> str:
    """Whether the best time from the lengths beats the stored record: ``yes`` (fewer whole seconds, as the
    records compare: equalling is not beating), ``no``, ``no time from lengths``, or ``no stored best``."""
    if best_s is None:
        return NO_LENGTHS_TIME
    if record_s is None:
        return NO_RECORD
    return YES if _whole_seconds(best_s) < _whole_seconds(record_s) else NO


# ------------------------------------------------------------------ the swims, from the rows


@dataclass(frozen=True)
class Primary:
    """A workout's primary file as the check reads it: where it is stored and the hash its row holds."""

    stored_path: str | None
    sha256: str


@dataclass(frozen=True)
class Swim:
    """One swim as the check groups it. Only fixed words, the year and counts made from it are printed."""

    kind: str  # a ``KINDS`` word
    year: int  # of the workout's local day
    source: str  # the primary's sources and format (``source_label``), or ``NO_FILE``
    has_file: bool
    primary: Primary | None  # None: no file, or (``has_file``) no primary found
    stored: tuple[float | None, ...]  # per ``EFFORTS``: its stored best effort, in seconds; None: none


@dataclass(frozen=True)
class Found:
    """The athlete's swims, newest first, the header's counts and the stored records."""

    swims: tuple[Swim, ...]
    by_edit: int  # swims only by his own sport change
    edited_away: int  # swims he changed to another sport (left out)
    unreadable_effort_rows: int  # stored best-effort rows that don't read (counted as no effort)
    holders: tuple[str, ...]  # per ``EFFORTS``: the kind of the workout that holds the record (``none``)
    records: tuple[float | None, ...]  # per ``EFFORTS``: the record, in seconds; None: none
    records_up_to_date: bool


def kind_of(activity: Activity) -> str:
    """The module text's kinds, from the stored row (the sub sport is only compared, never printed)."""
    if not activity.has_file:
        return KIND_OTHER
    if activity.sub_sport == LAP_SWIMMING:
        return KIND_POOL
    return KIND_GPS if activity.has_gps else KIND_OTHER


def source_label(sources: Iterable[str], fmt: str) -> str:
    """``garmin_export fit``, ``garmin_export+strava_archive fit`` ...: fixed words only."""
    kinds = sorted({kind if kind in _SOURCES else UNKNOWN_SOURCE for kind in sources}) or [UNKNOWN_SOURCE]
    return f"{'+'.join(kinds)} {fmt if fmt in FORMATS else UNKNOWN_FORMAT}"


def _chunks(ids: Sequence[int]) -> Iterable[Sequence[int]]:
    for start in range(0, len(ids), _CHUNK):
        yield ids[start:start + _CHUNK]


def find_swims(athlete_id: int) -> Found:
    """The athlete's swims (the module text), read in one transaction, read-only when it is the outermost."""
    outermost = not connection.in_atomic_block
    with transaction.atomic():
        if outermost:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
        return _find_swims(athlete_id)


def _find_swims(athlete_id: int) -> Found:
    overrides = dict(ActivityEdit.objects.of(athlete_id).exclude(sport_override="")
                     .values_list("activity_id", "sport_override"))
    to_swim = [pk for pk, family in overrides.items() if family == SWIM]
    rows = (Activity.objects.of(athlete_id).filter(Q(family=SWIM) | Q(pk__in=to_swim))
            .only("id", "athlete_id", "start_time", "utc_offset_min", "family", "sub_sport", "has_gps",
                  "has_file")
            .order_by("-start_time", "-id"))
    chosen: list[Activity] = []
    by_edit = edited_away = 0
    for activity in rows:
        if overrides.get(activity.pk, activity.family) != SWIM:
            edited_away += 1
        else:
            by_edit += activity.family != SWIM
            chosen.append(activity)
    ids = [activity.pk for activity in chosen]
    primaries: dict[int, tuple[int, Primary, str]] = {}
    for chunk in _chunks(ids):
        for activity_id, raw_id, path, sha256, fmt in (
                ActivitySource.objects.of(athlete_id).filter(activity_id__in=chunk, primary=True)
                .values_list("activity_id", "raw_file_id", "raw_file__stored_path", "raw_file__sha256",
                             "raw_file__format")):
            primaries[activity_id] = (raw_id, Primary(path, sha256), fmt)
    sources = merge_store.sources_of(athlete_id, (raw_id for raw_id, _, _ in primaries.values()))
    efforts: dict[int, tuple[float | None, ...]] = {}
    unreadable = 0
    for chunk in _chunks(ids):
        for activity_id, data in (BestEffort.objects.of(athlete_id).filter(activity_id__in=chunk)
                                  .values_list("activity_id", "data")):
            try:
                found = ActivityEfforts.from_dict(data)
            except EngineError:
                unreadable += 1
                continue
            efforts[activity_id] = tuple(_value(found, name) for _, name, _ in EFFORTS)
    home = days.home_zone_of(athlete_id)
    swims = []
    for activity in chosen:
        primary = primaries.get(activity.pk)
        if not activity.has_file:
            source = NO_FILE
        elif primary is None:
            source = source_label((), "")
        else:
            source = source_label(sources.get(primary[0], ()), primary[2])
        swims.append(Swim(kind=kind_of(activity), year=days.day_of(activity, home).year, source=source,
                          has_file=activity.has_file, primary=primary[1] if primary is not None else None,
                          stored=efforts.get(activity.pk, (None,) * len(EFFORTS))))
    kinds = {activity.pk: kind_of(activity) for activity in chosen}
    holders, values = zip(*(_record(athlete_id, name, kinds) for _, name, _ in EFFORTS), strict=True)
    return Found(tuple(swims), by_edit, edited_away, unreadable, tuple(holders), tuple(values),
                 records_read.freshness(athlete_id).up_to_date)


def _value(found: ActivityEfforts, name: str) -> float | None:
    effort = found.effort(distance_code(name))
    return None if effort is None else effort.value


def _record(athlete_id: int, name: str, kinds: Mapping[int, str]) -> tuple[str, float | None]:
    """The kind of the workout that holds the stored swim record of a distance (the all-time entry the records
    page shows first: ``records_read``), and its time. ``none`` without one."""
    row = (Achievement.objects.of(athlete_id)
           .filter(retired_at__isnull=True, activity__isnull=False, family=SWIM, period=PERIOD_ALL,
                   effort=distance_code(name))
           .order_by("rank_now", "start", "key").values_list("activity_id", "value").first())
    if row is None:
        return NO_HOLDER, None
    activity_id, value = row
    kind = kinds.get(activity_id)
    if kind is None:  # no swim of his any more (the records are out of date): its kind as it is now
        holder = (Activity.objects.of(athlete_id).filter(pk=activity_id)
                  .only("id", "athlete_id", "has_file", "sub_sport", "has_gps").first())
        kind = NO_HOLDER if holder is None else kind_of(holder)
    return kind, value


# ------------------------------------------------------------------ reading the files


@dataclass(frozen=True)
class Read:
    """What reading one primary file gave: ``code`` why it was not read (None: it was); ``facts`` for a FIT
    file that was read (None: not FIT, or not read)."""

    code: str | None = None
    facts: FitFacts | None = None


def read_primary(primary: Primary | None) -> Read:
    """Read one stored primary file again, the way the processing reads it (``files.read_bytes``, the
    engine's loader, the sha256 its row holds, the FIT decoder), and count what ``fit_facts`` counts. Never
    raises: a file that can't be read is a fixed code."""
    if primary is None:
        return Read(NO_PRIMARY)
    if primary.stored_path is None:
        return Read(NOT_STORED)
    try:
        loaded = load_bytes(files.read_bytes(primary.stored_path, MAX_INPUT_BYTES))
        if loaded.sha256 != primary.sha256:
            return Read(StoreError.RAW_FILE_CHANGED.value)
        if loaded.format is not SourceFormat.FIT:
            return Read()
        return Read(facts=fit_facts(decode_fit(loaded.data)))
    except EngineError as exc:
        return Read(exc.code.value)
    except files.StorageError as exc:
        return Read(exc.code)
    except Exception as exc:  # noqa: BLE001 (one odd file must not end the check; its text could quote a value)
        LOGGER.warning("swim_check: a file was not read: %s (cause %s)", INTERNAL, type(exc).__name__)
        return Read(INTERNAL)


# ------------------------------------------------------------------ the counts


@dataclass
class Counts:
    """One group's counts (the module text)."""

    workouts: int = 0
    read: int = 0
    fit: int = 0
    record_distance: int = 0
    no_record_distance: int = 0
    with_lengths: int = 0
    active: int = 0
    idle: int = 0
    pool_named: int = 0
    pools: Counter[str] = field(default_factory=Counter)
    efforts: Counter[str] = field(default_factory=Counter)
    not_read: Counter[str] = field(default_factory=Counter)
    missing: Counter[str] = field(default_factory=Counter)  # by distance name
    compared: Counter[tuple[str, str, str]] = field(default_factory=Counter)  # (name, clock, outcome)

    def add(self, swim: Swim, read: Read | None) -> None:
        self.workouts += 1
        self.efforts.update(name for (_, name, _), stored in zip(EFFORTS, swim.stored, strict=True)
                            if stored is not None)
        if read is None:
            return
        if read.code is not None:
            self.not_read[read.code] += 1
            return
        self.read += 1
        facts = read.facts
        if facts is None:
            return
        self.fit += 1
        if facts.record_distance:
            self.record_distance += 1
        else:
            self.no_record_distance += 1
        if facts.with_lengths:
            self.with_lengths += 1
            self.active += facts.active
            self.idle += facts.idle
        if facts.pool is not None:
            self.pool_named += 1
            self.pools[facts.pool] += 1
        if swim.kind == KIND_POOL:
            self._compare(swim, facts)

    def _compare(self, swim: Swim, facts: FitFacts) -> None:
        """A pool swim's times from its lengths against its stored efforts (the module text): counts only."""
        for i, (_, name, _) in enumerate(EFFORTS):
            stored = swim.stored[i]
            if stored is None:
                self.missing[name] += facts.makes[i]
                continue
            for clock, times in ((SWIM_TIME, facts.swim_time), (RACE_CLOCK, facts.race_clock)):
                found = times[i]
                if found is not None:
                    self.compared[(name, clock, against(found, stored))] += 1

    def not_read_text(self) -> str:
        """How many were not read, and why: ``2 (raw_file_changed 1, raw_file_missing 1)``."""
        codes = ", ".join(f"{code} {count}" for code, count in sorted(self.not_read.items()))
        return f"{sum(self.not_read.values())}" + (f" ({codes})" if codes else "")

    def lines(self) -> list[str]:
        pools = ", ".join(f"{name} {self.pools[name]}" for name in (*(name for name, _ in POOLS), POOL_OTHER))
        efforts = ", ".join(f"{words} {self.efforts[name]}" for words, name, _ in EFFORTS)
        missing = ", ".join(f"{words} {self.missing[name]}" for words, name, _ in EFFORTS)
        return [
            f"  workouts: {self.workouts}",
            f"  files read: {self.read} (FIT {self.fit}); not read: {self.not_read_text()}",
            f"  FIT files whose records carry a distance: {self.record_distance}; carry none: "
            f"{self.no_record_distance}",
            f"  FIT files with length messages: {self.with_lengths}; their lengths: active {self.active}, "
            f"idle (rest) {self.idle}",
            f"  FIT files whose session names a pool length: {self.pool_named} ({pools})",
            f"  workouts with a stored best effort: {efforts}",
            f"  pool swims whose active lengths make it, with no stored effort: {missing}",
            "  pool swims with a stored effort and a time from the lengths; that time faster / same (within "
            "1 s) / slower:",
            *(f"    {words}: swim time (rests out) {self._outcomes(name, SWIM_TIME)}; race clock (rests in) "
              f"{self._outcomes(name, RACE_CLOCK)}" for words, name, _ in EFFORTS),
        ]

    def _outcomes(self, name: str, clock: str) -> str:
        """``2 = 0 / 2 / 0``: the swims compared on a clock, then faster / same / slower."""
        counts = [self.compared[(name, clock, outcome)] for outcome in OUTCOMES]
        return f"{sum(counts)} = {' / '.join(str(count) for count in counts)}"


def check(athlete_id: int, write: Callable[[str], None]) -> None:
    """The check for one athlete, line by line through ``write`` (the title first, progress lines while the
    files are read). Reads only."""
    found = find_swims(athlete_id)
    with_file = [swim for swim in found.swims if swim.has_file]
    to_read = min(len(with_file), MAX_FILES)
    write(TITLE)
    write("reads only and changes nothing; fixed words and counts only (safe to paste)")
    write(f"engine version: {ENGINE_VERSION}")
    write(f"swim workouts: {len(found.swims)} (from a file {len(with_file)}, without a file "
          f"{len(found.swims) - len(with_file)})")
    write(f"  swims only by his own sport change: {found.by_edit}; swims he changed to another sport (left "
          f"out): {found.edited_away}")
    write(f"  stored best-effort rows that don't read (counted as no effort): {found.unreadable_effort_rows}")
    write(f"files to read (each workout's primary, newest first, at most {MAX_FILES}): {to_read}")
    reads: list[Read | None] = []
    done = 0
    for swim in found.swims:
        if not swim.has_file:
            reads.append(None)
        elif done >= MAX_FILES:
            reads.append(Read(OVER_THE_LIMIT))
        else:
            reads.append(read_primary(swim.primary))
            done += 1
            if done % PROGRESS_EVERY == 0:
                write(f"  files done so far: {done} of {to_read}")
    total = Counts()
    by_kind = {kind: Counts() for kind in KINDS}
    by_year: dict[int, Counts] = {}
    by_source: dict[str, Counts] = {}
    for swim, read in zip(found.swims, reads, strict=True):
        for group in (total, by_kind[swim.kind], by_year.setdefault(swim.year, Counts()),
                      by_source.setdefault(swim.source, Counts())):
            group.add(swim, read)
    write(f"files read: {total.read}; not read: {total.not_read_text()}")
    write("")
    for line in all_time_lines(found, found.swims, reads):
        write(line)
    write("")
    write("BY KIND")
    for kind in KINDS:
        _group(write, kind, by_kind[kind])
    write("")
    write("BY YEAR (of the workout's local day)")
    for year in sorted(by_year):
        _group(write, str(year), by_year[year])
    write("")
    write("BY SOURCE AND FORMAT (of the workout's primary file)")
    for label in sorted(by_source, key=lambda label: (label == NO_FILE, label)):
        _group(write, label, by_source[label])


def all_time_lines(found: Found, swims: Sequence[Swim], reads: Sequence[Read | None]) -> list[str]:
    """The stored records against the best times from the lengths of all the pool swims read (the module
    text): fixed words and one count."""
    best: dict[str, list[float | None]] = {clock: [None] * len(EFFORTS) for clock in (SWIM_TIME, RACE_CLOCK)}
    unread = 0
    for swim, read in zip(swims, reads, strict=True):
        if swim.kind != KIND_POOL or read is None:
            continue
        if read.code is not None:
            unread += 1
            continue
        if read.facts is None:
            continue
        for clock, times in ((SWIM_TIME, read.facts.swim_time), (RACE_CLOCK, read.facts.race_clock)):
            for i, found_s in enumerate(times):
                held = best[clock][i]
                if found_s is not None and (held is None or found_s < held):
                    best[clock][i] = found_s
    lines = ["ALL-TIME BEST (the stored swim records, as the records page shows them)",
             f"  the stored records are up to date: {YES if found.records_up_to_date else NO}"]
    lines += [f"  {words}: held by: {holder}" for (words, _, _), holder in zip(EFFORTS, found.holders,
                                                                              strict=True)]
    lines += [f"  {words}: the best time from the pool swims' lengths beats it: swim time (rests out) "
              f"{beats(best[SWIM_TIME][i], found.records[i])}; race clock (rests in) "
              f"{beats(best[RACE_CLOCK][i], found.records[i])}" for i, (words, _, _) in enumerate(EFFORTS)]
    lines.append(f"  pool swims whose files were not read (left out of the times from the lengths): {unread}")
    return lines


def _group(write: Callable[[str], None], name: str, counts: Counts) -> None:
    write(name)
    for line in counts.lines():
        write(line)
