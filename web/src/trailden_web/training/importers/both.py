"""Both exports together (importer parts 4a and 4b): the dry run (what the real import of Strava's and
Garmin's archives would make of them **as one**, before anything is imported for real) and the real import
of both (``import_for_real``: both exports checked before the first write, then Strava's, then Garmin's).

It prints each export's own dry run (``strava.dry_run_report``, ``garmin.dry_run_report`` with its compare),
then **the merge section**: the merge's own rule (``merge.decide``) over the records of both exports as the
import would store them (``strava.merge_members`` + ``garmin.merge_members``), as if both went into an empty
database. The rule is the one processing and the importers decide through, so the numbers are what the
import does (a test compares them with the stored rows after a real import of both, in either order).

Under the merge's title, one line says whether the real import would be refused, and by which export's
fixed code (``refusal_line``: ``layout_changed``, ``list_file_refused``, ``units_not_confirmed``, ...; the
real imports ask the same ``refusal``). The merge section (``merge_sections``, pure: a ``merge.Decision`` and
two tables by sha256):

- the rule's own summary (``Decision.summary``): workouts, their tiers, primaries, files not read, what is
  counted and not joined;
- the workouts by what they hold: in both exports, only Garmin's, only Strava's, each with a file or without;
- Garmin's files by how they linked to Garmin's list (``garmin.link_kinds``: within 5 s or by name, only
  within 1 min by the second pass, ambiguous or conflict, no entry), each in a workout with a Strava file or
  Garmin's only;
- how the same recording in other bytes differs (tier ``same_file_id``, Garmin's file against Strava's):
  the starts, the elapsed times, the distances, and which file has more samples (the engine's count, kept
  from the one reading of each file);
- **the same workout twice in one export, joined** (tier ``same_source_twice``, part 4b): how many workouts,
  by the export that holds it twice and the kind (files, entries without a file), how many extra copies stay
  attached, and what picked the copy that shows (a FIT over a GPX or TCX, the other export's better-ranked
  file, more samples, or the fixed tie break);
- **the overlaps inside one export that stay counted, not joined**, by export and kind (files, a file and an
  entry, entries), each split into "starts within 2 min, same family" (what the rule joins when it is two
  files or two entries: a line there that is not 0 is a file and an entry of one export, or a chain) and
  "other overlap". Two workouts that are each in both exports overlap inside both: such a pair is counted
  once, on lines of its own ("both exports"), so the lines add up to the rule's three
  ``overlap_in_one_source_*`` counts (the first line).

The bucket words (our choices): a time difference under a millisecond is "0 s"; a distance that is none or
0 is "missing" (the fuzzy rule's reading, ``compare``); a distance difference is a share of the larger one.

Only counts and fixed words leave this module: no name, date, id, serial number, sha256, path or value.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping

from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import merge
from trailden_web.training.codes import TIER_SAME_FILE_ID, TIER_SAME_SOURCE_TWICE, ConnectionKind
from trailden_web.training.importers import garmin, strava
from trailden_web.training.importers.compare import START_WINDOW_S
from trailden_web.training.importers.strava import Report

GARMIN = ConnectionKind.GARMIN_EXPORT.value
STRAVA = ConnectionKind.STRAVA_ARCHIVE.value
Lines = tuple[tuple[str, int], ...]
Sections = tuple[tuple[str, Lines], ...]

_SAME_TIME_S = 0.001  # a time difference under this is "0 s"
TIME_BUCKETS = ((1.0, "up to 1 s"), (10.0, "up to 10 s"), (60.0, "up to 60 s"))
START_BUCKETS = (*TIME_BUCKETS, (START_WINDOW_S, "up to 120 s"))  # the rule joins none further apart
DISTANCE_BUCKETS = ((0.001, "up to 0.1 %"), (0.01, "up to 1 %"), (0.05, "up to 5 %"))
BOTH_MISSING = "both missing (none, or 0)"
ONE_MISSING = "one missing"
MORE = "more"
SAMPLES = ("Garmin's file", "Strava's file", "equal", "unknown")

OVERLAP_KINDS = ((merge.OVERLAP_SAME_SOURCE_FILES, "files"),
                 (merge.OVERLAP_SAME_SOURCE_FILE_AND_ENTERED, "a file and an entry"),
                 (merge.OVERLAP_SAME_SOURCE_ENTERED, "entries"))
SAME_START = "starts within 2 min, same family"
OTHER_OVERLAP = "other overlap"
_EXPORTS = {STRAVA: "Strava's", GARMIN: "Garmin's"}
# Two workouts each held by both exports: their overlap is inside both, printed once on lines of their own.
BOTH_EXPORTS = "both exports (each workout in both)"
BOTH_EXPORTS_TWICE = "both exports (each holds it twice)"

TITLE = "TRAILDEN BOTH IMPORTS"
REAL_IMPORT = "the real import"


# ------------------------------------------------------------------ the merge section (pure)


def _bucket(difference: float, buckets: Iterable[tuple[float, str]]) -> str:
    if difference < _SAME_TIME_S:
        return "0 s"
    return next((label for limit, label in buckets if difference <= limit), MORE)


def _distance_bucket(garmin_m: float | None, strava_m: float | None) -> str:
    one, two = garmin_m or 0.0, strava_m or 0.0
    if one <= 0 and two <= 0:
        return BOTH_MISSING
    if one <= 0 or two <= 0:
        return ONE_MISSING
    share = abs(one - two) / max(one, two)
    return next((label for limit, label in DISTANCE_BUCKETS if share <= limit), MORE)


def _counted(counter: Counter[str], order: Iterable[str]) -> Lines:
    """Every key of ``order`` (0 when absent), then any other key the counter has, sorted."""
    fixed = list(order)
    return (*((key, counter.get(key, 0)) for key in fixed),
            *sorted((key, value) for key, value in counter.items() if key not in fixed))


def _holds(sources: frozenset[str]) -> str:
    if GARMIN in sources and STRAVA in sources:
        return "in both exports"
    if GARMIN in sources:
        return "only Garmin's"
    return "only Strava's" if STRAVA in sources else "in another source only"


def _what_they_hold(decision: merge.Decision) -> Lines:
    found = Counter(f"{_holds(group.sources)}, {'without a file' if group.entered else 'with a file'}"
                    for group in decision.groups)
    order = [f"{holds}, {kind}" for holds in ("in both exports", "only Garmin's", "only Strava's")
             for kind in ("with a file", "without a file")]
    return _counted(found, order)


def _garmin_files(decision: merge.Decision, garmin_links: Mapping[str, str]) -> Lines:
    group_of = {member.sha256: group for group in decision.groups for member in group.members
                if member.source == GARMIN and member.sha256}
    not_read = {member_sha for member_sha in garmin_links if member_sha not in group_of}
    found: Counter[str] = Counter()
    for sha256, kind in garmin_links.items():
        group = group_of.get(sha256)
        if group is not None:
            found[f"{kind}: in a workout with a Strava file" if STRAVA in group.sources
                  else f"{kind}: Garmin's only"] += 1
    order = [f"{kind}: {where}" for kind in garmin.LINK_KINDS
             for where in ("in a workout with a Strava file", "Garmin's only")]
    return (("files (each content once)", len(garmin_links)),
            ("not read by the engine (in no workout)", len(not_read)),
            *_counted(found, order))


def _member_of(group: merge.Group, source: str) -> merge.Member | None:
    found = [member for member in group.members if member.source == source]
    return found[0] if len(found) == 1 else None


def _same_file_id(decision: merge.Decision, samples: Mapping[str, int]) -> Lines:
    groups = [group for group in decision.groups if group.tier == TIER_SAME_FILE_ID]
    start: Counter[str] = Counter()
    elapsed: Counter[str] = Counter()
    distance: Counter[str] = Counter()
    more: Counter[str] = Counter()
    other = 0  # a workout of other sources (a stored upload, say): never in a dry run of the two exports
    for group in groups:
        mine, theirs = _member_of(group, GARMIN), _member_of(group, STRAVA)
        if mine is None or theirs is None:
            other += 1
            continue
        if mine.start is not None and theirs.start is not None:
            start[_bucket(abs(mine.start - theirs.start), START_BUCKETS)] += 1
        else:
            start["unknown"] += 1
        if mine.elapsed_s is not None and theirs.elapsed_s is not None:
            elapsed[_bucket(abs(mine.elapsed_s - theirs.elapsed_s), TIME_BUCKETS)] += 1
        else:
            elapsed["unknown"] += 1
        distance[_distance_bucket(mine.distance_m, theirs.distance_m)] += 1
        one, two = samples.get(mine.sha256), samples.get(theirs.sha256)
        more[SAMPLES[3] if one is None or two is None else SAMPLES[0] if one > two
             else SAMPLES[1] if two > one else SAMPLES[2]] += 1
    time_order = ("0 s", *(label for _, label in TIME_BUCKETS), MORE)
    return (("workouts", len(groups)),
            *((("of them not one Garmin file against one Strava file (left out below)", other),)
              if other else ()),
            *((f"start difference: {label}", value) for label, value in _counted(
                start, ("0 s", *(label for _, label in START_BUCKETS)))),
            *((f"elapsed time difference: {label}", value) for label, value in _counted(elapsed, time_order)),
            *((f"distance difference: {label}", value) for label, value in _counted(
                distance, (BOTH_MISSING, ONE_MISSING, *(label for _, label in DISTANCE_BUCKETS), MORE))),
            *((f"more samples: {label}", value) for label, value in _counted(more, SAMPLES)))


TWICE_KINDS = ("files", "entries")
SHOWN_BY = ("a FIT over a GPX or TCX", "the other export's better-ranked file", "more samples",
            "the fixed tie break (the earlier start, ...)")


def _records(group: merge.Group) -> list[list[merge.Member]]:
    """A workout's records: the members of each content, and each entry without a file (the best first)."""
    found: dict[str, list[merge.Member]] = {}
    for member in group.members:
        found.setdefault(member.sha256 or f"entry {member.ref}", []).append(member)
    return list(found.values())


