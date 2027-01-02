"""The nights on the SD card of a ResMed AirSense: when the mask was on, and what the machine noted.

    reading = read_card(folder, home)   # the unpacked card, and his home time zone
    for night in reading.nights: ...

**What is read, and nothing else:** from ``DATALOG`` the length of each recording (``BRP``; ``PLD`` or ``SA2``
when it is missing or damaged) and the events (``EVE``), and a few numbers a day from ``STR.edf``
(``_NUMBERS``). The flow, the pressure and the therapy settings are not looked at, and the files about the
machine (its serial number, its settings) are never opened.

**Which day a night belongs to.** The machine's own day runs from noon to noon; its folder in ``DATALOG``
carries the date of the evening. A night's ``day`` is the date that machine day ends on: **the day he woke
up**. The folder decides what belongs together, never the gap between two uses:

- a recording that starts after midnight is in the evening's folder: the same night;
- two uses of one night are one night, whatever lies between them;
- a nap in the afternoon belongs to the night that follows, also when none follows.

**Times.** The machine's clock has no zone: it is the wall clock of ``home``. A start becomes a moment in UTC,
and from there everything is counted in seconds that really passed (the records in a file, a note's seconds
after the file's start), so a clock change in the night adds no hour of use and loses none. In the hour that
comes twice in autumn, a start is the first of the two moments, unless the use before it was still going on
then. In the night of the change to summer time the machine's clock may still be an hour behind: when the
recordings lie over each other by ``home``'s clock, and don't by a clock that was not put forward, it was.

**The time the machine writes for an event is its end** (his card's dry run, 31 Dec 2026: read as starts, more
than five times as many events overlapped). It is kept as it was written; ``event_start_s`` is the one place
that says when an event began.

**The card is untrusted.** Each file, day and number has a cap. A file that is odd is left out alone, a night
without any usable recording too, and both are counted by a fixed code (``CardCode``, or ``EdfErrorCode``). A
night of which something was left out says so: ``whole`` is False, and its events must not be taken for all of
them. So does one whose files don't fit together (``_fits``): a file is missing, and there may be more events
or more use than these. (A missing recording that had no event can't be noticed.)

**It is therapy data.** Nothing here logs, no error holds more than a code, and no object shows its content in
its ``repr``.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from enum import StrEnum
from pathlib import Path

import numpy as np
import numpy.typing as npt

from trailden_engine.readers.edf import DataLength, EdfError, EdfFile, EdfSignal, read_edf

MAX_NIGHT_FOLDERS = 5_000  # some 13 years; a card holds about one
MAX_NIGHT_FILES = 1_000  # five kinds for each use
MAX_SUMMARY_DAYS = 20_000
MAX_EVENTS = 5_000  # of one night: one every six seconds of a whole night
MAX_USE_S = 26 * 3600  # of one recording and of one night: a day of noon to noon has 25 hours at the most
MAX_EVENT_S = 3600
MAX_PER_HOUR = 500.0
MAX_LEAK_L_MIN = 600.0
FIRST_YEAR, LAST_YEAR = 2010, 2099
_MAX_DEPTH = 4  # how deep in the ZIP the card may lie
_MAX_ENTRIES = 20_000  # of one folder, looked at
_MAX_IN_A_DAY = 100  # numbers of one signal in one day of the summary (MaskOn has 20)
_SAME_USE_S = 30  # files of one recording start within this of each other
EVENT_FILE_NEAR_S = 300  # a recording has an event file that starts within this of its own start
OUTSIDE_S = 120  # an event so far from every use happened in a use we don't have
OVERLAP_S = 60  # two uses may lie over each other by this much: a recording counts in whole minutes
NOON_MIN = 12 * 60
DAY_MIN = 24 * 60


class EventKind(StrEnum):
    OBSTRUCTIVE_APNEA = "obstructive_apnea"
    CENTRAL_APNEA = "central_apnea"
    APNEA = "apnea"  # the machine couldn't say which
    HYPOPNEA = "hypopnea"
    AROUSAL = "arousal"


# What counts into the events per hour (the AHI): every kind but the arousals.
COUNTED_KINDS = tuple(kind for kind in EventKind if kind is not EventKind.AROUSAL)
_EVENT_TEXTS = {kind.value.replace("_", " "): kind for kind in EventKind}
_NO_EVENT = frozenset({"recording starts", "recording ends"})


class CardCode(StrEnum):
    # The card itself (``CardError``)
    NO_CARD = "no_card"  # no DATALOG folder
    SEVERAL_CARDS = "several_cards"
    # A night folder that is left out
    NO_RECORDING = "no_recording"  # files, but none that says how long the mask was on
    NO_USE = "no_use"  # only recordings shorter than one record
    IMPOSSIBLE_LENGTH = "impossible_length"  # longer than a day (of one file too)
    TOO_MANY_FILES = "too_many_files"
    TOO_MANY_EVENTS = "too_many_events"
    IMPOSSIBLE_DATE = "impossible_date"
    SAME_NIGHT_TWICE = "same_night_twice"
    TOO_MANY_NIGHTS = "too_many_nights"
    # A file that is left out (or an ``EdfErrorCode``)
    NAME_NOT_KNOWN = "name_not_known"
    NOT_A_FILE = "not_a_file"
    START_NOT_AS_NAMED = "start_not_as_named"  # the header's start is not the name's
    START_OUTSIDE_THE_NIGHT = "start_outside_the_night"
    RECORD_LENGTH_ODD = "record_length_odd"  # its signals' own rates say another length
    # A file that is used as far as it goes
    CUT_OFF = "cut_off"
    NOTES_ODD = "notes_odd"
    EVENT_ODD = "event_odd"
    EVENT_TEXT_NOT_KNOWN = "event_text_not_known"
    # The summary
    NO_SUMMARY = "no_summary"
    SUMMARY_SIGNAL_MISSING = "summary_signal_missing"
    TOO_MANY_DAYS = "too_many_days"


class CardError(Exception):
    """The folder can't be read as a card. A fixed code, safe to show and to paste."""

    def __init__(self, code: CardCode) -> None:
        self.code = code
        super().__init__(code.value)


