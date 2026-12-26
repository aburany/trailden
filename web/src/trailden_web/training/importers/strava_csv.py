"""Reading Strava's ``activities.csv``: its header, strictly by name, with the place of each column checked,
and what the importer needs from each row.

**The columns** (``COLUMNS``) are found by their header name. Five names come twice (``Elapsed Time``,
``Distance``, ``Max Heart Rate``, ``Relative Effort``, ``Commute``); which copy is which is recalled from
Strava's export, and the dry run checks it on the data (``pair_outcome``):

- the first copies (columns 6 to 10) belong to the block at the start of a row, the same values the activity
  list shows: elapsed time in whole seconds, distance in kilometres (or miles: the unit is recalled to follow
  the athlete's setting, so the check accepts both and counts which), the maximum heart rate and the Relative
  Effort as whole numbers, Commute as ``true``/``false``;
- the second copies (16, 18, 31, 38, 51) belong to the detailed block: seconds, **metres**, beats per minute
  and the effort as decimals, Commute as ``0.0``/``1.0`` (recalled; the dry run counts the shapes).

Ákos' export (dry run, 9 Dec) confirmed the second Distance (18) is metres, and showed the first (7) mixing
units: kilometres, metres, and numbers written with a comma (swims in metres with a thousands separator).
So a workout without a file (part 2) takes its distance from 18 only, never from 7; its times from 16 (6 only
when 16 is missing) and Moving Time (17, where the inventory showed it); its climbing from Elevation Gain (21,
the same detailed block, in metres: its place and unit are recalled, never shown, so a moved one stops the
real mode like any other). Each number is read by ``entered_number``: a plain decimal in its range, else a
code.

Each column read has the place (one-based) Ákos' export has it in (inventory, 8 Dec). A column at another
place is ``moved``: the dry run says so, and the real import refuses to run (``HeaderCheck.usable_for_real``).

**Activity Date** is UTC, written in US English: ``Jul 15, 2031, 6:00:00 AM`` (recalled; newer locale data
puts a narrow no-break space before ``AM``, so that is taken too and counted apart). ``2031-07-15 06:00:00``
is also taken (recalled from older exports, less sure). Any other shape is a code (``DateCode``), never a
guess.

Nothing here ever prints or logs a cell: a refusal is a fixed code (``CsvRefused``).
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from trailden_web.training.codes import FIRST_YEAR, LAST_YEAR

MAX_CSV_BYTES = 64 * 1024 * 1024  # about 1 KB a row: 64,000 rows
MAX_FIELD_BYTES = 4 * 1024 * 1024  # one cell (a description can be long); the inventory's row cap
NARROW_NO_BREAK_SPACE = chr(0x202F)
BYTE_ORDER_MARK = chr(0xFEFF)  # a file saved as "UTF-8 with BOM" starts its first cell with it


class CsvRefused(Exception):
    """The file can't be read as Strava's activities.csv. ``code`` is a fixed word."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Column:
    key: str  # our own fixed word for it
    name: str  # Strava's header name
    copy: int  # 1: the first column of that name; 2: the second
    place: int  # one-based, as in Ákos' export


COLUMNS: tuple[Column, ...] = (
    Column("activity_id", "Activity ID", 1, 1),
    Column("date", "Activity Date", 1, 2),
    Column("name", "Activity Name", 1, 3),
    Column("type", "Activity Type", 1, 4),
    Column("elapsed_time_1", "Elapsed Time", 1, 6),
    Column("distance_1", "Distance", 1, 7),
    Column("max_heart_rate_1", "Max Heart Rate", 1, 8),
    Column("relative_effort_1", "Relative Effort", 1, 9),
    Column("commute_1", "Commute", 1, 10),
    Column("filename", "Filename", 1, 13),
    Column("elapsed_time_2", "Elapsed Time", 2, 16),
    Column("moving_time", "Moving Time", 1, 17),
    Column("distance_2", "Distance", 2, 18),
    Column("elevation_gain", "Elevation Gain", 1, 21),
    Column("max_heart_rate_2", "Max Heart Rate", 2, 31),
    Column("relative_effort_2", "Relative Effort", 2, 38),
    Column("perceived_exertion", "Perceived Exertion", 1, 44),
    Column("commute_2", "Commute", 2, 51),
)
# The repeated names, and the pairs the dry run compares (our key for the pair: first copy, second copy).
PAIRS: tuple[tuple[str, str, str], ...] = (
    ("elapsed_time", "elapsed_time_1", "elapsed_time_2"),
    ("distance", "distance_1", "distance_2"),
    ("max_heart_rate", "max_heart_rate_1", "max_heart_rate_2"),
    ("relative_effort", "relative_effort_1", "relative_effort_2"),
    ("commute", "commute_1", "commute_2"),
)
_EXPECTED_COUNT = {column.name: max(c.copy for c in COLUMNS if c.name == column.name) for column in COLUMNS}