def _shown_by(first: merge.Member, second: merge.Member) -> str:
    """What put the workout's primary before its next record (``merge``'s order)."""
    if first.entered or merge.rank(first.source, first.fmt) == merge.rank(second.source, second.fmt):
        if not first.entered and first.source == second.source and first.fmt == second.fmt and (
                first.samples or -1) != (second.samples or -1):
            return SHOWN_BY[2]
        return SHOWN_BY[3]
    return SHOWN_BY[0] if first.source == second.source or first.fmt != merge.FORMAT_FIT else SHOWN_BY[1]


def _same_source_twice(decision: merge.Decision) -> Lines:
    groups = [group for group in decision.groups if group.tier == TIER_SAME_SOURCE_TWICE]
    where: Counter[str] = Counter()
    shown: Counter[str] = Counter()
    extra = 0
    for group in groups:
        records = _records(group)
        extra += len(records) - 1
        twice = sorted(source for source in group.sources
                       if sum(1 for record in records if any(m.source == source for m in record)) > 1)
        export = (BOTH_EXPORTS_TWICE if len(twice) > 1
                  else _EXPORTS.get(twice[0], "another source's") if twice else "another source's")
        where[f"{export}, {TWICE_KINDS[group.entered]}"] += 1
        shown[_shown_by(records[0][0], records[1][0])] += 1
    order = [f"{export}, {kind}" for export in (_EXPORTS[STRAVA], _EXPORTS[GARMIN], BOTH_EXPORTS_TWICE)
             for kind in TWICE_KINDS]
    chains = sum(1 for item in decision.counted if item.code == merge.SAME_SOURCE_CHAIN)
    return (("workouts", len(groups)),
            *((f"twice in {label}", value) for label, value in _counted(where, order)),
            ("extra copies, stored and attached to their workout", extra),
            *((f"the copy that shows was picked by: {label}", value)
              for label, value in _counted(shown, SHOWN_BY)),
            ("chains (three records in a row, the ends over 2 min apart): not joined, counted", chains))


