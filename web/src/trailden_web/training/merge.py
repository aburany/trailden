"""The merge's one decision rule (importer part 4a): which records of the sources are one workout, which of
them is its **primary** (the one whose values the workout shows), and why. Pure: no database, no file, no log.
The importers and the processing job decide through ``decide`` over facts read from the stored rows
(``merge_store``); the combined dry run of both archives calls the same function over facts read from the two
folders (``importers.strava.merge_members``, ``importers.garmin.merge_members``), so the numbers it prints
are what the import does.

**A member** (``Member``) is one record of one source: a file one export holds (once per source and content:
the same bytes in two exports are two members with one sha256), or an entry of a source's list that has no
file (a simple workout).

**The tiers** (Ákos' decisions, plan Appendix F "Duplicates"; the tier code is stored on the link):

1. ``same_bytes``: the same sha256. One stored file, one workout, whatever the sources.
2. ``same_file_id``: the same FIT file_id (serial number and time created, **both there**; a serial of 0 is
   none). The contents that share one are joined only when they come from **different sources, one content
   per source**, and their starts are at most ``START_TOLERANCE_S`` apart. Otherwise nothing of that key is
   joined, and it is counted (``file_id_same_source``: one source holds two of them, as when a recording was
   uploaded to Strava twice in other bytes; ``file_id_starts_differ``: an app that writes a placeholder
   serial and time must not fold many workouts into one). Two Strava files and one Garmin file on one key:
   three workouts, counted, whatever came first.
3. ``entered_pair``: two entries without a file, of different sources, that ``compare.fuzzy_match`` holds
   for, each the other's **only** candidate. Counted and not joined when one of them has a second candidate
   (``entered_several_candidates``).

**Never two records of one source in a workout.** **The primary**: the best-ranked member the engine read
(``rank``: Garmin's export FIT, Garmin's API FIT, Strava's FIT, another FIT, then GPX and TCX; for entries
without a file the source alone, Garmin's first). A file the engine did not read is in no workout
(``Decision.not_read``): a refused Garmin copy never beats a readable Strava one.

**Counted, never joined here** (part 4b's review list): a fuzzy match between files of different sources, a
fuzzy match between a file and an entry without a file of another source, every other overlap in time between
workouts of different sources, and every overlap in time inside one source.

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
    TIERS,
    ConnectionKind,
)
from trailden_web.training.importers.compare import START_WINDOW_S, WorkoutSpan, fuzzy_match, overlap_s

# The starts of two files with one file_id agree within this (our choice: the fuzzy tier's window, 2 min).
START_TOLERANCE_S = START_WINDOW_S

FORMAT_FIT = "fit"

__all__ = ["TIERS", "TIER_ALONE", "TIER_ENTERED_PAIR", "TIER_SAME_BYTES", "TIER_SAME_FILE_ID", "Counted",
           "Decision", "Group", "Member", "best", "decide", "rank"]

# Counted, not joined.
FILE_ID_SAME_SOURCE = "file_id_same_source"
FILE_ID_STARTS_DIFFER = "file_id_starts_differ"
ENTERED_SEVERAL = "entered_several_candidates"
FUZZY_FILES = "fuzzy_files_of_two_sources"
FUZZY_FILE_AND_ENTERED = "fuzzy_file_and_entered_of_two_sources"
OVERLAP_OTHER_SOURCE = "overlap_of_two_sources"
OVERLAP_SAME_SOURCE_FILES = "overlap_in_one_source_files"
OVERLAP_SAME_SOURCE_FILE_AND_ENTERED = "overlap_in_one_source_file_and_entered"
OVERLAP_SAME_SOURCE_ENTERED = "overlap_in_one_source_entered"
# Stored rows only (``merge_store``): two workouts that exist and should be one. Left for part 4b.
NEEDS_MERGE = "two_existing_workouts"
COUNTED = (FILE_ID_SAME_SOURCE, FILE_ID_STARTS_DIFFER, ENTERED_SEVERAL, FUZZY_FILES, FUZZY_FILE_AND_ENTERED,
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
    read the file (an entry without a file always counts as read). The times are epoch seconds (UTC)."""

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


def _order(member: Member) -> tuple[int, str, bool, str, str]:
    """The fixed order of members: the best copy first. Whatever order the facts come in, the answer is the
    same."""
    return (rank(member.source, member.fmt, entered=member.entered), member.source, member.entered,
            member.sha256, member.ref)


