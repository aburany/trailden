"""Looking at a CSV file without showing a value from it.

What is reported: how many rows, how many columns, the delimiter, an encoding guess, and the first row only
when it is confirmed to be a header (see ``judge_header``), and then only the cells made of generic column
words (``vocabulary.is_generic_cell``). Everything else about the cells stays unseen.

A first row can be a row of data that only looks like a header (a list of names, a pivot table, gear), so
shape alone never decides what is shown. Two things have to hold, and the second is the one that protects:

1. The first row is confirmed as a header, by structure. All of this must hold:
   - there are at least two data rows below it, and the first two rows have the same number of cells;
   - at least 80 % of the data rows (of the first 200) have that many cells;
   - at least 60 % of the filled cells of the first row are generic column words, shown as they are (so a row
     of names is not a header, however it is shaped; nor is a row of weak words alone, such as ``Time``), and
     at least one is;
   - the data below looks like data, column by column: among the columns that have any value, at least half
     have digits in at least 60 % of their cells (dates, ids, numbers). A first row of words over columns of
     words fails this; so does a list of names with a number in only one column.
2. Each cell of a confirmed header is shown only if it is generic itself (``vocabulary.is_generic_cell``:
   every word is a column word, and every weak word has a strong one beside it). Every other cell, and every
   cell of a row that is not confirmed, shows as ``<cell 4-8 chars>``: a length bucket (1-3, 4-8, 9-16, 17-32,
   33+), never the exact length.

A first row that fails the structure says which rules it did not meet, in fixed words: ``too_few_rows``,
``row_widths_differ``, ``few_generic_words`` (with how many of how many cells are not generic) and
``data_not_numeric``. What can still be shown: a first row made only of generic column words over rows that
hold digits, also when it is data (a pivot table of gear made of list words, ``Month,Commute,Dirt Bike``; a
table with no header whose first row is ``Long Run``): see "What still passes" in engine/README.md. The words
are English: a column in another language shows as ``<cell ...>``.

Reading is bounded: a line longer than ``MAX_LINE_CHARS``, or a row (its lines together) longer than
``MAX_ROW_CHARS``, makes the file unreadable (``csv_unreadable``), and only the first ``MAX_CELLS`` cells of
each of the first ``SAMPLE_ROWS`` rows are kept.
"""

from __future__ import annotations

import codecs
import csv
import io
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import BinaryIO

from trailden_engine.inventory.skip import ScanSkip
from trailden_engine.inventory.vocabulary import is_generic_cell

csv.field_size_limit(1 << 20)

HEAD_BYTES = 256 * 1024
SAMPLE_ROWS = 200
MAX_SHOWN_CELLS = 200
MAX_CELLS = 400  # cells kept of a sampled row; its real width is counted apart
MAX_LINE_CHARS = 1 << 20  # a longer line is not a table row we will read
# One row may run over many lines (quoted cells with line breaks), and csv.reader holds a row whole until it
# ends. 4 MiB is four of the longest lines we read; a real row, even with long notes in it, is some KB. A row
# this long costs at most about 100 MB as Python strings (a million cells of two characters).
MAX_ROW_CHARS = 4 << 20
_CANDIDATES = {",": "comma", ";": "semicolon", "\t": "tab", "|": "pipe"}
_BUCKETS = ((3, "1-3"), (8, "4-8"), (16, "9-16"), (32, "17-32"))


@dataclass(frozen=True)
class HeaderVerdict:
    confirmed: bool
    failed: tuple[str, ...]  # fixed words: the rules that were not met
    cells: int  # cells in the first row
    cells_not_generic: int  # filled cells that are not generic column words


@dataclass(frozen=True)
class CsvShape:
    rows: int
    columns: int  # the most common width
    widths: int  # how many different widths there are (1 = every row is as wide as the others)
    delimiter: str  # a fixed word
    encoding: str  # a fixed phrase
    header_confirmed: bool
    header: tuple[str, ...]  # generic names if confirmed, else "<cell 4-8 chars>" for each cell (first 200)
    header_failed: tuple[str, ...]
    header_cells: int
    header_cells_not_generic: int


@dataclass(frozen=True)
class SampledRow:
    width: int  # the real number of cells
    cells: list[str]  # the first MAX_CELLS of them


def guess_encoding(head: bytes) -> tuple[str, str]:
    """(a fixed phrase for the report, the codec to read the file with)."""
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8 with BOM", "utf-8-sig"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16", "utf-16"
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        decoder.decode(head, final=False)  # a cut-off character at the end is not an error
    except UnicodeDecodeError:
        return "not utf-8 (read as windows-1252)", "cp1252"
    return ("ascii" if head.isascii() else "utf-8"), "utf-8"


