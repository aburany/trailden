"""Made-up SD cards of a ResMed machine, for the tests of the inventory and of the importer. No real data.

``edf_bytes`` writes one EDF or EDF+ file. ``card_files`` writes a card from a list of nights (``MadeNight``:
when the mask was on by the machine's clock, for how long, and the events), so a test knows what a reader must
find. The folders, file names, signals, units and rates are those the inventory of a real AirSense 11's card
showed (30 Dec 2026); the ranges the numbers are scaled with are made up, and so is every value.
``build_card`` is a small card of some nights in a row, ``plan_nights`` a long time of ordinary ones.

A ``Persona``'s made-up values stand wherever a card could carry one: the patient and recording fields, the
serial number, the settings, dates, the text of an event, every sample. ``ODD_FILES`` has one file for each
way an EDF file can be wrong.
"""

from __future__ import annotations

import json
import random
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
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
    stored: tuple[tuple[int, ...], ...] | None = None  # the samples of each record, instead of ``value``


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
            elif signal.stored is not None:
                body += np.array(signal.stored[record], dtype="<i2").tobytes()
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


# What the reserved field of the recordings and the summary says is not known, only that it is not EDF+'s.
_PLAIN = "made up"


def flow_file(start: datetime, minutes: int, persona: Persona = PERSONA) -> bytes:
    rate = 25 * 60
    return edf_bytes([Signal("Flow.40ms", "L/s", rate, persona.heart_rate, physical=("-2", "3")),
                      Signal("Press.40ms", "cmH2O", rate, persona.heart_rate, physical=("0", "40")), _CRC],
                     minutes, start=start, variant=_PLAIN, persona=persona)


def pressure_file(start: datetime, minutes: int, persona: Persona = PERSONA) -> bytes:
    labels = (("MaskPress.2s", "cmH2O"), ("Press.2s", "cmH2O"), ("EprPress.2s", "cmH2O"), ("Leak.2s", "L/s"),
              ("RespRate.2s", "bpm"), ("TidVol.2s", "L"), ("MinVent.2s", "L/min"), ("Snore.2s", ""),
              ("FlowLim.2s", ""))
    return edf_bytes([*(Signal(label, unit, 30, persona.heart_rate) for label, unit in labels), _CRC],
                     minutes, start=start, variant=_PLAIN, persona=persona)


def oximeter_file(start: datetime, minutes: int, attached: bool, persona: Persona = PERSONA) -> bytes:
    value = persona.heart_rate if attached else -1
    signals = [Signal("Pulse.1s", "bpm", 60, value, attached), Signal("SpO2.1s", "%", 60, value, attached)]
    return edf_bytes([*signals, _CRC], minutes, start=start, variant=_PLAIN, persona=persona)