def event_start_s(at_s: int, length_s: int) -> int:
    """When an event began: the machine writes the time it ended. Both in seconds after the night's
    ``began_at``. The stored events (``MachineNight.events``) are read with it too."""
    return at_s - length_s


@dataclass(frozen=True, repr=False)
class MaskUse:
    """The mask was on. In whole seconds after the night's ``began_at``."""

    start_s: int
    length_s: int


@dataclass(frozen=True, repr=False)
class NightEvent:
    """``at_s``: the time the machine wrote, in whole seconds after ``began_at``: the event's end."""

    kind: EventKind
    at_s: int
    length_s: int

    @property
    def start_s(self) -> int:
        return event_start_s(self.at_s, self.length_s)


@dataclass(frozen=True, repr=False)
class MachineDay:
    """The machine's own numbers for one of its days. None: not there, or not possible."""

    use_min: int | None
    events_per_hour: float | None
    leak_median: float | None  # litres a minute
    leak_95: float | None
    by_kind: Mapping[EventKind, float]  # per hour
    mask_on_min: tuple[int, ...]  # minutes after its noon


@dataclass(frozen=True, repr=False)
class ClockFacts:
    """What the machine's clock showed, for the checks of what we take for granted. Not for storing."""

    noon: datetime  # of the evening, no zone
    recordings: tuple[datetime, ...]  # the start of each, empty ones too
    uses: tuple[datetime, ...]  # of those that hold something
    event_files: tuple[datetime, ...]


