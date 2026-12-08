"""Leak tests of the inventory: made-up personal values planted where the first versions of the rules let
them through. Every test here plants a marker (a made-up name, a heart rate, a date) and asserts that it
reaches neither a shown CSV cell, nor a shown JSON key, nor a name pattern.

They were written first and run against the old rules, where each one failed; the rules were then changed
until they passed (see the report of the change). The structural counterpart, which checks that whatever IS
shown is a generic word, is in ``test_vocabulary.py``.
"""

from __future__ import annotations

import gzip
import io
import json
from pathlib import Path

import pytest

from trailden_engine.inventory import build_inventory, csvscan, jsonscan
from trailden_engine.inventory.masking import mask_component, pattern_is_safe


def opener(data: bytes):  # type: ignore[no-untyped-def]
    return lambda: io.BytesIO(data)


def shown(cells: tuple[str, ...]) -> list[str]:
    return [cell for cell in cells if not cell.startswith("<")]


# ------------------------------------------------------------------ CSV: a first row that is a row of data

# (id, the text of the file, its encoding, the made-up values that must stay out)
CSV_CASES: list[tuple[str, str, str, tuple[str, ...]]] = [
    ("two_column_name_number_list", "Gravelhawk,Zyphox\nCube,1200\nTrek,800\nCanyon,1500\n", "utf-8",
     ("Gravelhawk", "Zyphox")),
    ("two_columns_names_then_numbers", "Zorbald,Quixley\nCube,12\nTrek,8\nCanyon,15\n", "utf-8",
     ("Zorbald", "Quixley")),
    ("key_value_table", "Zorbald,Quixley\nweight,81.5\nheight,1.8\nshoe,43\n", "utf-8",
     ("Zorbald", "Quixley")),
    ("pivot_table", "Zorbald,Anna,Peterson\n1,2,3\n4,5,6\n7,8,9\n", "utf-8",
     ("Zorbald", "Anna", "Peterson")),
    ("quoted_names", '"Zorbald Quixley","Pfeffernussville"\n1,2\n3,4\n5,6\n', "utf-8",
     ("Zorbald", "Pfeffernussville")),
    ("bom_and_semicolon", "Zorbald;Quixley\n1;2\n3;4\n5;6\n", "utf-8-sig", ("Zorbald", "Quixley")),
    ("utf16", "Zorbald,Quixley\n1,2\n3,4\n5,6\n", "utf-16", ("Zorbald", "Quixley")),
    ("cp1252", "Z\u00f6rbald,Quixl\u00e9y\n1,2\n3,4\n5,6\n", "cp1252", ("rbald", "Quixl")),
    ("tab_separated", "Zorbald\tQuixley\n1\t2\n3\t4\n5\t6\n", "utf-8", ("Zorbald", "Quixley")),
    ("urls", "https://zorbald.example/Quixley,www.pfeffernussville.example\n1,2\n3,4\n5,6\n", "utf-8",
     ("zorbald", "Quixley", "pfeffernussville")),
    ("unicode_digits", "Zorbald\u2460,Quixley\u2155\n1,2\n3,4\n5,6\n", "utf-8", ("Zorbald", "Quixley")),
    ("a_first_row_of_words_that_looks_like_a_header",
     "Zorbald,Quixley,Pfeffernussville\n1,2,3\n4,5,6\n7,8,9\n", "utf-8",
     ("Zorbald", "Quixley", "Pfeffernussville")),
    ("headerless_all_text", "Zorbald,Quixley,Pfeffernussville\n" * 4, "utf-8",
     ("Zorbald", "Quixley", "Pfeffernussville")),
    # Names that are made of everyday words are not safe either.
    ("a_name_made_of_common_words", "Best Pool,Day Post,Max\n1,2,3\n4,5,6\n7,8,9\n", "utf-8",
     ("Best Pool", "Day Post", "Max")),
    ("a_name_made_of_words_in_one_cell", "Anna Best,Mark Pool\n1,2\n3,4\n5,6\n", "utf-8",
     ("Anna", "Best", "Mark", "Pool")),
    # A row of lone weak words is not a header: its one strong cell stays masked, as before review 1-4.
    ("a_first_row_of_lone_weak_words", "Max,Pace,Best Pool,Commute\n1,2,3,4\n5,6,7,8\n9,1,2,3\n", "utf-8",
     ("Max", "Pace", "Best Pool", "Commute")),
]


@pytest.mark.parametrize(("text", "encoding", "markers"), [case[1:] for case in CSV_CASES],
                         ids=[case[0] for case in CSV_CASES])
def test_a_planted_value_is_never_shown_as_a_column_name(text: str, encoding: str,
                                                         markers: tuple[str, ...]) -> None:
    shape = csvscan.scan_csv(opener(text.encode(encoding)))
    assert shape.rows >= 2
    flat = " ".join(shape.header)
    for marker in markers:
        assert marker not in flat, (marker, shape.header)


