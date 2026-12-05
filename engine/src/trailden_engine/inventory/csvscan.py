"""Looking at a CSV file without showing a value from it.

What is reported: how many rows, how many columns, the delimiter, an encoding guess, and the first row only
when it is confirmed to be a header (see ``confirm_header``). Everything else about the cells stays unseen.

The header rule prefers masking. The first row is shown as column names only when ALL of this holds:

1. there are at least two data rows below it, and the first two rows have the same number of cells;
2. every cell is name-shaped: 1 to 48 characters, starting with a letter (any alphabet, accents too), then
   letters, spaces and ``_ - . / ( ) % : ' & +`` only, at most five words; no digit and no ``@`` (an empty
   cell is allowed, at least one cell is not empty);
3. at least 80 % of the data rows (of the first 200) have that same number of cells;
4. the data below looks like data, column by column: in the columns that have any value, at least half have
   digits in at least 60 % of their cells (dates, ids, numbers). A first row of words over columns of words
   fails this; so does a list of names with a number in one column.

Anything else shows each cell only as ``<cell, N chars>``, and the report says which rule failed, in fixed
words: ``too_few_rows``, ``row_widths_differ``, ``cells_not_names`` (with how many of how many cells) and
``data_not_numeric``. What can still pass: a table with no header at all whose first row is made of words and
whose other rows have digits in most columns.

``lenient`` (the ``--lenient-headers`` flag, off by default) changes only rule 2: the header is confirmed
when at least 90 % of its filled cells are name-shaped, and each cell that is not is shown as
``<cell, N chars>`` while the others are shown. The other three rules stay. It is for a real header with a
few odd cells (a long one, or one with a digit) that the strict rule would hide whole. A first row like
``Name,5,300`` still fails it.
"""

from __future__ import annotations

import codecs
import csv
import io
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import BinaryIO

from trailden_engine.inventory.skip import ScanSkip

csv.field_size_limit(1 << 20)

HEAD_BYTES = 256 * 1024
SAMPLE_ROWS = 200
MAX_SHOWN_CELLS = 200
_CANDIDATES = {",": "comma", ";": "semicolon", "\t": "tab", "|": "pipe"}
_NAME_CELL = re.compile(r"[^\W\d_](?:[^\W\d_]|[ _\-./()%:'\u2019&+])*")


@dataclass(frozen=True)
class HeaderVerdict:
    confirmed: bool
    failed: tuple[str, ...]  # fixed words: the rules that were not met
    cells: int  # cells in the first row
    cells_not_names: int  # filled cells that are not name-shaped


@dataclass(frozen=True)
class CsvShape:
    rows: int
    columns: int  # the most common width
    widths: int  # how many different widths there are (1 = every row is as wide as the others)
    delimiter: str  # a fixed word
    encoding: str  # a fixed phrase
    header_confirmed: bool
    header: tuple[str, ...]  # the names if confirmed, else "<cell, N chars>" for each cell (first 200)
    header_failed: tuple[str, ...]
    header_cells: int
    header_cells_not_names: int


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


def _name_shaped(cell: str) -> bool:
    text = cell.strip()
    return 0 < len(text) <= 48 and text.count(" ") <= 4 and _NAME_CELL.fullmatch(text) is not None


def _has_digit(text: str) -> bool:
    return any(character.isdigit() for character in text)


def judge_header(rows: list[list[str]], lenient: bool = False) -> HeaderVerdict:
    """Whether the first row can be shown as column names, and which rules it did not meet (see the module
    docstring for the rules)."""
    width = len(rows[0]) if rows else 0
    cells = [cell.strip() for cell in rows[0]] if rows else []
    filled = [cell for cell in cells if cell]
    bad = sum(not _name_shaped(cell) for cell in filled)
    if len(rows) < 3 or width == 0:
        return HeaderVerdict(False, ("too_few_rows",), width, bad)
    data = rows[1:SAMPLE_ROWS + 1]
    failed: list[str] = []
    if len(rows[1]) != width or sum(len(row) == width for row in data) * 10 < len(data) * 8:
        failed.append("row_widths_differ")
    names_ok = bool(filled) and (bad * 10 <= len(filled) if lenient else bad == 0)
    if not names_ok:
        failed.append("cells_not_names")
    active = numeric = 0
    for column in range(width):
        values = [row[column].strip() for row in data if column < len(row) and row[column].strip()]
        if not values:
            continue
        active += 1
        if sum(_has_digit(value) for value in values) * 10 >= len(values) * 6:
            numeric += 1
    if not (numeric >= 1 and numeric * 2 >= active):
        failed.append("data_not_numeric")
    return HeaderVerdict(not failed, tuple(failed), width, bad)


def scan_csv(opener: Callable[[], BinaryIO], *, lenient: bool = False) -> CsvShape:
    """Look at one CSV file. ``opener`` gives a fresh byte stream each time (a .gz is read gunzipped)."""
    with opener() as stream:
        head = stream.read(HEAD_BYTES)
    if not head.strip():
        raise ScanSkip("csv_empty")
    encoding, codec = guess_encoding(head)
    delimiter = guess_delimiter(head.decode(codec, errors="replace"))
    rows = 0
    widths: Counter[int] = Counter()
    sample: list[list[str]] = []
    try:
        with opener() as stream:
            text = io.TextIOWrapper(stream, encoding=codec, errors="replace", newline="")
            for row in csv.reader(text, delimiter=delimiter):
                if not row:
                    continue
                rows += 1
                widths[len(row)] += 1
                if len(sample) < SAMPLE_ROWS + 1:
                    sample.append(row)
    except csv.Error as exc:
        raise ScanSkip("csv_unreadable") from exc
    if rows == 0:
        raise ScanSkip("csv_empty")
    width = widths.most_common(1)[0][0]
    verdict = judge_header(sample, lenient)
    cells = [cell.strip() for cell in sample[0]]
    shown = tuple(_shown_cell(cell, verdict.confirmed) for cell in cells[:MAX_SHOWN_CELLS])
    return CsvShape(rows=rows, columns=width, widths=len(widths), delimiter=_CANDIDATES[delimiter],
                    encoding=encoding, header_confirmed=verdict.confirmed, header=shown,
                    header_failed=verdict.failed, header_cells=verdict.cells,
                    header_cells_not_names=verdict.cells_not_names)


def _shown_cell(cell: str, confirmed: bool) -> str:
    if confirmed and not cell:
        return "<empty>"
    if confirmed and _name_shaped(cell):
        return cell
    return f"<cell, {len(cell)} chars>"
