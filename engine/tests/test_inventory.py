"""The inventory: name masking, the CSV and JSON rules, and what the two made-up exports are said to hold."""

from __future__ import annotations

import gzip
import io
import json
import os
import random
import re
import string
import zipfile
from pathlib import Path

import pytest
from inventory_fixtures import Described

from trailden_engine import archive as archive_module
from trailden_engine.archive import MIB, ArchiveLimits
from trailden_engine.inventory import build_inventory, csvscan, inventory_archive, jsonscan, report_paths
from trailden_engine.inventory.masking import (
    EXTENSIONS,
    PHRASES,
    VOCABULARY,
    mask_component,
    mask_path,
    pattern_is_safe,
    safe_ending,
    split_camel,
)
from trailden_engine.inventory.report import LINE_WIDTH
from trailden_engine.inventory.skip import ScanSkip
from trailden_engine.testing import archives
from trailden_engine.testing.archives import PERSONA

# ------------------------------------------------------------------ masking a name


@pytest.mark.parametrize(("name", "pattern"), [
    ("activities.csv", "activities.csv"),
    ("12345678901.fit.gz", "<n>.fit.gz"),
    ("123.FIT", "<n>.FIT"),
    ("summarizedActivities.json", "summarizedActivities.json"),
    ("UploadedFiles_0-_Part1.zip", "UploadedFiles_<n>-_Part<n>.zip"),
    ("DI_CONNECT", "DI_CONNECT"),
    ("DI-Connect-Fitness", "DI-Connect-Fitness"),
    ("MetricsMaxMetData_20310715.json", "MetricsMaxMetData_<n>.json"),
    ("UDSFile_2031-07-15_2031-07-16.json", "UDSFile_<n>-<n>-<n>_<n>-<n>-<n>.json"),
    ("zorbald.quixley@mailzz.example_0_summarizedActivities.json", "<email>_<n>_summarizedActivities.json"),
    ("0f9e8d7c-6b5a-4321-8765-0123456789ab.jpg", "<uuid>.jpg"),
    ("deadbeef12.bin", "<hex>.<word>"),
    ("Zorbald Quixley.gpx", "<word> <word>.gpx"),
    ("ZorbaldQuixley_activities.csv", "<word>_activities.csv"),
    ("ZorbaldActivities.csv", "<word>Activities.csv"),
    ("run_in_Pfeffernussville.tcx.gz", "run_in_<word>.tcx.gz"),
    # A name that is also a first name is not generic: "max" and "di" only count in the known pairs.
    ("Max_Mustermann.json", "<word>_<word>.json"),
    ("di.json", "<word>.json"),
    ("max.csv", "<word>.csv"),
    # Endings that are not in the list are masked like any other word.
    ("data.Smith", "data.<word>"),
    ("notes.jane", "notes.<word>"),
    ("it's.txt", "<word>'<word>.txt"),
    ("a@b", "<word>?<word>"),
    ("été 2031.csv", "<word> <n>.csv"),
    ("مرحبا", "<word>"),
    ("tab\there\x01.txt", "<word>?<word>?.txt"),
])
def test_a_name_is_masked_piece_by_piece(name: str, pattern: str) -> None:
    assert mask_component(name) == pattern


def test_a_path_is_masked_part_by_part() -> None:
    masked = mask_path(("DI_CONNECT", "zorbald@x.example", "2031-07-15.json"))
    assert masked == "DI_CONNECT/<email>/<n>-<n>-<n>.json"


def test_camel_case_is_split_on_case_changes() -> None:
    assert split_camel("summarizedActivities") == ["summarized", "Activities"]
    assert split_camel("UDSFile") == ["UDS", "File"]
    assert split_camel("lowercase") == ["lowercase"]
    assert split_camel("ABC") == ["ABC"]


def test_a_long_or_busy_name_is_not_shown_at_all() -> None:
    assert mask_component("a" * 200 + ".csv") == "<long name>"
    assert mask_component("_".join(["1"] * 14)) == "<long name>"


def test_the_vocabulary_holds_no_short_word_that_could_be_somebody() -> None:
    for word in ("max", "di", "met", "tom", "ben", "ray", "mark", "will", "may", "bill", "sam", "dan", "joe"):
        assert word not in VOCABULARY
    assert all(word == word.lower() and word.isalpha() for word in VOCABULARY)
    assert set(PHRASES) == {("di", "connect"), ("max", "met")}
    # Endings are file endings only; none of them is a word the masking keeps by itself, bar the generic ones.
    assert {"avi", "mov", "db", "md"}.isdisjoint(VOCABULARY)
    assert {"fit.gz", "fit"} <= EXTENSIONS | {"fit.gz"}


