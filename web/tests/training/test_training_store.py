"""Storing a file: store, job, activity; duplicates, refused files, rollbacks, the sweep, a real worker."""

from __future__ import annotations

import gzip
import os
import stat
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connection
from procrastinate.contrib.django import app
from training_helpers import T0, days, queued, ride, run, run_jobs, store_all, store_and_process

from trailden_web.core.models import Athlete
from trailden_web.training import batches, files, jobs, locks, processing, store, thresholds
from trailden_web.training.codes import BatchStatus, ConnectionKind
from trailden_web.training.jobs import PROCESS_TASK
from trailden_web.training.management.commands import sweep_files
from trailden_web.training.models import (
    Activity,
    ActivityCurves,
    ActivityLoad,
    ActivitySource,
    ImportBatch,
    RawFile,
)


def stored_files(data_dir: Path) -> list[Path]:
    return sorted(p for p in data_dir.rglob("*") if p.is_file())


@pytest.mark.django_db
def test_a_fit_a_gpx_and_a_tcx_file_each_become_an_activity(athlete: Athlete, data_dir: Path) -> None:
    fit, gpx, tcx = ride(T0), run(T0 + days(1), fmt="gpx"), run(T0 + days(2), fmt="tcx")
    batch, outcomes = store_all(athlete, fit, gpx, tcx)
    assert [o.result for o in outcomes] == ["new", "new", "new"]
    # Stored, and a job saved for each, before any job ran.
    raws = list(RawFile.objects.of(athlete).order_by("id"))
    assert [(r.format, r.status, r.gzipped) for r in raws] == [
        ("fit", "waiting", False), ("gpx", "waiting", False), ("tcx", "waiting", False)]
    assert queued() == [(PROCESS_TASK, {"athlete_id": athlete.pk, "raw_file_id": r.pk}) for r in raws]
    assert ImportBatch.objects.of(athlete).get().status == BatchStatus.PROCESSING.value

    assert run_jobs() == 5  # the three files, then one fitness and one records recompute for the three
    activities = list(Activity.objects.of(athlete).order_by("start_time"))
    assert [(a.family, a.start_time) for a in activities] == [
        ("ride", T0), ("run", T0 + days(1)), ("run", T0 + days(2))]
    for activity, raw in zip(activities, raws, strict=True):
        raw.refresh_from_db()
        assert raw.status == "processed"
        assert raw.error_code == ""
        assert raw.engine_version
        source = ActivitySource.objects.of(athlete).get(activity=activity)
        assert source.raw_file_id == raw.pk
        assert ActivityCurves.objects.of(athlete).filter(activity=activity).exists()
        load = ActivityLoad.objects.of(athlete).get(activity=activity)
        assert load.picked_points > 0
        assert load.engine_version == activity.engine_version
        # The raw file is kept as it came; the streams are next to it.
        assert raw.stored_path is not None
        assert files.absolute(raw.stored_path).read_bytes() == [fit, gpx, tcx][raws.index(raw)]
        assert files.absolute(activity.streams_path).parent == files.absolute(raw.stored_path).parent
    assert raws[0].fit_type == "activity"
    assert raws[0].fit_serial_number == 3_200_000_001
    assert raws[1].fit_serial_number is None  # GPX: no FIT file_id

    done = ImportBatch.objects.of(athlete).get(pk=batch.pk)
    assert done.status == BatchStatus.DONE.value
    assert done.finished_at is not None
    assert done.report == {"received": 3, "new": 3, "duplicate": 0, "processed": 3, "failed": 0,
                           "waiting": 0, "errors": {}}
    # Owner-only: files 0600, folders 0700.
    for path in stored_files(data_dir):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        folder = path.parent
        while folder != data_dir:
            assert stat.S_IMODE(folder.stat().st_mode) == 0o700
            folder = folder.parent


@pytest.mark.django_db
def test_the_same_file_twice_is_one_raw_file_counted_as_a_duplicate(athlete: Athlete, data_dir: Path) -> None:
    data = ride(T0)
    batch, outcomes = store_and_process(athlete, data)
    # Again: plain, gzipped (the same content), and in a second batch.
    _, again = store_all(athlete, data, gzip.compress(data, mtime=0))
    assert [o.result for o in again] == ["duplicate", "duplicate"]
    assert {o.raw_file_id for o in [*outcomes, *again]} == {outcomes[0].raw_file_id}
    assert RawFile.objects.of(athlete).count() == 1
    assert Activity.objects.of(athlete).count() == 1
    assert queued() == []  # no job for a duplicate
    second = ImportBatch.objects.of(athlete).exclude(pk=batch.pk).get()
    assert second.report["received"] == 2
    assert second.report["duplicate"] == 2
    assert second.report["new"] == 0
    assert second.status == BatchStatus.DONE.value  # nothing of its own to wait for
    assert len(stored_files(data_dir)) == 2  # one raw file, one streams file