@dataclass(frozen=True, repr=False)
class CardNight:
    day: date  # the day he woke up
    began_at: datetime  # UTC: the first time the mask was on
    uses: tuple[MaskUse, ...]
    events: tuple[NightEvent, ...]
    whole: bool  # every file of the night that is needed was read to its end, and they fit together
    machine: MachineDay | None
    clock: ClockFacts

    @property
    def use_s(self) -> int:
        return sum(use.length_s for use in self.uses)

    @property
    def has_events_outside(self) -> bool:
        """An event while the mask was off."""
        return any(not any(use.start_s - OUTSIDE_S <= event.at_s <= use.start_s + use.length_s + OUTSIDE_S
                           for use in self.uses) for event in self.events)

    def count(self, kinds: Iterable[EventKind]) -> int:
        wanted = frozenset(kinds)
        return sum(event.kind in wanted for event in self.events)


@dataclass(repr=False)
class CardReading:
    nights: list[CardNight] = field(default_factory=list)  # by day
    night_folders: int = 0
    empty_folders: int = 0
    nights_left_out: Counter[str] = field(default_factory=Counter)
    files_left_out: Counter[str] = field(default_factory=Counter)
    files_cut_short: Counter[str] = field(default_factory=Counter)  # used as far as they go
    recordings: int = 0
    empty_recordings: int = 0
    summary_problem: str | None = None  # why there is nothing of the machine's own summary
    summary_days: int = 0
    summary_days_dated: int = 0  # whose Date reads as a day
    summary_days_in_place: int = 0  # ... and is the file's start plus the record's place


# ------------------------------------------------------------------ the folders


def find_card(folder: Path) -> Path:
    """The folder that holds ``DATALOG``: ``folder`` itself or one in it. ``CardError`` when there is none, or
    more than one. Links are not followed."""
    found: list[Path] = []
    level = [folder]
    for _ in range(_MAX_DEPTH):
        deeper: list[Path] = []
        for place in level:
            folders = [entry for entry in _entries(place) if entry.is_dir(follow_symlinks=False)]
            if any(entry.name.lower() == "datalog" for entry in folders):
                found.append(place)
            else:
                deeper.extend(Path(entry.path) for entry in folders)
        level = deeper[:_MAX_ENTRIES]
    if not found:
        raise CardError(CardCode.NO_CARD)
    if len(found) > 1:
        raise CardError(CardCode.SEVERAL_CARDS)
    return found[0]


def holds_a_card(folder: Path) -> bool:
    """Whether there is a card in ``folder`` (or more than one)."""
    try:
        find_card(folder)
    except CardError as error:
        return error.code is CardCode.SEVERAL_CARDS
    return True


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    """What is in a folder, by name; nothing when it can't be read."""
    found: list[os.DirEntry[str]] = []
    try:
        if folder.is_symlink():
            return []
        with os.scandir(folder) as listing:
            for entry in listing:
                found.append(entry)
                if len(found) > _MAX_ENTRIES:
                    break
    except OSError:
        return []
    return sorted(found, key=lambda entry: entry.name)


_FOLDER = re.compile(r"([0-9]{4})([0-9]{2})([0-9]{2})")
_FILE = re.compile(r"([0-9]{8}_[0-9]{6})_([A-Z0-9]{1,8})\.EDF")


def _folder_date(name: str) -> date | None:
    match = _FOLDER.fullmatch(name)
    if match is None:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


def read_card(folder: Path, home: tzinfo) -> CardReading:
    """Every night on the unpacked card in ``folder``. Raises ``CardError`` and nothing else."""
    root = find_card(folder)
    reading = CardReading()
    evenings: dict[date, Path] = {}
    top = _entries(root)
    for datalog in (entry for entry in top if entry.name.lower() == "datalog"):
        for entry in _entries(Path(datalog.path)):
            evening = _folder_date(entry.name)
            if evening is None or not entry.is_dir(follow_symlinks=False):
                continue
            reading.night_folders += 1
            if evening in evenings:
                reading.nights_left_out[CardCode.SAME_NIGHT_TWICE] += 1
            elif not FIRST_YEAR <= evening.year <= LAST_YEAR:
                reading.nights_left_out[CardCode.IMPOSSIBLE_DATE] += 1
            elif len(evenings) >= MAX_NIGHT_FOLDERS:
                reading.nights_left_out[CardCode.TOO_MANY_NIGHTS] += 1
            else:
                evenings[evening] = Path(entry.path)
    machine = _read_summary(top, evenings.keys(), reading)
    for evening in sorted(evenings):
        night = _read_night(evening, evenings[evening], home, machine.get(evening), reading)
        if isinstance(night, CardNight):
            reading.nights.append(night)
        elif night is None:
            reading.empty_folders += 1
        else:
            reading.nights_left_out[night] += 1
    return reading


