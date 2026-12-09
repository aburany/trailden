"""The dry run of both exports together (importer part 4a, second half): ``import_both``, its merge section,
its refusals, that it writes nothing and leaks nothing.

The exports are ``trailden_engine.testing.archives.build_combined_exports``: Garmin's (``combined_workouts``)
and Strava's sharing it (with ``strava_own_extras``), with every case the merge section counts. No real data,
ever. That the numbers are what the real import stores is tested in ``test_training_merge_exports.py``
(``test_the_rule_over_the_two_folders_says_what_the_import_stores``, both orders).
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_training_garmin_import import _rewrite_list
from test_training_strava_import import rewrite_csv

from trailden_engine.archive import unpack
from trailden_engine.testing.archives import (
    PERSONA,
    PLACEHOLDER_CREATED,
    CombinedExports,
    build_combined_exports,
)
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import merge, merge_entered, store
from trailden_web.training.importers import both, garmin, strava
from trailden_web.training.importers.compare import WorkoutSpan
from trailden_web.training.models import Activity, ImportBatch, RawFile, SourceConnection, SourceRecord

DUMP = os.environ.get("TRAILDEN_BOTH_REPORT_DUMP")  # a path: the dry run's text is written there
STRAVA_STAMP = "20311231T235958Z"
GARMIN_STAMP = "20311231T235959Z"


@dataclass(frozen=True)
class Unpacked:
    exports: CombinedExports
    strava: Path
    garmin: Path


@pytest.fixture
def unpacked(tmp_path: Path) -> Unpacked:
    exports = build_combined_exports(tmp_path / f"garmin_{PERSONA.email}.zip",
                                     tmp_path / f"strava_{PERSONA.last_name}.zip")
    strava_folder = tmp_path / "unpacked" / STRAVA_STAMP
    garmin_folder = tmp_path / "unpacked" / GARMIN_STAMP
    strava_folder.parent.mkdir()
    unpack(exports.strava.path, strava_folder)
    unpack(exports.garmin.path, garmin_folder)
    return Unpacked(exports, strava_folder, garmin_folder)


def dry_run(unpacked: Unpacked, *args: str, strava_folder: Path | None = None,
            garmin_folder: Path | None = None) -> str:
    out, err = io.StringIO(), io.StringIO()
    call_command("import_both", "--strava", str(strava_folder or unpacked.strava),
                 "--garmin", str(garmin_folder or unpacked.garmin), *args, stdout=out, stderr=err)
    assert err.getvalue() == ""
    return out.getvalue()


def full_dry_run(unpacked: Unpacked) -> str:
    return dry_run(unpacked, "--dry-run", "--strava-number", "2", "--garmin-number", "1")


# The merge section of the made-up exports, line by line. Garmin's export holds 28 contents the import
# stores (14 of part 3's, 14 more), 6 entries that come in as simple workouts and 2 no_samples files (not
# stored); Strava's 20 files (19 read: a FIT without samples is stored as failed) and 6 rows by hand.
MERGE = [
    "TRAILDEN BOTH IMPORTS, THE MERGE: Strava's archive #2 and Garmin's archive #1 as one. Nothing was "
    "written.",
    "the real import: would not be refused",  # each export's own check (review of part 4a, C5)
    "",
    "the merge: the rule over both exports, as if both went into an empty database",
    "  workouts: 48",
    "  workouts, alone: 37",
    "  workouts, same_bytes: 2",  # part 3's run, and the file 40 s off its entry
    "  workouts, same_file_id: 8",  # part 3's ride, and the seven copies of the combined workouts
    "  workouts, entered_pair: 1",  # Garmin's list-only spin and Strava's row by hand
    "  primary, garmin_export: fit: 28",  # every workout with a Garmin file: Garmin's copy wins
    "  primary, garmin_export: no file: 6",  # Garmin's 5 simple workouts, and the pair's
    "  primary, strava_archive: fit: 6",  # the FIT named .gpx counts as a FIT: the loader's format
    "  primary, strava_archive: gpx: 3",  # the GPX near Garmin's run, two of Garmin's hike
    "  primary, strava_archive: no file: 5",
    "  files not read by the engine (in no workout): 1",  # Strava's FIT without samples
    "  counted, not joined: file_id_same_source: 1",  # three files on one key: three workouts
    "  counted, not joined: file_id_starts_differ: 1",  # the placeholder serial and time, hours apart
    "  counted, not joined: entered_several_candidates: 0",
    "  counted, not joined: fuzzy_files_of_two_sources: 5",  # 3 GPX of part 3; Garmin's run and 2 copies
    "  counted, not joined: fuzzy_file_and_entered_of_two_sources: 2",
    "  counted, not joined: overlap_of_two_sources: 0",
    "  counted, not joined: overlap_in_one_source_files: 3",
    "  counted, not joined: overlap_in_one_source_file_and_entered: 2",
    "  counted, not joined: overlap_in_one_source_entered: 2",
    "",
    "the merge: the workouts by what they hold",
    "  in both exports, with a file: 10",  # 2 same bytes, 8 same file_id
    "  in both exports, without a file: 1",  # the simple pair
    "  only Garmin's, with a file: 18",
    "  only Garmin's, without a file: 5",
    "  only Strava's, with a file: 9",
    "  only Strava's, without a file: 5",
    "",
    "the merge: Garmin's files by how they linked to Garmin's list (each content once)",
    "  files (each content once): 28",
    "  not read by the engine (in no workout): 0",
    "  linked within 5 s, or by name (the first pass): in a workout with a Strava file: 9",
    "  linked within 5 s, or by name (the first pass): Garmin's only: 15",
    "  linked only within 1 min (the second pass): in a workout with a Strava file: 1",  # 40 s early
    "  linked only within 1 min (the second pass): Garmin's only: 1",  # 30 s late
    "  not linked: ambiguous or conflict: in a workout with a Strava file: 0",
    "  not linked: ambiguous or conflict: Garmin's only: 1",  # its name says another entry
    "  no entry: in a workout with a Strava file: 0",
    "  no entry: Garmin's only: 1",  # a file the list doesn't have
    "",
    "the merge: the same recording in other bytes (same_file_id), Garmin's file against Strava's",
    "  workouts: 8",
    "  start difference: 0 s: 4",  # the ride, the indoor ride, the lifts, the copy cut short
    "  start difference: up to 1 s: 1",
    "  start difference: up to 10 s: 1",
    "  start difference: up to 60 s: 1",
    "  start difference: up to 120 s: 1",
    "  elapsed time difference: 0 s: 3",  # 1 s later, the indoor ride, the lifts
    "  elapsed time difference: up to 1 s: 1",  # 100 s later and 1 s longer
    "  elapsed time difference: up to 10 s: 1",
    "  elapsed time difference: up to 60 s: 1",
    "  elapsed time difference: more: 2",  # the ride (one leg, no pause), the copy cut short
    "  distance difference: both missing (none, or 0): 1",  # the lifts
    "  distance difference: one missing: 1",  # the indoor ride's copy writes none
    "  distance difference: up to 0.1 %: 2",
    "  distance difference: up to 1 %: 1",
    "  distance difference: up to 5 %: 2",
    "  distance difference: more: 1",
    "  more samples: Garmin's file: 4",
    "  more samples: Strava's file: 1",  # the copy 1 s longer
    "  more samples: equal: 3",
    "  more samples: unknown: 0",
    "",
    "the merge: overlaps inside one export (counted, not joined: part 4b decides)",
    "  Strava's, files: starts within 2 min, same family: 2",  # the hike's two GPX; the two copies
    "  Strava's, files: other overlap: 0",
    "  Strava's, a file and an entry: starts within 2 min, same family: 0",
    "  Strava's, a file and an entry: other overlap: 1",  # a walk by hand inside Strava's own ride
    "  Strava's, entries: starts within 2 min, same family: 1",  # a swim entered twice
    "  Strava's, entries: other overlap: 0",
    "  Garmin's, files: starts within 2 min, same family: 1",  # two watches, 30 s apart
    "  Garmin's, files: other overlap: 0",
    "  Garmin's, a file and an entry: starts within 2 min, same family: 0",
    "  Garmin's, a file and an entry: other overlap: 1",  # a list entry inside a recorded ride
    "  Garmin's, entries: starts within 2 min, same family: 0",
    "  Garmin's, entries: other overlap: 1",  # two list entries a quarter of an hour apart
    "  both exports (each workout in both), files: starts within 2 min, same family: 0",
    "  both exports (each workout in both), files: other overlap: 0",
    "  both exports (each workout in both), a file and an entry: starts within 2 min, same family: 0",
    "  both exports (each workout in both), a file and an entry: other overlap: 0",
    "  both exports (each workout in both), entries: starts within 2 min, same family: 0",
    "  both exports (each workout in both), entries: other overlap: 0",
]


@pytest.mark.django_db
def test_the_dry_run_of_both_exports_line_by_line(unpacked: Unpacked, athlete: Athlete) -> None:
    text = full_dry_run(unpacked)
    if DUMP:
        Path(DUMP).write_text(text)
    strava_analysis, garmin_analysis = strava.analyse(unpacked.strava), garmin.analyse(unpacked.garmin)
    # Each export's own dry run, as its own command prints it (Garmin's with its compare).
    own_strava = strava.dry_run_report(strava_analysis, strava.match_stored(athlete.pk, strava_analysis),
                                       number=2).to_text()
    own_garmin = garmin.dry_run_report(garmin_analysis, garmin.match_stored(athlete.pk, garmin_analysis),
                                       number=1, compared=garmin.compare(garmin_analysis, strava_analysis),
                                       compare_number=2).to_text()
    title = (f"TRAILDEN BOTH IMPORTS, DRY RUN: Strava's archive #2 and Garmin's archive #1, engine "
             f"{ENGINE_VERSION}. Nothing was written.")
    expected = [title, "", *own_strava.split("\n"), *own_garmin.split("\n"), *MERGE]
    got = text.rstrip("\n").split("\n")
    assert len(got) == len(expected)
    for number, (line, want) in enumerate(zip(got, expected, strict=True)):
        assert line == want, number
    assert all(len(line) <= 100 for line in got if not line.startswith("TRAILDEN"))
    # The new cases in each export's own dry run.
    strava_lines, garmin_lines = own_strava.split("\n"), own_garmin.split("\n")
    assert "  files whose bytes are another format than their name says: 1" in strava_lines
    assert "  fit: no_samples: 1" in strava_lines
    for line in ("  linked by: time_within_1_min: 2", "  second pass: linked within 1 min (one to one): 2",
                 "  second pass: two candidates within 1 min (no link): 0",
                 "  second pass: still unlinked (no candidate within 1 min): 2",
                 "  entries: near_an_unlinked_file: 0", "  contents with no entry: 2",
                 "  of them linked to an entry (stored with its activity id, and its name kept): 26",
                 "  simple workouts from the list: 6"):
        assert line in garmin_lines, line


@pytest.mark.django_db
def test_the_merge_says_whether_the_real_import_would_be_refused_and_by_which_export(
        unpacked: Unpacked, athlete: Athlete) -> None:
    """Review of part 4a, C5: one line under the merge's title, the fixed code of each export that would be
    refused (the real imports ask the same ``refusal``), no value."""
    def refusal_line() -> str:
        found = [line for line in full_dry_run(unpacked).split("\n") if line.startswith("the real import")]
        assert len(found) == 1
        return found[0]

    assert refusal_line() == "the real import: would not be refused"
    # Strava's Filename column moved to the end of the row: the layout the import was built for is gone.
    rewrite_csv(unpacked.strava, lambda rows: [[*row[:12], *row[13:], row[12]] for row in rows])
    assert refusal_line() == "the real import: would be refused: Strava's layout_changed"
    with pytest.raises(strava.ImportRefused, match=r"^layout_changed$"):
        strava.import_for_real(athlete, strava.analyse(unpacked.strava))
    # Half of Garmin's list distances in metres: the unit is not backed, and simple workouts need it.
    flip = iter(range(1000))

    def half_in_metres(entry: dict[str, object]) -> None:
        if next(flip) % 2 and isinstance(entry.get("distance"), float):
            entry["distance"] = entry["distance"] / 100  # type: ignore[operator]

    _rewrite_list(unpacked.garmin, half_in_metres)
    assert refusal_line() == ("the real import: would be refused: Strava's layout_changed, Garmin's "
                              "units_not_confirmed")
    with pytest.raises(strava.ImportRefused, match=r"^units_not_confirmed$"):
        garmin.import_for_real(athlete, garmin.analyse(unpacked.garmin))
    assert not RawFile.objects.exists()


@pytest.mark.django_db
def test_without_an_athlete_each_dry_run_says_so(unpacked: Unpacked) -> None:
    text = full_dry_run(unpacked)
    assert text.count("no athlete yet: nothing stored to match against: 1") == 2
    assert "\n".join(MERGE) in text


# ------------------------------------------------------------------ refusals; writing nothing


@pytest.mark.django_db
def test_only_the_dry_run_and_the_kinds_are_checked_before_anything_is_read(
        unpacked: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def never(folder: Path) -> object:  # the long reading must not start
        raise AssertionError("read")

    monkeypatch.setattr(garmin, "analyse", never)
    monkeypatch.setattr(strava, "analyse", never)
    with pytest.raises(CommandError, match=r"^import_both: refused: dry_run_only \(the real import of both "
                                           r"comes with part 4b\)$"):
        dry_run(unpacked)
    with pytest.raises(CommandError):
        call_command("import_both", "--garmin", str(unpacked.garmin), "--dry-run", stdout=io.StringIO())
    empty = tmp_path / "empty"
    empty.mkdir()
    missing = tmp_path / "missing"
    cases = [(unpacked.garmin, unpacked.garmin, "wrong_export: archive #2: this looks like a Garmin export"),
             (unpacked.strava, unpacked.strava, "wrong_export: archive #1: this looks like a Strava export"),
             (unpacked.strava, empty, "wrong_export: archive #1: this looks like neither a Garmin nor a "
                                      "Strava export"),
             (missing, unpacked.garmin, "strava_folder_missing"),
             (unpacked.strava, missing, "garmin_folder_missing")]
    for strava_folder, garmin_folder, said in cases:
        with pytest.raises(CommandError) as raised:
            dry_run(unpacked, "--dry-run", "--strava-number", "2", "--garmin-number", "1",
                    strava_folder=strava_folder, garmin_folder=garmin_folder)
        assert str(raised.value) == f"import_both: refused: {said}"


@pytest.mark.django_db
def test_two_athletes_need_an_id(unpacked: Unpacked, athlete: Athlete, other_athlete: Athlete) -> None:
    with pytest.raises(CommandError, match="athlete_ambiguous"):
        full_dry_run(unpacked)
    with pytest.raises(CommandError, match="no_such_athlete"):
        dry_run(unpacked, "--dry-run", "--athlete-id", "999999")
    assert "\n".join(MERGE) in dry_run(unpacked, "--dry-run", "--strava-number", "2", "--garmin-number", "1",
                                       "--athlete-id", str(other_athlete.pk))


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
def test_the_dry_run_of_both_writes_nothing(unpacked: Unpacked, athlete: Athlete, data_dir: Path) -> None:
    before = _row_counts()
    trees = _tree(unpacked.strava), _tree(unpacked.garmin), _tree(data_dir)
    with CaptureQueriesContext(connection) as queries:
        full_dry_run(unpacked)
    statements = {query["sql"].lstrip().split(None, 1)[0].upper() for query in queries.captured_queries}
    assert statements == {"SELECT"}
    assert _row_counts() == before
    assert (_tree(unpacked.strava), _tree(unpacked.garmin), _tree(data_dir)) == trees
    assert sorted(p.name for p in unpacked.strava.parent.iterdir()) == [STRAVA_STAMP, GARMIN_STAMP]


# ------------------------------------------------------------------ leaks


def _sha256s(folder: Path) -> set[str]:
    """Every file's sha256: as stored (after gunzip, ``store.identify``) and of its bytes as they are."""
    found: set[str] = set()
    for path in folder.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            found.update((store.identify(data).sha256, hashlib.sha256(data).hexdigest()))
    return found


