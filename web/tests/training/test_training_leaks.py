"""Nothing from inside a file reaches a log: not during an import, not after it, not when a job fails.

Marker values are planted in the files (the device's product name and serial number, a GPX track name, TCX
notes, a position, a broken file's text, the watch's offset from UTC), in the source id, in the athlete's home
time zones, and in the text of an error no one expected. Every logger is read at DEBUG while a real worker
imports, a threshold change recomputes, a home-zone change marks the fitness rows (step 5b) and the records
(step 5c) and their jobs work them out, and the recompute and sweep commands run. None of the markers may show
up in the log, the commands' output, a stored error code or a batch report; nor may a workout's day (the
fitness mark's day), a stored fitness number, a threshold value typed on the page (one is refused, one taken
back), or a record's key or value. A job's arguments are ids only.

The route lines (step 7) put positions in the database: every stored latitude, longitude and box value is
looked for too, in the log, the commands' output, the status report and in what the page readers print
(``display_read``: they return the places, and print counts). A route that fails in the middle (inside the
engine, in our own code as its row is written, in a recompute, in a reader of a broken row) logs and says no
position. The leaks of a position are counted into a local, so not even this test's failure prints one.

The swim check (``swim_check``) reads the stored files of the swims again: planted times, distances, names,
a serial, positions and the day, in made-up pool and GPS swims, and the failures a file can have, must not
show in its output or its log; and the same swims of a second athlete print the same text (no id in it).

A pool swim's lengths (swim records fix): the times of its lengths, its swim times and its race clocks (the
stored efforts' ``race_s``, the records' ``race_s``) are looked for in the same test, in the check's output
and log and in what the import of those swims logged.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from django.core.management import call_command
from django.db import connection, transaction
from training_helpers import run_jobs, store_all

from trailden_engine.display import columns_and_rows, unpacked
from trailden_engine.errors import EngineError
from trailden_engine.testing.synth import Leg, Scenario, pool_lengths, to_fit, to_gpx, to_tcx
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import (
    batches,
    days,
    display_read,
    entered,
    explored_read,
    files,
    fitness,
    home_cards,
    home_read,
    jobs,
    locks,
    processing,
    recompute,
    records,
    records_read,
    routes,
    store,
    swim_check,
    thresholds,
)
from trailden_web.training.codes import HOME_CARD_KEYS, RECORDS_FINE, RECORDS_LEFT_OUT, ConnectionKind
from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.jobs import (
    PROCESS_TASK,
    RECOMPUTE_FITNESS_TASK,
    RECOMPUTE_LOAD_TASK,
    RECOMPUTE_RECORDS_TASK,
)
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityEdit,
    ActivityRoute,
    BestEffort,
    FitnessRecomputeMark,
    ImportBatch,
    MetricSnapshot,
    RawFile,
    RecordsRecomputeMark,
    SourceConnection,
    SourceRecord,
    ThresholdEntry,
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


# Threshold values typed on the page, one of them refused, one taken back.
TYPED = (3.71828, 191.0, 199.0, 241.6180)  # heart rates in whole beats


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


def route_markers(athlete: Athlete) -> list[str]:
    """Every stored position of the routes (step 7): each latitude, longitude and box value as Python prints
    it, and to four decimals (long enough not to be anything else by chance)."""
    values: set[float] = set()
    for row in ActivityRoute.objects.of(athlete):
        values |= {v for v in (row.south, row.west, row.north, row.east) if v is not None}
        for line in (row.detail, row.overview):
            for segment in (line or {}).get("segments", ()):
                values |= set(segment["lat"]) | set(segment["lon"])
    forms = {repr(v) for v in values} | {f"{v:.4f}" for v in values}
    return sorted(form for form in forms if len(form) >= 7) + square_markers(athlete)


def square_markers(athlete: Athlete) -> list[str]:
    """The squares of the explored areas, as they could be printed: the stored bytes (and as hexadecimal), a
    square's own number, and its column beside its row. A column alone is four digits: anything."""
    found = set()
    rows = ActivityRoute.objects.of(athlete).filter(squares__isnull=False)
    for stored in rows.values_list("squares", flat=True):
        squares = unpacked(bytes(stored))
        columns, rows = (one.tolist() for one in columns_and_rows(squares))
        found |= {str(one) for one in squares.tolist()}
        found |= {f"{c}{between}{r}" for c, r in zip(columns, rows, strict=True)
                  for between in (", ", ",", "/", " ")}
        if stored:
            found |= {bytes(stored).hex(), repr(bytes(stored))[2:-1]}
    return sorted(found)


