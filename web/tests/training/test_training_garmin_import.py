"""The Garmin archive importer (importer part 3): the dry run, its compare with Strava's export, the real mode
that waits, and the refusals.

Every test runs on the made-up exports in the real layouts (``trailden_engine.testing.archives
.build_garmin_export`` and ``build_strava_export_sharing``), unpacked by the engine as ``ops/import.sh``
does. No real data, ever.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from training_helpers import import_one_for_real, run_jobs, without_row_ids

from trailden_engine.archive import unpack
from trailden_engine.load.codes import FAMILIES
from trailden_engine.testing.archives import (
    GARMIN_FITNESS,
    PERSONA,
    GarminExport,
    GarminWorkout,
    StravaSharing,
    build_garmin_export,
    build_strava_export,
    build_strava_export_sharing,
    garmin_workout_fit,
)
from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, merge_entered
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.importers import garmin, garmin_list, garmin_types, layout, strava
from trailden_web.training.importers.layout import ExportKind
from trailden_web.training.models import Activity, ImportBatch, RawFile, SourceConnection, SourceRecord

REPORT_DUMP = os.environ.get("TRAILDEN_GARMIN_REPORT_DUMP")  # a path: the dry run's text is written there
STAMP = "20311231T235959Z"
GAPS = "how far apart the starts are (pairs linked by name; then contents with no entry at their time)"
STRAVA_STAMP = "20311231T235960Z"


@dataclass(frozen=True)
class Unpacked:
    garmin: GarminExport
    folder: Path
    strava: StravaSharing
    strava_folder: Path


def _unpacked(root: Path) -> Unpacked:
    export = build_garmin_export(root / f"export_{PERSONA.first_name}_{PERSONA.email}.zip")
    sharing = build_strava_export_sharing(root / f"strava_{PERSONA.last_name}.zip", export)
    folder = root / "unpacked" / STAMP
    strava_folder = root / "unpacked" / STRAVA_STAMP
    folder.parent.mkdir()
    unpack(export.path, folder)
    unpack(sharing.path, strava_folder)
    return Unpacked(export, folder, sharing, strava_folder)


@pytest.fixture
def unpacked(tmp_path: Path) -> Unpacked:
    return _unpacked(tmp_path)


def dry_run(folder: Path, *args: str) -> str:
    out, err = io.StringIO(), io.StringIO()
    call_command("import_garmin", str(folder), "--dry-run", *args, stdout=out, stderr=err)
    assert err.getvalue() == ""
    return out.getvalue()


def real_run(folder: Path, *args: str) -> str:
    """The importer's real path for this one export (the commands import both exports together)."""
    return import_one_for_real("garmin", folder, *args)


def full_dry_run(unpacked: Unpacked) -> str:
    return dry_run(unpacked.folder, "--number", "1", "--compare", str(unpacked.strava_folder),
                   "--compare-number", "2")


@pytest.mark.django_db
def test_the_dry_run_of_the_made_up_exports(unpacked: Unpacked, athlete: Athlete) -> None:
    text = full_dry_run(unpacked)
    if REPORT_DUMP:
        Path(REPORT_DUMP).write_text(text)
    assert text.startswith("TRAILDEN GARMIN IMPORT, DRY RUN: archive #1, compared with archive #2")
    assert "Nothing was written." in text.splitlines()[0]
    assert all(len(line) <= 100 for line in text.splitlines()[1:])
    report = garmin.dry_run_report(garmin.analyse(unpacked.folder), None, number=1).to_dict()
    assert report["the export"] == {"uploaded-files folders": 2, "FIT files in them": 36,
                                    "other files in them: txt": 1, "other files in them: other": 0,
                                    "list files (summarizedActivities)": 2}
    export = unpacked.garmin
    types = report["FIT files by file_id type (each file)"]
    assert types["activity"] == export.activity_files == 17
    assert {label: types[label] for label in export.other_fit_files} == export.other_fit_files
    assert types["type 61"] == 1  # the health folder's
    assert types["(unreadable)"] == export.broken_fit_files == 1
    assert report["how their type was read"] == {"quick look: ok": 35, "quick look: truncated": 1,
                                                  "read in full for its type: fit_integrity_failed": 1}
    activity = report["activity files, read in full"]
    assert (activity["contents (each once)"], activity["groups of files with the same content"]) == (16, 1)
    assert (activity["read by the engine: ok"], activity["read by the engine: no_samples"]) == (14, 2)
    assert activity["the quick look agrees with the full decode (type, serial, time created)"] == 16
    assert activity["with the offset the watch recorded"] == 15  # all but the walk
    listed = report["Garmin's list (summarizedActivities)"]
    assert (listed["entries"], listed["layout: lists"]) == (17, 2)
    assert (listed["activityType written as: text"], listed["activityType written as: object"]) == (16, 1)
    links = report["files and entries linked"]
    assert links["linked one to one"] == 13
    assert (links["linked by: name_and_time"], links["linked by: time_only"]) == (12, 1)  # number_not_id
    assert links["not linked: conflict (the name and the time point at different entries)"] == 1
    assert links["contents with no entry"] == 2  # a file without an entry, a no_samples one without
    assert (links["entries: linked"], links["entries: unclear"], links["entries: no_file"]) == (13, 2, 2)
    assert links["entries: near_an_unlinked_file"] == 0
    assert links["time link matched in: ms"] == 13
    units = report["per linked pair: the list against the file, by unit"]
    assert units["startTimeGmt: agree_ms"] == units["duration: agree_ms"] == 13
    assert (units["elapsedDuration: agree_ms"], units["elapsedDuration: missing"]) == (12, 1)
    assert (units["movingDuration: agree_ms"], units["movingDuration: missing"]) == (12, 1)
    assert (units["distance: agree_cm"], units["distance: both_zero"]) == (11, 1)
    assert units["distance: disagree"] == 1  # the list's distance 10 % off its file's
    gaps = report[GAPS]
    assert (gaps["within 5 s"], gaps["further"], gaps["not comparable"]) == (12, 0, 0)
    assert gaps["contents with no entry at their time: nearest entry within 1 day"] == 2
    verdicts = report["the unit the counts back (the real import reads that one, or refuses)"]
    assert {key for key, value in verdicts.items() if value} == {
        "startTimeGmt: ms", "beginTimestamp: ms", "duration: ms", "elapsedDuration: ms", "movingDuration: ms",
        "distance: cm"}
    assert report["per linked pair: the family"] == {"agree": 12, "disagree": 0, "unknown_type": 1,
                                                     "missing": 0, "file_has_none": 0}
    offsets = report["the local offset (startTimeLocal - startTimeGmt)"]
    assert offsets["file with its own offset: agree"] == 11
    assert offsets["file with its own offset: disagree"] == 1
    assert offsets["file without one: list given"] == 1
    assert offsets["entry without a file: list given"] == 2
    simple = report["simple workouts from the list (no file, or a no_samples file)"]
    assert (simple["entries with no file"], simple["entries linked to a no_samples file"]) == (2, 1)
    assert simple["would come in"] == 3
    assert simple["duration (where elapsedDuration is missing): read"] == 1
    assert simple["coming in indoors"] == 2
    assert (simple["coming in, family: run"], simple["coming in, family: ride"]) == (2, 1)
    would = report["what the real import would do"]
    assert would == {"files to store (each content once)": 14,
                     "of them linked to an entry (stored with its activity id, and its name kept)": 12,
                     "of them not linked (stored without an id or a name)": 2,
                     "of them refused by the engine (stored as failed, for a later engine)": 0,
                     "no_samples files not stored": 2,
                     "of them with a linked entry (a simple workout from the list)": 1,
                     "of them without one (not imported)": 1, "simple workouts from the list": 3}
    names = report["names, after the edit form's rule"]
    assert (names["kept"], names["cleaned"], names["refused_characters"], names["empty"]) == (12, 1, 1, 1)
    assert report["against what is stored already (each content once)"] == {
        "no athlete yet: nothing stored to match against": 1}


