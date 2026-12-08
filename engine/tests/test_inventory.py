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
    # "in" and "on" are in no list (review 1-4: Part_On, All-In spell names).
    ("run_in_Pfeffernussville.tcx.gz", "run_<word>_<word>.tcx.gz"),
    # A name that is also a first name is not generic: "max" and "di" only count in the known pairs.
    ("Max_Mustermann.json", "<word>_<word>.json"),
    ("di.json", "<word>.json"),
    ("max.csv", "<word>.csv"),
    # Endings that are not in the list are masked like any other word.
    ("data.Smith", "data.<word>"),
    ("notes.jane", "notes.<word>"),
    ("it's.txt", "<word>'<word>.txt"),
    ("a@b", "<word>?<word>"),
    ("\u00e9t\u00e9 2031.csv", "<word> <n>.csv"),
    ("\u0645\u0631\u062d\u0628\u0627", "<word>"),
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
    """Every letter run left in a pattern, without its placeholders and ending, is a known word, in ASCII,
    and a phrase word (max, di, met) stands right beside its partner.

    Written apart from ``mask_component`` and ``pattern_is_safe``: another reading of the same rule."""
    if not pattern.isascii() or "@" in pattern:
        return False
    for part in pattern.split("/"):
        stem = part
        for _ in range(2):
            head, dot, tail = stem.rpartition(".")
            if dot and head and tail.lower() in EXTENSIONS:
                stem = head
        stem = re.sub(r"<(?:email|uuid|hex|n|word|long name)>", "<>", stem)
        pieces: list[tuple[str, int, int]] = []  # (word, start, end) in stem
        for match in re.finditer(r"[^\W\d_]+", stem):
            parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[^\W\d_]", match.group())
            if "".join(parts) != match.group():
                return False
            position = match.start()
            for piece in parts:
                pieces.append((piece, position, position + len(piece)))
                position += len(piece)
        for index, (piece, start_at, end_at) in enumerate(pieces):
            if piece.lower() in VOCABULARY:
                continue
            before = pieces[index - 1] if index else None
            after = pieces[index + 1] if index + 1 < len(pieces) else None
            joined = (
                before is not None and (before[0].lower(), piece.lower()) in PHRASES
                and re.fullmatch(r"(?:[^\w<>]|_)*", stem[before[2]:start_at]) is not None
            ) or (
                after is not None and (piece.lower(), after[0].lower()) in PHRASES
                and re.fullmatch(r"(?:[^\w<>]|_)*", stem[end_at:after[1]]) is not None
            )
            if not joined:
                return False
    return True


def test_the_second_checkers_hold_a_phrase_word_to_its_partner() -> None:
    for pattern in ("max.csv", "Max_<n>.csv", "Max-Data.csv", "MaxMeta.csv", "di.json", "DI_Data"):
        assert not pattern_is_safe(pattern), pattern
        assert not independent_check(pattern), pattern
    for pattern in ("MaxMet.csv", "Max_Met.csv", "DI_CONNECT", "DI-Connect-Fitness",
                    "MetricsMaxMetData_<n>.json"):
        assert pattern_is_safe(pattern), pattern
        assert independent_check(pattern), pattern


def test_random_names_never_leave_an_unknown_word_in_a_pattern() -> None:
    rng = random.Random(20310715)  # noqa: S311 - a fixed seed for a repeatable test, nothing to do with secrets
    alphabet = string.ascii_letters + string.digits + "  _-.()@'" + "\u00e9\u00f6\u0151\u4e2d\u0416"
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


MASKED_CELL = re.compile(r"<cell (?:1-3|4-8|9-16|17-32|33\+) chars>")


