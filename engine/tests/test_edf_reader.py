"""The EDF reader: good files, files that are cut off or lie, and its caps."""

from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from trailden_engine.readers import edf as edf_reader
from trailden_engine.readers.edf import (
    NOTES_LABEL,
    DataLength,
    EdfError,
    EdfErrorCode,
    EdfVariant,
    read_edf,
)
from trailden_engine.testing.archives import PERSONA
from trailden_engine.testing.cards import ODD_FILES, Note, Signal, edf_bytes, events_file, flow_file

START = datetime(2031, 7, 15, 22, 31, 7)


def write(folder: Path, data: bytes) -> Path:
    path = folder / "night.edf"
    path.write_bytes(data)
    return path


def test_a_good_file_is_read_as_it_was_written(tmp_path: Path) -> None:
    edf = read_edf(write(tmp_path, edf_bytes(
        [Signal("Flow.40ms", "L/s", 5, 10, physical=("-2", "3.5")), Signal("Pulse.1s", "bpm", 2, 40, False)],
        3, start=START, record_seconds="0.2")))
    header = edf.header
    assert header.variant is EdfVariant.EDF_PLUS_C
    assert header.start == START
    assert (header.records, edf.records, edf.left_over_bytes) == (3, 3, 0)
    assert edf.length is DataLength.AS_DECLARED
    assert header.record_seconds == 0.2
    assert header.has_edf_plus_recording
    flow, pulse = header.signals
    assert (flow.label, flow.unit, flow.samples_per_record) == ("Flow.40ms", "L/s", 5)
    assert (flow.physical_min, flow.physical_max) == (-2, 3.5)
    assert (flow.digital_min, flow.digital_max) == (-32768, 32767)
    assert flow.can_be_scaled
    assert np.concatenate(list(edf.samples(0))).tolist() == [[10, 11, 12, 13, 14]] * 3
    assert np.concatenate(list(edf.samples(1))).tolist() == [[40, 40]] * 3
    assert pulse.label == "Pulse.1s"


def test_samples_are_read_in_blocks_and_all_of_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(edf_reader, "_BLOCK_BYTES", 50)
    edf = read_edf(write(tmp_path, edf_bytes([Signal("a", samples=4), Signal("b", samples=3, value=9)], 11,
                                             start=START)))
    blocks = list(edf.samples(1))
    assert [len(block) for block in blocks] == [3, 3, 3, 2]
    assert np.concatenate(blocks).tolist() == [[9, 10, 11]] * 11


def test_notes_are_read_with_their_time_length_and_text(tmp_path: Path) -> None:
    edf = read_edf(write(tmp_path, events_file(START, [
        Note(0, "Recording starts"), Note(61.5, "Obstructive apnea", 14.2), Note(90, "\u00e9t\u00e9")])))
    notes = edf.notes()
    assert [(note.onset_s, note.duration_s, note.text) for note in notes.notes] == [
        (0, None, "Recording starts"), (61.5, 14.2, "Obstructive apnea"), (90, None, "\u00e9t\u00e9")]
    assert (notes.malformed, notes.cut) == (0, False)


def test_notes_that_break_the_format_are_counted_and_the_rest_is_read(tmp_path: Path) -> None:
    data = events_file(START, [Note(1, "Hypopnea", 10), Note(2, "XXXX"), Note(3, "Apnea")])
    data = data.replace(b"+2\x14XXXX\x14", b"Zorbald\x14")
    data = data[:-2].rstrip(b"\0") + b"\0+4\x14no end"
    data = data.ljust(256 * 3 + 514, b"\0")
    notes = read_edf(write(tmp_path, data)).notes()
    assert [note.text for note in notes.notes] == ["Hypopnea", "Apnea"]
    assert notes.malformed == 2


@pytest.mark.parametrize("name", [name for name, (_, code) in ODD_FILES.items() if code])
def test_a_file_that_cannot_be_read_has_a_fixed_code(tmp_path: Path, name: str) -> None:
    build, code = ODD_FILES[name]
    with pytest.raises(EdfError) as caught:
        read_edf(write(tmp_path, build(PERSONA)))
    assert caught.value.code.value == code
    assert str(caught.value) == code


