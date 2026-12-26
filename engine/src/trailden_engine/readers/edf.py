"""Reading an EDF or EDF+ file (European Data Format): the files on a ResMed machine's SD card.

The format is public and simple: a header of 256 bytes, then 256 bytes for each signal, all of it text in
fields of a fixed width; then the data records, one after the other, each holding every signal's samples as
16-bit numbers. EDF+ keeps notes (a time, perhaps a length, and texts) in a signal of its own called
``EDF Annotations``.

    edf = read_edf(path)            # the header, checked, and how many whole records the file really holds
    for block in edf.samples(0):    # signal 0, as stored: arrays of (records, samples per record)
    edf.notes()                     # the notes

**The file is untrusted.** Every count and size in the header is text and may lie, so nothing is allocated or
looped by what the header says: the signals have a cap, the records are counted from the file's real size, and
data is read in blocks. A file that is cut off in its data is read as far as its whole records go.

**It is therapy data.** The patient and recording fields hold a name and the machine's serial number: their
text is not kept. An error is a fixed code and nothing else. None of the objects shows its content in its
``repr``, so a value can't reach a log by accident.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

import numpy as np
import numpy.typing as npt

MIB = 1024 * 1024
MAX_FILE_BYTES = 64 * MIB  # a night of the finest signal is some MB, a year of summaries about one
MAX_SIGNALS = 512  # the machine's daily summary has about a hundred
MAX_NOTE_BYTES = 4 * MIB  # of the notes' signals; a night of events is some KB
MAX_NOTES = 200_000
_BLOCK_BYTES = MIB
_HEADER_BYTES = 256  # of the file, and again of each signal
NOTES_LABEL = "EDF Annotations"


class EdfErrorCode(StrEnum):
    FILE_UNREADABLE = "file_unreadable"
    EMPTY_FILE = "empty_file"
    TOO_LARGE = "too_large"
    NOT_EDF = "edf_not_edf"  # it does not start with EDF's version field
    HEADER_CUT_OFF = "edf_header_cut_off"
    HEADER_INVALID = "edf_header_invalid"  # a count or a size that is not a number, or that can't be
    TOO_MANY_SIGNALS = "edf_too_many_signals"
    DATA_CUT_OFF = "edf_data_cut_off"  # the file became shorter while it was read


class EdfError(Exception):
    """A failure with a fixed code. Safe to show and to paste."""

    def __init__(self, code: EdfErrorCode) -> None:
        self.code = code
        super().__init__(code.value)


class EdfVariant(StrEnum):
    EDF = "EDF"
    EDF_PLUS_C = "EDF+C"  # one recording without gaps
    EDF_PLUS_D = "EDF+D"  # with gaps: each record says its own start in a note
    OTHER = "other"


class DataLength(StrEnum):
    """What the file really holds, against the number of records its header says."""

    AS_DECLARED = "as_declared"
    SHORTER = "shorter"
    LONGER = "longer"
    NOT_DECLARED = "not_declared"  # the header says -1: the recording was never closed


@dataclass(frozen=True, repr=False)
class EdfSignal:
    label: str
    unit: str
    # None: the field is not a number.
    physical_min: float | None
    physical_max: float | None
    digital_min: int | None
    digital_max: int | None
    samples_per_record: int

    @property
    def is_notes(self) -> bool:
        return self.label == NOTES_LABEL

    @property
    def can_be_scaled(self) -> bool:
        """The header's two ranges turn a stored sample into its unit."""
        if self.physical_min is None or self.physical_max is None:
            return False
        if self.digital_min is None or self.digital_max is None:
            return False
        return self.physical_min != self.physical_max and self.digital_min < self.digital_max


@dataclass(frozen=True, repr=False)
class EdfHeader:
    variant: EdfVariant
    # The machine's own clock, no time zone. None: the fields are not a date and a time.
    start: datetime | None
    records: int | None  # as the header says; None for -1
    record_seconds: float
    signals: tuple[EdfSignal, ...]
    has_edf_plus_recording: bool  # the recording field has EDF+'s form ("Startdate ...")

    @property
    def header_bytes(self) -> int:
        return _HEADER_BYTES * (1 + len(self.signals))

    @property
    def record_bytes(self) -> int:
        return 2 * sum(signal.samples_per_record for signal in self.signals)


@dataclass(frozen=True, repr=False)
class EdfNote:
    onset_s: float  # seconds after the file's start
    duration_s: float | None
    text: str


