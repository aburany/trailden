"""The leak test of the ResMed card's inventory.

A made-up person's values stand in every place a card could carry one: the patient and recording fields, the
serial number, each header field of each kind of file in turn, labels, units, event texts, folder and file
names, dates, and every sample. None may appear in the text report, in the JSON report, or in what the
command prints, on success or on any failure.
"""

from __future__ import annotations

import json
import random
import re
import string
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from test_inventory_privacy import assert_clean, run
from test_vocabulary import NAMES

from trailden_engine.inventory import build_inventory, cardscan
from trailden_engine.inventory.edfwords import (
    EVENT_TEXTS,
    LABEL_NUMBERS,
    LABEL_STRONG,
    LABEL_WEAK,
    UNITS,
    WHOLE_LABELS,
    known_event,
    shown_label,
    shown_unit,
)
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
)

START = datetime(2031, 7, 15, 22, 31, 7)
NIGHT = "DATALOG/20310715/20310715_223107"
# What may stand in a field of 8 characters or more; cut to the field's width.
PLANTED = ("Zorbald", "Quixley", "20310715", "15.07.31", "219", "219.5", "27219", "98765012", "Zyphox 219")


def reports(root: Path, files: dict[str, bytes]) -> str:
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    inventory = build_inventory(root)
    return inventory.to_text() + "\n" + inventory.to_json()


def assert_no_mark(text: str) -> None:
    assert_clean(text, "a report")
    for marker in ("15.07.31", "15-JUL", "27219", "98765012", "223107", "22.31"):
        assert marker not in text


def test_the_markers_really_are_on_the_card() -> None:
    """Without this, a clean report would prove nothing."""
    card = build_card()
    everything = b"\0".join([*card.files.values(), *(name.encode() for name in card.files)])
    for marker in (PERSONA.first_name, PERSONA.last_name, PERSONA.city, PERSONA.email, PERSONA.gear[0],
                   PERSONA.date, PERSONA.date_compact, str(PERSONA.serial), "15.07.31", "15-JUL",
                   f"woke up at {PERSONA.heart_rate}"):
        assert marker.encode() in everything, marker
    flow = next(data for name, data in card.files.items() if name.endswith("_BRP.edf"))
    assert flow[256 * 4:256 * 4 + 2] == PERSONA.heart_rate.to_bytes(2, "little")


def test_nothing_of_a_whole_card_reaches_the_reports(tmp_path: Path) -> None:
    assert_no_mark(reports(tmp_path / "t", build_card(top=f"{PERSONA.full_name}/").files))


def test_names_of_folders_files_and_kinds_do_not_show(tmp_path: Path) -> None:
    flow = flow_file(START, 1)
    names = ("DATALOG/Zorbald/Quixley.edf", "DATALOG/20310715/Zorbald.edf", f"{NIGHT}_ZORB.edf",
             f"{NIGHT}_BRP_Zyphox.edf", "Zorbald.edf", "Identification.Zorbald",
             "JOURNAL.20310715", "Pfeffernussville/x.edf", "SETTINGS/Quixley.tgt", "DATALOG/Zorbald.crc")
    text = reports(tmp_path / "t", {name: flow for name in names})
    assert_no_mark(text)
    assert "ZORB" not in text


def _fields(data: bytes) -> Iterator[tuple[str, int, int]]:
    """Every field of a file's header: what it is, where, and how wide."""
    position = 0
    for name, width in (("version", 8), ("patient", 80), ("recording", 80), ("date", 8), ("time", 8),
                        ("header_bytes", 8), ("reserved", 44), ("records", 8), ("seconds", 8),
                        ("signals", 4)):
        yield name, position, width
        position += width
    count = int(data[252:256])
    for name, width in (("label", 16), ("transducer", 80), ("unit", 8), ("physical_min", 8),
                        ("physical_max", 8), ("digital_min", 8), ("digital_max", 8), ("prefilter", 80),
                        ("samples", 8), ("spare", 32)):
        for number in range(count):
            yield f"{name}_{number}", position, width
            position += width


@pytest.mark.parametrize("planted", PLANTED)
def test_a_value_in_any_header_field_does_not_show(tmp_path: Path, planted: str) -> None:
    good = {"BRP": flow_file(START, 1), "EVE": events_file(START, [Note(1, "Hypopnea", 10)])}
    for kind, data in good.items():
        # One tree per field: a layout that is alone in its report can't hide behind the others.
        for name, position, width in _fields(data):
            raw = planted.encode()[:width].ljust(width)
            text = reports(tmp_path / f"{kind}_{name}", {
                f"{NIGHT}_{kind}.edf": data[:position] + raw + data[position + width:]})
            assert_no_mark(text)
            assert planted[:width].strip() not in text, name


@pytest.mark.parametrize("text", [
    "Zorbald", "Obstructive apnea Zorbald", "Hypopnea 219", "219", "2031-07-15", "Zorbald\x14Quixley",
    "apnea" * 90])
def test_the_text_of_an_event_shows_only_when_it_is_on_the_list(tmp_path: Path, text: str) -> None:
    found = reports(tmp_path / "t", {f"{NIGHT}_EVE.edf": events_file(START, [Note(219, text, 219)])})
    assert_no_mark(found)
    assert '"event_texts": []' in found


def test_every_kind_of_wrong_file_shows_a_code_and_nothing_else(tmp_path: Path) -> None:
    for name, (build, code) in ODD_FILES.items():
        text = reports(tmp_path / name, {f"{NIGHT}_BRP.edf": build(PERSONA)})
        assert_no_mark(text)
        assert "Zorb" not in text
        assert code is None or code in text