def reader_texts(athlete: Athlete) -> tuple[list[str], int]:
    """What the page readers print for every workout (the route, the heatmap and its detailed lines, the
    chart), and how many of their points hold the planted place (the readers return it: the test is
    meaningless otherwise)."""
    texts: list[str] = []
    held = 0
    world = display_read.heatmap(athlete, (-90.0, -180.0, 90.0, 180.0))
    detail = display_read.heatmap_detail(athlete, (-90.0, -180.0, 90.0, 180.0))
    found: display_read.Heatmap | display_read.HeatmapDetail
    for found in (world, detail):
        texts += [repr(found), str(found), *(repr(line) for line in found.lines),
                  *(repr(segment) for line in found.lines for segment in line.segments)]
        held += sum(str(segment.coordinates()).count("11.11")
                    for line in found.lines for segment in line.segments)
    for activity_id in Activity.objects.of(athlete).values_list("id", flat=True):
        found = display_read.route(athlete, activity_id)
        chart = display_read.chart(athlete, activity_id)
        texts += [repr(found), str(found), repr(chart), str(chart)]
        if found is not None and found.route is not None and found.route.detail is not None:
            texts += [repr(found.route.detail), repr(found.route.detail.segments)]
            held += str(found.route.to_dict()).count("11.11")
    areas = explored_read.explored(athlete)
    texts += [repr(areas), str(areas), repr(areas.squares), repr(areas.visits),
              repr(explored_read.ladder(athlete))]
    held += len(areas.squares)
    return texts, held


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
        # What the page does: values typed for a day, a refused one, a slip taken back, both lists made.
        now = datetime(2026, 2, 1, tzinfo=UTC)
        pair = {"run.critical_speed": TYPED[0], "run.max_hr": TYPED[1]}
        thresholds.set_values(athlete, pair, T0.date(), now=now)
        with pytest.raises(thresholds.ThresholdRefused) as refused:
            thresholds.set_values(athlete, {"run.threshold_hr": TYPED[2]}, T0.date(), now=now)
        slip = thresholds.set_values(athlete, {"ride.ftp": TYPED[3]}, T0.date(), now=now)
        assert len(slip.entries) == 4
        taken = ThresholdEntry.objects.of(athlete).get(key="ride.ftp")
        assert thresholds.remove_entry(athlete, taken.pk, taken.value)
        for which in thresholds.Offers:
            thresholds.offers(athlete, which, now)
        for card in HOME_CARD_KEYS:  # every card, so the first page has every number it can have
            home_cards.set_card(athlete, card, True, now=now)
        home_cards.not_now(athlete, "swim", now=now)
        home_read.home(athlete, now=now)  # the first page: his days, records and loads, none of it logged
        # The milestones, and what they print as: their days, sums and workouts are in neither.
        steps = records_read.milestones_since(athlete, date.min)
        summed = repr(records_read.milestones(athlete, now=now)) + repr(steps)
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
        places = route_markers(athlete)
        shown, held = reader_texts(athlete)
        call_command("route_check", stdout=out)  # it compares those very lines, and prints counts
        assert "Runs: 3 with a line" in out.getvalue()
        call_command("recompute", "--all", stdout=out)
        call_command("sweep_files", "--minutes", "0", stdout=out)
        # A stored file lost from the disk, and imported again.
        lost = RawFile.objects.of(athlete).get(source__activity__start_time=T0)
        assert lost.stored_path is not None
        files.remove(lost.stored_path)
        store.store_file(athlete, planted[0], batches.open_batch(athlete, ConnectionKind.FILE_UPLOAD),
                         source_id=MARKERS[4])
        assert files.exists(lost.stored_path)
        call_command("status_report", stdout=out)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")

    # A job's arguments are ids only (Procrastinate logs them): the fitness job's too.
    assert names == [PROCESS_TASK] * 5 + [RECOMPUTE_LOAD_TASK] * 4 + [RECOMPUTE_FITNESS_TASK,
                                                                      RECOMPUTE_RECORDS_TASK]
    assert [sorted(a) for a in arguments] == [["athlete_id", "raw_file_id"]] * 5 + [["athlete_id"]] * 6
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
    report = ImportBatch.objects.of(athlete).get(pk=batch.pk).report
    # The unexpected failure was logged, by its class name only, and the job counted as failed.
    assert "process_raw_file failed: StorageError" in caplog.text
    assert "failed: StorageError" in caplog.text.split("process_raw_file failed", 1)[1]  # the recompute too
    assert "JobFailed: internal_error" in caplog.text
    printed = capsys.readouterr()
    everything = "\n".join([caplog.text, out.getvalue(), printed.out, printed.err, json.dumps(report),
                            json.dumps(codes), *shown, summed,
                            *(str(r.msg) for r in caplog.records), *(repr(r.args) for r in caplog.records),
                            str(refused.value), repr(refused.value)])
    # The routes held the planted place, in the database and in what the readers return (a count in a local:
    # an assert that named the list would print it). The made-up lines run due north: two points a line.
    forms = len(places)
    assert forms >= 4
    assert held >= 3
    assert ActivityRoute.objects.of(athlete).filter(detail__isnull=False).count() == 3
    leaked = sum(1 for place in places if place in everything)
    assert leaked == 0
    assert len(keys) >= 10  # the records were there, with keys and values worth looking for
    for marker in (*MARKERS, *DAY_FORMS, *numbers, *keys, *map(repr, TYPED)):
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