@dataclass(frozen=True)
class Group:
    """One workout: its members (the best copy first), the primary among them, and why they are together."""

    members: tuple[Member, ...]
    tier: str  # one of ``TIERS``: the strongest reason this workout has more than one record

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
        """What a file's link to the workout says (``ActivitySource.tier``): the same file_id when the workout
        has several contents; else alone (the same bytes in two exports are one stored file, one link)."""
        return TIER_SAME_FILE_ID if len(self.contents) > 1 else TIER_ALONE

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


def _contents(files: Sequence[Member]) -> dict[str, list[Member]]:
    """The file members by content, each list in the fixed order."""
    found: dict[str, list[Member]] = {}
    for member in files:
        found.setdefault(member.sha256, []).append(member)
    return found


def _file_groups(files: Sequence[Member]) -> tuple[list[Group], list[Counted], list[str]]:
    contents = _contents(files)
    read = {sha: members for sha, members in contents.items() if any(m.read for m in members)}
    not_read = [m.ref for sha, members in contents.items() if sha not in read for m in members]
    by_key: dict[tuple[int, float], list[str]] = {}
    for sha, members in read.items():
        key = next((m.file_id for m in members if m.file_id is not None), None)
        if key is not None:
            by_key.setdefault(key, []).append(sha)
    joined: dict[str, tuple[str, ...]] = {}  # a content -> the contents of its workout
    counted: list[Counted] = []
    for shas in by_key.values():
        if len(shas) < 2:
            continue
        refs = tuple(sorted({m.ref for sha in shas for m in read[sha]}))
        per_source = Counter(source for sha in shas for source in {m.source for m in read[sha]})
        if any(count > 1 for count in per_source.values()):
            counted.append(Counted(FILE_ID_SAME_SOURCE, refs))
            continue
        starts = [next((m.start for m in read[sha] if m.start is not None), None) for sha in shas]
        known = [start for start in starts if start is not None]
        if len(known) < len(starts) or max(known) - min(known) > START_TOLERANCE_S:
            counted.append(Counted(FILE_ID_STARTS_DIFFER, refs))
            continue
        for sha in shas:
            joined[sha] = tuple(shas)
    groups: list[Group] = []
    done: set[str] = set()
    for sha, members in read.items():
        if sha in done:
            continue
        together = joined.get(sha, (sha,))
        done.update(together)
        all_members = sorted((m for one in together for m in read[one]), key=_order)
        if len(together) > 1:
            tier = TIER_SAME_FILE_ID
        elif len({m.source for m in members}) > 1:
            tier = TIER_SAME_BYTES
        else:
            tier = TIER_ALONE
        groups.append(Group(tuple(all_members), tier))
    return groups, counted, not_read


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


def _entered_groups(entered: Sequence[Member]) -> tuple[list[Group], list[Counted]]:
    spans = [(index, member.span) for index, member in enumerate(entered)]
    comparable = [(index, span) for index, span in spans if span is not None]
    by_index = dict(comparable)
    candidates: dict[int, list[int]] = {index: [] for index, _ in comparable}
    for first, second in _near_pairs(comparable):
        if entered[first].source != entered[second].source and fuzzy_match(by_index[first], by_index[second]):
            candidates[first].append(second)
            candidates[second].append(first)
    groups: list[Group] = []
    counted: list[Counted] = []
    paired: set[int] = set()
    for index, found in sorted(candidates.items()):
        for other in found:
            if other < index:
                continue
            if found == [other] and candidates[other] == [index]:
                paired.update((index, other))
                members = sorted((entered[index], entered[other]), key=_order)
                groups.append(Group(tuple(members), TIER_ENTERED_PAIR))
            else:
                counted.append(Counted(ENTERED_SEVERAL, tuple(sorted((entered[index].ref,
                                                                      entered[other].ref)))))
    groups.extend(Group((member,), TIER_ALONE) for index, member in enumerate(entered) if index not in paired)
    return groups, counted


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
    file_groups, counted, not_read = _file_groups([m for m in ordered if not m.entered])
    entered_groups, entered_counted = _entered_groups([m for m in ordered if m.entered])
    groups = sorted([*file_groups, *entered_groups], key=_group_order)
    counted = [*counted, *entered_counted, *_overlaps(groups)]
    return Decision(tuple(groups), tuple(sorted(counted, key=lambda item: (item.code, item.refs))),
                    tuple(sorted(set(not_read))))


def best(members: Iterable[Member]) -> Member | None:
    """The primary among members that are one workout already (stored so): the best-ranked one the engine
    read. None: none of them was read."""
    read = sorted((member for member in members if member.read), key=_order)
    return read[0] if read else None