@pytest.mark.django_db
def test_the_compare_with_strava(unpacked: Unpacked, athlete: Athlete) -> None:
    analysis = garmin.analyse(unpacked.folder)
    compared = dict(garmin.compare(analysis, strava.analyse(unpacked.strava_folder)))
    tiers = dict(compared["compare: each Garmin activity content against Strava's files"])
    assert tiers == {"contents": 16, "same_sha256": 1, "same_fit_file_id": 2,
                     "neither: one Strava candidate": 1, "neither: several Strava candidates": 1,
                     "neither: no Strava candidate": 10, "neither: not read, so no time to compare": 1}
    samples = dict(compared["compare: the no_samples files"])
    assert samples["by file_id: same"] == 1  # Strava holds the full recording of the linked one
    assert samples["by the list's time: one Strava candidate"] == 1
    assert samples["by the list's time: no linked entry that comes in"] == 1  # the one without an entry
    rows = dict(compared["compare: Strava's rows without a file against Garmin's workouts"])
    assert rows == {"overlapping a Garmin workout with a file": 1, "of them of the same family": 1,
                    "overlapping only a workout from Garmin's list": 1, "overlapping no Garmin workout": 1}
    section = "compare: Strava's files that match no Garmin file, by type (each content once)"
    unmatched = dict(compared[section])
    assert unmatched["Strava contents matched by a Garmin file"] == 6
    assert unmatched["fit.gz"] == 1  # Strava's own ride
    assert sum(unmatched[ending] for ending in strava.ENDINGS) == 1


# ------------------------------------------------------------------ writing nothing; refusing the wrong kind


