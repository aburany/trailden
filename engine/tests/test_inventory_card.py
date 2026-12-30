"""The inventory of a made-up ResMed card: what it says, also when the card is not as expected."""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import pytest

from trailden_engine.inventory import Inventory, build_inventory, cardscan, inventory_archive
from trailden_engine.inventory.report import LINE_WIDTH, EdfKind
from trailden_engine.readers import edf as edf_reader
from trailden_engine.testing.archives import PERSONA
from trailden_engine.testing.cards import (
    ODD_FILES,
    Note,
    Signal,
    build_card,
    build_card_archive,
    edf_bytes,
    events_file,
    flow_file,
    write_card,
)

START = datetime(2031, 7, 15, 22, 31)


def tree(root: Path, files: dict[str, bytes]) -> Inventory:
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return build_inventory(root)


def kind(inventory: Inventory, name: str) -> EdfKind:
    return next(row for row in inventory.edf if row.kind == name)


def flat(inventory: Inventory) -> str:
    return " ".join(inventory.to_text().split())


@pytest.fixture(scope="module")
def card(tmp_path_factory: pytest.TempPathFactory) -> Inventory:
    folder = tmp_path_factory.mktemp("card")
    build_card_archive(folder / "card.zip", nights=5)
    return inventory_archive(folder / "card.zip", folder / "unpacked")


# ------------------------------------------------------------------ a card as expected


def test_the_folders_and_the_kinds_of_a_night(card: Inventory) -> None:
    layout = card.card
    assert layout is not None
    assert (layout.cards, layout.top_level_depth) == (1, 0)
    assert (layout.night_folders, layout.span) == (5, "up to a week")
    assert [(row.kinds, row.folders) for row in layout.nights] == [(["BRP", "PLD", "SA2", "EVE", "CSL"], 5)]
    assert layout.several_files_of_a_kind == "some"
    assert layout.file_names_as_expected == "all"
    assert (layout.file_date_is_folder_date, layout.file_date_is_next_day) == ("some", "some")
    assert layout.top_level == {"Identification.crc": 1, "Identification.json": 1, "JOURNAL.jnl": 1,
                                "SETTINGS/": 2, "STR.edf": 1}
    assert (layout.other_top_level_files, layout.other_top_level_folders, layout.other_folders_in_datalog,
            layout.files_in_datalog_itself, layout.files_deeper_than_a_night) == (2, 1, 0, 0, 0)


def test_each_kind_of_edf_file_has_its_signals_units_and_rates(card: Inventory) -> None:
    assert [(row.kind, row.files, row.read) for row in card.edf] == [
        ("STR", 1, 1), ("BRP", 7, 7), ("PLD", 7, 7), ("SA2", 7, 7), ("EVE", 7, 7), ("CSL", 7, 7)]
    assert all(row.crc_beside == "none" and row.not_read == {} for row in card.edf)
    [layout] = kind(card, "BRP").layouts
    assert (layout.files, layout.variant, layout.record_length) == (7, "other", "60 s")
    assert [(row.position, row.label, row.unit, row.rate, row.ranges) for row in layout.signals] == [
        (1, "Flow.40ms", "L/s", "25 Hz", "same"), (2, "Press.40ms", "cmH2O", "25 Hz", "same"),
        (3, "Crc16", "no unit", "1 a record", "same")]
    [summary] = kind(card, "STR").layouts
    assert (summary.variant, summary.record_length, len(summary.signals)) == ("other", "1 day", 78)
    assert (2, "MaskOn", "<unit 4-8 chars>", "20 a record") in [
        (row.position, row.label, row.unit, row.rate) for row in summary.signals]
    assert {row.rate for row in kind(card, "PLD").layouts[0].signals} == {"0.5 Hz", "1 a record"}


def test_event_texts_and_the_oximeter(card: Inventory) -> None:
    events = kind(card, "EVE")
    assert [(row.text, row.with_a_length) for row in events.event_texts] == [
        ("Hypopnea", "all"), ("Obstructive apnea", "all"), ("Recording starts", "all")]
    assert events.other_event_texts == "1"
    assert kind(card, "SA2").oximeter_values_change == "some"  # one night of five
    assert kind(card, "SA2").same_start_as_a_flow_file == "all"
    assert events.same_start_as_a_flow_file == "none"
    assert kind(card, "STR").oximeter_values_change == "-"  # never said of the summary


@pytest.mark.parametrize(("attached", "word"), [(0, "none"), (5, "all")])
def test_a_card_with_and_without_an_oximeter(tmp_path: Path, attached: int, word: str) -> None:
    inventory = tree(tmp_path / "t", build_card(oximeter_nights=attached).files)
    assert kind(inventory, "SA2").oximeter_values_change == word


