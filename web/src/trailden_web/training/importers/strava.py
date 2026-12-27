"""The Strava archive importer, part 1: a **dry run** that writes nothing, and the real mode (built, tested,
and held back until the Garmin importer and the merge exist: Ákos, 8 Dec).

It reads a folder the engine unpacked the export into (``ops/import.sh``: ``trailden-engine unpack`` in the
inventory's sandbox, then this as the app user). Nothing in the folder is trusted:

- ``activities.csv`` is read by ``strava_csv`` (header by name, places checked, size caps);
- a row's ``Filename`` is never opened as a path: it must have the shape ``activities/<digits>.<fit|gpx|tcx>``
  (``.gz`` or not), and is looked up by its last part in a listing of the ``activities`` folder (regular files
  only, no links); that listing also gives the files no row names;
- every file the rows name is read once, through the engine's loader (size limits, gzip) and readers.

**What comes in** (Ákos, 8 Dec): for a row with a file, its file (through ``store.store_file``, with the
Strava activity id as the source id) and Strava's **name**, kept as the source's (``SourceRecord``), never as
his own edit. The numbers come from the file. A row **without a file** (entered by hand, part 2) comes in as a
simple workout (``training.entered``): its type, start, elapsed and moving time, distance (the second
Distance column, in metres: never the first, whose unit varies), climbing (Elevation Gain) and Strava's
rating, each as it reads cleanly (a number that doesn't is left empty and counted, never guessed), with
Strava's name. It needs a valid id of its own, a date that reads, a type Strava has, and a moving or elapsed
time over 0; a row without one of those is counted by its code and not imported.

**The same content twice** (one recording uploaded twice): the file is stored once, with the **smallest**
Strava activity id of the rows that name it as its source id; each row keeps its own record and name, and a
page shows the name of the record with the smallest id that has one (``activities_read``). The order of the
CSV doesn't change either; the order of imports doesn't change the name a page shows (a file another import
stored first keeps that import's source id).

**The merge** (part 4a, ``training.merge``): the import notes that Strava's export holds each file's content
(``FileOrigin``: ``store.store_file`` for a new file, ``merge_store.add_origins`` for one stored already, once
the records are written); with each new origin the same transaction saves the job that **settles** that file
(``merge_store.settle``: the rule is asked again for its group, now that it has one more source), so an
import killed after its origins still has its settle step, and importing again needs none. A row without a
file whose workout Garmin's list holds too (``merge.TIER_ENTERED_PAIR``) joins that simple workout instead of
making a second one (``merge_entered.keep_entered``). ``merge_members`` gives the export's records as the
rule's facts, without the database, for the combined dry run.

**Idempotent:** a second import of the same archive finds every file stored (by sha256) and every record as it
is: it opens no batch and writes nothing. A later export with a renamed workout updates the source's name. A
workout without a file keeps the numbers of its first import (a later export changes its name only: the merge,
part 3, decides what a source may change). An id whose entry already holds a file is never given a workout
without one, nor the other way round (each counted).

Only counts and fixed words leave this module: no name, date, id, type word, file name or path, in the report,
an error or a log line.
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from trailden_engine.diagnosis import diagnose
from trailden_engine.errors import EngineError
from trailden_engine.load.codes import FAMILIES
from trailden_engine.loading import MAX_INPUT_BYTES, load_bytes
from trailden_engine.model import SourceFormat
from trailden_engine.pipeline import read_loaded
from trailden_engine.readers import xmlsafe
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import batches, locks, merge, merge_entered, merge_store, store
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.importers import strava_csv
from trailden_web.training.importers.compare import WorkoutSpan, span_of
from trailden_web.training.importers.strava_csv import DateCode, Flag, HeaderCheck, NumberCode
from trailden_web.training.importers.strava_types import family_of, is_e_bike, is_indoor
from trailden_web.training.models import RawFile, SourceConnection, SourceRecord
from trailden_web.training.names import CheckedName, NameCheck, checked_source_name

LOGGER = logging.getLogger("trailden_web.training")

ACTIVITIES_CSV = "activities.csv"
ACTIVITIES_DIR = "activities"
ROUTES_DIR = "routes"
ROUTES_CSV = "routes.csv"
_FILENAME = re.compile("activities/([0-9]{1,20}[.](fit|gpx|tcx)([.]gz)?)")
_ENDING = re.compile("[0-9]{1,20}[.]((fit|gpx|tcx)([.]gz)?)")
ENDINGS = ("fit", "fit.gz", "gpx", "gpx.gz", "tcx", "tcx.gz")
_CHUNK = 1000  # ids per query

# The file states of a row.
NO_FILE = "no_file"  # the Filename cell is empty: entered by hand
FILE_FOUND = "found"
FILE_MISSING = "missing"  # the shape is right, but no such file in the archive
FILE_UNEXPECTED = "unexpected_name"  # not activities/<digits>.<fit|gpx|tcx>[.gz]

# Why a row without a file would not come in (part 2), in this order.
NOT_IN_ID = "id_not_valid"
NOT_IN_ID_REPEATED = "id_repeated"  # another row has the same id
NOT_IN_DATE = "date_not_read"  # missing, of an unknown shape, or not a real time
NOT_IN_TYPE = "type_not_mapped"  # missing, or a type Strava has not
NOT_IN_TIME = "no_time"  # neither a moving nor an elapsed time over 0 that reads
NOT_IN = (NOT_IN_ID, NOT_IN_ID_REPEATED, NOT_IN_DATE, NOT_IN_TYPE, NOT_IN_TIME)
NUMBER_CODES = tuple(code.value for code in NumberCode)
RATING_CODES = ("present", "empty", "invalid")


class ImportRefused(Exception):
    """The import can't run. ``code`` is a fixed word, safe to print."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class FileFacts:
    """One activity file a row names, as the engine sees it."""

    ending: str  # "fit.gz", "gpx", ...
    sha256: str  # as ``store.store_file`` will have it; "" when the file couldn't be read at all
    read: str  # "ok", or the engine's code (the loader's, or the reader's)
    damage: str | None  # the XML diagnosis of an ``xml_malformed`` file
    read_without_prefix: str | None  # the engine's verdict on it without its prefix ("ok" or a code)
    fit_id: tuple[int, float] | None  # (serial number, time created as epoch seconds) of a FIT activity
    # Read past white space or a BOM before its XML declaration (a TCX: Strava's quirk, read since part 2).
    past_prefix: bool = False
    # What the engine read of it, for the compare with Garmin's export (part 3); None: it didn't read.
    summary: WorkoutSpan | None = None
    # The format the store records (``store.identify``: what the loader reads the bytes as, never the file's
    # name), and how many samples the engine read (the combined dry run, part 4a; None: it didn't read).
    fmt: str = ""
    samples: int | None = None


