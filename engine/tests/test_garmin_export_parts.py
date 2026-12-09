"""The engine's parts of the Garmin importer (importer part 3): the cheap look at a FIT file's ``file_id``
(``readers.fit_peek``), a FIT activity's own summary (``readers.fit.session_facts``), and the made-up exports
in the real layouts (``testing.archives.build_garmin_export`` and ``build_strava_export_sharing``).

Made-up files only.
"""

from __future__ import annotations

import gzip
import json
import struct
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from garmin_fit_sdk import CrcCalculator

from trailden_engine.archive import unpack
from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.pipeline import read_activity
from trailden_engine.readers.fit import decode_fit, session_facts
from trailden_engine.readers.fit_peek import FIT_EPOCH, PEEK_BYTES, PeekCode, peek_file_id, type_label_of
from trailden_engine.testing import archives
from trailden_engine.testing.archives import (
    GARMIN_FITNESS,
    GARMIN_UPLOADED,
    PERSONA,
    build_garmin_export,
    build_strava_export_sharing,
    garmin_workout_fit,
    garmin_workouts,
)
from trailden_engine.testing.synth import Leg, Scenario, to_fit


def _sdk_file_id(data: bytes) -> dict[str, object]:
    return decode_fit(data)["file_id_mesgs"][0]


def _made_up_fits() -> list[bytes]:
    kinds: list[str | int] = ["monitoring_b", "monitoring_daily", "settings", "weight", "goals",
                              "segment_list",
                              41, 44, 49, 61, 68, 73, 79]
    files = [archives.other_fit(kind, index=n) for n, kind in enumerate(kinds)]
    files += [archives.activity_fit(index=n) for n in range(3)]
    files += [garmin_workout_fit(workout) for workout in garmin_workouts() if workout.file]
    files.append(to_fit(Scenario((Leg(20, 3.0),), serial_number=4_000_000_001, product_name="x" * 40)))
    return files


def test_the_quick_look_says_what_garmins_sdk_says_on_every_made_up_file() -> None:
    files = _made_up_fits()
    assert len(files) > 25
    for data in files:
        peek = peek_file_id(data[:PEEK_BYTES])
        sdk = _sdk_file_id(data)
        assert peek.code is PeekCode.OK
        kind = sdk.get("type")
        assert peek.type_label == (kind if isinstance(kind, str) else f"type {kind}")
        assert peek.serial_number == sdk.get("serial_number")
        assert peek.time_created == sdk.get("time_created")
        assert peek.is_activity == (kind == "activity")


# A FIT file built by hand: the header (14 bytes, with its CRC), the records, the file's CRC.
def _fit(records: bytes) -> bytes:
    header = struct.pack("<BBHI4s", 14, 0x20, 2100, len(records), b".FIT")
    header += struct.pack("<H", CrcCalculator.calculate_crc(header, 0, 12))
    body = header + records
    return body + struct.pack("<H", CrcCalculator.calculate_crc(body, 0, len(body)))


_FIELDS = ((0, 1, 0x00), (3, 4, 0x8C), (4, 4, 0x86), (1, 2, 0x84))  # type, serial, time created, manufacturer


Fields = tuple[tuple[int, int, int], ...]


def _definition(local: int, endian: str, global_number: int, fields: Fields = _FIELDS,
                developer: Fields = ()) -> bytes:
    header = 0x40 | (0x20 if developer else 0) | local
    out = bytes([header, 0, 0 if endian == "<" else 1]) + struct.pack(f"{endian}H", global_number)
    out += bytes([len(fields)]) + b"".join(bytes(field) for field in fields)
    if developer:
        out += bytes([len(developer)]) + b"".join(bytes(field) for field in developer)
    return out


def _file_id_data(local: int, endian: str, kind: int, serial: int, created: int, extra: bytes = b"") -> bytes:
    return bytes([local]) + struct.pack(f"{endian}BIIH", kind, serial, created, 255) + extra


CREATED = 1_100_000_000  # FIT seconds


@pytest.mark.parametrize("endian", ["<", ">"])
def test_both_byte_orders_and_developer_fields(endian: str) -> None:
    data = _fit(_definition(0, endian, 0, developer=((0, 3, 0),))
                + _file_id_data(0, endian, 4, 123_456_789, CREATED, b"\x01\x02\x03"))
    peek = peek_file_id(data)
    assert (peek.code, peek.type_number, peek.serial_number) == (PeekCode.OK, 4, 123_456_789)
    assert peek.time_created == FIT_EPOCH + timedelta(seconds=CREATED)
    assert peek.time_created == datetime(1989, 12, 31, tzinfo=UTC) + timedelta(seconds=CREATED)
    assert peek.manufacturer == 255


