"""Made-up SD cards of a ResMed machine, for the tests of the inventory (later of the importer). No real data.

``edf_bytes`` writes one EDF or EDF+ file; ``build_card_archive`` a ZIP shaped like a card: the folders, file
names, labels and units are what guides and other people's programs say of an AirSense, not a copy of a real
card. A ``Persona``'s made-up values stand wherever a card could carry one: the patient and recording fields,
the serial number, folder and file names, dates, the text of an event, every sample. ``ODD_FILES`` has one
file for each way an EDF file can be wrong.
"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from trailden_engine.readers.edf import NOTES_LABEL
from trailden_engine.testing.archives import PERSONA, Persona

FIRST_NIGHT = datetime(2031, 7, 15)


@dataclass(frozen=True)
class Signal:
    label: str
    unit: str = ""
    samples: int = 1  # in one record
    value: int = 0  # the stored value of the first sample
    changes: bool = True  # False: every sample is ``value``
    physical: tuple[str, str] = ("-100", "100")
    digital: tuple[str, str] = ("-32768", "32767")


@dataclass(frozen=True)
class Note:
    onset: float
    text: str
    duration: float | None = None


def edf_bytes(signals: Sequence[Signal], records: int, *, start: datetime, record_seconds: str = "60",
              variant: str = "EDF+C", persona: Persona = PERSONA, notes: Sequence[Sequence[Note]] = (),
              fields: Mapping[str, str] | None = None) -> bytes:
    """One file. ``persona``'s values go into the two header fields that name the person and the machine.
    ``notes``: for each record, what its ``EDF Annotations`` signal holds. ``fields`` puts any text in a
    header field instead of the true one: ``version``, ``date``, ``time``, ``header_bytes``, ``records``,
    ``signals``, or ``samples`` (of the first signal)."""
    said = {
        "version": "0", "date": start.strftime("%d.%m.%y"), "time": start.strftime("%H.%M.%S"),
        "header_bytes": str(256 * (1 + len(signals))), "records": str(records), "signals": str(len(signals)),
        **(fields or {}),
    }
    patient = f"X M {persona.date} {persona.full_name.replace(' ', '_')}"
    recording = f"Startdate 15-JUL-2031 {persona.city} SRN={persona.serial} MID=36"
    header = b"".join((
        _field(said["version"], 8), _field(patient, 80), _field(recording, 80), _field(said["date"], 8),
        _field(said["time"], 8), _field(said["header_bytes"], 8), _field(variant, 44),
        _field(said["records"], 8), _field(record_seconds, 8), _field(said["signals"], 4)))
    samples = [str(signal.samples) for signal in signals]
    if "samples" in said:
        samples[0] = said["samples"]
    columns: tuple[tuple[int, list[str]], ...] = (
        (16, [signal.label for signal in signals]), (80, [""] * len(signals)), (8, [s.unit for s in signals]),
        (8, [s.physical[0] for s in signals]), (8, [s.physical[1] for s in signals]),
        (8, [s.digital[0] for s in signals]), (8, [s.digital[1] for s in signals]),
        (80, [""] * len(signals)), (8, samples), (32, [""] * len(signals)))
    header += b"".join(_field(text, width) for width, texts in columns for text in texts)
    body = bytearray()
    for record in range(records):
        for signal in signals:
            if signal.label == NOTES_LABEL:
                own = notes[record] if record < len(notes) else ()
                body += note_bytes(record * float(record_seconds), own, 2 * signal.samples)
            else:
                step = np.arange(signal.samples, dtype=np.int64) % 7 if signal.changes else np.int64(0)
                body += np.full(signal.samples, signal.value + step).astype("<i2").tobytes()
    return header + bytes(body)


def note_bytes(record_start: float, notes: Sequence[Note], size: int) -> bytes:
    raw = f"+{record_start:g}\x14\x14\0".encode()
    for note in notes:
        length = "" if note.duration is None else f"\x15{note.duration:g}"
        raw += f"+{note.onset:g}{length}\x14{note.text}\x14\0".encode()
    if len(raw) > size:
        raise ValueError("the notes don't fit in their signal")
    return raw.ljust(size, b"\0")


def _field(text: str, width: int) -> bytes:
    raw = text.encode("latin-1")
    if len(raw) > width:
        raise ValueError("too long for its field")
    return raw.ljust(width)


# ------------------------------------------------------------------ the files of a card

_CRC = Signal("Crc16", digital=("-32768", "32767"), physical=("-32768", "32767"))


def flow_file(start: datetime, minutes: int, persona: Persona = PERSONA) -> bytes:
    rate = 25 * 60
    return edf_bytes([Signal("Flow.40ms", "L/s", rate, persona.heart_rate, physical=("-2", "3")),
                      Signal("Press.40ms", "cmH2O", rate, persona.heart_rate, physical=("0", "40")), _CRC],
                     minutes, start=start, persona=persona)


def pressure_file(start: datetime, minutes: int, persona: Persona = PERSONA) -> bytes:
    labels = (("MaskPress.2s", "cmH2O"), ("Press.2s", "cmH2O"), ("EprPress.2s", "cmH2O"), ("Leak.2s", "L/s"),
              ("RespRate.2s", "bpm"), ("TidVol.2s", "L"), ("MinVent.2s", "L/min"), ("Snore.2s", ""),
              ("FlowLim.2s", ""))
    return edf_bytes([*(Signal(label, unit, 30, persona.heart_rate) for label, unit in labels), _CRC],
                     minutes, start=start, persona=persona)


def oximeter_file(start: datetime, minutes: int, attached: bool, persona: Persona = PERSONA) -> bytes:
    value = persona.heart_rate if attached else -1
    signals = [Signal("Pulse.1s", "bpm", 60, value, attached), Signal("SpO2.1s", "%", 60, value, attached)]
    return edf_bytes([*signals, _CRC], minutes, start=start, persona=persona)


def events_file(start: datetime, notes: Sequence[Note], persona: Persona = PERSONA) -> bytes:
    return edf_bytes([Signal(NOTES_LABEL, samples=256), _CRC], 1, start=start, record_seconds="0",
                     variant="EDF+D", notes=[notes], persona=persona)


def summary_file(start: datetime, days: int, persona: Persona = PERSONA) -> bytes:
    many = (("Date", "", 1), ("MaskOn", "min", 10), ("MaskOff", "min", 10), ("Duration", "min", 1),
            ("Mode", "", 1), ("S.AS.MinPress", "cmH2O", 1), ("S.AS.MaxPress", "cmH2O", 1),
            ("AHI", "events/h", 1), ("MaskPress.95", "cmH2O", 1), ("Leak.95", "L/s", 1), ("SpO2.50", "%", 1),
            ("Crc16", "", 1))
    signals = [Signal(label, unit, samples, persona.heart_rate) for label, unit, samples in many]
    return edf_bytes(signals, days, start=start, record_seconds="86400", variant="", persona=persona)


@dataclass(frozen=True)
class Card:
    """What was put on a made-up card."""

    files: dict[str, bytes]
    nights: int


def build_card(persona: Persona = PERSONA, *, nights: int = 5, minutes: int = 2, oximeter_nights: int = 1,
               top: str = "") -> Card:
    """``nights`` nights in a row, each with all five kinds of file; every third night has a second part
    after midnight, and the first ``oximeter_nights`` an oximeter that is attached. ``top``: what stands
    before every name (a folder above it all)."""
    files: dict[str, bytes] = {
        "STR.edf": summary_file(FIRST_NIGHT.replace(hour=12), nights + 2, persona),
        "Identification.json": json.dumps({"FlowGenerator": {"IdentificationProfiles": {
            "Product": {"SerialNumber": str(persona.serial), "ProductName": persona.gear[0]}}}}).encode(),
        "JOURNAL.dat": bytes(range(200, 256)) + f"{persona.full_name} {persona.serial}".encode(),
        "SETTINGS/CurrentSettings.json": json.dumps(
            {"owner": persona.email, "mask": persona.gear[1]}).encode(),
    }
    for number in range(nights):
        evening = FIRST_NIGHT + timedelta(days=number, hours=22, minutes=31, seconds=number)
        starts = [evening, evening + timedelta(hours=4)] if number % 3 == 0 else [evening]
        folder = f"DATALOG/{evening:%Y%m%d}"
        for start in starts:
            stem = f"{folder}/{start:%Y%m%d_%H%M%S}"
            files[f"{stem}_BRP.edf"] = flow_file(start, minutes, persona)
            files[f"{stem}_PLD.edf"] = pressure_file(start, minutes, persona)
            files[f"{stem}_SA2.edf"] = oximeter_file(start, minutes, number < oximeter_nights, persona)
        notes = [Note(0, "Recording starts"), Note(61.5, "Obstructive apnea", 14.2), Note(90, "Hypopnea", 11),
                 Note(99, f"{persona.full_name} woke up at {persona.heart_rate}")]
        stem = f"{folder}/{evening:%Y%m%d_%H%M%S}"
        files[f"{stem}_EVE.edf"] = events_file(evening, notes, persona)
        files[f"{stem}_CSL.edf"] = events_file(evening, [Note(0, "Recording starts")], persona)
    for name in list(files):
        if name != "JOURNAL.dat":
            files[name.rpartition(".")[0] + ".crc"] = crc16(files[name]).to_bytes(2, "little")
    return Card({top + name: data for name, data in files.items()}, nights)


def build_card_archive(path: Path, persona: Persona = PERSONA, **options: int | str) -> Card:
    card = build_card(persona, **options)  # type: ignore[arg-type]
    write_card(path, card.files)
    return card


def write_card(path: Path, files: Mapping[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)


def crc16(data: bytes) -> int:
    """A stand-in for the machine's checksum (which one it uses is not known yet)."""
    value = 0xFFFF
    for byte in data[:4096]:
        value ^= byte << 8
        for _ in range(8):
            value = ((value << 1) ^ 0x1021 if value & 0x8000 else value << 1) & 0xFFFF
    return value


