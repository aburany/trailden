"""Nothing from inside a file reaches a log: not during an import, not after it, not when a job fails.

Marker values are planted in the files (the device's product name and serial number, a GPX track name, TCX
notes, a position, a broken file's text, the watch's offset from UTC), in the source id, in the athlete's home
time zone, and in the text of an error no one expected. Every logger is read at DEBUG while a real worker
imports, a threshold change recomputes, and the recompute and sweep commands run. None of the markers may show
up in the log, the commands' output, a stored error code or a batch report. A job's arguments are ids only.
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

from trailden_engine.testing.synth import Leg, Scenario, to_fit, to_gpx, to_tcx
from trailden_web.core.models import Athlete
from trailden_web.training import batches, days, files, store, thresholds
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.models import Activity, ImportBatch, RawFile

T0 = Scenario((Leg(600, 3.0),)).start
LAT, LON = 11.11223344, 22.33445566
SERIAL = 3_141_592_653
# The watch's offset (UTC-9:30) and the home zone say where the athlete was. The offset in minutes (-570) is
# looked for apart, with its sign and as a whole number: a bare 570 could be a job's id.
OFFSET_S = -(9 * 3600 + 30 * 60)
HOME_ZONE = "Pacific/Chatham"
MARKERS = ("PLANTEDPRODUCTq7", "PLANTEDTITLEq7", "PLANTEDNOTESq7", "PLANTEDBROKENq7", "PLANTEDSOURCEq7",
           "PLANTEDOSERRORq7", str(SERIAL), "11.1122", "22.3344", "11,1122", "22,3344", str(OFFSET_S),
           "-9:30", "-09:30", "Chatham")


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
        arguments = job_arguments()
        call_command("procrastinate", "worker", "--one-shot")
        # After the import: a threshold change and its job, a recompute, a sweep.
        thresholds.type_in(athlete, T0, {"run.critical_speed": 3.7})
        arguments += job_arguments()
        call_command("procrastinate", "worker", "--one-shot")
        call_command("recompute", "--all", stdout=out)
        call_command("sweep_files", "--minutes", "0", stdout=out)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")

    # A job's arguments are ids only (Procrastinate logs them).
    assert [sorted(a) for a in arguments] == [["athlete_id", "raw_file_id"]] * 5 + [["athlete_id"]]
    assert all(type(value) is int for a in arguments for value in a.values())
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
    for marker in MARKERS:
        assert marker not in everything, marker
    assert not re.search(r"(?<!\w)-570(?!\d)", everything)  # the offset in minutes, never inside an id
