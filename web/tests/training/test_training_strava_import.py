"""The Strava archive importer (part 1): the dry run, the real mode that waits, where the source's name lives.

Every test runs on the made-up export in the real layout (``trailden_engine.testing.archives
.build_strava_export``), unpacked by the engine as ``ops/import.sh`` does. No real data, ever.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from pydantic import ValidationError
from training_helpers import import_one_for_real, run_jobs, store_all, without_row_ids

from trailden_engine.archive import unpack
from trailden_engine.load.codes import FAMILIES
from trailden_engine.testing.archives import (
    PERSONA,
    STRAVA_ACTIVITIES_HEADER,
    StravaExport,
    build_strava_export,
)
from trailden_engine.testing.synth import Leg, Scenario, to_fit
from trailden_web.api import schemas
from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, merge_entered, names, processing
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.importers import strava, strava_csv, strava_types
from trailden_web.training.models import Activity, ImportBatch, RawFile, SourceConnection, SourceRecord

REPORT_DUMP = os.environ.get("TRAILDEN_STRAVA_REPORT_DUMP")  # a path: the dry run's text is written there
STAMP = "20311231T235959Z"
START = datetime(2031, 7, 15, 6, 0, tzinfo=UTC)  # the made-up export's start (archives._START)


@dataclass(frozen=True)
class Unpacked:
    export: StravaExport
    folder: Path


def _unpacked(root: Path) -> Unpacked:
    export = build_strava_export(root / "export_Zorbald_Quixley.zip")
    folder = root / "unpacked" / STAMP
    folder.parent.mkdir()
    unpack(export.path, folder)
    return Unpacked(export, folder)


@pytest.fixture
def unpacked(tmp_path: Path) -> Unpacked:
    return _unpacked(tmp_path)


def dry_run(folder: Path, *args: str) -> str:
    out, err = io.StringIO(), io.StringIO()
    call_command("import_strava", str(folder), "--dry-run", *args, stdout=out, stderr=err)
    assert err.getvalue() == ""
    return out.getvalue()


def real_run(folder: Path, *args: str) -> str:
    """The importer's real path for this one export (the commands import both exports together)."""
    return import_one_for_real("strava", folder, *args)


def markers(unpacked: Unpacked) -> list[str]:
    """Everything of the archive that must never be printed or logged."""
    found = [*PERSONA.text_markers(), *unpacked.export.ids, STAMP, str(unpacked.folder.parent),
             "Made-up workout", "Odd file name", "Bom first", "Tempo", "ball", "Jul 15", "15.07.",
             "2031-07-15", "Weight Training", "E-Bike", "Jul 1", "Jul 2", "Pool session", "Tcx newlines",
             "Nordic Ski", "Rowing", "Yoga", "Virtual Run", "lots", "5,000"]
    found += [name.rsplit("/", 1)[1].split(".")[0] for name in unpacked.export.filenames if name]
    found += [name.rsplit("/", 1)[1].split(".")[0] for name in unpacked.export.unreferenced]
    return found


def assert_clean(text: str, unpacked: Unpacked, where: str) -> None:
    for marker in markers(unpacked):
        assert marker not in text, f"a marker leaked into {where}"
    for number in PERSONA.number_markers():
        assert not re.search(rf"(?<![\d.]){number}(?![\d])", without_row_ids(text)), \
            f"a number leaked into {where}"


def rewrite_csv(folder: Path, change: object) -> None:
    """Change activities.csv in place: ``change(rows)`` gets the rows (header first) and returns new ones."""
    path = folder / "activities.csv"
    rows = list(csv.reader(io.StringIO(path.read_text(), newline="")))
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(change(rows))  # type: ignore[operator]
    path.write_text(out.getvalue())


# ------------------------------------------------------------------ the dry run