def test_the_ending_to_group_by_is_a_known_one_or_a_fixed_word() -> None:
    assert safe_ending("a.FIT.GZ") == "fit.gz"
    assert safe_ending("a.tar.gz") == "tar.gz"
    assert safe_ending("a.Smith") == "(other)"
    assert safe_ending("README") == "(none)"
    assert safe_ending("a.jane.csv") == "csv"


def independent_check(pattern: str) -> bool:
    """Every letter run left in a pattern, without its placeholders and ending, is a known word.

    Written apart from ``mask_component`` and ``pattern_is_safe``: another reading of the same rule."""
    known = VOCABULARY | {word for pair in PHRASES for word in pair}
    for part in pattern.split("/"):
        stem = part
        for _ in range(2):
            head, dot, tail = stem.rpartition(".")
            if dot and head and tail.lower() in EXTENSIONS:
                stem = head
        stem = re.sub(r"<(?:email|uuid|hex|n|word|long name)>", " ", stem)
        for run in re.findall(r"[^\W\d_]+", stem):
            pieces = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-zÀ-￿]+|[^\W\d_]", run)
            if "".join(pieces) != run or any(piece.lower() not in known for piece in pieces):
                return False
    return True


def test_random_names_never_leave_an_unknown_word_in_a_pattern() -> None:
    rng = random.Random(20310715)  # noqa: S311 - a fixed seed for a repeatable test, nothing to do with secrets
    alphabet = string.ascii_letters + string.digits + "  _-.()@'" + "éöő中Ж"
    names = ["".join(rng.choice(alphabet) for _ in range(rng.randint(1, 40))) for _ in range(3000)]
    names += ["Zorbald.Quixley_" + rng.choice(["activities", "Part", "files"]) + ".fit.gz" for _ in range(50)]
    for name in names:
        masked = mask_component(name)
        assert pattern_is_safe(masked), (len(name), masked)
        assert independent_check(masked), (len(name), masked)


# ------------------------------------------------------------------ CSV


def opener(data: bytes):  # type: ignore[no-untyped-def]
    return lambda: io.BytesIO(data)


def csv_of(text: str, encoding: str = "utf-8") -> csvscan.CsvShape:
    return csvscan.scan_csv(opener(text.encode(encoding)))


def test_a_real_header_over_data_is_shown_and_repeats_stay_visible() -> None:
    shape = csv_of("Name,Distance,Elapsed Time,Distance\nrun 1,5.0,300,5.0\nrun 2,6.5,400,6.5\n"
                   "run 3,7,500,7\n")
    assert shape.header_confirmed
    assert shape.header == ("Name", "Distance", "Elapsed Time", "Distance")
    assert (shape.rows, shape.columns, shape.delimiter, shape.encoding) == (4, 4, "comma", "ascii")


@pytest.mark.parametrize("text", [
    # a list of names, no digits anywhere
    "Anna,Berg\nPeter,Kovacs\nEva,Nagy\n",
    # names first, digits in only one of three columns (a gear or contacts list)
    "Gravelhawk,Zyphox,Quokkarider\nCube,1200,Giant\nTrek,800,Scott\nCanyon,1500,Specialized\n",
    # one data row only
    "First Name,Last Name,Weight\nAnna,Berg,81\n",
    # a header cell with a digit, an e-mail, or too long
    "Name,Lap 2,Distance\nrun,1,5\nrun,2,6\nrun,3,7\n",
    "Name,Mail@home,Distance\nrun,1,5\nrun,2,6\nrun,3,7\n",
    "Name," + "x" * 60 + ",Distance\nrun,1,5\nrun,2,6\nrun,3,7\n",
    # a first row that is data, with a name in it
    "Zorbald,5,300\nAnna,6,310\nPeter,7,320\n",
    # more than five words
    "A very long column title here,Distance\n1,5\n2,6\n3,7\n",
    # a title line above a wider table
    "Report\nName,Distance\nrun,5\nrun,6\n",
])
def test_a_first_row_that_is_not_surely_a_header_is_masked(text: str) -> None:
    shape = csv_of(text)
    assert not shape.header_confirmed
    assert all(re.fullmatch(r"<cell, \d+ chars>", cell) for cell in shape.header)


def test_cells_are_masked_with_their_length_only() -> None:
    shape = csv_of("Anna,Berg\nPeter,Kovacs\nEva,Nagy\n")
    assert shape.header == ("<cell, 4 chars>", "<cell, 4 chars>")


