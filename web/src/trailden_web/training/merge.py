"""The merge's one decision rule (importer parts 4a and 4b): which records of the sources are one workout,
which of them is its **primary** (the one whose values the workout shows), and why. Pure: no database, no
file, no log. The importers and the processing job decide through ``decide`` over facts read from the stored
rows (``merge_store``); the combined dry run of both archives calls the same function over facts read from the
two folders (``importers.strava.merge_members``, ``importers.garmin.merge_members``), so the numbers it prints
are what the import does.

**A member** (``Member``) is one record of one source: a file one export holds (once per source and content:
the same bytes in two exports are two members with one sha256), or an entry of a source's list that has no
file (a simple workout). **A record** below is a content (all its members) or an entry.

**What joins records** (Ákos' decisions, plan Appendix F "Duplicates" and "Same workout twice in one export";
the tier code is stored on the link):

1. ``same_bytes``: the same sha256. One stored file, one workout, whatever the sources.
2. ``same_file_id``: the same FIT file_id (serial number and time created, **both there**; a serial of 0 is
   none). The contents that share one are one workout when **all their starts agree** (at most
   ``START_TOLERANCE_S`` between the earliest and the latest), whatever sources hold them: two files of one
   export on one key are the same recording too (part 4b; they used to be counted). When the starts differ,
   nothing of that key is joined by it and it is counted (``file_id_starts_differ``: an app that writes a
   placeholder serial and time must not fold many workouts into one).
3. ``same_source_twice`` (part 4b): **the same workout twice in one export**. Two records that share a source
   (``same_twice``): both files or both entries without a file, the same family, their times meet, their
   starts at most ``START_TOLERANCE_S`` (2 min) apart. A file both exports hold shares a source with the
   files of either. **A file and an entry of one export are not joined** (counted, as before:
   ``overlap_in_one_source_file_and_entered``; the brief's allowed fallback).
4. ``entered_pair``: two entries without a file, of different sources, that ``compare.fuzzy_match`` holds
   for, each the other's **only** candidate. Counted and not joined when one of them has a second candidate
   (``entered_several_candidates``). Asked entry by entry, as in part 4a.

**One workout is what these connect**, with one guard: **every record of a workout starts within 2 minutes of
every other**. A chain (A meets B, B meets C, A and C more than 2 min apart) is never a guess between two:
when the records connected by all of the above start more than ``START_TOLERANCE_S`` apart, **none** of
that set's ``same_source_twice`` joins is made, and the set is counted (``same_source_chain``). The other
joins of the set stay. The answer never depends on the order the records come in.

**The tier of a workout**: ``same_source_twice`` when it needed such a join to be one (the same bytes, the
file_id and the entered pair alone leave it in several pieces); else ``same_file_id`` (several contents),
``same_bytes`` (one content, several sources), ``entered_pair``, ``alone``.

**The primary**: the best-ranked member the engine read (``rank``: Garmin's export FIT, Garmin's API FIT,
Strava's FIT, another FIT, then GPX and TCX; for entries without a file the source alone, Garmin's first);
inside one source and format, **the file with more samples** (the engine's count); then a fixed tie break on
the facts alone (the earlier start, the shorter time, the shorter distance, the sha256), so the answer is the
same over the folders and over the stored rows. A file the engine did not read is in no workout
(``Decision.not_read``): a refused Garmin copy never beats a readable Strava one.

**Counted, never joined here**: a fuzzy match between files of different sources, a fuzzy match between a
file and an entry without a file of another source, every other overlap in time between workouts of different
sources, and every overlap in time inside one source that is not the same workout twice (another family,
starts further apart, a file and an entry, a chain).

Only fixed words and the callers' own ``ref`` handles leave this module; no value of a member is put into a
text.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from trailden_web.training.codes import (
    TIER_ALONE,
    TIER_ENTERED_PAIR,
    TIER_SAME_BYTES,
    TIER_SAME_FILE_ID,
    TIER_SAME_SOURCE_TWICE,
    TIERS,
    ConnectionKind,
)
from trailden_web.training.importers.compare import START_WINDOW_S, WorkoutSpan, fuzzy_match, overlap_s

# The starts of the records of one workout agree within this (our choice in part 4a: the fuzzy tier's window;
# Ákos' in part 4b: "starts at most 2 minutes apart").
START_TOLERANCE_S = START_WINDOW_S

FORMAT_FIT = "fit"

__all__ = ["TIERS", "TIER_ALONE", "TIER_ENTERED_PAIR", "TIER_SAME_BYTES", "TIER_SAME_FILE_ID",
           "TIER_SAME_SOURCE_TWICE", "Counted", "Decision", "Group", "Member", "best", "decide", "rank",
           "same_twice"]

# Counted, not joined.
FILE_ID_STARTS_DIFFER = "file_id_starts_differ"
SAME_SOURCE_CHAIN = "same_source_chain"
ENTERED_SEVERAL = "entered_several_candidates"
FUZZY_FILES = "fuzzy_files_of_two_sources"
FUZZY_FILE_AND_ENTERED = "fuzzy_file_and_entered_of_two_sources"
OVERLAP_OTHER_SOURCE = "overlap_of_two_sources"
OVERLAP_SAME_SOURCE_FILES = "overlap_in_one_source_files"
OVERLAP_SAME_SOURCE_FILE_AND_ENTERED = "overlap_in_one_source_file_and_entered"
OVERLAP_SAME_SOURCE_ENTERED = "overlap_in_one_source_entered"
# Stored rows only (``merge_store``): two workouts that exist and are one by the rule, each with the athlete's
# own edit (a row that carries an edit is never deleted): left as they are.
NEEDS_MERGE = "two_existing_workouts"
COUNTED = (FILE_ID_STARTS_DIFFER, SAME_SOURCE_CHAIN, ENTERED_SEVERAL, FUZZY_FILES, FUZZY_FILE_AND_ENTERED,
           OVERLAP_OTHER_SOURCE, OVERLAP_SAME_SOURCE_FILES, OVERLAP_SAME_SOURCE_FILE_AND_ENTERED,
           OVERLAP_SAME_SOURCE_ENTERED)

_SOURCE_RANK = {ConnectionKind.GARMIN_EXPORT.value: 0, ConnectionKind.GARMIN_API.value: 1,
                ConnectionKind.STRAVA_ARCHIVE.value: 2}
_OTHER_SOURCE = 3
_NOT_FIT = 4


def rank(source: str, fmt: str = FORMAT_FIT, *, entered: bool = False) -> int:
    """Which copy wins, lower first (Ákos: Garmin export FIT > Garmin API FIT > Strava file > GPX/TCX): a FIT
    file by its source (another source's FIT, an upload, after Strava's); a GPX or TCX file after every FIT.
    An entry without a file: by its source alone."""
    by_source = _SOURCE_RANK.get(source, _OTHER_SOURCE)
    return by_source if entered or fmt == FORMAT_FIT else _NOT_FIT


@dataclass(frozen=True)
class Member:
    """One record of one source, as small facts. ``ref``: the caller's own handle for it (a row's id, a place
    in a list); several members may share one (the same stored file in two exports). ``read``: the engine
    read the file (an entry without a file always counts as read). The times are epoch seconds (UTC).
    ``samples``: how many samples the engine read of a file (None: not known, or an entry)."""

    ref: str
    source: str  # a ``ConnectionKind`` value
    entered: bool = False  # an entry of the source's list without a file
    fmt: str = ""  # "fit", "gpx", "tcx" ("" for an entry without a file)
    sha256: str = ""  # of a file's content ("" for an entry without a file)
    fit_serial: int | None = None
    fit_created: float | None = None
    start: float | None = None
    elapsed_s: float | None = None
    family: str | None = None
    distance_m: float | None = None
    read: bool = True
    samples: int | None = None

    def __post_init__(self) -> None:
        if self.entered == bool(self.sha256):
            raise ValueError("a member is a file with a sha256, or an entry without a file")

    @property
    def span(self) -> WorkoutSpan | None:
        """Its time, family and distance (None: no start or no family to compare)."""
        if self.start is None or self.family is None:
            return None
        return WorkoutSpan(self.start, self.elapsed_s or 0.0, self.family, self.distance_m)

    @property
    def file_id(self) -> tuple[int, float] | None:
        """The strong key, when both parts are there."""
        if self.entered or not self.fit_serial or self.fit_created is None:
            return None
        return self.fit_serial, self.fit_created


def _last_if_none(value: float | None) -> tuple[bool, float]:
    return value is None, value if value is not None else 0.0


_Order = tuple[int, str, bool, str, int, tuple[bool, float], tuple[bool, float], tuple[bool, float], str, str]


def _order(member: Member) -> _Order:
    """The fixed order of members: the best copy first (the module's text: the rank; inside one source and
    format the file with more samples; then the facts alone, and only last the caller's ``ref``). Whatever
    order the facts come in, the answer is the same."""
    return (rank(member.source, member.fmt, entered=member.entered), member.source, member.entered,
            member.fmt, -(member.samples if member.samples is not None else -1),
            _last_if_none(member.start), _last_if_none(member.elapsed_s), _last_if_none(member.distance_m),
            member.sha256, member.ref)


@dataclass(frozen=True)
class Group:
    """One workout: its members (the best copy first), the primary among them, and why they are together."""

    members: tuple[Member, ...]
    tier: str  # one of ``TIERS`` (the module's text)

    @property
    def primary(self) -> Member:
        return self.members[0]

    @property
    def refs(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(member.ref for member in self.members))

    @property
    def sources(self) -> frozenset[str]:
        return frozenset(member.source for member in self.members)

    @property
    def contents(self) -> tuple[str, ...]:
        """The different file contents in it (none for entries without a file), the primary's first."""
        return tuple(dict.fromkeys(member.sha256 for member in self.members if member.sha256))

    @property
    def link_tier(self) -> str:
        """What a record's link to the workout says (``ActivitySource.tier`` of a file, ``SourceRecord.tier``
        of an entry without a file): the workout's own tier, but ``alone`` for the same bytes in two exports
        (one stored file, one link)."""
        return TIER_ALONE if self.tier == TIER_SAME_BYTES else self.tier

    @property
    def entered(self) -> bool:
        return self.primary.entered


@dataclass(frozen=True)
class Counted:
    """Something counted and not joined: a fixed code and the members it is about."""

    code: str
    refs: tuple[str, ...]


@dataclass(frozen=True)
class Decision:
    groups: tuple[Group, ...]  # the workouts, by their primary's start
    counted: tuple[Counted, ...]
    not_read: tuple[str, ...]  # the refs of files the engine did not read: in no workout

    def group_of(self, ref: str) -> Group | None:
        """The workout a member is in (None: not read, or no such member)."""
        for group in self.groups:
            if ref in group.refs:
                return group
        return None

    def summary(self) -> tuple[tuple[str, int], ...]:
        """Counts under fixed words only: what a dry run prints."""
        tiers = Counter(group.tier for group in self.groups)
        counted = Counter(item.code for item in self.counted)
        primaries = Counter(f"{group.primary.source}: {'no file' if group.entered else group.primary.fmt}"
                            for group in self.groups)
        return (("workouts", len(self.groups)),
                *((f"workouts, {tier}", tiers.get(tier, 0)) for tier in TIERS),
                *((f"primary, {label}", value) for label, value in sorted(primaries.items())),
                ("files not read by the engine (in no workout)", len(self.not_read)),
                *((f"counted, not joined: {code}", counted.get(code, 0)) for code in COUNTED))


# A record: the members of one content (one per source that holds it), or one entry without a file.
Record = Sequence[Member]


def _span(record: Record) -> WorkoutSpan | None:
    return next((member.span for member in record if member.span is not None), None)


def _start(record: Record) -> float | None:
    return next((member.start for member in record if member.start is not None), None)


def same_twice(one: Record, two: Record) -> bool:
    """Whether two records are **the same workout twice in one export** (the module's text): they share a
    source, both are files or both entries without a file, the same family, their times meet, their starts
    at most ``START_TOLERANCE_S`` apart. ``one``, ``two``: the members of one content each (one per source
    that holds it), or one entry each. Also asked by ``merge_store``, to find a stored file's neighbours."""
    if one[0].entered != two[0].entered:
        return False  # a file and an entry of one export: counted, never joined (the allowed fallback)
    if not {member.source for member in one} & {member.source for member in two}:
        return False
    first, second = _span(one), _span(two)
    if first is None or second is None:
        return False
    return (first.family == second.family and abs(first.start - second.start) <= START_TOLERANCE_S
            and overlap_s(first, second) > 0)


class _Sets:
    """Disjoint sets of record numbers (union-find)."""

    def __init__(self, count: int, parent: list[int] | None = None) -> None:
        self.parent = list(range(count)) if parent is None else list(parent)

    def find(self, item: int) -> int:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def join(self, one: int, two: int) -> None:
        first, second = self.find(one), self.find(two)
        if first != second:
            self.parent[max(first, second)] = min(first, second)

    def copy(self) -> _Sets:
        return _Sets(0, self.parent)

    def sets(self) -> dict[int, list[int]]:
        found: dict[int, list[int]] = {}
        for item in range(len(self.parent)):
            found.setdefault(self.find(item), []).append(item)
        return found


def _refs(records: Iterable[Record]) -> tuple[str, ...]:
    return tuple(sorted({member.ref for record in records for member in record}))


def _file_id_joins(records: Sequence[Record], joined: _Sets) -> list[Counted]:
    """The contents that share a FIT file_id are one workout when all their starts agree; else counted."""
    by_key: dict[tuple[int, float], list[int]] = {}
    for number, record in enumerate(records):
        key = next((member.file_id for member in record if member.file_id is not None), None)
        if key is not None:
            by_key.setdefault(key, []).append(number)
    counted: list[Counted] = []
    for numbers in by_key.values():
        if len(numbers) < 2:
            continue
        starts = [_start(records[number]) for number in numbers]
        known = [start for start in starts if start is not None]
        if len(known) < len(starts) or max(known) - min(known) > START_TOLERANCE_S:
            counted.append(Counted(FILE_ID_STARTS_DIFFER, _refs(records[number] for number in numbers)))
            continue
        for number in numbers[1:]:
            joined.join(numbers[0], number)
    return counted


def _near_pairs(spans: Sequence[tuple[int, WorkoutSpan]]) -> Iterable[tuple[int, int]]:
    """Every pair (by index) whose times meet or whose starts are within the fuzzy window: a sweep by start,
    not every pair of ten years."""
    ordered = sorted(spans, key=lambda item: (item[1].start, item[0]))
    for place, (first, span) in enumerate(ordered):
        reach = max(span.end, span.start + START_WINDOW_S)
        for second, other in ordered[place + 1:]:
            if other.start > reach:
                break
            yield (first, second) if first < second else (second, first)


def _entered_pairs(entered: Sequence[Member]) -> tuple[list[tuple[int, int]], list[Counted]]:
    """The entries without a file of two sources that are one workout (``entered_pair``: each the other's
    only candidate), by their place in ``entered``; and the pairs counted because one has a second
    candidate."""
    spans = [(index, member.span) for index, member in enumerate(entered)]
    comparable = [(index, span) for index, span in spans if span is not None]
    by_index = dict(comparable)
    candidates: dict[int, list[int]] = {index: [] for index, _ in comparable}
    for first, second in _near_pairs(comparable):
        if entered[first].source != entered[second].source and fuzzy_match(by_index[first], by_index[second]):
            candidates[first].append(second)
            candidates[second].append(first)
    pairs: list[tuple[int, int]] = []
    counted: list[Counted] = []
    for index, found in sorted(candidates.items()):
        for other in found:
            if other < index:
                continue
            if found == [other] and candidates[other] == [index]:
                pairs.append((index, other))
            else:
                counted.append(Counted(ENTERED_SEVERAL, tuple(sorted((entered[index].ref,
                                                                      entered[other].ref)))))
    return pairs, counted


def _twice_joins(records: Sequence[Record], joined: _Sets) -> tuple[_Sets, list[Counted]]:
    """The same workout twice in one export, added to what the stronger tiers joined (``joined``); a set of
    records these would connect whose starts are more than the tolerance apart gets none of them and is
    counted (the module's guard)."""
    spans = [(number, span) for number, record in enumerate(records) if (span := _span(record)) is not None]
    twice = [(first, second) for first, second in _near_pairs(spans)
             if same_twice(records[first], records[second])]
    if not twice:
        return joined, []
    connected = joined.copy()
    for first, second in twice:
        connected.join(first, second)
    counted: list[Counted] = []
    chains: set[int] = set()
    for root, numbers in connected.sets().items():
        starts = [start for number in numbers if (start := _start(records[number])) is not None]
        if starts and max(starts) - min(starts) > START_TOLERANCE_S:
            chains.add(root)
            counted.append(Counted(SAME_SOURCE_CHAIN, _refs(records[number] for number in numbers)))
    final = joined.copy()
    for first, second in twice:
        if connected.find(first) not in chains:
            final.join(first, second)
    return final, counted


def _tier(records: Sequence[Record], pieces: int) -> str:
    """Why these records are one workout. ``pieces``: how many pieces the stronger tiers alone leave it in."""
    if pieces > 1:
        return TIER_SAME_SOURCE_TWICE
    if records[0][0].entered:
        return TIER_ENTERED_PAIR if len(records) > 1 else TIER_ALONE
    if len(records) > 1:
        return TIER_SAME_FILE_ID
    return TIER_SAME_BYTES if len({member.source for member in records[0]}) > 1 else TIER_ALONE


def _overlaps(groups: Sequence[Group]) -> list[Counted]:
    """What is counted between two workouts and never joined here (the module's text)."""
    spans = [(index, span) for index, group in enumerate(groups)
             if (span := group.primary.span) is not None]
    by_index = dict(spans)
    counted: list[Counted] = []
    for first, second in _near_pairs(spans):
        one, two = groups[first], groups[second]
        meet = overlap_s(by_index[first], by_index[second]) > 0
        files = (not one.entered) + (not two.entered)
        if one.sources & two.sources:
            if not meet:
                continue
            code = (OVERLAP_SAME_SOURCE_FILES, OVERLAP_SAME_SOURCE_FILE_AND_ENTERED,
                    OVERLAP_SAME_SOURCE_ENTERED)[2 - files]
        elif fuzzy_match(by_index[first], by_index[second]):
            if files == 0:
                continue  # two entries that match and were not paired: counted as ``ENTERED_SEVERAL``
            code = FUZZY_FILES if files == 2 else FUZZY_FILE_AND_ENTERED
        elif meet:
            code = OVERLAP_OTHER_SOURCE
        else:
            continue
        counted.append(Counted(code, tuple(sorted({*one.refs, *two.refs}))))
    return counted


def _group_order(group: Group) -> tuple[float, tuple[str, ...]]:
    start = group.primary.start
    return (start if start is not None else float("inf")), group.refs


def decide(members: Iterable[Member]) -> Decision:
    """Which members are one workout, each workout's primary, why, and what is counted and not joined (the
    module's text). The answer does not depend on the order of ``members``."""
    ordered = sorted(members, key=_order)
    contents: dict[str, list[Member]] = {}
    for member in ordered:
        if not member.entered:
            contents.setdefault(member.sha256, []).append(member)
    not_read = [member.ref for found in contents.values() if not any(m.read for m in found)
                for member in found]
    files: list[Record] = [found for found in contents.values() if any(m.read for m in found)]
    entered = [member for member in ordered if member.entered]
    records: list[Record] = [*files, *([member] for member in entered)]
    strong = _Sets(len(records))
    counted = _file_id_joins(files, strong)
    pairs, pairs_counted = _entered_pairs(entered)
    for first, second in pairs:
        strong.join(len(files) + first, len(files) + second)
    final, chains = _twice_joins(records, strong)
    groups = []
    for numbers in final.sets().values():
        together = [records[number] for number in numbers]
        pieces = len({strong.find(number) for number in numbers})
        found = sorted((member for record in together for member in record), key=_order)
        groups.append(Group(tuple(found), _tier(together, pieces)))
    groups.sort(key=_group_order)
    counted = [*counted, *pairs_counted, *chains, *_overlaps(groups)]
    return Decision(tuple(groups), tuple(sorted(counted, key=lambda item: (item.code, item.refs))),
                    tuple(sorted(set(not_read))))


def best(members: Iterable[Member]) -> Member | None:
    """The primary among members that are one workout already (stored so): the best-ranked one the engine
    read. None: none of them was read."""
    read = sorted((member for member in members if member.read), key=_order)
    return read[0] if read else None
