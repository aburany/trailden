"""Turning file and folder names into patterns that hold no personal value.

Exports put account names, e-mail addresses, ids and dates into file names, so a name is never shown as
it is. Each part of a path (a file or folder name) is read left to right and every piece is replaced:

- an e-mail address          -> ``<email>``
- a UUID                     -> ``<uuid>``
- a run of 8 or more hex characters that is not only digits -> ``<hex>``
- a run of digits            -> ``<n>``
- a run of letters           -> kept only if its words are in ``VOCABULARY``, else ``<word>``
- punctuation                -> kept if it is plain ASCII, else ``?``  (``@`` is also ``?``)

A letter run is first split on case changes (``summarizedActivities`` = ``summarized`` + ``activities``),
every piece is lower-cased and looked up, **in ASCII only**: a piece with any character outside ASCII is
never a known word (the Kelvin sign lower-cases to a plain ``k``, which must not turn it into the word it
spells). The vocabulary holds only generic file and folder words, and none that is, on its own, also a first
name, a surname, a place, a country or state code, or a brand or device we know of (so ``max`` is not in it,
but ``Max`` stays readable in ``MetricsMaxMetData`` through the explicit pairs in ``PHRASES``; ``best``,
``pool``, ``day``, ``time``, ``media``, ``index``, ``body``, ``in``, ``on``... are not in it either). A file
name made only of words that are in it is shown as it is, even when it is somebody's choice
(``Recovery_Run.gpx``). A pair is kept only when both words are next to each other. Only the file endings in
``EXTENSIONS`` are shown as they are. When in doubt a piece is masked: seeing ``<word>`` too often is cheap,
showing a name is not.

``pattern_is_safe`` re-checks a finished pattern with a second, simpler reading, as a last guard. It holds
the pairs to the same rule: a phrase word alone is not accepted.
"""

from __future__ import annotations

import itertools
import re

# Words that may stand in a file or folder name. A word is here only if it is generic and is not, on its own,
# a first name, a surname, a place, a country or state code, or a brand or device we know of (the tests check
# the list against a list of such names, also for every two or three words written together, and against the
# reviewer's brands, devices, places and codes). That rules out everyday words that are also names: best,
# post, pool, block, day, star, race, mass, bone, walk, fat, new, old, split, meta, list, ride, legend,
# friend, weeks; and (review 1-4) time, total, pulse, index, swim, media, body, daily, doc, start, battery,
# sensor, of. Those are weak column and key words (``vocabulary``); ``in`` and ``on`` are in no list at all.
_WORDS = """
activities activity all and app application applications apps archive archives audio audit award awards
backup backups badge badges bests bike bikes blocked bmi calories challenge
challenges chronic club clubs comment comments component components composition config configuration
connect connected contact contacts course courses custom data date dates
default defaults device devices directory directories docs download downloads endurance entries entry
event events exercise exercises export exports favorite favorites favourite favourites file files fitness flag
flags folder folders follow follower followers following for friends from gear global goal goals group
groups health heart height history hrv hydration image images info information intensity interval
intervals item items kudos lactate lap laps legends lifetime lists load local log login logins
logout logs member members membership memberships metadata metric metrics minutes misc month
months monthly muscle mute muted note notes opt order orders other others out outs oxygen
part parts partner personal photo photos picture pictures posts predictions prediction preference
preferences private privacy profile profiles public rate ratio reaction reactions readiness
readme recovery record records report reports respiration rides route routes run running runs
saved score scores segment segments sensors session set sets setting settings shoe shoes sleep
social splits spo sport sports starred stat statistics stats status step steps stress
summarized summaries summary support swimming swims temperature the threshold thresholds ticket tickets
times totals track tracks training trainings type types uds unknown upload uploaded uploads
user users variability video videos visibility walking walks water week weekly weight wellness
with workout workouts year years yearly yoga zone zones
aggregated aggregator annual acute age
""".split()  # noqa: SIM905 - a readable block of words, not code

