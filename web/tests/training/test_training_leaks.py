"""Nothing from inside a file reaches a log: not during an import, not after it, not when a job fails.

Marker values are planted in the files (the device's product name and serial number, a GPX track name, TCX
notes, a position, a broken file's text, the watch's offset from UTC), in the source id, in the athlete's home
time zones, and in the text of an error no one expected. Every logger is read at DEBUG while a real worker
imports, a threshold change recomputes, a home-zone change marks the fitness rows (step 5b) and the records
(step 5c) and their jobs work them out, and the recompute and sweep commands run. None of the markers may show
up in the log, the commands' output, a stored error code or a batch report; nor may a workout's day (the
fitness mark's day), a stored fitness number, or a record's key or value. A job's arguments are ids only.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import connection
from training_helpers import run_jobs, store_all

from trailden_engine.testing.synth import Leg, Scenario, to_fit, to_gpx, to_tcx
from trailden_web.core.models import Athlete
from trailden_web.training import batches, days, files, fitness, jobs, records, store, thresholds
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.jobs import (
    PROCESS_TASK,
    RECOMPUTE_FITNESS_TASK,
    RECOMPUTE_LOAD_TASK,
    RECOMPUTE_RECORDS_TASK,
)
from trailden_web.training.models import (
    Achievement,
    Activity,
    BestEffort,
    FitnessRecomputeMark,
    ImportBatch,
    MetricSnapshot,
    RawFile,
    RecordsRecomputeMark,
)

T0 = Scenario((Leg(600, 3.0),)).start
LAT, LON = 11.11223344, 22.33445566
SERIAL = 3_141_592_653
# The watch's offset (UTC-9:30) and the home zone say where the athlete was. The offset in minutes (-570) is
# looked for apart, with its sign and as a whole number: a bare 570 could be a job's id.
OFFSET_S = -(9 * 3600 + 30 * 60)
HOME_ZONE = "Pacific/Chatham"
# A second home zone, 24:45 behind the first: the days of the files without an offset move (step 5b).
SECOND_ZONE = "Pacific/Pago_Pago"
MARKERS = ("PLANTEDPRODUCTq7", "PLANTEDTITLEq7", "PLANTEDNOTESq7", "PLANTEDBROKENq7", "PLANTEDSOURCEq7",
           "PLANTEDOSERRORq7", str(SERIAL), "11.1122", "22.3344", "11,1122", "22,3344", str(OFFSET_S),
           "-9:30", "-09:30", "Chatham", "Pago")
# The local days of the workouts (under either zone), the fitness mark's among them, in every form a log
# could print them.
DAYS = tuple(f"2025-12-{d}" for d in (30, 31)) + tuple(f"2026-01-0{d}" for d in range(1, 6))
DAY_FORMS = (*DAYS, "datetime.date(", "date(2026", "date(2025")


def planted_files() -> list[bytes]:
    legs = (Leg(900, 3.1, 150, cadence=84, climb_m=15.0),)
    return [
        to_fit(Scenario(legs, "running", start=T0, origin=(LAT, LON), serial_number=SERIAL,
                        product_name=MARKERS[0], utc_offset_s=OFFSET_S)),
        to_gpx(Scenario(legs, "running", start=T0.replace(day=2), origin=(LAT, LON), title=MARKERS[1])),
        to_tcx(Scenario(legs, "running", start=T0.replace(day=3), origin=(LAT, LON), title=MARKERS[2])),
        f'<?xml version="1.0"?><gpx><trk><name>{MARKERS[3]}</name><trkpt lat="{LAT}"'.encode(),
        to_fit(Scenario(legs, "running", start=T0.replace(day=4), origin=(LAT, LON),
                        serial_number=SERIAL + 1)),
    ]


def job_arguments() -> list[dict[str, object]]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT args FROM procrastinate_jobs WHERE status = 'todo' ORDER BY id")
        return [json.loads(a) if isinstance(a, str) else a for (a,) in cursor.fetchall()]


def job_names() -> list[str]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT task_name FROM procrastinate_jobs WHERE status = 'todo' ORDER BY id")
        return [name for (name,) in cursor.fetchall()]


def stored_numbers(athlete: Athlete) -> list[str]:
    """The stored fitness numbers, as Python prints them: long enough not to be anything else by chance."""
    values = MetricSnapshot.objects.of(athlete).exclude(key="load").values_list("value", flat=True)
    return sorted({repr(v) for v in values if len(repr(v)) >= 8})


def record_markers(athlete: Athlete) -> list[str]:
    """The stored records (step 5c): every key (a hash of guessable things), and the values of the entries and
    of the best efforts' own totals, as Python prints them (long enough not to be anything else by chance)."""
    rows = Achievement.objects.of(athlete).values_list("key", "value")
    sums = BestEffort.objects.of(athlete).values_list("distance_m", "climb_m")
    values = {v for _, v in rows} | {v for pair in sums for v in pair if v is not None}
    return sorted({key for key, _ in rows} | {repr(v) for v in values if len(repr(v)) >= 8})