def _tree(folder: Path) -> dict[str, tuple[int, int]]:
    return {str(p.relative_to(folder)): (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.rglob("*")}


def _row_counts() -> dict[str, int]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM procrastinate_jobs")
        jobs = cursor.fetchone()
    return {"raw": RawFile.objects.count(), "records": SourceRecord.objects.count(),
            "batches": ImportBatch.objects.count(), "connections": SourceConnection.objects.count(),
            "activities": Activity.objects.count(), "jobs": int(jobs[0]) if jobs else -1}


@pytest.mark.django_db
def test_the_dry_run_writes_nothing(unpacked: Unpacked, athlete: Athlete, data_dir: Path) -> None:
    before = _row_counts()
    trees = _tree(unpacked.folder), _tree(unpacked.strava_folder), _tree(data_dir)
    with CaptureQueriesContext(connection) as queries:
        full_dry_run(unpacked)
    statements = {query["sql"].lstrip().split(None, 1)[0].upper() for query in queries.captured_queries}
    assert statements == {"SELECT"}
    assert _row_counts() == before
    assert (_tree(unpacked.folder), _tree(unpacked.strava_folder), _tree(data_dir)) == trees
    assert sorted(p.name for p in unpacked.folder.parent.iterdir()) == [STAMP, STRAVA_STAMP]


@pytest.mark.django_db
def test_an_export_of_the_wrong_kind_is_refused_before_anything_is_read(
        unpacked: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def never(folder: Path) -> garmin.Analysis:  # the long reading must not start
        raise AssertionError("read")

    monkeypatch.setattr(garmin, "analyse", never)
    empty = tmp_path / "empty"
    empty.mkdir()
    cases = [((unpacked.strava_folder, "--number", "1"), "archive #1: this looks like a Strava export"),
             ((empty, "--number", "3"), "archive #3: this looks like neither a Garmin nor a Strava export"),
             ((unpacked.folder, "--compare", str(unpacked.folder), "--compare-number", "4"),
              "archive #4: this looks like a Garmin export"),
             ((unpacked.folder, "--compare", str(empty), "--compare-number", "2"),
              "archive #2: this looks like neither")]
    for (folder, *args), said in cases:
        with pytest.raises(CommandError) as raised:
            dry_run(Path(folder), *args)
        assert str(raised.value).startswith(f"import_garmin: refused: wrong_export: {said}")
    assert layout.kind_of(unpacked.folder) is ExportKind.GARMIN
    assert layout.kind_of(unpacked.strava_folder) is ExportKind.STRAVA
    (unpacked.folder / "activities.csv").write_text("x")  # Garmin's marks win
    assert layout.kind_of(unpacked.folder) is ExportKind.GARMIN
    for path in garmin_list.list_files(unpacked.folder):
        path.unlink()
    assert layout.kind_of(unpacked.folder) is ExportKind.STRAVA  # no list of workouts: not Garmin's


@pytest.mark.django_db
def test_the_command_is_the_dry_run_only_and_its_old_real_switch_is_refused(unpacked: Unpacked,
                                                                           athlete: Athlete) -> None:
    """Part 4b: one export alone is never imported for real (both go in together: ``import_both``)."""
    with pytest.raises(CommandError, match="refused: both_exports_go_in_together"):
        call_command("import_garmin", str(unpacked.folder), "--real-import-before-the-merge",
                     stdout=io.StringIO())
    with pytest.raises(CommandError):
        call_command("import_garmin", str(unpacked.folder), stdout=io.StringIO())
    assert RawFile.objects.of(athlete).count() == SourceRecord.objects.of(athlete).count() == 0


@pytest.mark.django_db
def test_without_an_athlete_the_dry_run_says_so_and_the_real_mode_refuses(unpacked: Unpacked) -> None:
    assert "no athlete yet: nothing stored to match against: 1" in dry_run(unpacked.folder)
    with pytest.raises(CommandError, match="refused: no_athlete"):
        real_run(unpacked.folder)


@pytest.mark.django_db
def test_two_athletes_need_an_id(unpacked: Unpacked, athlete: Athlete, other_athlete: Athlete) -> None:
    with pytest.raises(CommandError, match="athlete_ambiguous"):
        dry_run(unpacked.folder)
    assert "  none: 16" in dry_run(unpacked.folder, "--athlete-id", str(other_athlete.pk))


# ------------------------------------------------------------------ the real mode (held back)


def _records(athlete: Athlete) -> dict[str, SourceRecord]:
    return {r.source_id: r for r in SourceRecord.objects.of(athlete).filter(
        connection__kind=ConnectionKind.GARMIN_EXPORT.value)}


@pytest.mark.django_db
def test_the_real_mode_stores_each_content_once_with_its_id_and_name(unpacked: Unpacked,
                                                                    athlete: Athlete) -> None:
    output = real_run(unpacked.folder)
    for line in ("files_new: 14", "records_new: 12", "simple_new: 3", "no_samples_files_not_stored: 2"):
        assert line in output
    # At its end, the merge against the stored workouts, and what still waits for the worker (part 4a).
    assert output.endswith(merge_entered.audit_text(athlete.pk) + "\n")
    for line in ("primary_not_the_rules: 0", "read_files_in_no_workout: 0", "files waiting to be read: 14"):
        assert f"\n  {line}\n" in output, line
    run_jobs()
    assert dict(merge_entered.audit_lines(athlete.pk)) == {
        **dict.fromkeys(merge_entered.AUDIT_CODES, 0), "files waiting to be read": 0,
        "jobs of this athlete waiting for the worker": 0}
    batch = ImportBatch.objects.of(athlete).get()
    assert batch.connection.kind == ConnectionKind.GARMIN_EXPORT.value
    assert batch.report["received"] == 14
    export = unpacked.garmin
    ids = {key: str(value) for key, value in export.ids.items()}
    source_ids = Counter(RawFile.objects.of(athlete).values_list("source_id", flat=True))
    # Linked files carry their activity id; the two unlinked ones (no entry; a conflict) carry none. The
    # number in a file's name is never taken as an id on its own.
    assert source_ids[""] == 2
    assert {ids["run_same_bytes"], ids["number_not_id"], ids["duplicate_pair"]} <= set(source_ids)
    assert str(export.name_numbers["number_not_id"]) not in source_ids
    assert ids["conflict"] not in source_ids
    assert ids["conflict_named"] not in source_ids
    # No no_samples file is stored: their workout comes from the list.
    no_samples = [garmin_workout_fit(w) for w in export.workouts if w.file == "no_samples"]
    stored = {store_identity(data) for data in no_samples}
    assert not RawFile.objects.of(athlete).filter(sha256__in=stored).exists()
    records = _records(athlete)
    assert len(records) == 15
    assert records[ids["run_same_bytes"]].name == f"{PERSONA.first_name} in {PERSONA.city}"
    assert records[ids["run_near"]].name == f"{PERSONA.last_name} trail"  # cleaned
    assert records[ids["walk_no_offset"]].name == ""  # refused: a bidi override
    assert records[ids["missing_values"]].name == ""  # none in the list
    # The simple workouts: the list-only entries and the no_samples file's entry, in the units counted.
    for key in ("list_only", "list_only_run", "no_samples_linked"):
        record = records[ids[key]]
        assert record.raw_file_id is None
        assert record.activity_id is not None
        workout = Activity.objects.of(athlete).get(pk=record.activity_id)
        assert not workout.has_file
        assert workout.utc_offset_min is None  # the list's offset is counted, not used (part 2's model)
    spin = Activity.objects.of(athlete).get(pk=records[ids["list_only"]].activity_id)
    assert (spin.family, spin.indoor, spin.sport) == ("ride", True, "indoor_cycling")
    assert spin.elapsed_s == pytest.approx(2460.0)  # 2400 s and a minute's pause, from milliseconds
    assert spin.distance_m == pytest.approx(19200.0)  # from centimetres
    treadmill = Activity.objects.of(athlete).get(pk=records[ids["list_only_run"]].activity_id)
    assert treadmill.elapsed_s == pytest.approx(1200.0)  # no elapsedDuration: the timer time
    run_jobs()
    assert Activity.objects.of(athlete).filter(has_file=True).count() == 14


def store_identity(data: bytes) -> str:
    from trailden_web.training import store

    return store.identify(data).sha256


@pytest.mark.django_db
def test_a_second_real_import_adds_nothing(unpacked: Unpacked, athlete: Athlete) -> None:
    real_run(unpacked.folder)
    run_jobs()
    before = _row_counts()
    with CaptureQueriesContext(connection) as queries:
        output = real_run(unpacked.folder)
    for line in ("files_new: 0", "files_stored_already: 14", "records_unchanged: 12", "simple_unchanged: 3"):
        assert line in output
    writes = [q["sql"] for q in queries.captured_queries
              if q["sql"].lstrip().split(None, 1)[0].upper() in ("INSERT", "UPDATE", "DELETE")]
    assert writes == []
    assert _row_counts() == before
    assert ImportBatch.objects.of(athlete).count() == 1
    assert "records_stored_already: 15" in dry_run(unpacked.folder)


@pytest.mark.django_db
def test_a_page_shows_stravas_name_for_a_file_both_exports_hold(unpacked: Unpacked, athlete: Athlete) -> None:
    import_one_for_real("strava", unpacked.strava_folder)
    real_run(unpacked.folder)
    run_jobs()
    names = {w.name for w in activities_read.page(athlete, 0, 200).items}
    assert f"{PERSONA.first_name} on Strava" in names  # the shared file (the same bytes): Strava's name
    assert f"{PERSONA.first_name} in {PERSONA.city}" not in names
    assert "Twice" in names  # a workout only Garmin has keeps Garmin's name


def _rewrite_list(folder: Path, change: object) -> None:
    """Change every entry of Garmin's list in place: ``change(entry)`` (made-up values only)."""
    for path in garmin_list.list_files(folder):
        document = json.loads(path.read_text())
        for element in document:
            for entry in element["summarizedActivitiesExport"]:
                change(entry)  # type: ignore[operator]
        path.write_text(json.dumps(document))


@pytest.mark.django_db
def test_a_unit_the_counts_dont_back_is_never_read(unpacked: Unpacked, athlete: Athlete) -> None:
    flip = iter(range(100))

    def half_in_metres(entry: dict[str, object]) -> None:
        if next(flip) % 2 and isinstance(entry.get("distance"), float):
            entry["distance"] = entry["distance"] / 100  # type: ignore[operator]

    _rewrite_list(unpacked.folder, half_in_metres)
    report = garmin.dry_run_report(garmin.analyse(unpacked.folder), None, number=1).to_dict()
    verdicts = report["the unit the counts back (the real import reads that one, or refuses)"]
    assert verdicts["distance: none"] == 1
    simple = report["simple workouts from the list (no file, or a no_samples file)"]
    assert simple["would not come in: unit_not_confirmed"] == 3
    assert simple["distance: unit_not_confirmed"] == 3
    with pytest.raises(CommandError, match="refused: units_not_confirmed"):
        real_run(unpacked.folder)
    assert not RawFile.objects.exists()
    assert not SourceRecord.objects.exists()


@pytest.mark.django_db
def test_name_only_and_ambiguous_links(unpacked: Unpacked, athlete: Athlete) -> None:
    ids = unpacked.garmin.ids
    moved, twin = ids["run_same_bytes"], ids["number_not_id"]
    starts: dict[int, object] = {}

    def capture(entry: dict[str, object]) -> None:
        starts[entry["activityId"]] = entry["startTimeGmt"]  # type: ignore[index]

    _rewrite_list(unpacked.folder, capture)

    def change(entry: dict[str, object]) -> None:
        if entry["activityId"] == moved:  # a minute off its file: linked by its name alone
            entry["startTimeGmt"] = entry["startTimeGmt"] + 60_000  # type: ignore[operator]
        if entry["activityId"] == ids["object_type"]:  # starts with another entry's file: two at that time
            entry["startTimeGmt"] = starts[twin]

    _rewrite_list(unpacked.folder, change)
    report = garmin.dry_run_report(garmin.analyse(unpacked.folder), None, number=1).to_dict()
    links = report["files and entries linked"]
    # The two moved entries' own files: their names still say whose they are, their times no longer do.
    assert links["linked by: name_only"] == 2
    assert links["not linked: ambiguous (several candidates)"] == 1  # the file named by no activity id
    assert links["contents with several entries at their time"] == 1
    assert links["linked one to one"] == 12
    units = report["per linked pair: the list against the file, by unit"]
    assert units["startTimeGmt: disagree"] == 2  # counted by their name links
    gaps = report[GAPS]
    assert (gaps["within 1 min"], gaps["within 1 day"]) == (1, 1)


def _move_entry(unpacked: Unpacked, key: str, milliseconds: int) -> None:
    """Move one entry's start (and its other moments) by ``milliseconds`` (made-up values only)."""
    activity_id = unpacked.garmin.ids[key]

    def change(entry: dict[str, object]) -> None:
        if entry["activityId"] == activity_id:
            for name in ("startTimeGmt", "startTimeLocal", "beginTimestamp"):
                entry[name] = entry[name] + milliseconds  # type: ignore[operator]

    _rewrite_list(unpacked.folder, change)


@pytest.mark.django_db
def test_an_entry_near_an_unlinked_file_is_never_made_a_simple_workout_too(unpacked: Unpacked,
                                                                          athlete: Athlete) -> None:
    """If the links fail (a name that holds no id, a start more than a minute off its file's), the entry must
    not come in as a simple workout next to its file: that would be one workout twice."""
    late = unpacked.garmin.ids["number_not_id"]
    _move_entry(unpacked, "number_not_id", 90_000)  # 90 s: beyond the second pass's minute
    report = garmin.dry_run_report(garmin.analyse(unpacked.folder), None, number=1).to_dict()
    links = report["files and entries linked"]
    assert links["linked one to one"] == 12
    assert links["linked by: time_within_1_min"] == 0
    assert (links[garmin.SECOND_LINKED], links[garmin.SECOND_TWO], links[garmin.SECOND_NONE]) == (0, 0, 3)
    assert links["entries: near_an_unlinked_file"] == 1
    assert links["entries: no_file"] == 2  # the two list-only entries, as before
    assert report[GAPS]["contents with no entry at their time: nearest entry within 1 h"] == 1
    would = report["what the real import would do"]
    assert would["simple workouts from the list"] == 3
    assert would["files to store (each content once)"] == 14
    assert would["of them not linked (stored without an id or a name)"] == 3
    output = real_run(unpacked.folder)
    assert "simple_new: 3" in output
    assert str(late) not in _records(athlete)


@pytest.mark.django_db
def test_a_file_30_s_off_its_entry_is_linked_by_the_second_pass(unpacked: Unpacked, athlete: Athlete) -> None:
    """The second pass (importer part 4a): a file with no entry within 5 s and an entry left without a file,
    30 s apart and each the other's only candidate within a minute, are linked; the link is a link in all
    that follows (the dry run's counts, the id and the name stored with the file)."""
    late = unpacked.garmin.ids["number_not_id"]
    _move_entry(unpacked, "number_not_id", 30_000)
    report = garmin.dry_run_report(garmin.analyse(unpacked.folder), None, number=1).to_dict()
    links = report["files and entries linked"]
    assert links["linked one to one"] == 13
    assert (links["linked by: time_only"], links["linked by: time_within_1_min"]) == (0, 1)
    assert (links[garmin.SECOND_LINKED], links[garmin.SECOND_TWO], links[garmin.SECOND_NONE]) == (1, 0, 2)
    assert links["contents with no entry"] == 2  # a file without an entry, a no_samples one without
    assert links["contents with no entry at their time"] == 3  # the first pass's
    assert (links["entries: linked"], links["entries: near_an_unlinked_file"]) == (13, 0)
    units = report["per linked pair: the list against the file, by unit"]
    # 30 s off, as linked: left out of the unit check of the starts (review of part 4a, C4).
    assert units["startTimeGmt: disagree"] == 0
    assert units[f"startTimeGmt: {garmin.START_LINKED_NEAR}"] == 1
    assert units[f"beginTimestamp: {garmin.START_LINKED_NEAR}"] == 1
    would = report["what the real import would do"]
    assert would["of them linked to an entry (stored with its activity id, and its name kept)"] == 12
    assert would["simple workouts from the list"] == 3
    output = real_run(unpacked.folder)
    assert "simple_new: 3" in output
    record = _records(athlete)[str(late)]
    assert record.raw_file_id is not None
    assert record.activity_id is None
    assert record.name == "Number not id"
    assert RawFile.objects.of(athlete).get(pk=record.raw_file_id).source_id == str(late)
    run_jobs()
    assert Activity.objects.of(athlete).filter(has_file=True).count() == 14


@pytest.mark.django_db
def test_second_pass_links_never_hold_the_units_back(tmp_path: Path, athlete: Athlete) -> None:
    """Review of part 4a, C4: a pair the second pass linked is more than 5 s apart by how it was linked, so
    its start can't back a unit. Counted as ``disagree`` it would hold the verdict back: here 2 such pairs
    against 6 that agree (75 %, under the 90 % the verdict needs) would leave the list's start unconfirmed,
    and the real import refused (``units_not_confirmed``) for the simple workout that needs it."""
    workouts = (
        GarminWorkout("run_same_bytes", "running", hour=0),  # the export's personal record names it
        *(GarminWorkout(f"plain_{n}", "running", hour=3 * n) for n in range(1, 6)),
        GarminWorkout("late", "running", hour=18, name_number="other", list_shift_s=30),
        GarminWorkout("early", "running", hour=21, name_number="other", list_shift_s=-35),
        GarminWorkout("by_hand", "running", hour=24, file=""),
    )
    export = build_garmin_export(tmp_path / "garmin.zip", workouts=workouts)
    unpack(export.path, tmp_path / "unpacked")
    analysis = garmin.analyse(tmp_path / "unpacked")
    assert [how for _, how in analysis.links].count(garmin.LINK_NEAR) == 2
    units = analysis.units["startTimeGmt"]
    assert (units["agree_ms"], units["disagree"], units[garmin.START_LINKED_NEAR]) == (6, 0, 2)
    assert analysis.verdicts["startTimeGmt"] == "ms"
    assert garmin.refusal(analysis) is None
    counts = garmin.import_for_real(athlete, analysis)
    assert counts["simple_new"] == 1


@pytest.mark.django_db
def test_two_candidates_within_a_minute_link_nothing(unpacked: Unpacked, athlete: Athlete) -> None:
    ids = unpacked.garmin.ids
    starts: dict[object, int] = {}

    def capture(entry: dict[str, object]) -> None:
        starts[entry["activityId"]] = int(entry["startTimeGmt"])  # type: ignore[call-overload]

    _rewrite_list(unpacked.folder, capture)
    _move_entry(unpacked, "number_not_id", 30_000)
    # A list-only entry 40 s before the same file: two candidates within the minute.
    before = starts[ids["number_not_id"]] - 40_000
    _move_entry(unpacked, "list_only_run", before - starts[ids["list_only_run"]])
    report = garmin.dry_run_report(garmin.analyse(unpacked.folder), None, number=1).to_dict()
    links = report["files and entries linked"]
    assert links["linked one to one"] == 12
    assert (links[garmin.SECOND_LINKED], links[garmin.SECOND_TWO], links[garmin.SECOND_NONE]) == (0, 1, 2)
    assert (links["entries: near_an_unlinked_file"], links["entries: no_file"]) == (2, 1)
    assert report["what the real import would do"]["simple workouts from the list"] == 2
    output = real_run(unpacked.folder)
    assert "simple_new: 2" in output
    records = _records(athlete)
    assert str(ids["number_not_id"]) not in records
    assert str(ids["list_only_run"]) not in records


@pytest.mark.django_db
def test_the_second_pass_never_moves_a_link_of_the_first(unpacked: Unpacked, athlete: Athlete) -> None:
    """A list-only entry 20 s from a file linked within 5 s, and a file linked by its name alone (its entry
    30 s off): the second pass takes neither, in the dry run's counts and in what the real import stores."""
    ids = unpacked.garmin.ids
    starts: dict[object, int] = {}

    def capture(entry: dict[str, object]) -> None:
        starts[entry["activityId"]] = int(entry["startTimeGmt"])  # type: ignore[call-overload]

    _rewrite_list(unpacked.folder, capture)
    after = starts[ids["run_same_bytes"]] + 20_000
    _move_entry(unpacked, "list_only_run", after - starts[ids["list_only_run"]])
    _move_entry(unpacked, "object_type", 30_000)
    report = garmin.dry_run_report(garmin.analyse(unpacked.folder), None, number=1).to_dict()
    links = report["files and entries linked"]
    assert links["linked one to one"] == 13
    assert (links["linked by: name_and_time"], links["linked by: name_only"]) == (11, 1)
    assert links["linked by: time_within_1_min"] == 0
    assert (links[garmin.SECOND_LINKED], links[garmin.SECOND_TWO], links[garmin.SECOND_NONE]) == (0, 0, 2)
    assert links["entries: no_file"] == 2  # the list-only entry near the linked file stays an entry
    real_run(unpacked.folder)
    records = _records(athlete)
    for key in ("run_same_bytes", "object_type"):
        record = records[str(ids[key])]
        assert record.raw_file_id is not None
        assert RawFile.objects.of(athlete).get(pk=record.raw_file_id).source_id == str(ids[key])
    alone = records[str(ids["list_only_run"])]
    assert alone.raw_file_id is None
    assert alone.activity_id is not None  # its own simple workout


@pytest.mark.django_db
def test_a_list_file_that_does_not_read_is_counted_and_stops_the_real_mode(unpacked: Unpacked,
                                                                         athlete: Athlete) -> None:
    first = garmin_list.list_files(unpacked.folder)[0]
    first.write_text('[{"summarizedActivitiesExport": [{"activityId": NaN}]}]')
    report = garmin.dry_run_report(garmin.analyse(unpacked.folder), None, number=1).to_dict()
    assert report["Garmin's list (summarizedActivities)"]["list files refused: list_malformed"] == 1
    with pytest.raises(CommandError, match="refused: list_file_refused"):
        real_run(unpacked.folder)
    assert not RawFile.objects.exists()


# ------------------------------------------------------------------ leaks


def markers(unpacked: Unpacked) -> list[str]:
    """Everything of the archives that must never be printed or logged."""
    export = unpacked.garmin
    found = [*PERSONA.text_markers(), "quixleyball", STAMP, STRAVA_STAMP, str(unpacked.folder.parent),
             "road_biking", "trail_running", "lap_swimming", "strength_training", "indoor_cycling",
             "treadmill_running", "Made-up workout", "Weights", "Twice", "Conflict", "Named in a file",
             "Object type", "Treadmill by hand", "Number not id", "on Strava", "Own run by hand", "GENERIC"]
    found += [str(value) for value in export.ids.values()]
    found += [str(value) for value in export.name_numbers.values()]
    found += [str(round(w.start.timestamp() * 1000)) for w in export.workouts]
    found += list(unpacked.strava.ids)
    found += [name.rsplit("/", 1)[1].split(".")[0] for name in unpacked.strava.filenames if name]
    return found


def assert_clean(text: str, unpacked: Unpacked, where: str) -> None:
    for marker in markers(unpacked):
        assert marker not in text, f"a marker leaked into {where}"
    for number in PERSONA.number_markers():
        assert not re.search(rf"(?<![\d.]){number}(?![\d])", without_row_ids(text)), \
            f"a number leaked into {where}"


@pytest.mark.django_db
def test_nothing_from_the_archives_reaches_the_output_or_the_log(unpacked: Unpacked, athlete: Athlete,
                                                                caplog: pytest.LogCaptureFixture) -> None:
    """The leak test: markers in file and folder names (the e-mail address), names, ids, type words, times,
    the list's other values and the files. Not in the dry run's output (with the compare), the real mode's,
    the log at DEBUG, the stored codes or the batch's report."""
    names = [str(p.relative_to(unpacked.folder)) for p in unpacked.folder.rglob("*.fit")]
    assert any(PERSONA.email in name for name in names)  # without these, a clean output would prove nothing
    listed = "".join(path.read_text() for path in garmin_list.list_files(unpacked.folder))
    planted = (PERSONA.first_name, PERSONA.city, str(unpacked.garmin.ids["run_same_bytes"]), "quixleyball")
    for marker in planted:
        assert marker in listed
    caplog.set_level(logging.DEBUG)
    printed = full_dry_run(unpacked) + real_run(unpacked.folder)
    run_jobs()
    printed += full_dry_run(unpacked) + real_run(unpacked.folder)
    assert_clean(printed, unpacked, "the output")
    assert_clean(caplog.text, unpacked, "the log")
    codes = " ".join(RawFile.objects.of(athlete).values_list("error_code", flat=True))
    assert_clean(codes + str(ImportBatch.objects.of(athlete).get().report), unpacked, "the stored codes")


@pytest.mark.django_db
def test_an_unexpected_failure_is_a_code_and_a_class_name(unpacked: Unpacked, athlete: Athlete,
                                                          monkeypatch: pytest.MonkeyPatch,
                                                          caplog: pytest.LogCaptureFixture) -> None:
    def broken(folder: Path) -> garmin.Analysis:
        raise RuntimeError(f"{PERSONA.email} {folder}")

    monkeypatch.setattr(garmin, "analyse", broken)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(CommandError) as raised:
        dry_run(unpacked.folder)
    assert str(raised.value) == "import_garmin: internal_error (RuntimeError)"
    assert_clean(str(raised.value) + caplog.text, unpacked, "the error")


@pytest.mark.django_db
def test_a_file_that_cant_be_opened_is_a_code(unpacked: Unpacked, athlete: Athlete,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    real_open = Path.open

    def failing(self: Path, *args: object, **kwargs: object) -> object:
        if self.name.endswith(".fit") and PERSONA.email in self.name and "8000001" in self.name:
            raise PermissionError(13, "denied", str(self))
        return real_open(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "open", failing)
    text = dry_run(unpacked.folder)
    assert "quick look: file_unreadable: 1" in text
    assert_clean(text, unpacked, "the output")


def test_a_link_never_follows_a_link(tmp_path: Path) -> None:
    root = tmp_path / "unpacked"
    export = build_garmin_export(tmp_path / "export.zip")
    unpack(export.path, root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / f"{PERSONA.email}_1.fit").write_bytes(garmin_workout_fit(export.workouts[0]))
    (root / "DI_CONNECT" / "DI-Connect-Uploaded-Files" / "linked").symlink_to(outside)
    (root / GARMIN_FITNESS / f"x{garmin_list.LIST_SUFFIX}").symlink_to(outside / f"{PERSONA.email}_1.fit")
    analysis = garmin.analyse(root)
    assert analysis.files == 36  # neither the linked folder nor the linked list file
    assert analysis.listed.files == 2


# ------------------------------------------------------------------ the parts


def test_the_types_map_to_the_engines_families() -> None:
    assert set(garmin_types.TYPE_FAMILY.values()) == set(FAMILIES)
    assert set(garmin_types.TYPE_FAMILY) >= garmin_types.INDOOR_TYPES
    assert garmin_types.family_of("Running") == "run"
    assert garmin_types.family_of("strength_training") == "strength"
    assert garmin_types.family_of(f"{PERSONA.last_name}ball") is None
    assert garmin_types.family_of("é" * 3) is None
    assert garmin_types.is_indoor("treadmill_running")
    assert not garmin_types.is_indoor("running")


@pytest.mark.parametrize(("value", "shape", "valid"), [
    (7391800001, "number", True), ("7391800001", "text_digits", True), ("07391", "other", False),
    (True, "other", False), (0, "other", False), (1.5, "other", False), (10**19, "other", False),
    (None, "other", False),
])
def test_an_activity_id_is_read_strictly(value: object, shape: str, valid: bool) -> None:
    entry = garmin_list.read_entry({"activityId": value})
    assert entry.id_shape == shape
    assert (entry.activity_id is not None) == valid
    assert garmin_list.read_entry({}).id_shape == "missing"


def test_the_list_keys_are_read_by_type() -> None:
    entry = garmin_list.read_entry({"activityId": 1, "name": 5, "activityType": {"typeKey": "running"},
                                    "startTimeGmt": True, "duration": None, "distance": 10,
                                    "movingDuration": "9"})
    assert (entry.type_key, entry.type_shape) == ("running", "object")
    assert (entry.codes["name"], entry.name) == (garmin_list.KeyCode.WRONG_TYPE, "")
    assert entry.codes["startTimeGmt"] is garmin_list.KeyCode.WRONG_TYPE
    assert entry.codes["duration"] is garmin_list.KeyCode.NULL
    assert entry.codes["movingDuration"] is garmin_list.KeyCode.WRONG_TYPE
    assert entry.codes["elapsedDuration"] is garmin_list.KeyCode.MISSING
    assert entry.numbers == {"distance": 10.0}
    other = garmin_list.read_entry({"activityType": {"typeId": 1}})
    assert (other.type_shape, other.codes["activityType"]) == ("other", garmin_list.KeyCode.WRONG_TYPE)


@pytest.mark.parametrize(("content", "code"), [
    (b"\xff\xfe[", "list_not_utf8"), (b"[" * 100_000, "list_too_deep"), (b"[1, NaN]", "list_malformed"),
    (b"{", "list_malformed"),
])
def test_a_list_file_that_doesnt_read_is_a_code(tmp_path: Path, content: bytes, code: str) -> None:
    fitness = tmp_path / GARMIN_FITNESS
    fitness.mkdir(parents=True)
    (fitness / f"{PERSONA.email}_0{garmin_list.LIST_SUFFIX}").write_bytes(content)
    found = garmin_list.read_list(tmp_path)
    assert (found.files, dict(found.refused), found.entries) == (1, {code: 1}, [])


def test_the_unit_verdict() -> None:
    units = garmin.TIME_UNITS
    assert garmin.verdict(Counter({"agree_ms": 9, "disagree": 1}), units) == "ms"
    assert garmin.verdict(Counter({"agree_ms": 8, "disagree": 2}), units) is None  # under 90 %
    assert garmin.verdict(Counter({"agree_ms": 4}), units) is None  # too few pairs
    assert garmin.verdict(Counter({"agree_s": 6, "missing": 50, "too_short": 9}), units) == "s"
    assert garmin.verdict(Counter({"agree_cm": 3, "agree_m": 3}), garmin.DISTANCE_UNITS) is None


def test_a_strava_export_is_not_read_as_garmins(tmp_path: Path) -> None:
    export = build_strava_export(tmp_path / "strava.zip")
    unpack(export.path, tmp_path / "unpacked")
    assert layout.kind_of(tmp_path / "unpacked") is ExportKind.STRAVA
    assert layout.refusal(2, ExportKind.STRAVA) == "wrong_export: archive #2: this looks like a Strava export"


# ------------------------------------------------------------------ the second link pass, on made-up facts

T = 1_900_000_000.0  # a made-up start (epoch seconds)


def linked(contents: list[tuple[float, tuple[str, ...]]],
           entries: list[tuple[str, float]], empty: tuple[int, ...] = ()) -> garmin.Analysis:
    """Made-up contents (their start, the numbers in their files' names) and list entries (an activity id, a
    start), linked as the importer links them. ``empty``: the contents without samples."""
    analysis = garmin.Analysis(ExportKind.GARMIN)
    for place, (start, numbers) in enumerate(contents):
        read = "no_samples" if place in empty else "ok"
        facts = garmin.ActivityFacts(f"{place:064x}", read, None, None, None, (5, start))
        analysis.contents.append(garmin.Content([], facts, set(numbers)))
    analysis.listed.entries = [garmin_list.ListEntry(
        activity_id=activity_id, id_shape="number", name="", name_code=garmin_list.KeyCode.MISSING,
        type_key="running", type_shape="text", numbers={"startTimeGmt": start * 1000},
        codes={key: garmin_list.KeyCode.MISSING for key in garmin_list.READ_KEYS})
        for activity_id, start in entries]
    analysis.linkable = garmin._linkable(analysis.listed.entries)
    garmin._link(analysis)
    return analysis


def second_pass(analysis: garmin.Analysis) -> tuple[int, int, int]:
    return tuple(analysis.link_counts[label] for label in garmin.SECOND_PASS)  # type: ignore[return-value]


@pytest.mark.parametrize(("apart", "links"), [(30.0, True), (-30.0, True), (60.0, True), (-60.0, True),
                                               (60.5, False), (5.5, True)])
def test_the_second_pass_links_one_to_one_within_a_minute(apart: float, links: bool) -> None:
    analysis = linked([(T, ())], [("11", T + apart)])
    if links:
        assert analysis.links == [(0, garmin.LINK_NEAR)]
        assert analysis.entry_state == ["linked"]
        assert second_pass(analysis) == (1, 0, 0)
    else:
        assert analysis.links == [(None, garmin.NO_ENTRY)]
        assert analysis.entry_state == [garmin.NEAR_UNLINKED]
        assert second_pass(analysis) == (0, 0, 1)


def test_two_candidates_within_a_minute_link_nothing_either_way() -> None:
    # One content, two entries within the minute.
    analysis = linked([(T, ())], [("11", T + 20), ("12", T - 40)])
    assert analysis.links == [(None, garmin.NO_ENTRY)]
    assert analysis.entry_state == [garmin.NEAR_UNLINKED, garmin.NEAR_UNLINKED]
    assert second_pass(analysis) == (0, 1, 0)
    # One entry, two contents within the minute.
    analysis = linked([(T, ()), (T + 50, ())], [("11", T + 25)])
    assert analysis.links == [(None, garmin.NO_ENTRY)] * 2
    assert second_pass(analysis) == (0, 2, 0)


def test_a_file_without_samples_hides_no_entry_near_it() -> None:
    """Final check, reviewer 2's S4: such a file isn't stored, so an entry it kept out was in neither."""
    contents: list[tuple[float, tuple[str, ...]]] = [(T, ()), (T + 9000, ())]
    analysis = linked(contents, [("11", T + 90), ("12", T + 9090)], empty=(1,))
    assert analysis.links == [(None, garmin.NO_ENTRY)] * 2
    assert analysis.entry_state == [garmin.NEAR_UNLINKED, "no_file"]


def test_a_link_of_the_first_pass_is_never_moved_by_the_second() -> None:
    # The entry 4.5 s from its file is linked; a file 5.5 s from that entry finds no entry left for it.
    analysis = linked([(T, ()), (T + 10, ())], [("11", T + 4.5)])
    assert analysis.links == [(0, garmin.LINK_TIME), (None, garmin.NO_ENTRY)]
    assert second_pass(analysis) == (0, 0, 1)
    # A file linked by its name keeps that link, though an entry left over is 20 s from it.
    analysis = linked([(T, ("11",))], [("11", T + 3000), ("12", T + 20)])
    assert analysis.links == [(0, garmin.LINK_NAME)]
    assert analysis.entry_state == ["linked", "no_file"]
    assert second_pass(analysis) == (0, 0, 0)


@pytest.mark.parametrize("case", ["conflict", "ambiguous", "unclear entry", "id repeated"])
def test_the_second_pass_takes_only_what_the_first_found_nothing_for(case: str) -> None:
    if case == "conflict":  # its name says one entry, its time another: never a second-pass link
        analysis = linked([(T, ("11",))], [("11", T + 3000), ("12", T + 2), ("13", T + 30)])
        assert analysis.links == [(None, garmin.CONFLICT)]
    elif case == "ambiguous":  # two entries within 5 s: no link, and none in the second pass
        analysis = linked([(T, ())], [("11", T + 1), ("12", T - 2), ("13", T + 30)])
        assert analysis.links == [(None, garmin.AMBIGUOUS)]
    elif case == "unclear entry":  # two files within 5 s of one entry: it is never a second-pass candidate
        analysis = linked([(T, ()), (T + 3, ()), (T + 50, ())], [("11", T + 1)])
        assert analysis.links == [(None, garmin.AMBIGUOUS), (None, garmin.AMBIGUOUS), (None, garmin.NO_ENTRY)]
        assert analysis.entry_state == ["unclear"]
    else:  # an id two entries have: no link of either pass
        analysis = linked([(T, ())], [("11", T + 30), ("11", T + 3000)])
        assert analysis.links == [(None, garmin.NO_ENTRY)]
        assert analysis.entry_state == ["id_repeated", "id_repeated"]
    assert analysis.link_counts[garmin.SECOND_LINKED] == 0