# File endings that may be shown as they are (also usable as words in a name, e.g. "fit_files").
_ENDINGS = """
zip gz gzip tar tgz bz2 7z fit gpx tcx csv tsv json jsonl ndjson txt xml html htm pdf md yaml yml log kml
kmz xlsx xls docx doc jpg jpeg png gif webp heic heif bmp tif tiff svg mp4 mov m4v avi mkv webm mp3 m4a wav
db sqlite edf crc
""".split()  # noqa: SIM905

# Short endings (avi, mov, db, md...) are not words here: they could be someone's initials or name.
_ENDING_WORDS = """
fit gpx tcx csv tsv json jsonl zip gzip xml html pdf jpeg jpg png gif webp heic heif svg txt xlsx yaml yml
""".split()  # noqa: SIM905

VOCABULARY: frozenset[str] = frozenset(_WORDS) | frozenset(_ENDING_WORDS)
EXTENSIONS: frozenset[str] = frozenset(_ENDINGS)

# Pairs of words that are kept only when they stand next to each other (each word alone could be a name).
PHRASES: frozenset[tuple[str, str]] = frozenset({
    ("di", "connect"),  # Garmin: DI_CONNECT, DI-Connect-Fitness
    ("max", "met"),  # Garmin: MetricsMaxMetData
})

_PLACEHOLDERS = ("<email>", "<uuid>", "<hex>", "<n>", "<word>", "<long name>")
LONG_NAME = "<long name>"
_MAX_NAME_CHARS = 120
_MAX_PLACEHOLDERS = 12

_TOKEN = re.compile(
    r"(?P<email>[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,})"
    r"|(?P<uuid>[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})"
    r"|(?P<hex>[0-9A-Fa-f]{8,})"
    r"|(?P<num>\d+)"
    r"|(?P<word>[^\W\d_]+)"
    r"|(?P<other>.)",
    re.DOTALL,
)


def is_known_word(piece: str) -> bool:
    """A piece of a letter run is a known word only if it is plain ASCII and, lower-cased, in the vocabulary.
    (``str.lower()`` maps the Kelvin sign to ``k``: the ASCII test comes first.)"""
    return piece.isascii() and piece.lower() in VOCABULARY


def split_camel(run: str) -> list[str]:
    """``summarizedActivities`` -> ['summarized', 'Activities']; ``UDSFile`` -> ['UDS', 'File']."""
    pieces: list[str] = []
    start = 0
    for position in range(1, len(run)):
        before, here = run[position - 1], run[position]
        after = run[position + 1] if position + 1 < len(run) else ""
        boundary = (before.islower() and here.isupper()) or (
            before.isupper() and here.isupper() and after.islower())
        if boundary:
            pieces.append(run[start:position])
            start = position
    pieces.append(run[start:])
    return pieces


def split_endings(name: str) -> tuple[str, str]:
    """The name without its known file endings, and the endings (``x.fit.gz`` -> ``x``, ``.fit.gz``)."""
    ending = ""
    for _ in range(2):
        dot = name.rfind(".")
        tail = name[dot + 1:]
        if dot <= 0 or not tail.isascii() or tail.lower() not in EXTENSIONS:
            break
        ending = name[dot:] + ending
        name = name[:dot]
    return name, ending