@dataclass(frozen=True)
class EnteredFacts:
    """What a row without a file comes in with (part 2), cell by cell, and the workout it makes (None: it
    would not come in, ``not_in`` says why)."""

    elapsed_16: NumberCode  # the second Elapsed Time
    elapsed_6: NumberCode | None  # the first one: read only when the second is missing
    moving: NumberCode
    distance: NumberCode  # the second Distance (metres); the first is never read
    climb: NumberCode  # Elevation Gain
    rating: str  # "present", "empty" or "invalid"
    not_in: str | None  # None: it would come in; else one of ``NOT_IN``
    workout: EnteredWorkout | None


@dataclass(frozen=True)
class RowFacts:
    source_id: str | None  # the Strava activity id, when it is a valid one
    id_repeated: bool  # another row has the same id
    date: DateCode
    type_state: str  # "mapped", "unknown", "missing"
    family: str | None
    file_state: str
    relative: str | None  # "activities/<name>" of a found file
    name: CheckedName
    name_present: bool
    perceived: str  # strava_csv.perceived_exertion
    pairs: dict[str, str]  # strava_csv.pair_outcome, by pair
    commute_shapes: tuple[Flag, Flag]
    entered: EnteredFacts | None = None  # a row without a file (part 2); None for a row naming a file
    e_bike: bool = False  # the list calls it an e-bike ride; its file often says "cycling"

    @property
    def importable(self) -> bool:
        """A row whose file the real import stores (part 1)."""
        return self.source_id is not None and not self.id_repeated and self.file_state == FILE_FOUND

    @property
    def importable_entered(self) -> bool:
        """A row without a file the real import makes a workout of (part 2)."""
        return self.entered is not None and self.entered.workout is not None


@dataclass
class Analysis:
    header: HeaderCheck
    misshaped: int
    blank: int
    rows: list[RowFacts]
    files: dict[str, FileFacts]  # by "activities/<name>": the found files the rows name
    paths: dict[str, Path]  # the same keys: where each is
    unreferenced: Counter[str] = field(default_factory=Counter)  # by ending ("other": another name)
    route_files: Counter[str] = field(default_factory=Counter)  # by ending
    route_rows: int | None = None  # data rows of routes.csv (None: no such file)


# ------------------------------------------------------------------ reading the folder


def _listing(folder: Path) -> dict[str, Path]:
    """The regular files directly in ``folder`` (no links, no folders), by name. Empty when there is no such
    folder."""
    try:
        if folder.is_symlink() or not folder.is_dir():
            return {}
        with os.scandir(folder) as entries:
            return {entry.name: Path(entry.path) for entry in entries if entry.is_file(follow_symlinks=False)}
    except OSError as exc:
        raise ImportRefused("folder_unreadable") from exc