def _overlaps(decision: merge.Decision) -> Lines:
    index_of = {ref: index for index, group in enumerate(decision.groups) for ref in group.refs}
    kinds = dict(OVERLAP_KINDS)
    found: Counter[str] = Counter()
    for item in decision.counted:
        if item.code not in kinds:
            continue
        places = sorted({index_of[ref] for ref in item.refs if ref in index_of})
        if len(places) != 2:
            found["not two workouts"] += 1  # pragma: no cover - the rule counts pairs of workouts
            continue
        one, two = (decision.groups[place] for place in places)
        shared = one.sources & two.sources
        export = BOTH_EXPORTS if len(shared) > 1 else _EXPORTS.get(next(iter(shared)), "another source's")
        first, second = one.primary, two.primary
        same = (first.start is not None and second.start is not None
                and abs(first.start - second.start) <= START_WINDOW_S and first.family == second.family)
        found[f"{export}, {kinds[item.code]}: {SAME_START if same else OTHER_OVERLAP}"] += 1
    order = [f"{export}, {kind}: {split}" for export in (_EXPORTS[STRAVA], _EXPORTS[GARMIN], BOTH_EXPORTS)
             for _, kind in OVERLAP_KINDS for split in (SAME_START, OTHER_OVERLAP)]
    return (("overlaps inside one export left counted", sum(found.values())), *_counted(found, order))