@dataclass(frozen=True, repr=False)
class EdfNotes:
    notes: tuple[EdfNote, ...]
    malformed: int  # pieces of the notes' signals that don't follow the format
    cut: bool  # there was more than is read (MAX_NOTE_BYTES, MAX_NOTES)


@dataclass(frozen=True, repr=False)
class EdfFile:
    path: Path
    header: EdfHeader
    records: int  # whole records in the file, whatever the header says
    left_over_bytes: int  # after the last whole record

    @property
    def length(self) -> DataLength:
        declared = self.header.records
        if declared is None:
            return DataLength.NOT_DECLARED
        if self.records < declared:
            return DataLength.SHORTER
        if self.records > declared or self.left_over_bytes:
            return DataLength.LONGER
        return DataLength.AS_DECLARED

    def samples(self, index: int) -> Iterator[npt.NDArray[np.int16]]:
        """The stored samples of one signal, in blocks of (records, samples per record)."""
        for (block,) in self.blocks((index,)):
            yield block

    def blocks(self, indexes: Sequence[int]) -> Iterator[tuple[npt.NDArray[np.int16], ...]]:
        """The same for several signals in one pass over the file: for each block, one array per signal."""
        columns: list[slice] = []
        for index in indexes:
            offset = sum(signal.samples_per_record for signal in self.header.signals[:index])
            columns.append(slice(offset, offset + self.header.signals[index].samples_per_record))
        for block in self._blocks():
            yield tuple(block[:, column] for column in columns)

    def _blocks(self) -> Iterator[npt.NDArray[np.int16]]:
        size = self.header.record_bytes
        if not size or not self.records:
            return
        at_once = max(1, _BLOCK_BYTES // size)
        try:
            with self.path.open("rb") as handle:
                handle.seek(self.header.header_bytes)
                left = self.records
                while left:
                    count = min(left, at_once)
                    data = handle.read(count * size)
                    if len(data) != count * size:
                        raise EdfError(EdfErrorCode.DATA_CUT_OFF)
                    yield np.frombuffer(data, dtype="<i2").reshape(count, size // 2)
                    left -= count
        except OSError as exc:
            raise EdfError(EdfErrorCode.FILE_UNREADABLE) from exc

    def notes(self) -> EdfNotes:
        """Every note with a text, in file order, up to the caps. (EDF+ also puts an empty note in each
        record, to say when the record starts: those are left out.)"""
        indexes = [index for index, signal in enumerate(self.header.signals)
                   if signal.is_notes and signal.samples_per_record]
        found: list[EdfNote] = []
        malformed = 0
        seen = 0
        if not indexes:
            return EdfNotes((), 0, cut=False)
        for columns in self.blocks(indexes):
            for record in zip(*columns, strict=True):
                for own in record:
                    seen += own.nbytes
                    if seen > MAX_NOTE_BYTES or len(found) >= MAX_NOTES:
                        return EdfNotes(tuple(found), malformed, cut=True)
                    malformed += _read_notes(own.tobytes(), found)
        return EdfNotes(tuple(found), malformed, cut=False)


# ------------------------------------------------------------------ the header

_WHOLE = re.compile(r"[+-]?[0-9]{1,8}")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?")
_DATE = re.compile(r"([0-9]{2})\.([0-9]{2})\.([0-9]{2})")


def read_edf(path: Path, *, max_bytes: int = MAX_FILE_BYTES) -> EdfFile:
    """Read and check the header, and count the whole records. Raises ``EdfError`` and nothing else."""
    try:
        size = path.stat().st_size
        if size == 0:
            raise EdfError(EdfErrorCode.EMPTY_FILE)
        if size > max_bytes:
            raise EdfError(EdfErrorCode.TOO_LARGE)
        with path.open("rb") as handle:
            fixed = handle.read(_HEADER_BYTES)
            count = _signal_count(fixed)
            rest = handle.read(_HEADER_BYTES * count)
    except OSError as exc:
        raise EdfError(EdfErrorCode.FILE_UNREADABLE) from exc
    if len(rest) != _HEADER_BYTES * count:
        raise EdfError(EdfErrorCode.HEADER_CUT_OFF)
    header = _header(fixed, rest, count)
    data = size - header.header_bytes
    records, left_over = divmod(data, header.record_bytes) if header.record_bytes else (0, data)
    return EdfFile(path, header, records, left_over)


def _signal_count(fixed: bytes) -> int:
    if fixed[:8].rstrip(b" \0") != b"0":
        raise EdfError(EdfErrorCode.NOT_EDF)
    if len(fixed) != _HEADER_BYTES:
        raise EdfError(EdfErrorCode.HEADER_CUT_OFF)
    count = _whole(_text(fixed[252:256]))
    if count is None or count < 1:
        raise EdfError(EdfErrorCode.HEADER_INVALID)
    if count > MAX_SIGNALS:
        raise EdfError(EdfErrorCode.TOO_MANY_SIGNALS)
    if _whole(_text(fixed[184:192])) != _HEADER_BYTES * (1 + count):
        raise EdfError(EdfErrorCode.HEADER_INVALID)
    return count


def _header(fixed: bytes, rest: bytes, count: int) -> EdfHeader:
    records = _whole(_text(fixed[236:244]))
    seconds = _number(_text(fixed[244:252]))
    if records is None or records < -1 or seconds is None or seconds < 0:
        raise EdfError(EdfErrorCode.HEADER_INVALID)
    variant_text = _text(fixed[192:236])
    if not variant_text:
        variant = EdfVariant.EDF
    elif variant_text.startswith("EDF+C"):
        variant = EdfVariant.EDF_PLUS_C
    elif variant_text.startswith("EDF+D"):
        variant = EdfVariant.EDF_PLUS_D
    else:
        variant = EdfVariant.OTHER

    # The fields lie column by column: every label, then every transducer, ...
    columns: list[list[str]] = []
    position = 0
    for width in (16, 80, 8, 8, 8, 8, 8, 80, 8, 32):
        columns.append([_text(rest[position + n * width:position + (n + 1) * width]) for n in range(count)])
        position += width * count
    labels, _, units, physical_min, physical_max, digital_min, digital_max, _, per_record, _ = columns
    signals: list[EdfSignal] = []
    for index in range(count):
        samples = _whole(per_record[index])
        if samples is None or samples < 0:
            raise EdfError(EdfErrorCode.HEADER_INVALID)
        signals.append(EdfSignal(
            label=labels[index], unit=units[index],
            physical_min=_number(physical_min[index]), physical_max=_number(physical_max[index]),
            digital_min=_whole(digital_min[index]), digital_max=_whole(digital_max[index]),
            samples_per_record=samples))
    return EdfHeader(
        variant=variant, start=_start(_text(fixed[168:176]), _text(fixed[176:184])),
        records=None if records == -1 else records, record_seconds=seconds, signals=tuple(signals),
        has_edf_plus_recording=fixed[88:98] == b"Startdate ")


def _text(raw: bytes) -> str:
    """A field without its padding. EDF is ASCII; a unit may hold a degree sign, so latin-1 (never fails)."""
    return raw.decode("latin-1").strip(" \0")


def _whole(text: str) -> int | None:
    return int(text) if _WHOLE.fullmatch(text) else None


def _number(text: str) -> float | None:
    if not _NUMBER.fullmatch(text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def _start(date: str, time: str) -> datetime | None:
    day, clock = _DATE.fullmatch(date), _DATE.fullmatch(time)
    if day is None or clock is None:
        return None
    year = int(day[3])
    try:
        return datetime(year + (1900 if year >= 85 else 2000), int(day[2]), int(day[1]),
                        int(clock[1]), int(clock[2]), int(clock[3]))
    except ValueError:
        return None


# ------------------------------------------------------------------ the notes

# "+12.5", perhaps 0x15 and a length, then 0x14 and texts, each ended by 0x14. A note is ended by a zero byte,
# and the rest of the record is filled with zeros.
_NOTE = re.compile(
    rb"([+-][0-9]{1,12}(?:\.[0-9]{0,12})?)(?:\x15([0-9]{1,12}(?:\.[0-9]{0,12})?))?\x14(.*)", re.DOTALL)


def _read_notes(raw: bytes, found: list[EdfNote]) -> int:
    """Add the notes of one record to ``found``; returns how many pieces don't follow the format."""
    malformed = 0
    for piece in raw.split(b"\0"):
        if not piece:
            continue
        match = _NOTE.fullmatch(piece)
        if match is None or (match[3] and not match[3].endswith(b"\x14")):
            malformed += 1
            continue
        duration = float(match[2]) if match[2] else None
        for text in match[3].split(b"\x14"):
            if text and len(found) < MAX_NOTES:
                found.append(EdfNote(float(match[1]), duration, text.decode("utf-8", errors="replace")))
    return malformed
