"""Describing the SD card of a ResMed machine: its folders and files, and how its EDF files are built.

This is therapy data, so the counting is careful about what a number would say. How many files, folders and
layouts there are is shown. How long a night was, how many events it had and when it began is not: the
number of records is a wide range, and what is only true for some files is said as "all", "some" or "none".
A number out of a header (a record length, samples per record) is shown only when it is one of a few usual
ones: in an odd file it could be the length of a night. The words a report may show are in ``edfwords.py``.

Nothing here relies on the layout being the expected one: what is not known is counted as such.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from trailden_engine.inventory.edfwords import known_event, shown_label, shown_unit
from trailden_engine.inventory.report import (
    CardReport,
    EdfEventText,
    EdfKind,
    EdfLayout,
    EdfSignalRow,
    KindsRow,
)
from trailden_engine.readers.edf import EdfError, EdfFile, EdfHeader, EdfSignal, read_edf

# The kinds of EDF file on the card, in the order of the report. The last part of a night file's name.
NIGHT_KINDS = ("BRP", "PLD", "SA2", "SAD", "EVE", "CSL", "AEV")
FLOW_KIND = "BRP"
SUMMARY_KIND = "STR"  # one file at the top, a record a day
OTHER_KIND = "another kind"
_KIND_ORDER = (SUMMARY_KIND, *NIGHT_KINDS, OTHER_KIND)

RECORD_RANGES = ("0", "1", "2-9", "10-99", "100-999", "1,000 or more")
MAX_LAYOUTS = 8  # per kind; the files of any more are counted
MAX_OTHER_TEXTS = 1_000
MAX_KIND_ROWS = 64

_NIGHT_NAME = re.compile(r"([0-9]{8})_([0-9]{6})_([A-Za-z0-9]{1,8})")
_NIGHT_FOLDER = re.compile(r"[0-9]{8}")
_TOP_NAMES = {"str": "STR", "identification": "Identification", "journal": "JOURNAL"}
_TOP_ENDINGS = frozenset({"edf", "crc", "tgt", "json", "dat", "jnl", "txt"})
_SETTINGS = "settings"
_DATALOG = "datalog"

_USUAL_RECORD_SECONDS = {float(seconds): f"{seconds} s" for seconds in (
    1, 2, 4, 5, 10, 15, 20, 30, 60, 120, 300, 600, 900, 1800, 3600)}
_USUAL_RATES_HZ = frozenset({0.5, 1.0, 2.0, 4.0, 5.0, 8.0, 10.0, 12.5, 16.0, 20.0, 25.0, 32.0, 50.0, 64.0,
                             75.0, 100.0, 125.0, 128.0, 200.0, 250.0, 256.0, 500.0, 512.0})
_DAY_S = 86_400.0
_MAX_SHOWN_VALUES = 32


class _Share:
    """How many of the files (or folders) something is true for, as a word."""

    def __init__(self) -> None:
        self.yes = 0
        self.total = 0

    def add(self, value: bool) -> None:
        self.yes += value
        self.total += 1

    @property
    def word(self) -> str:
        if not self.total:
            return "-"
        if self.yes == self.total:
            return "all"
        return "some" if self.yes else "none"


def range_word(count: int) -> str:
    """A count as a wide range: of records it tells the length of a night."""
    for upper, word in zip((0, 1, 9, 99, 999), RECORD_RANGES, strict=False):
        if count <= upper:
            return word
    return RECORD_RANGES[-1]


def _span_word(first: date | None, last: date | None) -> str:
    if first is None or last is None:
        return "-"
    days = (last - first).days + 1
    for upper, word in ((1, "one day"), (7, "up to a week"), (31, "up to a month"),
                        (92, "up to three months"), (366, "up to a year")):
        if days <= upper:
            return word
    return "over a year"


def record_length(seconds: float) -> str:
    if seconds == 0:
        return "0 s"
    if seconds == _DAY_S:
        return "1 day"
    return _USUAL_RECORD_SECONDS.get(seconds, "an unusual length")


def sample_rate(signal: EdfSignal, seconds: float) -> str:
    samples = signal.samples_per_record
    if signal.is_notes:
        return "notes"
    if samples <= 1:
        return f"{samples} a record"
    if seconds >= 3600:
        return f"{samples} a record" if samples <= _MAX_SHOWN_VALUES else "many a record"
    rate = samples / seconds if seconds else 0.0
    return f"{rate:g} Hz" if rate in _USUAL_RATES_HZ else "an unusual rate"


@dataclass
class _Name:
    """What a night file's name says."""

    kind: str
    stamp: str = ""  # the digits, to compare names with each other; never shown
    moment: datetime | None = None