@pytest.mark.django_db
def test_the_dry_run_of_the_made_up_export(unpacked: Unpacked, athlete: Athlete) -> None:
    text = dry_run(unpacked.folder, "--number", "2")
    if REPORT_DUMP:
        Path(REPORT_DUMP).write_text(text)
    assert text.startswith("TRAILDEN STRAVA IMPORT, DRY RUN: archive #2")
    assert "Nothing was written." in text.splitlines()[0]
    assert all(len(line) <= 100 for line in text.splitlines())
    report = strava.dry_run_report(strava.analyse(unpacked.folder),
                                   strava.match_stored(athlete.pk, strava.analyse(unpacked.folder)),
                                   number=2).to_dict()
    assert report["activities.csv"]["columns in the header"] == 104
    assert report["activities.csv"]["columns read"] == 18  # part 2: Moving Time and Elevation Gain too
    assert report["activities.csv"]["columns read at their known place"] == 18
    assert report["activities.csv"]["rows (without the header)"] == 35
    assert report["rows"] == {"rows with a file": 18, "rows without a file": 17, "activity id valid": 35,
                              "activity id not valid": 0, "rows whose activity id another row has too": 0,
                              "rows the real import would store, with a file": 16,
                              "rows the real import would store, without a file": 13}
    assert report["activity files the rows name"] == {
        "rows naming a file": 18, "found": 16, "missing from the archive": 1,
        "name of an unexpected shape": 1, "files found (each once)": 16,
        "rows naming a file another row names too": 0,
        "files whose bytes are another format than their name says": 0}
    assert report["activity files no row names, by type"] == {"fit": 0, "fit.gz": 1, "gpx": 1, "gpx.gz": 0,
                                                              "tcx": 0, "tcx.gz": 0}
    assert report["routes (planned, not workouts: not imported)"] == {
        "route files: gpx": 2, "routes.csv rows (without the header)": 2, "routes.csv there": 1}
    # Part 2: the TCX files with white space or a BOM before the declaration read; the damaged one doesn't.
    assert report["read by the engine, per file type (each file once)"] == {
        "fit: files": 1, "fit: ok": 1, "fit.gz: files": 8, "fit.gz: ok": 8, "gpx: files": 1, "gpx: ok": 1,
        "gpx.gz: files": 2, "gpx.gz: ok": 1, "gpx.gz: no_samples": 1, "tcx: files": 2, "tcx: ok": 2,
        "tcx: read past white space before the declaration": 2, "tcx.gz: files": 2, "tcx.gz: ok": 1,
        "tcx.gz: xml_malformed": 1, "tcx.gz: read past white space before the declaration": 1}
    assert report["files refused as xml_malformed, diagnosis"] == {"tcx.gz: other_damage": 1}
    assert report["Activity Date"] == {"english": 31, "english_narrow_space": 1, "iso": 1, "missing": 1,
                                       "unknown_shape": 1, "invalid": 0}
    assert report["Activity Type"] == {"mapped": 33, "unknown": 2, "missing": 0}
    pairs = report["repeated columns, first copy against second"]
    elapsed = (pairs["elapsed_time: agree"], pairs["elapsed_time: disagree"], pairs["elapsed_time: missing"])
    assert elapsed == (31, 1, 3)
    for pair in ("max_heart_rate", "relative_effort", "commute"):
        assert (pairs[f"{pair}: agree"], pairs[f"{pair}: disagree"], pairs[f"{pair}: missing"]) == (33, 1, 1)
    distance = (pairs["distance: agree_km"], pairs["distance: agree_miles"], pairs["distance: disagree"],
                pairs["distance: both_zero"], pairs["distance: unreadable_comma"], pairs["distance: missing"])
    assert distance == (28, 1, 1, 1, 2, 2)
    assert pairs["commute, copy 1, written as: true_false"] == 34
    assert pairs["commute, copy 2, written as: zero_one"] == 34
    assert report["names (rows with a found file), after the edit form's rule"] == {
        "rows with a found file": 16, "names present": 15, "empty": 1, "kept": 10, "cleaned": 2,
        "refused_too_long": 1, "refused_characters": 2}
    assert report["perceived exertion"] == {"rows with one": 7, "of them without a file": 6,
                                            "not a rating from 1 to 10": 1}
    assert report["rows without a file (entered by hand): simple workouts"]["would come in"] == 13
    assert report["the same content in this archive"] == {"groups of files with the same content": 1,
                                                          "extra copies": 1}
    assert report["against what is stored already (each content once)"] == {
        "same_sha256": 0, "same_fit_file_id": 0, "none": 15, "not_read": 0, "records_stored_already": 0}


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
    store_all(athlete, (unpacked.folder / unpacked.export.filenames[1]).read_bytes())  # something stored
    before, folder_before, data_before = _row_counts(), _tree(unpacked.folder), _tree(data_dir)
    with CaptureQueriesContext(connection) as queries:
        dry_run(unpacked.folder)
    statements = [query["sql"].lstrip().split(None, 1)[0].upper() for query in queries.captured_queries]
    assert statements
    assert set(statements) == {"SELECT"}, set(statements)
    assert _row_counts() == before
    assert _tree(unpacked.folder) == folder_before  # not a byte, not a file, not a time stamp
    assert _tree(data_dir) == data_before
    assert not list(unpacked.folder.parent.glob(f"{STAMP}.*"))  # no report file saved next to it


