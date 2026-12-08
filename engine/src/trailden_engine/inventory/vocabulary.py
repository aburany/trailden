"""What may be shown of a CSV column name or a JSON key: only generic words, from fixed lists.

A first CSV row or a JSON key can be a person's value (a name, a gear item, a city, a date, a heart rate) that
only looks like a field name, so a shape rule ("it looks like an identifier") is not enough. Here a cell or a
key is shown only when EVERY word in it is in a fixed list of generic column and field words. Anything else is
masked: a CSV cell shows only a length bucket (``<cell 4-8 chars>``), a JSON key is ``<key>``.

There are three lists, each a superset of the one before, and the one for file and folder names
(``masking.VOCABULARY``) is the strictest:

- ``COLUMN_STRONG``: the path words, plus the words of the columns Strava and Garmin write (``elapsed``,
  ``heart``, ``elevation``...);
- ``COLUMN_WEAK``: generic words that are, on their own, also somebody's name, a place, a country or state
  code, a brand or a device (``max``, ``pace``, ``pool``, ``time``, ``speed``, ``media``, ``index``, ``id``,
  ``hr``...; every two-letter word is weak). A weak word is shown only when a strong word stands right next to
  it in the same cell or key (``Max Heart Rate``, ``Elapsed Time``, ``avgSpeed``, ``heart_rate_id``), or in
  one of the fixed pairs of real names (``Max Speed``, ``Start Time``, ``UV Index``). Alone, or next to
  another weak word (``Time``, ``Best Pool``, ``Speed Sensor``), it is masked;
- ``KEY_STRONG``: the column words plus the words JSON field names use (``gmt``, ``dto``, ``uuid``...).

``in`` and ``on`` are in no list: they spell names with the words next to them (``Part_On``, ``All-In``) and
no column name needs them. ``tests/test_vocabulary.py`` checks that no strong word is a first name, a surname,
a place or a brand of its list of several hundred, also for every two (and short three) words written
together, and that none of the reviewer's brands, devices, places, codes and names is shown alone. A weak word
is still in the lists, so a brand or a gear name made of a weak word next to a strong one (``Time Sport``,
``Dirt Bike``) or of strong words only (``Commute``, ``Recovery Run``) is shown: the lists cannot know every
name.

``is_list_key`` tells apart a key made of list words (masked when a weak word has no strong one beside it)
from one with a word in no list: ``jsonscan`` takes only the second kind as a sign, for its one-type rule,
that an object's keys are data. The lists are English: a column in another language is masked, and its name
can be told by the user, because a column name is not personal. Words are compared in lower case and in ASCII
only: a cell or key with any other character is masked whole (a look-alike letter such as the Kelvin sign must
not turn into the word it spells), and so is any cell or key with a digit (``hr_219``, ``Anna2``,
``_15_07_31``).
"""

from __future__ import annotations

import itertools
import re
from functools import lru_cache

from trailden_engine.inventory.masking import VOCABULARY as PATH_WORDS
from trailden_engine.inventory.masking import split_camel

_COLUMN_EXTRA = """
active actual adjusted aerobic anaerobic apparent ascent athlete average avg awake
balance bearing bpm
category commute competition condition count cycles
decompression description dewpoint diastolic difficulty distance downhill drain duration
effect effort elapsed elevation estimated exertion explored
favorite filename flagged floors
gain gps grade gradient grit ground gust
hour hours humidity
jump
kcal kph
lat latitude length lifted lng longitude loss
maximum minute moving mph
name negative newly normalized number
observation odometer oscillation
percent perceived phase positive precipitation prefer pressure probability
relative resting rpm
second seconds stamina stopped stride stroke strokes swolf systolic
temp timer timezone title tss
uphill utc
value vertical visibility
weather weighted work
""".split()  # noqa: SIM905 - a readable block of words, not code

_KEY_EXTRA = """
account active address auto begin birth calc calendar city code count country created data
difference display dive dto email enabled event export first gender gmt has heat hours images label
language last locale location manual manufacturer map message modified moderate msb lsb owner
phone polyline product profile purposeful region serial source sport summarized text
timestamp unit units updated uuid valid values version vigorous visible
""".split()  # noqa: SIM905

# Words that are, on their own, also somebody's name, a place, a country or state code, a brand or a device:
# shown only next to a strong word. Every word of two letters is weak (a code, or initials). Review 1-4 added
# time, total, pulse, surface, ozone, carbon (brands), index, descent, swim, sensor (devices), media, sunrise,
# sunset, battery (places), hr, id, kg, km, uv, of (two letters), speed, body, daily, start, doc (names).
_COLUMN_WEAK = """
battery best body bone cadence carbon cloud cover daily day days deep descent dirt doc end fat flow high hr
id index kg km left light long low mass max media min moon of ozone pace pool power pulse rem right sensor
sessions speed start sunrise sunset surface swim time total uv watts wind
""".split()  # noqa: SIM905