def _name_of(stem: str) -> _Name:
    match = _NIGHT_NAME.fullmatch(stem)
    if match is None:
        return _Name(SUMMARY_KIND if stem.upper() == SUMMARY_KIND else OTHER_KIND)
    kind = match[3].upper()
    try:
        moment = datetime.strptime(match[1] + match[2], "%Y%m%d%H%M%S")
    except ValueError:
        moment = None
    return _Name(kind if kind in NIGHT_KINDS else OTHER_KIND, match[1] + match[2], moment)


def _split(name: str) -> tuple[str, str]:
    stem, dot, ending = name.rpartition(".")
    return (stem, ending.lower()) if dot else (name, "")


def _folder_date(name: str) -> date | None:
    if not _NIGHT_FOLDER.fullmatch(name):
        return None
    try:
        return date(int(name[:4]), int(name[4:6]), int(name[6:]))
    except ValueError:
        return None


_LayoutKey = tuple[str, str, tuple[tuple[str, str, str], ...]]
_Ranges = tuple[tuple[float | None, float | None, int | None, int | None], ...]


@dataclass
class _LayoutAgg:
    ranges: _Ranges  # of the first file: only compared, never shown
    usable: list[bool]
    same: list[bool]
    files: int = 0


@dataclass
class _KindAgg:
    files: int = 0
    read: int = 0
    crc: _Share = field(default_factory=_Share)
    not_read: Counter[str] = field(default_factory=Counter)
    records: Counter[str] = field(default_factory=Counter)
    data_length: Counter[str] = field(default_factory=Counter)
    start_as_in_name: _Share = field(default_factory=_Share)
    recording: _Share = field(default_factory=_Share)
    with_flow: _Share = field(default_factory=_Share)
    oximeter: _Share = field(default_factory=_Share)
    events: dict[str, _Share] = field(default_factory=dict)
    other_texts: set[int] = field(default_factory=set)  # hashes, to count the different ones
    odd_notes: int = 0
    cut_notes: int = 0
    layouts: dict[_LayoutKey, _LayoutAgg] = field(default_factory=dict)
    more_layouts: int = 0