@pytest.mark.django_db
def test_the_dry_run_tells_how_each_file_matches_what_is_stored(unpacked: Unpacked, athlete: Athlete) -> None:
    # The first row's file as it is (the second row naming the same content too), and a recording of the
    # second row's watch and start (ten minutes after the first) with other samples: the same FIT file_id,
    # another sha256.
    first = (unpacked.folder / unpacked.export.filenames[0]).read_bytes()
    other = to_fit(Scenario((Leg(60, 2.0, heart_rate=120),), "running", start=START.replace(minute=10),
                            origin=(PERSONA.latitude, PERSONA.longitude), serial_number=PERSONA.serial))
    store_all(athlete, first, other)
    run_jobs()
    assert RawFile.objects.of(athlete).filter(fit_serial_number=PERSONA.serial).count() == 2
    matched = strava.match_stored(athlete.pk, strava.analyse(unpacked.folder))
    assert matched == {"same_sha256": 1, "same_fit_file_id": 1, "none": 13, "not_read": 0,
                       "records_stored_already": 0}


@pytest.mark.django_db
def test_without_an_athlete_the_dry_run_says_so_and_the_real_mode_refuses(unpacked: Unpacked) -> None:
    assert "no athlete yet: nothing stored to match against: 1" in dry_run(unpacked.folder)
    with pytest.raises(CommandError, match="refused: no_athlete"):
        real_run(unpacked.folder)


@pytest.mark.django_db
def test_two_athletes_need_an_id(unpacked: Unpacked, athlete: Athlete, other_athlete: Athlete) -> None:
    with pytest.raises(CommandError, match="athlete_ambiguous"):
        dry_run(unpacked.folder)
    assert "none: 15" in dry_run(unpacked.folder, "--athlete-id", str(other_athlete.pk))
    with pytest.raises(CommandError, match="no_such_athlete"):
        dry_run(unpacked.folder, "--athlete-id", "999999")


# ------------------------------------------------------------------ the real mode


def _by_id(unpacked: Unpacked, index: int) -> str:
    return unpacked.export.ids[index]


@pytest.mark.django_db
def test_the_real_mode_stores_each_file_once_and_keeps_every_name(unpacked: Unpacked,
                                                                   athlete: Athlete) -> None:
    output = real_run(unpacked.folder)
    assert "files_new: 15" in output
    assert "records_new: 16" in output
    assert "entered_new: 13" in output  # the rows without a file (part 2: test_training_entered.py)
    # At its end, the merge against the stored workouts, and what still waits for the worker (part 4a).
    assert output.endswith(merge_entered.audit_text(athlete.pk) + "\n")
    for line in ("two_existing_workouts: 0", "read_files_in_no_workout: 0", "files waiting to be read: 15"):
        assert f"\n  {line}\n" in output, line
    batch = ImportBatch.objects.of(athlete).get()
    assert batch.connection.kind == ConnectionKind.STRAVA_ARCHIVE.value
    assert batch.report["received"] == 15
    raw_ids = set(RawFile.objects.of(athlete).values_list("source_id", flat=True))
    # The duplicate pair (rows 1 and 9): stored once, under the smaller Strava id.
    assert _by_id(unpacked, 0) in raw_ids
    assert _by_id(unpacked, 8) not in raw_ids
    records = {r.source_id: r for r in SourceRecord.objects.of(athlete).filter(activity__isnull=True)}
    assert len(records) == 16
    assert records[_by_id(unpacked, 0)].raw_file_id == records[_by_id(unpacked, 8)].raw_file_id
    assert records[_by_id(unpacked, 0)].name == f"{PERSONA.first_name} in {PERSONA.city}"
    assert records[_by_id(unpacked, 1)].name == f"{PERSONA.last_name} ride"  # cleaned
    assert records[_by_id(unpacked, 3)].name == ""  # refused: a bidi override
    assert records[_by_id(unpacked, 11)].name == ""  # refused: too long
    assert records[_by_id(unpacked, 15)].name == ""  # nothing in it shows
    assert _by_id(unpacked, 2) not in records  # no file: a workout of its own (part 2)
    assert _by_id(unpacked, 10) not in records  # its file is missing
    assert _by_id(unpacked, 18) not in records  # an odd file name


