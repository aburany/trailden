"""The Garmin archive importer (importer part 3): a **dry run** that writes nothing, with a compare against
Strava's export, and the real mode (built, tested, and held back until the merge exists: Ákos, 8 Dec).

It reads a folder the engine unpacked the export into (``ops/import.sh``: ``trailden-engine unpack`` in the
inventory's sandbox, then this as the app user). Nothing in the folder is trusted, and nothing in it is opened
by a name the data gives: the uploaded-files folders are walked (no links), and Garmin's list is read by key.

**The files** (``DI_CONNECT/DI-Connect-*Uploaded-Files/…zip/<email>_<n>.fit``, about 13,000 in Ákos' export):
each FIT file's ``file_id`` is read cheaply first (``trailden_engine.readers.fit_peek``: the first 4 KiB, no
CRC, no full decode), and counted by its type; a file the quick look can't tell is decoded in full for its
type. Only ``activity`` files are read in full, once: decoded, their own summary (``session_facts``: start,
totals, sport, the offset the watch recorded) taken from the messages, then read by the engine from the same
messages. The same content twice (the same sha256) is one workout (``Content``).

**Garmin's list** (``summarizedActivities``, ``garmin_list``) is linked to the files two ways, each counted:

- **by name**: the number in a file's name (``<email>_<n>.fit``) is an entry's ``activityId``;
- **by time**: the file's start (its session's start, else ``time_created``) is within ``START_TOLERANCE_S``
  (5 s) of the entry's ``startTimeGmt``, read as milliseconds or as seconds since 1970 (whichever is a
  plausible date; the count says which matched).

A link is made only when exactly one content and one entry point at each other: by both ways (they must
agree), or by one way while the other says nothing against it. Two candidates, or the two ways pointing at
different entries, is **no link** (``ambiguous`` / ``conflict``): a link is never a guess between two.

**A second pass** (importer part 4a; Ákos' export had 3 files with no entry within 5 s but one within a
minute) then links what the first left: a content the first pass found **no entry** for (never an ambiguous
or a conflicting one) and an entry it left without a file (never an unclear one, nor one whose id is not
valid or repeated), when their starts are at most ``NEAR_LINK_S`` (60 s) apart and each is the other's
**only** candidate within 60 s among what is left. It never changes a link of the first pass. Such a link
(``time_within_1_min``) is a link in everything after it: the entry's id and name go with the file, the
entry is no longer ``near_an_unlinked_file``, a ``no_samples`` file's entry comes in as its simple workout;
its start is left out of the unit checks of the starts (``not_checked_linked_by_the_second_pass``: it is more
than 5 s off by how it was linked, so as ``disagree`` it would hold the verdict back). Another entry
inside that file's time was ``near_an_unlinked_file`` while the file had no link; once the file is linked it
is not, so it comes in as a simple workout of its own (the merge counts it as an overlap inside Garmin's
export, for part 4b's review list).

**Units** (Garmin's are recalled, not known: times in milliseconds since 1970, ``startTimeLocal`` the local
clock written as if it were UTC, durations in milliseconds, distances in centimetres): per linked pair, each
value is checked against the file in every unit it could be in, with fixed tolerances (``UNIT_RULES``), and
counted by the unit that agrees. The importer reads the list in the unit **the counts back** (``verdict``: at
least ``MIN_PAIRS`` pairs that decide, and ``UNIT_SHARE`` of them agreeing in one unit); a value whose unit
the counts don't back is never read: the dry run counts it as ``unit_not_confirmed`` and the real mode
refuses (``units_not_confirmed``).

**What comes in** (Ákos' decisions): only workouts. Each activity file (stored once per content, through
``store.store_file``, with the Garmin activity id as its source id when it is linked, and **no source id
when it is not**: a file's name number is never taken as an id on its own), and per linked entry Garmin's
**name** as the source's (``SourceRecord``, never ``ActivityEdit.name``; Strava's name wins when the workout
is in both: the merge decides that, part 4, and a page already prefers Strava's on a shared file). A file
the engine refuses for another reason is stored as failed (a later engine may read it), as for Strava. **A
``no_samples`` activity file is not stored** (nothing in it the engine reads, and a stored failed file could
later be read by a recompute and make a second workout next to the simple one): its workout comes from its
linked entry, as a **simple workout** (``training.entered``) with Garmin's numbers for start, time and
distance and no rating (its load is the time alone); a ``no_samples`` file without a linked entry is
counted and not imported. An entry with no file at all comes in as a simple workout too. Garmin's own
numbers (training load, calories, heart rate) are not kept: the summary numbers are the engine's; the list's
are only used for the dry run's cross-checks and, for a workout without samples, as its numbers.

**The merge** (part 4a, ``training.merge``): as Strava's importer, this one notes that Garmin's export holds
each content (``FileOrigin``; also for a file that links to no entry and so has no ``SourceRecord``), saves
the settle job of each file stored already with its origin once its records are written (``add_origins``),
and joins an entry without a file to the simple workout Strava's row made of the same session, with **Garmin's
list values shown** in either order (``merge_entered.keep_entered``). ``merge_members``: the export's records
as the rule's facts, without the database.

Only counts and fixed words leave this module: no name, date, id, type word, file name, path or value, in
the report, an error or a log line.
"""

from __future__ import annotations

import logging
import os
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from trailden_engine.days import offset_min_from_seconds
from trailden_engine.errors import EngineError
from trailden_engine.load.codes import FAMILIES
from trailden_engine.loading import MAX_INPUT_BYTES, load_bytes
from trailden_engine.pipeline import read_loaded
from trailden_engine.readers.fit import SessionFacts, decode_fit, fit_file_type, session_facts
from trailden_engine.readers.fit_peek import PEEK_BYTES, FileIdPeek, peek_file_id, type_label_of
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import batches, locks, merge, merge_entered, merge_store, store
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.importers import garmin_list, garmin_types, strava, strava_csv
from trailden_web.training.importers.compare import WorkoutSpan, fuzzy_match, overlap_s, span_of
from trailden_web.training.importers.garmin_list import GarminList, KeyCode, ListEntry
from trailden_web.training.importers.layout import DI_CONNECT, ExportKind, is_uploaded_folder, kind_of
from trailden_web.training.importers.strava import ImportRefused, Report
from trailden_web.training.models import RawFile, SourceConnection, SourceRecord
from trailden_web.training.names import NameCheck, checked_source_name

LOGGER = logging.getLogger("trailden_web.training")

MAX_FILES = 500_000  # files under the uploaded-files folders (Ákos': about 13,300)
FIT_MAX_BYTES = 32 * 1024 * 1024  # a FIT decoded in full only to learn its type (the inventory's cap)
FIT_MAX_MESSAGES = 500_000
_CHUNK = 1000

# The link by time, and the unit checks (our choices; the counts show whether they hold).
START_TOLERANCE_S = 5.0
TIME_TOLERANCE_S = 2.0  # durations: within 2 s or 1 %, whichever is more
TIME_SHARE = 0.01
DISTANCE_TOLERANCE_M = 5.0  # distances: within 5 m or 1 %, whichever is more
DISTANCE_SHARE = 0.01
MOVING_LOWEST_SHARE = 0.5  # a moving time is at least half the timer time, and at most the timer time
MIN_PAIRS = 5
UNIT_SHARE = 0.9
PLAUSIBLE_FROM = 946_684_800.0  # 2000-01-01: a start before it is no start
PLAUSIBLE_TO = 4_102_444_800.0  # 2100-01-01

# Units and their factors: a list value divided by the factor is in seconds (times) or metres (distance).
TIME_UNITS = {"ms": 1000.0, "s": 1.0}
DISTANCE_UNITS = {"cm": 100.0, "m": 1.0, "km": 0.001}
# The values checked against the file: (key, kind). "start": a moment; "duration": a time; "moving": a time
# between half the timer time and the timer time; "distance": a distance.
UNIT_RULES: tuple[tuple[str, str], ...] = (
    ("startTimeGmt", "start"), ("beginTimestamp", "start"), ("duration", "duration"),
    ("elapsedDuration", "duration"), ("movingDuration", "moving"), ("distance", "distance"))
_FILE_VALUE = {"duration": "timer", "elapsedDuration": "elapsed", "movingDuration": "timer",
               "distance": "distance"}

# An entry within this of an unlinked file's time is that file's, likely: never a simple workout too.
NEAR_WINDOW_S = 120.0
NEAR_UNLINKED = "near_an_unlinked_file"