def merge_sections(decision: merge.Decision, garmin_links: Mapping[str, str],
                   samples: Mapping[str, int]) -> Sections:
    """The merge section (the module's text) of a decision over both exports' records. ``garmin_links``: how
    each of Garmin's stored files linked to Garmin's list, by sha256 (``garmin.link_kinds``); ``samples``:
    each file's sample count, by sha256 (only files the engine read). Keyed by content, never by a member's
    ``ref``, so the same function reads a decision over the stored rows too."""
    return (
        ("the merge: the rule over both exports, as if both went into an empty database", decision.summary()),
        ("the merge: the workouts by what they hold", _what_they_hold(decision)),
        ("the merge: Garmin's files by how they linked to Garmin's list (each content once)",
         _garmin_files(decision, garmin_links)),
        ("the merge: the same recording in other bytes (same_file_id), Garmin's file against Strava's",
         _same_file_id(decision, samples)),
        ("the merge: the same workout twice in one export (same_source_twice): joined",
         _same_source_twice(decision)),
        ("the merge: overlaps inside one export that stay counted, not joined", _overlaps(decision)),
    )


# ------------------------------------------------------------------ from the two analyses


def samples_of(strava_analysis: strava.Analysis, garmin_analysis: garmin.Analysis) -> dict[str, int]:
    """Each content's sample count as the engine read it (each file was read once, by its analysis)."""
    found = {facts.sha256: facts.samples for facts in strava_analysis.files.values()
             if facts.sha256 and facts.samples is not None}
    found.update((content.facts.sha256, content.facts.samples) for content in garmin_analysis.contents
                 if content.facts.sha256 and content.facts.samples is not None)
    return found


def decide(strava_analysis: strava.Analysis, garmin_analysis: garmin.Analysis) -> merge.Decision:
    """The merge's rule over both exports' records as the import would store them."""
    return merge.decide([*strava.merge_members(strava_analysis), *garmin.merge_members(garmin_analysis)])


def refusals(strava_analysis: strava.Analysis, garmin_analysis: garmin.Analysis) -> list[str]:
    """Why the real import of both would be refused before it writes anything: each export's own fixed code
    (``strava.refusal``, ``garmin.refusal``: what the real imports themselves ask), with whose it is. Empty:
    neither. No value."""
    return [f"{name} {code}" for name, code in (("Strava's", strava.refusal(strava_analysis)),
                                                ("Garmin's", garmin.refusal(garmin_analysis)))
            if code is not None]


def refusal_line(strava_analysis: strava.Analysis, garmin_analysis: garmin.Analysis) -> str:
    """One line: whether the real import would be refused, and by which export's fixed code (``refusals``)."""
    found = refusals(strava_analysis, garmin_analysis)
    if not found:
        return f"{REAL_IMPORT}: would not be refused"
    return f"{REAL_IMPORT}: would be refused: {', '.join(found)}"