def events_file(start: datetime, notes: Sequence[Note], persona: Persona = PERSONA) -> bytes:
    """One record for each note, as on the card."""
    longest = max((len(note_bytes(0, [note], 100_000).rstrip(b"\0")) for note in notes), default=0)
    samples = max(32, longest // 2 + 1)
    return edf_bytes([Signal(NOTES_LABEL, samples=samples), _CRC], max(1, len(notes)), start=start,
                     record_seconds="0", variant="EDF+D", notes=[[note] for note in notes], persona=persona)


RECORDING_STARTS = Note(0, "Recording starts", 0)


# ------------------------------------------------------------------ the machine's daily summary

FILLER = -1  # an unused place of MaskOn and MaskOff, and a number that is not there
MASK_TIMES = 20  # places a day
# The range a stored number is scaled to: whole numbers, tenths, fiftieths.
_WHOLE = ("-32768", "32767")
_TENTHS = ("-3276.8", "3276.7")
_FIFTIETHS = ("-655.36", "655.34")
# The 78 signals of STR.edf, in the card's order: the label, and the unit when there is one.
_SUMMARY_SIGNALS = """
Date MaskOn:minutes MaskOff:minutes MaskEvents Duration:minutes Mode S.C.StartPress:cmH2O S.C.Press:cmH2O
S.A.StartPress:cmH2O S.A.MaxPress:cmH2O S.A.MinPress:cmH2O S.AFH.StartPress:cmH2O S.AFH.MaxPress:cmH2O
S.AFH.MinPress:cmH2O S.AS.Comfort S.RampEnable S.RampTime:minutes S.EPR.ClinEnable S.EPR.EPREnable
S.EPR.Level:cmH2O S.EPR.EPRType S.SmartStart S.PtAccess S.ABFilter S.Mask S.Tube S.ClimateControl
S.HumEnable S.HumLevel S.TempEnable S.Temp:Celsius HeatedTube Humidifier BlowPress.95:cmH2O
BlowPress.5:cmH2O Flow.95:L/s Flow.5:L/s BlowFlow.50:L/s AmbHumidity.50:mg/L HumTemp.50:Celsius
HTubeTemp.50:Celsius HTubePow.50:% HumPow.50:% SpO2.50:% SpO2.95:% SpO2.Max:% SpO2Thresh:minutes
MaskPress.50:cmH2O MaskPress.95:cmH2O MaskPress.Max:cmH2O TgtIPAP.50:cmH2O TgtIPAP.95:cmH2O
TgtIPAP.Max:cmH2O TgtEPAP.50:cmH2O TgtEPAP.95:cmH2O TgtEPAP.Max:cmH2O Leak.50:L/s Leak.95:L/s Leak.70:L/s
Leak.Max:L/s MinVent.50:L/min MinVent.95:L/min MinVent.Max:L/min RespRate.50:bpm RespRate.95:bpm
RespRate.Max:bpm TidVol.50:L TidVol.95:L TidVol.Max:L AHI HI AI OAI CAI UAI RIN CSR Crc16
""".split()  # noqa: SIM905 - a readable block, not code


@dataclass(frozen=True)
class MadeEvent:
    text: str
    at_s: float  # its end, as the machine writes it: after the recording's start, as time really passes
    length_s: float


@dataclass(frozen=True)
class MadeUse:
    """One recording. ``start``: what the machine's clock showed."""

    start: datetime
    minutes: int  # whole records; 0: the mask was on for less than one
    events: tuple[MadeEvent, ...] = ()
    events_file_after_s: int = 4  # EVE and CSL never start in the same second as the recording
    pressure_after_s: int = 0  # PLD and SA2 mostly do


@dataclass(frozen=True)
class MadeNight:
    """One folder of ``DATALOG``; without uses it is empty. ``leak``: median and 95 %, in litres a second."""

    evening: date
    uses: tuple[MadeUse, ...] = ()
    leak: tuple[float, float] = (0.02, 0.24)
    summary: Mapping[str, float] | None = None  # another number in STR.edf than the true one, by its label

    def numbers(self) -> dict[str, float]:
        """The machine's own numbers of the day, as it rounds them."""
        minutes = sum(use.minutes for use in self.uses)
        texts = [event.text for use in self.uses for event in use.events]
        hours = minutes / 60 or 1
        found = {label: round(sum(texts.count(text) for text in counted) / hours, 1)
                 for label, counted in _INDEX_TEXTS.items()}
        return {**found, "Duration": minutes, "Leak.50": self.leak[0], "Leak.95": self.leak[1],
                **(self.summary or {})}


_INDEX_TEXTS = {
    "AHI": ("Apnea", "Obstructive apnea", "Central apnea", "Hypopnea"), "HI": ("Hypopnea",),
    "AI": ("Apnea", "Obstructive apnea", "Central apnea"), "OAI": ("Obstructive apnea",),
    "CAI": ("Central apnea",), "UAI": ("Apnea",), "RIN": ("Arousal",),
}


def summary_file(first: date, nights: Sequence[MadeNight], days: int, persona: Persona = PERSONA) -> bytes:
    """``STR.edf``: ``days`` days from ``first`` on, those without a night too. Every signal that is not a
    number of the night (the settings, the pressures) holds the persona's marker."""
    by_day = {night.evening: night for night in nights}
    all_days = [first + timedelta(days=n) for n in range(days)]
    numbers = [by_day[day].numbers() if day in by_day else MadeNight(day).numbers() for day in all_days]
    signals: list[Signal] = []
    for word in _SUMMARY_SIGNALS:
        label, _, unit = word.partition(":")
        if label == "Date":
            signals.append(Signal(label, unit, stored=tuple(
                ((day - date(1970, 1, 1)).days,) for day in all_days), physical=_WHOLE))
        elif label in ("MaskOn", "MaskOff"):
            signals.append(Signal(label, unit, MASK_TIMES, stored=tuple(
                _mask_times(by_day.get(day), label == "MaskOff") for day in all_days), physical=_WHOLE))
        elif label in numbers[0]:
            times, ranges = ((50, _FIFTIETHS) if label.startswith("Leak") else
                             (1, _WHOLE) if label == "Duration" else (10, _TENTHS))
            signals.append(Signal(label, unit, stored=tuple(
                (round(one[label] * times),) for one in numbers), physical=ranges))
        elif label == "Crc16":
            signals.append(_CRC)
        else:
            signals.append(Signal(label, unit, value=persona.heart_rate, changes=False))
    start = datetime.combine(first, time(12))
    return edf_bytes(signals, days, start=start, record_seconds="86400", variant=_PLAIN, persona=persona)


def _mask_times(night: MadeNight | None, off: bool) -> tuple[int, ...]:
    out: list[int] = []
    uses = () if night is None else night.uses[:MASK_TIMES]
    noon = datetime.min if night is None else datetime.combine(night.evening, time(12))
    for use in uses:
        minute = int((use.start - noon).total_seconds() // 60) + (use.minutes if off else 0)
        out.append(min(max(minute, 0), 1440))
    return (*out, *(FILLER for _ in range(MASK_TIMES - len(out))))


# ------------------------------------------------------------------ a card


@dataclass(frozen=True)
class Card:
    """What was put on a made-up card."""

    files: dict[str, bytes]  # a name that ends in "/" is an empty folder
    nights: int
    made: tuple[MadeNight, ...] = ()


def card_files(nights: Sequence[MadeNight], persona: Persona = PERSONA, *, oximeter_nights: int = 0,
               sparse: bool = False, top: str = "") -> dict[str, bytes | Sparse]:
    """Every file of a card with these nights. ``sparse``: the recordings are headers of the right size, with
    nothing but zeros behind them (``write_tree`` makes them as holes), so a year is made in a moment."""
    files: dict[str, bytes | Sparse] = {
        "Identification.json": json.dumps({"FlowGenerator": {"IdentificationProfiles": {
            "Product": {"SerialNumber": str(persona.serial), "ProductName": persona.gear[0]}}}}).encode(),
        "JOURNAL.jnl": bytes(range(200, 256)) + f"{persona.full_name} {persona.serial}".encode(),
        "SETTINGS/CurrentSettings.json": json.dumps(
            {"owner": persona.email, "mask": persona.gear[1]}).encode(),
        "System Volume Information/IndexerVolumeGuid": f"{{{persona.serial}}}".encode("utf-16-le"),
        "System Volume Information/WPSettings.dat": bytes(range(12)),
    }
    for name in ("Identification", "SETTINGS/CurrentSettings"):
        whole = files[f"{name}.json"]
        assert isinstance(whole, bytes)
        files[f"{name}.crc"] = crc16(whole).to_bytes(2, "little")
    if nights:
        first = min(night.evening for night in nights)
        days = (max(night.evening for night in nights) - first).days + 1
        files["STR.edf"] = summary_file(first, nights, days, persona)
    for number, night in enumerate(nights):
        folder = f"DATALOG/{night.evening:%Y%m%d}"
        if not night.uses:
            files[f"{folder}/"] = b""
        for use in night.uses:
            minutes = 0 if sparse else use.minutes
            also = use.start + timedelta(seconds=use.pressure_after_s)
            recorded = {
                (use.start, "BRP"): flow_file(use.start, minutes, persona),
                (also, "PLD"): pressure_file(also, minutes, persona),
                (also, "SA2"): oximeter_file(also, minutes, number < oximeter_nights, persona)}
            for (start, kind), data in recorded.items():
                name = f"{folder}/{start:%Y%m%d_%H%M%S}_{kind}.edf"
                files[name] = _stretched(data, use.minutes) if sparse else data
            own = use.start + timedelta(seconds=use.events_file_after_s)
            stem = f"{folder}/{own:%Y%m%d_%H%M%S}"
            notes = [Note(event.at_s - use.events_file_after_s, event.text, event.length_s)
                     for event in use.events]
            files[f"{stem}_EVE.edf"] = events_file(own, [RECORDING_STARTS, *notes], persona)
            files[f"{stem}_CSL.edf"] = events_file(own, [RECORDING_STARTS], persona)
    return {top + name: data for name, data in files.items()}


@dataclass(frozen=True)
class Sparse:
    """A file that is ``head`` and then zeros, up to ``size`` bytes."""

    head: bytes
    size: int


def _stretched(data: bytes, records: int) -> Sparse:
    """A recording made without records, as one that has them."""
    count = int(data[252:256])
    samples = data[256 + count * 216:256 + count * 224]
    each = 2 * sum(int(samples[n * 8:n * 8 + 8]) for n in range(count))
    return Sparse(data[:236] + _field(str(records), 8) + data[244:], len(data) + records * each)


def write_tree(root: Path, files: Mapping[str, bytes | Sparse]) -> None:
    """The files of a card as they lie once it is unpacked."""
    for name, data in files.items():
        path = root / name
        if name.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.head if isinstance(data, Sparse) else data)
        if isinstance(data, Sparse):
            with path.open("r+b") as handle:
                handle.truncate(data.size)


def build_card(persona: Persona = PERSONA, *, nights: int = 5, minutes: int = 2, oximeter_nights: int = 1,
               top: str = "") -> Card:
    """``nights`` nights in a row; every third night has a second part after midnight, and the first
    ``oximeter_nights`` an oximeter that is attached. Each night has an apnea, a hypopnea and a note that is
    no event we know. ``top``: what stands before every name (a folder above it all)."""
    made: list[MadeNight] = []
    for number in range(nights):
        evening = FIRST_NIGHT + timedelta(days=number, hours=22, minutes=31, seconds=number)
        events = (MadeEvent("Obstructive apnea", 61.5, 14.2), MadeEvent("Hypopnea", 90, 11),
                  MadeEvent(f"{persona.full_name} woke up at {persona.heart_rate}", 99, 0))
        uses = [MadeUse(evening, minutes, events)]
        if number % 3 == 0:
            uses.append(MadeUse(evening + timedelta(hours=4), minutes))
        made.append(MadeNight(evening.date(), tuple(uses)))
    files = {name: data for name, data in card_files(
        made, persona, oximeter_nights=oximeter_nights, top=top).items() if isinstance(data, bytes)}
    return Card(files, nights, tuple(made))


def plan_nights(seed: int, first: date, days: int) -> list[MadeNight]:
    """``days`` evenings of an ordinary life with the machine, from the seed alone: about one in fourteen
    without it, about two uses a night, some of them shorter than a record, a nap now and then, and an empty
    folder every few months. The first hours of a night have more events than the rest."""
    rng = random.Random(f"nights-{seed}")  # noqa: S311 (made-up data, not a secret)
    out: list[MadeNight] = []
    for n in range(days):
        evening = first + timedelta(days=n)
        noon = datetime.combine(evening, time(12))
        chance = rng.random()
        if chance < 0.07:
            if chance < 0.01:
                out.append(MadeNight(evening))
            continue
        uses: list[MadeUse] = []
        if rng.random() < 0.05:
            nap = noon + timedelta(minutes=rng.randrange(90, 200))
            uses.append(_made_use(rng, nap, rng.randrange(25, 60), 1.0))
        start = noon + timedelta(minutes=round(rng.gauss(650, 35)), seconds=rng.randrange(60))
        end = start + timedelta(minutes=round(rng.gauss(450, 40)))
        while start < end and len(uses) < 12:
            left = int((end - start).total_seconds() // 60)
            minutes = left if left < 90 or rng.random() < 0.45 else rng.randrange(40, left)
            if rng.random() < 0.02:
                minutes = 0
            uses.append(_made_use(rng, start, minutes, 2.4 if len(uses) < 2 else 1.0))
            start += timedelta(minutes=minutes + rng.randrange(2, 25), seconds=rng.randrange(60))
        out.append(MadeNight(evening, tuple(uses),
                             (round(rng.uniform(0, 0.1), 2), round(rng.uniform(0.1, 0.5), 2))))
    return out


def _made_use(rng: random.Random, start: datetime, minutes: int, per_hour: float) -> MadeUse:
    events: list[MadeEvent] = []
    at = rng.uniform(60, 1200)
    while at + 60 < minutes * 60:
        [text] = rng.choices(("Obstructive apnea", "Central apnea", "Apnea", "Hypopnea", "Arousal"),
                             (30, 10, 8, 40, 12))
        length = round(rng.uniform(10, 40))
        events.append(MadeEvent(text, round(at) + length, length))
        at += length + 5 + rng.expovariate(per_hour / 3600)
    return MadeUse(start, minutes, tuple(events), rng.randrange(1, 9), int(rng.random() < 0.1))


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