def _file_facts(path: Path, ending: str) -> FileFacts:
    try:
        if path.stat().st_size > MAX_INPUT_BYTES:
            return FileFacts(ending, "", "file_too_large", None, None, None)
        data = path.read_bytes()
    except OSError:
        return FileFacts(ending, "", "file_unreadable", None, None, None)
    found = store.identify(data)  # the sha256 and the format store_file will use, also for refused bytes
    if found.refused:
        return FileFacts(ending, found.sha256, found.refused, None, None, None, fmt=found.fmt)
    loaded = load_bytes(data)
    past_prefix = loaded.format is SourceFormat.TCX and xmlsafe.refused_prefix(loaded.data) is not None
    try:
        activity = read_loaded(loaded)
    except EngineError as error:
        if error.code.value != "xml_malformed":
            return FileFacts(ending, found.sha256, error.code.value, None, None, None, fmt=found.fmt)
        diagnosis = diagnose(loaded)
        return FileFacts(ending, found.sha256, error.code.value, diagnosis.damage.value,
                         diagnosis.read_without_prefix, None, fmt=found.fmt)
    identity = activity.identity
    fit_id = None
    if identity.format is SourceFormat.FIT and identity.serial_number and identity.time_created is not None:
        fit_id = (identity.serial_number, identity.time_created.timestamp())
    return FileFacts(ending, found.sha256, "ok", None, None, fit_id, past_prefix=past_prefix,
                     summary=span_of(activity), fmt=found.fmt, samples=activity.summary.sample_count)


def _entered_facts(cells: dict[str, str], source_id: str | None, repeated: bool, moment: datetime | None,
                   family: str | None) -> EnteredFacts:
    """What a row without a file comes in with: each number read by ``strava_csv.entered_number`` (left
    empty when it doesn't read cleanly), and whether the row makes a workout at all (the module's text)."""
    elapsed_16, from_16 = strava_csv.entered_number(cells.get("elapsed_time_2", ""), strava_csv.MAX_SECONDS)
    elapsed_6: NumberCode | None = None
    elapsed = from_16
    if elapsed_16 is NumberCode.MISSING:  # the first copy only when the second is missing (whole seconds)
        elapsed_6, elapsed = strava_csv.entered_number(cells.get("elapsed_time_1", ""),
                                                       strava_csv.MAX_SECONDS)
    moving_code, moving = strava_csv.entered_number(cells.get("moving_time", ""), strava_csv.MAX_SECONDS)
    distance_code, distance = strava_csv.entered_number(cells.get("distance_2", ""), strava_csv.MAX_METRES)
    climb_code, climb = strava_csv.entered_number(cells.get("elevation_gain", ""),
                                                  strava_csv.MAX_CLIMB_METRES)
    rating_code, rating = strava_csv.rating(cells.get("perceived_exertion", ""))
    not_in: str | None = None
    if source_id is None:
        not_in = NOT_IN_ID
    elif repeated:
        not_in = NOT_IN_ID_REPEATED
    elif moment is None:
        not_in = NOT_IN_DATE
    elif family is None:
        not_in = NOT_IN_TYPE
    elif not any(value is not None and value > 0 for value in (elapsed, moving)):
        not_in = NOT_IN_TIME
    workout = None
    if not_in is None and moment is not None and family is not None:
        activity_type = cells.get("type", "").strip()
        workout = EnteredWorkout(start=moment, family=family, sport=activity_type or None,
                                 indoor=is_indoor(activity_type), elapsed_s=elapsed, moving_s=moving,
                                 distance_m=distance, climb_m=climb, rating=rating)
    return EnteredFacts(elapsed_16, elapsed_6, moving_code, distance_code, climb_code, rating_code, not_in,
                        workout)


def _row_facts(cells: dict[str, str], repeated: set[str], listing: dict[str, Path]) -> RowFacts:
    raw_id = cells.get("activity_id", "")
    source_id = raw_id if strava_csv.valid_id(raw_id) else None
    date_code, moment = strava_csv.parse_date(cells.get("date", ""))
    activity_type = cells.get("type", "")
    family = family_of(activity_type) if activity_type else None
    type_state = "missing" if not activity_type else "mapped" if family is not None else "unknown"
    filename = cells.get("filename", "")
    relative = None
    if not filename:
        file_state = NO_FILE
    else:
        shape = _FILENAME.fullmatch(filename)
        if shape is None:
            file_state = FILE_UNEXPECTED
        elif shape.group(1) in listing:
            file_state, relative = FILE_FOUND, f"{ACTIVITIES_DIR}/{shape.group(1)}"
        else:
            file_state = FILE_MISSING
    pairs = {pair: strava_csv.pair_outcome(pair, cells.get(first, ""), cells.get(second, ""))
             for pair, first, second in strava_csv.PAIRS}
    name_text = cells.get("name", "")
    id_repeated = source_id is not None and source_id in repeated
    return RowFacts(
        source_id=source_id, id_repeated=id_repeated, date=date_code,
        type_state=type_state, family=family, file_state=file_state, relative=relative,
        name=checked_source_name(name_text), name_present=bool(name_text),
        perceived=strava_csv.perceived_exertion(cells.get("perceived_exertion", "")), pairs=pairs,
        commute_shapes=(strava_csv.flag(cells.get("commute_1", ""))[0],
                        strava_csv.flag(cells.get("commute_2", ""))[0]),
        entered=(_entered_facts(cells, source_id, id_repeated, moment, family) if file_state == NO_FILE
                 else None),
        e_bike=is_e_bike(activity_type))