@pytest.mark.parametrize("text", [
    # a list of names, no digits anywhere
    "Anna,Berg\nPeter,Kovacs\nEva,Nagy\n",
    # names first, digits in only one of three columns (a gear or contacts list), and with two columns
    "Gravelhawk,Zyphox,Quokkarider\nCube,1200,Giant\nTrek,800,Scott\nCanyon,1500,Specialized\n",
    "Gravelhawk,Zyphox\nCube,1200\nTrek,800\nCanyon,1500\n",
    # one data row only
    "First Name,Last Name,Weight\nAnna,Berg,81\n",
    # a first row that is data, with a name in it
    "Zorbald,5,300\nAnna,6,310\nPeter,7,320\n",
    # a title line above a wider table
    "Report\nName,Distance\nrun,5\nrun,6\n",
    # mostly words that are not generic column words
    "A very long column title here,Distance\n1,5\n2,6\n3,7\n",
])
def test_a_first_row_that_is_not_surely_a_header_is_masked(text: str) -> None:
    shape = csv_of(text)
    assert not shape.header_confirmed
    assert all(MASKED_CELL.fullmatch(cell) for cell in shape.header)


@pytest.mark.parametrize(("text", "shown"), [
    ("Name,Lap 2,Distance\nrun,1,5\nrun,2,6\nrun,3,7\n", ("Name", "<cell 4-8 chars>", "Distance")),
    ("Name,Mail@home,Distance\nrun,1,5\nrun,2,6\nrun,3,7\n", ("Name", "<cell 9-16 chars>", "Distance")),
    ("Name," + "x" * 60 + ",Distance\nrun,1,5\nrun,2,6\nrun,3,7\n", ("Name", "<cell 33+ chars>", "Distance")),
    ("Name,Gewicht,Distance,Elapsed Time\nrun,1,5,3\nrun,2,6,4\nrun,3,7,5\n",
     ("Name", "<cell 4-8 chars>", "Distance", "Elapsed Time")),
])
def test_a_real_header_with_a_cell_that_is_not_a_generic_word_shows_the_rest_and_masks_that_cell(
        text: str, shown: tuple[str, ...]) -> None:
    shape = csv_of(text)
    assert shape.header_confirmed
    assert shape.header == shown


def test_cells_are_masked_with_a_length_range_only() -> None:
    shape = csv_of("Anna,Berg\nPeter,Kovacs\nEva,Nagy\n")
    assert shape.header == ("<cell 4-8 chars>", "<cell 4-8 chars>")
    shape = csv_of("Zorbald Quixley Pfeffernussville,A\n1,2\n3,4\n5,6\n")
    assert shape.header == ("<cell 17-32 chars>", "<cell 1-3 chars>")