# ------------------------------------------------------------------ files that are wrong

_START = FIRST_NIGHT.replace(hour=22, minute=31)


def _odd(persona: Persona, **options: object) -> bytes:
    signal = Signal("Flow.40ms", "L/s", 100, persona.heart_rate)
    return edf_bytes([signal, _CRC], 3, start=_START, persona=persona, **options)  # type: ignore[arg-type]


# Name -> the file, and the code it must be counted under (None: it is read).
ODD_FILES: dict[str, tuple[Callable[[Persona], bytes], str | None]] = {
    "empty": (lambda _: b"", "empty_file"),
    "text": (lambda p: f"{p.full_name} {p.serial} {p.date}".encode() * 20, "edf_not_edf"),
    "not_the_version": (lambda p: _odd(p, fields={"version": p.first_name}), "edf_not_edf"),
    "a_few_bytes": (lambda p: _odd(p)[:100], "edf_header_cut_off"),
    "header_cut_off": (lambda p: _odd(p)[:500], "edf_header_cut_off"),
    "header_size_is_a_name": (lambda p: _odd(p, fields={"header_bytes": p.last_name}), "edf_header_invalid"),
    "header_size_lies": (lambda p: _odd(p, fields={"header_bytes": "99999999"}), "edf_header_invalid"),
    "records_is_a_name": (lambda p: _odd(p, fields={"records": p.first_name}), "edf_header_invalid"),
    "records_below_minus_one": (lambda p: _odd(p, fields={"records": "-7"}), "edf_header_invalid"),
    "no_signals": (lambda p: _odd(p, fields={"signals": "0", "header_bytes": "256"}), "edf_header_invalid"),
    "signals_is_text": (lambda p: _odd(p, fields={"signals": "Zorb"}), "edf_header_invalid"),
    "too_many_signals": (lambda p: _odd(p, fields={"signals": "9999"}), "edf_too_many_signals"),
    "samples_is_a_name": (lambda p: _odd(p, fields={"samples": p.first_name}), "edf_header_invalid"),
    "samples_negative": (lambda p: _odd(p, fields={"samples": "-219"}), "edf_header_invalid"),
    "length_is_a_date": (lambda p: _odd(p, record_seconds=p.date[2:])[:2000], "edf_header_invalid"),
    # These are read: only the data is not what the header says.
    "data_cut_off": (lambda p: _odd(p)[:-77], None),
    "no_data": (lambda p: _odd(p)[:768], None),
    "records_not_said": (lambda p: _odd(p, fields={"records": "-1"}), None),
    "records_lie": (lambda p: _odd(p, fields={"records": "99999999"}), None),
    "samples_lie": (lambda p: _odd(p, fields={"samples": "99999999"}), None),
    "date_is_text": (lambda p: _odd(p, fields={"date": p.first_name, "time": "99.99.99"}), None),
    "a_night_long_record": (lambda p: _odd(p, record_seconds="27219"), None),
}