def _routes(folder: Path) -> tuple[Counter[str], int | None]:
    """The route files by ending, and the data rows of routes.csv (None: it isn't there or can't be read)."""
    files: Counter[str] = Counter()
    for name in _listing(folder / ROUTES_DIR):
        ending = name.rpartition(".")[2].lower() if "." in name else ""
        files[ending if ending in ENDINGS else "other"] += 1
    try:
        rows = strava_csv.count_rows(folder / ROUTES_CSV)
    except strava_csv.CsvRefused:
        return files, None
    return files, rows


def analyse(folder: Path) -> Analysis:
    """Everything the dry run and the real import need, read from the folder (no database). Raises
    ``ImportRefused`` (``folder_missing``, ``folder_unreadable``, or a ``strava_csv.CsvRefused`` code). A
    column that is missing reads as empty in every row: the dry run says which, the real mode refuses."""
    if folder.is_symlink() or not folder.is_dir():
        raise ImportRefused("folder_missing")
    try:
        table = strava_csv.read_activities(folder / ACTIVITIES_CSV)
    except strava_csv.CsvRefused as refused:
        raise ImportRefused(refused.code) from refused
    listing = _listing(folder / ACTIVITIES_DIR)
    ids = Counter(cells.get("activity_id", "") for cells in table.rows
                  if strava_csv.valid_id(cells.get("activity_id", "")))
    repeated = {source_id for source_id, count in ids.items() if count > 1}
    rows = [_row_facts(cells, repeated, listing) for cells in table.rows]
    analysis = Analysis(table.header, table.misshaped, table.blank, rows, {}, {})
    for relative in sorted({row.relative for row in rows if row.relative is not None}):
        name = relative.split("/", 1)[1]
        ending = _ENDING.fullmatch(name)
        analysis.paths[relative] = listing[name]
        analysis.files[relative] = _file_facts(listing[name], ending.group(1) if ending else "other")
    named = {relative.split("/", 1)[1] for relative in analysis.files}
    for name in listing:
        if name not in named:
            ending = _ENDING.fullmatch(name)
            analysis.unreferenced[ending.group(1) if ending else "other"] += 1
    analysis.route_files, analysis.route_rows = _routes(folder)
    return analysis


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


def _stored_fit_ids(athlete_id: int, serials: Iterable[int]) -> set[tuple[int, float]]:
    found: set[tuple[int, float]] = set()
    numbers = sorted(set(serials))
    for start in range(0, len(numbers), _CHUNK):
        rows = (RawFile.objects.of(athlete_id)
                .filter(fit_serial_number__in=numbers[start:start + _CHUNK], fit_time_created__isnull=False)
                .values_list("fit_serial_number", "fit_time_created"))
        found.update((serial, created.timestamp()) for serial, created in rows
                     if serial is not None and isinstance(created, datetime))
    return found


def match_stored(athlete_id: int, analysis: Analysis) -> dict[str, int]:
    """How each file's content (once per content) would match what the athlete has stored: the same sha256,
    else the same FIT file_id (serial number and time created), else none. The fuzzy tier comes with the
    merge. Plus how many of the rows' records are stored already."""
    contents: dict[str, FileFacts] = {}
    for facts in analysis.files.values():
        if facts.sha256:
            contents.setdefault(facts.sha256, facts)
    hashes = _stored_hashes(athlete_id, contents)
    fit_ids = _stored_fit_ids(athlete_id, (f.fit_id[0] for f in contents.values() if f.fit_id is not None))
    counts = {"same_sha256": 0, "same_fit_file_id": 0, "none": 0, "not_read": 0}
    for sha256, facts in contents.items():
        if sha256 in hashes:
            counts["same_sha256"] += 1
        elif facts.fit_id is not None and facts.fit_id in fit_ids:
            counts["same_fit_file_id"] += 1
        else:
            counts["none"] += 1
    counts["not_read"] = sum(1 for facts in analysis.files.values() if not facts.sha256)
    ids = [row.source_id for row in analysis.rows if row.source_id is not None]
    counts["records_stored_already"] = sum(
        SourceRecord.objects.of(athlete_id).filter(connection__kind=ConnectionKind.STRAVA_ARCHIVE.value,
                                                   source_id__in=chunk).count()
        for chunk in _chunks(ids))
    return counts


# ------------------------------------------------------------------ the report


@dataclass(frozen=True)
class Report:
    """Counts under fixed words only, in sections. ``to_text`` is what the command prints."""

    title: str
    sections: tuple[tuple[str, tuple[tuple[str, int], ...]], ...]

    def to_dict(self) -> dict[str, dict[str, int]]:
        return {title: dict(lines) for title, lines in self.sections}

    def to_text(self) -> str:
        out = [self.title, ""]
        for title, lines in self.sections:
            out.append(title)
            out.extend(f"  {label}: {value}" for label, value in lines)
            out.append("")
        return "\n".join(out)


