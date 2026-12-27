"""The swim check (``trailden-web swim_check``): what the stored files of the athlete's swims hold, in counts.

**Why.** His swim records looked wrong, and we can't see his files. Run on the NAS (12 Dec), this check showed
why: almost every pool swim keeps its distance only in its ``length`` messages (their ``record`` messages
carry none), and the reader took the distance from the records alone, so those swims had no distance and no
best efforts. **Since engine 0.1.2 a pool swim with lengths is worked out from them** (the engine's
``trailden_engine.pool``): its distance, its speed second by second, and its best efforts by distance on two
clocks, swim time (the effort's value) and the race clock (stored next to it). The check stays, to look at
the files again after an update: once the update's recompute has run, the times from the lengths read "same"
against the stored ones, and no pool swim is left without a stored effort.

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
``lap_swimming``). ``with GPS``: a swim from another file whose positions are there (it sets no record by
distance: ``records.history``). ``other``: a swim without a file (a row of a source's list), or a file that is
neither (no lap swimming, no positions: an old watch's "generic" swim, say). Note: the efforts treat every
swim without positions as a pool swim (``Activity.indoor``, ``records.efforts``), so such a file is one in the
records; it is apart here so the check can tell it from a real lap swim.

**What is counted**, for each kind, each year (of the workout's local day, ``days.day_of``) and each source
and format of the primary (``merge_store.sources_of``: every export that holds the file, joined by ``+``):
the workouts; the files read and not read (by code); the FIT files whose ``record`` messages carry a distance
(one number at least) and those that carry none; the FIT files with ``length`` messages, and their lengths in
total, active and idle (a rest at the wall); of the active lengths, how many carry a start time, an elapsed
time and a timer time, and how many files' lengths can be laid on the clock; the FIT files whose session
names a pool length, by size (25 m, 50 m, 25 yd, other); the workouts with a stored best effort for 100, 400
and 1500 m, and with a stored race clock next to it (read from ``BestEffort``, never worked out); and, for
the pool swims read, their times from the ``length`` messages against their stored ones.

**Times from the lengths** (``fit_facts``). They are worked out here, by this module's own code, not by the
engine's: the check must not hold the engine against itself. A distance takes whole active lengths in a row
(``lengths_needed``: the pool length as FIT keeps it, to 0.01 m, so 3 lengths of a 33 1/3 m pool make 100 m; 5
lengths of 25 yd, 114.3 m, make 100 m, so a yard pool's times read slow). A swim **makes** a distance when it
has that many active lengths and names a pool length, whatever time fields they carry. Its time on **swim
time** is the fastest such run's own timer times added up (the rests out); on the **race clock**, from its
first length's start to its last length's end (the rests between them in). **A length runs from its
``start_time`` for its ``total_elapsed_time``**; its ``timestamp`` is not its end (a watch writes the message
seconds late, after the next length has started: seen in a public Garmin file). The first version of this
check took the ``timestamp`` for the end, which is likely why it found no race clock on the NAS. The lengths
are laid end to end: one that starts within ``LAY_SLACK_S`` of the end of the one before starts there (the
start is in whole seconds, the times in milliseconds). A clock gives no time when an active length lacks its
fields, when the lengths are out of order on it, or when the run takes no time.

**The engine's rules for odd lengths, kept here too** (in this module's own code), so that "same" stays true
for them: a file's lengths are used only when it has one session and names a pool length from 10 to 150 m
(else it makes no distance here either); an active length with a timer time of 0 counts as one without (no
time by distance for that file, on either clock); a run that holds an active length faster than the swim top
speed (the engine's one number, 2.5 m/s) gives no time on either clock; a run whose race clock comes out
below its own swim time, by more than a millisecond a length (rounding: FIT keeps each time to a millisecond),
has no race clock; inside that margin its race clock is its swim time.

**The shapes those rules depend on are counted** (the review of 14 Dec: nobody can see his files), per group,
of the FIT files with ``length`` messages: those whose lengths are **not used** (more than one session; a
swim that is not indoor by the engine's rule, ``sports.is_indoor``, from the stored row; a pool length
outside the range); the active lengths with a **timer time of 0**; those **faster than a swimmer**; those
whose **timer time is above their elapsed time** (from half a millisecond: one tick above is rounding, and
is counted so that it shows); and those **cut short by the recording**: fewer of their
seconds are in the records, with the timer running, than the length took (more than ``CUT_SHORT_S`` fewer;
the length's own time as the engine takes it). The last one needs the seconds of the records, which the
engine lays out (``pipeline.read_loaded`` on the messages already decoded: its 1 Hz grid and timer); the
lengths are laid on it by this module's own code. A file the engine does not lay out is counted ("can't
say").

**The comparisons**, counts and fixed words only: per group, the pool swims that make a distance, get a time
for it from their lengths and have no stored effort for it (a swim whose lengths give no time rightly has
none); and of the pool swims with a stored time and a time from the lengths, how many have
that time faster, the same (``against``: at most ``SAME_WITHIN_S`` apart) or slower: **swim time against the
stored effort** (its value is swim time since engine 0.1.2; a row of an engine before that holds the old
rule's time, the rests in), **the race clock against the stored race clock** (only rows of engine 0.1.2 on
have one). Over all the swims: which kind holds each **stored record** (the all-time entry the records page
shows: rank 1, period ``all``, not retired; ``none`` without one), whether the records are up to date, and
whether the best time from the lengths of all the pool swims read beats it (``beats``: as the records compare
times, fewer whole seconds, rounded half up; equalling is not beating): swim time against the stored record,
the race clock against the best stored race clock of the pool swims (the records rank on swim time, so there
is no record on the race clock); with the pool swims whose files were not read (left out of those times). **A
swim he left out of the records** ("Leave out", swim records fix part 2: ``ActivityEdit.records_choice``) is
in no record, so it is left out of those best times too, and of the best stored race clock, and counted. So is
one he marked "Not training".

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
from trailden_engine.load.grade import top_speed_for
from trailden_engine.loading import MAX_INPUT_BYTES, load_bytes
from trailden_engine.model import SourceFormat
from trailden_engine.pipeline import read_loaded
from trailden_engine.readers.common import number
from trailden_engine.readers.fit import POOL_LENGTH_MAX_M, POOL_LENGTH_MIN_M, decode_fit
from trailden_engine.records import PERIOD_ALL, ActivityEfforts, distance_code
from trailden_engine.records.history import STEP_TIME_S
from trailden_engine.sports import is_indoor
from trailden_engine.version import ENGINE_VERSION
from trailden_web.training import days, files, merge_store, records_read
from trailden_web.training.codes import FORMATS, RECORDS_LEFT_OUT, ConnectionKind, StoreError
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
# A length may start this long before or after the end of the one before and still follow it directly: the
# start is in whole seconds, the times in milliseconds (the engine's rule, kept here in the check's own code).
LAY_SLACK_S = 2.0
# A run's race clock may be this far below its swim time for each of its lengths, and once more, and still
# count (the engine's margin: the two are the same number worked out two ways when the run has no rest, and
# FIT keeps each length's times to a millisecond, so a timer time may be a tick above the elapsed time).
CLOCK_TOLERANCE_S = 1e-3
# A length is cut short by the recording when the records hold more than this many seconds fewer of it than
# it took (a first record written a second late is not that).
CUT_SHORT_S = 1.0
SWIM_TOP_MPS = top_speed_for(SWIM)  # the engine's one number: a length faster than this is no swimmer's
YES, NO = "yes", "no"
NO_RECORD = "no stored best"
NO_LENGTHS_TIME = "no time from lengths"
NO_HOLDER = "none"
# The pool sizes told apart, by the session's pool length (metres: 25 yd is 22.86 m), and how near counts.
POOLS: tuple[tuple[str, float], ...] = (("25 m", 25.0), ("50 m", 50.0), ("25 yd", 22.86))
POOL_OTHER = "other"
POOL_TOLERANCE_M = 0.05
ACTIVE, IDLE = "active", "idle"  # a length message's ``length_type`` (the FIT profile's words)
# The odd shapes of an active length that are counted (the module text).
TIMER_ZERO, TOO_FAST, TIMER_ABOVE, CUT_SHORT = "timer_zero", "too_fast", "timer_above", "cut_short"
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
    with_start: int  # of the active lengths, those that carry a ``start_time``
    with_elapsed: int  # ... a ``total_elapsed_time``
    with_timer: int  # ... a ``total_timer_time``
    laid: bool  # its active lengths can be laid on the clock (False also when it has none)
    pool: str | None  # the session's pool length: a ``POOLS`` name or ``POOL_OTHER``; None: it names none
    sessions: int  # its ``session`` messages
    pool_outside: bool  # it names a pool length, and none from 10 to 150 m (the engine takes none)
    timer_zero: int  # of the active lengths, those with a timer time of 0
    too_fast: int  # ... faster than a swimmer (the pool length over the timer time above ``SWIM_TOP_MPS``)
    timer_above: int  # ... whose timer time is above their elapsed time (by half a millisecond or more)
    cut_short: int | None  # ... cut short by the recording (the module text); None: can't say
    makes: tuple[bool, ...]  # per ``EFFORTS``: enough active lengths in a row (and a pool length)
    # Per ``EFFORTS``: the time from the lengths, rests out (None: none), and the same with the rests in. Out
    # of the repr (review 2, K2): the times are never printed.
    swim_time: tuple[float | None, ...] = field(repr=False)
    race_clock: tuple[float | None, ...] = field(repr=False)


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


# The records' seconds: the first one (epoch), and whether the timer ran in each.
Grid = tuple[int, Sequence[bool]]


def used_pool_m(sessions: Sequence[Mapping[str, Any]]) -> float | None:
    """The pool length the engine takes: the first session's that is from 10 to 150 m, in a file with one
    session. None: its lengths are not used."""
    if len(sessions) != 1:
        return None
    value = number(sessions[0].get("pool_length"))
    return value if value is not None and POOL_LENGTH_MIN_M <= value <= POOL_LENGTH_MAX_M else None


def fit_facts(messages: Mapping[str, Sequence[Mapping[str, Any]]], grid: Grid | None = None) -> FitFacts:
    """What the check counts of one decoded FIT file (``readers.fit.decode_fit``), and its times from the
    lengths (the module text). ``grid``: the records' seconds as the engine lays them out (None: not known).
    Never raises on odd values: a value not of the expected type is no value."""
    records = messages.get("record_mesgs") or ()
    record_distance = any(number(record.get("distance")) is not None for record in records)
    lengths = list(messages.get("length_mesgs") or ())
    active = [length for length in lengths if length.get("length_type") == ACTIVE]
    idle = sum(1 for length in lengths if length.get("length_type") == IDLE)
    sessions = list(messages.get("session_mesgs") or ())
    named = pool_length_m(sessions)
    metres = used_pool_m(sessions)
    needed = [lengths_needed(distance, metres) if metres is not None else 0 for _, _, distance in EFFORTS]
    makes = tuple(0 < count <= len(active) for count in needed)
    timers = [_seconds(length.get("total_timer_time")) for length in active]
    elapsed = [_seconds(length.get("total_elapsed_time")) for length in active]
    # A length no swimmer swims: a run that holds one gives no time.
    fast = [metres is not None and timer is not None and timer > 0 and metres > SWIM_TOP_MPS * timer
            for timer in timers]
    race_runs, swim_runs = _race_runs(lengths), _swim_runs(active)
    # Without swim times there is no time by distance at all: a faster run could hide behind the missing one.
    race_runs_timed = None if swim_runs is None else race_runs
    swim_time = tuple(_fastest(swim_runs, count, fast) if made else None
                      for count, made in zip(needed, makes, strict=True))
    race_clock = tuple(_fastest(race_runs_timed, count, fast, swim_runs) if made else None
                       for count, made in zip(needed, makes, strict=True))
    return FitFacts(
        record_distance=record_distance, with_lengths=bool(lengths), active=len(active), idle=idle,
        with_start=sum(1 for length in active if isinstance(length.get("start_time"), datetime)),
        with_elapsed=sum(1 for seconds in elapsed if seconds is not None),
        with_timer=sum(1 for seconds in timers if seconds is not None),
        laid=bool(active) and race_runs is not None,
        pool=None if named is None else pool_size(named), makes=makes, swim_time=swim_time,
        race_clock=race_clock, sessions=len(sessions),
        pool_outside=named is not None and not any(
            POOL_LENGTH_MIN_M <= value <= POOL_LENGTH_MAX_M
            for value in (number(session.get("pool_length")) for session in sessions) if value is not None),
        timer_zero=sum(1 for seconds in timers if seconds == 0),
        too_fast=sum(fast),
        timer_above=sum(1 for timer, whole in zip(timers, elapsed, strict=True)
                        if timer is not None and whole is not None and timer > whole + CLOCK_TOLERANCE_S / 2),
        cut_short=_cut_short(race_runs, timers, grid) if active else 0)


def _seconds(value: object) -> float | None:
    """A duration of 0 or more seconds, else None."""
    seconds = number(value)
    return seconds if seconds is not None and seconds >= 0 else None


def _race_runs(lengths: Sequence[Mapping[str, Any]]) -> list[tuple[float, float]] | None:
    """Each active length's start and end on the race clock (seconds), the lengths (rests too) laid end to
    end as the module text says; None: an active length lacks its start or its elapsed time, or the lengths
    are out of order."""
    runs: list[tuple[float, float]] = []
    before: float | None = None
    for length in lengths:
        kind = length.get("length_type")
        if kind not in (ACTIVE, IDLE):
            continue
        start, elapsed = length.get("start_time"), _seconds(length.get("total_elapsed_time"))
        if not isinstance(start, datetime) or elapsed is None:
            if kind == ACTIVE:
                return None
            continue  # a rest without its times: the next length starts on its own start
        begins = start.timestamp()
        if before is not None:
            if begins < before - LAY_SLACK_S:
                return None
            if begins <= before + LAY_SLACK_S:
                begins = before
        before = begins + elapsed
        if kind == ACTIVE:
            runs.append((begins, before))
    return runs


def _swim_runs(active: Sequence[Mapping[str, Any]]) -> list[tuple[float, float]] | None:
    """Each active length's start and end on swim time: its timer time, the lengths one after the other
    with no rest between them. None: a length lacks its timer time, or has one of 0 (that says as little)."""
    runs: list[tuple[float, float]] = []
    at = 0.0
    for length in active:
        seconds = _seconds(length.get("total_timer_time"))
        if seconds is None or seconds == 0:
            return None
        runs.append((at, at + seconds))
        at += seconds
    return runs


def _fastest(runs: Sequence[tuple[float, float]] | None, count: int, skip: Sequence[bool] = (),
             floor: Sequence[tuple[float, float]] | None = None) -> float | None:
    """The shortest time ``count`` lengths in a row take, from the first one's start to the last one's end.
    A run that holds a length marked in ``skip`` (faster than a swimmer) is left out; so is, with ``floor``
    (the same lengths on swim time), a run that comes out below its own swim time. None: no clock, or no run
    left that takes any time."""
    if runs is None or count < 1:
        return None
    taken: list[float] = []
    for first in range(len(runs) - count + 1):
        last = first + count - 1
        if any(skip[first:last + 1]):
            continue
        seconds = runs[last][1] - runs[first][0]
        if seconds <= 0:
            continue
        if floor is not None:
            own = floor[last][1] - floor[first][0]  # the run's swim time
            if seconds < own - CLOCK_TOLERANCE_S * (count + 1):
                continue
            seconds = max(seconds, own)  # inside the margin the two are one time (the engine's rule)
        taken.append(seconds)
    return min(taken) if taken else None


def _cut_short(runs: Sequence[tuple[float, float]] | None, timers: Sequence[float | None],
               grid: Grid | None) -> int | None:
    """How many active lengths the recording cuts short (the module text). ``runs``: each active length's
    start and end on the clock; ``timers``: their timer times. None: the lengths are not laid on the clock,
    or the records' seconds are not known."""
    if runs is None or grid is None:
        return None
    start, running = grid
    seconds = len(running)
    found = 0
    for (begins, ends), timer in zip(runs, timers, strict=True):
        whole = ends - begins
        own = timer if timer is not None and 0 < timer <= whole else whole
        low, high = begins - start, ends - start
        held = 0.0
        for second in range(max(math.floor(low), 0), min(math.ceil(high), seconds)):
            if running[second]:
                held += max(0.0, min(high, second + 1.0) - max(low, float(second)))
        found += held < own - CUT_SHORT_S
    return found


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
    indoor: bool  # by the engine's rule (lap swimming, or no positions): only then are lengths used
    year: int  # of the workout's local day
    source: str  # the primary's sources and format (``source_label``), or ``NO_FILE``
    has_file: bool
    primary: Primary | None  # None: no file, or (``has_file``) no primary found
    stored: tuple[float | None, ...]  # per ``EFFORTS``: its stored best effort, in seconds; None: none
    stored_race: tuple[float | None, ...]  # per ``EFFORTS``: the race clock stored next to it; None: none
    left_out: bool = False  # he left it out of the records, or it is no training: in none of the best times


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
    left_out = set(ActivityEdit.objects.of(athlete_id)
                   .filter(Q(records_choice=RECORDS_LEFT_OUT) | Q(not_training=True))
                   .values_list("activity_id", flat=True))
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
    races: dict[int, tuple[float | None, ...]] = {}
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
            races[activity_id] = tuple(_race(found, name) for _, name, _ in EFFORTS)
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
        swims.append(Swim(kind=kind_of(activity), indoor=is_indoor(activity.sub_sport, activity.has_gps),
                          year=days.day_of(activity, home).year, source=source,
                          has_file=activity.has_file, primary=primary[1] if primary is not None else None,
                          stored=efforts.get(activity.pk, (None,) * len(EFFORTS)),
                          stored_race=races.get(activity.pk, (None,) * len(EFFORTS)),
                          left_out=activity.pk in left_out))
    kinds = {activity.pk: kind_of(activity) for activity in chosen}
    holders, values = zip(*(_record(athlete_id, name, kinds) for _, name, _ in EFFORTS), strict=True)
    return Found(tuple(swims), by_edit, edited_away, unreadable, tuple(holders), tuple(values),
                 records_read.freshness(athlete_id).up_to_date)