@pytest.mark.django_db
def test_a_file_the_engine_refuses_is_failed_with_its_code_and_gets_no_activity(athlete: Athlete) -> None:
    good = bytearray(ride(T0))
    good[-1] ^= 0xFF  # the FIT file's checksum no longer fits
    broken_gpx = b'<?xml version="1.0"?><gpx version="1.1"><trk><name>MARKER-IN-BROKEN-FILE</name><trkseg>'
    batch, outcomes = store_and_process(athlete, bytes(good), broken_gpx)
    assert [o.result for o in outcomes] == ["new", "new"]  # the loader takes them: the job refuses them
    raws = list(RawFile.objects.of(athlete).order_by("id"))
    assert [(r.status, r.error_code) for r in raws] == [("failed", "fit_integrity_failed"),
                                                        ("failed", "xml_malformed")]
    assert not Activity.objects.of(athlete).exists()
    assert batch.report["failed"] == 2
    assert batch.report["errors"] == {"fit_integrity_failed": 1,
                                                                      "xml_malformed": 1}
    for raw in raws:  # nothing of the file is in the row's error
        assert "MARKER" not in raw.error_code
        assert raw.stored_path is not None


@pytest.mark.django_db
def test_bytes_the_loader_refuses_are_failed_at_once_and_kept_only_when_there_is_something_to_keep(
        athlete: Athlete, data_dir: Path) -> None:
    batch, outcomes = store_all(athlete, b"", b"not a workout at all", b"\x1f\x8bbroken gzip")
    assert [(o.result, o.code) for o in outcomes] == [
        ("refused", "empty_file"), ("refused", "unknown_format"), ("refused", "gzip_corrupt")]
    assert queued() == []  # no job for a refused file
    empty, unknown, broken = RawFile.objects.of(athlete).order_by("id")
    assert empty.stored_path is None
    assert empty.size_bytes == 0
    assert unknown.stored_path is not None
    assert unknown.stored_path.endswith(".unknown")
    assert broken.gzipped
    assert broken.stored_path is not None
    assert broken.stored_path.endswith(".unknown.gz")
    assert len(stored_files(data_dir)) == 2
    done = ImportBatch.objects.of(athlete).get(pk=batch.pk)
    assert done.status == BatchStatus.DONE.value
    assert done.report["failed"] == 3