@pytest.mark.parametrize("name", ["list.csv", "list.tsv", "list.csv.gz", "list.tsv.gz"])
def test_the_whole_report_stays_clean_for_every_csv_ending(tmp_path: Path, name: str) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    delimiter = "\t" if ".tsv" in name else ","
    data = f"Zorbald{delimiter}Quixley\nCube{delimiter}12\nTrek{delimiter}8\nCanyon{delimiter}15\n".encode()
    (root / name).write_bytes(gzip.compress(data) if name.endswith(".gz") else data)
    inventory = build_inventory(root)
    assert len(inventory.csv) == 1
    text = inventory.to_text() + inventory.to_json()
    for marker in ("Zorbald", "Quixley"):
        assert marker not in text


# ------------------------------------------------------------------ JSON: keys that are values


def json_paths(document: object) -> set[str]:
    return set(jsonscan.scan_json(opener(json.dumps(document).encode())).paths)


def assert_paths_clean(paths: set[str], markers: tuple[str, ...]) -> None:
    flat = "\n".join(sorted(paths))
    for marker in markers:
        assert marker not in flat, (marker, sorted(paths))


JSON_CASES: list[tuple[str, object, tuple[str, ...]]] = [
    ("a_gear_map_with_one_null_entry",
     {"gear": {"Gravelhawk": {"km": 1}, "Zyphox": {"km": 2}, "Quokkarider": {"km": 3}, "Vexbike": None}},
     ("Gravelhawk", "Zyphox", "Quokkarider", "Vexbike")),
    ("a_map_with_an_optional_extra_field",
     {"gear": {"Gravelhawk": {"km": 1}, "Zyphox": {"km": 2, "retired": True}, "Quokkarider": {"km": 3},
               "Blinkwheel": {"km": 4}}},
     ("Gravelhawk", "Zyphox", "Quokkarider", "Blinkwheel")),
    ("a_five_key_map_of_mixed_types",
     {"gear": {"Gravelhawk": 1, "Zyphox": "x", "Quokkarider": None, "Blinkwheel": [1], "Snorfle": {"a": 1}}},
     ("Gravelhawk", "Zyphox", "Quokkarider", "Blinkwheel", "Snorfle")),
    ("a_small_map", {"gear": {"Aeroad": 1, "Domane": 2}}, ("Aeroad", "Domane")),
    ("a_key_that_is_a_date_fragment", {"_15_07_31": 1, "units": "metric"}, ("_15_07_31", "15_07")),
    ("a_key_that_holds_a_heart_rate", {"hr_219": 1, "units": "metric"}, ("219",)),
    ("a_key_with_a_name_and_a_digit", {"Anna2": 1, "units": "metric"}, ("Anna2",)),
    ("a_top_level_object_keyed_by_names", {"Zorbald": {"steps": 1}, "Quixley": 2, "Pfeffernussville": "x"},
     ("Zorbald", "Quixley", "Pfeffernussville")),
    ("a_name_deep_in_a_record", {"profile": {"Zorbaldq": {"city": "x"}}}, ("Zorbaldq",)),
    ("a_list_of_one_key_objects",
     [{"Zorbald": {"steps": 1}}, {"Quixley": {"steps": 2}}, {"Anna": {"steps": 3}}],
     ("Zorbald", "Quixley", "Anna")),
    ("a_name_made_of_common_words", {"bestPool": 1, "day_post": 2, "units": "x"}, ("bestPool", "day_post")),
    ("a_key_with_a_non_ascii_letter", {"Z\u00f6rbald": 1, "units\u212a": 2}, ("rbald", "units\u212a")),
    # Review 1-4, A2: values spelled with list words, next to one key that is not a list word. The values of
    # each map have one type, so ONE such key is enough to mask them all (no longer "more than half").
    ("a_gear_map_with_one_unknown_name", {"gear": {"Carbon": {"odometer": 1}, "Zyphox": {"odometer": 2}}},
     ("Carbon", "Zyphox")),
    ("a_map_of_country_codes", {"countries": {"HR": 3, "HU": 9}}, ("HR", "HU")),
    ("four_bikes_one_unknown", {"bikes": {"TimeBike": 1, "DirtBike": 2, "Quokkarider": 3, "TrackBike": 4}},
     ("TimeBike", "DirtBike", "Quokkarider", "TrackBike")),
    ("a_map_of_list_words_with_a_null", {"gear": {"Commute": 1, "Training": None, "Zyphox": 2}},
     ("Commute", "Training", "Zyphox")),
    # One-key objects in a list are judged with their siblings, as one map.
    ("one_key_objects_in_a_list", [{"Commute": {"odometer": 1}}, {"Zyphox": {"odometer": 2}}],
     ("Commute", "Zyphox")),
    ("objects_in_a_list_judged_together", [{"Commute": 1, "Training": 2}, {"Zyphox": 3, "Running": 4}],
     ("Commute", "Training", "Zyphox", "Running")),
    # Closed by the word lists, not by the map rule (one key, or keys that are all list words).
    ("a_lone_one_key_object_named_by_a_brand", {"shoes": {"OnCloud": {"odometer": 3}}}, ("OnCloud", "Cloud")),
    ("a_map_of_names_made_of_list_words", {"names": {"Speed": 1, "Daily": 2, "Body": 3, "In": 4}},
     ("Speed", "Daily", "Body", "In")),
    ("a_map_of_devices_made_of_list_words", {"devices": {"Index": 1, "Descent": 2, "SpeedSensor": 4}},
     ("Index", "Descent", "SpeedSensor")),
    # Nothing that was masked before review 1-4 may show now: an object in a list is still judged alone too,
    # and keys that are not shown (also lone weak words) still count for the half rule.
    ("an_odd_object_in_a_list_of_records", [{"distance": 1, "name": "x"},
                                            {"Zorbald": 1, "Quixley": "y", "Commute": [1]}], ("Commute",)),
    ("lone_weak_keys_count_for_the_half_rule", {"Commute": 1, "Max": "x", "Best": [1]}, ("Commute",)),
]