# How a file and an entry are linked, or why a content has no link.
LINK_BOTH = "name_and_time"
LINK_NAME = "name_only"
LINK_TIME = "time_only"
LINK_NEAR = "time_within_1_min"  # the second pass (the module's text)
AMBIGUOUS = "ambiguous"  # several candidates
CONFLICT = "conflict"  # the name and the time point at different entries
NO_ENTRY = "no_entry"
FIRST_PASS = (LINK_BOTH, LINK_NAME, LINK_TIME)
LINKED = (*FIRST_PASS, LINK_NEAR)

# The second pass (the module's text): its window, and what it did with each content the first left.
NEAR_LINK_S = 60.0
SECOND_LINKED = "second pass: linked within 1 min (one to one)"
SECOND_TWO = "second pass: two candidates within 1 min (no link)"
SECOND_NONE = "second pass: still unlinked (no candidate within 1 min)"
SECOND_PASS = (SECOND_LINKED, SECOND_TWO, SECOND_NONE)
# A start value of a pair the second pass linked: left out of the unit check (it decides nothing).
START_LINKED_NEAR = "not_checked_linked_by_the_second_pass"

# Why an entry of the list would not come in as a simple workout (as part 2's codes, in this order).
NOT_IN_UNIT = "unit_not_confirmed"
NOT_IN_DATE = "date_not_read"
NOT_IN_TYPE = "type_not_mapped"
NOT_IN_TIME = "no_time"
NOT_IN = (NOT_IN_UNIT, NOT_IN_DATE, NOT_IN_TYPE, NOT_IN_TIME)
COLUMN_CODES = ("read", "missing", "null", "wrong_type", "not_plausible", "negative", "too_large",
                NOT_IN_UNIT)
_FIT_NAME = re.compile(r"(?:.*_)?([0-9]{1,20})[.]fit(?:[.]gz)?", re.IGNORECASE)


# ------------------------------------------------------------------ reading the files


def _counted(counter: Counter[str], order: Iterable[str]) -> tuple[tuple[str, int], ...]:
    """Every key of ``order`` (0 when absent), then any other key the counter has, sorted (as Strava's)."""
    fixed = list(order)
    return (*((key, counter.get(key, 0)) for key in fixed),
            *sorted((key, value) for key, value in counter.items() if key not in fixed))


@dataclass(frozen=True)
class FitFile:
    path: Path
    ending: str  # "fit" or "fit.gz"
    name_number: str | None  # the number in the file's name (plain digits), if it has one


@dataclass(frozen=True)
class ActivityFacts:
    """One activity file, read in full once."""

    sha256: str  # as ``store.store_file`` will have it; "" when the file couldn't be read at all
    read: str  # "ok", or the engine's code (the loader's, the decoder's or the reader's)
    session: SessionFacts | None  # None: the file couldn't be decoded
    span: WorkoutSpan | None  # the engine's reading (None unless ``read`` is "ok")
    peek_agrees: bool | None  # the quick look said what the full decoder says (None: not decoded)
    fit_id: tuple[int, float] | None  # (serial number, time created as epoch seconds)
    fmt: str = ""  # the format the store records (``store.identify``)
    samples: int | None = None  # how many samples the engine read (None: it didn't read)


@dataclass
class Content:
    """One activity content (one sha256): the files that hold it, and what it says."""

    files: list[FitFile]
    facts: ActivityFacts
    numbers: set[str] = field(default_factory=set)

    @property
    def start(self) -> tuple[float | None, str]:
        """Its start in epoch seconds, and where it comes from: "session", "time_created" or "none"."""
        session = self.facts.session
        if session is not None and session.start_time is not None:
            return session.start_time.timestamp(), "session"
        if self.facts.fit_id is not None:
            return self.facts.fit_id[1], "time_created"
        return None, "none"


@dataclass(frozen=True)
class SimpleFacts:
    """What an entry that comes in as a simple workout (no file, or a ``no_samples`` file) takes from the
    list, column by column, and the workout it makes (None: it would not come in, ``not_in`` says why)."""

    entry: int
    origin: str  # "no_file" or "no_samples"
    columns: dict[str, str]  # by key: one of COLUMN_CODES
    not_in: str | None
    workout: EnteredWorkout | None


@dataclass
class Analysis:
    kind: ExportKind
    uploaded_folders: int = 0
    files: int = 0  # FIT files under the uploaded-files folders
    other_files: Counter[str] = field(default_factory=Counter)  # by ending
    types: Counter[str] = field(default_factory=Counter)  # every FIT file by its file_id type
    peek_codes: Counter[str] = field(default_factory=Counter)
    full_decode: Counter[str] = field(default_factory=Counter)  # the files the quick look couldn't tell
    activity_files: int = 0
    contents: list[Content] = field(default_factory=list)
    listed: GarminList = field(default_factory=GarminList)
    linkable: list[bool] = field(default_factory=list)  # per entry: a valid id no other entry has
    links: list[tuple[int | None, str]] = field(default_factory=list)  # per content: (entry, how)
    entry_state: list[str] = field(default_factory=list)  # per entry: "linked", "unclear", "no_file", ...
    link_counts: Counter[str] = field(default_factory=Counter)
    units: dict[str, Counter[str]] = field(default_factory=dict)
    verdicts: dict[str, str | None] = field(default_factory=dict)
    families: Counter[str] = field(default_factory=Counter)
    start_gaps: Counter[str] = field(default_factory=Counter)  # name-linked pairs, by how far the starts are
    unlinked_gaps: Counter[str] = field(default_factory=Counter)  # contents with no entry at their time
    offsets: Counter[str] = field(default_factory=Counter)
    simple: list[SimpleFacts] = field(default_factory=list)

    def entry_of(self, index: int) -> ListEntry:
        return self.listed.entries[index]


def _ending(name: str) -> str:
    lower = name.lower()
    for ending in ("fit.gz", "fit", "txt"):
        if lower.endswith(f".{ending}"):
            return ending
    return "other"


def _walk(folder: Path, analysis: Analysis) -> list[FitFile]:
    """The FIT files under the uploaded-files folders (regular files, no links), sorted; the others counted
    by ending."""
    root = folder / DI_CONNECT
    found: list[FitFile] = []
    try:
        tops = sorted(entry.name for entry in os.scandir(root)
                      if entry.is_dir(follow_symlinks=False) and is_uploaded_folder(entry.name))
    except OSError as exc:
        raise ImportRefused("folder_unreadable") from exc
    analysis.uploaded_folders = len(tops)
    for top in tops:
        for directory, names, files in os.walk(root / top, followlinks=False):
            names.sort()
            for name in sorted(files):
                path = Path(directory) / name
                if path.is_symlink() or not path.is_file():
                    continue
                if len(found) + sum(analysis.other_files.values()) >= MAX_FILES:
                    raise ImportRefused("too_many_files")
                ending = _ending(name)
                if ending in ("fit", "fit.gz"):
                    match = _FIT_NAME.fullmatch(name)
                    found.append(FitFile(path, ending, str(int(match.group(1))) if match else None))
                else:
                    analysis.other_files[ending] += 1
    return found


def _read_head(path: Path) -> tuple[bytes, int]:
    with path.open("rb") as handle:
        return handle.read(PEEK_BYTES), os.fstat(handle.fileno()).st_size


