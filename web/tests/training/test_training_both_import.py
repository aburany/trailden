"""Both exports together (importer parts 4a and 4b): ``import_both``. Its dry run (the merge section, its
refusals, that it writes nothing and leaks nothing) and its real mode (both exports checked before the first
write, Strava's then Garmin's, the wait for the worker, the merge's check at the end, run twice), and
``merge_audit``.

The exports are ``trailden_engine.testing.archives.build_combined_exports``: Garmin's (``combined_workouts``,
``twice_workouts``) and Strava's sharing it (with ``strava_own_extras``, ``twice_strava_extras``), with every
case the merge section counts. No real data, ever. That the numbers are what the real import stores is tested
in ``test_training_merge_exports.py`` (``test_the_rule_over_the_two_folders_says_what_the_import_stores``,
both orders).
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
from test_training_merge_exports import CLEAN, TWICE_WORKOUTS
from test_training_strava_import import rewrite_csv
from training_helpers import queued, run_jobs, without_row_ids

from trailden_engine.archive import unpack
from trailden_engine.testing.archives import (
    PERSONA,
    PLACEHOLDER_CREATED,
    CombinedExports,
    build_combined_exports,
    build_twice_exports,
)
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import jobs as training_jobs
from trailden_web.training import merge, merge_entered, store
from trailden_web.training.importers import both, garmin, strava
from trailden_web.training.importers.compare import WorkoutSpan
from trailden_web.training.management.commands import import_both, merge_audit
from trailden_web.training.models import Activity, ImportBatch, RawFile, SourceConnection, SourceRecord

DUMP = os.environ.get("TRAILDEN_BOTH_REPORT_DUMP")  # a path: the dry run's text is written there
REAL_DUMP = os.environ.get("TRAILDEN_BOTH_REAL_DUMP")  # a path: the real import's output, run twice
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


# The merge section of the made-up exports, line by line. Garmin's export holds 33 contents the import
# stores (14 of part 3's, 14 more of part 4a's, 5 of part 4b's), 8 entries that come in as simple workouts and
# 2 no_samples files (not stored); Strava's 27 files (26 read: a FIT without samples is stored as failed)
# and 9 rows by hand.
MERGE = [
    "TRAILDEN BOTH IMPORTS, THE MERGE: Strava's archive #2 and Garmin's archive #1 as one. Nothing was "
    "written.",
    "the real import: would not be refused",  # each export's own check (review of part 4a, C5)
    "",
    "the merge: the rule over both exports, as if both went into an empty database",
    "  workouts: 53",
    "  workouts, alone: 32",
    "  workouts, same_bytes: 3",  # part 3's run, the file 40 s off its entry, the middle of the chain
    "  workouts, same_file_id: 9",  # part 3's ride, the seven copies, and three files on one key (part 4b)
    # Part 4b. Strava's: two GPX of a hike, a FIT and a GPX, two FITs, a swim by hand twice (two of them).
    # Garmin's: two watches (twice: one pair also in Strava's export), a swim entered twice in its list.
    "  workouts, same_source_twice: 8",
    "  workouts, entered_pair: 1",  # Garmin's list-only spin and Strava's row by hand
    "  primary, garmin_export: fit: 31",  # every workout with a Garmin file: Garmin's copy wins
    "  primary, garmin_export: no file: 7",  # Garmin's 6 simple workouts, and the pair's
    "  primary, strava_archive: fit: 7",  # the FIT named .gpx counts as a FIT: the loader's format
    "  primary, strava_archive: gpx: 2",  # the GPX near Garmin's run, and the hike's (two GPX, one workout)
    "  primary, strava_archive: no file: 6",
    "  files not read by the engine (in no workout): 1",  # Strava's FIT without samples
    "  counted, not joined: file_id_starts_differ: 1",  # the placeholder serial and time, hours apart
    "  counted, not joined: same_source_chain: 1",  # three of Garmin's files 100 s after each other
    "  counted, not joined: entered_several_candidates: 0",
    "  counted, not joined: fuzzy_files_of_two_sources: 2",  # Strava's GPX of Garmin's run, and of its hike
    "  counted, not joined: fuzzy_file_and_entered_of_two_sources: 2",
    "  counted, not joined: overlap_of_two_sources: 0",
    "  counted, not joined: overlap_in_one_source_files: 3",  # the chain's three pairs
    "  counted, not joined: overlap_in_one_source_file_and_entered: 3",
    "  counted, not joined: overlap_in_one_source_entered: 1",
    "",
    "the merge: the workouts by what they hold",
    "  in both exports, with a file: 13",  # 2 same bytes, 9 same file_id, two watches, the chain's middle
    "  in both exports, without a file: 1",  # the simple pair
    "  only Garmin's, with a file: 18",
    "  only Garmin's, without a file: 6",
    "  only Strava's, with a file: 9",
    "  only Strava's, without a file: 6",
    "",
    "the merge: Garmin's files by how they linked to Garmin's list (each content once)",
    "  files (each content once): 33",
    "  not read by the engine (in no workout): 0",
    "  linked within 5 s, or by name (the first pass): in a workout with a Strava file: 13",
    "  linked within 5 s, or by name (the first pass): Garmin's only: 16",
    "  linked only within 1 min (the second pass): in a workout with a Strava file: 1",  # 40 s early
    "  linked only within 1 min (the second pass): Garmin's only: 1",  # 30 s late
    "  not linked: ambiguous or conflict: in a workout with a Strava file: 0",
    "  not linked: ambiguous or conflict: Garmin's only: 1",  # its name says another entry
    "  no entry: in a workout with a Strava file: 0",
    "  no entry: Garmin's only: 1",  # a file the list doesn't have
    "",
    "the merge: the same recording in other bytes (same_file_id), Garmin's file against Strava's",
    "  workouts: 9",
    "  of them not one Garmin file against one Strava file (left out below): 1",  # three files on one key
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
    "the merge: the same workout twice in one export (same_source_twice): joined",
    "  workouts: 8",
    "  twice in Strava's, files: 3",  # the hike's two GPX; a FIT and a GPX; two FITs
    "  twice in Strava's, entries: 2",  # a swim by hand twice, two times
    "  twice in Garmin's, files: 2",  # two watches 30 s apart, two times (one pair's first is Strava's too)
    "  twice in Garmin's, entries: 1",  # a swim twice in Garmin's list
    "  twice in both exports (each holds it twice), files: 0",
    "  twice in both exports (each holds it twice), entries: 0",
    "  extra copies, stored and attached to their workout: 8",
    "  the copy that shows was picked by: a FIT over a GPX or TCX: 1",
    "  the copy that shows was picked by: the other export's better-ranked file: 0",
    "  the copy that shows was picked by: more samples: 2",  # every second over every fifth; 1200 s over 1100
    "  the copy that shows was picked by: the fixed tie break (the earlier start, ...): 5",
    "  chains (three records in a row, the ends over 2 min apart): not joined, counted: 1",
    "",
    "the merge: overlaps inside one export that stay counted, not joined",
    "  overlaps inside one export left counted: 7",
    "  Strava's, files: starts within 2 min, same family: 0",  # joined now (they were 2)
    "  Strava's, files: other overlap: 0",
    # The fallback of part 4b: a file and a row by hand of one run, a minute apart, stay two workouts.
    "  Strava's, a file and an entry: starts within 2 min, same family: 1",
    "  Strava's, a file and an entry: other overlap: 1",  # a walk by hand inside Strava's own ride
    "  Strava's, entries: starts within 2 min, same family: 0",  # joined now (it was 1)
    "  Strava's, entries: other overlap: 0",
    "  Garmin's, files: starts within 2 min, same family: 2",  # the chain: first and middle, middle and last
    "  Garmin's, files: other overlap: 1",  # the chain's first and last, 200 s apart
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
                 "  of them linked to an entry (stored with its activity id, and its name kept): 31",
                 "  simple workouts from the list: 8"):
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
    with pytest.raises(CommandError, match=r"^import_both: refused: one_mode_is_needed "):
        dry_run(unpacked)
    with pytest.raises(CommandError, match=r"^import_both: refused: one_mode_is_needed "):
        dry_run(unpacked, "--dry-run", "--import-for-real")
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


# ------------------------------------------------------------------ the real import of both


@pytest.fixture
def twice(tmp_path: Path) -> Unpacked:
    """The small exports of the same workout twice in one export (part 4b), unpacked."""
    exports = build_twice_exports(tmp_path / f"garmin_{PERSONA.email}.zip",
                                  tmp_path / f"strava_{PERSONA.last_name}.zip")
    strava_folder = tmp_path / "unpacked" / STRAVA_STAMP
    garmin_folder = tmp_path / "unpacked" / GARMIN_STAMP
    strava_folder.parent.mkdir()
    unpack(exports.strava.path, strava_folder)
    unpack(exports.garmin.path, garmin_folder)
    return Unpacked(exports, strava_folder, garmin_folder)


class Worker:
    """A stand-in for the clock of the real import's wait: each sleep moves the time on and lets the worker
    (the test's ``run_jobs``) do some of its jobs, or none."""

    def __init__(self, jobs_per_sleep: int | None = None, step_s: float = import_both.POLL_S) -> None:
        self.now = 1000.0
        self.jobs_per_sleep = jobs_per_sleep  # None: every job at the first sleep; 0: the worker is down
        self.step_s = step_s
        self.sleeps = 0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds == import_both.POLL_S
        self.sleeps += 1
        self.now += self.step_s
        if self.jobs_per_sleep is None:
            run_jobs()
        else:
            for _ in range(self.jobs_per_sleep):
                run_one_job()


def run_one_job() -> None:
    from procrastinate.contrib.django import app
    from training_helpers import _args

    app.perform_import_paths()
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, task_name, args FROM procrastinate_jobs WHERE status = 'todo' "
                       "ORDER BY priority DESC, id LIMIT 1")
        row = cursor.fetchone()
        if row is None:
            return
        cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [row[0]])
    app.tasks[row[1]](**_args(row[2]))