@pytest.mark.parametrize(("text", "encoding", "label", "delimiter"), [
    ("A;B\n1;2\n3;4\n5;6\n", "utf-8", "ascii", "semicolon"),
    ("A\tB\n1\t2\n3\t4\n5\t6\n", "utf-8", "ascii", "tab"),
    ("A|B\n1|2\n3|4\n5|6\n", "utf-8", "ascii", "pipe"),
    ("Á,B\n1,2\n3,4\n5,6\n", "utf-8", "utf-8", "comma"),
    ("Á,B\n1,2\n3,4\n5,6\n", "utf-8-sig", "utf-8 with BOM", "comma"),
    ("Á,B\n1,2\n3,4\n5,6\n", "utf-16", "utf-16", "comma"),
    ("Á,B\n1,2\n3,4\n5,6\n", "cp1252", "not utf-8 (read as windows-1252)", "comma"),
])
def test_delimiter_and_encoding_are_guessed(text: str, encoding: str, label: str, delimiter: str) -> None:
    shape = csv_of(text, encoding)
    assert (shape.encoding, shape.delimiter) == (label, delimiter)
    assert shape.columns == 2
    assert shape.rows == 4


def test_ragged_rows_quoted_newlines_and_blank_lines() -> None:
    shape = csv_of('a,b,c\n1,"two\nlines",3\n\n4,5\n6,7,8\n')
    assert shape.rows == 4  # the blank line is not a row, the quoted newline does not split a row
    assert shape.widths == 2
    assert shape.columns == 3


@pytest.mark.parametrize(("data", "code"), [
    (b"", "csv_empty"), (b"   \n\n", "csv_empty"),
    (b"a,b\n1," + b'"' + b"x" * (2 * 1024 * 1024) + b'"\n', "csv_unreadable"),
])
def test_a_csv_that_cannot_be_looked_into_is_a_code(data: bytes, code: str) -> None:
    with pytest.raises(ScanSkip) as caught:
        csvscan.scan_csv(opener(data))
    assert caught.value.code == code


def test_a_csv_with_a_nul_byte_does_not_stop_anything() -> None:
    shape = csvscan.scan_csv(opener(b"a,b\n1,\x002\n3,4\n5,6\n"))
    assert shape.rows == 4


def test_a_wide_header_is_cut_at_two_hundred_cells() -> None:
    names = ",".join(f"Column {chr(65 + n % 26)}{'x' * (n // 26)}" for n in range(300))
    values = ",".join(str(n) for n in range(300))
    shape = csv_of(f"{names}\n{values}\n{values}\n{values}\n")
    assert shape.columns == 300
    assert len(shape.header) == csvscan.MAX_SHOWN_CELLS


# ------------------------------------------------------------------ JSON


def json_shape(document: object) -> jsonscan.JsonShape:
    return jsonscan.scan_json(opener(json.dumps(document).encode()))


def test_key_paths_types_and_array_lengths_without_values() -> None:
    shape = json_shape({"items": [{"id": 1, "label": "x", "tags": ["a", "b"]}, {"id": 2, "label": None}]})
    assert set(shape.paths) == {"$", "$.items", "$.items[]", "$.items[].id", "$.items[].label",
                                "$.items[].tags", "$.items[].tags[]"}
    assert dict(shape.paths["$.items[].label"].types) == {"string": 1, "null": 1}
    assert (shape.paths["$.items"].array_min, shape.paths["$.items"].array_max) == (2, 2)
    assert (shape.paths["$.items[].tags"].array_min, shape.paths["$.items[].tags"].array_max) == (2, 2)


@pytest.mark.parametrize(("key", "shown"), [
    ("distance", True), ("_private", True), ("k" * 40, True), ("heartRate", True), ("vo2Max", True),
    ("a" * 41, False), ("2031-07-15", False), ("20310715", False), ("Zorbald Quixley", False),
    ("zorbald@mailzz.example", False), ("zone1234", False), ("id0123456789abcdef", False),
    ("1abc", False), ("", False), ("name!", False),
])
def test_a_key_is_shown_only_if_it_looks_like_a_field_name(key: str, shown: bool) -> None:
    assert (jsonscan.shown_key(key) == key) is shown
    assert shown or jsonscan.shown_key(key) == "<key>"