def _counted(counter: Counter[str], order: Iterable[str]) -> tuple[tuple[str, int], ...]:
    """Every key of ``order`` (0 when absent), then any other key the counter has, sorted."""
    fixed = list(order)
    return (*((key, counter.get(key, 0)) for key in fixed),
            *sorted((key, value) for key, value in counter.items() if key not in fixed))


def _entered_lines(rows: list[RowFacts]) -> tuple[tuple[str, int], ...]:
    """The dry run's counts for the rows without a file (part 2): how many come in and why the others don't;
    per column used, read, missing or unreadable (by code); the ratings; and of those that come in, which time
    counts, the families, indoors and the distance."""
    without = [row for row in rows if row.entered is not None]
    facts = [row.entered for row in without if row.entered is not None]
    coming = [found.workout for found in facts if found.workout is not None]
    lines: list[tuple[str, int]] = [("rows without a file", len(facts)), ("would come in", len(coming))]
    refused = Counter(found.not_in for found in facts if found.not_in)
    lines.extend((f"would not come in: {code}", value) for code, value in _counted(refused, NOT_IN))
    lines.extend((f"Activity Date: {code}", value) for code, value in _counted(
        Counter(row.date.value for row in without), (code.value for code in DateCode)))
    lines.extend((f"Activity Type: {state}", value) for state, value in _counted(
        Counter(row.type_state for row in without), ("mapped", "unknown", "missing")))
    columns = (("Elapsed Time (16)", [found.elapsed_16 for found in facts]),
               ("Elapsed Time (6, where 16 is missing)",
                [found.elapsed_6 for found in facts if found.elapsed_6 is not None]),
               ("Moving Time (17)", [found.moving for found in facts]),
               ("Distance (18, metres)", [found.distance for found in facts]),
               ("Elevation Gain (21)", [found.climb for found in facts]))
    for label, codes in columns:
        lines.extend((f"{label}: {code}", value)
                     for code, value in _counted(Counter(code.value for code in codes), NUMBER_CODES))
    lines.extend((f"Perceived Exertion: {code}", value)
                 for code, value in _counted(Counter(found.rating for found in facts), RATING_CODES))
    lines.extend([
        ("coming in with a rating (load from it)", sum(w.rating is not None for w in coming)),
        ("coming in without one (load from the time alone)", sum(w.rating is None for w in coming)),
        ("coming in without a moving time: the elapsed time counts",
         sum(not (w.moving_s is not None and w.moving_s > 0) for w in coming)),
        ("coming in with a distance from column 18", sum(w.distance_m is not None for w in coming)),
        ("coming in without a distance", sum(w.distance_m is None for w in coming)),
        ("coming in indoors (a virtual type)", sum(w.indoor for w in coming))])
    lines.extend((f"coming in, family: {family}", value)
                 for family, value in _counted(Counter(w.family for w in coming), FAMILIES))
    return tuple(lines)