def test_a_number_that_tells_how_long_a_night_was_is_only_a_range(tmp_path: Path) -> None:
    inventory = tree(tmp_path / "t", {"DATALOG/20310715/20310715_223100_BRP.edf": flow_file(START, 437)})
    assert kind(inventory, "BRP").records == {"100-999": 1}
    text = inventory.to_text() + inventory.to_json()
    assert "437" not in text
    # 437 minutes are 2.6 MB: with the exact size, and the rate above, the length could be worked out.
    assert inventory.archive.unpacked_mb == 10
    assert [row.size_mb for row in inventory.types] == [10]
    assert "up to 10 MB" in text


def test_the_text_keeps_its_line_width_and_the_json_holds_the_same(card: Inventory) -> None:
    text = card.to_text()
    assert max(len(line) for line in text.splitlines()) <= LINE_WIDTH
    assert "== ResMed card (the layout, no dates) ==" in text
    data = json.loads(card.to_json())
    assert data["card"]["night_folders"] == 5
    assert [row["kind"] for row in data["edf"]] == ["STR", "BRP", "PLD", "SA2", "EVE", "CSL"]


def test_an_export_that_is_no_card_has_neither_section(tmp_path: Path) -> None:
    inventory = tree(tmp_path / "t", {"activities.csv": b"a,b\n1,2\n"})
    assert (inventory.card, inventory.edf) == (None, [])
    assert "EDF" not in inventory.to_text()
    assert "ResMed" not in inventory.to_text()


# ------------------------------------------------------------------ a card that is not as expected


def test_a_folder_above_the_card_and_other_upper_and_lower_case(tmp_path: Path) -> None:
    files = {f"My card/{name.lower()}": data for name, data in build_card(nights=2).files.items()}
    inventory = tree(tmp_path / "t", files)
    assert inventory.card is not None
    assert (inventory.card.cards, inventory.card.top_level_depth, inventory.card.night_folders) == (1, 1, 2)
    assert [row.kind for row in inventory.edf] == ["STR", "BRP", "PLD", "SA2", "EVE", "CSL"]


def test_what_is_not_known_is_counted_as_such(tmp_path: Path) -> None:
    flow = flow_file(START, 1)
    inventory = tree(tmp_path / "t", {
        "DATALOG/20310715/20310715_223100_BRP.edf": flow,
        "DATALOG/20310715/20310715_223100_XYZ.edf": flow,
        "DATALOG/20310717/20310717_223100_BRP.edf": flow,
        "DATALOG/20310717/notes.edf": flow,
        "DATALOG/20310717/deeper/20310717_223100_BRP.edf": flow,
        "DATALOG/20319999/20310717_223100_BRP.edf": flow,  # not a date
        "DATALOG/Zorbald/a.txt": b"x",
        "DATALOG/20310718_223100_BRP.edf": flow,
        "Firmware/b.bin": b"\x00\xff",
        "readme.txt": b"x",
    })
    layout = inventory.card
    assert layout is not None
    assert layout.night_folders == 2
    assert sorted((row.kinds, row.folders) for row in layout.nights) == [(["BRP", "another kind"], 2)]
    assert layout.file_names_as_expected == "some"
    assert (layout.other_folders_in_datalog, layout.files_in_datalog_itself, layout.files_deeper_than_a_night,
            layout.other_top_level_files, layout.other_top_level_folders) == (2, 1, 3, 2, 1)
    assert kind(inventory, "another kind").files == 2
    assert kind(inventory, "BRP").crc_beside == "none"


def test_checksums_beside_the_files_are_said(tmp_path: Path) -> None:
    stem = "DATALOG/20310715/20310715_2231"
    inventory = tree(tmp_path / "t", {f"{stem}00_BRP.edf": flow_file(START, 1), f"{stem}00_BRP.crc": b"ab",
                                      f"{stem}00_EVE.edf": events_file(START, []), f"{stem}00_EVE.crc": b"ab",
                                      f"{stem}01_EVE.edf": events_file(START, [])})
    assert (kind(inventory, "BRP").crc_beside, kind(inventory, "EVE").crc_beside) == ("all", "some")


def test_an_empty_night_folder_counts_as_a_night_without_files(tmp_path: Path) -> None:
    (tmp_path / "t" / "DATALOG" / "20310720").mkdir(parents=True)
    inventory = tree(tmp_path / "t", {"DATALOG/20310715/20310715_223100_EVE.edf": events_file(START, [])})
    assert inventory.card is not None
    assert sorted((row.kinds, row.folders) for row in inventory.card.nights) == [([], 1), (["EVE"], 1)]
    assert "none: 1 folders" in inventory.to_text()