# ------------------------------------------------------------------ one night


_LENGTH_KINDS = ("BRP", "PLD", "SA2", "SAD")  # the first that is whole says how long a recording is
_EVENT_FILE = "EVE"


@dataclass(repr=False)
class _File:
    kind: str
    start: datetime  # the name's
    seconds: float | None = None  # None: left out
    cut_off: bool = False


def _read_night(evening: date, folder: Path, home: tzinfo, machine: MachineDay | None,
                reading: CardReading) -> CardNight | CardCode | None:
    """The night, or the code it is left out with, or None for a folder without an EDF file."""
    entries = [entry for entry in _entries(folder) if entry.name.upper().endswith(".EDF")]
    if not entries:
        return None
    if len(entries) > MAX_NIGHT_FILES:
        return CardCode.TOO_MANY_FILES
    noon = datetime(evening.year, evening.month, evening.day, 12)
    lengths: list[_File] = []
    notes: list[tuple[datetime, EdfFile]] = []
    whole = True
    for entry in entries:
        match = _FILE.fullmatch(entry.name.upper())
        start = _moment(match[1]) if match is not None else None
        if match is None or start is None:
            reading.files_left_out[CardCode.NAME_NOT_KNOWN] += 1
            continue
        kind = match[2]
        if kind not in _LENGTH_KINDS and kind != _EVENT_FILE:
            continue  # CSL holds only that a recording starts; any other kind is not needed
        file = _File(kind, start)
        try:
            edf = _open(entry, start, noon)
            if kind == _EVENT_FILE:
                notes.append((start, edf))
            else:
                file.seconds = _length(edf)
                file.cut_off = edf.length is DataLength.SHORTER
        except (EdfError, CardError) as error:
            reading.files_left_out[error.code.value] += 1
            if kind == _EVENT_FILE:
                whole = False
        else:
            if file.cut_off:
                reading.files_cut_short[CardCode.CUT_OFF] += 1
        if kind != _EVENT_FILE:
            lengths.append(file)
    recordings = [_recording(files) for files in _by_recording(lengths)]
    reading.recordings += len(recordings)
    reading.empty_recordings += sum(seconds == 0 for _, seconds, _ in recordings)
    whole = whole and all(good for _, _, good in recordings)
    timed = _moments([(start, seconds or 0.0) for start, seconds, _ in recordings], home)
    used = [(start, moment, seconds) for start, moment, seconds in timed if round(seconds) > 0]
    if not used:
        return CardCode.NO_USE if any(good for _, _, good in recordings) else CardCode.NO_RECORDING
    began = min(moment for _, moment, _ in used)
    uses = tuple(sorted((MaskUse(round((moment - began).total_seconds()), round(seconds))
                         for _, moment, seconds in used), key=lambda use: use.start_s))
    if sum(use.length_s for use in uses) > MAX_USE_S:
        return CardCode.IMPOSSIBLE_LENGTH
    events: set[tuple[int, str, int]] = set()
    for start, edf in notes:
        near, moment, _ = min(timed, key=lambda one: abs((one[0] - start).total_seconds()))
        offset = (moment - began).total_seconds() + (start - near).total_seconds()
        try:
            whole = _read_events(edf, offset, events, reading) and whole
        except EdfError as error:
            reading.files_left_out[error.code.value] += 1
            whole = False
        if len(events) > MAX_EVENTS:
            return CardCode.TOO_MANY_EVENTS
    night = CardNight(
        day=evening + timedelta(days=1), began_at=began, uses=uses,
        events=tuple(NightEvent(EventKind(kind), at, length) for at, kind, length in sorted(events)),
        whole=whole, machine=machine,
        clock=ClockFacts(noon, tuple(start for start, _, _ in timed), tuple(start for start, _, _ in used),
                         tuple(start for start, _ in notes)))
    return night if _fits(night) else replace(night, whole=False)