@pytest.mark.parametrize(("document", "markers"), [case[1:] for case in JSON_CASES],
                         ids=[case[0] for case in JSON_CASES])
def test_a_planted_value_is_never_shown_as_a_json_key(document: object, markers: tuple[str, ...]) -> None:
    assert_paths_clean(json_paths(document), markers)


def test_a_record_with_values_of_several_types_keeps_its_field_names() -> None:
    """The other side of the rule: an unknown key in a record (values of several types) masks only itself."""
    paths = json_paths({"distance": 1, "name": "x", "Zorbald": [1], "note": None})
    assert {"$.distance", "$.name", "$.note", "$.<key>"} <= paths
    listed = json_paths([{"distance": 1, "name": "x"}, {"distance": 2, "name": "y", "Zorbald": 3}])
    assert {"$[].distance", "$[].name", "$[].<key>"} <= listed
    single = json_paths([{"summarizedActivitiesExport": [{"distance": 1}]}])
    assert "$[].summarizedActivitiesExport[].distance" in single


def test_a_list_too_long_to_look_at_first_shows_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Objects in a list are judged together, so the list is looked at before it is walked. That look is
    bounded like the walk: past the budget, every key of the list's objects is masked, and the file says
    so."""
    monkeypatch.setattr(jsonscan, "MAX_NODES", 50)
    document = [{"distance": n, "name": "x"} for n in range(100)]
    shape = jsonscan.scan_json(opener(json.dumps(document).encode()))
    assert not any("distance" in path or "name" in path for path in shape.paths), sorted(shape.paths)
    assert shape.truncated
    assert shape.nodes_capped


def test_a_keys_with_digits_hide_the_digits() -> None:
    paths = json_paths({"items": [{"hr_219": 1, "zone2": 3, "_2031_07_15": 4, "units": "x"}]})
    assert not any(any(ch.isdigit() for ch in path) for path in paths)


# ------------------------------------------------------------------ names of files and folders


@pytest.mark.parametrize(("name", "hidden"), [
    ("Best Pool.csv", ("Best", "Pool")),
    ("ToBy.csv", ("To", "By")),
    ("Day-Post.fit", ("Day", "Post")),
    ("Day_Post_Activities.fit", ("Day", "Post")),
    ("Star Race.gpx", ("Star", "Race")),
    ("Mass Bone Fat.json", ("Mass", "Bone", "Fat")),
    ("New Old Walk.csv", ("New", "Old", "Walk")),
    ("Split.csv", ("Split",)),
])
def test_a_name_made_of_everyday_words_is_masked(name: str, hidden: tuple[str, ...]) -> None:
    pattern = mask_component(name)
    for word in hidden:
        assert word.lower() not in pattern.lower(), pattern
    assert pattern_is_safe(pattern)


def test_a_look_alike_letter_does_not_pass_as_an_ascii_word() -> None:
    """The Kelvin sign lower-cases to a plain k: that must not turn it into the word it spells."""
    pattern = mask_component("\u212audos.csv")
    assert pattern == "<word>.csv"
    assert pattern.isascii()
    assert mask_component("\u0130nfo.csv") == "<word>.csv"  # a dotted capital I
    assert mask_component("fil\u017fes.csv") == "<word>.csv"  # a long s