def guess_delimiter(text: str) -> str:
    lines = text.splitlines()[:40]
    best, best_score = ",", (-1, -1)
    for candidate in _CANDIDATES:
        try:
            widths = [len(row) for row in csv.reader(lines, delimiter=candidate) if row]
        except csv.Error:
            continue
        if not widths:
            continue
        mode, count = Counter(widths).most_common(1)[0]
        score = (count if mode >= 2 else 0, mode)
        if score > best_score:
            best, best_score = candidate, score
    return best if best_score[0] > 0 else ","


def _has_digit(text: str) -> bool:
    return any(character.isnumeric() for character in text)  # also fractions and circled digits


def bucket(length: int) -> str:
    """A length as one of a few ranges: the exact length of a cell can be a value (a name's, a date's)."""
    for upper, label in _BUCKETS:
        if length <= upper:
            return label
    return "33+"


def judge_header(rows: list[SampledRow]) -> HeaderVerdict:
    """Whether the first row can be shown as column names, and which rules it did not meet (see the module
    docstring for the rules)."""
    width = rows[0].width if rows else 0
    cells = [cell.strip() for cell in rows[0].cells] if rows else []
    filled = [cell for cell in cells if cell]
    not_generic = sum(not is_generic_cell(cell) for cell in filled)
    if len(rows) < 3 or width == 0:
        return HeaderVerdict(False, ("too_few_rows",), width, not_generic)
    data = rows[1:SAMPLE_ROWS + 1]
    failed: list[str] = []
    if rows[1].width != width or sum(row.width == width for row in data) * 10 < len(data) * 8:
        failed.append("row_widths_differ")
    generic = len(filled) - not_generic
    if not (generic >= 1 and generic * 10 >= len(filled) * 6):
        failed.append("few_generic_words")
    active = numeric = 0
    for column in range(min(width, MAX_CELLS)):
        values = [cell for row in data if column < len(row.cells) and (cell := row.cells[column].strip())]
        if not values:
            continue
        active += 1
        if sum(_has_digit(value) for value in values) * 10 >= len(values) * 6:
            numeric += 1
    if not (numeric >= 1 and numeric * 2 >= active):
        failed.append("data_not_numeric")
    return HeaderVerdict(not failed, tuple(failed), width, not_generic)


class _RowLength:
    """Characters read since the last row csv.reader gave back: the row it is still putting together."""

    def __init__(self) -> None:
        self.chars = 0


def _lines(text: io.TextIOBase, row: _RowLength) -> Iterator[str]:
    """The lines of a text, none longer than ``MAX_LINE_CHARS``, and no row longer than ``MAX_ROW_CHARS``
    (a file with one enormous line, or one row that never ends, is refused before it is held in memory
    whole). The caller sets ``row.chars`` back to 0 each time it gets a row: csv.reader asks for a line only
    while a row is open."""
    while True:
        line = text.readline(MAX_LINE_CHARS + 1)
        if not line:
            return
        row.chars += len(line)
        if len(line) > MAX_LINE_CHARS or row.chars > MAX_ROW_CHARS:
            raise ScanSkip("csv_unreadable")
        yield line


def scan_csv(opener: Callable[[], BinaryIO]) -> CsvShape:
    """Look at one CSV file. ``opener`` gives a fresh byte stream each time (a .gz is read gunzipped)."""
    with opener() as stream:
        head = stream.read(HEAD_BYTES)
    if not head.strip():
        raise ScanSkip("csv_empty")
    encoding, codec = guess_encoding(head)
    delimiter = guess_delimiter(head.decode(codec, errors="replace"))
    rows = 0
    widths: Counter[int] = Counter()
    sample: list[SampledRow] = []
    try:
        with opener() as stream:
            text = io.TextIOWrapper(stream, encoding=codec, errors="replace", newline="")
            length = _RowLength()
            for row in csv.reader(_lines(text, length), delimiter=delimiter):
                length.chars = 0
                if not row:
                    continue
                rows += 1
                widths[len(row)] += 1
                if len(sample) < SAMPLE_ROWS + 1:
                    sample.append(SampledRow(len(row), row[:MAX_CELLS]))
    except csv.Error as exc:
        raise ScanSkip("csv_unreadable") from exc
    if rows == 0:
        raise ScanSkip("csv_empty")
    width = widths.most_common(1)[0][0]
    verdict = judge_header(sample)
    cells = [cell.strip() for cell in sample[0].cells]
    shown = tuple(_shown_cell(cell, verdict.confirmed) for cell in cells[:MAX_SHOWN_CELLS])
    return CsvShape(rows=rows, columns=width, widths=len(widths), delimiter=_CANDIDATES[delimiter],
                    encoding=encoding, header_confirmed=verdict.confirmed, header=shown,
                    header_failed=verdict.failed, header_cells=verdict.cells,
                    header_cells_not_generic=verdict.cells_not_generic)


def _shown_cell(cell: str, confirmed: bool) -> str:
    if not cell:
        return "<empty>"
    if confirmed and is_generic_cell(cell):
        return cell
    return f"<cell {bucket(len(cell))} chars>"