@pytest.mark.django_db
def test_a_second_import_of_the_same_archive_adds_nothing(unpacked: Unpacked, athlete: Athlete) -> None:
    real_run(unpacked.folder)
    run_jobs()
    before = _row_counts()
    with CaptureQueriesContext(connection) as queries:
        output = real_run(unpacked.folder)
    assert "files_new: 0" in output
    assert "records_unchanged: 16" in output
    assert "entered_unchanged: 13" in output
    assert _row_counts() == before
    writes = [q["sql"] for q in queries.captured_queries
              if q["sql"].lstrip().split(None, 1)[0].upper() in ("INSERT", "UPDATE", "DELETE")]
    assert writes == []
    assert ImportBatch.objects.of(athlete).count() == 1


@pytest.mark.django_db
def test_a_renamed_workout_in_a_later_export_updates_the_source_name_only(unpacked: Unpacked,
                                                                         athlete: Athlete) -> None:
    real_run(unpacked.folder)
    rewrite_csv(unpacked.folder,
                lambda rows: [rows[0], [*rows[1][:2], "Later name", *rows[1][3:]], *rows[2:]])
    assert "records_updated: 1" in real_run(unpacked.folder)
    assert SourceRecord.objects.of(athlete).get(source_id=_by_id(unpacked, 0)).name == "Later name"


@pytest.mark.django_db
@pytest.mark.parametrize("word", ["E-Bike Ride", "EBikeRide", "E-Mountain Bike Ride"])
def test_a_ride_the_list_calls_an_e_bike_ride_is_kept_as_one(unpacked: Unpacked, athlete: Athlete,
                                                             word: str) -> None:
    """Its file often says "cycling" (progress: a motor's help is nothing to compare). A list read before the
    app knew it is put right by the next import, and the other way round."""
    real_run(unpacked.folder)
    records = SourceRecord.objects.of(athlete).filter(raw_file__isnull=False)
    before = set(records.filter(e_bike=True).values_list("source_id", flat=True))
    changed = _by_id(unpacked, 1)
    assert changed not in before
    old: list[str] = []

    def call(name: str) -> None:
        def change(rows: list[list[str]]) -> list[list[str]]:
            old.append(rows[2][3])
            return [*rows[:2], [*rows[2][:3], name, *rows[2][4:]], *rows[3:]]
        rewrite_csv(unpacked.folder, change)

    call(word)
    assert "records_updated: 1" in real_run(unpacked.folder)
    assert set(records.filter(e_bike=True).values_list("source_id", flat=True)) == {*before, changed}
    call(old[0])
    assert "records_updated: 1" in real_run(unpacked.folder)
    assert set(records.filter(e_bike=True).values_list("source_id", flat=True)) == before


def _shown(athlete: Athlete) -> dict[int, str]:
    return {w.id: w.name for w in activities_read.page(athlete, 0, 200).items}


def _activity_of(athlete: Athlete, source_id: str) -> Activity:
    record = SourceRecord.objects.of(athlete).get(source_id=source_id)
    return Activity.objects.of(athlete).get(sources__raw_file_id=record.raw_file_id)


