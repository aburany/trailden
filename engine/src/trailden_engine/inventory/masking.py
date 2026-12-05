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
every piece is lower-cased and looked up. The vocabulary holds only generic file and folder words: never
a name, and nothing that is also a common first name (so ``max`` is not in it, but ``Max`` stays readable
in ``MetricsMaxMetData`` through the explicit pairs in ``PHRASES``). A pair is kept only when both words are
next to each other. Only the file endings in ``EXTENSIONS`` are shown as they are. When in doubt a piece is
masked: seeing ``<word>`` too often is cheap, showing a name is not.

``pattern_is_safe`` re-checks a finished pattern with a second, simpler reading, as a last guard.
"""

from __future__ import annotations

import itertools
import re

_WORDS = """
activities activity all and app application applications apps archive archives audio audit award awards
backup backups badge badges battery best bests bike bikes block blocked bmi body bone by calories challenge
challenges chronic club clubs comment comments component components composition config configuration
connect connected contact contacts course courses custom daily data date dates day days default defaults
device devices directory directories doc docs download downloads end endurance entries entry event events
exercise exercises export exports fat favorite favorites favourite favourites file files fitness flag flags
folder folders follow follower followers following for friend friends from gear global goal goals group
groups health heart height history hrv hydration image images in index info information intensity interval
intervals item items kudos lactate lap laps legend legends lifetime list lists load local log login logins
logout logs mass media member members membership memberships meta metadata metric metrics minutes misc month
months monthly muscle mute muted new note notes of old on opt order orders other others out outs oxygen
part parts partner personal photo photos picture pictures pool post posts predictions prediction preference
preferences private privacy profile profiles public pulse race rate ratio reaction reactions readiness
readme recovery record records recovery report reports respiration ride rides route routes run running runs
saved score scores segment segments sensor sensors session sessions set sets setting settings shoe shoes sleep
social split splits spo sport sports star starred start stat statistics stats status step steps stress
summarized summaries summary support swim swimming swims temperature the threshold thresholds ticket tickets
time times to total totals track tracks training trainings type types uds unknown upload uploaded uploads
user users variability video videos visibility walk walking walks water week weekly weeks weight wellness
with workout workouts year years yearly yoga zone zones
aggregated aggregator annual acute age activities
""".split()  # noqa: SIM905 - a readable block of words, not code

# File endings that may be shown as they are (also usable as words in a name, e.g. "fit_files").
_ENDINGS = """
zip gz gzip tar tgz bz2 7z fit gpx tcx csv tsv json jsonl ndjson txt xml html htm pdf md yaml yml log kml
kmz xlsx xls docx doc jpg jpeg png gif webp heic heif bmp tif tiff svg mp4 mov m4v avi mkv webm mp3 m4a wav
db sqlite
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
_PHRASE_WORDS = frozenset(word for pair in PHRASES for word in pair)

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
        if dot <= 0 or name[dot + 1:].lower() not in EXTENSIONS:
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
        keep[index] = tokens[index][1].lower() in VOCABULARY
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

_PLACEHOLDER_TEXT = re.compile(r"<(?:email|uuid|hex|n|word|long name)>")
_LETTER_RUN = re.compile(r"[^\W\d_]+")


def pattern_is_safe(pattern: str) -> bool:
    """True when every letter run left after taking out the placeholders is made of known words.

    This is a different, deliberately plain check of ``mask_component``'s result (it does not look at
    pairs: a phrase word alone is accepted here, a looser rule than the masking itself)."""
    if "@" in pattern:
        return False
    for component in pattern.split("/"):
        rest = _PLACEHOLDER_TEXT.sub(" ", split_endings(component)[0])
        for run in _LETTER_RUN.findall(rest):
            for piece in split_camel(run):
                lowered = piece.lower()
                if lowered not in VOCABULARY and lowered not in _PHRASE_WORDS:
                    return False
    return True