@pytest.mark.parametrize("error", [
    OSError(5, "Input/output error", "/srv/Zorbald Quixley/20310715.edf"), MemoryError("Zorbald 219"),
    RuntimeError("Zorbald Quixley 987650123"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "Zorbald"),
])
def test_a_failure_of_our_own_shows_a_code_and_a_class_name(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr(cardscan, "read_edf", broken)
    text = reports(tmp_path / "t", build_card(nights=1).files)
    assert_no_mark(text)
    assert "Files that could not be looked into" in text


def test_the_command_prints_and_saves_no_mark(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "Zorbald_Quixley"
    folder.mkdir()
    build_card_archive(folder / "card_987650123.zip", top="Zorbald/")
    archive, into = str(folder / "card_987650123.zip"), str(folder / "Zyphox")
    code, out, err = run(["inventory", archive, "--into", into], capsys)
    assert (code, err) == (0, "")
    assert "ResMed card" in out
    assert_no_mark(out)
    for ending in ("txt", "json"):
        assert_no_mark((folder / f"Zyphox.inventory.{ending}").read_text())


# ------------------------------------------------------------------ the lists


def test_the_lists_hold_no_name() -> None:
    assert sorted(NAMES & LABEL_STRONG) == []
    assert sorted(NAMES & LABEL_WEAK) == ["max"]  # shown only beside a strong word ("MaxPress")
    assert LABEL_STRONG.isdisjoint(LABEL_WEAK)
    pairs = {first + second for first in LABEL_STRONG for second in LABEL_STRONG | LABEL_WEAK}
    pairs |= {second + first for first in LABEL_STRONG for second in LABEL_WEAK}
    assert sorted(NAMES & pairs) == []


@pytest.mark.parametrize(("label", "shown"), [
    ("MaskPress.95", "MaskPress.95"), ("S.AS.MinPress", "S.AS.MinPress"), ("SpO2.50", "SpO2.50"),
    ("EDF Annotations", "EDF Annotations"), ("Flow.40ms", "Flow.40ms"), ("AHI", "AHI"), ("Date", "Date"),
    ("Zorbald", "<label 4-8 chars>"), ("Max", "<label 1-3 chars>"), ("Max.95", "<label 4-8 chars>"),
    ("Ai", "<label 1-3 chars>"), ("20310715", "<label 4-8 chars>"), ("Press.219", "Press.<n>"),
    ("Press219", "Press<n>"), ("Zorbald Press", "<word> Press"), ("ZorbaldQuixPress", "<word>Press"),
    ("Press.95219", "Press.<n>"), ("Leak\u00e9@x", "Leak??<word>"), ("", "<empty>"),
])
def test_a_label_is_shown_piece_by_piece(label: str, shown: str) -> None:
    assert shown_label(label) == shown


def test_whatever_a_label_is_made_of_only_listed_words_come_out() -> None:
    """A second, plain reading of the result, on random texts that are partly made of list words."""
    random_source = random.Random(9)  # noqa: S311 - not a secret
    words = [*LABEL_STRONG, *LABEL_WEAK, "Zorbald", "219", "95", "2s", "SpO2", ".", " ", "_", "\u00e9", "@"]
    allowed = LABEL_STRONG | LABEL_WEAK
    for _ in range(20_000):
        if random_source.random() < 0.5:
            label = "".join(random_source.choice(words) for _ in range(3))
            label = "".join(random_source.choice((c.upper(), c)) for c in label)[:16]
        else:
            length = random_source.randint(1, 16)
            label = "".join(random_source.choice(string.printable) for _ in range(length))
        shown = shown_label(label)
        if shown in WHOLE_LABELS or re.fullmatch(r"<(empty|label [0-9+-]+ chars)>", shown):
            continue
        assert shown.isascii()
        rest = re.sub(r"<word>|<n>|spo2|crc16", " ", shown, flags=re.IGNORECASE)
        for number in re.findall(r"[0-9]+(?:ms|s)?", rest, flags=re.IGNORECASE):
            assert number.lower() in LABEL_NUMBERS, (label, shown)
        rest = re.sub(r"[0-9]+(?:ms|s)?", " ", rest, flags=re.IGNORECASE)
        for piece in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", rest):
            assert piece.lower() in allowed, (label, shown)


def test_units_and_event_texts_are_shown_only_from_the_lists() -> None:
    assert shown_unit("cmh2o") == "cmH2O"
    assert shown_unit("") == "no unit"
    assert shown_unit("Zorbald") == "<unit 4-8 chars>"
    assert shown_unit("219") == "<unit 1-3 chars>"
    assert all(shown_unit(unit).lower() == unit.lower() and len(unit) <= 8 for unit in UNITS)
    assert known_event("obstructive APNEA") == "Obstructive apnea"
    assert known_event("Obstructive apnea at 219") is None
    assert not any(character.isdigit() for text in EVENT_TEXTS for character in text.replace("SpO2", ""))


def test_a_number_in_a_header_shows_only_when_it_is_a_usual_one(tmp_path: Path) -> None:
    for seconds in ("27219", "437", "61", "0.219"):
        for samples in (1, 219, 1500):
            data = edf_bytes([Signal("Flow.40ms", "L/s", samples)], 1, start=START, record_seconds=seconds)
            text = reports(tmp_path / f"{seconds}_{samples}", {f"{NIGHT}_BRP.edf": data})
            row = json.loads(text[text.index("\n{\n"):])["edf"][0]["layouts"][0]
            assert row["record_length"] == "an unusual length"
            assert row["signals"][0]["rate"] in ("1 a record", "many a record", "an unusual rate")