def markers(unpacked: Unpacked) -> list[str]:
    """Everything of the archives that must never be printed or logged: names, dates, ids, serial numbers,
    sha256s (whole, and their first 12 characters), paths, the starts in seconds and in milliseconds."""
    garmin_export, strava_export = unpacked.exports.garmin, unpacked.exports.strava
    found = [*PERSONA.text_markers(), STRAVA_STAMP, GARMIN_STAMP, str(unpacked.strava.parent),
             str(PERSONA.serial + 2), str(PERSONA.serial + 3), str(PERSONA.serial + 4),
             PLACEHOLDER_CREATED.date().isoformat(), str(int(PLACEHOLDER_CREATED.timestamp())),
             "Copy 1 s", "Copy lifts", "Three copies", "Placeholder app", "Watch one", "Watch two",
             "Gym ride", "Run in the ride", "List ride", "List walk", "Placeholder on Strava",
             "Fit named gpx", "No samples on Strava", "Swim by hand", "Swim again", "Walk in the ride",
             "on Strava"]
    found += [str(value) for value in garmin_export.ids.values()]
    found += [str(value) for value in garmin_export.name_numbers.values()]
    for workout in garmin_export.workouts:
        moment = workout.start.timestamp()
        found += [str(int(moment)), str(round(moment * 1000)), workout.start.strftime("%b %-d, %Y")]
    found += list(strava_export.ids)
    found += [name.rsplit("/", 1)[1].split(".")[0] for name in strava_export.filenames if name]
    for sha256 in _sha256s(unpacked.strava) | _sha256s(unpacked.garmin):
        found += [sha256, sha256[:12]]
    return found