@pytest.mark.django_db
def test_a_page_shows_his_own_name_first_then_the_sources(unpacked: Unpacked, athlete: Athlete) -> None:
    real_run(unpacked.folder)
    run_jobs()
    first = _activity_of(athlete, _by_id(unpacked, 0))
    second = _activity_of(athlete, _by_id(unpacked, 1))
    shown = _shown(athlete)
    # The duplicate pair shows the smaller id's name: the first row's.
    assert shown[first.pk] == f"{PERSONA.first_name} in {PERSONA.city}"
    assert shown[second.pk] == f"{PERSONA.last_name} ride"
    # His own name wins, and the edit form still shows only his own.
    processing.edit_workout(athlete.pk, second.pk, name="Mine", sport_override="", rpe=None)
    assert _shown(athlete)[second.pk] == "Mine"
    detail = activities_read.detail(athlete, first.pk)
    assert detail is not None
    assert detail.workout.name == f"{PERSONA.first_name} in {PERSONA.city}"
    assert detail.own_name == ""
    # Clearing his name shows the source's again.
    processing.edit_workout(athlete.pk, second.pk, name="", sport_override="", rpe=None)
    assert _shown(athlete)[second.pk] == f"{PERSONA.last_name} ride"


@pytest.mark.django_db
def test_whose_name_wins_does_not_depend_on_the_order_of_the_csv(tmp_path: Path, athlete: Athlete,
                                                               other_athlete: Athlete) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    first, second = _unpacked(one), _unpacked(two)
    rewrite_csv(second.folder, lambda rows: [rows[0], *reversed(rows[1:])])
    real_run(first.folder, "--athlete-id", str(athlete.pk))
    real_run(second.folder, "--athlete-id", str(other_athlete.pk))
    run_jobs()
    for who in (athlete, other_athlete):
        activity = _activity_of(who, first.export.ids[8])
        assert _shown(who)[activity.pk] == f"{PERSONA.first_name} in {PERSONA.city}"
        raw = RawFile.objects.of(who).get(pk=activity.sources.get().raw_file_id)
        assert raw.source_id == first.export.ids[0]


@pytest.mark.django_db
def test_an_empty_name_does_not_win_over_a_name(unpacked: Unpacked, athlete: Athlete) -> None:
    rewrite_csv(unpacked.folder, lambda rows: [rows[0], [*rows[1][:2], "", *rows[1][3:]], *rows[2:]])
    real_run(unpacked.folder)
    run_jobs()
    activity = _activity_of(athlete, _by_id(unpacked, 0))
    assert _shown(athlete)[activity.pk] == f"{PERSONA.last_name} copy"  # the second row of the pair


@pytest.mark.django_db
def test_a_file_another_source_stored_first_gets_the_name_but_keeps_its_source(unpacked: Unpacked,
                                                                              athlete: Athlete) -> None:
    _, outcomes = store_all(athlete, (unpacked.folder / unpacked.export.filenames[1]).read_bytes())
    output = real_run(unpacked.folder)
    assert "files_new: 14" in output
    assert "files_stored_already: 1" in output
    record = SourceRecord.objects.of(athlete).get(source_id=_by_id(unpacked, 1))
    assert record.raw_file_id == outcomes[0].raw_file_id
    assert RawFile.objects.of(athlete).get(pk=outcomes[0].raw_file_id).source_id == ""
    assert record.raw_file is not None
    assert record.raw_file.batch.connection.kind == ConnectionKind.FILE_UPLOAD.value


@pytest.mark.django_db
def test_a_moved_column_is_reported_and_stops_the_real_mode(unpacked: Unpacked, athlete: Athlete) -> None:
    # The Filename column moved to the end of the row.
    rewrite_csv(unpacked.folder, lambda rows: [[*row[:12], *row[13:], row[12]] for row in rows])
    text = dry_run(unpacked.folder)
    assert "columns read at another place: 9" in text  # Filename, and the eight after it
    assert "moved: filename: 1" in text
    assert "found: 16" in text  # still read by its name
    with pytest.raises(CommandError, match="refused: layout_changed"):
        real_run(unpacked.folder)
    assert SourceRecord.objects.of(athlete).count() == 0
    assert RawFile.objects.of(athlete).count() == 0


@pytest.mark.django_db
def test_a_missing_column_is_named_and_stops_the_real_mode(unpacked: Unpacked, athlete: Athlete) -> None:
    rewrite_csv(unpacked.folder, lambda rows: [["Aktivit\u00e4ts-ID", *rows[0][1:]], *rows[1:]])
    text = dry_run(unpacked.folder)
    assert "columns read that are missing: 1" in text
    assert "missing: activity_id: 1" in text
    assert "activity id not valid: 35" in text
    with pytest.raises(CommandError, match="refused: layout_changed"):
        real_run(unpacked.folder)
    assert RawFile.objects.of(athlete).count() == 0