def mask_component(name: str) -> str:
    """One part of a path as a pattern."""
    if len(name) > _MAX_NAME_CHARS:
        return LONG_NAME
    stem, ending = split_endings(name)
    # (kind, text, run id): kind is "word" for a piece of a letter run, "sep" for punctuation, "ph" for a
    # placeholder. Pieces of one letter run share a run id.
    tokens: list[tuple[str, str, int]] = []
    for run, match in enumerate(_TOKEN.finditer(stem)):
        kind = match.lastgroup
        text = match.group()
        if kind == "email":
            tokens.append(("ph", "<email>", run))
        elif kind == "uuid":
            tokens.append(("ph", "<uuid>", run))
        elif kind == "hex":
            tokens.append(("ph", "<n>" if text.isdigit() else "<hex>", run))
        elif kind == "num":
            tokens.append(("ph", "<n>", run))
        elif kind == "word":
            tokens.extend(("word", piece, run) for piece in split_camel(text))
        else:
            plain = text.isascii() and text.isprintable() and text != "@"
            tokens.append(("sep", text if plain else "?", run))
    keep = _kept_words(tokens)
    pieces: list[str] = []
    last_masked_run = -1
    for index, (kind, text, run_id) in enumerate(tokens):
        if kind != "word" or keep[index]:
            pieces.append(text)
            last_masked_run = -1
        elif last_masked_run != run_id:  # one <word> for a run, however many pieces it was made of
            pieces.append("<word>")
            last_masked_run = run_id
    result = "".join(pieces) + ending
    if sum(result.count(placeholder) for placeholder in _PLACEHOLDERS) > _MAX_PLACEHOLDERS:
        return LONG_NAME
    return result


def _kept_words(tokens: list[tuple[str, str, int]]) -> dict[int, bool]:
    keep: dict[int, bool] = {}
    word_positions = [index for index, token in enumerate(tokens) if token[0] == "word"]
    for index in word_positions:
        keep[index] = is_known_word(tokens[index][1])
    for first, second in itertools.pairwise(word_positions):
        between = tokens[first + 1:second]
        if any(kind != "sep" for kind, _, _ in between):
            continue
        if (tokens[first][1].lower(), tokens[second][1].lower()) in PHRASES:
            keep[first] = keep[second] = True
    return keep


def mask_path(parts: tuple[str, ...] | list[str]) -> str:
    return "/".join(mask_component(part) for part in parts)


def safe_ending(name: str) -> str:
    """The file ending to group by: ``fit.gz``, ``csv``, ... or ``(other)`` / ``(none)``. Only endings in
    ``EXTENSIONS`` are ever returned as they are."""
    _, ending = split_endings(name)
    if ending:
        return ending[1:].lower()
    return "(other)" if "." in name.strip(".") else "(none)"


# ------------------------------------------------------------------ the second, simpler reading

_PATTERN_TOKEN = re.compile(
    r"(?P<placeholder><(?:email|uuid|hex|n|word|long name)>)|(?P<run>[^\W\d_]+)|(?P<other>.)", re.DOTALL)


def pattern_is_safe(pattern: str) -> bool:
    """True when every letter run left after taking out the placeholders is made of known words, and every
    phrase word (``max``, ``di``, ``met``) stands right next to its partner.

    This is a different, deliberately plain reading of ``mask_component``'s result: it works on the finished
    text, not on the pieces the masking made."""
    if "@" in pattern or not pattern.isascii():
        return False
    for component in pattern.split("/"):
        pieces: list[tuple[str, str]] = []  # ("word", text), or ("sep", text) for anything else
        for match in _PATTERN_TOKEN.finditer(split_endings(component)[0]):
            if match.lastgroup == "run":
                pieces.extend(("word", piece) for piece in split_camel(match.group()))
            elif match.lastgroup == "other":
                pieces.append(("sep", match.group()))
            else:
                pieces.append(("placeholder", match.group()))
        for index, (kind, text) in enumerate(pieces):
            if kind == "word" and not is_known_word(text) and not _has_phrase_partner(pieces, index):
                return False
    return True


def _has_phrase_partner(pieces: list[tuple[str, str]], index: int) -> bool:
    word = pieces[index][1].lower()
    before = _neighbour(pieces, index, -1)
    after = _neighbour(pieces, index, 1)
    if before is not None and (before, word) in PHRASES:
        return True
    return after is not None and (word, after) in PHRASES


def _neighbour(pieces: list[tuple[str, str]], index: int, step: int) -> str | None:
    """The next word in a direction, if only separators lie between (a placeholder or the end stops it)."""
    position = index + step
    while 0 <= position < len(pieces):
        kind, text = pieces[position]
        if kind == "word":
            return text.lower()
        if kind != "sep":
            return None
        position += step
    return None