def assert_clean(text: str, unpacked: Unpacked, where: str) -> None:
    for marker in markers(unpacked):
        assert marker not in text, f"a marker leaked into {where}"
    for number in PERSONA.number_markers():
        assert not re.search(rf"(?<![\d.]){number}(?![\d])", text), f"a number leaked into {where}"


@pytest.mark.django_db
def test_nothing_from_the_archives_reaches_the_output_or_the_log(unpacked: Unpacked, athlete: Athlete,
                                                                caplog: pytest.LogCaptureFixture) -> None:
    """The leak test of the combined dry run: no name, date, id, serial number, sha256, path or value of a
    file, only counts and fixed words, in the output and the log at DEBUG."""
    names = [str(p.relative_to(unpacked.garmin)) for p in unpacked.garmin.rglob("*.fit")]
    assert any(PERSONA.email in name for name in names)  # without these, a clean output would prove nothing
    caplog.set_level(logging.DEBUG)
    text = full_dry_run(unpacked)
    assert "\n".join(MERGE) in text
    assert_clean(text, unpacked, "the output")
    assert_clean(caplog.text, unpacked, "the log")
    for line in text.splitlines():  # a title, a section's fixed title, or a fixed text and a whole number
        assert not line.startswith("  ") or re.fullmatch(r"  \D.*: \d+", line), "a line that isn't a count"