@dataclass(frozen=True)
class HeaderCheck:
    width: int
    places: dict[str, int | None]  # key -> one-based place found (None: missing)
    moved: tuple[str, ...]  # keys found at another place
    missing: tuple[str, ...]  # keys not found
    # Names read that the header has another number of times than expected (by the key of their first copy).
    count_unexpected: tuple[str, ...]

    @property
    def usable(self) -> bool:
        """Enough to read rows at all: every column was found."""
        return not self.missing

    @property
    def usable_for_real(self) -> bool:
        """The real import runs only on the layout it was built for."""
        return not self.missing and not self.moved and not self.count_unexpected


def check_header(header: list[str]) -> HeaderCheck:
    cells = list(header)
    if cells:
        cells[0] = cells[0].removeprefix(BYTE_ORDER_MARK)
    places: dict[str, int | None] = {}
    for column in COLUMNS:
        found = [index + 1 for index, cell in enumerate(cells) if cell == column.name]
        places[column.key] = found[column.copy - 1] if len(found) >= column.copy else None
    moved = tuple(c.key for c in COLUMNS if places[c.key] is not None and places[c.key] != c.place)
    missing = tuple(c.key for c in COLUMNS if places[c.key] is None)
    unexpected = tuple(c.key for c in COLUMNS if c.copy == 1
                       and sum(cell == c.name for cell in cells) != _EXPECTED_COUNT[c.name])
    return HeaderCheck(len(cells), places, moved, missing, unexpected)


@dataclass(frozen=True)
class ActivitiesCsv:
    header: HeaderCheck
    rows: list[dict[str, str]]  # the columns read, by key, of every row of the right width
    misshaped: int  # rows with another number of cells than the header
    blank: int  # empty lines


def _read_capped(path: Path) -> bytes:
    try:
        if path.is_symlink() or not path.is_file():
            raise CsvRefused("csv_missing")
        if path.stat().st_size > MAX_CSV_BYTES:
            raise CsvRefused("csv_too_large")
        with path.open("rb") as handle:
            raw = handle.read(MAX_CSV_BYTES + 1)
    except OSError as exc:
        raise CsvRefused("csv_unreadable") from exc
    if len(raw) > MAX_CSV_BYTES:
        raise CsvRefused("csv_too_large")
    return raw