@pytest.mark.django_db
def test_a_route_that_fails_in_the_middle_says_no_position(athlete: Athlete, caplog: pytest.LogCaptureFixture,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """A failure with the place in its text: inside the engine (its guard keeps the class name; the workout is
    kept without a route), in our own code as the row is written (the job fails with the class name only, and
    so does a recompute), and in a reader of a broken row (the engine's fixed code)."""
    caplog.set_level(logging.DEBUG)
    planted = f"PLANTEDROUTEq7: no line through {LAT}, {LON}"

    def boom(*args: object, **kwargs: object) -> object:
        raise ValueError(planted)  # what a library's message could say

    def legs(day: int) -> bytes:
        return to_fit(Scenario((Leg(900, 3.1, 150, cadence=84),), "running", start=T0.replace(day=day),
                               origin=(LAT, LON)))

    errors: list[str] = []
    with monkeypatch.context() as patch:  # inside the engine
        patch.setattr("trailden_engine.display.route.simplify", boom)
        store_all(athlete, legs(1))
        run_jobs()
    first = Activity.objects.of(athlete).get()
    assert not ActivityRoute.objects.of(athlete).exists()
    assert f"activity {first.pk}: route not worked out: internal_error" in caplog.text
    with monkeypatch.context() as patch:  # in our own code, as the row is written: the job and a recompute
        patch.setattr(routes, "route_columns", boom)
        store_all(athlete, legs(2))
        with pytest.raises(jobs.JobFailed) as failed:
            run_jobs()
        errors.append(str(failed.value))
        recompute.recompute_stale(athlete.pk)
    assert "process_raw_file failed: ValueError" in caplog.text
    assert "failed: ValueError" in caplog.text.split("process_raw_file failed", 1)[1]  # the recompute's
    assert Activity.objects.of(athlete).count() == 1  # the failing file got none
    recompute.recompute_stale(athlete.pk)  # nothing fails now: both workouts get their routes
    assert ActivityRoute.objects.of(athlete).filter(detail__isnull=False).count() == 2
    row = ActivityRoute.objects.of(athlete).get(activity=first)
    assert row.detail is not None
    segments = row.detail["segments"]
    broken = {**row.detail, "segments": [{**segments[0], "lat": [str(v) for v in segments[0]["lat"]]}]}
    ActivityRoute.objects.of(athlete).filter(pk=row.pk).update(detail=broken)
    with pytest.raises(EngineError) as caught:
        display_read.route(athlete, first.pk)
    errors += [str(caught.value), repr(caught.value), json.dumps(caught.value.report())]
    everything = "\n".join([caplog.text, *errors, *(str(r.msg) for r in caplog.records),
                            *(repr(r.args) for r in caplog.records)])
    leaked = sum(1 for marker in ("PLANTEDROUTEq7", "11.1122", "22.3344", "11,1122", "22,3344")
                 if marker in everything)
    assert leaked == 0


# --- the swim check (swim_check) -------------------------------------------------------------------------

SWIM_START = datetime(2031, 7, 15, 6, 7, tzinfo=UTC)
SWIM_SERIAL = 2_718_281_828
SWIM_POOL_M = 31.17
SWIM_MARKERS = ("PLANTEDSWIMPRODUCTq7", "PLANTEDSWIMTITLEq7", "PLANTEDSWIMNAMEq7", "PLANTEDENTEREDq7",
                "PLANTEDCORRUPTq7", "PLANTEDBOOMq7", str(SWIM_SERIAL), str(SWIM_SERIAL + 1), "31.17", "31,17",
                "11.1122", "22.3344", "11,1122", "22,3344")
# The days and the time of day of the swims (the year may show: the check counts by year), in the forms a
# date or a time could be printed.
SWIM_WHEN = ("2031-07-", "06:07", "6:07", "datetime", "date(",
             *(form for day in range(15, 22) for form in (f"07-{day}", f"{day}.07", f"07/{day}", f"Jul {day}",
                                                         f"{day} Jul")))
# The pool swim's times from its active lengths, worked out here by hand (whole lengths of 31.17 m in 23 s, a
# rest of 17 s after every 7): 100 m, 4 lengths, 92 s on both clocks; 400 m, 13 lengths, 299 s on swim time
# and 316 s on the race clock (one rest); 1500 m, 49 lengths, 1127 s and 1229 s (six rests); the whole swim
# 1315 s. The engine stores exactly these (the effort's value is swim time, its race clock next to it). The
# stored times of the swim that is read are then set to differ by known amounts: its values
# (``SWIM_PLANTED``) 113.7 s slower than swim time at 100 m, 96.7 s faster at 400 m, 215.7 s slower at 1500 m;
# its race clocks (``SWIM_PLANTED_RACE``) 61.9 s slower at 100 m, 61.9 s faster at 400 m, and 0.4 s off at
# 1500 m (the same). The two pool swims that are not read get a 1500 m of 1208.6 s (81.6 s slower than their
# lengths), so the record is theirs. Every one of these is looked for, as a decimal and as a whole number.
SWIM_PLANTED = {"100m": 92.0 + 113.7, "400m": 299.0 - 96.7, "1500m": 1127.0 + 215.7}
SWIM_PLANTED_RACE = {"100m": 92.0 + 61.9, "400m": 316.0 - 61.9, "1500m": 1229.0 + 0.4}
SWIM_PLANTED_OTHERS = 1127.0 + 81.6
SWIM_TIMES = ("20:29", "18:47", "21:55", "1:32", "4:59", "5:16", "20:09", "2:34", "4:14", "205.7", "202.3",
              "1342.7", "113.7", "96.7", "215.7", "153.9", "254.1", "1229.4", "61.9", "1208.6", "81.6")
SWIM_WHOLE = (92, 299, 316, 1127, 1229, 1315, 206, 202, 1343, 114, 97, 113, 216, 154, 254, 62, 61, 1209, 82)


def planted_swims(athlete: Athlete) -> tuple[bytes, bytes]:
    """Stores the planted swims for ``athlete`` and reads them (the real jobs), names one by his own edit,
    adds a swim by hand with a planted name, then breaks two of the stored files: one is gone, one holds
    other bytes. Returns the bytes of the pool swim that is read and of the GPS swim whose decoding fails (a
    second GPS swim reads)."""
    pool = pool_lengths(52, SWIM_POOL_M, 23, rest_every=7, rest_s=17, heart_rate=129)

    def pool_swim(day: int, serial: int, distance: bool) -> bytes:
        return to_fit(Scenario(pool, "swimming", "lap_swimming", start=SWIM_START.replace(day=day),
                               origin=None, start_altitude_m=None, serial_number=serial,
                               product_name=SWIM_MARKERS[0], device_distance=distance, lengths=True,
                               pool_length_m=SWIM_POOL_M))

    open_water = (Leg(1000, 1.21, 131),)
    read_pool = pool_swim(15, SWIM_SERIAL, True)
    broken_gps = to_fit(Scenario(open_water, "swimming", "open_water", start=SWIM_START.replace(day=18),
                                 origin=(LAT, LON), serial_number=SWIM_SERIAL + 1,
                                 product_name=SWIM_MARKERS[0]))
    swims = [read_pool, pool_swim(16, SWIM_SERIAL, False), pool_swim(17, SWIM_SERIAL, True), broken_gps,
             to_gpx(Scenario(open_water, "swimming", start=SWIM_START.replace(day=19), origin=(LAT, LON),
                             title=SWIM_MARKERS[1])),
             to_fit(Scenario(open_water, "swimming", "open_water", start=SWIM_START.replace(day=21),
                             origin=(LAT, LON), serial_number=SWIM_SERIAL, product_name=SWIM_MARKERS[0]))]
    _, outcomes = store_all(athlete, *swims, kind=ConnectionKind.GARMIN_EXPORT)
    run_jobs()
    raw = {outcome.raw_file_id: RawFile.objects.of(athlete).get(pk=outcome.raw_file_id)
           for outcome in outcomes}
    first = Activity.objects.of(athlete).get(sources__raw_file_id=outcomes[0].raw_file_id)
    processing.save_edit(first, name=SWIM_MARKERS[2], sport_override="", rpe=None)
    # His word on two swims' records (swim records fix, part 2): the last GPS swim left out, the GPX one fine.
    for outcome, word in ((outcomes[5], RECORDS_LEFT_OUT), (outcomes[4], RECORDS_FINE)):
        swim = Activity.objects.of(athlete).get(sources__raw_file_id=outcome.raw_file_id)
        assert processing.set_records_choice(athlete.pk, swim.pk, word) == processing.CHOICE_SET
        # "Not training" and back: nothing of the workout in a log either.
        assert processing.set_not_training(athlete.pk, swim.pk, True)
        run_jobs()
        assert processing.set_not_training(athlete.pk, swim.pk, False)
    run_jobs()  # the records job "left out" saved
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        hand, _ = SourceConnection.objects.of(athlete).get_or_create(
            athlete=athlete, kind=ConnectionKind.STRAVA_ARCHIVE.value)
        entered.create(hand, f"hand-{SWIM_SERIAL}", SWIM_MARKERS[3], EnteredWorkout(
            start=SWIM_START.replace(day=20), family="swim", sport="Swim", indoor=True, elapsed_s=1987.0,
            moving_s=1876.0, distance_m=1543.0, climb_m=None, rating=None))
    # The engine stored the lengths' own times, on both clocks, for all three pool swims.
    pools = [Activity.objects.of(athlete).get(sources__raw_file_id=outcome.raw_file_id)
             for outcome in outcomes[:3]]
    for activity in pools:
        stored = {effort["code"]: (effort["value"], effort.get("race_s"))
                  for effort in BestEffort.objects.of(athlete).get(activity=activity).data["efforts"]}
        assert stored["distance:100m"] == (92.0, 92.0)
        assert stored["distance:400m"] == (299.0, 316.0)
        assert stored["distance:1500m"] == (1127.0, 1229.0)
    # The stored times of the pool swim that is read, set to known ones (``SWIM_PLANTED``, its race clocks
    # ``SWIM_PLANTED_RACE``); the 1500 m of the other two (``SWIM_PLANTED_OTHERS``); and the records worked
    # out again from them.
    for activity in pools:
        row = BestEffort.objects.of(athlete).get(activity=activity)
        for effort in row.data["efforts"]:
            name = effort["code"].removeprefix("distance:")
            if activity == first and name in SWIM_PLANTED:
                effort["value"], effort["race_s"] = SWIM_PLANTED[name], SWIM_PLANTED_RACE[name]
            elif activity != first and name == "1500m":
                effort["value"] = SWIM_PLANTED_OTHERS
        BestEffort.objects.of(athlete).filter(pk=row.pk).update(data=row.data)
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        records.recompute(athlete.pk)
    changed, gone = (raw[outcomes[1].raw_file_id].stored_path, raw[outcomes[2].raw_file_id].stored_path)
    assert changed is not None
    assert gone is not None
    files.absolute(changed).write_bytes(f"{SWIM_MARKERS[4]} at {LAT}, {LON}".encode())
    files.absolute(gone).unlink()
    return read_pool, broken_gps


def stored_swim_values(athlete: Athlete) -> list[str]:
    """The stored times, distances and speeds of the athlete's workouts and their best efforts, as Python
    prints them and rounded (long enough not to be a count by chance)."""
    values: set[float] = set()
    columns = ("elapsed_s", "timer_s", "distance_m", "avg_speed_mps")
    for row in Activity.objects.of(athlete).values_list(*columns):
        values |= {v for v in row if v is not None}
    for data in BestEffort.objects.of(athlete).values_list("data", flat=True):
        values |= {e[key] for e in data["efforts"] for key in ("value", "start_s", "race_s")
                   if e.get(key) is not None}
        values |= {v for v in (data["distance_m"], data["moving_s"]) if v}
    for row in Achievement.objects.of(athlete).filter(family="swim").values_list("value", "race_s"):
        values |= {v for v in row if v is not None}
    forms = {repr(float(v)) for v in values} | {f"{v:.1f}" for v in values} | {f"{v:.2f}" for v in values}
    return sorted(form for form in forms if len(form) >= 6)


@pytest.mark.django_db(transaction=True)
def test_the_swim_check_prints_no_planted_value(athlete: Athlete, other_athlete: Athlete,
                                                caplog: pytest.LogCaptureFixture,
                                                capsys: pytest.CaptureFixture[str],
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """Planted values (times, distances, names, a serial, positions, the day) in made-up pool and GPS swims,
    with the failures a file can have (gone, other bytes, a library error with values in its text): none of
    them is printed or logged by ``swim_check``. The same swims stored for a second athlete print the same
    text: no id, of a row or of the athlete, is in it."""
    caplog.set_level(logging.DEBUG)
    real_decode = swim_check.decode_fit
    outputs: list[str] = []
    try:
        read_pool, broken_gps = planted_swims(athlete)
        planted_swims(other_athlete)
        broken = hashlib.sha256(broken_gps).hexdigest()

        def decode_or_fail(data: bytes, *args: Any, **kwargs: Any) -> dict[str, list[dict[str, Any]]]:
            if hashlib.sha256(data).hexdigest() == broken:  # a library failure, with values in its text
                raise RuntimeError(f"{SWIM_MARKERS[5]}: bad record at {LAT}, {LON}, serial {SWIM_SERIAL}")
            return real_decode(data, *args, **kwargs)

        monkeypatch.setattr(swim_check, "decode_fit", decode_or_fail)
        # What the import of the swims logged (the files read by the real jobs, the records worked out):
        # looked at below for the lengths' times and the stored values.
        imported = "\n".join([caplog.text, *(str(r.msg) for r in caplog.records),
                              *(repr(r.args) for r in caplog.records)])
        caplog.clear()  # what the check itself logs, from here on
        for one in (athlete, other_athlete):
            out = io.StringIO()
            call_command("swim_check", "--athlete-id", str(one.pk), stdout=out)
            outputs.append(out.getvalue())
        values = stored_swim_values(athlete)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")

    # The planted values were there: in the files, the rows and the edit (the test is meaningless otherwise).
    messages = real_decode(read_pool)
    assert messages["file_id_mesgs"][0]["serial_number"] == SWIM_SERIAL
    assert messages["file_id_mesgs"][0]["product_name"] == SWIM_MARKERS[0]
    assert messages["session_mesgs"][0]["pool_length"] == pytest.approx(SWIM_POOL_M)
    assert len(messages["length_mesgs"]) == 52 + 7
    gps = real_decode(broken_gps)["record_mesgs"][0]
    assert round(gps["position_lat"] * 180 / 2**31, 4) == round(LAT, 4)
    assert ActivityEdit.objects.of(athlete).exclude(name="").get().name == SWIM_MARKERS[2]
    assert sorted(ActivityEdit.objects.of(athlete).values_list("records_choice", flat=True)) == [
        "", RECORDS_FINE, RECORDS_LEFT_OUT]
    assert SourceRecord.objects.of(athlete).get(activity__has_file=False).name == SWIM_MARKERS[3]
    assert len(values) >= 20
    # The race clocks are among the stored values looked for: the efforts' and the records'.
    assert Achievement.objects.of(athlete).filter(race_s__isnull=False).count() >= 6
    assert f"{SWIM_PLANTED_RACE['1500m']:.1f}" in values
    # The check ran, read what it could and counted the rest by code.
    assert outputs[0] == outputs[1]
    printed = outputs[0]
    # The bytes in place of the second file are no workout file: the loader says so (as for the processing).
    assert "files read: 3; not read: 3 (internal_error 1, raw_file_missing 1, unknown_format 1)" in printed
    with_gps = printed.split("\nwith GPS\n", 1)[1].split("\nother\n", 1)[0].splitlines()
    assert with_gps[1:3] == ["  files read: 2 (FIT 1); not read: 1 (internal_error 1)",
                             "  FIT files whose records carry a distance: 1; carry none: 0"]
    assert "their lengths: active 52, idle (rest) 7" in printed
    assert "  of the active lengths, with a start time: 52; with an elapsed time: 52; with a timer time: 52" \
        in printed
    assert ("  FIT files whose lengths can be laid on the clock (start and elapsed time, in order): 1; "
            "can't: 0") in printed
    # The lines of the odd shapes (the fix round after the review) are in what is looked through: counts and
    # fixed words (the range is the engine's setting, in whole metres; the top speed is not printed).
    for line in ("  FIT files with length messages whose lengths are not used (a file can be in more "
                 "than one): more than one session 0; not an indoor swim 0; a pool length outside 10 to "
                 "150 m 0",
                 "  active lengths with a timer time of 0: 0, in 0 files (no time by distance from such a "
                 "file)",
                 "  active lengths faster than a swimmer (over the engine's swim top speed): 0, in 0 files "
                 "(a run of lengths with one gives no time)",
                 "  active lengths with a timer time above their elapsed time: 0, in 0 files (up to a "
                 "millisecond each is rounding; a run that is above by more has no race clock)",
                 "  active lengths cut short by the recording (the records hold fewer seconds of them than "
                 "they took): 0, in 0 files; files it can't be said for: 0"):
        assert printed.count(line) >= 3, line  # in every block
    # The comparisons came out as the planted times say: counts and fixed words only.
    compared = [line for line in printed.splitlines()
                if line.startswith(("    100 m:", "    400 m:", "    1500 m:")) and "(rests out) 1 =" in line]
    assert compared == [  # in the pool block, the year's and the source's
        "    100 m: swim time (rests out) 1 = 1 / 0 / 0; race clock (rests in) 1 = 1 / 0 / 0",
        "    400 m: swim time (rests out) 1 = 0 / 0 / 1; race clock (rests in) 1 = 0 / 0 / 1",
        "    1500 m: swim time (rests out) 1 = 1 / 0 / 0; race clock (rests in) 1 = 0 / 1 / 0"] * 3
    # The record of 1500 m is one of the other pool swims' (not read; their stored effort was set to 1209
    # s), which the lengths beat on swim time (1127 s); on the race clock the lengths' 1229 s only equal the
    # best stored race clock (theirs, untouched: 1229 s).
    assert ("  1500 m: the best time from the pool swims' lengths beats it: swim time (rests out) yes; race "
            "clock (rests in) no") in printed
    assert "  pool swims whose files were not read (left out of the times from the lengths): 2" in printed
    assert ("  swims he left out of the records (left out of these times and of the best stored race "
            "clock): 1") in printed
    assert caplog.text.count("swim_check: a file was not read: internal_error (cause RuntimeError)") == 2
    shown = capsys.readouterr()
    everything = "\n".join([caplog.text, printed, shown.out, shown.err, *(str(r.msg) for r in caplog.records),
                            *(repr(r.args) for r in caplog.records)])
    for marker in (*SWIM_MARKERS, *SWIM_WHEN, *SWIM_TIMES, *values, athlete.email, other_athlete.email):
        assert marker not in everything, marker
    # The import of the swims logged none of the lengths' times, the stored values or the planted names
    # either (ids are in it, so whole numbers are not looked for there).
    assert "processed" in imported
    for marker in (*SWIM_MARKERS, *SWIM_TIMES, *values):
        assert marker not in imported, marker
    for whole in SWIM_WHOLE:
        assert not re.search(rf"(?<![\d.]){whole}(?![\d.])", everything), whole
    assert not re.search(r"\d-\d\d-\d|\d:\d\d", everything)  # no date finer than the year, no time of day
    # No number with a fraction at all, but the engine's version.
    assert not re.search(r"\d[.,]\d", printed.replace(f"engine version: {ENGINE_VERSION}", ""))
