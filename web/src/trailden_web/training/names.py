"""The name rule of a workout: one place, for the edit form (``api/schemas.py``) and the importers.

A name is one line of text of at most ``WORKOUT_NAME_MAX`` characters, without control characters, line or
paragraph separators or bidi controls (``WORKOUT_NAME_PATTERN``), stored without white space at its ends and
as ``""`` when nothing in it shows (``name_as_stored``). The edit form refuses a name that breaks the rule
(pydantic checks the length and the pattern); an importer stores no name instead (``checked_source_name``),
and counts why.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

# The longest name a workout may get (the column has no limit; this is the form's): long enough for any real
# name, and for the 7a check's long one. Counted on the text as sent.
WORKOUT_NAME_MAX = 300
# A name is one line of text (review of 7b, S5). Refused anywhere in it, on the text as sent (pydantic's
# ``string_pattern_mismatch``): the control characters (Cc: C0, DEL and C1; a NUL can't even be stored), the
# line and paragraph separators (Zl, Zp), and the bidi controls (the marks ALM, LRM and RLM, the embeddings,
# overrides and isolates: U+202E turns the rest of a line around on a page). Not all of Cf: the zero-width
# joiner of a joined emoji and the tags of a flag must pass. A test derives each group from ``unicodedata``
# and holds the pattern to them over every code point. As code points, so the pattern is plain ASCII.
NAME_REFUSED_RANGES = (
    (0x00, 0x1F), (0x7F, 0x9F),  # Cc
    (0x061C, 0x061C), (0x200E, 0x200F),  # the bidi marks: ALM; LRM and RLM
    (0x2028, 0x2029),  # Zl, Zp
    (0x202A, 0x202E), (0x2066, 0x2069),  # the bidi embeddings and overrides; the isolates
)


def _escaped(code: int) -> str:
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


WORKOUT_NAME_PATTERN = "^[^" + "".join(
    _escaped(first) if first == last else f"{_escaped(first)}-{_escaped(last)}"
    for first, last in NAME_REFUSED_RANGES) + "]*$"
# Half an emoji (a title that was cut in the middle of one): JSON can carry it, PostgreSQL can't store it. Not
# in the pattern: pydantic's engine doesn't take it there (it refuses such a text by itself), and a browser
# that reads the pattern letter by letter would refuse every whole emoji with it.
_HALF_CHARACTER = re.compile("[\ud800-\udfff]")
# Shown as nothing on their own: white space, the format characters (Cf: a zero-width space, a joiner), the
# marks that sit on another character (Mn, Me: a variation selector) and the Hangul fillers (letters that draw
# nothing). A name of only these is stored as "": no name, so a page shows the sport's own (a blank heading
# and an empty link otherwise).
NAME_INVISIBLE_CATEGORIES = frozenset({"Cf", "Mn", "Me"})
HANGUL_FILLERS = frozenset({0x115F, 0x1160, 0x3164, 0xFFA0})


def name_as_stored(text: str) -> str:
    """A name as it is stored: without white space at its ends, and ``""`` when nothing in it shows (the
    format characters at its ends stay: a flag ends with one)."""
    stripped = text.strip()
    if all(char.isspace() or unicodedata.category(char) in NAME_INVISIBLE_CATEGORIES
           or ord(char) in HANGUL_FILLERS for char in stripped):
        return ""
    return stripped


# Letters that Unicode doesn't take apart into a letter and an accent, as they are typed without one.
_PLAIN_LETTERS = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ð": "d", "\u0131": "i", "æ": "ae", "œ": "oe"})


def folded(text: str) -> str:
    """A text for comparing: without case and accents ("Őszi KÖR" is "oszi kor", "Straße" is "strasse")."""
    parts = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in parts if not unicodedata.combining(char)).translate(_PLAIN_LETTERS)


def holds_words(wanted: list[str], *names: str | None) -> bool:
    """Whether one of ``names`` holds every word of ``wanted`` (``folded(text).split()``), whatever its case
    and accents. A part of a word is enough ("even lo" finds "Evening loop")."""
    return any(all(word in name for word in wanted) for name in (folded(name) for name in names if name))


class NameCheck(StrEnum):
    """What the rule did to a name that came from a source (an importer's counts)."""

    EMPTY = "empty"  # there was none
    KEPT = "kept"  # stored as it came
    CLEANED = "cleaned"  # stored without white space at its ends, or as "" (nothing in it shows)
    REFUSED_TOO_LONG = "refused_too_long"  # over WORKOUT_NAME_MAX characters: no name is stored
    REFUSED_CHARACTERS = "refused_characters"  # one the pattern refuses, or half of one: no name is stored


@dataclass(frozen=True)
class CheckedName:
    stored: str  # what is stored ("" none)
    check: NameCheck


_PATTERN = re.compile(WORKOUT_NAME_PATTERN)


def checked_source_name(text: str) -> CheckedName:
    """A source's name under the edit form's rule: what the form would refuse is stored as no name."""
    if not text:
        return CheckedName("", NameCheck.EMPTY)
    if len(text) > WORKOUT_NAME_MAX:
        return CheckedName("", NameCheck.REFUSED_TOO_LONG)
    if _PATTERN.fullmatch(text) is None or _HALF_CHARACTER.search(text) is not None:
        return CheckedName("", NameCheck.REFUSED_CHARACTERS)
    stored = name_as_stored(text)
    return CheckedName(stored, NameCheck.KEPT if stored == text else NameCheck.CLEANED)