@pytest.mark.django_db
def test_the_command_needs_a_mode(unpacked: Unpacked, athlete: Athlete) -> None:
    with pytest.raises(CommandError):
        call_command("import_strava", str(unpacked.folder), stdout=io.StringIO())
    with pytest.raises(CommandError):
        call_command("import_strava", str(unpacked.folder), "--dry-run", "--real-import-before-the-merge",
                     stdout=io.StringIO())
    # Part 4b: one export alone is never imported for real (both go in together: ``import_both``).
    with pytest.raises(CommandError, match="refused: both_exports_go_in_together"):
        call_command("import_strava", str(unpacked.folder), "--real-import-before-the-merge",
                     stdout=io.StringIO())
    assert RawFile.objects.of(athlete).count() == SourceRecord.objects.of(athlete).count() == 0


def _refused_at_commit(make: object) -> None:
    def write_and_check() -> None:
        with transaction.atomic():
            make()  # type: ignore[operator]
            with connection.cursor() as cursor:  # the keys are checked at the commit: now
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    with pytest.raises(IntegrityError):
        write_and_check()


@pytest.mark.django_db
def test_the_database_keeps_a_source_record_to_its_athlete_and_its_id(athlete: Athlete,
                                                                      other_athlete: Athlete) -> None:
    _, mine = store_all(athlete, to_fit(Scenario((Leg(60, 2.0),), "running", start=START)))
    _, theirs = store_all(other_athlete, to_fit(Scenario((Leg(70, 2.0),), "running", start=START)))
    my_connection = SourceConnection.objects.of(athlete).create(athlete=athlete,
                                                                kind=ConnectionKind.STRAVA_ARCHIVE.value)
    their_connection = SourceConnection.objects.of(other_athlete).create(
        athlete=other_athlete, kind=ConnectionKind.STRAVA_ARCHIVE.value)
    record = SourceRecord.objects.create(athlete=athlete, connection=my_connection, source_id="1",
                                         raw_file_id=mine[0].raw_file_id, name="x")
    # Another athlete's file or connection; an athlete moved under its parents; the same id twice; no id.
    _refused_at_commit(lambda: SourceRecord.objects.create(athlete=athlete, connection=my_connection,
                                                           source_id="2", raw_file_id=theirs[0].raw_file_id))
    _refused_at_commit(lambda: SourceRecord.objects.create(athlete=athlete, connection=their_connection,
                                                           source_id="3"))
    _refused_at_commit(lambda: SourceRecord.objects.filter(pk=record.pk).update(athlete=other_athlete))
    _refused_at_commit(lambda: SourceRecord.objects.create(athlete=athlete, connection=my_connection,
                                                           source_id="1"))
    _refused_at_commit(lambda: SourceRecord.objects.create(athlete=athlete, connection=my_connection,
                                                           source_id=""))
    # A record without a file is fine (a row entered by hand: part 2).
    SourceRecord.objects.create(athlete=athlete, connection=my_connection, source_id="4")
    assert str(record) == f"SourceRecord {record.pk}"


# ------------------------------------------------------------------ refusals and leaks


@pytest.mark.parametrize(("damage", "code"), [
    ("no_folder", "folder_missing"),
    ("no_csv", "csv_missing"),
    ("not_utf8", "csv_not_utf8"),
    ("foreign_header", "header_not_recognised"),
])
@pytest.mark.django_db
def test_a_refusal_is_a_fixed_word(unpacked: Unpacked, athlete: Athlete, damage: str, code: str) -> None:
    folder = unpacked.folder
    path = folder / "activities.csv"
    if damage == "no_folder":
        folder = folder.parent / f"{PERSONA.first_name}_missing"
    elif damage == "no_csv":
        path.unlink()
    elif damage == "not_utf8":
        path.write_bytes(path.read_bytes() + f"{PERSONA.city}".encode("utf-16"))
    else:
        rewrite_csv(folder, lambda rows: [[f"Spalte {n}" for n in range(len(rows[0]))], *rows[1:]])
    with pytest.raises(CommandError) as raised:
        dry_run(folder)
    assert str(raised.value) == f"import_strava: refused: {code}"