class BothRefused(Exception):
    """The real import of both can't run: nothing was written. ``found``: ``refusals``' fixed words."""

    def __init__(self, found: list[str]) -> None:
        self.found = found
        super().__init__(", ".join(found))


# What an import wrote, of its counts (``strava.import_for_real``, ``garmin.import_for_real``): any of these
# above 0 is a row or a file written. The others count what was found as it is.
WROTE = ("files_new", "files_refused_kept", "records_new", "records_updated",
         "files_stored_already_new_to_this_source", "entered_new", "entered_joined", "entered_renamed",
         "entered_unpaired", "entered_merged", "simple_new", "simple_joined", "simple_renamed",
         "simple_unpaired", "simple_merged")


def wrote_nothing(*counts: Mapping[str, int]) -> bool:
    """Whether these imports wrote nothing: every file and record was stored already, as it is."""
    return not any(found.get(key, 0) for found in counts for key in WROTE)


def import_for_real(athlete: Athlete, strava_analysis: strava.Analysis,
                    garmin_analysis: garmin.Analysis) -> tuple[dict[str, int], dict[str, int]]:
    """The real import of both exports (importer part 4b; Ákos: both go in together): **both are checked
    before the first write** (``refusals``: the layout, the kind, the list files, the units; ``BothRefused``
    when either would be refused, and nothing is written), then Strava's export is imported, then Garmin's,
    each through its own real path. Returns each one's counts (Strava's, Garmin's). The order only decides
    which import stores a file both hold: the merge ends the same either way, and after importing again."""
    found = refusals(strava_analysis, garmin_analysis)
    if found:
        raise BothRefused(found)
    from_strava = strava.import_for_real(athlete, strava_analysis)
    from_garmin = garmin.import_for_real(athlete, garmin_analysis)
    return from_strava, from_garmin


def real_title(strava_number: int, garmin_number: int) -> str:
    return (f"{TITLE}, REAL: Strava's archive #{strava_number} and Garmin's archive #{garmin_number}, "
            f"engine {ENGINE_VERSION}.")


def counts_text(title: str, counts: Mapping[str, int]) -> str:
    """One import's counts as the real import prints them: a title, then ``  key: count``."""
    return "\n".join([title, *(f"  {key}: {value}" for key, value in counts.items())])


def merge_report(strava_analysis: strava.Analysis, garmin_analysis: garmin.Analysis, *, strava_number: int,
                 garmin_number: int) -> Report:
    sections = merge_sections(decide(strava_analysis, garmin_analysis), garmin.link_kinds(garmin_analysis),
                              samples_of(strava_analysis, garmin_analysis))
    return Report(f"{TITLE}, THE MERGE: Strava's archive #{strava_number} and Garmin's archive "
                  f"#{garmin_number} as one. Nothing was written.\n"
                  f"{refusal_line(strava_analysis, garmin_analysis)}", sections)


def dry_run_text(strava_analysis: strava.Analysis, garmin_analysis: garmin.Analysis, *,
                 strava_matched: dict[str, int] | None, garmin_matched: dict[str, int] | None,
                 strava_number: int, garmin_number: int) -> str:
    """What the command prints: a title, each export's own dry run (Garmin's with its compare), then the
    merge. ``*_matched``: each importer's ``match_stored`` (None: no athlete yet)."""
    own_strava = strava.dry_run_report(strava_analysis, strava_matched, number=strava_number)
    own_garmin = garmin.dry_run_report(garmin_analysis, garmin_matched, number=garmin_number,
                                       compared=garmin.compare(garmin_analysis, strava_analysis),
                                       compare_number=strava_number)
    merged = merge_report(strava_analysis, garmin_analysis, strava_number=strava_number,
                          garmin_number=garmin_number)
    title = (f"{TITLE}, DRY RUN: Strava's archive #{strava_number} and Garmin's archive #{garmin_number}, "
             f"engine {ENGINE_VERSION}. Nothing was written.")
    return "\n".join((title, "", own_strava.to_text(), own_garmin.to_text(), merged.to_text()))