def _fits(night: CardNight) -> bool:
    """Every use has its event file, and every event lies in a use."""
    beside = all(any(abs((use - file).total_seconds()) <= EVENT_FILE_NEAR_S
                     for file in night.clock.event_files) for use in night.clock.uses)
    return beside and not night.has_events_outside


def _moment(name: str) -> datetime | None:
    try:
        return datetime(int(name[:4]), int(name[4:6]), int(name[6:8]),
                        int(name[9:11]), int(name[11:13]), int(name[13:]))
    except ValueError:
        return None


def _open(entry: os.DirEntry[str], start: datetime, noon: datetime) -> EdfFile:
    if not entry.is_file(follow_symlinks=False):
        raise CardError(CardCode.NOT_A_FILE)
    # The folder says which night it is. A start on either of its two dates is taken; whether it also lies
    # between the two noons is one of the checks.
    if not timedelta(hours=-12) <= start - noon < timedelta(hours=36):
        raise CardError(CardCode.START_OUTSIDE_THE_NIGHT)
    edf = read_edf(Path(entry.path))
    if edf.header.start != start:
        raise CardError(CardCode.START_NOT_AS_NAMED)
    return edf


_RATE = re.compile(r".*\.([0-9]{1,5})(ms|s)")


def _length(edf: EdfFile) -> float:
    """How long a recording is: its whole records, however many the header says there are. The header's length
    of a record must be what its signals' names say ("Flow.40ms": a sample every 40 ms)."""
    each = edf.header.record_seconds
    own = [float(match[1]) / (1000 if match[2] == "ms" else 1) * signal.samples_per_record
           for signal in edf.header.signals if (match := _RATE.fullmatch(signal.label)) is not None]
    if not own or each <= 0 or any(abs(seconds - each) > 1e-6 * each for seconds in own):
        raise CardError(CardCode.RECORD_LENGTH_ODD)
    if edf.records * each > MAX_USE_S:
        raise CardError(CardCode.IMPOSSIBLE_LENGTH)
    return edf.records * each


def _by_recording(files: list[_File]) -> list[dict[str, _File]]:
    """The files of one recording start within some seconds of each other, and there is one of each kind."""
    groups: list[dict[str, _File]] = []
    first = datetime.min
    for file in sorted(files, key=lambda one: (one.start, _LENGTH_KINDS.index(one.kind))):
        if not groups or file.kind in groups[-1] or (file.start - first).total_seconds() > _SAME_USE_S:
            groups.append({})
            first = file.start
        groups[-1][file.kind] = file
    return groups


def _recording(files: dict[str, _File]) -> tuple[datetime, float | None, bool]:
    """Its start, how long it is (None: no file says it) and whether a whole file says so. When every file is
    cut off, the longest one."""
    in_order = [files[kind] for kind in _LENGTH_KINDS if kind in files]
    start = in_order[0].start
    for file in in_order:
        if file.seconds is not None and not file.cut_off:
            return start, file.seconds, True
    known = [file.seconds for file in in_order if file.seconds is not None]
    return start, max(known, default=None), False


def _moments(starts: list[tuple[datetime, float]], home: tzinfo) -> list[tuple[datetime, datetime, float]]:
    """(the clock's start, the moment in UTC, seconds) of each, in the clock's order."""
    found = _by_the_clock_of(home, starts)
    if _at_once(found):
        before = starts[0][0].replace(tzinfo=home, fold=0).utcoffset()  # the zone's as the night began
        not_put_forward = found if before is None else _by_the_clock_of(timezone(before), starts)
        if not _at_once(not_put_forward):
            return not_put_forward
    return found