class CardScan:
    """Fed by the walk over the unpacked ZIP: ``folder`` once for each folder, before its files, and ``edf``
    for each EDF file."""

    def __init__(self) -> None:
        self.roots: set[tuple[str, ...]] = set()
        self.kinds: dict[str, _KindAgg] = {}
        self.night_folders = 0
        self.first: date | None = None
        self.last: date | None = None
        self.nights: Counter[tuple[str, ...]] = Counter()
        self.several = _Share()
        self.names_expected = _Share()
        self.same_date = _Share()
        self.next_date = _Share()
        self.other_datalog_folders = 0
        self.datalog_files = 0
        self.deeper_files = 0
        self.top: Counter[str] = Counter()
        self.other_top_files = 0
        self.other_top_folders = 0

    # -------------------------------------------------------------- folders and names

    def folder(self, directory: tuple[str, ...], folders: list[str], files: list[str]) -> None:
        if any(name.lower() == _DATALOG for name in folders) \
                or any(name.lower() == "str.edf" for name in files):
            self.roots.add(directory)
        self._crc_beside(files)
        root = self._root_of(directory)
        if root is None:
            return
        inside = directory[len(root):]
        if not inside:
            self._top_level(folders, files)
        elif inside[0].lower() == _SETTINGS:
            self.top["SETTINGS/"] += len(files)
        elif inside[0].lower() != _DATALOG:
            self.other_top_files += len(files)
        elif len(inside) == 1:
            self.datalog_files += len(files)
            self.other_datalog_folders += sum(_folder_date(name) is None for name in folders)
        else:
            day = _folder_date(inside[1])
            if day is not None and len(inside) == 2:
                self._night(day, files)
            else:
                self.deeper_files += len(files)

    def _root_of(self, directory: tuple[str, ...]) -> tuple[str, ...] | None:
        for length in range(len(directory), -1, -1):
            if directory[:length] in self.roots:
                return directory[:length]
        return None

    def _crc_beside(self, files: list[str]) -> None:
        split = [_split(name) for name in files]
        checksums = {stem.lower() for stem, ending in split if ending == "crc"}
        for stem, ending in split:
            if ending == "edf":
                self._kind(_name_of(stem).kind).crc.add(stem.lower() in checksums)

    def _top_level(self, folders: list[str], files: list[str]) -> None:
        for name in files:
            stem, ending = _split(name)
            known = _TOP_NAMES.get(stem.lower())
            if known is None:
                self.other_top_files += 1
            else:
                self.top[f"{known}.{ending}" if ending in _TOP_ENDINGS else f"{known} (another ending)"] += 1
        self.other_top_folders += sum(name.lower() not in (_DATALOG, _SETTINGS) for name in folders)

    def _night(self, day: date, files: list[str]) -> None:
        self.night_folders += 1
        self.first = day if self.first is None else min(self.first, day)
        self.last = day if self.last is None else max(self.last, day)
        names: list[_Name] = []
        for file in files:
            stem, ending = _split(file)
            if ending not in ("edf", "crc"):
                continue
            name = _name_of(stem)
            self.names_expected.add(name.moment is not None)
            if ending == "edf":
                names.append(name)
                if name.moment is not None:
                    self.same_date.add(name.moment.date() == day)
                    self.next_date.add(name.moment.date() - day == timedelta(days=1))
        counts = Counter(name.kind for name in names)
        self.nights[tuple(kind for kind in _KIND_ORDER if counts[kind])] += 1
        self.several.add(any(count > 1 for count in counts.values()))
        flow = {name.stamp for name in names if name.kind == FLOW_KIND}
        for name in names:
            if name.kind != FLOW_KIND and name.stamp:
                self._kind(name.kind).with_flow.add(name.stamp in flow)

    def _kind(self, kind: str) -> _KindAgg:
        return self.kinds.setdefault(kind, _KindAgg())

    # -------------------------------------------------------------- what is in the EDF files

    def edf(self, path: Path, name: str) -> None:
        said = _name_of(_split(name)[0])
        kind = self._kind(said.kind)
        kind.files += 1
        try:
            edf = read_edf(path)
            notes = edf.notes()
            changing = _oximeter_changes(edf)
        except EdfError as error:
            kind.not_read[error.code.value] += 1
            return
        header = edf.header
        kind.read += 1
        kind.records[range_word(edf.records)] += 1
        kind.data_length[edf.length.value] += 1
        kind.recording.add(header.has_edf_plus_recording)
        if said.moment is not None:
            kind.start_as_in_name.add(header.start == said.moment)
        if changing is not None:
            kind.oximeter.add(changing)
        kind.odd_notes += notes.malformed > 0
        kind.cut_notes += notes.cut
        for note in notes.notes:
            known = known_event(note.text)
            if known is not None:
                kind.events.setdefault(known, _Share()).add(note.duration_s is not None)
            elif len(kind.other_texts) < MAX_OTHER_TEXTS:
                kind.other_texts.add(hash(note.text))
        self._layout(kind, header)

    @staticmethod
    def _layout(kind: _KindAgg, header: EdfHeader) -> None:
        key: _LayoutKey = (header.variant.value, record_length(header.record_seconds), tuple(
            (shown_label(signal.label), shown_unit(signal.unit), sample_rate(signal, header.record_seconds))
            for signal in header.signals))
        ranges: _Ranges = tuple(
            (signal.physical_min, signal.physical_max, signal.digital_min, signal.digital_max)
            for signal in header.signals)
        layout = kind.layouts.get(key)
        if layout is None:
            if len(kind.layouts) >= MAX_LAYOUTS:
                kind.more_layouts += 1
                return
            layout = kind.layouts[key] = _LayoutAgg(ranges, [True] * len(ranges), [True] * len(ranges))
        layout.files += 1
        for index, signal in enumerate(header.signals):
            layout.usable[index] &= signal.can_be_scaled
            layout.same[index] &= ranges[index] == layout.ranges[index]

    # -------------------------------------------------------------- the report

    def card(self) -> CardReport | None:
        if not self.roots:
            return None
        ranked = sorted(self.nights.items(), key=lambda pair: (-pair[1], pair[0]))[:MAX_KIND_ROWS]
        return CardReport(
            cards=len(self.roots), top_level_depth=max(len(root) for root in self.roots),
            night_folders=self.night_folders, span=_span_word(self.first, self.last),
            nights=[KindsRow(list(kinds), folders) for kinds, folders in ranked],
            several_files_of_a_kind=self.several.word, file_names_as_expected=self.names_expected.word,
            file_date_is_folder_date=self.same_date.word, file_date_is_next_day=self.next_date.word,
            other_folders_in_datalog=self.other_datalog_folders, files_in_datalog_itself=self.datalog_files,
            files_deeper_than_a_night=self.deeper_files, top_level=dict(sorted(self.top.items())),
            other_top_level_files=self.other_top_files, other_top_level_folders=self.other_top_folders)

    def report(self) -> list[EdfKind]:
        return [self._kind_report(kind, self.kinds[kind]) for kind in _KIND_ORDER if kind in self.kinds]

    @staticmethod
    def _kind_report(name: str, kind: _KindAgg) -> EdfKind:
        layouts = sorted(kind.layouts.items(), key=lambda pair: (-pair[1].files, pair[0]))
        return EdfKind(
            kind=name, files=kind.files, crc_beside=kind.crc.word,
            read=kind.read, not_read=dict(sorted(kind.not_read.items())),
            records={word: kind.records[word] for word in RECORD_RANGES if kind.records[word]},
            data_length=dict(sorted(kind.data_length.items())),
            start_as_in_name=kind.start_as_in_name.word, edf_plus_recording_field=kind.recording.word,
            same_start_as_a_flow_file=kind.with_flow.word, oximeter_values_change=kind.oximeter.word,
            event_texts=[EdfEventText(text, share.word) for text, share in sorted(kind.events.items())],
            other_event_texts=range_word(len(kind.other_texts)), files_with_odd_notes=kind.odd_notes,
            files_with_notes_cut=kind.cut_notes,
            layouts=[EdfLayout(layout.files, variant, length, [
                EdfSignalRow(index + 1, label, unit, rate, "not_usable" if not layout.usable[index]
                             else "same" if layout.same[index] else "differs")
                for index, (label, unit, rate) in enumerate(signals)])
                for (variant, length, signals), layout in layouts],
            files_of_more_layouts=kind.more_layouts)


def _oximeter_changes(edf: EdfFile) -> bool | None:
    """Whether a pulse or oxygen signal of a night file holds more than one value (without an oximeter the
    machine may write the same number all night). None: the file has no such signal."""
    if edf.header.record_seconds >= 3600:
        return None  # the daily summary
    indexes = [index for index, signal in enumerate(edf.header.signals)
               if signal.samples_per_record and signal.label.lower().startswith(("spo2", "pulse"))]
    if not indexes:
        return None
    first: list[int] | None = None
    for columns in edf.blocks(indexes):
        lowest = [int(column.min()) for column in columns]
        if first is None:
            first = lowest
        if lowest != first or [int(column.max()) for column in columns] != first:
            return True
    return False


def rounded_mb(size: int) -> int:
    """A size rounded up to 1, 10, 100, 1,000... MB: with the number of nights, an exact one would tell the
    hours of use."""
    result = 1
    while result * 1_000_000 < size:
        result *= 10
    return result