@pytest.mark.parametrize(("name", "records", "left_over", "length"), [
    ("data_cut_off", 2, 125, DataLength.SHORTER),
    ("no_data", 0, 0, DataLength.SHORTER),
    ("records_not_said", 3, 0, DataLength.NOT_DECLARED),
    ("records_lie", 3, 0, DataLength.SHORTER),
    ("samples_lie", 0, 606, DataLength.SHORTER),
    ("date_is_text", 3, 0, DataLength.AS_DECLARED),
])
def test_the_whole_records_are_counted_from_the_file_not_from_the_header(
        tmp_path: Path, name: str, records: int, left_over: int, length: DataLength) -> None:
    edf = read_edf(write(tmp_path, ODD_FILES[name][0](PERSONA)))
    assert (edf.records, edf.left_over_bytes, edf.length) == (records, left_over, length)
    assert sum(len(block) for block in edf.samples(0)) == records
    if name == "date_is_text":
        assert edf.header.start is None


def test_a_missing_file_and_one_that_shrinks_have_a_code_too(tmp_path: Path) -> None:
    with pytest.raises(EdfError) as missing:
        read_edf(tmp_path / "Zorbald.edf")
    assert missing.value.code is EdfErrorCode.FILE_UNREADABLE
    path = write(tmp_path, flow_file(START, 5))
    edf = read_edf(path)
    os.truncate(path, 2000)
    with pytest.raises(EdfError) as shrunk:
        list(edf.samples(0))
    assert shrunk.value.code is EdfErrorCode.DATA_CUT_OFF


def test_a_huge_file_is_refused_by_its_size(tmp_path: Path) -> None:
    path = write(tmp_path, flow_file(START, 1))
    os.truncate(path, edf_reader.MAX_FILE_BYTES + 1)  # sparse: takes no space
    with pytest.raises(EdfError) as caught:
        read_edf(path)
    assert caught.value.code is EdfErrorCode.TOO_LARGE


def test_the_caps_on_notes_hold(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    signal = Signal(NOTES_LABEL, samples=50)
    data = edf_bytes([signal], 40, start=START, notes=[[Note(n, "Apnea")] for n in range(40)])
    path = write(tmp_path, data)
    assert len(read_edf(path).notes().notes) == 40
    monkeypatch.setattr(edf_reader, "MAX_NOTE_BYTES", 1000)
    by_bytes = read_edf(path).notes()
    assert (len(by_bytes.notes), by_bytes.cut) == (10, True)
    monkeypatch.setattr(edf_reader, "MAX_NOTE_BYTES", 10**6)
    monkeypatch.setattr(edf_reader, "MAX_NOTES", 7)
    by_count = read_edf(path).notes()
    assert (len(by_count.notes), by_count.cut) == (7, True)


def test_many_signals_of_notes_are_read_in_one_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """512 signals called "EDF Annotations" must not mean 512 readings of the file."""
    signals = [Signal("Flow", samples=20_000), *([Signal(NOTES_LABEL, samples=10)] * 200)]
    edf = read_edf(write(tmp_path, edf_bytes(signals, 30, start=START)))
    passes: list[int] = []
    real = edf_reader.EdfFile._blocks
    monkeypatch.setattr(edf_reader.EdfFile, "_blocks", lambda self: (passes.append(1), real(self))[1])
    started = time.monotonic()
    assert edf.notes().malformed == 0
    assert len(passes) == 1
    assert time.monotonic() - started < 5


def test_no_object_shows_its_content(tmp_path: Path) -> None:
    edf = read_edf(write(tmp_path, events_file(START, [Note(1, PERSONA.full_name)])))
    for item in (edf, edf.header, edf.header.signals[0], edf.notes(), edf.notes().notes[0]):
        shown = repr(item) + str(item)
        for marker in (*PERSONA.text_markers(), "2031", "Annotations", "night"):
            assert marker not in shown