@pytest.mark.django_db
def test_an_unexpected_failure_is_a_code_and_a_class_name(unpacked: Unpacked, athlete: Athlete,
                                                          monkeypatch: pytest.MonkeyPatch,
                                                          caplog: pytest.LogCaptureFixture) -> None:
    def broken(folder: Path) -> strava.Analysis:
        raise RuntimeError(f"{PERSONA.first_name} {folder}")

    monkeypatch.setattr(strava, "analyse", broken)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(CommandError) as raised:
        dry_run(unpacked.folder)
    assert str(raised.value) == "import_strava: internal_error (RuntimeError)"
    assert_clean(str(raised.value) + caplog.text, unpacked, "the error")


@pytest.mark.django_db
def test_nothing_from_the_archive_reaches_the_output_or_the_log(unpacked: Unpacked, athlete: Athlete,
                                                                caplog: pytest.LogCaptureFixture) -> None:
    """The leak test: markers in names, descriptions, notes, gear, types, dates, ids, file names, file
    contents, the ZIP's and the folder's names. Not in the dry run's output, the real mode's, the log, the
    stored error codes or the batch's report."""
    text = (unpacked.folder / "activities.csv").read_text()
    for marker in (PERSONA.first_name, PERSONA.email, PERSONA.gear[0], f"{PERSONA.last_name}ball", "Jul 15",
                   unpacked.export.ids[0]):
        assert marker in text  # without these, a clean output would prove nothing
    caplog.set_level(logging.DEBUG)
    printed = dry_run(unpacked.folder) + real_run(unpacked.folder)
    run_jobs()
    printed += dry_run(unpacked.folder) + real_run(unpacked.folder)
    assert_clean(printed, unpacked, "the output")
    assert_clean(caplog.text, unpacked, "the log")
    codes = " ".join(RawFile.objects.of(athlete).values_list("error_code", flat=True))
    assert_clean(codes + str(ImportBatch.objects.of(athlete).get().report), unpacked, "the stored codes")


@pytest.mark.django_db
def test_a_file_name_is_never_followed_out_of_the_listing(unpacked: Unpacked, athlete: Athlete,
                                                          tmp_path: Path) -> None:
    outside = tmp_path / "outside.fit"
    outside.write_bytes((unpacked.folder / unpacked.export.filenames[0]).read_bytes())
    (unpacked.folder / "activities" / "9999999999.fit").symlink_to(outside)
    rewrite_csv(unpacked.folder, lambda rows: [
        rows[0], *([*row[:12], name, *row[13:]] for row, name in zip(rows[1:4], [
            "activities/9999999999.fit", "activities/../../outside.fit", "/etc/passwd"], strict=True)),
        *rows[4:]])
    report = strava.dry_run_report(strava.analyse(unpacked.folder), None, number=1).to_dict()
    files = report["activity files the rows name"]
    assert files["missing from the archive"] == 2  # the link is not in the listing; nor the old missing one
    assert files["name of an unexpected shape"] == 3


# ------------------------------------------------------------------ the parts


@pytest.mark.parametrize("text", [
    "", "Ride", "  Ride  ", "a\tb", "x" * 300, "x" * 301, "\u200b", "a\u202eb", "line\n",
    "Flag \U0001F1ED\U0001F1FA", "Run \ud83c", "\udfc3", "Run \U0001F3C3",
    "\u3164", " \u200d ", "Kör és ül",
])
def test_the_name_rule_is_the_edit_forms(text: str) -> None:
    assert schemas.WORKOUT_NAME_PATTERN is names.WORKOUT_NAME_PATTERN
    assert schemas.name_as_stored is names.name_as_stored
    checked = names.checked_source_name(text)
    try:
        form = schemas.WorkoutEditIn(name=text, sport_override=None, rpe=None)
    except ValidationError:
        assert checked.check in (names.NameCheck.REFUSED_TOO_LONG, names.NameCheck.REFUSED_CHARACTERS)
        assert checked.stored == ""
    else:
        assert checked.stored == form.name
        assert checked.check not in (names.NameCheck.REFUSED_TOO_LONG, names.NameCheck.REFUSED_CHARACTERS)