def _decoded(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CsvRefused("csv_not_utf8") from exc


def read_activities(path: Path) -> ActivitiesCsv:
    """Read the file (UTF-8, comma). Raises ``CsvRefused``: ``csv_missing``, ``csv_too_large``,
    ``csv_unreadable``, ``csv_not_utf8``, ``csv_damaged``, ``csv_empty``, ``header_not_recognised`` (none of
    the columns read is in the first row)."""
    text = _decoded(_read_capped(path))
    previous = csv.field_size_limit()
    csv.field_size_limit(MAX_FIELD_BYTES)
    try:
        reader = csv.reader(io.StringIO(text, newline=""))
        header = next(reader, None)
        if not header:
            raise CsvRefused("csv_empty")
        check = check_header(header)
        if len(check.missing) == len(COLUMNS):
            raise CsvRefused("header_not_recognised")
        rows: list[dict[str, str]] = []
        misshaped = blank = 0
        for cells in reader:
            if not cells:
                blank += 1
            elif len(cells) != check.width:
                misshaped += 1
            else:
                rows.append({key: cells[place - 1] for key, place in check.places.items()
                             if place is not None})
    except csv.Error as exc:
        raise CsvRefused("csv_damaged") from exc
    finally:
        csv.field_size_limit(previous)
    return ActivitiesCsv(check, rows, misshaped, blank)


def count_rows(path: Path) -> int:
    """The data rows of another CSV of the export (routes.csv): rows after the first one, blank lines not
    counted. Raises ``CsvRefused`` as ``read_activities`` does."""
    raw = _read_capped(path)
    previous = csv.field_size_limit()
    csv.field_size_limit(MAX_FIELD_BYTES)
    try:
        rows = sum(1 for cells in csv.reader(io.StringIO(_decoded(raw), newline="")) if cells)
    except csv.Error as exc:
        raise CsvRefused("csv_damaged") from exc
    finally:
        csv.field_size_limit(previous)
    return max(rows - 1, 0)


# ------------------------------------------------------------------ Activity ID

_ID = re.compile(r"[1-9][0-9]{0,19}")


def valid_id(text: str) -> bool:
    """Strava's activity ids are whole numbers; the importer takes nothing else as one."""
    return _ID.fullmatch(text) is not None


# ------------------------------------------------------------------ Activity Date


class DateCode(StrEnum):
    ENGLISH = "english"  # Jul 15, 2031, 6:00:00 AM
    ENGLISH_NARROW_SPACE = "english_narrow_space"  # the same with a narrow no-break space before AM/PM
    ISO = "iso"  # 2031-07-15 06:00:00
    MISSING = "missing"
    UNKNOWN_SHAPE = "unknown_shape"
    INVALID = "invalid"  # the shape, but not a real time (Feb 30, 13 PM)


_MONTHS = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6, "Jul": 7, "Aug": 8, "Sep": 9,
           "Sept": 9, "Oct": 10, "Nov": 11, "Dec": 12}
_ENGLISH = re.compile("(" + "|".join(_MONTHS) + ") ([0-9]{1,2}), ([0-9]{4}), "
                      "([0-9]{1,2}):([0-9]{2}):([0-9]{2})( |" + NARROW_NO_BREAK_SPACE + ")(AM|PM)")
_ISO = re.compile("([0-9]{4})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})")


def parse_date(text: str) -> tuple[DateCode, datetime | None]:
    """The shape of an Activity Date, and the instant (UTC) when it is one."""
    if not text:
        return DateCode.MISSING, None
    english = _ENGLISH.fullmatch(text)
    if english is not None:
        month, day, year, hour, minute, second, space, half = english.groups()
        hours = int(hour)
        if not 1 <= hours <= 12:
            return DateCode.INVALID, None
        hours = hours % 12 + (12 if half == "PM" else 0)
        moment = _moment(int(year), _MONTHS[month], int(day), hours, int(minute), int(second))
        if moment is None:
            return DateCode.INVALID, None
        return (DateCode.ENGLISH if space == " " else DateCode.ENGLISH_NARROW_SPACE), moment
    iso = _ISO.fullmatch(text)
    if iso is not None:
        moment = _moment(*(int(part) for part in iso.groups()))
        return (DateCode.ISO, moment) if moment is not None else (DateCode.INVALID, None)
    return DateCode.UNKNOWN_SHAPE, None


def _moment(year: int, month: int, day: int, hour: int, minute: int, second: int) -> datetime | None:
    if not FIRST_YEAR <= year <= LAST_YEAR:
        return None
    try:
        return datetime(year, month, day, hour, minute, second, tzinfo=UTC)
    except ValueError:
        return None


# ------------------------------------------------------------------ numbers and the repeated columns

_NUMBER = re.compile("-?[0-9]{1,12}([.][0-9]{1,12})?")
_COMMA_NUMBER = re.compile("-?[0-9][0-9.,]{0,24}")  # digits and a comma: only a shape, never a value
METRES_PER_KM = 1000.0
METRES_PER_MILE = 1609.344


def number(text: str) -> float | None:
    """A plain decimal number (no thousands separator, no exponent); None for anything else."""
    if _NUMBER.fullmatch(text) is None:
        return None
    value = float(text)
    return value if math.isfinite(value) else None


class Flag(StrEnum):
    """How a Commute cell is written."""

    TRUE_FALSE = "true_false"
    ZERO_ONE = "zero_one"
    EMPTY = "empty"
    OTHER = "other"