@pytest.mark.django_db
def test_a_rolled_back_store_leaves_no_file_no_row_and_no_job(athlete: Athlete, data_dir: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    batch = batches.open_batch(athlete, ConnectionKind.FILE_UPLOAD)

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("the database went away")

    # Fails after the file was written, the row made and the job saved: everything goes.
    monkeypatch.setattr(batches, "count_received", boom)
    with pytest.raises(RuntimeError):
        store.store_file(athlete, ride(T0), batch)
    assert stored_files(data_dir) == []
    assert not RawFile.objects.of(athlete).exists()
    assert queued() == []


@pytest.mark.django_db
def test_a_full_disk_is_not_the_files_fault_it_fails_the_job_and_leaves_nothing_half_done(
        athlete: Athlete, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    batch, _ = store_all(athlete, ride(T0))
    real_replace = os.replace

    def replace_or_fail(src: str, dst: str) -> None:
        if str(dst).endswith(".streams.npz"):
            raise OSError(28, "No space left on device")
        real_replace(src, dst)

    monkeypatch.setattr(files.os, "replace", replace_or_fail)
    with pytest.raises(jobs.JobFailed, match=r"^internal_error$"):
        run_jobs()
    raw = RawFile.objects.of(athlete).get()
    # Marked as a failure no one expected (a recompute tries it again), not as a file the engine refused.
    assert (raw.status, raw.error_code) == ("failed", "internal_error")
    assert not Activity.objects.of(athlete).exists()
    assert [p.suffix for p in stored_files(data_dir)] == [".fit"]  # the raw file only: no streams, no temp
    assert ImportBatch.objects.of(athlete).get(pk=batch.pk).report["errors"] == {"internal_error": 1}


@pytest.mark.django_db
def test_a_missing_data_folder_while_processing_is_not_a_missing_file(athlete: Athlete, settings: object,
                                                                      tmp_path: Path) -> None:
    store_all(athlete, ride(T0))
    settings.TRAILDEN_DATA_DIR = tmp_path / "not-mounted"  # type: ignore[attr-defined]
    with pytest.raises(jobs.JobFailed):
        run_jobs()
    assert RawFile.objects.of(athlete).get().error_code == "internal_error"  # not raw_file_missing


@pytest.mark.django_db
def test_a_file_a_crash_left_behind_is_swept_and_the_others_stay(athlete: Athlete, data_dir: Path) -> None:
    store_and_process(athlete, ride(T0))
    kept = stored_files(data_dir)
    orphan = files.raw_path(athlete.pk, "ab" * 32, "fit", False)
    files.write_atomic(orphan, b"left by a crash")
    call_command("sweep_files", "--minutes", "60")  # too young: its transaction may be running
    assert files.absolute(orphan).exists()
    call_command("sweep_files", "--minutes", "0")
    assert stored_files(data_dir) == kept


@pytest.mark.django_db
def test_a_file_stored_while_the_sweep_runs_stays_whatever_the_minutes(athlete: Athlete,
                                                                      data_dir: Path) -> None:
    """The sweep reads the names the database knows once, then looks at the disk: a file written before that
    whose row is saved after it is on the disk and not in that list."""
    orphan = files.raw_path(athlete.pk, "ab" * 32, "fit", False)
    files.write_atomic(orphan, b"left by a crash")
    held: list[bool] = []

    def known_then_one_more(athlete_id: int) -> set[str]:
        known = sweep_files.referenced(athlete_id)
        store_and_process(athlete, ride(T0))
        for path in stored_files(data_dir):  # written before the sweep began; the row came after
            os.utime(path, (1_000_000_000, 1_000_000_000))
        return known

    def named(athlete_id: int, relative: str) -> bool:
        key = locks.file_key(athlete_id, relative.rsplit("/", 1)[1][:64]) & 0xFFFF_FFFF
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = %s "
                           "AND objid = %s AND granted", [locks.FILE_LOCK, key])
            held.append(cursor.fetchone() == (1,))
        return sweep_files.named(athlete_id, relative)

    removed = files.sweep(known_then_one_more, named, timedelta(0))
    raw = RawFile.objects.of(athlete).get()
    assert raw.stored_path is not None
    assert files.exists(raw.stored_path)
    assert files.exists(Activity.objects.of(athlete).get().streams_path)
    assert not files.exists(orphan)
    assert removed == 1  # the orphan alone
    assert held == [True, True, True]  # each one asked for again under its own lock: its writer is done
    assert len(stored_files(data_dir)) == 2


@pytest.mark.django_db
@pytest.mark.parametrize("packed", [False, True])
def test_a_stored_file_gone_from_the_disk_comes_back_when_it_is_imported_again(athlete: Athlete,
                                                                              packed: bool) -> None:
    data = ride(T0)
    store_and_process(athlete, data)
    raw = RawFile.objects.of(athlete).get()
    assert raw.stored_path is not None
    files.remove(raw.stored_path)
    again = gzip.compress(data) if packed else data
    _, (outcome,) = store_all(athlete, again)
    assert (outcome.result, outcome.raw_file_id) == ("duplicate", raw.pk)
    raw.refresh_from_db()
    assert raw.stored_path is not None
    assert files.read_bytes(raw.stored_path, 10**7) == again  # as it came now, under the name that says so
    assert (raw.gzipped, raw.stored_path.endswith(".gz"), raw.size_bytes) == (packed, packed, len(again))
    assert raw.status == "processed"
    assert queued() == []  # its workout has all it needs


@pytest.mark.django_db
def test_a_file_marked_as_gone_is_read_once_it_is_back(athlete: Athlete) -> None:
    data = ride(T0)
    store_all(athlete, data)
    raw = RawFile.objects.of(athlete).get()
    assert raw.stored_path is not None
    files.remove(raw.stored_path)
    run_jobs()
    raw.refresh_from_db()
    assert (raw.status, raw.error_code) == ("failed", "raw_file_missing")
    store_all(athlete, data)
    run_jobs()
    raw.refresh_from_db()
    assert (raw.status, raw.error_code) == ("processed", "")
    assert Activity.objects.of(athlete).get().start_time == T0
    # A file that is there is left alone.
    before = os.stat(files.absolute(raw.stored_path)).st_mtime_ns
    store_all(athlete, data)
    assert os.stat(files.absolute(raw.stored_path)).st_mtime_ns == before
    assert queued() == []


@pytest.mark.django_db
@pytest.mark.parametrize(("year", "comes"), [(1990, True), (2099, True), (1905, False), (2150, False),
                                             (9999, False)])
def test_a_workout_of_an_impossible_year_is_refused(athlete: Athlete, year: int, comes: bool) -> None:
    """One in the year 9999 made the fitness job work out millions of days, until the worker had no memory
    left. A watch whose clock was reset (1990) still brings its workout."""
    _, (outcome,) = store_all(athlete, run(T0.replace(year=year), fmt="gpx"))
    found = processing.process_raw_file(athlete.pk, outcome.raw_file_id)
    assert (found.result, found.code) == (("processed", "") if comes else ("failed", "invalid_input"))
    assert Activity.objects.of(athlete).exists() is comes
    raw = RawFile.objects.of(athlete).get()
    assert raw.stored_path is not None
    assert files.exists(raw.stored_path)


@pytest.mark.django_db
def test_a_closed_batch_takes_no_more_files(athlete: Athlete, data_dir: Path) -> None:
    batch, _ = store_all(athlete, ride(T0))
    with pytest.raises(store.BatchClosed):
        store.store_file(athlete, ride(T0 + days(1)), batch)
    assert RawFile.objects.of(athlete).count() == 1


@pytest.mark.django_db
def test_without_its_data_folder_nothing_is_stored(athlete: Athlete, settings: object,
                                                   tmp_path: Path) -> None:
    settings.TRAILDEN_DATA_DIR = tmp_path / "not-mounted"  # type: ignore[attr-defined]
    batch = batches.open_batch(athlete, ConnectionKind.FILE_UPLOAD)
    with pytest.raises(files.StorageError, match="data_dir_missing"):
        store.store_file(athlete, ride(T0), batch)
    assert not (tmp_path / "not-mounted").exists()
    assert not RawFile.objects.of(athlete).exists()


@pytest.mark.django_db
def test_a_processed_file_is_not_read_again_by_a_second_job(athlete: Athlete) -> None:
    _, outcomes = store_and_process(athlete, ride(T0))
    before = ActivityLoad.objects.of(athlete).get()
    jobs.process_raw_file(athlete_id=athlete.pk, raw_file_id=outcomes[0].raw_file_id)
    after = ActivityLoad.objects.of(athlete).get()
    assert after.computed_at == before.computed_at
    assert Activity.objects.of(athlete).count() == 1


@pytest.mark.django_db(transaction=True)
def test_a_real_worker_turns_a_stored_file_into_an_activity(athlete: Athlete) -> None:
    """The whole path through the command the NAS runs: store, a worker, the activity, the cleanup."""
    app.perform_import_paths()
    try:
        thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0})
        store_all(athlete, ride(T0))
        call_command("procrastinate", "worker", "--one-shot")
        activity = Activity.objects.of(athlete).get()
        assert ActivityLoad.objects.of(athlete).get(activity=activity).picked_method == "power"
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM procrastinate_jobs WHERE task_name = %s", [PROCESS_TASK])
            assert cursor.fetchone() == (0,)  # a finished job is deleted
        assert ImportBatch.objects.of(athlete).get().status == BatchStatus.DONE.value
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")


def test_a_raw_path_is_content_addressed_and_never_leaves_the_data_folder() -> None:
    sha = "0f" * 32
    assert files.raw_path(7, sha, "gpx", True) == f"workouts/7/0f/{sha}.gpx.gz"
    assert files.streams_path(7, sha) == f"workouts/7/0f/{sha}.streams.npz"
    for bad in ("../x", "/etc/passwd", f"workouts/7/0f/../../{sha}", f"workouts/7/0f/.{sha}.tmp", "workouts"):
        with pytest.raises(files.StorageError):
            files.absolute(bad)
    with pytest.raises(files.StorageError):
        files.raw_path(7, "not-a-hash", "fit", False)