def test_definitions_of_other_messages_may_come_first() -> None:
    data = _fit(_definition(1, "<", 20) + _definition(0, "<", 0) + _file_id_data(0, "<", 32, 77, CREATED))
    peek = peek_file_id(data)
    assert (peek.code, peek.type_label, peek.serial_number) == (PeekCode.OK, "monitoring_b", 77)
    assert peek_file_id(_fit(_definition(0, "<", 0) + _file_id_data(0, "<", 44, 77, CREATED))).type_label \
        == "type 44"


def test_a_fields_no_value_is_no_value_by_its_base_type() -> None:
    # type 0xFF, a uint32z serial of 0, a time of 0xFFFFFFFF: no value, as the SDK reads them.
    data = _fit(_definition(0, "<", 0) + _file_id_data(0, "<", 0xFF, 0, 0xFFFFFFFF))
    peek = peek_file_id(data)
    assert peek.code is PeekCode.OK
    assert (peek.type_number, peek.serial_number, peek.time_created) == (None, None, None)
    assert peek.type_label == "(no type)"
    sdk = _sdk_file_id(data)
    assert sdk.get("serial_number") is None
    assert sdk.get("time_created") is None
    # A plain uint32 serial: 0 is a value there, and all bits set is not.
    plain = ((0, 1, 0x00), (3, 4, 0x86), (4, 4, 0x86), (1, 2, 0x84))
    data = _fit(_definition(0, "<", 0, plain) + _file_id_data(0, "<", 4, 0, CREATED))
    assert peek_file_id(data).serial_number == _sdk_file_id(data).get("serial_number") == 0


def test_a_field_of_another_size_is_not_read() -> None:
    odd = ((0, 1, 0x00), (3, 8, 0x8C), (4, 4, 0x86), (1, 2, 0x84))
    data = _fit(_definition(0, "<", 0, odd) + bytes([0]) + struct.pack("<BQIH", 4, 5, CREATED, 255))
    peek = peek_file_id(data)
    assert (peek.code, peek.type_number, peek.serial_number) == (PeekCode.OK, 4, None)


@pytest.mark.parametrize(("data", "code"), [
    (b"", PeekCode.NOT_FIT), (b"x" * 40, PeekCode.NOT_FIT), (b"\x0e\x20" + b"\x00" * 6 + b".FIX" + b"\0" * 2,
                                                                PeekCode.NOT_FIT),
    (_fit(b"")[:14], PeekCode.TRUNCATED),
    (_fit(_definition(0, "<", 0))[:20], PeekCode.TRUNCATED),
    (_fit(_definition(0, "<", 0) + _file_id_data(0, "<", 4, 1, CREATED))[:14 + 17 + 5], PeekCode.TRUNCATED),
    (_fit(_definition(0, "<", 0, developer=((0, 3, 0),)))[:14 + 17], PeekCode.TRUNCATED),
    (_fit(b"\x80" + b"\x00" * 12), PeekCode.COMPRESSED_TIMESTAMP_FIRST),
    (_fit(_file_id_data(0, "<", 4, 1, CREATED)), PeekCode.UNDEFINED_LOCAL_MESSAGE),
    (_fit(bytes([0x40, 0, 2, 0, 0, 0])), PeekCode.BAD_DEFINITION),
    (_fit(_definition(0, "<", 20) + _file_id_data(0, "<", 4, 1, CREATED)),
     PeekCode.FIRST_MESSAGE_NOT_FILE_ID),
    (_fit(_definition(0, "<", 20) * 17 + _file_id_data(0, "<", 4, 1, CREATED)),
     PeekCode.TOO_MANY_DEFINITIONS),
])
def test_what_the_quick_look_cant_tell_is_a_fixed_code(data: bytes, code: PeekCode) -> None:
    peek = peek_file_id(data)
    assert peek.code is code
    assert not peek.is_activity
    assert (peek.type_number, peek.serial_number, peek.time_created) == (None, None, None)


def test_a_decoded_type_is_labelled_as_the_quick_look_labels_it() -> None:
    assert [type_label_of(kind) for kind in ("activity", "44", "4", None, "x" * 9, "999", "٤")] == [
        "activity", "type 44", "activity", "(no type)", "(other)", "(other)", "(other)"]


def test_the_quick_look_reads_the_head_only() -> None:
    data = garmin_workout_fit(garmin_workouts()[0])
    assert len(data) > 4 * PEEK_BYTES
    assert peek_file_id(data[:200]).is_activity  # file_id is in the first few dozen bytes


# ------------------------------------------------------------------ an activity's own summary