def dry_run_report(analysis: Analysis, matched: dict[str, int] | None, *, number: int) -> Report:
    """The dry run's report. ``matched``: ``match_stored``'s counts; None when there is no athlete yet."""
    rows = analysis.rows
    header = analysis.header
    csv_lines = [("columns in the header", header.width), ("columns read", len(strava_csv.COLUMNS)),
                 ("columns read at their known place", len(strava_csv.COLUMNS) - len(header.moved)
                  - len(header.missing)),
                 ("columns read at another place", len(header.moved)),
                 ("columns read that are missing", len(header.missing)),
                 ("repeated names that are not there twice", len(header.count_unexpected)),
                 *((f"moved: {key}", 1) for key in header.moved),
                 *((f"missing: {key}", 1) for key in header.missing),
                 *((f"not there twice: {key}", 1) for key in header.count_unexpected),
                 ("rows (without the header)", len(rows)),
                 ("rows of another width (skipped)", analysis.misshaped),
                 ("blank lines", analysis.blank)]
    with_file = [row for row in rows if row.file_state != NO_FILE]
    id_lines = [("rows with a file", len(with_file)), ("rows without a file", len(rows) - len(with_file)),
                ("activity id valid", sum(row.source_id is not None for row in rows)),
                ("activity id not valid", sum(row.source_id is None for row in rows)),
                ("rows whose activity id another row has too", sum(row.id_repeated for row in rows)),
                ("rows the real import would store, with a file", sum(row.importable for row in rows)),
                ("rows the real import would store, without a file", sum(row.importable_entered
                                                                          for row in rows))]
    states = Counter(row.file_state for row in with_file)
    file_lines = [("rows naming a file", len(with_file)), ("found", states[FILE_FOUND]),
                  ("missing from the archive", states[FILE_MISSING]),
                  ("name of an unexpected shape", states[FILE_UNEXPECTED]),
                  ("files found (each once)", len(analysis.files)),
                  ("rows naming a file another row names too",
                   len([r for r in rows if r.relative is not None])
                   - len({r.relative for r in rows if r.relative is not None})),
                  # The store records the format the loader reads the bytes as (the merge ranks by it).
                  ("files whose bytes are another format than their name says",
                   sum(1 for facts in analysis.files.values()
                       if facts.fmt and facts.fmt != facts.ending.split(".")[0]))]
    unreferenced = _counted(analysis.unreferenced, ENDINGS)
    route_lines = [*((f"route files: {key}", value)
                     for key, value in _counted(analysis.route_files, ("gpx",))),
                   ("routes.csv rows (without the header)", analysis.route_rows or 0),
                   ("routes.csv there", int(analysis.route_rows is not None))]
    read_lines: list[tuple[str, int]] = []
    diagnosis_lines: list[tuple[str, int]] = []
    for ending in (*ENDINGS, "other"):
        group = [facts for facts in analysis.files.values() if facts.ending == ending]
        if not group:
            continue
        read_lines.append((f"{ending}: files", len(group)))
        read_lines.extend((f"{ending}: {code}", value) for code, value in _counted(
            Counter(facts.read for facts in group), ("ok",)))
        if ending.startswith("tcx"):
            read_lines.append((f"{ending}: read past white space before the declaration",
                               sum(facts.read == "ok" and facts.past_prefix for facts in group)))
        damaged = [facts for facts in group if facts.damage is not None]
        diagnosis_lines.extend((f"{ending}: {damage}", value) for damage, value in _counted(
            Counter(facts.damage or "" for facts in damaged), ()))
        diagnosis_lines.extend((f"{ending}: without the prefix it reads: {code}", value) for code, value in
                               _counted(Counter(facts.read_without_prefix for facts in damaged
                                                if facts.read_without_prefix is not None), ()))
    dates = _counted(Counter(row.date.value for row in rows), (code.value for code in DateCode))
    types = _counted(Counter(row.type_state for row in rows), ("mapped", "unknown", "missing"))
    pair_lines: list[tuple[str, int]] = []
    for pair, _, _ in strava_csv.PAIRS:
        outcomes = Counter(row.pairs[pair] for row in rows)
        order = (("agree_km", "agree_miles", "agree_metres", "both_zero") if pair == "distance"
                 else ("agree",)) + ("disagree", "missing", "unreadable", "unreadable_comma")
        pair_lines.extend((f"{pair}: {key}", value) for key, value in _counted(outcomes, order))
    for copy in (0, 1):
        shapes = Counter(row.commute_shapes[copy].value for row in rows)
        pair_lines.extend((f"commute, copy {copy + 1}, written as: {key}", value)
                          for key, value in _counted(shapes, (flag.value for flag in Flag)))
    found_rows = [row for row in rows if row.file_state == FILE_FOUND]
    name_lines = [("rows with a found file", len(found_rows)),
                  ("names present", sum(row.name_present for row in found_rows)),
                  *_counted(Counter(row.name.check.value for row in found_rows),
                            (check.value for check in NameCheck))]
    entered_lines = _entered_lines(rows)
    perceived = [("rows with one", sum(row.perceived == "present" for row in rows)),
                 ("of them without a file", sum(row.perceived == "present" and row.file_state == NO_FILE
                                                for row in rows)),
                 ("not a rating from 1 to 10", sum(row.perceived == "invalid" for row in rows))]
    contents = Counter(facts.sha256 for facts in analysis.files.values() if facts.sha256)
    duplicate_lines = [("groups of files with the same content", sum(1 for n in contents.values() if n > 1)),
                       ("extra copies", sum(n - 1 for n in contents.values() if n > 1))]
    if matched is None:
        match_lines: tuple[tuple[str, int], ...] = (("no athlete yet: nothing stored to match against", 1),)
    else:
        match_lines = tuple(matched.items())
    sections = (
        ("activities.csv", tuple(csv_lines)),
        ("rows", tuple(id_lines)),
        ("activity files the rows name", tuple(file_lines)),
        ("activity files no row names, by type", unreferenced),
        ("routes (planned, not workouts: not imported)", tuple(route_lines)),
        ("read by the engine, per file type (each file once)", tuple(read_lines)),
        ("files refused as xml_malformed, diagnosis", tuple(diagnosis_lines)),
        ("Activity Date", dates),
        ("Activity Type", types),
        ("repeated columns, first copy against second", tuple(pair_lines)),
        ("names (rows with a found file), after the edit form's rule", tuple(name_lines)),
        ("rows without a file (entered by hand): simple workouts", entered_lines),
        ("perceived exertion", tuple(perceived)),
        ("the same content in this archive", tuple(duplicate_lines)),
        ("against what is stored already (each content once)", match_lines),
    )
    return Report(f"TRAILDEN STRAVA IMPORT, DRY RUN: archive #{number}, engine {ENGINE_VERSION}. "
                  "Nothing was written.", sections)


# ------------------------------------------------------------------ the real import (held back)


def _winner_key(source_id: str) -> tuple[int, str]:
    """Strava ids are whole numbers without leading zeros: by length, then text, is by number."""
    return len(source_id), source_id