def test_an_object_that_looks_like_a_map_keyed_by_data_has_all_keys_masked() -> None:
    gear = {name: {"type": "bike", "km": n} for n, name in enumerate(
        ["Gravelhawk", "Zyphox", "Quokkarider", "Blinkwheel", "akos_b"])}
    shape = json_shape({"gear": gear})
    assert "$.gear.<key>.km" in shape.paths
    assert not any(name in path for path in shape.paths for name in gear)
    assert shape.maps_collapsed == 1
    # The same values under a handful of different shapes are a record: its keys stay.
    record = json_shape({"gear": {"a": 1, "b": "x", "c": None, "d": [1]}})
    assert "$.gear.a" in record.paths
    # Three keys are below the line: they are shown (the known gap, see the module docstring).
    small = json_shape({"gear": {"Aeroad": 1, "Domane": 2, "Tarmac": 3}})
    assert "$.gear.Aeroad" in small.paths


def test_deep_and_wide_documents_are_capped_not_refused() -> None:
    deep: object = "leaf"
    for _ in range(40):
        deep = {"next": deep}
    shape = json_shape(deep)
    assert shape.depth_capped
    assert len(shape.paths) <= jsonscan.MAX_DEPTH + 2
    wide = json_shape({f"field_{n}": [n, "x"] if n % 2 else {"a": n} for n in range(1000)})
    assert wide.truncated is False or len(wide.paths) == jsonscan.MAX_PATHS
    many = json_shape([{f"field_{chr(97 + n // 26)}{chr(97 + n % 26)}": 1, "x": n} for n in range(600)])
    assert len(many.paths) <= jsonscan.MAX_PATHS


@pytest.mark.parametrize(("data", "code"), [
    (b"{not json", "json_malformed"),
    (b"", "json_malformed"),
    (b'{"a": "\xff\xfe"}', "json_not_utf8"),
    (b"[" * 100_000, "json_too_deep"),
    (b"1" * 5000, "json_malformed"),  # a number longer than Python's integer limit
])
def test_a_json_that_cannot_be_looked_into_is_a_code(data: bytes, code: str) -> None:
    with pytest.raises(ScanSkip) as caught:
        jsonscan.scan_json(opener(data))
    assert caught.value.code == code


def test_a_json_over_the_size_cap_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jsonscan, "MAX_JSON_BYTES", 100)
    with pytest.raises(ScanSkip) as caught:
        jsonscan.scan_json(opener(b'{"a": "' + b"x" * 200 + b'"}'))
    assert caught.value.code == "json_too_large"


# ------------------------------------------------------------------ what the two exports are said to hold


def pattern_counts(described: Described) -> dict[str, int]:
    return {row.pattern: row.files for row in described.inventory.patterns}


def test_strava_patterns_and_counts(strava: Described) -> None:
    patterns = pattern_counts(strava)
    assert patterns["activities.csv"] == 1
    assert patterns["activities/<n>.fit.gz"] == 1
    assert patterns["activities/<n>.fit"] == 1
    assert patterns["activities/<n>.gpx"] == 1
    assert patterns["activities/<n>.tcx.gz"] == 1
    assert patterns["media/<uuid>.jpg"] == 2
    assert patterns["media/<word>_<word>.jpg"] == 1
    assert patterns["<word>_<word>_contacts.csv"] == 1
    assert sum(patterns.values()) == strava.built.files == strava.inventory.archive.files
    assert strava.inventory.archive.number == 1
    kinds = {row.ending: row.files for row in strava.inventory.types}
    assert kinds == {"csv": 6, "csv.gz": 1, "fit": 1, "fit.gz": 1, "gpx": 1, "tcx.gz": 1, "jpg": 3, "mp4": 1}


def test_strava_fit_gpx_tcx_are_read_and_counted(strava: Described) -> None:
    fit = strava.inventory.fit
    assert (fit.files, fit.gzipped, fit.activities, fit.activities_read) == (2, 1, 2, 2)
    assert [row.fit_type for row in fit.types] == ["activity"]
    record = next(message for message in fit.types[0].messages if message.name == "record")
    assert record.files == 2
    assert {"heart_rate", "position_lat", "position_long", "timestamp"} <= set(record.fields)
    assert (strava.inventory.gpx.files, strava.inventory.gpx.read) == (1, 1)
    assert (strava.inventory.tcx.files, strava.inventory.tcx.read, strava.inventory.tcx.gzipped) == (1, 1, 1)
    # x.fit and x.fit.gz hold the same recording: one duplicate after gunzip
    assert (strava.inventory.duplicates.groups, strava.inventory.duplicates.extra_files) == (1, 1)