def _at_once(timed: list[tuple[datetime, datetime, float]]) -> bool:
    """More than a minute of two recordings at once: that can't be."""
    used = [(moment, seconds) for _, moment, seconds in timed if round(seconds) > 0]
    return overlap([((moment - used[0][0]).total_seconds(), seconds) for moment, seconds in used])


def overlap(uses: Iterable[tuple[float, float]]) -> bool:
    """More than a minute of two uses at once. Each use: when it starts and how long it is, in seconds."""
    until: float | None = None
    for start, length in sorted(uses):
        if until is not None and until - start > OVERLAP_S:
            return True
        until = start + length if until is None else max(until, start + length)
    return False


def _by_the_clock_of(home: tzinfo, starts: list[tuple[datetime, float]]
                     ) -> list[tuple[datetime, datetime, float]]:
    out: list[tuple[datetime, datetime, float]] = []
    busy_until: datetime | None = None
    for start, seconds in starts:
        moment = start.replace(tzinfo=home, fold=0).astimezone(UTC)
        later = start.replace(tzinfo=home, fold=1).astimezone(UTC)
        # ``later`` is after ``moment`` only in the hour that comes twice.
        if busy_until is not None and later > moment and moment < busy_until - timedelta(minutes=1):
            moment = later
        if seconds > 0:
            busy_until = max(busy_until or moment, moment + timedelta(seconds=seconds))
        out.append((start, moment, seconds))
    return out


def _read_events(edf: EdfFile, offset: float, events: set[tuple[int, str, int]],
                 reading: CardReading) -> bool:
    """Add the events of one file; whether it was read whole and held nothing odd."""
    found = edf.notes()
    problems: set[CardCode] = set()
    if found.cut or edf.length is DataLength.SHORTER:
        problems.add(CardCode.CUT_OFF)
    if found.malformed:
        problems.add(CardCode.NOTES_ODD)
    for note in found.notes:
        text = note.text.strip().casefold()
        kind = _EVENT_TEXTS.get(text)
        if kind is None:
            if text not in _NO_EVENT:
                problems.add(CardCode.EVENT_TEXT_NOT_KNOWN)
        elif note.duration_s is None or note.duration_s > MAX_EVENT_S or not 0 <= note.onset_s <= MAX_USE_S:
            problems.add(CardCode.EVENT_ODD)
        elif len(events) <= MAX_EVENTS:
            events.add((round(offset + note.onset_s), kind.value, round(note.duration_s)))
    for problem in problems:
        reading.files_cut_short[problem] += 1
    return not problems


# ------------------------------------------------------------------ the machine's own summary

EPOCH = date(1970, 1, 1)
_DATE, _DURATION, _MASK_ON, _PER_HOUR = "Date", "Duration", "MaskOn", "AHI"
_LEAK_MEDIAN, _LEAK_95 = "Leak.50", "Leak.95"
KIND_LABELS = {EventKind.OBSTRUCTIVE_APNEA: "OAI", EventKind.CENTRAL_APNEA: "CAI", EventKind.APNEA: "UAI",
               EventKind.HYPOPNEA: "HI", EventKind.AROUSAL: "RIN"}
# Every signal of STR.edf that is looked at. The settings ("S. ...") and the pressures are not among them.
_NUMBERS = (_DATE, _DURATION, _MASK_ON, _PER_HOUR, _LEAK_MEDIAN, _LEAK_95, *KIND_LABELS.values())
_LEAK_TO_L_MIN = {"l/s": 60.0, "l/min": 1.0}


def _read_summary(top: list[os.DirEntry[str]], evenings: Iterable[date], reading: CardReading
                  ) -> dict[date, MachineDay]:
    """The machine's numbers for the days in ``evenings``. Of a day found twice, the longer."""
    entry = next((one for one in top if one.name.upper() == "STR.EDF" and one.is_file(follow_symlinks=False)),
                 None)
    if entry is None:
        reading.summary_problem = CardCode.NO_SUMMARY.value
        return {}
    try:
        return _summary_days(read_edf(Path(entry.path)), frozenset(evenings), reading)
    except (EdfError, CardError) as error:
        reading.summary_problem = error.code.value
        return {}