def for_real(unpacked: Unpacked, *args: str, worker: Worker | None = None,
             monkeypatch: pytest.MonkeyPatch) -> str:
    """``import_both --import-for-real`` with a stand-in for the clock (and, behind it, the worker)."""
    monkeypatch.setattr(import_both, "time", worker or Worker())
    return dry_run(unpacked, "--import-for-real", "--strava-number", "2", "--garmin-number", "1", *args)


def writes(queries: CaptureQueriesContext) -> set[str]:
    return {query["sql"].lstrip().split(None, 1)[0].upper() for query in queries.captured_queries} - {
        "SELECT", "SAVEPOINT", "RELEASE", "ROLLBACK"}


@pytest.mark.django_db
def test_the_real_import_of_both_imports_stravas_then_garmins_waits_and_prints_the_merges_check(
        twice: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    real_strava, real_garmin = strava.import_for_real, garmin.import_for_real
    monkeypatch.setattr(strava, "import_for_real", lambda *a: (order.append("strava"), real_strava(*a))[1])
    monkeypatch.setattr(garmin, "import_for_real", lambda *a: (order.append("garmin"), real_garmin(*a))[1])
    worker = Worker()
    text = for_real(twice, worker=worker, monkeypatch=monkeypatch)
    assert order == ["strava", "garmin"]
    lines = text.rstrip("\n").split("\n")
    assert lines[0] == (f"TRAILDEN BOTH IMPORTS, REAL: Strava's archive #2 and Garmin's archive #1, engine "
                        f"{ENGINE_VERSION}.")
    assert lines[1] == "Both exports were checked before the first write: neither is refused."
    assert "Strava's export (archive #2)" in lines
    assert "Garmin's export (archive #1)" in lines
    assert "Both exports are stored. The worker reads the files now." in lines
    files_new = [line for line in lines if line.startswith("  files_new: ")]
    assert [int(line.rsplit(" ", 1)[1]) > 0 for line in files_new] == [True, True]
    # The wait: a first line with what waits, then done; and the check, final.
    waiting = [line for line in lines if line.startswith("waiting for the worker: ")]
    assert re.fullmatch(r"waiting for the worker: \d+ jobs waiting or running, \d+ files not read yet "
                        r"\(0 s\)", waiting[0])
    assert waiting[-1] == ("waiting for the worker: done after 5 s (no job of this athlete is waiting or "
                           "running)")
    assert worker.sleeps == 1
    tail = lines[lines.index("after the worker"):]
    assert tail[1] == "  files the engine refused (stored as failed, in no workout): 0"
    assert tail[2] == "  files that failed in a job (internal_error: a plain recompute reads them again): 0"
    assert tail[3] == "  jobs of this athlete that failed since this import began: 0"
    assert tail[4] == "  jobs of this athlete that had failed before it: 0"
    assert tail[6] == merge_entered.AUDIT_TITLE
    assert tail[7:17] == [*(f"  {code}: 0" for code in merge_entered.AUDIT_CODES),
                          "  files waiting to be read: 0", "  jobs of this athlete waiting for the worker: 0",
                          "  of these jobs, not started yet: 0", "  of these jobs, running: 0",
                          "  of the running ones, with no living worker (lost: taken up again soon): 0"]
    assert tail[17:20] == ["", import_both.STORED_TITLE, f"  workouts stored: {TWICE_WORKOUTS}"]
    key, value = merge_entered.stored_decision(athlete.pk).summary()[-1]
    last_total = f"  {key}: {value}"
    assert tail[-3:] == [last_total, "", import_both.FINAL]  # no repair line before the last
    assert tail[-1] == import_both.FINAL
    assert queued() == []
    assert Activity.objects.of(athlete).count() == TWICE_WORKOUTS
    assert merge_entered.audit(athlete.pk) == CLEAN

    # Run again: it writes nothing, and says so.
    with CaptureQueriesContext(connection) as queries:
        again = for_real(twice, monkeypatch=monkeypatch)
    assert writes(queries) == set()
    assert ("Nothing new: every file and every entry of both exports was stored already. This run wrote "
            "nothing.") in again.split("\n")
    assert "Both exports are stored. The worker reads the files now." not in again
    assert "waiting for the worker: done after 0 s (no job of this athlete is waiting or running)" in again
    assert again.rstrip("\n").endswith(import_both.FINAL)
    assert Activity.objects.of(athlete).count() == TWICE_WORKOUTS
    # The audit's own command prints the same check.
    out = io.StringIO()
    call_command("merge_audit", stdout=out)
    printed = out.getvalue().rstrip("\n").split("\n")
    assert printed[0] == merge_audit.TITLE
    assert "  jobs of this athlete that failed (all the queue still holds): 0" in printed
    assert printed[-1] == import_both.FINAL
    assert printed[printed.index(merge_entered.AUDIT_TITLE):][1:6] == [
        f"  {code}: 0" for code in merge_entered.AUDIT_CODES]
    if REAL_DUMP:
        Path(REAL_DUMP).write_text(f"{text}\n===== run again =====\n{again}\n===== merge_audit =====\n"
                                   f"{out.getvalue()}")


@pytest.mark.django_db
@pytest.mark.parametrize("broken", ["strava", "garmin", "both"])
def test_both_exports_are_checked_before_the_first_write(twice: Unpacked, athlete: Athlete, broken: str,
                                                         monkeypatch: pytest.MonkeyPatch,
                                                         data_dir: Path) -> None:
    """A refusal of either export's real path (here: Strava's layout changed, a list file of Garmin's that
    does not read) stops the import of both before anything is written: Strava's export is not imported
    either when only Garmin's is refused."""
    said = []
    if broken in ("strava", "both"):
        rewrite_csv(twice.strava, lambda rows: [[*row[:12], *row[13:], row[12]] for row in rows])
        said.append("Strava's layout_changed")
    if broken in ("garmin", "both"):
        listed = sorted(twice.garmin.rglob("*_summarizedActivities.json"))
        listed[0].write_text("{ not json")
        said.append("Garmin's list_file_refused")
    before, tree = _row_counts(), _tree(data_dir)
    with CaptureQueriesContext(connection) as queries, pytest.raises(CommandError) as raised:
        for_real(twice, monkeypatch=monkeypatch)
    assert str(raised.value) == f"import_both: refused before anything was written: {', '.join(said)}"
    assert writes(queries) == set()
    assert (_row_counts(), _tree(data_dir)) == (before, tree)


@pytest.mark.django_db
def test_the_real_import_needs_an_athlete_and_the_right_kinds(twice: Unpacked,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(CommandError, match=r"^import_both: refused: no_athlete$"):
        for_real(twice, monkeypatch=monkeypatch)
    Athlete.objects.create(email="one@example.invalid")
    with pytest.raises(CommandError, match="wrong_export: archive #2: this looks like a Garmin export"):
        dry_run(twice, "--import-for-real", "--strava-number", "2", "--garmin-number", "1",
                strava_folder=twice.garmin)
    assert not RawFile.objects.exists()


@pytest.mark.django_db
def test_when_the_wait_runs_out_the_check_is_provisional_and_says_how_to_print_it_again(
        twice: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    # The worker does one job every five seconds; the import waits one minute at most.
    worker = Worker(jobs_per_sleep=1)
    text = for_real(twice, "--wait-minutes", "1", worker=worker, monkeypatch=monkeypatch)
    lines = text.rstrip("\n").split("\n")
    progress = [line for line in lines if line.startswith("waiting for the worker: ")]
    assert len(progress) == 3  # at 0 s and at 30 s, then how it ended (at 60 s: the limit)
    assert re.fullmatch(r"waiting for the worker: stopped after 60 s \(the limit\): \d+ jobs still waiting "
                        r"or running", progress[-1])
    assert worker.sleeps == 12
    assert lines[-1] == import_both.PROVISIONAL
    assert "ops/manage.sh merge_audit" in lines[-1]
    left = [line for line in lines if line.startswith("  jobs of this athlete waiting for the worker: ")]
    assert int(left[0].rsplit(" ", 1)[1]) > 0
    # Later, the worker done: the audit's command says the check is final.
    out = io.StringIO()
    call_command("merge_audit", stdout=out)
    assert out.getvalue().rstrip("\n").endswith(import_both.PROVISIONAL)
    run_jobs()
    out = io.StringIO()
    call_command("merge_audit", "--athlete-id", str(athlete.pk), stdout=out)
    assert out.getvalue().rstrip("\n").endswith(import_both.FINAL)
    assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_a_worker_that_does_nothing_ends_the_wait_after_ten_minutes_and_failed_jobs_are_counted(
        twice: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    # A job of the athlete that failed before the import, and one that fails during it (made up: the rows'
    # status set by hand; the tests' own runner deletes a job before it runs it).
    from trailden_web.training import jobs as training_jobs

    def fail(count: int) -> None:
        with connection.cursor() as cursor:
            cursor.execute("UPDATE procrastinate_jobs SET status = 'failed' WHERE id IN (SELECT id FROM "
                           "procrastinate_jobs WHERE status = 'todo' ORDER BY id LIMIT %s)", [count])

    training_jobs.recompute_stale.defer(athlete_id=athlete.pk, everything=False)
    fail(1)

    class Down(Worker):
        def sleep(self, seconds: float) -> None:
            if self.sleeps == 0:
                fail(2)
            super().sleep(seconds)

    worker = Down(jobs_per_sleep=0, step_s=60.0)
    text = for_real(twice, worker=worker, monkeypatch=monkeypatch)
    lines = text.rstrip("\n").split("\n")
    stopped = [line for line in lines if line.startswith("waiting for the worker: stopped")]
    assert len(stopped) == 1
    assert re.fullmatch(r"waiting for the worker: stopped after 660 s: nothing has moved for 10 minutes "
                        r"\(\d+ jobs waiting or running\)\. Is trailden-worker running\? "
                        r"\(ops/manage\.sh status-report\)", stopped[0])
    assert "  jobs of this athlete that failed since this import began: 2" in lines
    assert "  jobs of this athlete that had failed before it: 1" in lines
    assert lines[-1] == import_both.PROVISIONAL
    out = io.StringIO()
    call_command("merge_audit", stdout=out)
    assert "  jobs of this athlete that failed (all the queue still holds): 3" in out.getvalue().split("\n")


@pytest.mark.django_db
def test_the_audit_command_needs_one_athlete(athlete: Athlete, other_athlete: Athlete) -> None:
    with pytest.raises(CommandError, match=r"^merge_audit: refused: athlete_ambiguous "):
        call_command("merge_audit", stdout=io.StringIO())
    with pytest.raises(CommandError, match=r"^merge_audit: refused: no_such_athlete$"):
        call_command("merge_audit", "--athlete-id", "999999", stdout=io.StringIO())
    out = io.StringIO()
    call_command("merge_audit", "--athlete-id", str(other_athlete.pk), stdout=out)
    assert out.getvalue().rstrip("\n").endswith(import_both.FINAL)
    Athlete.objects.all().delete()
    with pytest.raises(CommandError, match=r"^merge_audit: refused: no_athlete$"):
        call_command("merge_audit", stdout=io.StringIO())


@pytest.mark.django_db
def test_nothing_from_the_archives_reaches_the_real_imports_output_or_the_log(
        twice: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    text = for_real(twice, monkeypatch=monkeypatch)
    out = io.StringIO()
    call_command("merge_audit", stdout=out)
    text += out.getvalue()
    assert "files_new" in text
    assert "processed" in caplog.text
    assert_clean(text, twice, "the output")
    assert_clean(caplog.text, twice, "the log")
    for line in text.splitlines():  # a count under fixed words, wherever a line is indented
        assert not line.startswith("  ") or re.fullmatch(r"  \D.*: \d+", line), "a line that isn't a count"


@pytest.mark.django_db
def test_an_unexpected_failure_of_the_real_import_is_a_code_and_a_class_name(
        twice: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    def broken(*args: object, **kwargs: object) -> object:
        raise RuntimeError(f"{PERSONA.email} {twice.garmin}")

    monkeypatch.setattr(garmin, "import_for_real", broken)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(CommandError) as raised:
        for_real(twice, monkeypatch=monkeypatch)
    assert str(raised.value) == "import_both: internal_error (RuntimeError)"
    assert_clean(str(raised.value) + caplog.text, twice, "the error")
    # Strava's export went in before Garmin's failed: importing again goes on from there.
    monkeypatch.undo()
    for_real(twice, monkeypatch=monkeypatch)
    assert Activity.objects.of(athlete).count() == TWICE_WORKOUTS
    assert merge_entered.audit(athlete.pk) == CLEAN


# ------------------------------------------------------------------ what the end tells him (the final check's
# fix round: review 1 M1, S1, S2, S3; review 3 M1, S2)

DRY_RULE = "the merge: the rule over both exports, as if both went into an empty database"
INTERNAL_LINE = "  files that failed in a job (internal_error: a plain recompute reads them again): "
NOT_STARTED_LINE = "  of these jobs, not started yet: "
RUNNING_LINE = "  of these jobs, running: "
NO_WORKER_LINE = "  of the running ones, with no living worker (lost: taken up again soon): "


def lines_under(text: str, title: str) -> list[str]:
    """The lines under the first line that is ``title``, up to the next blank line."""
    lines = text.split("\n")
    start = lines.index(title) + 1
    return lines[start:lines.index("", start)]


def repairs(text: str) -> list[str]:
    """Every line that names the repair's command."""
    return [line for line in text.split("\n") if "ops/manage.sh recompute" in line]


def audit_command() -> str:
    out = io.StringIO()
    call_command("merge_audit", stdout=out)
    return out.getvalue()


def start_a_job(*, heartbeat_age_s: int | None) -> int:
    """One waiting job that reads a file set to ``doing`` by a worker, as the real worker does when it takes
    it: a worker row whose last heartbeat is ``heartbeat_age_s`` old (None: the worker row is gone, as after a
    new worker pruned it). Procrastinate's models are read-only, so by SQL. Returns the job's file."""
    with connection.cursor() as cursor:
        worker_id = None
        if heartbeat_age_s is not None:
            cursor.execute("INSERT INTO procrastinate_workers (last_heartbeat) VALUES "
                           "(NOW() - make_interval(secs => %s)) RETURNING id", [heartbeat_age_s])
            worker_id = cursor.fetchone()[0]
        cursor.execute("UPDATE procrastinate_jobs SET status = 'doing', worker_id = %s WHERE id = (SELECT id "
                       "FROM procrastinate_jobs WHERE status = 'todo' AND task_name = %s ORDER BY id "
                       "LIMIT 1) RETURNING (args->>'raw_file_id')::int",
                       [worker_id, training_jobs.PROCESS_TASK])
        return int(cursor.fetchone()[0])


@pytest.mark.django_db
def test_a_clean_import_prints_the_stored_totals_in_the_dry_runs_own_lines_and_no_repair(
        twice: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review 1 S3, review 3 S2: the totals he compares with his dry run (891 / 368 / 378 / 143 / 1 / 1 and
    the primaries), line by line, in the dry run's own format; and a clean end names no repair."""
    dry = dry_run(twice, "--dry-run", "--strava-number", "2", "--garmin-number", "1")
    text = for_real(twice, monkeypatch=monkeypatch)
    lines = text.rstrip("\n").split("\n")
    assert lines[-1] == import_both.FINAL
    assert lines_under(text, import_both.STORED_TITLE) == [f"  workouts stored: {TWICE_WORKOUTS}"]
    printed = lines_under(text, import_both.STORED_RULE)  # final: the titles without "so far"
    assert printed == lines_under(dry, DRY_RULE)
    stored = merge_entered.stored_decision(athlete.pk).summary()
    assert printed == [f"  {key}: {value}" for key, value in stored]
    assert f"  workouts: {TWICE_WORKOUTS}" in printed
    for line in (f"{INTERNAL_LINE}0", f"{NOT_STARTED_LINE}0", f"{RUNNING_LINE}0", f"{NO_WORKER_LINE}0",
                 "  files the engine refused (stored as failed, in no workout): 0"):
        assert line in lines, line
    assert repairs(text) == []
    # merge_audit prints the same end.
    again = audit_command()
    assert lines_under(again, import_both.STORED_RULE) == printed
    assert repairs(again) == []
    assert again.rstrip("\n").endswith(import_both.FINAL)


@pytest.mark.django_db
def test_files_whose_job_failed_are_counted_apart_and_name_the_repair_until_it_has_worked(
        twice: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review 3's F7 (a write that failed, then the rerun the README asks for, which exits 0): the files whose
    job failed are no longer counted as refused by the engine, the end names the repair (it read as clean),
    and after the repair the line goes away, although the failed jobs stay in the queue for ever."""
    from trailden_web.training import processing

    class FullDisk(Worker):
        """At the first sleep three file readings fail as on a full disk: each job fails (its row stays
        ``failed``: the app asks for no retry) and marks its file failed with ``internal_error``."""

        def sleep(self, seconds: float) -> None:
            if self.sleeps == 0:
                with connection.cursor() as cursor:
                    cursor.execute("UPDATE procrastinate_jobs SET status = 'failed' WHERE id IN (SELECT "
                                   "id FROM procrastinate_jobs WHERE status = 'todo' AND task_name = %s "
                                   "ORDER BY id LIMIT 3) RETURNING (args->>'raw_file_id')::int",
                                   [training_jobs.PROCESS_TASK])
                    failed = [row[0] for row in cursor.fetchall()]
                for raw_file_id in failed:
                    processing.record_internal_failure(athlete.pk, raw_file_id, training_jobs.INTERNAL)
            super().sleep(seconds)

    dry = dry_run(twice, "--dry-run", "--strava-number", "2", "--garmin-number", "1")
    first = for_real(twice, worker=FullDisk(), monkeypatch=monkeypatch)
    rerun = for_real(twice, monkeypatch=monkeypatch)  # exits 0: every file is stored already
    for text in (first, rerun):
        lines = text.rstrip("\n").split("\n")
        assert lines[-1] == import_both.FINAL  # the rule for "final" is unchanged
        assert f"{INTERNAL_LINE}3" in lines
        assert "  files the engine refused (stored as failed, in no workout): 0" in lines
        assert repairs(text) == [import_both.REPAIR]
        assert lines[-3] == import_both.REPAIR  # just above the last line
        assert lines_under(text, import_both.STORED_TITLE) != [f"  workouts stored: {TWICE_WORKOUTS}"]
        assert lines_under(text, import_both.STORED_RULE) != lines_under(dry, DRY_RULE)
        assert_clean(text, twice, "the output")
        for line in lines:
            assert not line.startswith("  ") or re.fullmatch(r"  \D.*: \d+", line), line
    assert "  jobs of this athlete that had failed before it: 3" in rerun.split("\n")
    # The repair: a plain recompute, the worker, then merge_audit.
    call_command("recompute", stdout=io.StringIO())
    run_jobs()
    after = audit_command()
    assert repairs(after) == []
    assert f"{INTERNAL_LINE}0" in after.split("\n")
    assert "  jobs of this athlete that failed (all the queue still holds): 3" in after.split("\n")
    assert lines_under(after, import_both.STORED_TITLE) == [f"  workouts stored: {TWICE_WORKOUTS}"]
    assert lines_under(after, import_both.STORED_RULE) == lines_under(dry, DRY_RULE)
    assert after.rstrip("\n").endswith(import_both.FINAL)
    # The printed text only: the log holds the rows' ids by design (a raw file's id can equal a made-up
    # number of the persona once the suite has run long enough).
    assert_clean(after, twice, "the audit")


@pytest.mark.django_db
@pytest.mark.parametrize("heartbeat_age_s", [300, None])
def test_a_job_whose_worker_died_is_counted_apart_and_names_the_repair_until_it_has_worked(
        twice: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch,
        heartbeat_age_s: int | None) -> None:
    """Review 3's F5, review 1 M1 and S1: the worker killed while it read a file. Its job stays ``doing``
    until a worker's heartbeat takes it up (none runs here) and its file waits; nothing else moves. The
    end tells that job apart and names the repair; after the repair the line goes away, although the
    stopped job stays listed (and so the check stays provisional: when it says final is not this round's)."""
    dry = dry_run(twice, "--dry-run", "--strava-number", "2", "--garmin-number", "1")

    class Killed(Worker):
        def sleep(self, seconds: float) -> None:
            if self.sleeps == 0:
                start_a_job(heartbeat_age_s=heartbeat_age_s)
            super().sleep(seconds)

    text = for_real(twice, worker=Killed(step_s=60.0), monkeypatch=monkeypatch)
    lines = text.rstrip("\n").split("\n")
    assert lines[-1] == import_both.PROVISIONAL
    for line in ("  files waiting to be read: 1", f"{NOT_STARTED_LINE}0", f"{RUNNING_LINE}1",
                 f"{NO_WORKER_LINE}1"):
        assert line in lines, line
    assert repairs(text) == [import_both.REPAIR]
    assert lines[-3] == import_both.REPAIR
    assert f"{import_both.STORED_TITLE}, so far" in lines
    assert f"{import_both.STORED_RULE}, so far" in lines
    assert_clean(text, twice, "the output")
    # The repair.
    call_command("recompute", stdout=io.StringIO())
    run_jobs()
    after = audit_command()
    afterlines = after.rstrip("\n").split("\n")
    assert repairs(after) == []
    for line in ("  files waiting to be read: 0", f"{RUNNING_LINE}1", f"{NO_WORKER_LINE}1"):
        assert line in afterlines, line
    assert afterlines[-1] == import_both.PROVISIONAL  # the stopped job stays listed
    assert lines_under(after, f"{import_both.STORED_RULE}, so far") == lines_under(dry, DRY_RULE)
    assert lines_under(after, f"{import_both.STORED_TITLE}, so far") == [
        f"  workouts stored: {TWICE_WORKOUTS}"]
    assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_a_job_that_runs_with_a_living_worker_keeps_the_check_provisional_and_asks_for_no_repair_yet(
        twice: Unpacked, athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """A normal provisional end: a job still runs and its worker is alive (its heartbeat is fresh). The check
    stays provisional (a job ``doing`` counts as running: review 3's mutation M12, counting ``todo`` only,
    survived the old tests), the totals say "so far", and the end does not say "repair now": only what to do
    if it stays that way."""
    class Busy(Worker):
        def sleep(self, seconds: float) -> None:
            if self.sleeps == 0:
                start_a_job(heartbeat_age_s=0)
            super().sleep(seconds)

    text = for_real(twice, "--wait-minutes", "1", worker=Busy(), monkeypatch=monkeypatch)
    lines = text.rstrip("\n").split("\n")
    assert lines[-1] == import_both.PROVISIONAL
    for line in (f"{NOT_STARTED_LINE}0", f"{RUNNING_LINE}1", f"{NO_WORKER_LINE}0",
                 "  files waiting to be read: 1", "  jobs of this athlete waiting for the worker: 1"):
        assert line in lines, line
    assert repairs(text) == [import_both.REPAIR_IF_IT_STAYS]
    assert import_both.REPAIR not in lines
    assert f"{import_both.STORED_TITLE}, so far" in lines
    assert f"{import_both.STORED_RULE}, so far" in lines
    # merge_audit says the same while the job runs.
    again = audit_command()
    assert repairs(again) == [import_both.REPAIR_IF_IT_STAYS]
    assert again.rstrip("\n").endswith(import_both.PROVISIONAL)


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
             "on Strava", "Two watches", "The second watch", "Chain,", "Pool by hand", "Every second",
             "Every fifth second", "The run, recorded", "The run again", "Pool on Strava",
             *(str(PERSONA.serial + number) for number in (5, 6, 10, 11, 12, 13))]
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
        assert not re.search(rf"(?<![\d.]){number}(?![\d])", without_row_ids(text)), \
            f"a number leaked into {where}"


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
    total = overlaps.pop("overlaps inside one export left counted")
    assert {label: value for label, value in overlaps.items() if value} == {
        "both exports (each workout in both), a file and an entry: other overlap": 1,
        "Strava's, files: other overlap": 1,
        "Strava's, a file and an entry: other overlap": 1}
    summary = dict(decision.summary())
    counted = [summary[f"counted, not joined: {code}"] for code, _ in both.OVERLAP_KINDS]
    assert sum(overlaps.values()) == sum(counted) == total == 3
    # The two watches, each file in both exports: the same workout twice in one export, in both (part 4b).
    twice = section(sections, "the merge: the same workout twice in one export")
    assert {label: value for label, value in twice.items() if value} == {
        "workouts": 1, "twice in both exports (each holds it twice), files": 1,
        "extra copies, stored and attached to their workout": 1,
        "the copy that shows was picked by: the fixed tie break (the earlier start, ...)": 1}
    held = section(sections, "the merge: the workouts by what they hold")
    assert (held["in both exports, with a file"], held["in both exports, without a file"]) == (2, 1)
    assert held["only Strava's, with a file"] == 1
    same = section(sections, "the merge: the same recording in other bytes")
    assert same["workouts"] == 1
    assert same["of them not one Garmin file against one Strava file (left out below)"] == 1
    assert sum(value for label, value in same.items() if label.startswith("start difference")) == 0
    files = section(sections, "the merge: Garmin's files")
    assert files["files (each content once)"] == 1
    assert files["linked within 5 s, or by name (the first pass): in a workout with a Strava file"] == 1


def test_a_file_the_engine_refuses_is_a_member_without_the_engines_facts() -> None:
    span = WorkoutSpan(T, 1800.0, "run", math.nan)
    refused = merge_entered.file_member("x", G, fmt="fit", sha256="x" * 64, read=False, fit_id=(7, T),
                                        span=span, samples=None)
    assert (refused.read, refused.file_id, refused.start, refused.elapsed_s, refused.family,
            refused.distance_m, refused.samples) == (False, None, None, None, None, None, None)
    read = merge_entered.file_member("y", G, fmt="fit", sha256="y" * 64, read=True, fit_id=(7, T), span=span,
                                     samples=1800)
    assert (read.file_id, read.start, read.family, read.distance_m, read.samples) == (
        (7, T), T, "run", None, 1800)  # NaN: none