def test_the_types_map_to_the_engines_families() -> None:
    assert set(strava_types.TYPE_FAMILY.values()) <= set(FAMILIES)
    expected = {"Run": "run", "Trail Run": "run", "Ride": "ride", "Virtual Ride": "ride",
                "E-Bike Ride": "ride", "Mountain Bike Ride": "ride", "Swim": "swim", "Walk": "walk_hike",
                "Hike": "walk_hike", "Weight Training": "strength", "Yoga": "strength", "Workout": "other",
                "Stair-Stepper": "other", "HIIT": "other", "Nordic Ski": "ski", "Stand Up Paddling": "row",
                "Rock Climb": "other"}
    for written, family in expected.items():
        assert strava_types.family_of(written) == family, written
    for unknown in ("", "Quixleyball", "Rún", "R" * 100, "Futás"):
        assert strava_types.family_of(unknown) is None


@pytest.mark.parametrize(("text", "code", "moment"), [
    ("Jul 15, 2031, 6:00:00 AM", "english", datetime(2031, 7, 15, 6, tzinfo=UTC)),
    ("Jul 15, 2031, 12:30:00 AM", "english", datetime(2031, 7, 15, 0, 30, tzinfo=UTC)),
    ("Jul 15, 2031, 12:30:00 PM", "english", datetime(2031, 7, 15, 12, 30, tzinfo=UTC)),
    ("Sep 1, 2031, 1:02:03 PM", "english", datetime(2031, 9, 1, 13, 2, 3, tzinfo=UTC)),
    ("Sept 1, 2031, 1:02:03 PM", "english", datetime(2031, 9, 1, 13, 2, 3, tzinfo=UTC)),
    ("Jul 15, 2031, 6:00:00\u202fAM", "english_narrow_space", datetime(2031, 7, 15, 6, tzinfo=UTC)),
    ("2031-07-15 06:00:00", "iso", datetime(2031, 7, 15, 6, tzinfo=UTC)),
    ("Feb 30, 2031, 6:00:00 AM", "invalid", None),
    ("Jul 15, 2031, 13:00:00 PM", "invalid", None),
    ("2031-13-01 06:00:00", "invalid", None),
    ("", "missing", None),
    ("15.07.2031 06:00", "unknown_shape", None),
    ("jul 15, 2031, 6:00:00 am", "unknown_shape", None),
    ("Jul 15, 2031, 6:00:00 AM ", "unknown_shape", None),
    ("2031-07-15T06:00:00Z", "unknown_shape", None),
])
def test_activity_dates_are_read_strictly(text: str, code: str, moment: datetime | None) -> None:
    assert strava_csv.parse_date(text) == (strava_csv.DateCode(code), moment)


@pytest.mark.parametrize(("pair", "first", "second", "outcome"), [
    ("distance", "16.10", "16100.0", "agree_km"),
    ("distance", "16.10", "16104.9", "agree_km"),
    ("distance", "10.00", "16093.4", "agree_miles"),
    ("distance", "0.00", "0.0", "both_zero"),
    ("distance", "16.10", "12000.0", "disagree"),
    ("distance", "16,10", "16100.0", "unreadable_comma"),
    ("distance", "16100.0", "16100.0", "agree_metres"),
    ("distance", "16.1x", "16100.0", "unreadable"),
    ("distance", "", "16100.0", "missing"),
    ("elapsed_time", "5400", "5400.0", "agree"),
    ("elapsed_time", "5400", "5402.0", "disagree"),
    ("max_heart_rate", "182", "182.0", "agree"),
    ("commute", "false", "0.0", "agree"),
    ("commute", "true", "1.0", "agree"),
    ("commute", "true", "0.0", "disagree"),
    ("commute", "maybe", "0.0", "unreadable"),
])
def test_the_repeated_columns_are_compared(pair: str, first: str, second: str, outcome: str) -> None:
    assert strava_csv.pair_outcome(pair, first, second) == outcome


def test_the_columns_read_are_where_the_inventory_saw_them() -> None:
    for column in strava_csv.COLUMNS:
        places = [n + 1 for n, name in enumerate(STRAVA_ACTIVITIES_HEADER) if name == column.name]
        assert places[column.copy - 1] == column.place, column.key
    check = strava_csv.check_header(list(STRAVA_ACTIVITIES_HEADER))
    assert check.usable_for_real
    assert check.width == 104