def _read_all(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(MAX_INPUT_BYTES + 1)


def activity_facts(data: bytes, peek: FileIdPeek | None) -> ActivityFacts:
    """``peek``: what the quick look said (None: it couldn't tell, the full decoder found the type)."""
    peeked = ((peek.serial_number, peek.time_created.timestamp())
              if peek is not None and peek.serial_number and peek.time_created is not None else None)
    found = store.identify(data)  # the sha256 and the format store_file will use, also for refused bytes
    if found.refused:
        return ActivityFacts(found.sha256, found.refused, None, None, None, peeked, found.fmt)
    loaded = load_bytes(data)
    try:
        messages = decode_fit(loaded.data)
    except EngineError as error:
        return ActivityFacts(found.sha256, error.code.value, None, None, None, peeked, found.fmt)
    facts = session_facts(messages)
    agrees = None if peek is None else (facts.fit_type == "activity"
                                        and facts.serial_number == peek.serial_number
                                        and facts.time_created == peek.time_created)
    fit_id = ((facts.serial_number, facts.time_created.timestamp())
              if facts.serial_number and facts.time_created is not None else None)
    try:
        activity = read_loaded(loaded, messages)
    except EngineError as error:
        return ActivityFacts(found.sha256, error.code.value, facts, None, agrees, fit_id, found.fmt)
    return ActivityFacts(found.sha256, "ok", facts, span_of(activity), agrees, fit_id, found.fmt,
                         activity.summary.sample_count)


def _classify(file: FitFile, analysis: Analysis) -> ActivityFacts | None:
    """Count one FIT file by its type (the quick look, else a full decode) and read it in full when it is an
    activity. Returns the activity's facts, or None for any other file."""
    try:
        head, size = _read_head(file.path)
        if head[:2] == b"\x1f\x8b":  # a gzipped FIT: the quick look needs the content
            raw = _read_all(file.path)
            try:
                head = load_bytes(raw).data
            except EngineError as error:
                analysis.peek_codes[error.code.value] += 1
                analysis.types["(unreadable)"] += 1
                return None
    except OSError:
        analysis.peek_codes["file_unreadable"] += 1
        analysis.types["(unreadable)"] += 1
        return None
    peek = peek_file_id(head)
    analysis.peek_codes[peek.code.value] += 1
    if peek.code.value == "ok":
        analysis.types[peek.type_label] += 1
        if not peek.is_activity:
            return None
        try:
            data = _read_all(file.path)
        except OSError:
            return ActivityFacts("", "file_unreadable", None, None, None, None)
        return activity_facts(data, peek)
    # The quick look couldn't tell: the full decoder decides (a capped size, as the inventory).
    if size > FIT_MAX_BYTES:
        analysis.full_decode["too_large"] += 1
        analysis.types["(unreadable)"] += 1
        return None
    try:
        data = _read_all(file.path)
        loaded = load_bytes(data)
        kind = fit_file_type(decode_fit(loaded.data, FIT_MAX_MESSAGES))
    except OSError:
        analysis.full_decode["file_unreadable"] += 1
        analysis.types["(unreadable)"] += 1
        return None
    except EngineError as error:
        analysis.full_decode[error.code.value] += 1
        analysis.types["(unreadable)"] += 1
        return None
    analysis.full_decode["ok"] += 1
    analysis.types[type_label_of(kind)] += 1
    return activity_facts(data, None) if kind == "activity" else None


def _contents(files: list[tuple[FitFile, ActivityFacts]]) -> list[Content]:
    by_key: dict[str, Content] = {}
    for index, (file, facts) in enumerate(files):
        key = facts.sha256 or f"unread:{index}"
        content = by_key.get(key)
        if content is None:
            content = by_key[key] = Content([], facts)
        content.files.append(file)
        if file.name_number is not None:
            content.numbers.add(file.name_number)
    return list(by_key.values())


# ------------------------------------------------------------------ linking files and entries


def _plausible(seconds: float) -> bool:
    return PLAUSIBLE_FROM <= seconds <= PLAUSIBLE_TO


def _moments(value: float) -> list[tuple[str, float]]:
    """A list's time value as a moment in each unit that makes it a plausible date."""
    return [(unit, value / factor) for unit, factor in TIME_UNITS.items() if _plausible(value / factor)]


def _linkable(entries: list[ListEntry]) -> list[bool]:
    ids = Counter(entry.activity_id for entry in entries if entry.activity_id is not None)
    return [entry.activity_id is not None and ids[entry.activity_id] == 1 for entry in entries]


def _link(analysis: Analysis) -> None:
    entries = analysis.listed.entries
    by_id = {entry.activity_id: index for index, entry in enumerate(entries)
             if analysis.linkable[index] and entry.activity_id is not None}
    by_second: dict[int, list[tuple[int, str, float]]] = defaultdict(list)
    for index, entry in enumerate(entries):
        value = entry.numbers.get("startTimeGmt")
        if analysis.linkable[index] and value is not None:
            for unit, moment in _moments(value):
                by_second[int(moment)].append((index, unit, moment))
    names: list[set[int]] = []
    times: list[set[int]] = []
    time_units: list[dict[int, str]] = []
    for content in analysis.contents:
        names.append({by_id[number] for number in content.numbers if number in by_id})
        start, origin = content.start
        analysis.link_counts[f"start from: {origin}"] += 1
        found: dict[int, str] = {}
        if start is not None:
            reach = int(START_TOLERANCE_S) + 1
            for second in range(int(start) - reach, int(start) + reach + 1):
                for index, unit, moment in by_second.get(second, ()):
                    if abs(moment - start) <= START_TOLERANCE_S:
                        found[index] = unit
        times.append(set(found))
        time_units.append(found)
    name_of: dict[int, set[int]] = defaultdict(set)
    time_of: dict[int, set[int]] = defaultdict(set)
    for position, (named, timed) in enumerate(zip(names, times, strict=True)):
        for index in named:
            name_of[index].add(position)
        for index in timed:
            time_of[index].add(position)

    def pair(found: set[int], back: dict[int, set[int]], position: int) -> int | None:
        if len(found) != 1:
            return None
        index = next(iter(found))
        return index if back[index] == {position} else None

    proposed: list[tuple[int | None, str]] = []
    for position in range(len(analysis.contents)):
        by_name = pair(names[position], name_of, position)
        by_time = pair(times[position], time_of, position)
        if by_name is not None and by_time is not None:
            proposed.append((by_name, LINK_BOTH) if by_name == by_time else (None, CONFLICT))
        elif by_name is not None:
            proposed.append((None, CONFLICT) if times[position] and by_name not in times[position]
                            else (by_name, LINK_NAME))
        elif by_time is not None:
            proposed.append((None, CONFLICT) if names[position] and by_time not in names[position]
                            else (by_time, LINK_TIME))
        elif names[position] or times[position]:
            proposed.append((None, AMBIGUOUS))
        else:
            proposed.append((None, NO_ENTRY))
    # One to one: an entry two contents claim (one by its name, one by its time) is no link for either.
    claims = Counter(index for index, _ in proposed if index is not None)
    analysis.links = [(None, CONFLICT) if index is not None and claims[index] > 1 else (index, how)
                      for index, how in proposed]
    touched = set(name_of) | set(time_of)
    _second_pass(analysis, by_second, touched)
    for (linked_to, how), units in zip(analysis.links, time_units, strict=True):
        analysis.link_counts[how] += 1
        if linked_to is not None and linked_to in units:
            analysis.link_counts[f"time link matched in: {units[linked_to]}"] += 1
    analysis.link_counts["contents whose name holds an activity id"] = sum(bool(named) for named in names)
    analysis.link_counts["contents with one entry at their time"] = sum(len(timed) == 1 for timed in times)
    analysis.link_counts["contents with several entries at their time"] = sum(len(t) > 1 for t in times)
    analysis.link_counts["contents with no entry at their time"] = sum(not timed for timed in times)
    linked = {index for index, _ in analysis.links if index is not None}
    near = _near_unlinked_files(analysis, by_second)
    analysis.entry_state = [
        "id_not_valid" if entries[index].activity_id is None
        else "id_repeated" if not analysis.linkable[index]
        else "linked" if index in linked
        else "unclear" if index in touched
        else NEAR_UNLINKED if index in near
        else "no_file"
        for index in range(len(entries))]
    # How far a content with no entry at its time is from the nearest entry's start: what the 5 s must cover.
    moments = sorted(moment for found in by_second.values() for _, _, moment in found)
    for content, timed in zip(analysis.contents, times, strict=True):
        start, _ = content.start
        if not timed and start is not None:
            analysis.unlinked_gaps[_gap_label(_nearest(moments, start))] += 1


def _second_pass(analysis: Analysis, by_second: dict[int, list[tuple[int, str, float]]],
                 touched: set[int]) -> None:
    """The second pass (the module's text), over the first pass's ``analysis.links``: a content with no
    entry and an entry left without a file are linked when their starts are at most ``NEAR_LINK_S`` apart and
    each is the other's only candidate within it, among what the first pass left. Counts what it did with
    each content the first pass found no entry for (``SECOND_PASS``)."""
    linked = {index for index, _ in analysis.links if index is not None}
    left = sorted({(moment, index) for found in by_second.values() for index, _unit, moment in found
                   if index not in linked and index not in touched})
    moments = [moment for moment, _ in left]
    candidates: dict[int, set[int]] = {}  # a content (its place) -> the entries within the window
    contents_of: dict[int, set[int]] = defaultdict(set)  # an entry -> the contents it is within the window of
    for position, (content, (_index, how)) in enumerate(zip(analysis.contents, analysis.links, strict=True)):
        if how != NO_ENTRY:
            continue
        start, _ = content.start
        found: set[int] = set()
        if start is not None:
            first = bisect_left(moments, start - NEAR_LINK_S)
            last = bisect_right(moments, start + NEAR_LINK_S)
            found = {index for _, index in left[first:last]}
        candidates[position] = found
        for index in found:
            contents_of[index].add(position)
    for position, found in candidates.items():
        if len(found) == 1 and contents_of[next(iter(found))] == {position}:
            analysis.links[position] = (next(iter(found)), LINK_NEAR)
            analysis.link_counts[SECOND_LINKED] += 1
        else:
            analysis.link_counts[SECOND_TWO if found else SECOND_NONE] += 1


def _nearest(moments: list[float], start: float) -> float | None:
    """The distance from ``start`` to the nearest of the sorted ``moments`` (None: there are none)."""
    place = bisect_left(moments, start)
    near = [abs(moments[i] - start) for i in (place - 1, place) if 0 <= i < len(moments)]
    return min(near) if near else None


def _near_unlinked_files(analysis: Analysis,
                         by_second: dict[int, list[tuple[int, str, float]]]) -> set[int]:
    """The entries whose start falls inside the time of an activity content that has no link, give or take
    ``NEAR_WINDOW_S``: such an entry is likely that file's workout, so it is never made a simple workout too
    (a workout twice). Its file is stored without an id; the merge may join them. Not so near a
    ``no_samples`` file: that one isn't stored, so the entry is all there is of the workout."""
    near: set[int] = set()
    entries_by_moment = sorted((moment, index) for found in by_second.values() for index, _, moment in found)
    moments = [moment for moment, _ in entries_by_moment]
    for content, (index, _how) in zip(analysis.contents, analysis.links, strict=True):
        start, _ = content.start
        facts = content.facts
        if index is not None or start is None or facts.read == "no_samples":
            continue
        session = facts.session
        seconds = (session.elapsed_s if session is not None and session.elapsed_s is not None
                   else facts.span.elapsed_s if facts.span is not None else 0.0)
        first = bisect_left(moments, start - NEAR_WINDOW_S)
        last = bisect_right(moments, start + max(seconds, 0.0) + NEAR_WINDOW_S)
        near.update(entry for _, entry in entries_by_moment[first:last])
    return near


# ------------------------------------------------------------------ the units


def _agreeing(value: float, target: float, units: dict[str, float], tolerance: float,
              share: float) -> list[str]:
    return [unit for unit, factor in units.items()
            if abs(value / factor - target) <= max(tolerance, share * abs(target))]


def _unit_outcome(kind: str, entry: ListEntry, key: str, facts: ActivityFacts, start: float | None) -> str:
    """How one list value of a linked pair agrees with its file: ``agree_<unit>`` (in exactly one unit),
    ``too_short`` (in more than one: the file's value is too small to tell), ``both_zero`` (a distance of 0
    on both sides), ``disagree``, ``missing`` (the list has no number), ``file_has_none``."""
    value = entry.numbers.get(key)
    if value is None:
        return "missing"
    session = facts.session
    if kind == "start":
        if start is None:
            return "file_has_none"
        found = [unit for unit, moment in _moments(value) if abs(moment - start) <= START_TOLERANCE_S]
    elif kind == "distance":
        target = session.distance_m if session is not None else None
        if target is None and facts.span is not None:
            target = facts.span.distance_m
        target = target or 0.0
        if value == 0 and target < 1.0:
            return "both_zero"
        if value == 0 or target < 1.0:
            return "disagree"
        found = _agreeing(value, target, DISTANCE_UNITS, DISTANCE_TOLERANCE_M, DISTANCE_SHARE)
    else:
        if session is None:
            return "file_has_none"
        reference = session.elapsed_s if _FILE_VALUE[key] == "elapsed" else session.timer_s
        if reference is None and kind == "moving":
            reference = session.elapsed_s
        if reference is None:
            return "file_has_none"
        if kind == "moving":
            upper = reference + max(TIME_TOLERANCE_S, TIME_SHARE * reference)
            lower = MOVING_LOWEST_SHARE * reference - TIME_TOLERANCE_S
            found = [unit for unit, factor in TIME_UNITS.items() if lower <= value / factor <= upper]
        else:
            found = _agreeing(value, reference, TIME_UNITS, TIME_TOLERANCE_S, TIME_SHARE)
            if key == "duration" and session.elapsed_s is not None:
                # Whether Garmin's "duration" is the timer or the elapsed time is not known: either one
                # settles its unit.
                found = sorted({*found, *_agreeing(value, session.elapsed_s, TIME_UNITS, TIME_TOLERANCE_S,
                                                   TIME_SHARE)})
    if len(found) == 1:
        return f"agree_{found[0]}"
    return "too_short" if found else "disagree"


def verdict(counts: Counter[str], units: Iterable[str]) -> str | None:
    """The unit the counts back (the module's text), or None."""
    agree = {unit: counts.get(f"agree_{unit}", 0) for unit in units}
    deciding = sum(agree.values()) + counts.get("disagree", 0)
    if deciding < MIN_PAIRS:
        return None
    best = max(agree, key=lambda unit: agree[unit])
    return best if agree[best] >= UNIT_SHARE * deciding else None


# How far a name-linked pair's starts are apart (the list's start read in the unit its size says), in buckets:
# what the link by time's tolerance must cover, settled by one NAS run.
START_GAPS = ((START_TOLERANCE_S, "within 5 s"), (60.0, "within 1 min"), (3600.0, "within 1 h"),
              (86_400.0, "within 1 day"))


def _gap_label(gap: float | None) -> str:
    if gap is None:
        return "not comparable"
    return next((label for limit, label in START_GAPS if gap <= limit), "further")


def _start_gap(entry: ListEntry, start: float | None) -> str:
    value = entry.numbers.get("startTimeGmt")
    moments = _moments(value) if value is not None else []
    if start is None or not moments:
        return "not comparable"
    return _gap_label(min(abs(moment - start) for _, moment in moments))


def _check_pairs(analysis: Analysis) -> None:
    analysis.units = {key: Counter() for key, _ in UNIT_RULES}
    for content, (index, how) in zip(analysis.contents, analysis.links, strict=True):
        if index is None:
            continue
        entry = analysis.entry_of(index)
        start, _ = content.start
        if how in (LINK_BOTH, LINK_NAME):
            analysis.start_gaps[_start_gap(entry, start)] += 1
        for key, kind in UNIT_RULES:
            if kind == "start" and how == LINK_NEAR:
                # The second pass linked the pair by its start, 5 s to 1 min apart: that start can't back a
                # unit, and as ``disagree`` it would hold the verdict back (review of part 4a, C4).
                analysis.units[key][START_LINKED_NEAR] += 1
                continue
            analysis.units[key][_unit_outcome(kind, entry, key, content.facts, start)] += 1
        type_family = garmin_types.family_of(entry.type_key) if entry.type_key is not None else None
        session = content.facts.session
        if entry.type_key is None:
            analysis.families["missing"] += 1
        elif type_family is None:
            analysis.families["unknown_type"] += 1
        elif session is None:
            analysis.families["file_has_none"] += 1
        else:
            analysis.families["agree" if session.family == type_family else "disagree"] += 1
    for key, kind in UNIT_RULES:
        units = DISTANCE_UNITS if kind == "distance" else TIME_UNITS
        analysis.verdicts[key] = verdict(analysis.units[key], units)


def _list_offset(entry: ListEntry, unit: str | None) -> tuple[str, int | None]:
    """The offset the list gives (``startTimeLocal - startTimeGmt``), in minutes: ("given", minutes), or why
    it gives none: "missing" (no startTimeLocal), "not_plausible", "unit_not_confirmed"."""
    gmt, local = entry.numbers.get("startTimeGmt"), entry.numbers.get("startTimeLocal")
    if gmt is None or local is None:
        return "missing", None
    if unit is None:
        return NOT_IN_UNIT, None
    difference = (local - gmt) / TIME_UNITS[unit]
    minutes = offset_min_from_seconds(int(difference)) if difference.is_integer() else None
    return ("given", minutes) if minutes is not None else ("not_plausible", None)


_LIST_OFFSET = ("given", "missing", "not_plausible", NOT_IN_UNIT)
OFFSET_ORDER = ("file with its own offset: agree", "file with its own offset: disagree",
                *(f"file with its own offset: list: {state}" for state in _LIST_OFFSET[1:]),
                *(f"file without one: list {state}" for state in _LIST_OFFSET),
                *(f"entry without a file: list {state}" for state in _LIST_OFFSET))


def _check_offsets(analysis: Analysis) -> None:
    unit = analysis.verdicts.get("startTimeGmt")
    for content, (index, _how) in zip(analysis.contents, analysis.links, strict=True):
        if index is None:
            continue
        state, minutes = _list_offset(analysis.entry_of(index), unit)
        session = content.facts.session
        own = session.utc_offset_min if session is not None else None
        if own is not None:
            outcome = ("agree" if minutes == own else "disagree") if state == "given" else f"list: {state}"
            analysis.offsets[f"file with its own offset: {outcome}"] += 1
        else:
            analysis.offsets[f"file without one: list {state}"] += 1
    for index, state in enumerate(analysis.entry_state):
        if state == "no_file":
            given, _ = _list_offset(analysis.entry_of(index), unit)
            analysis.offsets[f"entry without a file: list {given}"] += 1


# ------------------------------------------------------------------ simple workouts from the list


def _column(entry: ListEntry, key: str, unit: str | None, factors: dict[str, float],
            largest: float) -> tuple[str, float | None]:
    code = entry.codes[key]
    if code is not KeyCode.PRESENT:
        return code.value, None
    if unit is None:
        return NOT_IN_UNIT, None
    value = entry.numbers[key] / factors[unit]
    if value < 0:
        return "negative", None
    if value > largest:
        return "too_large", None
    return "read", value


def _simple(analysis: Analysis, index: int, origin: str) -> SimpleFacts:
    entry = analysis.entry_of(index)
    verdicts = analysis.verdicts
    columns: dict[str, str] = {}
    start_code, start = _column(entry, "startTimeGmt", verdicts.get("startTimeGmt"), TIME_UNITS, PLAUSIBLE_TO)
    if start is not None and not _plausible(start):
        start_code, start = "not_plausible", None
    columns["startTimeGmt"] = start_code
    columns["elapsedDuration"], elapsed = _column(entry, "elapsedDuration", verdicts.get("elapsedDuration"),
                                                  TIME_UNITS, strava_csv.MAX_SECONDS)
    if entry.codes["elapsedDuration"] is KeyCode.MISSING:  # the timer time only when there is no elapsed time
        columns["duration"], elapsed = _column(entry, "duration", verdicts.get("duration"), TIME_UNITS,
                                               strava_csv.MAX_SECONDS)
    columns["movingDuration"], moving = _column(entry, "movingDuration", verdicts.get("movingDuration"),
                                                TIME_UNITS, strava_csv.MAX_SECONDS)
    columns["distance"], distance = _column(entry, "distance", verdicts.get("distance"), DISTANCE_UNITS,
                                            strava_csv.MAX_METRES)
    family = garmin_types.family_of(entry.type_key) if entry.type_key is not None else None
    not_in: str | None = None
    if NOT_IN_UNIT in columns.values():
        not_in = NOT_IN_UNIT
    elif start is None:
        not_in = NOT_IN_DATE
    elif family is None:
        not_in = NOT_IN_TYPE
    elif not any(value is not None and value > 0 for value in (elapsed, moving)):
        not_in = NOT_IN_TIME
    workout = None
    if not_in is None and start is not None and family is not None and entry.type_key is not None:
        workout = EnteredWorkout(start=datetime.fromtimestamp(start, UTC), family=family,
                                 sport=entry.type_key.strip().lower(),
                                 indoor=garmin_types.is_indoor(entry.type_key), elapsed_s=elapsed,
                                 moving_s=moving, distance_m=distance, climb_m=None, rating=None)
    return SimpleFacts(index, origin, columns, not_in, workout)


def _simples(analysis: Analysis) -> None:
    for content, (index, _how) in zip(analysis.contents, analysis.links, strict=True):
        if index is not None and content.facts.read == "no_samples":
            analysis.simple.append(_simple(analysis, index, "no_samples"))
    for index, state in enumerate(analysis.entry_state):
        if state == "no_file":
            analysis.simple.append(_simple(analysis, index, "no_file"))


# ------------------------------------------------------------------ the analysis


def analyse(folder: Path) -> Analysis:
    """Everything the dry run and the real import need, read from the folder (no database). Raises
    ``ImportRefused`` (``folder_missing``, ``folder_unreadable``, ``too_many_files``)."""
    if folder.is_symlink() or not folder.is_dir():
        raise ImportRefused("folder_missing")
    analysis = Analysis(kind_of(folder))
    files = _walk(folder, analysis)
    analysis.files = len(files)
    read: list[tuple[FitFile, ActivityFacts]] = []
    for file in files:
        facts = _classify(file, analysis)
        if facts is not None:
            read.append((file, facts))
    analysis.activity_files = len(read)
    analysis.contents = _contents(read)
    analysis.listed = garmin_list.read_list(folder)
    analysis.linkable = _linkable(analysis.listed.entries)
    _link(analysis)
    _check_pairs(analysis)
    _check_offsets(analysis)
    _simples(analysis)
    return analysis


# ------------------------------------------------------------------ the compare with Strava's export


def _garmin_list_spans(analysis: Analysis) -> list[WorkoutSpan]:
    """The workouts that come from Garmin's list only (simple workouts), as spans."""
    spans = []
    for simple in analysis.simple:
        workout = simple.workout
        if workout is None:
            continue
        seconds = workout.elapsed_s or workout.moving_s or 0.0
        spans.append(WorkoutSpan(workout.start.timestamp(), seconds, workout.family, workout.distance_m))
    return spans


def _candidates(count: int) -> str:
    return "one Strava candidate" if count == 1 else "several Strava candidates" if count else \
        "no Strava candidate"


def _simple_by_entry(analysis: Analysis) -> dict[int, SimpleFacts]:
    return {simple.entry: simple for simple in analysis.simple}


def _strava_entered_spans(other: strava.Analysis) -> list[WorkoutSpan]:
    spans = []
    for row in other.rows:
        if row.entered is None or row.entered.workout is None:
            continue
        workout = row.entered.workout
        seconds = workout.elapsed_s or workout.moving_s or 0.0
        spans.append(WorkoutSpan(workout.start.timestamp(), seconds, workout.family, workout.distance_m))
    return spans


Sections = tuple[tuple[str, tuple[tuple[str, int], ...]], ...]


def compare(analysis: Analysis, other: strava.Analysis) -> Sections:
    """The compare with Strava's export, as report sections (counts only; the module's text and
    ``compare``'s): each Garmin activity content against Strava's files, the ``no_samples`` files by file_id
    and by the list's time, Strava's rows without a file against Garmin's workouts, Strava's files that match
    no Garmin file."""
    strava_files: dict[str, strava.FileFacts] = {}
    for found_file in other.files.values():
        if found_file.sha256:
            strava_files.setdefault(found_file.sha256, found_file)
    strava_shas = set(strava_files)
    strava_ids = {facts.fit_id for facts in strava_files.values() if facts.fit_id is not None}
    strava_spans = [(sha, facts.summary) for sha, facts in strava_files.items() if facts.summary is not None]
    entered_spans = _strava_entered_spans(other)
    simple = _simple_by_entry(analysis)
    tiers: Counter[str] = Counter()
    matched_strava: set[str] = set()
    empty_samples: Counter[str] = Counter()
    for content, (index, _how) in zip(analysis.contents, analysis.links, strict=True):
        facts = content.facts
        if facts.sha256 and facts.sha256 in strava_shas:
            tiers["same_sha256"] += 1
            matched_strava.add(facts.sha256)
            tier = "same_sha256"
        elif facts.fit_id is not None and facts.fit_id in strava_ids:
            tiers["same_fit_file_id"] += 1
            matched_strava.update(sha for sha, f in strava_files.items() if f.fit_id == facts.fit_id)
            tier = "same_fit_file_id"
        else:
            tier = "neither"
            if facts.span is None:
                tiers["neither: not read, so no time to compare"] += 1
            else:
                found = [sha for sha, span in strava_spans if fuzzy_match(facts.span, span)]
                matched_strava.update(found)
                tiers[f"neither: {_candidates(len(found))}"] += 1
        if facts.read == "no_samples":
            empty_samples[f"by file_id: {'same' if tier == 'same_fit_file_id' else 'none'}"] += 1
            workout = simple[index].workout if index is not None and index in simple else None
            if workout is None:
                empty_samples["by the list's time: no linked entry that comes in"] += 1
            else:
                span = WorkoutSpan(workout.start.timestamp(), workout.elapsed_s or workout.moving_s or 0.0,
                                   workout.family, workout.distance_m)
                found_files = sum(fuzzy_match(span, other_span) for _, other_span in strava_spans)
                found_rows = sum(fuzzy_match(span, other_span) for other_span in entered_spans)
                candidates = found_files + found_rows
                empty_samples[f"by the list's time: {_candidates(candidates)}"] += 1
                empty_samples["by the list's time: of them a Strava file"] += int(found_files > 0)
    garmin_files = [content.facts.span for content in analysis.contents if content.facts.span is not None]
    garmin_lists = _garmin_list_spans(analysis)
    rows: Counter[str] = Counter()
    for span in entered_spans:
        files = [g for g in garmin_files if overlap_s(span, g) > 0]
        if files:
            rows["overlapping a Garmin workout with a file"] += 1
            rows["of them of the same family"] += int(any(g.family == span.family for g in files))
        elif any(overlap_s(span, g) > 0 for g in garmin_lists):
            rows["overlapping only a workout from Garmin's list"] += 1
        else:
            rows["overlapping no Garmin workout"] += 1
    unmatched: Counter[str] = Counter()
    for sha, strava_file in strava_files.items():
        if sha not in matched_strava:
            unmatched[strava_file.ending] += 1
    not_read = sum(1 for strava_file in other.files.values() if not strava_file.sha256)
    tier_order = ("same_sha256", "same_fit_file_id", "neither: one Strava candidate",
                  "neither: several Strava candidates", "neither: no Strava candidate",
                  "neither: not read, so no time to compare")
    samples_order = ("by file_id: same", "by file_id: none",
                     *(f"by the list's time: {_candidates(n)}" for n in (1, 2, 0)),
                     "by the list's time: no linked entry that comes in",
                     "by the list's time: of them a Strava file")
    row_order = ("overlapping a Garmin workout with a file", "of them of the same family",
                 "overlapping only a workout from Garmin's list", "overlapping no Garmin workout")
    return (
        ("compare: Strava's archive", (
            ("rows (without the header)", len(other.rows)),
            ("activity files the rows name, found (each once)", len(other.files)),
            ("of them read by the engine", sum(1 for f in other.files.values() if f.summary is not None)),
            ("contents (each once)", len(strava_files)),
            ("rows without a file that would come in", len(entered_spans)))),
        ("compare: each Garmin activity content against Strava's files", (
            ("contents", len(analysis.contents)), *_counted(tiers, tier_order))),
        ("compare: the no_samples files", (
            ("files (each content once)", sum(1 for c in analysis.contents if c.facts.read == "no_samples")),
            *_counted(empty_samples, samples_order))),
        ("compare: Strava's rows without a file against Garmin's workouts", _counted(rows, row_order)),
        ("compare: Strava's files that match no Garmin file, by type (each content once)", (
            ("Strava contents matched by a Garmin file", len(matched_strava & strava_shas)),
            *_counted(unmatched, strava.ENDINGS), ("not read (no content to compare)", not_read))),
    )


# ------------------------------------------------------------------ what is stored already (reads only)


def _chunks(values: Iterable[str]) -> Iterable[list[str]]:
    items = sorted(set(values))
    for start in range(0, len(items), _CHUNK):
        yield items[start:start + _CHUNK]


def _stored_hashes(athlete_id: int, hashes: Iterable[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for chunk in _chunks(hashes):
        found.update(RawFile.objects.of(athlete_id).filter(sha256__in=chunk).values_list("sha256", "id"))
    return found


def match_stored(athlete_id: int, analysis: Analysis) -> dict[str, int]:
    """How each activity content would match what the athlete has stored (as Strava's dry run counts it), and
    how many of the list's entries have a Garmin record already."""
    contents = [content.facts for content in analysis.contents if content.facts.sha256]
    hashes = _stored_hashes(athlete_id, (facts.sha256 for facts in contents))
    serials = sorted({facts.fit_id[0] for facts in contents if facts.fit_id is not None})
    fit_ids: set[tuple[int, float]] = set()
    for start in range(0, len(serials), _CHUNK):
        rows = (RawFile.objects.of(athlete_id)
                .filter(fit_serial_number__in=serials[start:start + _CHUNK], fit_time_created__isnull=False)
                .values_list("fit_serial_number", "fit_time_created"))
        fit_ids.update((serial, created.timestamp()) for serial, created in rows
                       if serial is not None and isinstance(created, datetime))
    counts = {"same_sha256": 0, "same_fit_file_id": 0, "none": 0}
    for facts in contents:
        if facts.sha256 in hashes:
            counts["same_sha256"] += 1
        elif facts.fit_id is not None and facts.fit_id in fit_ids:
            counts["same_fit_file_id"] += 1
        else:
            counts["none"] += 1
    counts["not_read"] = len(analysis.contents) - len(contents)
    ids = [entry.activity_id for entry in analysis.listed.entries if entry.activity_id is not None]
    counts["records_stored_already"] = sum(
        SourceRecord.objects.of(athlete_id).filter(connection__kind=ConnectionKind.GARMIN_EXPORT.value,
                                                   source_id__in=chunk).count()
        for chunk in _chunks(ids))
    return counts


# ------------------------------------------------------------------ the report


def _stored_contents(analysis: Analysis) -> list[tuple[Content, int | None]]:
    """The contents the real import stores (every one with bytes, but a ``no_samples`` file), with their
    linked entry."""
    return [(content, index) for content, (index, _how) in zip(analysis.contents, analysis.links, strict=True)
            if content.facts.sha256 and content.facts.read != "no_samples"]


def dry_run_report(analysis: Analysis, matched: dict[str, int] | None, *, number: int,
                   compared: Sections | None = None,
                   compare_number: int | None = None) -> Report:
    """The dry run's report. ``matched``: ``match_stored``'s counts (None: no athlete yet); ``compared``:
    ``compare``'s sections (None: no Strava export given)."""
    listed = analysis.listed
    entries = listed.entries
    layout = (("uploaded-files folders", analysis.uploaded_folders),
              ("FIT files in them", analysis.files),
              *((f"other files in them: {ending}", value)
                for ending, value in _counted(analysis.other_files, ("txt", "other"))),
              ("list files (summarizedActivities)", listed.files))
    type_order = ("activity",)
    types = tuple((f"{label}", value) for label, value in _counted(analysis.types, type_order))
    quick = (*((f"quick look: {code}", value) for code, value in _counted(analysis.peek_codes, ("ok",))),
             *((f"read in full for its type: {code}", value)
               for code, value in _counted(analysis.full_decode, ())))
    contents = analysis.contents
    read_codes = Counter(content.facts.read for content in contents)
    activity = (("activity files", analysis.activity_files), ("contents (each once)", len(contents)),
                ("groups of files with the same content", sum(len(c.files) > 1 for c in contents)),
                ("extra copies", sum(len(c.files) - 1 for c in contents)),
                *((f"read by the engine: {code}", value) for code, value in _counted(read_codes, ("ok",))),
                ("the quick look agrees with the full decode (type, serial, time created)",
                 sum(c.facts.peek_agrees is True for c in contents)),
                ("the quick look disagrees", sum(c.facts.peek_agrees is False for c in contents)),
                ("with a serial number and a time created (file_id)",
                 sum(c.facts.fit_id is not None for c in contents)),
                ("with the offset the watch recorded",
                 sum(c.facts.session is not None and c.facts.session.utc_offset_min is not None
                     for c in contents)))
    shapes = (*((f"layout: {key}", value) for key, value in _counted(listed.shapes, ("lists",))),
              *((f"list files refused: {code}", value) for code, value in _counted(listed.refused, ())),
              ("entries", len(entries)),
              *((f"activityId: {shape}", value) for shape, value in _counted(
                  Counter(entry.id_shape for entry in entries),
                  ("number", "text_digits", "missing", "other"))),
              ("entries whose activityId another entry has too",
               sum(entry.activity_id is not None and not ok for entry, ok in zip(entries, analysis.linkable,
                                                                                   strict=True))),
              *((f"activityType written as: {shape}", value) for shape, value in _counted(
                  Counter(entry.type_shape for entry in entries), ("text", "object", "missing", "other"))),
              ("keys not read (how many different ones)", len(listed.other_keys)))
    keys = tuple((f"{key}: {code}", value) for key in garmin_list.READ_KEYS
                 for code, value in _counted(Counter(entry.codes[key].value for entry in entries),
                                             tuple(code.value for code in KeyCode)))
    families = Counter("missing" if entry.type_key is None
                       else garmin_types.family_of(entry.type_key) or "unknown" for entry in entries)
    type_lines = (("mapped", sum(v for k, v in families.items() if k in FAMILIES)),
                  ("unknown", families.get("unknown", 0)), ("missing", families.get("missing", 0)),
                  *((f"family: {family}", families.get(family, 0)) for family in FAMILIES))
    links = analysis.link_counts
    link_lines = (("contents whose name holds an activity id",
                   links["contents whose name holds an activity id"]),
                  ("contents with one entry at their time", links["contents with one entry at their time"]),
                  ("contents with several entries at their time",
                   links["contents with several entries at their time"]),
                  ("contents with no entry at their time", links["contents with no entry at their time"]),
                  *((f"time link matched in: {unit}", links[f"time link matched in: {unit}"])
                    for unit in TIME_UNITS),
                  *((f"a content's start from: {origin}", links[f"start from: {origin}"])
                    for origin in ("session", "time_created", "none")),
                  ("linked one to one", sum(links[how] for how in LINKED)),
                  *((f"linked by: {how}", links[how]) for how in LINKED),
                  ("not linked: ambiguous (several candidates)", links[AMBIGUOUS]),
                  ("not linked: conflict (the name and the time point at different entries)",
                   links[CONFLICT]),
                  *((label, links[label]) for label in SECOND_PASS),
                  ("contents with no entry", links[NO_ENTRY]),
                  *((f"entries: {state}", value) for state, value in _counted(
                      Counter(analysis.entry_state), ("linked", "unclear", NEAR_UNLINKED, "no_file",
                                                      "id_not_valid", "id_repeated"))))
    unit_lines: list[tuple[str, int]] = []
    for key, kind in UNIT_RULES:
        units = DISTANCE_UNITS if kind == "distance" else TIME_UNITS
        order = (*(f"agree_{unit}" for unit in units), *(("both_zero",) if kind == "distance" else ()),
                 "too_short", "disagree", "missing", "file_has_none")
        counts = analysis.units.get(key, Counter())
        unit_lines.extend((f"{key}: {code}", value) for code, value in _counted(counts, order))
    gap_order = (*(label for _, label in START_GAPS), "further", "not comparable")
    gap_lines = (*_counted(analysis.start_gaps, gap_order),
                 *((f"contents with no entry at their time: nearest entry {label}", value)
                   for label, value in _counted(analysis.unlinked_gaps, gap_order)))
    verdict_lines = tuple(
        (f"{key}: {unit}", int((analysis.verdicts.get(key) or "none") == unit)) for key, kind in UNIT_RULES
        for unit in (*(DISTANCE_UNITS if kind == "distance" else TIME_UNITS), "none"))
    family_lines = _counted(analysis.families,
                            ("agree", "disagree", "unknown_type", "missing", "file_has_none"))
    offset_lines = _counted(analysis.offsets, OFFSET_ORDER)
    simple_lines = _simple_lines(analysis)
    stored = _stored_contents(analysis)
    named = [checked_source_name(analysis.entry_of(index).name) for _, index in stored if index is not None]
    named += [checked_source_name(analysis.entry_of(s.entry).name) for s in analysis.simple if s.workout]
    name_lines = (("names the real import would keep", len(named)),
                  *_counted(Counter(name.check.value for name in named),
                            (check.value for check in NameCheck)))
    no_samples = [c for c in contents if c.facts.read == "no_samples"]
    no_samples_linked = sum(1 for c, (index, _) in zip(contents, analysis.links, strict=True)
                            if c.facts.read == "no_samples" and index is not None)
    would = (("files to store (each content once)", len(stored)),
             ("of them linked to an entry (stored with its activity id, and its name kept)",
              sum(index is not None for _, index in stored)),
             ("of them not linked (stored without an id or a name)",
              sum(index is None for _, index in stored)),
             ("of them refused by the engine (stored as failed, for a later engine)",
              sum(c.facts.read != "ok" for c, _ in stored)),
             ("no_samples files not stored", len(no_samples)),
             ("of them with a linked entry (a simple workout from the list)", no_samples_linked),
             ("of them without one (not imported)", len(no_samples) - no_samples_linked),
             ("simple workouts from the list", sum(s.workout is not None for s in analysis.simple)))
    if matched is None:
        match_lines: tuple[tuple[str, int], ...] = (("no athlete yet: nothing stored to match against", 1),)
    else:
        match_lines = tuple(matched.items())
    sections: list[tuple[str, tuple[tuple[str, int], ...]]] = [
        ("the export", layout),
        ("FIT files by file_id type (each file)", types),
        ("how their type was read", quick),
        ("activity files, read in full", activity),
        ("Garmin's list (summarizedActivities)", shapes),
        ("the list's keys read", keys),
        ("activityType (Garmin's list), mapped to the families", type_lines),
        ("files and entries linked", link_lines),
        ("per linked pair: the list against the file, by unit", tuple(unit_lines)),
        ("how far apart the starts are (pairs linked by name; then contents with no entry at their time)",
         gap_lines),
        ("the unit the counts back (the real import reads that one, or refuses)", verdict_lines),
        ("per linked pair: the family", family_lines),
        ("the local offset (startTimeLocal - startTimeGmt)", offset_lines),
        ("simple workouts from the list (no file, or a no_samples file)", simple_lines),
        ("names, after the edit form's rule", name_lines),
        ("what the real import would do", would),
        ("against what is stored already (each content once)", match_lines),
    ]
    sections.extend(compared or ())
    title = f"TRAILDEN GARMIN IMPORT, DRY RUN: archive #{number}"
    if compare_number is not None:
        title += f", compared with archive #{compare_number}"
    return Report(f"{title}, engine {ENGINE_VERSION}. Nothing was written.", tuple(sections))


def _simple_lines(analysis: Analysis) -> tuple[tuple[str, int], ...]:
    simple = analysis.simple
    coming = [s.workout for s in simple if s.workout is not None]
    lines: list[tuple[str, int]] = [
        ("entries with no file", sum(s.origin == "no_file" for s in simple)),
        ("entries linked to a no_samples file", sum(s.origin == "no_samples" for s in simple)),
        ("would come in", len(coming))]
    lines.extend((f"would not come in: {code}", value)
                 for code, value in _counted(Counter(s.not_in for s in simple if s.not_in), NOT_IN))
    for key in ("startTimeGmt", "elapsedDuration", "duration", "movingDuration", "distance"):
        found = Counter(s.columns[key] for s in simple if key in s.columns)
        label = f"{key} (where elapsedDuration is missing)" if key == "duration" else key
        lines.extend((f"{label}: {code}", value) for code, value in _counted(found, COLUMN_CODES))
    lines.extend([
        ("coming in without a moving time: the elapsed time counts",
         sum(not (w.moving_s is not None and w.moving_s > 0) for w in coming)),
        ("coming in with a distance", sum(w.distance_m is not None for w in coming)),
        ("coming in without a distance", sum(w.distance_m is None for w in coming)),
        ("coming in indoors", sum(w.indoor for w in coming)),
        ("coming in with a rating (none: Garmin's list has none; load from the time alone)", 0)])
    lines.extend((f"coming in, family: {family}", value)
                 for family, value in _counted(Counter(w.family for w in coming), FAMILIES))
    return tuple(lines)


# ------------------------------------------------------------------ the real import (held back)


def _held(athlete_id: int, ids: Iterable[str]) -> tuple[set[str], set[str]]:
    """Of these Garmin ids, the ones whose entry holds a file already, and the ones whose entry holds a
    simple workout (reads only)."""
    with_file: set[str] = set()
    without: set[str] = set()
    for chunk in _chunks(ids):
        rows = (SourceRecord.objects.of(athlete_id)
                .filter(connection__kind=ConnectionKind.GARMIN_EXPORT.value, source_id__in=chunk)
                .values_list("source_id", "raw_file_id", "activity_id"))
        for source_id, raw_file_id, activity_id in rows:
            if raw_file_id is not None:
                with_file.add(source_id)
            elif activity_id is not None:
                without.add(source_id)
    return with_file, without


def refusal(analysis: Analysis) -> str | None:
    """Why the real import would be refused before it writes anything (``ImportRefused``'s fixed code), or
    None: ``wrong_export``, ``list_file_refused`` (a list file that didn't read: names and ids would be
    missing), ``units_not_confirmed`` (a simple workout would need a value in a unit the counts don't back).
    Asked by the real import and by the combined dry run (``both``), so the two can't say different things."""
    if analysis.kind is not ExportKind.GARMIN:
        return "wrong_export"
    if analysis.listed.refused or analysis.listed.files == 0:
        return "list_file_refused"
    if any(simple.not_in == NOT_IN_UNIT for simple in analysis.simple):
        return "units_not_confirmed"
    return None


def import_for_real(athlete: Athlete, analysis: Analysis) -> dict[str, int]:
    """Store the activity files (each content once), keep each linked entry's id and name
    (``SourceRecord``), and make the simple workouts of the entries without a file or with a ``no_samples``
    one. Refuses: ``wrong_export``, ``list_file_refused`` (a list file that didn't read: names and ids would
    be missing), ``units_not_confirmed`` (a simple workout would need a value in a unit the counts don't
    back).
    Returns counts."""
    refused = refusal(analysis)
    if refused is not None:
        raise ImportRefused(refused)
    candidates = _stored_contents(analysis)
    linked = {content.facts.sha256: analysis.entry_of(index).activity_id or ""
              for content, index in candidates if index is not None}
    simple = [s for s in analysis.simple if s.workout is not None]
    simple_ids = [analysis.entry_of(s.entry).activity_id or "" for s in simple]
    held_file, held_entered = _held(athlete.pk, [*(v for v in linked.values() if v), *simple_ids])
    # An id whose entry holds a simple workout keeps it (a later export with a file for it is the merge's):
    # its file is not stored; and the other way round.
    stored_contents = [(content, index) for content, index in candidates
                       if index is None or linked[content.facts.sha256] not in held_entered]
    records = {sha: source_id for sha, source_id in linked.items() if source_id not in held_entered}
    simple = [s for s in simple if analysis.entry_of(s.entry).activity_id not in held_file]
    stored = _stored_hashes(athlete.pk, (content.facts.sha256 for content, _ in stored_contents))
    already = sorted(stored.values())
    counts = Counter({"files_new": 0, "files_refused_kept": 0, "files_stored_already": 0, "records_new": 0,
                      "records_updated": 0, "records_unchanged": 0,
                      "files_held_by_a_simple_workout": len(candidates) - len(stored_contents),
                      "files_stored_already_new_to_this_source": 0,
                      "simple_new": 0, "simple_joined": 0, "simple_renamed": 0, "simple_unchanged": 0,
                      "simple_held_by_a_file": sum(1 for s in analysis.simple if s.workout is not None)
                      - len(simple),
                      "no_samples_files_not_stored": sum(1 for c in analysis.contents
                                                         if c.facts.read == "no_samples")})
    counts["files_stored_already"] = sum(1 for content, _ in stored_contents
                                         if content.facts.sha256 in stored)
    new = [(content, index) for content, index in stored_contents if content.facts.sha256 not in stored]
    if new:
        batch = batches.open_batch(athlete, ConnectionKind.GARMIN_EXPORT)
        try:
            for content, index in new:
                data = _read_all(content.files[0].path)
                if store.identify(data).sha256 != content.facts.sha256:
                    raise ImportRefused("file_changed")  # since the folder was read
                source_id = linked.get(content.facts.sha256, "") if index is not None else ""
                outcome = store.store_file(athlete, data, batch, source_id=source_id)
                stored[content.facts.sha256] = outcome.raw_file_id
                counts["files_refused_kept" if outcome.result == "refused" else "files_new"] += 1
        finally:
            batches.close_batch(athlete, batch)
    names = {content.facts.sha256: checked_source_name(analysis.entry_of(index).name).stored
             for content, index in stored_contents if index is not None}
    _keep_records(athlete, records, stored, names, counts)
    # The merge: Garmin's export holds these stored files too (also one without an entry, which has no
    # record), once the records are written. The settle job of each is saved with its origin
    # (``add_origins``): the worker asks the rule again for its group.
    noted = merge_store.add_origins(athlete, ConnectionKind.GARMIN_EXPORT, already)
    counts["files_stored_already_new_to_this_source"] = len(noted)
    _keep_simple(athlete, analysis, simple, counts)
    LOGGER.info("garmin import: %s new files, %s records new, %s updated, %s simple workouts new",
                counts["files_new"], counts["records_new"], counts["records_updated"], counts["simple_new"])
    return dict(counts)


def _connection(athlete: Athlete) -> SourceConnection:
    connection, _ = SourceConnection.objects.of(athlete).get_or_create(
        athlete=athlete, kind=ConnectionKind.GARMIN_EXPORT.value)
    return connection


def _keep_records(athlete: Athlete, records: dict[str, str], stored: dict[str, int], names: dict[str, str],
                  counts: Counter[str]) -> None:
    """Per linked file: its entry's record (the Garmin id, the stored file, Garmin's name), made or brought up
    to date; a second import writes nothing."""
    if not records:
        return
    with transaction.atomic():
        connection = _connection(athlete)
        current: dict[str, SourceRecord] = {}
        for chunk in _chunks(records.values()):
            current.update((record.source_id, record) for record in SourceRecord.objects.of(athlete)
                           .filter(connection=connection, source_id__in=chunk).select_for_update())
        now = timezone.now()
        for sha256, source_id in sorted(records.items(), key=lambda item: item[1]):
            raw_file_id, name = stored[sha256], names[sha256]
            record = current.get(source_id)
            if record is None:
                SourceRecord.objects.create(athlete=athlete, connection=connection, source_id=source_id,
                                            raw_file_id=raw_file_id, name=name, created_at=now,
                                            updated_at=now)
                counts["records_new"] += 1
            elif (record.raw_file_id != raw_file_id or record.name != name
                  or record.perceived_exertion is not None):
                record.raw_file_id = raw_file_id
                record.name = name
                record.perceived_exertion = None
                record.updated_at = now
                record.save(update_fields=["raw_file", "name", "perceived_exertion", "updated_at"])
                counts["records_updated"] += 1
            else:
                counts["records_unchanged"] += 1


def _keep_simple(athlete: Athlete, analysis: Analysis, simple: list[SimpleFacts],
                 counts: Counter[str]) -> None:
    """The simple workouts (``training.entered``), in one transaction under the athlete's lock: a new id makes
    its workout, or joins the simple workout Strava's row made of the same session, which then shows Garmin's
    list values (``merge_entered.keep_entered``: the rule is asked over all the new entries at once); a known
    one is left as it is, but for the source's name. A second import writes nothing."""
    if not simple:
        return
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        connection = _connection(athlete)
        ids = [analysis.entry_of(s.entry).activity_id or "" for s in simple]
        current: dict[str, SourceRecord] = {}
        for chunk in _chunks(ids):
            current.update((record.source_id, record) for record in SourceRecord.objects.of(athlete)
                           .filter(connection=connection, source_id__in=chunk).select_for_update())
        now = timezone.now()
        new: list[merge_entered.EnteredItem] = []
        for facts, source_id in sorted(zip(simple, ids, strict=True), key=lambda item: item[1]):
            entry = analysis.entry_of(facts.entry)
            name = checked_source_name(entry.name).stored
            if facts.workout is None or not source_id:
                continue  # pragma: no cover - only such entries are given
            record = current.get(source_id)
            if record is None or (record.raw_file_id is None and record.activity_id is None):
                new.append(merge_entered.EnteredItem(source_id, name, facts.workout, record))
            elif record.raw_file_id is not None:
                counts["simple_held_by_a_file"] += 1  # stored meanwhile (``_held`` read before the lock)
            elif record.name != name:
                record.name = name
                record.updated_at = now
                record.save(update_fields=["name", "updated_at"])
                counts["simple_renamed"] += 1
            else:
                counts["simple_unchanged"] += 1
        if new:
            made = merge_entered.keep_entered(connection, new)
            counts["simple_new"] += made["new"]
            counts["simple_joined"] += made["joined"]
            for key in ("unpaired", "merged", merge.NEEDS_MERGE):
                if made[key]:
                    counts[f"simple_{key}"] += made[key]


# ------------------------------------------------------------------ the merge's facts (no database)


# How a file Garmin's import stores linked to Garmin's list (the combined dry run's merge section).
LINK_KIND_FIRST = "linked within 5 s, or by name (the first pass)"
LINK_KIND_SECOND = "linked only within 1 min (the second pass)"
LINK_KIND_UNCLEAR = "not linked: ambiguous or conflict"
LINK_KIND_NONE = "no entry"
LINK_KINDS = (LINK_KIND_FIRST, LINK_KIND_SECOND, LINK_KIND_UNCLEAR, LINK_KIND_NONE)


def link_kinds(analysis: Analysis) -> dict[str, str]:
    """Each content the real import stores (by its sha256): how it linked to Garmin's list (``LINK_KINDS``).
    For the combined dry run, which counts them against the merge."""
    found: dict[str, str] = {}
    for content, (_index, how) in zip(analysis.contents, analysis.links, strict=True):
        if not content.facts.sha256 or content.facts.read == "no_samples":
            continue  # not stored (``_stored_contents``)
        found[content.facts.sha256] = (LINK_KIND_FIRST if how in FIRST_PASS else LINK_KIND_SECOND
                                       if how == LINK_NEAR else LINK_KIND_NONE if how == NO_ENTRY
                                       else LINK_KIND_UNCLEAR)
    return found


def merge_members(analysis: Analysis) -> list[merge.Member]:
    """The export's records as the merge's rule sees them (``merge.decide``), from the folder alone: each
    activity content the real import stores (``ref``: its sha256, as ``store_file`` has it; never a
    ``no_samples`` file), with the facts the store will hold (``merge_entered.file_member``), and each entry
    that comes in as a simple workout (``ref``: ``garmin_export:<entry number>``), the second link pass's
    included. For the combined dry run of both archives (``importers.both``)."""
    source = ConnectionKind.GARMIN_EXPORT.value
    found: list[merge.Member] = []
    for content, _index in _stored_contents(analysis):
        facts = content.facts
        found.append(merge_entered.file_member(
            facts.sha256, source, fmt=facts.fmt, sha256=facts.sha256, read=facts.read == "ok",
            fit_id=facts.fit_id, span=facts.span, samples=facts.samples))
    for simple in analysis.simple:
        if simple.workout is not None:
            found.append(merge_entered.entered_member(f"{source}:{simple.entry}", source, simple.workout))
    return found