@pytest.mark.django_db
def test_an_unexpected_failure_is_a_code_and_a_class_name(unpacked: Unpacked, athlete: Athlete,
                                                          monkeypatch: pytest.MonkeyPatch,
                                                          caplog: pytest.LogCaptureFixture) -> None:
    def broken(*args: object, **kwargs: object) -> str:
        raise RuntimeError(f"{PERSONA.email} {unpacked.garmin}")

    monkeypatch.setattr(both, "dry_run_text", broken)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(CommandError) as raised:
        full_dry_run(unpacked)
    assert str(raised.value) == "import_both: internal_error (RuntimeError)"
    assert_clean(str(raised.value) + caplog.text, unpacked, "the error")


# ------------------------------------------------------------------ the merge section alone (made-up facts)

G, S, UPLOAD = "garmin_export", "strava_archive", "file_upload"
T = 1_900_000_000.0


def file(ref: str, source: str, start: float, *, elapsed: float = 1800.0, family: str = "run",
         distance: float | None = 5000.0, serial: int | None = None) -> merge.Member:
    """A file every source of it holds with the same bytes (``ref`` stands for its sha256)."""
    return merge.Member(ref=ref, source=source, fmt="fit", sha256=ref * 64, fit_serial=serial,
                        fit_created=T if serial else None, start=start, elapsed_s=elapsed, family=family,
                        distance_m=distance)