@pytest.mark.parametrize(("text", "encoding", "label", "delimiter"), [
    ("A;B\n1;2\n3;4\n5;6\n", "utf-8", "ascii", "semicolon"),
    ("A\tB\n1\t2\n3\t4\n5\t6\n", "utf-8", "ascii", "tab"),
    ("A|B\n1|2\n3|4\n5|6\n", "utf-8", "ascii", "pipe"),
    ("\u00c1,B\n1,2\n3,4\n5,6\n", "utf-8", "utf-8", "comma"),
    ("\u00c1,B\n1,2\n3,4\n5,6\n", "utf-8-sig", "utf-8 with BOM", "comma"),
    ("\u00c1,B\n1,2\n3,4\n5,6\n", "utf-16", "utf-16", "comma"),
    ("\u00c1,B\n1,2\n3,4\n5,6\n", "cp1252", "not utf-8 (read as windows-1252)", "comma"),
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
    shape = json_shape({"items": [{"id": 1, "name": "x", "values": ["a", "b"]}, {"id": 2, "name": None}]})
    # A lone "id" is a weak word (a country or state code; review 1-4): masked, and the record keeps the rest.
    assert set(shape.paths) == {"$", "$.items", "$.items[]", "$.items[].<key>", "$.items[].name",
                                "$.items[].values", "$.items[].values[]"}
    assert dict(shape.paths["$.items[].name"].types) == {"string": 1, "null": 1}
    assert (shape.paths["$.items"].array_min, shape.paths["$.items"].array_max) == (2, 2)
    assert (shape.paths["$.items[].values"].array_min, shape.paths["$.items[].values"].array_max) == (2, 2)


@pytest.mark.parametrize(("key", "shown"), [
    ("distance", True), ("_private", True), ("heartRate", True), ("avg_hr", True), ("userProfilePK", True),
    ("k" * 40, False), ("vo2Max", False), ("a" * 41, False), ("2031-07-15", False), ("20310715", False),
    ("Zorbald Quixley", False), ("zorbald@mailzz.example", False), ("zone1234", False),
    ("id0123456789abcdef", False), ("1abc", False), ("", False), ("name!", False), ("Zorbald", False),
    ("Anna2", False), ("hr_219", False), ("_15_07_31", False),
])
def test_a_key_is_shown_only_if_every_word_in_it_is_a_generic_word(key: str, shown: bool) -> None:
    assert (jsonscan.shown_key(key) == key) is shown
    assert shown or jsonscan.shown_key(key) == "<key>"


def test_an_object_whose_keys_look_like_data_has_all_keys_masked() -> None:
    gear = {name: {"type": "bike", "km": n} for n, name in enumerate(
        ["Gravelhawk", "Zyphox", "Quokkarider", "Blinkwheel", "akos_b"])}
    shape = json_shape({"gear": gear})
    assert "$.gear.<key>.type" in shape.paths  # "km" alone is a weak word (review 1-4): masked by itself
    assert not any(name in path for path in shape.paths for name in gear)
    assert shape.maps_collapsed == 1
    # Whatever the values are: a missing entry, an optional field, mixed types, a small map.
    for odd in ({**gear, "Vexbike": None}, {**gear, "Zyphox": {"type": "bike", "km": 1, "retired": True}},
                {"Gravelhawk": 1, "Zyphox": "x", "Quokkarider": None, "Blinkwheel": [1], "Snorfle": {"a": 1}},
                {"Aeroad": 1, "Domane": 2}):
        paths = json_shape({"gear": odd}).paths
        assert not any(name in path for path in paths for name in odd), paths
    # Keys that are all generic words are field names: shown. A generic key among unknown ones is masked too.
    record = json_shape({"gear": {"name": 1, "type": "x", "value": None, "values": [1]}})
    assert "$.gear.name" in record.paths
    assert record.maps_collapsed == 0
    mixed = json_shape({"gear": {"name": 1, "Zorbald": 2, "Quixley": 3}})
    assert "$.gear.name" not in mixed.paths
    assert "$.gear.<key>" in mixed.paths
    # One unknown key among values of one type: the keys are data, all are masked (review 1-4, A2: this used
    # to show "name" and "type", which is how a gear map of list words next to one real name came out).
    single = json_shape({"gear": {"name": 1, "type": 2, "Zorbald": 3}})
    assert set(single.paths) == {"$", "$.gear", "$.gear.<key>"}
    assert single.maps_collapsed == 1
    # One unknown key among values of several types (a record) is masked on its own.
    record_with_one = json_shape({"gear": {"name": 1, "type": "x", "Zorbald": 3}})
    assert {"$.gear.name", "$.gear.type", "$.gear.<key>"} <= set(record_with_one.paths)
    assert record_with_one.maps_collapsed == 0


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
    # "media" is a place (review 1-4): not a path word, so Strava's media folder is masked.
    assert patterns["<word>/<uuid>.jpg"] == 2
    assert patterns["<word>/<word>_<word>.jpg"] == 1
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
    assert activities.header_cells_not_generic == 0
    repeated = {item.name: item.columns for item in activities.repeated_names}
    assert repeated == {"Elapsed Time": [6, 16], "Distance": [7, 18]}
    for masked in ("bikes.csv", "gear_<word>.csv", "profile.csv", "<word>_<word>_contacts.csv"):
        assert not groups[masked].header_confirmed, masked
    # German column names are not in the (English) list: masked, by length range only.
    legacy = groups["logins_<word><n>.csv"]
    assert not legacy.header_confirmed
    assert legacy.header == ["<cell 4-8 chars>", "<cell 9-16 chars>", "<cell 4-8 chars>"]
    assert (legacy.delimiter, list(legacy.encodings)) == ("semicolon", ["not utf-8 (read as windows-1252)"])
    gz = groups["reactions.csv.gz"]
    assert (gz.rows_min, gz.header_confirmed) == (8, True)  # read through gzip, never unpacked
    assert gz.header == ["Reaction Date", "Activity ID", "Reaction Count"]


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
    # What the ZIPs hold, folders too (a folder the ZIP only implies is a member): the export has 11 files and
    # 7 folders; Part1 has 4 files; Part2 has 300 files in one folder.
    assert facts.members == (11 + 7) + 4 + (300 + 1)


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
    # "daily" is a name (review 1-4): not a path word.
    by_date = groups["DI_CONNECT/DI-Connect-Wellness/<n>-<n>-<n>_<n>-<n>-<n>_<n>_<word>Data.json"]
    assert {row.path for row in by_date.paths} == {
        "$", "$.entries", "$.entries.<key>", "$.entries.<key>.owner", "$.entries.<key>.steps"}
    preferences = groups["DI_CONNECT/DI-Connect-User/preferences.json"]
    # Six of the seven keys are names, dates and an e-mail address: all of them are masked, "units" too.
    assert {row.path for row in preferences.paths} == {"$", "$.<key>", "$.<key>[]", "$.<key>.<key>"}
    gear = groups["DI_CONNECT/DI-Connect-User/gear.json"]
    assert {"$.gear.<key>.odometer", "$.gear.<key>.type"} <= {row.path for row in gear.paths}
    assert gear.maps_collapsed == 1


def test_the_text_is_short_lines_and_the_json_says_the_same(strava: Described, garmin: Described) -> None:
    for described in (strava, garmin):
        lines = described.text.splitlines()
        assert max(len(line) for line in lines) <= LINE_WIDTH
        document = json.loads(described.json_text)
        assert document["archive"]["files"] == described.inventory.archive.files
        assert document["format_version"] == 2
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
                                 "data/records.csv": b"a,b\n1,2\n3,4\n5,6\n"})
    limits = ArchiveLimits(max_ratio=20, ratio_floor_bytes=2 * MIB, free_space_reserve_bytes=0)
    inventory = inventory_archive(source, tmp_path / "out", limits=limits)
    assert inventory.problems.get("ratio_too_high") == 2
    assert [group.pattern for group in inventory.csv] == ["data/records.csv"]
    assert (tmp_path / "out/data/x.csv.gz").stat().st_size < MIB  # still the small stored file
    assert archive_module  # (the module under test is imported for its limits above)