@dataclass(frozen=True)
class _Item:
    """A row the real import stores: its id, its file, the file's content, the name to keep and whether the
    list calls it an e-bike ride."""

    source_id: str
    relative: str
    sha256: str
    name: str
    e_bike: bool


def _items(analysis: Analysis) -> list[_Item]:
    items = []
    for row in analysis.rows:
        if row.importable and row.source_id is not None and row.relative is not None:
            sha256 = analysis.files[row.relative].sha256
            if sha256:  # a file that couldn't be read at all is not stored (counted by the dry run)
                items.append(_Item(row.source_id, row.relative, sha256, row.name.stored, row.e_bike))
    return items


def _held(athlete_id: int, ids: Iterable[str]) -> tuple[set[str], set[str]]:
    """Of these Strava ids, the ones whose entry holds a file already, and the ones whose entry holds a
    workout without a file (reads only)."""
    with_file: set[str] = set()
    without: set[str] = set()
    for chunk in _chunks(ids):
        rows = (SourceRecord.objects.of(athlete_id)
                .filter(connection__kind=ConnectionKind.STRAVA_ARCHIVE.value, source_id__in=chunk)
                .values_list("source_id", "raw_file_id", "activity_id"))
        for source_id, raw_file_id, activity_id in rows:
            if raw_file_id is not None:
                with_file.add(source_id)
            elif activity_id is not None:
                without.add(source_id)
    return with_file, without


def refusal(analysis: Analysis) -> str | None:
    """Why the real import would be refused before it writes anything (``ImportRefused``'s fixed code:
    ``layout_changed``, the export's layout is not the one the import was built for), or None. Asked by the
    real import and by the combined dry run (``both``), so the two can't say different things."""
    return None if analysis.header.usable_for_real else "layout_changed"


def import_for_real(athlete: Athlete, analysis: Analysis) -> dict[str, int]:
    """Store the files the rows name and keep each row's id and name (``SourceRecord``), and make the
    workouts of the rows without a file (part 2, ``training.entered``). Runs only on the layout it was built
    for. Returns counts."""
    refused = refusal(analysis)
    if refused is not None:
        raise ImportRefused(refused)
    candidates = _items(analysis)
    entered_rows = [row for row in analysis.rows if row.importable_entered and row.source_id is not None]
    held_file, held_entered = _held(athlete.pk, [*(item.source_id for item in candidates),
                                                 *(row.source_id or "" for row in entered_rows)])
    # An id whose entry holds a workout without a file keeps it (a later export with a file for it is the
    # merge's: part 3), and the other way round.
    items = [item for item in candidates if item.source_id not in held_entered]
    entered_rows = [row for row in entered_rows if row.source_id not in held_file]
    by_content: dict[str, list[_Item]] = {}
    for item in items:
        by_content.setdefault(item.sha256, []).append(item)
    stored = _stored_hashes(athlete.pk, by_content)
    already = sorted(stored.values())
    counts = Counter({"files_new": 0, "files_refused_kept": 0, "files_stored_already": 0, "records_new": 0,
                      "records_updated": 0, "records_unchanged": 0,
                      "files_held_by_a_workout_without_a_file": len(candidates) - len(items),
                      "files_stored_already_new_to_this_source": 0,
                      "entered_new": 0, "entered_joined": 0, "entered_renamed": 0, "entered_unchanged": 0,
                      "entered_held_by_a_file": sum(1 for row in analysis.rows if row.importable_entered
                                                    and row.source_id in held_file)})
    counts["files_stored_already"] = sum(1 for sha256 in by_content if sha256 in stored)
    winners = sorted((min(group, key=lambda item: _winner_key(item.source_id))
                      for sha256, group in by_content.items() if sha256 not in stored),
                     key=lambda item: _winner_key(item.source_id))
    if winners:
        batch = batches.open_batch(athlete, ConnectionKind.STRAVA_ARCHIVE)
        try:
            for winner in winners:
                data = analysis.paths[winner.relative].read_bytes()
                if store.identify(data).sha256 != winner.sha256:
                    raise ImportRefused("file_changed")  # since the folder was read
                outcome = store.store_file(athlete, data, batch, source_id=winner.source_id)
                stored[winner.sha256] = outcome.raw_file_id
                counts["files_refused_kept" if outcome.result == "refused" else "files_new"] += 1
        finally:
            batches.close_batch(athlete, batch)
    _keep_records(athlete, items, stored, counts)
    # The merge: Strava's export holds these stored files too, once the records are written. The settle job of
    # each is saved with its origin (``add_origins``): the worker asks the rule again for its group.
    noted = merge_store.add_origins(athlete, ConnectionKind.STRAVA_ARCHIVE, already)
    counts["files_stored_already_new_to_this_source"] = len(noted)
    _keep_entered(athlete, entered_rows, counts)
    LOGGER.info("strava import: %s new files, %s records new, %s updated, %s workouts without a file new",
                counts["files_new"], counts["records_new"], counts["records_updated"], counts["entered_new"])
    return dict(counts)