def test_every_way_a_file_can_be_wrong_is_counted_and_the_run_goes_on(tmp_path: Path) -> None:
    files = {f"DATALOG/20310715/20310715_2231{number:02}_BRP.edf": build(PERSONA)
             for number, (build, _) in enumerate(ODD_FILES.values())}
    files["DATALOG/20310715/20310715_233100_BRP.edf"] = flow_file(START, 1)
    inventory = tree(tmp_path / "t", files)
    codes = [code for _, code in ODD_FILES.values() if code]
    row = kind(inventory, "BRP")
    assert row.not_read == {code: codes.count(code) for code in sorted(set(codes))}
    assert row.read == len(ODD_FILES) - len(codes) + 1
    assert row.data_length["shorter"] >= 3
    assert row.data_length["not_declared"] == 1
    assert inventory.problems == {}
    assert "an unusual length" in flat(inventory)  # the record of 27,219 s is not shown as a number
    assert "27219" not in inventory.to_json()


def test_signals_whose_ranges_differ_or_cannot_be_used_are_said(tmp_path: Path) -> None:
    def one(low: str, digital: tuple[str, str] = ("-9", "9")) -> bytes:
        return edf_bytes([Signal("Flow.40ms", "L/s", 1500, physical=(low, "1"), digital=digital),
                          Signal("Press.40ms", "cmH2O", 1500)], 1, start=START)

    folder = "DATALOG/20310715/20310715_22310"
    same = tree(tmp_path / "a", {f"{folder}0_BRP.edf": one("-1"), f"{folder}1_BRP.edf": one("-1")})
    differs = tree(tmp_path / "b", {f"{folder}0_BRP.edf": one("-1"), f"{folder}1_BRP.edf": one("-3")})
    broken = tree(tmp_path / "c", {f"{folder}0_BRP.edf": one("-1", ("9", "9"))})
    for inventory, word in ((same, "same"), (differs, "differs"), (broken, "not_usable")):
        [layout] = kind(inventory, "BRP").layouts
        assert [row.ranges for row in layout.signals] == [word, "same"]


def test_files_of_more_layouts_than_the_cap_are_counted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cardscan, "MAX_LAYOUTS", 2)
    files = {f"DATALOG/20310715/20310715_22310{number}_BRP.edf": edf_bytes(
        [Signal("Flow", "L", 60)] * number, 1, start=START) for number in range(1, 6)}
    row = kind(tree(tmp_path / "t", files), "BRP")
    assert (len(row.layouts), row.files_of_more_layouts, row.read) == (2, 3, 5)


# ------------------------------------------------------------------ time and memory


def test_the_different_event_texts_are_kept_up_to_a_cap(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cardscan, "MAX_OTHER_TEXTS", 5)
    scan = cardscan.CardScan()
    path = tmp_path / "20310715_223100_EVE.edf"
    path.write_bytes(events_file(START, [Note(n, f"t{n}") for n in range(30)]))
    scan.edf(path, path.name)
    assert len(scan.kinds["EVE"].other_texts) == 5


def test_a_file_over_the_size_cap_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(edf_reader.read_edf, "__kwdefaults__", {"max_bytes": 1000})
    inventory = tree(tmp_path / "t", {"DATALOG/20310715/20310715_223100_BRP.edf": flow_file(START, 1)})
    assert kind(inventory, "BRP").not_read == {"too_large": 1}


def test_a_year_of_small_files_goes_through_the_unpacking_and_the_report(tmp_path: Path) -> None:
    """365 nights of five files: within the default limits, and quick."""
    one = build_card(nights=1, minutes=1).files
    night = {name.rpartition("_")[2]: data for name, data in one.items() if name.startswith("DATALOG/")}
    days = [datetime.fromordinal(START.toordinal() + n) for n in range(365)]
    files = {f"DATALOG/{day:%Y%m%d}/{day:%Y%m%d}_223100_{ending}": data
             for day in days for ending, data in night.items()}
    write_card(tmp_path / "card.zip", files)
    started = time.monotonic()
    inventory = inventory_archive(tmp_path / "card.zip", tmp_path / "unpacked")
    assert time.monotonic() - started < 60
    assert inventory.archive.files == 365 * 5
    assert inventory.card is not None
    assert (inventory.card.night_folders, inventory.card.span) == (365, "up to a year")
    assert kind(inventory, "BRP").read == 365