def _value(found: ActivityEfforts, name: str) -> float | None:
    effort = found.effort(distance_code(name))
    return None if effort is None else effort.value


def _race(found: ActivityEfforts, name: str) -> float | None:
    effort = found.effort(distance_code(name))
    return None if effort is None else effort.race_s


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
        messages = decode_fit(loaded.data)
        return Read(facts=fit_facts(messages, _grid(loaded, messages)))
    except EngineError as exc:
        return Read(exc.code.value)
    except files.StorageError as exc:
        return Read(exc.code)
    except Exception as exc:  # noqa: BLE001 (one odd file must not end the check; its text could quote a value)
        LOGGER.warning("swim_check: a file was not read: %s (cause %s)", INTERNAL, type(exc).__name__)
        return Read(INTERNAL)


def _grid(loaded: Any, messages: dict[str, list[dict[str, Any]]]) -> Grid | None:
    """The records' seconds as the engine lays them out (its 1 Hz grid and timer), from the messages already
    decoded. None when the engine does not lay this file out: the file still counts as read."""
    try:
        streams = read_loaded(loaded, messages).streams
    except EngineError:
        return None
    return int(streams.start_epoch), [bool(value) for value in streams.active]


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
    with_start: int = 0
    with_elapsed: int = 0
    with_timer: int = 0
    laid: int = 0
    not_laid: int = 0
    several_sessions: int = 0  # of the files with length messages: more than one session
    not_indoor: int = 0  # ... of a swim that is not indoor
    pool_outside: int = 0  # ... with a pool length outside the range
    odd: Counter[str] = field(default_factory=Counter)  # active lengths of an odd shape, by ``ODD``
    odd_files: Counter[str] = field(default_factory=Counter)  # the files that hold one at least
    cut_unknown: int = 0  # files with length messages for which "cut short" can't be said
    pool_named: int = 0
    pools: Counter[str] = field(default_factory=Counter)
    efforts: Counter[str] = field(default_factory=Counter)
    races: Counter[str] = field(default_factory=Counter)  # workouts with a stored race clock, by distance
    not_read: Counter[str] = field(default_factory=Counter)
    missing: Counter[str] = field(default_factory=Counter)  # by distance name
    compared: Counter[tuple[str, str, str]] = field(default_factory=Counter)  # (name, clock, outcome)

    def add(self, swim: Swim, read: Read | None) -> None:
        self.workouts += 1
        self.efforts.update(name for (_, name, _), stored in zip(EFFORTS, swim.stored, strict=True)
                            if stored is not None)
        self.races.update(name for (_, name, _), stored in zip(EFFORTS, swim.stored_race, strict=True)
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
            self.with_start += facts.with_start
            self.with_elapsed += facts.with_elapsed
            self.with_timer += facts.with_timer
            if facts.laid:
                self.laid += 1
            else:
                self.not_laid += 1
            self.several_sessions += facts.sessions > 1
            self.not_indoor += not swim.indoor
            self.pool_outside += facts.pool_outside
            for name, count in ((TIMER_ZERO, facts.timer_zero), (TOO_FAST, facts.too_fast),
                                (TIMER_ABOVE, facts.timer_above), (CUT_SHORT, facts.cut_short)):
                if count is None:
                    self.cut_unknown += 1
                elif count:
                    self.odd[name] += count
                    self.odd_files[name] += 1
        if facts.pool is not None:
            self.pool_named += 1
            self.pools[facts.pool] += 1
        if swim.kind == KIND_POOL:
            self._compare(swim, facts)

    def _compare(self, swim: Swim, facts: FitFacts) -> None:
        """A pool swim's times from its lengths against its stored efforts (the module text): counts only."""
        for i, (_, name, _) in enumerate(EFFORTS):
            if swim.stored[i] is None:
                # A swim whose lengths give no time (a timer time of 0, a length too fast in every run)
                # rightly has no stored effort (review 2, K3).
                self.missing[name] += int(facts.makes[i] and facts.swim_time[i] is not None)
                continue
            # Swim time against the stored effort, the race clock against the stored race clock.
            for clock, found, stored in ((SWIM_TIME, facts.swim_time[i], swim.stored[i]),
                                         (RACE_CLOCK, facts.race_clock[i], swim.stored_race[i])):
                if found is not None and stored is not None:
                    self.compared[(name, clock, against(found, stored))] += 1

    def not_read_text(self) -> str:
        """How many were not read, and why: ``2 (raw_file_changed 1, raw_file_missing 1)``."""
        codes = ", ".join(f"{code} {count}" for code, count in sorted(self.not_read.items()))
        return f"{sum(self.not_read.values())}" + (f" ({codes})" if codes else "")

    def lines(self) -> list[str]:
        pools = ", ".join(f"{name} {self.pools[name]}" for name in (*(name for name, _ in POOLS), POOL_OTHER))
        efforts = ", ".join(f"{words} {self.efforts[name]}" for words, name, _ in EFFORTS)
        races = ", ".join(f"{words} {self.races[name]}" for words, name, _ in EFFORTS)
        missing = ", ".join(f"{words} {self.missing[name]}" for words, name, _ in EFFORTS)
        return [
            f"  workouts: {self.workouts}",
            f"  files read: {self.read} (FIT {self.fit}); not read: {self.not_read_text()}",
            f"  FIT files whose records carry a distance: {self.record_distance}; carry none: "
            f"{self.no_record_distance}",
            f"  FIT files with length messages: {self.with_lengths}; their lengths: active {self.active}, "
            f"idle (rest) {self.idle}",
            f"  of the active lengths, with a start time: {self.with_start}; with an elapsed time: "
            f"{self.with_elapsed}; with a timer time: {self.with_timer}",
            f"  FIT files whose lengths can be laid on the clock (start and elapsed time, in order): "
            f"{self.laid}; can't: {self.not_laid}",
            f"  FIT files with length messages whose lengths are not used (a file can be in more than one): "
            f"more than one session {self.several_sessions}; not an indoor swim {self.not_indoor}; a pool "
            f"length outside {POOL_LENGTH_MIN_M:g} to {POOL_LENGTH_MAX_M:g} m {self.pool_outside}",
            f"  active lengths with a timer time of 0: {self._odd(TIMER_ZERO)} (no time by distance from "
            "such a file)",
            # (No number here: nothing this check prints holds a decimal.)
            f"  active lengths faster than a swimmer (over the engine's swim top speed): "
            f"{self._odd(TOO_FAST)} (a run of lengths with one gives no time)",
            f"  active lengths with a timer time above their elapsed time: {self._odd(TIMER_ABOVE)} (up to a "
            "millisecond each is rounding; a run that is above by more has no race clock)",
            f"  active lengths cut short by the recording (the records hold fewer seconds of them than they "
            f"took): {self._odd(CUT_SHORT)}; files it can't be said for: {self.cut_unknown}",
            f"  FIT files whose session names a pool length: {self.pool_named} ({pools})",
            f"  workouts with a stored best effort: {efforts}",
            f"  of them, with a stored race clock next to it: {races}",
            f"  pool swims whose active lengths make it, with no stored effort: {missing}",
            "  pool swims with a stored time and a time from the lengths; that time faster / same (within "
            "1 s) / slower (swim time against the stored effort, race clock against the stored race clock):",
            *(f"    {words}: swim time (rests out) {self._outcomes(name, SWIM_TIME)}; race clock (rests in) "
              f"{self._outcomes(name, RACE_CLOCK)}" for words, name, _ in EFFORTS),
        ]

    def _odd(self, name: str) -> str:
        """``3, in 2 files``: the active lengths of an odd shape, and the files that hold one."""
        return f"{self.odd[name]}, in {self.odd_files[name]} files"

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
    stored_race: list[float | None] = [None] * len(EFFORTS)  # the best stored race clock of the pool swims
    unread = 0
    for swim, read in zip(swims, reads, strict=True):
        if swim.kind != KIND_POOL or swim.left_out:
            continue
        for i, race in enumerate(swim.stored_race):
            held = stored_race[i]
            if race is not None and (held is None or race < held):
                stored_race[i] = race
        if read is None:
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
    lines.append("  the best time from the pool swims' lengths: swim time against the stored record, race "
                 "clock against the best stored race clock of the pool swims")
    lines += [f"  {words}: the best time from the pool swims' lengths beats it: swim time (rests out) "
              f"{beats(best[SWIM_TIME][i], found.records[i])}; race clock (rests in) "
              f"{beats(best[RACE_CLOCK][i], stored_race[i])}" for i, (words, _, _) in enumerate(EFFORTS)]
    lines.append(f"  pool swims whose files were not read (left out of the times from the lengths): {unread}")
    lines.append("  swims he left out of the records (left out of these times and of the best stored race "
                 f"clock): {sum(1 for swim in swims if swim.left_out)}")
    return lines


def _group(write: Callable[[str], None], name: str, counts: Counts) -> None:
    write(name)
    for line in counts.lines():
        write(line)