# ------------------------------------------------------------------ grouping, and what the rules do not catch


def test_json_files_of_one_name_pattern_are_one_group_only_when_their_keys_are_alike(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    fields = ["distance", "duration", "speed", "cadence", "calories", "steps", "weight", "height", "stress",
              "score"]
    for day in range(1, 4):
        record = {name: (n if n % 2 else str(n)) for n, name in enumerate(fields)}  # mixed: a record
        if day == 3:
            record["note"] = 1  # an optional key
        (root / f"20310715_{day}_lists.json").write_text(json.dumps({"items": [record]}))
    other = {"other": {"value": "y", "values": [1]}}  # another schema
    (root / "20310715_9_lists.json").write_text(json.dumps(other))
    inventory = build_inventory(root)
    groups = sorted(inventory.json, key=lambda group: -group.files)
    assert [group.files for group in groups] == [3, 1]
    assert {group.pattern for group in groups} == {"<n>_<n>_lists.json"}
    rows = {row.path: row for row in groups[0].paths}
    assert rows["$.items[].note"].files == 1  # optional: in 1 of the 3 files
    assert rows["$.items[].distance"].files == 3
    assert "(in 1 of 3 files)" in inventory.to_text()


def test_csv_files_with_the_same_name_pattern_but_other_columns_are_listed_apart(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "records_1.csv").write_text("Name,Km\nrun,5\nrun,6\nrun,7\n")
    (root / "records_2.csv").write_text("Name,Km\nrun,8\nrun,9\nrun,1\n")
    (root / "records_3.csv").write_text("Date,Km,Time\n1,2,3\n4,5,6\n7,8,9\n")
    groups = build_inventory(root).csv
    assert sorted(group.files for group in groups) == [1, 2]
    assert {group.pattern for group in groups} == {"records_<n>.csv"}


def test_known_gap_a_headerless_table_whose_first_row_is_generic_words_is_shown() -> None:
    """A first row made only of generic column words over rows of digits is taken for a header, whether it is
    one or not. That is the case the rule accepts, written down so nobody believes it is covered: what is
    shown is a list of generic words, nothing personal. (A first row of names is never shown: see
    ``test_inventory_leaks``.)"""
    shape = csv_of("Distance,Elapsed Time\n1,2\n3,4\n5,6\n")
    assert shape.header_confirmed
    assert shape.header == ("Distance", "Elapsed Time")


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
    assert group.header == ["<cell 4-8 chars>", "<cell 4-8 chars>", "<cell 9-16 chars>"]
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


# ------------------------------------------------------------------ header reasons, the caps


@pytest.mark.parametrize(("text", "failed", "bad", "cells"), [
    ("Anna,Berg\nPeter,Kovacs\nEva,Nagy\n", ("few_generic_words", "data_not_numeric"), 2, 2),
    ("Name,Distance\nrun,5\n", ("too_few_rows",), 0, 2),
    ("Name,Distance\nrun\nrun,5\nrun,6\n", ("row_widths_differ",), 0, 2),
    ("Zorbald,5,300\nAnna,6,310\nPeter,7,320\n", ("few_generic_words",), 3, 3),
    ("Report\nName,Distance\nrun,5\nrun,6\n", ("row_widths_differ", "data_not_numeric"), 0, 1),
    ("Gravelhawk,Zyphox\nCube,1200\nTrek,800\nCanyon,1500\n", ("few_generic_words",), 2, 2),
])
def test_a_masked_header_says_which_rule_it_did_not_meet(
        text: str, failed: tuple[str, ...], bad: int, cells: int) -> None:
    shape = csv_of(text)
    assert not shape.header_confirmed
    assert shape.header_failed == failed
    assert (shape.header_cells_not_generic, shape.header_cells) == (bad, cells)


def test_a_header_needs_a_clear_majority_of_generic_words() -> None:
    names = ["Distance", "Elapsed Time", "Heart Rate", "Moving Time", "Calories", "Steps"]
    rows = "\n".join(",".join(str(n + row) for n in range(10)) for row in range(4))
    six = csv_of(",".join([*names[:6], "x1", "x2", "x3", "x4"]) + "\n" + rows + "\n")  # 6 of 10: confirmed
    assert six.header_confirmed
    assert six.header[:6] == tuple(names)
    assert all(MASKED_CELL.fullmatch(cell) for cell in six.header[6:])
    five = csv_of(",".join([*names[:5], "x1", "x2", "x3", "x4", "x5"]) + "\n" + rows + "\n")  # 5 of 10: not
    assert not five.header_confirmed
    assert five.header_failed == ("few_generic_words",)
    assert all(MASKED_CELL.fullmatch(cell) for cell in five.header)


def test_the_report_says_why_a_header_is_masked_and_what_a_confirmed_one_masks(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "records_1.csv").write_text("Name,Zorbald\nrun,5\nrun,6\nrun,7\n")
    (root / "records_2.csv").write_text("Name,Distance,Gewicht\nrun,5,1\nrun,6,2\nrun,7,3\n")
    text = " ".join(build_inventory(root).to_text().split())
    assert "not met: few_generic_words 1 of 2 cells" in text
    assert "each cell by its length range" in text
    assert "1 of 3 cells are not generic words" in text
    assert "1:Name | 2:Distance | 3:<cell 4-8 chars>" in text
    assert "<cell 4-8 chars>" in text
    assert "header rule" not in text


def test_the_text_is_cut_to_what_can_be_pasted_and_the_data_and_the_json_are_not(tmp_path: Path) -> None:
    from trailden_engine.inventory import report

    root = tmp_path / "tree"
    root.mkdir()
    words = sorted(VOCABULARY - {"zip", "gz"})[:180]
    for index, word in enumerate(words):
        folder = root / word
        folder.mkdir()
        (folder / f"{word}.json").write_text(json.dumps({"a": index, "b": "x"}))
    generic = sorted(VOCABULARY)[:17]
    keys = [f"{first}{second.capitalize()}" for first in generic for second in generic][:260]
    assert len(set(keys)) == 260
    big = {key: (n if n % 2 else str(n)) for n, key in enumerate(keys)}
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