def entry(ref: str, source: str, start: float, *, family: str = "walk") -> merge.Member:
    return merge.Member(ref=ref, source=source, entered=True, start=start, elapsed_s=1800.0, family=family,
                        distance_m=2000.0)


def section(sections: both.Sections, title: str) -> dict[str, int]:
    return dict(next(lines for found, lines in sections if found.startswith(title)))


def test_overlaps_of_workouts_in_both_exports_are_printed_apart_and_every_overlap_is_counted_once() -> None:
    members = [
        # Two watches 30 s apart, each file in both exports (the same bytes): an overlap inside both.
        file("a", G, T), file("a", S, T), file("b", G, T + 30), file("b", S, T + 30),
        # A recording in both, with the simple pair (in both) inside it, and a Strava file inside both.
        file("c", G, T + 7200, elapsed=3600), file("c", S, T + 7200, elapsed=3600),
        entry("d", G, T + 7800), entry("e", S, T + 7830),
        file("f", S, T + 8400, elapsed=600, family="ride"),
        # The same file_id in two sources that are not Garmin's export and Strava's (a stored upload).
        file("g", G, T + 86_400, serial=7), file("h", UPLOAD, T + 86_400, serial=7),
    ]
    decision = merge.decide(members)
    sections = both.merge_sections(decision, {"a" * 64: garmin.LINK_KIND_FIRST}, {})
    overlaps = section(sections, "the merge: overlaps inside one export")
    assert {label: value for label, value in overlaps.items() if value} == {
        "both exports (each workout in both), files: starts within 2 min, same family": 1,
        "both exports (each workout in both), a file and an entry: other overlap": 1,
        "Strava's, files: other overlap": 1,
        "Strava's, a file and an entry: other overlap": 1}
    summary = dict(decision.summary())
    counted = [summary[f"counted, not joined: {code}"] for code, _ in both.OVERLAP_KINDS]
    assert sum(overlaps.values()) == sum(counted) == 4
    held = section(sections, "the merge: the workouts by what they hold")
    assert (held["in both exports, with a file"], held["in both exports, without a file"]) == (3, 1)
    assert held["only Strava's, with a file"] == 1
    same = section(sections, "the merge: the same recording in other bytes")
    assert same["workouts"] == 1
    assert same["of them not Garmin's file against Strava's (left out below)"] == 1
    assert sum(value for label, value in same.items() if label.startswith("start difference")) == 0
    files = section(sections, "the merge: Garmin's files")
    assert files["files (each content once)"] == 1
    assert files["linked within 5 s, or by name (the first pass): in a workout with a Strava file"] == 1


def test_a_file_the_engine_refuses_is_a_member_without_the_engines_facts() -> None:
    span = WorkoutSpan(T, 1800.0, "run", math.nan)
    refused = merge_entered.file_member("x", G, fmt="fit", sha256="x" * 64, read=False, fit_id=(7, T),
                                        span=span)
    assert (refused.read, refused.file_id, refused.start, refused.elapsed_s, refused.family,
            refused.distance_m) == (False, None, None, None, None, None)
    read = merge_entered.file_member("y", G, fmt="fit", sha256="y" * 64, read=True, fit_id=(7, T), span=span)
    assert (read.file_id, read.start, read.family, read.distance_m) == ((7, T), T, "run", None)  # NaN: none