def test_strava_csv_headers_follow_the_rule(strava: Described) -> None:
    groups = {group.pattern: group for group in strava.inventory.csv}
    activities = groups["activities.csv"]
    assert activities.header_confirmed
    assert activities.header[0] == "Activity ID"
    assert activities.columns == 21
    repeated = {item.name: item.columns for item in activities.repeated_names}
    assert repeated == {"Elapsed Time": [6, 16], "Distance": [7, 18]}
    for masked in ("bikes.csv", "gear_list.csv", "profile.csv", "<word>_<word>_contacts.csv"):
        assert not groups[masked].header_confirmed, masked
    legacy = groups["logins_<word><n>.csv"]
    assert legacy.header == ["Datum", "Gewicht (kg)", "Größe"]
    assert (legacy.delimiter, list(legacy.encodings)) == ("semicolon", ["not utf-8 (read as windows-1252)"])
    gz = groups["reactions.csv.gz"]
    assert (gz.rows_min, gz.header_confirmed) == (8, True)  # read through gzip, never unpacked


def test_garmin_nested_zips_become_folders(garmin: Described) -> None:
    patterns = pattern_counts(garmin)
    inside = "DI_CONNECT/DI-Connect-Fitness-Uploaded-Files/UploadedFiles_<n>-_Part<n>.zip"
    assert patterns[f"{inside}/<word>/<n>.fit"] == 300
    assert patterns[f"{inside}/<n>_<n>.fit"] == 3
    assert patterns["DI_CONNECT/<email>/readme.txt"] == 1
    assert patterns["DI_CONNECT/DI-Connect-Fitness/<email>_<n>_summarizedActivities.json"] == 1
    assert patterns["DI_CONNECT/DI-Connect-Wellness/<n>-<n>-<n>_<n>-<n>-<n>_<n>_sleepData.json"] == 1
    assert patterns["DI_CONNECT/DI-Connect-Metrics/MetricsMaxMetData_<n>.json"] == 1
    assert sum(patterns.values()) == garmin.built.files
    facts = garmin.inventory.archive
    assert (facts.nested_archives, facts.deepest_nesting, facts.number) == (2, 1, 2)
    assert facts.members == 11 + 4 + 300  # the export's entries, and what the two ZIPs inside hold


def test_garmin_fit_types_and_unknown_type_numbers(garmin: Described) -> None:
    fit = garmin.inventory.fit
    assert fit.files == 304
    by_type = {row.fit_type: row.files for row in fit.types}
    assert by_type == {"monitoring_b": 50, "monitoring_daily": 50, "settings": 50, "weight": 50, "goals": 50,
                       "type 49": 50, "activity": 3}
    assert fit.not_readable == {"fit_integrity_failed": 1}  # the one cut-off file, by our code
    assert (fit.activities, fit.activities_read) == (3, 3)
    settings = next(row for row in fit.types if row.fit_type == "settings")
    user_profile = next(message for message in settings.messages if message.name == "user_profile")
    assert set(user_profile.fields) == {"friendly_name", "height", "weight"}  # names only, never the name
    assert user_profile.files == 50


def test_garmin_json_structure(garmin: Described) -> None:
    groups = {group.pattern: group for group in garmin.inventory.json}
    summarized = groups["DI_CONNECT/DI-Connect-Fitness/<email>_<n>_summarizedActivities.json"]
    paths = {row.path: row for row in summarized.paths}
    assert paths["$[].summarizedActivitiesExport"].array_max == 6
    assert paths["$[].summarizedActivitiesExport[].avgHr"].types == {"number": 6}
    assert paths["$[].summarizedActivitiesExport[].note"].types == {"null": 6}
    by_date = groups["DI_CONNECT/DI-Connect-Wellness/<n>-<n>-<n>_<n>-<n>-<n>_<n>_byDate.json"]
    assert {row.path for row in by_date.paths} == {"$", "$.days", "$.days.<key>", "$.days.<key>.owner",
                                                   "$.days.<key>.steps"}
    preferences = groups["DI_CONNECT/DI-Connect-User/preferences.json"]
    assert {row.path for row in preferences.paths} == {
        "$", "$.<key>", "$.<key>[]", "$.<key>.a", "$.units"}  # "units" is a field name, the rest are data
    gear = groups["DI_CONNECT/DI-Connect-User/gear.json"]
    assert "$.gear.<key>.odometer" in {row.path for row in gear.paths}
    assert gear.maps_collapsed == 1