@pytest.mark.django_db(transaction=True)
def test_no_planted_marker_reaches_a_log(athlete: Athlete, caplog: pytest.LogCaptureFixture,
                                         capsys: pytest.CaptureFixture[str],
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    caplog.set_level(logging.DEBUG)
    out = io.StringIO()
    planted = planted_files()
    failing = hashlib.sha256(planted[-1]).hexdigest()  # the last good file: its streams never get written
    real_replace = os.replace

    def replace_or_fail(src: str, dst: str, *args: object, **kwargs: object) -> None:
        # A failure no one expected (a full disk), at the real place, with a value in its text.
        if str(dst).endswith(f"{failing}.streams.npz"):
            raise OSError(28, f"No space left on device: '/srv/{MARKERS[5]}/{LAT}'", str(dst))
        real_replace(src, dst, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(files.os, "replace", replace_or_fail)
    try:
        days.set_home_zone(athlete, HOME_ZONE)
        thresholds.type_in(athlete, T0.replace(month=1), {"run.critical_speed": 3.5, "run.max_hr": 190.0,
                                                          "run.threshold_hr": 170.0})
        batch = batches.open_batch(athlete, ConnectionKind.FILE_UPLOAD)
        for data in planted:
            store.store_file(athlete, data, batch, source_id=MARKERS[4])
        batches.close_batch(athlete, batch)
        arguments, names = job_arguments(), job_names()
        call_command("procrastinate", "worker", "--one-shot")
        # After the import: a threshold change and its job, a home-zone change and the fitness job, a
        # recompute, a sweep.
        thresholds.type_in(athlete, T0, {"run.critical_speed": 3.7})
        arguments, names = arguments + job_arguments(), names + job_names()
        call_command("procrastinate", "worker", "--one-shot")
        days.set_home_zone(athlete, SECOND_ZONE)
        mark = FitnessRecomputeMark.objects.of(athlete).get()
        assert mark.since is not None
        assert mark.since.isoformat() in DAYS  # the mark holds a day: it must not reach a log
        arguments, names = arguments + job_arguments(), names + job_names()
        call_command("procrastinate", "worker", "--one-shot")
        assert not FitnessRecomputeMark.objects.of(athlete).exists()
        numbers = stored_numbers(athlete)
        keys = record_markers(athlete)
        call_command("recompute", "--all", stdout=out)
        call_command("sweep_files", "--minutes", "0", stdout=out)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")

    # A job's arguments are ids only (Procrastinate logs them): the fitness job's too.
    assert names == [PROCESS_TASK] * 5 + [RECOMPUTE_LOAD_TASK, RECOMPUTE_FITNESS_TASK, RECOMPUTE_RECORDS_TASK]
    assert [sorted(a) for a in arguments] == [["athlete_id", "raw_file_id"]] * 5 + [["athlete_id"]] * 3
    assert all(type(value) is int for a in arguments for value in a.values())
    assert len(numbers) >= 5  # the fitness rows were there, with numbers worth looking for
    # The offset and the zone were really there (the test is meaningless otherwise), and were used.
    planted_run = Activity.objects.of(athlete).get(start_time=T0)
    assert planted_run.utc_offset_min == OFFSET_S // 60
    # 08:00 UTC on 1 January is 22:30 on 31 December at UTC-9:30.
    assert days.days_of(athlete, [planted_run])[planted_run.pk] == (T0 - timedelta(days=1)).date()
    codes = dict(RawFile.objects.of(athlete).order_by("id").values_list("id", "error_code"))
    # The file that failed for no fault of its own is marked so; the recompute tried it again and went on.
    assert sorted(codes.values()) == ["", "", "", "internal_error", "xml_malformed"]
    assert "activities=3 retried=0 failed=2 errors=internal_error=1, xml_malformed=1" in out.getvalue()
    report = ImportBatch.objects.of(athlete).get().report
    # The unexpected failure was logged, by its class name only, and the job counted as failed.
    assert "process_raw_file failed: StorageError" in caplog.text
    assert "failed: StorageError" in caplog.text.split("process_raw_file failed", 1)[1]  # the recompute too
    assert "JobFailed: internal_error" in caplog.text
    printed = capsys.readouterr()
    everything = "\n".join([caplog.text, out.getvalue(), printed.out, printed.err, json.dumps(report),
                            json.dumps(codes),
                            *(str(r.msg) for r in caplog.records), *(repr(r.args) for r in caplog.records)])
    assert len(keys) >= 10  # the records were there, with keys and values worth looking for
    for marker in (*MARKERS, *DAY_FORMS, *numbers, *keys):
        assert marker not in everything, marker
    assert not re.search(r"(?<!\w)-570(?!\d)", everything)  # the offset in minutes, never inside an id
    assert "fitness rows of athlete" in caplog.text  # the fitness job logged, in counts only
    assert "records of athlete" in caplog.text  # and the records job


@pytest.mark.django_db
def test_a_failing_fitness_job_logs_its_class_name_only(athlete: Athlete, caplog: pytest.LogCaptureFixture,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    caplog.set_level(logging.DEBUG)
    planted = "PLANTEDFITNESSq7 on 2026-01-01: fitness 41.98765432"

    def boom(*args: object, **kwargs: object) -> object:
        raise RuntimeError(planted)  # a failure no one expected, with a day and a value in its text

    monkeypatch.setattr(fitness, "run_model", boom)
    store_all(athlete, to_fit(Scenario((Leg(900, 3.1, 150, cadence=84),), "running", start=T0)))
    with pytest.raises(jobs.JobFailed, match=r"^internal_error$"):
        run_jobs()
    assert "recompute_fitness failed: RuntimeError" in caplog.text
    assert FitnessRecomputeMark.objects.of(athlete).exists()  # left for the next change, or the next update
    everything = "\n".join([caplog.text, *(str(r.msg) for r in caplog.records),
                            *(repr(r.args) for r in caplog.records)])
    for marker in ("PLANTEDFITNESSq7", "2026-01-01", "41.98765432"):
        assert marker not in everything, marker


@pytest.mark.django_db
def test_a_failing_records_job_logs_its_class_name_only(athlete: Athlete, caplog: pytest.LogCaptureFixture,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    caplog.set_level(logging.DEBUG)
    planted = "PLANTEDRECORDSq7 0123456789abcdef0123456789abcdef on 2026-01-01: 1234.56789"

    def boom(*args: object, **kwargs: object) -> object:
        raise RuntimeError(planted)  # a failure no one expected, with a key, a day and a value in its text

    monkeypatch.setattr(records, "records_of", boom)
    store_all(athlete, to_fit(Scenario((Leg(900, 3.1, 150, cadence=84),), "running", start=T0)))
    with pytest.raises(jobs.JobFailed, match=r"^internal_error$"):
        run_jobs()
    assert "recompute_records failed: RuntimeError" in caplog.text
    assert RecordsRecomputeMark.objects.of(athlete).exists()  # left for the next change, or the next update
    everything = "\n".join([caplog.text, *(str(r.msg) for r in caplog.records),
                            *(repr(r.args) for r in caplog.records)])
    for marker in ("PLANTEDRECORDSq7", "0123456789abcdef", "2026-01-01", "1234.56789"):
        assert marker not in everything, marker