def _summary_days(edf: EdfFile, wanted: frozenset[date], reading: CardReading) -> dict[date, MachineDay]:
    signals = edf.header.signals
    places: dict[str, int] = {}
    for index, signal in enumerate(signals):
        if signal.label in _NUMBERS and signal.can_be_scaled and \
                1 <= signal.samples_per_record <= _MAX_IN_A_DAY:
            places.setdefault(signal.label, index)
    if _DATE not in places or _DURATION not in places:
        raise CardError(CardCode.SUMMARY_SIGNAL_MISSING)
    if edf.records > MAX_SUMMARY_DAYS:
        raise CardError(CardCode.TOO_MANY_DAYS)
    first = edf.header.start.date() if edf.header.start is not None else None
    out: dict[date, MachineDay] = {}
    place = -1
    for block in edf.blocks(list(places.values())):
        columns = {label: _scaled(signals[index], block[number])
                   for number, (label, index) in enumerate(places.items())}
        for row in range(len(block[0])):
            place += 1
            reading.summary_days += 1
            evening = _date_of(float(columns[_DATE][row][0]))
            if evening is None:
                continue
            reading.summary_days_dated += 1
            reading.summary_days_in_place += first is not None and evening - first == timedelta(days=place)
            if evening not in wanted:
                continue
            day = _machine_day({label: values[row] for label, values in columns.items()},
                               {label: signals[index].unit for label, index in places.items()})
            known = out.get(evening)
            if known is None or (day.use_min or 0) > (known.use_min or 0):
                out[evening] = day
    return out


def _scaled(signal: EdfSignal, stored: npt.NDArray[np.int16]) -> npt.NDArray[np.float64]:
    assert signal.physical_min is not None  # can_be_scaled
    assert signal.physical_max is not None
    assert signal.digital_min is not None
    assert signal.digital_max is not None
    step = (signal.physical_max - signal.physical_min) / (signal.digital_max - signal.digital_min)
    above: npt.NDArray[np.float64] = stored.astype(np.float64) - signal.digital_min
    return above * step + signal.physical_min


def _date_of(days: float) -> date | None:
    if not 0 <= days <= 100_000 or abs(days - round(days)) > 0.01:
        return None
    found = EPOCH + timedelta(days=round(days))
    return found if FIRST_YEAR <= found.year <= LAST_YEAR else None


def _machine_day(values: Mapping[str, npt.NDArray[np.float64]], units: Mapping[str, str]) -> MachineDay:
    def number(label: str, most: float, times: float = 1.0) -> float | None:
        if label not in values:
            return None
        value = float(values[label][0]) * times
        return value if 0 <= value <= most else None

    def leak(label: str) -> float | None:
        times = _LEAK_TO_L_MIN.get(units.get(label, "").casefold())
        value = None if times is None else number(label, MAX_LEAK_L_MIN, times)
        return None if value is None else round(value, 1)

    def per_hour(label: str) -> float | None:
        value = number(label, MAX_PER_HOUR)
        return None if value is None else round(value, 2)

    minutes = number(_DURATION, DAY_MIN + 60)
    by_kind = {kind: value for kind, label in KIND_LABELS.items() if (value := per_hour(label)) is not None}
    return MachineDay(
        use_min=None if minutes is None else round(minutes), events_per_hour=per_hour(_PER_HOUR),
        leak_median=leak(_LEAK_MEDIAN), leak_95=leak(_LEAK_95), by_kind=by_kind,
        mask_on_min=_mask_on(values.get(_MASK_ON)))


def _mask_on(values: npt.NDArray[np.float64] | None) -> tuple[int, ...]:
    """The minutes the mask went on. The places that are not used hold a filler: nothing below 0 or after the
    day's end is a time, nor is a time again that is not after the one before it."""
    out: list[int] = []
    for value in () if values is None else values.tolist():
        minute = round(value)
        if 0 <= minute <= DAY_MIN and (not out or minute > out[-1]):
            out.append(minute)
    return tuple(out)