def test_the_text_is_short_lines_and_the_json_says_the_same(strava: Described, garmin: Described) -> None:
    for described in (strava, garmin):
        lines = described.text.splitlines()
        assert max(len(line) for line in lines) <= LINE_WIDTH
        document = json.loads(described.json_text)
        assert document["archive"]["files"] == described.inventory.archive.files
        assert document["format_version"] == 1
        assert len(document["patterns"]) == len(described.inventory.patterns)
        assert described.text.startswith("TRAILDEN INVENTORY")
    assert "archive #1, <1 MB, 15 files" in strava.text
    assert "archive #2, <1 MB, 313 files" in garmin.text


def test_the_report_never_names_the_archive(tmp_path: Path) -> None:
    name = "export_Zorbald_Quixley_2031.zip"
    archive = tmp_path / name
    archives.build_strava_archive(archive)
    inventory = inventory_archive(archive, tmp_path / "out", number=4)
    assert "Zorbald" not in inventory.to_text() + inventory.to_json()
    assert "archive #4," in inventory.to_text()
    assert report_paths(tmp_path / "out")[0].parent == tmp_path  # next to the folder, not inside it


# ------------------------------------------------------------------ files the inventory cannot read


def test_files_that_cannot_be_read_are_counted_and_the_run_goes_on(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "empty.fit").write_bytes(b"")
    (root / "cut.fit.gz").write_bytes(gzip.compress(b"x" * 100)[:-5])
    (root / "text.gpx").write_bytes(b"not xml")
    (root / "evil.tcx").write_bytes(
        b'<!DOCTYPE x [<!ENTITY a "b">]><TrainingCenterDatabase>&a;</TrainingCenterDatabase>')
    (root / "broken.json").write_bytes(b"{")
    (root / "ok.json").write_bytes(b'{"a": 1}')
    (root / "bad.csv.gz").write_bytes(gzip.compress(b"a,b\n" * 1000)[:-5])
    (root / "weird.bin").write_bytes(b"\xff\xfe\x00" * 50)
    (root / "noending").write_bytes(b'{"looks": "like json"}')
    (root / "nul.csv").write_bytes(b"a,b\n1,\x002\n3,4\n5,6\n")
    (root / "link.json").symlink_to(root / "ok.json")
    inventory = build_inventory(root)
    assert inventory.archive.files == 10  # the link is not a file
    assert inventory.fit.not_readable == {"empty_file": 1, "gzip_corrupt": 1}
    assert inventory.gpx.not_read == {"unknown_format": 1}
    assert inventory.tcx.not_read == {"xml_unsafe": 1}
    assert inventory.problems["json_malformed"] == 1
    assert inventory.problems["archive_corrupt"] >= 1  # the bad .gz, by our code
    assert inventory.other_files_look_like == {"binary": 1, "json": 1}
    assert [group.pattern for group in inventory.json] == ["<word>.json"]
    assert inventory.to_text()
    assert json.loads(inventory.to_json())


def test_a_gz_bomb_inside_an_export_is_counted_not_unpacked(tmp_path: Path) -> None:
    source = tmp_path / "bomb.zip"
    archives._write_zip(source, {"data/x.csv.gz": gzip.compress(b"a,b\n" * (6 * MIB)),
                                 "data/y.txt.gz": gzip.compress(b"0" * (30 * MIB)),
                                 "data/list.csv": b"a,b\n1,2\n3,4\n5,6\n"})
    limits = ArchiveLimits(max_ratio=20, ratio_floor_bytes=2 * MIB, free_space_reserve_bytes=0)
    inventory = inventory_archive(source, tmp_path / "out", limits=limits)
    assert inventory.problems.get("ratio_too_high") == 2
    assert [group.pattern for group in inventory.csv] == ["data/list.csv"]
    assert (tmp_path / "out/data/x.csv.gz").stat().st_size < MIB  # still the small stored file
    assert archive_module  # (the module under test is imported for its limits above)


# ------------------------------------------------------------------ grouping, and what the rules do not catch