def flag(text: str) -> tuple[Flag, bool | None]:
    lowered = text.strip().lower()
    if not lowered:
        return Flag.EMPTY, None
    if lowered in ("true", "false"):
        return Flag.TRUE_FALSE, lowered == "true"
    value = number(lowered)
    if value in (0.0, 1.0):
        return Flag.ZERO_ONE, value == 1.0
    return Flag.OTHER, None


def _with_comma(text: str) -> bool:
    return "," in text and _COMMA_NUMBER.fullmatch(text) is not None


def pair_outcome(pair: str, first: str, second: str) -> str:
    """Whether the two copies of a repeated column agree: ``agree``, ``disagree``, ``missing`` (either is
    empty), ``unreadable_comma`` (a number written with a comma), ``unreadable`` (not a number or a flag);
    for the distance ``agree_km``, ``agree_miles`` or ``agree_metres`` (the first copy times 1000, 1609.344
    or 1 is the second, which is in metres) or ``both_zero``."""
    if not first.strip() or not second.strip():
        return "missing"
    if pair == "commute":
        (_, one), (_, two) = flag(first), flag(second)
        if one is None or two is None:
            return "unreadable"
        return "agree" if one == two else "disagree"
    one_value, two_value = number(first), number(second)
    if one_value is None or two_value is None:
        # A decimal comma or a thousands separator (a locale's way of writing numbers) is counted apart.
        return "unreadable_comma" if _with_comma(first) or _with_comma(second) else "unreadable"
    if pair == "distance":
        if one_value == 0.0 and two_value == 0.0:
            return "both_zero"
        # The first copy has two decimals: within 0.005 km (or mile) of the truth, and 0.1 % for rounding. The
        # first copy in metres already is counted too.
        units = ((METRES_PER_KM, "agree_km"), (METRES_PER_MILE, "agree_miles"), (1.0, "agree_metres"))
        for unit, word in units:
            if abs(two_value - one_value * unit) <= max(0.005 * unit + 1.0, 0.001 * abs(two_value)):
                return word
        return "disagree"
    tolerance = 1.0 if pair == "elapsed_time" else 0.5  # whole seconds; whole beats or points
    return "agree" if abs(one_value - two_value) <= tolerance else "disagree"


# What a number of a row without a file (part 2) may be: from 0 to these. Over: ``too_large`` (not the
# quirk of a unit, a number that is no time, distance or climb of a workout).
MAX_SECONDS = 14 * 24 * 3600.0  # the engine's longest workout (``trailden_engine.track.MAX_DURATION_S``)
MAX_METRES = 10_000_000.0  # 10,000 km
MAX_CLIMB_METRES = 100_000.0


class NumberCode(StrEnum):
    """How a number of a row without a file read."""

    READ = "read"
    MISSING = "missing"  # an empty cell
    UNREADABLE = "unreadable"  # not a plain decimal number
    UNREADABLE_COMMA = "unreadable_comma"  # written with a comma (a thousands separator, a decimal comma)
    NEGATIVE = "negative"
    TOO_LARGE = "too_large"


def entered_number(text: str, upper: float) -> tuple[NumberCode, float | None]:
    """A number of a row without a file: a plain decimal from 0 to ``upper``, else its code (never a guess:
    "1,500" is not read as 1500)."""
    stripped = text.strip()
    if not stripped:
        return NumberCode.MISSING, None
    value = number(stripped)
    if value is None:
        return (NumberCode.UNREADABLE_COMMA if _with_comma(stripped) else NumberCode.UNREADABLE), None
    if value < 0:
        return NumberCode.NEGATIVE, None
    if value > upper:
        return NumberCode.TOO_LARGE, None
    return NumberCode.READ, value


PERCEIVED_EXERTION_MAX = 10.0


def perceived_exertion(text: str) -> str:
    """``empty``, ``present`` (a number over 0 and at most 10) or ``invalid``."""
    return rating(text)[0]


def rating(text: str) -> tuple[str, float | None]:
    """The Perceived Exertion: ``empty``, ``present`` with its value (a number over 0 and at most 10), or
    ``invalid``."""
    if not text.strip():
        return "empty", None
    value = number(text.strip())
    if value is not None and 0 < value <= PERCEIVED_EXERTION_MAX:
        return "present", value
    return "invalid", None