# More weak words for JSON keys only (review 1-4 added deco, sum: names; pk: a code; sub: "MinSub").
_KEY_WEAK_EXTRA = """
deco key list parent pk rule sub sum
""".split()  # noqa: SIM905

# Two weak words that may stand together, because the pair is a column of its own (Strava's "Max Watts"). Only
# real column and key names, never a name that is a device or a product ("Speed Sensor").
WEAK_PAIRS: frozenset[tuple[str, str]] = frozenset({
    ("max", "watts"), ("max", "power"), ("min", "power"), ("max", "pace"), ("min", "pace"), ("best", "pace"),
    ("fat", "mass"), ("bone", "mass"), ("max", "cadence"), ("min", "cadence"), ("cloud", "cover"),
    # review 1-4: real names made of two words that became weak
    ("max", "speed"), ("wind", "speed"), ("max", "hr"), ("min", "hr"), ("start", "time"), ("sunrise", "time"),
    ("sunset", "time"), ("uv", "index"), ("total", "descent"), ("body", "battery"),
})

COLUMN_STRONG: frozenset[str] = frozenset(PATH_WORDS) | frozenset(_COLUMN_EXTRA)
COLUMN_WEAK: frozenset[str] = frozenset(_COLUMN_WEAK)
KEY_STRONG: frozenset[str] = COLUMN_STRONG | frozenset(_KEY_EXTRA)
KEY_WEAK: frozenset[str] = COLUMN_WEAK | frozenset(_KEY_WEAK_EXTRA)

MAX_KEY_CHARS = 40

# What a cell may be made of apart from its words (the characters of a "name-shaped" cell).
_CELL_TEXT = re.compile(r"[A-Za-z][A-Za-z _\-./()%:'&+]*")
_KEY_TEXT = re.compile(r"[A-Za-z_][A-Za-z_]*")
_LETTER_RUN = re.compile(r"[A-Za-z]+")


def _pieces(text: str) -> list[str]:
    """The words of an ASCII text: letter runs, split on case changes, lower-cased."""
    return [piece.lower() for run in _LETTER_RUN.findall(text) for piece in split_camel(run)]


def _all_generic(pieces: list[str], strong: frozenset[str], weak: frozenset[str]) -> bool:
    """Every word is known, there is a strong one, and each weak word has a strong word right beside it (or
    is half of a pair in ``WEAK_PAIRS``)."""
    if not pieces:
        return False
    kinds: list[bool] = []  # True for a strong word
    for piece in pieces:
        if piece in strong:
            kinds.append(True)
        elif piece in weak:
            kinds.append(False)
        else:
            return False
    if not any(kinds) and not any(pair in WEAK_PAIRS for pair in itertools.pairwise(pieces)):
        return False

    def anchored(index: int) -> bool:
        if kinds[index]:
            return True
        before = index > 0 and (kinds[index - 1] or (pieces[index - 1], pieces[index]) in WEAK_PAIRS)
        after = index + 1 < len(kinds) and (
            kinds[index + 1] or (pieces[index], pieces[index + 1]) in WEAK_PAIRS)
        return before or after

    return all(anchored(index) for index in range(len(kinds)))


def is_generic_cell(cell: str) -> bool:
    """True when a CSV header cell is made only of generic column words (see the module docstring)."""
    text = cell.strip()
    if not text or len(text) > 48 or not text.isascii() or _CELL_TEXT.fullmatch(text) is None:
        return False
    return _all_generic(_pieces(text), COLUMN_STRONG, COLUMN_WEAK)


def is_generic_key(key: str) -> bool:
    """True when a JSON key is made only of generic field words and no digit (see the module docstring)."""
    # A long key is refused before the cache sees it: the cache keeps its arguments, and a hostile file can
    # have keys of megabytes.
    return len(key) <= MAX_KEY_CHARS and _is_generic_short_key(key)


@lru_cache(maxsize=65536)
def _is_generic_short_key(key: str) -> bool:
    if not key.isascii() or _KEY_TEXT.fullmatch(key) is None:
        return False
    return _all_generic(_pieces(key), KEY_STRONG, KEY_WEAK)


def is_list_key(key: str) -> bool:
    """True when every word of a JSON key is in the key lists, strong or weak, also when a weak word has no
    strong word beside it (such a key is masked itself: see ``is_generic_key``). Only a key that is not made
    of list words (a word in no list, a digit, another alphabet) lets ``jsonscan``'s one-type rule take the
    keys of an object for data."""
    return len(key) <= MAX_KEY_CHARS and _is_list_short_key(key)


@lru_cache(maxsize=65536)
def _is_list_short_key(key: str) -> bool:
    if not key.isascii() or _KEY_TEXT.fullmatch(key) is None:
        return False
    pieces = _pieces(key)
    return bool(pieces) and all(piece in KEY_STRONG or piece in KEY_WEAK for piece in pieces)