def test_json_files_of_one_name_pattern_are_one_group_only_when_their_keys_are_alike(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    fields = [f"field{chr(97 + n)}" for n in range(10)]
    for day in range(1, 4):
        record = {name: (n if n % 2 else str(n)) for n, name in enumerate(fields)}  # mixed: a record
        if day == 3:
            record["extra"] = 1  # an optional key
        (root / f"20310715_{day}_list.json").write_text(json.dumps({"items": [record]}))
    (root / "20310715_9_list.json").write_text(json.dumps({"other": {"x": "y", "z": [1]}}))  # another schema
    inventory = build_inventory(root)
    groups = sorted(inventory.json, key=lambda group: -group.files)
    assert [group.files for group in groups] == [3, 1]
    assert {group.pattern for group in groups} == {"<n>_<n>_list.json"}
    rows = {row.path: row for row in groups[0].paths}
    assert rows["$.items[].extra"].files == 1  # optional: in 1 of the 3 files
    assert rows["$.items[].fielda"].files == 3
    assert "(in 1 of 3 files)" in inventory.to_text()


def test_csv_files_with_the_same_name_pattern_but_other_columns_are_listed_apart(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "list_1.csv").write_text("Name,Km\nrun,5\nrun,6\nrun,7\n")
    (root / "list_2.csv").write_text("Name,Km\nrun,8\nrun,9\nrun,1\n")
    (root / "list_3.csv").write_text("Date,Km,Time\n1,2,3\n4,5,6\n7,8,9\n")
    groups = build_inventory(root).csv
    assert sorted(group.files for group in groups) == [1, 2]
    assert {group.pattern for group in groups} == {"list_<n>.csv"}


def test_known_gap_a_table_with_no_header_that_looks_exactly_like_one_is_shown() -> None:
    """The header rule cannot tell a real header from a first data row made of words when every column below
    holds digits. This is the case the rule accepts, written down so nobody believes it is covered."""
    shape = csv_of("Aeroad,Domane\nCube 5,Trek 2\nCube 6,Trek 3\nCube 7,Trek 4\n")
    assert shape.header_confirmed
    assert shape.header == ("Aeroad", "Domane")


def test_the_streaming_total_is_a_backstop_for_headers_that_lie(tmp_path: Path) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.bin": b"a" * 5000})
    context = archive_module._Context(ArchiveLimits(max_total_bytes=1000), scratch=tmp_path)
    with zipfile.ZipFile(source) as zipped, pytest.raises(archive_module.ArchiveError) as caught:
        archive_module._copy_member(zipped, zipped.infolist()[0], tmp_path / "a.bin", context)
    assert caught.value.code is archive_module.ArchiveErrorCode.TOTAL_TOO_LARGE


def test_a_headerless_all_text_csv_in_an_archive_shows_no_cell(tmp_path: Path) -> None:
    archive = tmp_path / "people.zip"
    archives.FINE["headerless_csv"](archive)
    inventory = inventory_archive(archive, tmp_path / "out")
    [group] = inventory.csv
    assert group.header_confirmed is False
    assert group.header == ["<cell, 7 chars>", "<cell, 7 chars>", "<cell, 16 chars>"]
    for marker in (PERSONA.first_name, PERSONA.last_name, PERSONA.city):
        assert marker not in inventory.to_text() + inventory.to_json()


def test_a_folder_that_cannot_be_read_is_counted_and_the_walk_goes_on(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    (root / "locked").mkdir(parents=True)
    (root / "locked" / "hidden.csv").write_text("a,b\n1,2\n")
    (root / "open.txt").write_text("x")
    (root / "locked").chmod(0)
    try:
        if os.access(root / "locked", os.R_OK):  # a user that can read anyway (root)
            pytest.skip("running with rights that ignore folder permissions")
        inventory = build_inventory(root)
    finally:
        (root / "locked").chmod(0o755)
    assert inventory.problems == {"folder_unreadable": 1}
    assert inventory.archive.files == 1


def test_whatever_a_reader_raises_is_one_counted_class_name(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from trailden_engine.inventory import scan

    def broken(*_args: object, **_kwargs: object) -> None:
        raise ValueError("Zorbald Quixley's secret")

    monkeypatch.setattr(scan._Collector, "read_json", broken)
    root = tmp_path / "tree"
    root.mkdir()
    (root / "a.json").write_text("{}")
    (root / "b.txt").write_text("x")
    inventory = build_inventory(root)
    assert inventory.problems == {"internal_error_ValueError": 1}
    assert inventory.archive.files == 2
    assert "Zorbald" not in inventory.to_text() + inventory.to_json()


# ------------------------------------------------------------------ header reasons, lenient rule, the caps


@pytest.mark.parametrize(("text", "failed", "bad", "cells"), [
    ("Anna,Berg\nPeter,Kovacs\nEva,Nagy\n", ("data_not_numeric",), 0, 2),
    ("Name,Lap 2,Distance\nrun,1,5\nrun,2,6\nrun,3,7\n", ("cells_not_names",), 1, 3),
    ("Name," + "x" * 60 + ",Distance\nrun,1,5\nrun,2,6\nrun,3,7\n", ("cells_not_names",), 1, 3),
    ("Name,Distance\nrun,5\n", ("too_few_rows",), 0, 2),
    ("Name,Distance\nrun\nrun,5\nrun,6\n", ("row_widths_differ",), 0, 2),
    ("Zorbald,5,300\nAnna,6,310\nPeter,7,320\n", ("cells_not_names",), 2, 3),
    ("Report\nName,Distance\nrun,5\nrun,6\n", ("row_widths_differ", "data_not_numeric"), 0, 1),
])
def test_a_masked_header_says_which_rule_it_did_not_meet(
        text: str, failed: tuple[str, ...], bad: int, cells: int) -> None:
    shape = csv_of(text)
    assert not shape.header_confirmed
    assert shape.header_failed == failed
    assert (shape.header_cells_not_names, shape.header_cells) == (bad, cells)


def test_the_lenient_rule_confirms_a_real_header_with_a_few_odd_cells_and_masks_those_cells() -> None:
    names = [f"Column {chr(65 + n)}" for n in range(10)]
    header = [*names[:9], "Lap 2"]  # one cell with a digit, nine name-shaped: 90 %
    rows = "\n".join(",".join(str(n + row) for n in range(10)) for row in range(4))
    text = ",".join(header) + "\n" + rows + "\n"
    strict = csvscan.scan_csv(opener(text.encode()))
    assert not strict.header_confirmed
    assert strict.header_failed == ("cells_not_names",)
    lenient = csvscan.scan_csv(opener(text.encode()), lenient=True)
    assert lenient.header_confirmed
    assert lenient.header[:9] == tuple(names[:9])
    assert lenient.header[9] == "<cell, 5 chars>"  # the odd cell stays masked
    assert (lenient.header_cells_not_names, lenient.header_cells) == (1, 10)


@pytest.mark.parametrize("text", [
    "Zorbald,5,300\nAnna,6,310\nPeter,7,320\n",  # a data row with a name in it
    "Name,Lap 2,Km 3\nrun,1,5\nrun,2,6\nrun,3,7\n",  # a third of the cells odd
    "Anna,Berg\nPeter,Kovacs\nEva,Nagy\n",  # words over words
    "Gravelhawk,Zyphox,Quokkarider\nCube,1200,Giant\nTrek,800,Scott\nCanyon,1500,Specialized\n",
])
def test_the_lenient_rule_still_masks_what_is_surely_not_a_header(text: str) -> None:
    assert not csvscan.scan_csv(opener(text.encode()), lenient=True).header_confirmed


def test_the_report_says_why_a_header_is_masked_and_which_rule_was_used(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    names = [f"Column {chr(65 + n)}" for n in range(9)]
    body = "\n".join(",".join(str(n + row) for n in range(10)) for row in range(4))
    (root / "list.csv").write_text(",".join([*names, "Lap 2"]) + "\n" + body + "\n")
    strict = build_inventory(root).to_text()
    assert "not met: cells_not_names 1 of 10 cells" in strict
    assert "header rule (strict)" in strict
    lenient = build_inventory(root, lenient_headers=True).to_text()
    assert "lenient rule: 1 of 10 cells are not name-shaped, masked" in lenient
    assert "9:Column I | 10:<cell, 5 chars>" in lenient
    assert "header rule (lenient)" in lenient


def test_the_text_is_cut_to_what_can_be_pasted_and_the_data_and_the_json_are_not(tmp_path: Path) -> None:
    from trailden_engine.inventory import report

    root = tmp_path / "tree"
    root.mkdir()
    words = sorted(VOCABULARY - {"zip", "gz"})[:180]
    for index, word in enumerate(words):
        folder = root / word
        folder.mkdir()
        (folder / f"{word}.json").write_text(json.dumps({"a": index, "b": "x"}))
    big = {f"field{chr(97 + n // 26)}{chr(97 + n % 26)}": (n if n % 2 else str(n)) for n in range(260)}
    (root / "big.json").write_text(json.dumps(big))
    inventory = build_inventory(root)
    assert len(inventory.patterns) == 181
    assert len(inventory.json) == 181  # nothing is cut in the data
    big_group = next(group for group in inventory.json if group.pattern == "<word>.json")
    assert len(big_group.paths) == 261
    text = inventory.to_text()
    assert f"... and {181 - report.TEXT_PATTERNS} more patterns" in text
    assert f"... and {181 - report.TEXT_GROUPS} more groups (all of them are in the saved .json)" in text
    assert f"... {261 - report.TEXT_JSON_PATHS} more paths (all are in the saved .json)" in text
    document = json.loads(inventory.to_json())
    assert (len(document["patterns"]), len(document["json"])) == (181, 181)
    assert len(document["json"][0]["paths"]) >= 1
    assert max(len(line) for line in text.splitlines()) <= LINE_WIDTH