def test_session_facts_of_a_file_without_samples() -> None:
    workout = next(w for w in garmin_workouts() if w.key == "no_samples_linked")
    data = garmin_workout_fit(workout)
    with pytest.raises(EngineError) as refused:
        read_activity(data)
    assert refused.value.code is ErrorCode.NO_SAMPLES
    facts = session_facts(decode_fit(data))
    assert facts.start_time == workout.start
    assert (facts.elapsed_s, facts.timer_s, facts.distance_m) == (1260.0, 1200.0, 3600.0)
    assert (facts.records, facts.sessions, facts.family, facts.fit_type) == (0, 1, "run", "activity")
    assert facts.utc_offset_min == 120
    assert (facts.serial_number, facts.time_created) == (PERSONA.serial, workout.start)


def test_session_facts_agree_with_the_engines_reading() -> None:
    for workout in garmin_workouts():
        if workout.file != "recording":
            continue
        data = garmin_workout_fit(workout)
        facts = session_facts(decode_fit(data))
        activity = read_activity(data)
        assert facts.family == activity.sport_family
        assert facts.start_time == activity.summary.start_time
        assert facts.timer_s == activity.device_totals.timer_s
        assert facts.utc_offset_min == activity.utc_offset_min
        assert facts.records > 0


# ------------------------------------------------------------------ the made-up exports


def test_the_made_up_garmin_export_has_the_real_layout(tmp_path: Path) -> None:
    export = build_garmin_export(tmp_path / "export.zip")
    folder = tmp_path / "unpacked"
    result = unpack(export.path, folder)
    assert result.nested_archives == 4  # three Part ZIPs and the health folder's
    parts = sorted(p.name for p in (folder / GARMIN_UPLOADED).iterdir())
    assert parts == ["UploadedFiles_0-_Part1.zip", "UploadedFiles_0-_Part2.zip", "UploadedFiles_0-_Part3.zip"]
    assert all((folder / GARMIN_UPLOADED / part).is_dir() for part in parts)
    fits = list((folder / GARMIN_UPLOADED).rglob("*.fit"))
    assert all(p.name.startswith(f"{PERSONA.email}_") for p in fits)  # the e-mail in every name, as Garmin's
    assert len(fits) == export.activity_files + sum(export.other_fit_files.values()) + export.broken_fit_files
    lists = sorted((folder / GARMIN_FITNESS).glob("*_summarizedActivities.json"))
    assert len(lists) == 2
    entries = [entry for path in lists for element in json.loads(path.read_text())
               for entry in element["summarizedActivitiesExport"]]
    assert len(entries) == len(export.ids) == sum(w.entry for w in export.workouts)
    keys = set().union(*(entry.keys() for entry in entries))
    assert {"activityId", "name", "activityType", "sportType", "startTimeGmt", "startTimeLocal",
            "beginTimestamp", "timeZoneId", "duration", "elapsedDuration", "movingDuration", "distance",
            "elevationGain", "deviceId", "manufacturer", "lapCount", "activityTrainingLoad", "avgHr",
            "calories"} <= keys
    first = next(entry for entry in entries if entry["activityId"] == export.ids["run_same_bytes"])
    workout = export.workouts[0]
    assert first["startTimeGmt"] == round(workout.start.timestamp() * 1000)
    assert first["startTimeLocal"] - first["startTimeGmt"] == 7_200_000
    assert first["distance"] == 360_000.0  # 3600 m in centimetres
    assert first["elapsedDuration"] == 1_260_000.0


def test_the_made_up_strava_export_shares_garmins_workouts_three_ways(tmp_path: Path) -> None:
    export = build_garmin_export(tmp_path / "garmin.zip")
    sharing = build_strava_export_sharing(tmp_path / "strava.zip", export)
    folder = tmp_path / "unpacked"
    unpack(sharing.path, folder)
    by_key = {w.key: w for w in export.workouts}

    def file_of(key: str) -> bytes:
        name = sharing.filenames[sharing.shares.index(key)]
        data = (folder / name).read_bytes()
        return gzip.decompress(data) if name.endswith(".gz") else data

    assert file_of("run_same_bytes") == garmin_workout_fit(by_key["run_same_bytes"])
    same_id = file_of("ride_same_file_id")
    assert same_id != garmin_workout_fit(by_key["ride_same_file_id"])
    assert _sdk_file_id(same_id)["time_created"] == by_key["ride_same_file_id"].start
    near = read_activity(file_of("run_near"))
    assert near.summary.start_time == by_key["run_near"].start + timedelta(seconds=40)
    full = read_activity(file_of("no_samples_linked"))
    assert full.identity.time_created == by_key["no_samples_linked"].start
    assert sharing.shares.count("hike_offset_differs") == 2
    pairs = zip(sharing.filenames, sharing.shares, strict=True)
    copies = [name for name, share in pairs if share == "strength"]
    assert copies == [""]  # a row without a file over the strength workout's time