def _keep_records(athlete: Athlete, items: list[_Item], stored: dict[str, int], counts: Counter[str]) -> None:
    with transaction.atomic():
        connection, _ = SourceConnection.objects.of(athlete).get_or_create(
            athlete=athlete, kind=ConnectionKind.STRAVA_ARCHIVE.value)
        current: dict[str, SourceRecord] = {}
        for chunk in _chunks(item.source_id for item in items):
            current.update((record.source_id, record) for record in SourceRecord.objects.of(athlete)
                           .filter(connection=connection, source_id__in=chunk).select_for_update())
        now = timezone.now()
        for item in items:
            raw_file_id = stored[item.sha256]
            record = current.get(item.source_id)
            if record is None:
                SourceRecord.objects.create(athlete=athlete, connection=connection, source_id=item.source_id,
                                            raw_file_id=raw_file_id, name=item.name, e_bike=item.e_bike,
                                            created_at=now, updated_at=now)
                counts["records_new"] += 1
            elif (record.raw_file_id != raw_file_id or record.name != item.name
                  or record.e_bike != item.e_bike or record.perceived_exertion is not None):
                record.raw_file_id = raw_file_id
                record.name = item.name
                record.e_bike = item.e_bike
                # An entry with a file keeps its name only: a rating kept from a workout without a file (since
                # deleted) goes.
                record.perceived_exertion = None
                record.updated_at = now
                record.save(update_fields=["raw_file", "name", "e_bike", "perceived_exertion",
                                           "updated_at"])
                counts["records_updated"] += 1
            else:
                counts["records_unchanged"] += 1


def _keep_entered(athlete: Athlete, rows: list[RowFacts], counts: Counter[str]) -> None:
    """The workouts of the rows without a file (part 2), in one transaction under the athlete's lock: a new id
    makes its workout, or joins the simple workout Garmin's list made of the same session
    (``merge_entered.keep_entered``: the rule is asked over all the new rows at once); a known one is left as
    it is, but for the source's name (a later export with a renamed workout). A second import writes
    nothing."""
    if not rows:
        return
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        connection, _ = SourceConnection.objects.of(athlete).get_or_create(
            athlete=athlete, kind=ConnectionKind.STRAVA_ARCHIVE.value)
        current: dict[str, SourceRecord] = {}
        for chunk in _chunks(row.source_id or "" for row in rows):
            current.update((record.source_id, record) for record in SourceRecord.objects.of(athlete)
                           .filter(connection=connection, source_id__in=chunk).select_for_update())
        now = timezone.now()
        new: list[merge_entered.EnteredItem] = []
        for row in rows:
            facts = row.entered
            if row.source_id is None or facts is None or facts.workout is None:
                continue  # pragma: no cover - only such rows are given
            record = current.get(row.source_id)
            if record is None or (record.raw_file_id is None and record.activity_id is None):
                new.append(merge_entered.EnteredItem(row.source_id, row.name.stored, facts.workout, record))
            elif record.raw_file_id is not None:
                counts["entered_held_by_a_file"] += 1  # stored meanwhile (``_held`` read before the lock)
            elif record.name != row.name.stored:
                record.name = row.name.stored
                record.updated_at = now
                record.save(update_fields=["name", "updated_at"])
                counts["entered_renamed"] += 1
            else:
                counts["entered_unchanged"] += 1
        if new:
            made = merge_entered.keep_entered(connection, new)
            counts["entered_new"] += made["new"]
            counts["entered_joined"] += made["joined"]
            for key in ("unpaired", "merged", merge.NEEDS_MERGE):
                if made[key]:
                    counts[f"entered_{key}"] += made[key]


# ------------------------------------------------------------------ the merge's facts (no database)


def merge_members(analysis: Analysis) -> list[merge.Member]:
    """The export's records as the merge's rule sees them (``merge.decide``), from the folder alone: each
    content the real import stores, once (``ref``: its sha256, as ``store_file`` has it), with the facts the
    store will hold (``merge_entered.file_member``: the format the loader reads, not the file's name), and
    each row without a file that comes in (``ref``: ``strava_archive:<row number>``). For the combined dry
    run of both archives (``importers.both``): its numbers are then what the import does."""
    source = ConnectionKind.STRAVA_ARCHIVE.value
    members: dict[str, merge.Member] = {}
    for item in _items(analysis):
        facts = analysis.files[item.relative]
        if item.sha256 in members:
            continue
        members[item.sha256] = merge_entered.file_member(
            item.sha256, source, fmt=facts.fmt, sha256=item.sha256, read=facts.read == "ok",
            fit_id=facts.fit_id, span=facts.summary, samples=facts.samples)
    found = list(members.values())
    for number, row in enumerate(analysis.rows):
        workout = row.entered.workout if row.entered is not None else None
        if workout is not None:
            found.append(merge_entered.entered_member(f"{source}:{number}", source, workout))
    return found
