"""The merge's rule and what it does to the stored rows (importer parts 4a and 4b): ``training.merge``
(pure), ``merge_store`` and ``merge_entered``, the join in ``processing``, the simple pair in the importers,
the same workout twice in one export.

Made-up data only: files built with ``trailden_engine.testing.synth``. The tests on the made-up exports are in
``test_training_merge_exports.py``.
"""

from __future__ import annotations

import json
import random
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import permutations
from typing import Any

import psycopg
import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from procrastinate.contrib.django import app
from training_helpers import ORIGIN, T0, queued, ride, run, run_jobs, run_jobs_with_rereads_lost, scratch

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.pipeline import read_activity
from trailden_engine.testing.archives import no_samples_fit
from trailden_engine.testing.synth import Leg, Scenario
from trailden_web.core.models import Athlete
from trailden_web.training import (
    activities_read,
    batches,
    display_read,
    entered,
    files,
    fitness,
    locks,
    merge,
    merge_entered,
    merge_store,
    processing,
    recompute,
    store,
)
from trailden_web.training.codes import RECORDS_AS_THEY_ARE, RECORDS_FINE, RECORDS_LEFT_OUT, ConnectionKind
from trailden_web.training.days import day_of, home_zone_of
from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.management.commands import sweep_files
from trailden_web.training.merge import Member
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityEdit,
    ActivityLoad,
    ActivitySource,
    BestEffort,
    FileOrigin,
    FitnessRecomputeMark,
    MetricSnapshot,
    RawFile,
    SourceConnection,
    SourceRecord,
    is_training,
)

STRAVA = ConnectionKind.STRAVA_ARCHIVE
GARMIN = ConnectionKind.GARMIN_EXPORT
UPLOAD = ConnectionKind.FILE_UPLOAD
SERIAL = 3_400_000_077
CLEAN = {merge.NEEDS_MERGE: 0, "stored_together_against_the_rule": 0, "primary_not_the_rules": 0,
         "workouts_with_files_and_no_primary": 0, "read_files_in_no_workout": 0}


# ------------------------------------------------------------------ the rule (no database)


def file(ref: str, source: ConnectionKind, sha: str, *, serial: int | None = SERIAL,
         created: float | None = 1000.0, start: float | None = 1000.0, fmt: str = "fit", read: bool = True,
         elapsed: float = 3600.0, family: str = "run", distance: float | None = 10_000.0,
         samples: int | None = 3600) -> Member:
    return Member(ref=ref, source=source.value, fmt=fmt, sha256=sha, fit_serial=serial, fit_created=created,
                  start=start, elapsed_s=elapsed, family=family, distance_m=distance, read=read,
                  samples=samples)


def entry(ref: str, source: ConnectionKind, start: float, *, elapsed: float = 1800.0, family: str = "swim",
          distance: float | None = 1500.0) -> Member:
    return Member(ref=ref, source=source.value, entered=True, start=start, elapsed_s=elapsed, family=family,
                  distance_m=distance)


def shape(decision: merge.Decision) -> list[tuple[tuple[str, ...], str, str]]:
    """Each workout: its refs, its primary's ref and its tier."""
    return sorted((tuple(sorted(group.refs)), group.primary.ref, group.tier) for group in decision.groups)


def codes(decision: merge.Decision) -> Counter[str]:
    return Counter(item.code for item in decision.counted)


def test_the_same_bytes_in_two_exports_are_one_workout_and_garmins_is_the_primary() -> None:
    decision = merge.decide([file("1", STRAVA, "aa"), file("1", GARMIN, "aa")])
    assert shape(decision) == [(("1",), "1", merge.TIER_SAME_BYTES)]
    group = decision.groups[0]
    assert (group.primary.source, group.link_tier, group.sources) == (
        GARMIN.value, merge.TIER_ALONE, frozenset({STRAVA.value, GARMIN.value}))
    assert decision.counted == ()


def test_the_same_file_id_joins_the_contents_whose_starts_agree() -> None:
    strava, garmin = file("s", STRAVA, "aa", start=1060.0), file("g", GARMIN, "bb")
    decision = merge.decide([strava, garmin])
    assert shape(decision) == [(("g", "s"), "g", merge.TIER_SAME_FILE_ID)]
    assert decision.groups[0].link_tier == merge.TIER_SAME_FILE_ID
    # At the tolerance: joined. A second past it: counted, not joined.
    edge = merge.decide([replace(strava, start=1000.0 + merge.START_TOLERANCE_S), garmin])
    assert len(edge.groups) == 1
    apart = merge.decide([replace(strava, start=1001.0 + merge.START_TOLERANCE_S), garmin])
    assert shape(apart) == [(("g",), "g", merge.TIER_ALONE), (("s",), "s", merge.TIER_ALONE)]
    assert codes(apart)[merge.FILE_ID_STARTS_DIFFER] == 1
    # A start that is not known agrees with nothing.
    assert codes(merge.decide([replace(strava, start=None), garmin]))[merge.FILE_ID_STARTS_DIFFER] == 1


@pytest.mark.parametrize("change", [{"serial": None}, {"serial": 0}, {"created": None}])
def test_the_strong_key_needs_both_parts(change: dict[str, Any]) -> None:
    decision = merge.decide([file("s", STRAVA, "aa", **change), file("g", GARMIN, "bb", **change)])
    assert [group.tier for group in decision.groups] == [merge.TIER_ALONE, merge.TIER_ALONE]
    assert merge.FILE_ID_STARTS_DIFFER not in codes(decision)


def test_two_strava_files_and_one_garmin_file_on_one_key_are_one_workout_when_their_starts_agree() -> None:
    """Part 4b: two files of one export on one key are the same recording too (part 4a counted them and
    joined nothing of the key)."""
    members = [file("s1", STRAVA, "aa"), file("s2", STRAVA, "bb"), file("g", GARMIN, "cc")]
    for order in permutations(members):
        decision = merge.decide(order)
        assert shape(decision) == [(("g", "s1", "s2"), "g", merge.TIER_SAME_FILE_ID)]
        assert decision.counted == ()
    # The same when one of Strava's two is the bytes Garmin holds, and with two files of one export alone.
    shared = merge.decide([file("x", STRAVA, "aa"), file("x", GARMIN, "aa"), file("s2", STRAVA, "bb")])
    assert shape(shared) == [(("s2", "x"), "x", merge.TIER_SAME_FILE_ID)]
    alone = merge.decide([file("s1", STRAVA, "aa"), file("s2", STRAVA, "bb", start=1100.0)])
    assert shape(alone) == [(("s1", "s2"), "s1", merge.TIER_SAME_FILE_ID)]
    # One start too far from the others: nothing of the key is joined by it, whatever the sources.
    for late in (file("s2", STRAVA, "bb", start=1121.0), file("g2", GARMIN, "bb", start=1121.0)):
        apart = merge.decide([file("s1", STRAVA, "aa"), file("g", GARMIN, "cc"), late])
        assert len(apart.groups) == 3
        assert codes(apart)[merge.FILE_ID_STARTS_DIFFER] == 1


def test_a_placeholder_serial_and_time_fold_nothing() -> None:
    # An app that writes one serial and one time created into every file: five unrelated workouts of two
    # sources on one key.
    members = [file(f"s{n}", STRAVA, f"a{n}", start=1000.0 + n * 86_400) for n in range(3)]
    members += [file(f"g{n}", GARMIN, f"b{n}", start=1000.0 + n * 86_400 + 7200) for n in range(2)]
    decision = merge.decide(members)
    assert len(decision.groups) == 5
    assert {group.tier for group in decision.groups} == {merge.TIER_ALONE}
    assert codes(decision)[merge.FILE_ID_STARTS_DIFFER] == 1
    # One file per source on the placeholder key, a day apart: not joined either.
    two = merge.decide([file("s", STRAVA, "aa"), file("g", GARMIN, "bb", start=1000.0 + 86_400)])
    assert len(two.groups) == 2
    assert codes(two)[merge.FILE_ID_STARTS_DIFFER] == 1


def gpx(ref: str, source: ConnectionKind, sha: str, start: float, **facts: Any) -> Member:
    """A file without a file_id (a GPX), as a phone app's recording of a workout."""
    return file(ref, source, sha, serial=None, created=None, start=start, fmt="gpx", **facts)


def test_the_same_workout_twice_in_one_export_is_one_workout() -> None:
    """Part 4b (Ákos, 9 Dec): two files of one export, the same family, whose times meet and whose starts are
    at most 2 minutes apart, are one workout; the better file shows."""
    watch, phone = file("w", STRAVA, "aa"), gpx("p", STRAVA, "bb", 1090.0)
    for order in ([watch, phone], [phone, watch]):
        decision = merge.decide(order)
        assert shape(decision) == [(("p", "w"), "w", merge.TIER_SAME_SOURCE_TWICE)]  # a FIT over a GPX
        assert decision.groups[0].link_tier == merge.TIER_SAME_SOURCE_TWICE
        assert decision.counted == ()
    # At 2 minutes: joined. A second more, another family, times that don't meet, another export: not.
    assert len(merge.decide([watch, gpx("p", STRAVA, "bb", 1120.0)]).groups) == 1
    for other in (gpx("p", STRAVA, "bb", 1121.0), gpx("p", STRAVA, "bb", 1090.0, family="ride"),
                  gpx("p", GARMIN, "bb", 1090.0)):
        assert len(merge.decide([watch, other]).groups) == 2
    short = file("w", STRAVA, "aa", elapsed=60.0)  # a false start, stopped before the other began
    apart = merge.decide([short, gpx("p", STRAVA, "bb", 1090.0)])
    assert len(apart.groups) == 2
    assert apart.counted == ()
    # What is not joined stays counted, as before.
    assert codes(merge.decide([watch, gpx("p", STRAVA, "bb", 1121.0)])) == Counter(
        {merge.OVERLAP_SAME_SOURCE_FILES: 1})


def test_the_better_file_of_one_export_is_the_primary() -> None:
    """A FIT over a GPX or TCX; inside one source and format the file with more samples; then the facts
    alone, never the caller's handle."""
    sparse, dense = (file("a", STRAVA, "aa", serial=11, samples=600),
                     file("b", STRAVA, "bb", serial=12, start=1030.0, samples=3600))
    assert merge.decide([sparse, dense]).groups[0].primary.ref == "b"
    assert merge.decide([dense, replace(sparse, samples=None)]).groups[0].primary.ref == "b"  # unknown: last
    assert merge.decide([gpx("g1", STRAVA, "cc", 1000.0, samples=9000), sparse]).groups[0].primary.ref == "a"
    # Garmin's export FIT before Strava's, however many samples Strava's copy has.
    both = merge.decide([file("x", GARMIN, "aa", samples=10), file("y", STRAVA, "bb", samples=9000)])
    assert shape(both) == [(("x", "y"), "x", merge.TIER_SAME_FILE_ID)]
    # A tie on the samples: the earlier start, then the shorter time, the shorter distance, the sha256. The
    # same answer whatever the handles are (a sha256 in the dry run, a row's id in the database).
    for one, two in (("1", "2"), ("2", "1"), ("zz", "aa")):
        first, second = file(one, STRAVA, "aa", serial=11), file(two, STRAVA, "bb", serial=12, start=1030.0)
        assert merge.decide([first, second]).groups[0].primary.sha256 == "aa"
        same = merge.decide([first, replace(second, start=1000.0)])
        assert same.groups[0].primary.sha256 == "aa"  # everything equal: the smaller sha256
    entries = [entry("n7", STRAVA, 5000.0), entry("n3", STRAVA, 5030.0)]
    renamed = [entry("r1", STRAVA, 5000.0), entry("r9", STRAVA, 5030.0)]
    for found in (entries, renamed):
        assert merge.decide(found).groups[0].primary.start == 5000.0


def test_a_group_of_stronger_tiers_takes_the_second_copy_of_one_export_too() -> None:
    """The same bytes in both exports, or the same file_id, and one export's own second copy of the
    workout: one workout, of the new tier; the primary by the rank, as ever."""
    second = gpx("p", STRAVA, "pp", 1060.0)
    same_bytes = merge.decide([file("x", STRAVA, "aa"), file("x", GARMIN, "aa"), second])
    assert shape(same_bytes) == [(("p", "x"), "x", merge.TIER_SAME_SOURCE_TWICE)]
    assert same_bytes.groups[0].primary.source == GARMIN.value
    same_id = merge.decide([file("g", GARMIN, "aa"), file("s", STRAVA, "bb", start=1010.0), second])
    assert shape(same_id) == [(("g", "p", "s"), "g", merge.TIER_SAME_SOURCE_TWICE)]
    # Garmin's own second copy, of a workout only Garmin's export has a file of.
    garmin_twice = merge.decide([file("g", GARMIN, "aa"), gpx("h", GARMIN, "hh", 1060.0)])
    assert shape(garmin_twice) == [(("g", "h"), "g", merge.TIER_SAME_SOURCE_TWICE)]
    # A second copy in Strava's export is no copy of a file only Garmin's export holds.
    assert len(merge.decide([file("g", GARMIN, "aa"), second]).groups) == 2


def test_a_chain_is_never_a_guess_every_record_of_a_workout_starts_within_two_minutes() -> None:
    """A meets B, B meets C, A and C more than 2 min apart: none of the three is joined, and it is counted;
    in any order, and whichever of them comes last."""
    a, b, c = gpx("a", STRAVA, "aa", 1000.0), gpx("b", STRAVA, "bb", 1100.0), gpx("c", STRAVA, "cc", 1200.0)
    for order in permutations([a, b, c]):
        decision = merge.decide(order)
        assert shape(decision) == [((ref,), ref, merge.TIER_ALONE) for ref in ("a", "b", "c")]
        assert codes(decision) == Counter({merge.SAME_SOURCE_CHAIN: 1, merge.OVERLAP_SAME_SOURCE_FILES: 3})
        chain = next(item for item in decision.counted if item.code == merge.SAME_SOURCE_CHAIN)
        assert chain.refs == ("a", "b", "c")
    assert len(merge.decide([a, b]).groups) == len(merge.decide([b, c]).groups) == 1  # without the third
    # The middle one is in both exports and the ends in one each: a chain all the same.
    across = merge.decide([a, file("x", STRAVA, "xx", start=1100.0), file("x", GARMIN, "xx", start=1100.0),
                           gpx("c", GARMIN, "cc", 1200.0)])
    assert len(across.groups) == 3
    assert codes(across)[merge.SAME_SOURCE_CHAIN] == 1
    # The stronger joins of a chain stay: Garmin's file and Strava's copy of it are one, the ends apart.
    kept = merge.decide([file("g", GARMIN, "g1", start=1100.0), file("s", STRAVA, "s1", start=1100.0),
                         gpx("a", STRAVA, "aa", 1000.0), gpx("c", STRAVA, "cc", 1220.0)])
    assert shape(kept) == [(("a",), "a", merge.TIER_ALONE), (("c",), "c", merge.TIER_ALONE),
                           (("g", "s"), "g", merge.TIER_SAME_FILE_ID)]
    assert codes(kept)[merge.SAME_SOURCE_CHAIN] == 1


def test_a_file_and_an_entry_of_one_export_are_counted_and_two_entries_of_one_are_joined() -> None:
    """The fallback taken in part 4b: a file and an entry without a file of one export stay two workouts,
    counted. Two entries of one list (a workout entered twice) are one, like the simple pair."""
    recorded = file("f", STRAVA, "aa", start=5000.0, created=5000.0, elapsed=1800.0, family="swim",
                    distance=1500.0)
    by_hand = entry("e", STRAVA, 5060.0)
    decision = merge.decide([recorded, by_hand])
    assert shape(decision) == [(("e",), "e", merge.TIER_ALONE), (("f",), "f", merge.TIER_ALONE)]
    assert codes(decision) == Counter({merge.OVERLAP_SAME_SOURCE_FILE_AND_ENTERED: 1})
    twice = merge.decide([by_hand, entry("e2", STRAVA, 5000.0)])
    assert shape(twice) == [(("e", "e2"), "e2", merge.TIER_SAME_SOURCE_TWICE)]  # the earlier start shows
    assert twice.groups[0].link_tier == merge.TIER_SAME_SOURCE_TWICE
    assert len(merge.decide([by_hand, entry("e2", STRAVA, 5000.0, family="run")]).groups) == 2
    assert len(merge.decide([by_hand, entry("e2", STRAVA, 5181.0)]).groups) == 2
    # Three entries of one list in a chain: none joined, counted.
    chain = merge.decide([entry("a", STRAVA, 5000.0), entry("b", STRAVA, 5100.0), entry("c", STRAVA, 5200.0)])
    assert len(chain.groups) == 3
    assert codes(chain)[merge.SAME_SOURCE_CHAIN] == 1


def test_the_primary_is_the_best_ranked_copy_the_engine_read() -> None:
    kinds = (GARMIN, ConnectionKind.GARMIN_API, STRAVA, UPLOAD)
    assert [merge.rank(kind.value) for kind in kinds] == [0, 1, 2, 3]
    assert merge.rank(GARMIN.value, "gpx") == merge.rank(STRAVA.value, "tcx") == 4  # after every FIT
    assert merge.rank(GARMIN.value, entered=True) < merge.rank(STRAVA.value, entered=True)
    members = [file(str(n), kind, f"a{n}") for n, kind in enumerate(kinds)]
    for count in range(len(members), 1, -1):
        assert merge.decide(members[-count:]).groups[0].primary.source == kinds[-count].value
    # A refused Garmin copy never beats a readable Strava one: it is in no workout.
    refused = merge.decide([file("s", STRAVA, "aa"), file("g", GARMIN, "bb", read=False)])
    assert shape(refused) == [(("s",), "s", merge.TIER_ALONE)]
    assert refused.not_read == ("g",)
    assert merge.best([file("s", STRAVA, "aa"), file("g", GARMIN, "bb", read=False)]) is not None
    assert merge.best([file("g", GARMIN, "bb", read=False)]) is None


def test_two_entries_without_a_file_pair_when_each_is_the_others_only_candidate() -> None:
    garmin, strava = entry("g", GARMIN, 5000.0), entry("s", STRAVA, 5060.0)
    for order in ([garmin, strava], [strava, garmin]):
        decision = merge.decide(order)
        assert shape(decision) == [(("g", "s"), "g", merge.TIER_ENTERED_PAIR)]  # Garmin's values
    # A second Strava candidate: Garmin's entry is paired with neither, and it is counted (once per pair);
    # Strava's two are the same workout twice in one list (part 4b).
    several = merge.decide([garmin, strava, entry("s2", STRAVA, 5030.0)])
    assert shape(several) == [(("g",), "g", merge.TIER_ALONE),
                              (("s", "s2"), "s2", merge.TIER_SAME_SOURCE_TWICE)]
    assert codes(several)[merge.ENTERED_SEVERAL] == 2
    # A second Strava entry that is no candidate of Garmin's (another distance) leaves the pair as it is, and
    # is Strava's own second copy: all three are one workout, with Garmin's values.
    other = merge.decide([garmin, strava, entry("s2", STRAVA, 5030.0, distance=3000.0)])
    assert shape(other) == [(("g", "s", "s2"), "g", merge.TIER_SAME_SOURCE_TWICE)]
    assert codes(other) == Counter()
    # Never two that the fuzzy rule doesn't hold for.
    assert len(merge.decide([garmin, entry("s", STRAVA, 5000.0 + 121)]).groups) == 2
    assert len(merge.decide([garmin, entry("s", STRAVA, 5060.0, family="run")]).groups) == 2
    assert len(merge.decide([garmin, entry("s", STRAVA, 5060.0, distance=3000.0)]).groups) == 2


def test_what_is_counted_and_never_joined() -> None:
    day = 86_400.0
    members = [
        # A fuzzy match between files of two sources (a GPX of the same run, 40 s later).
        file("g1", GARMIN, "a1", start=day), file("s1", STRAVA, "a2", start=day + 40, serial=None, fmt="gpx"),
        # A file and an entry without a file of the other source.
        file("g2", GARMIN, "a3", start=2 * day, created=2 * day),
        entry("s2", STRAVA, 2 * day + 60, elapsed=3600.0, family="run", distance=10_000.0),
        # Two files of one source that overlap (a phone and a watch both uploaded).
        file("s3", STRAVA, "a4", start=3 * day, created=3 * day),
        file("s4", STRAVA, "a5", start=3 * day + 600, serial=None, fmt="gpx"),
        # A file and an entry of one source that overlap; two entries of one source that overlap.
        file("s5", STRAVA, "a6", start=4 * day, created=4 * day), entry("s6", STRAVA, 4 * day + 900),
        entry("s7", STRAVA, 5 * day), entry("s8", STRAVA, 5 * day + 900),
        # Two files of two sources that overlap without matching (another sport).
        file("g9", GARMIN, "a7", start=6 * day, created=6 * day),
        file("s9", STRAVA, "a8", start=6 * day + 900, serial=None, fmt="gpx", family="ride"),
    ]
    rng = random.Random(4)  # noqa: S311 (a made-up order, not a secret)
    for _ in range(5):
        rng.shuffle(members)
        decision = merge.decide(members)
        assert len(decision.groups) == len(members)  # nothing joined
        assert codes(decision) == Counter({
            merge.FUZZY_FILES: 1, merge.FUZZY_FILE_AND_ENTERED: 1, merge.OVERLAP_SAME_SOURCE_FILES: 1,
            merge.OVERLAP_SAME_SOURCE_FILE_AND_ENTERED: 1, merge.OVERLAP_SAME_SOURCE_ENTERED: 1,
            merge.OVERLAP_OTHER_SOURCE: 1})
        by_code = {item.code: item.refs for item in decision.counted}
        assert by_code[merge.FUZZY_FILES] == ("g1", "s1")
        assert by_code[merge.OVERLAP_SAME_SOURCE_FILES] == ("s3", "s4")


def test_the_answer_does_not_depend_on_the_order_and_its_summary_is_counts_under_fixed_words() -> None:
    members = [file("x", STRAVA, "aa"), file("x", GARMIN, "aa"),
               file("s", STRAVA, "bb", created=2000.0, start=2000.0),
               file("g", GARMIN, "cc", created=2000.0, start=2010.0),
               file("f", STRAVA, "dd", created=3000.0, start=3000.0, read=False),
               entry("eg", GARMIN, 9000.0), entry("es", STRAVA, 9100.0), entry("alone", STRAVA, 50_000.0)]
    first = merge.decide(members)
    rng = random.Random(9)  # noqa: S311 (a made-up order, not a secret)
    for _ in range(20):
        rng.shuffle(members)
        assert merge.decide(members) == first
    summary = dict(first.summary())
    assert summary["workouts"] == 4
    assert (summary["workouts, same_bytes"], summary["workouts, same_file_id"],
            summary["workouts, entered_pair"], summary["workouts, alone"]) == (1, 1, 1, 1)
    assert summary["primary, garmin_export: fit"] == 2
    assert summary["primary, garmin_export: no file"] == 1
    assert summary["files not read by the engine (in no workout)"] == 1
    assert all(f"counted, not joined: {code}" in summary for code in merge.COUNTED)
    assert first.group_of("s") is first.group_of("g")
    assert first.group_of("f") is None


def test_a_member_is_a_file_or_an_entry() -> None:
    with pytest.raises(ValueError, match="a member is a file"):
        Member(ref="1", source=STRAVA.value)
    with pytest.raises(ValueError, match="a member is a file"):
        Member(ref="1", source=STRAVA.value, entered=True, sha256="aa")


# ------------------------------------------------------------------ files in the database


def twin(start: datetime = T0, *, watts: int = 200, serial: int = SERIAL, **extra: Any) -> bytes:
    """A ride of the watch ``serial`` started at ``start``; other ``watts``: other bytes of the same recording
    (the same file_id: the made-up FIT's time created is its start)."""
    return ride(start, watts=watts, serial=serial, **extra)


def keep(athlete: Athlete, kind: ConnectionKind, *data: bytes) -> list[int]:
    """Store files as an import of ``kind`` would (their jobs are saved, not run)."""
    batch = batches.open_batch(athlete, kind)
    found = [store.store_file(athlete, one, batch).raw_file_id for one in data]
    batches.close_batch(athlete, batch)
    return found


def sha_of(data: bytes) -> str:
    return store.identify(data).sha256


LATE = timedelta(seconds=200)


def late_twin(watts: int = 215) -> bytes:
    """The key of ``twin()`` (the same watch and time created) in a file that starts 200 s later: the starts
    on the key then differ by more than the tolerance, so nothing of the key is joined by it."""
    return twin(T0 + LATE, watts=watts, time_created=T0)


def workouts(athlete: Athlete) -> list[tuple[str, tuple[tuple[str, bool, str], ...]]]:
    """Each workout: its primary's sha256, and its files (sha256, primary, tier)."""
    out = []
    for activity in Activity.objects.of(athlete):
        links = sorted((link.raw_file.sha256, link.primary, link.tier)
                       for link in ActivitySource.objects.of(athlete).filter(activity=activity)
                       .select_related("raw_file"))
        primary = [sha for sha, is_primary, _ in links if is_primary]
        assert len(primary) == 1
        assert activity.streams_path == files.streams_path(athlete.pk, primary[0])
        out.append((primary[0], tuple(links)))
    return sorted(out)


def run_jobs_shuffled(seed: int) -> None:
    """Run the queued jobs in a made-up order, until none is left."""
    app.perform_import_paths()
    rng = random.Random(seed)  # noqa: S311 (a made-up order, not a secret)
    while True:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id, task_name, args FROM procrastinate_jobs WHERE status = 'todo'")
            rows = cursor.fetchall()
            if not rows:
                return
            job_id, name, args = rng.choice(sorted(rows))
            cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [job_id])
        app.tasks[name](**(json.loads(args) if isinstance(args, str) else args))


def athletes(count: int) -> list[Athlete]:
    return [Athlete.objects.create(email=f"merge{n}@example.invalid") for n in range(count)]


@pytest.mark.django_db
def test_the_same_recording_from_two_sources_is_one_workout_whatever_the_order() -> None:
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    orders = [((STRAVA, from_strava), (GARMIN, from_garmin)), ((GARMIN, from_garmin), (STRAVA, from_strava))]
    seen = []
    for number, athlete in enumerate(athletes(6)):
        order = orders[number % 2]
        for kind, data in order:
            keep(athlete, kind, data)
            if number < 2:
                run_jobs()  # each file processed before the next comes
        if number in (2, 3):
            run_jobs()
        else:
            run_jobs_shuffled(number)
        activity = Activity.objects.of(athlete).get()
        both = (merge.TIER_SAME_FILE_ID,) * 2
        assert workouts(athlete) == [(sha_of(from_garmin), (
            *sorted([(sha_of(from_strava), False, both[0]), (sha_of(from_garmin), True, both[1])]),))]
        fields = dict(ActivitySource.objects.of(athlete).values_list("raw_file__sha256", "fields"))
        assert fields[sha_of(from_strava)] == []
        assert len(fields[sha_of(from_garmin)]) == 5
        assert activity.avg_power == pytest.approx(210.0, abs=1.0)  # Garmin's copy
        assert processing.source_raw_file(activity).sha256 == sha_of(from_garmin)
        assert merge_entered.audit(athlete.pk) == CLEAN
        load = ActivityLoad.objects.of(athlete).get()
        seen.append((activity.avg_power, activity.distance_m, load.picked_points,
                     BestEffort.objects.of(athlete).get().data))
        assert MetricSnapshot.objects.of(athlete).count() == len(scratch(athlete)) > 0
        # The secondary wrote no streams of its own unless it was the primary first (then the sweep's).
        if number in (1, 3):  # Garmin's copy was stored and processed first
            assert not files.absolute(files.streams_path(athlete.pk, sha_of(from_strava))).exists()
    assert all(one == seen[0] for one in seen)


@pytest.mark.django_db
def test_an_edit_on_a_strava_first_workout_survives_garmins_copy_becoming_primary(athlete: Athlete) -> None:
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    keep(athlete, STRAVA, from_strava)
    run_jobs()
    activity = Activity.objects.of(athlete).get()
    assert processing.save_edit(activity, name="My own name", sport_override="run", rpe=7.0) == "worked_out"
    run_jobs()
    keep(athlete, GARMIN, from_garmin)
    run_jobs()
    after = Activity.objects.of(athlete).get()
    assert after.pk == activity.pk  # the same row, rewritten
    assert after.created_at == activity.created_at
    assert after.avg_power == pytest.approx(210.0, abs=1.0)
    assert after.streams_path == files.streams_path(athlete.pk, sha_of(from_garmin))
    edit = ActivityEdit.objects.of(athlete).get()
    assert (edit.activity_id, edit.name, edit.sport_override, edit.rpe) == (activity.pk, "My own name", "run",
                                                                           7.0)
    # The rows of the new primary are worked out with his edit: his sport counts.
    assert BestEffort.objects.of(athlete).get().family == "run"
    assert ActivityLoad.objects.of(athlete).get().family == "run"
    detail = activities_read.detail(athlete, activity.pk)
    assert detail is not None
    assert (detail.workout.name, detail.workout.sport, detail.outdated) == ("My own name", "run", False)
    chart = display_read.chart(athlete, activity.pk)
    assert chart is not None
    assert (chart.problem, chart.chart is not None) == ("", True)
    assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_stravas_name_shows_on_a_workout_garmin_is_the_primary_of(athlete: Athlete) -> None:
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    (strava_file,), (garmin_file,) = keep(athlete, STRAVA, from_strava), keep(athlete, GARMIN, from_garmin)
    named = ((STRAVA, strava_file, "Strava's title"), (GARMIN, garmin_file, "Garmin's"))
    for kind, raw_file_id, name in named:
        SourceRecord.objects.create(athlete=athlete, connection=SourceConnection.objects.of(athlete).get(
            kind=kind.value), source_id="77", raw_file_id=raw_file_id, name=name)
    run_jobs()
    assert [w.name for w in activities_read.page(athlete).items] == ["Strava's title"]


@pytest.mark.django_db
def test_three_files_on_one_key_are_one_workout_whatever_the_order() -> None:
    """Part 4b: two Strava files and Garmin's file of one recording (the same key, the same start) are one
    workout with three files, Garmin's the primary (part 4a kept them as three workouts and counted them)."""
    contents = {"s1": (STRAVA, twin(watts=200)), "s2": (STRAVA, twin(watts=205)),
                "g": (GARMIN, twin(watts=210))}
    garmin = sha_of(contents["g"][1])
    expected = [(garmin, tuple(sorted((sha_of(data), sha_of(data) == garmin, merge.TIER_SAME_FILE_ID)
                                      for _, data in contents.values())))]
    for number, (athlete, order) in enumerate(zip(athletes(12), [*permutations(contents)] * 2,
                                                  strict=True)):
        for key in order:
            keep(athlete, *contents[key])
            if number < 6:
                run_jobs()  # one after the other
        run_jobs_shuffled(number)
        assert workouts(athlete) == expected, order
        assert merge_entered.audit(athlete.pk) == CLEAN
        assert merge_entered.stored_decision(athlete.pk).counted == ()
        assert Activity.objects.of(athlete).count() == ActivityLoad.objects.of(athlete).count() == 1
        assert queued() == []


@pytest.mark.django_db
def test_a_file_whose_start_is_off_its_key_takes_the_key_apart_whatever_the_order() -> None:
    """The split, as it still happens: Strava's and Garmin's copy of one recording are one workout until a
    third file of the key comes whose start is more than 2 minutes off (an app's placeholder serial and
    time): then nothing of the key is joined by it. Three workouts, in any order."""
    contents = {"s": (STRAVA, twin(watts=200)), "g": (GARMIN, twin(watts=210)), "late": (STRAVA, late_twin())}
    expected = sorted((sha_of(data), ((sha_of(data), True, merge.TIER_ALONE),))
                      for _, data in contents.values())
    for number, (athlete, order) in enumerate(zip(athletes(12), [*permutations(contents)] * 2,
                                                  strict=True)):
        for key in order:
            keep(athlete, *contents[key])
            if number < 6:
                run_jobs()  # one after the other: a pair is joined, then split when the third comes
        run_jobs_shuffled(number)
        assert workouts(athlete) == expected, order
        assert merge_entered.audit(athlete.pk) == CLEAN
        decision = merge_entered.stored_decision(athlete.pk)
        assert Counter(item.code for item in decision.counted)[merge.FILE_ID_STARTS_DIFFER] == 1
        assert Activity.objects.of(athlete).count() == ActivityLoad.objects.of(athlete).count() == 3
        assert queued() == []


# ------------------------------------------------------------------ the same workout twice in one export


def all_orders(contents: dict[str, tuple[ConnectionKind, bytes]], label: str) -> list[tuple[Athlete, Any]]:
    """Every order of storing ``contents``, twice: with every job run after each file, and with all the jobs
    in a made-up order at the end. The athletes, each with the order it was stored in."""
    orders = [*permutations(contents)] * 2
    found = []
    for number, order in enumerate(orders):
        athlete = Athlete.objects.create(email=f"{label}{number}@example.invalid")
        for key in order:
            keep(athlete, *contents[key])
            if number < len(orders) // 2:
                run_jobs()
        run_jobs_shuffled(number)
        assert queued() == [], order
        found.append((athlete, order))
    return found


def one_workout(contents: dict[str, tuple[ConnectionKind, bytes]], primary: str,
                tier: str) -> list[tuple[str, tuple[tuple[str, bool, str], ...]]]:
    """``workouts`` of one workout holding all of ``contents``."""
    first = sha_of(contents[primary][1])
    return [(first, tuple(sorted((sha_of(data), sha_of(data) == first, tier)
                                 for _, data in contents.values())))]


@pytest.mark.django_db
def test_two_files_of_one_export_within_two_minutes_are_one_workout_whatever_the_order() -> None:
    """Part 4b: a watch's FIT and a phone's GPX of one run, both in Strava's export, 60 s apart (the GPX has
    no file_id: found by its start). The FIT shows. In two exports they stay two workouts, as before."""
    contents = {"fit": (STRAVA, run(T0, serial_number=SERIAL)),
                "gpx": (STRAVA, run(T0 + timedelta(seconds=60), fmt="gpx"))}
    seen = []
    for athlete, order in all_orders(contents, "pair"):
        assert workouts(athlete) == one_workout(contents, "fit", merge.TIER_SAME_SOURCE_TWICE), order
        assert merge_entered.audit(athlete.pk) == CLEAN
        activity = Activity.objects.of(athlete).get()
        seen.append((activity.sample_count, activity.distance_m, ActivityLoad.objects.of(athlete).get()
                     .picked_points, BestEffort.objects.of(athlete).get().data))
        assert MetricSnapshot.objects.of(athlete).count() == len(scratch(athlete)) > 0
        samples = dict(RawFile.objects.of(athlete).values_list("format", "read_samples"))
        assert samples["fit"] == activity.sample_count
        assert samples["gpx"] is not None
    assert all(one == seen[0] for one in seen)
    apart = {"fit": (GARMIN, contents["fit"][1]), "gpx": contents["gpx"]}
    for athlete, _ in all_orders(apart, "apart")[:2]:
        assert len(workouts(athlete)) == 2
        assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_of_two_fit_files_of_one_export_the_one_with_more_samples_shows() -> None:
    contents = {"sparse": (STRAVA, run(T0, serial_number=SERIAL, record_every_s=5)),
                "dense": (STRAVA, run(T0 + timedelta(seconds=30), serial_number=SERIAL + 1))}
    for athlete, order in all_orders(contents, "samples"):
        assert workouts(athlete) == one_workout(contents, "dense", merge.TIER_SAME_SOURCE_TWICE), order
        counts = dict(RawFile.objects.of(athlete).values_list("sha256", "read_samples"))
        assert counts[sha_of(contents["dense"][1])] > counts[sha_of(contents["sparse"][1])] > 0
        assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_an_edit_survives_the_second_copy_of_one_export_becoming_the_primary(athlete: Athlete) -> None:
    gpx, fit = run(T0 + timedelta(seconds=60), fmt="gpx"), run(T0, serial_number=SERIAL)
    keep(athlete, STRAVA, gpx)
    run_jobs()
    activity = Activity.objects.of(athlete).get()
    assert processing.save_edit(activity, name="My own name", sport_override="ride", rpe=7.0) == "worked_out"
    run_jobs()
    keep(athlete, STRAVA, fit)
    run_jobs()
    after = Activity.objects.of(athlete).get()
    assert (after.pk, after.created_at) == (activity.pk, activity.created_at)  # the same row, rewritten
    assert after.start_time == T0
    assert after.streams_path == files.streams_path(athlete.pk, sha_of(fit))
    edit = ActivityEdit.objects.of(athlete).get()
    assert (edit.activity_id, edit.name, edit.sport_override, edit.rpe) == (activity.pk, "My own name",
                                                                           "ride", 7.0)
    assert BestEffort.objects.of(athlete).get().family == "ride"
    assert ActivityLoad.objects.of(athlete).get().family == "ride"
    detail = activities_read.detail(athlete, activity.pk)
    assert detail is not None
    assert (detail.workout.name, detail.workout.sport, detail.outdated) == ("My own name", "ride", False)
    assert workouts(athlete) == one_workout({"fit": (STRAVA, fit), "gpx": (STRAVA, gpx)}, "fit",
                                            merge.TIER_SAME_SOURCE_TWICE)
    assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_a_chain_of_three_files_of_one_export_stays_three_workouts_whatever_the_order() -> None:
    """A meets B, B meets C, A and C more than 2 min apart: joined in pairs as they come, taken apart when
    the third is read. Three workouts, counted, in any order."""
    contents = {name: (STRAVA, run(T0 + timedelta(seconds=seconds), fmt="gpx"))
                for name, seconds in (("a", 0), ("b", 100), ("c", 200))}
    expected = sorted((sha_of(data), ((sha_of(data), True, merge.TIER_ALONE),))
                      for _, data in contents.values())
    for athlete, order in all_orders(contents, "chain"):
        assert workouts(athlete) == expected, order
        assert merge_entered.audit(athlete.pk) == CLEAN
        counted = Counter(item.code for item in merge_entered.stored_decision(athlete.pk).counted)
        assert counted[merge.SAME_SOURCE_CHAIN] == 1
        assert Activity.objects.of(athlete).count() == ActivityLoad.objects.of(athlete).count() == 3


@pytest.mark.django_db
def test_a_file_read_last_that_connects_two_workouts_makes_them_one_whatever_the_order() -> None:
    """Garmin's file, Strava's copy of it in other bytes (the same key) and Strava's own second recording
    of the workout (another watch, 60 s later): one workout by the rule. When Strava's copy is read last, the
    other two are two workouts that exist: they are made one (the emptied row deleted), so the end is the
    same in every order."""
    contents = {"garmin": (GARMIN, twin(watts=210)), "copy": (STRAVA, twin(watts=200)),
                "other": (STRAVA, ride(T0 + timedelta(seconds=60), watts=190, serial=SERIAL + 5))}
    seen = []
    for athlete, order in all_orders(contents, "bridge"):
        assert workouts(athlete) == one_workout(contents, "garmin", merge.TIER_SAME_SOURCE_TWICE), order
        assert merge_entered.audit(athlete.pk) == CLEAN
        activity = Activity.objects.of(athlete).get()
        assert activity.avg_power == pytest.approx(210.0, abs=1.0)
        seen.append((ActivityLoad.objects.of(athlete).get().picked_points,
                     BestEffort.objects.of(athlete).get().data,
                     [(r.date, r.scope, r.key, r.value) for r in
                      MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key")]))
        assert MetricSnapshot.objects.of(athlete).count() == len(scratch(athlete)) > 0
    assert all(one == seen[0] for one in seen)


@pytest.mark.django_db
def test_a_source_noted_later_makes_two_workouts_one_and_a_lost_settle_is_put_right(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """An upload and Strava's own recording of one workout are two workouts; Strava's export turns out to
    hold the uploaded bytes too: they are the same workout twice in one export now. The settle job makes
    them one; when that job is lost, a plain recompute does."""
    uploaded = ride(T0, watts=200, serial=SERIAL)
    other = ride(T0 + timedelta(seconds=60), watts=190, serial=SERIAL + 5)
    (uploaded_file,) = keep(athlete, UPLOAD, uploaded)
    keep(athlete, STRAVA, other)
    run_jobs()
    assert len(workouts(athlete)) == 2
    assert merge_store.add_origins(athlete, STRAVA, [uploaded_file]) == [uploaded_file]
    with monkeypatch.context() as patch:
        patch.setattr(merge_store, "settle", lambda athlete_id, raw_file_id: None)  # the job lost
        run_jobs()
    assert merge_entered.audit(athlete.pk) == {**CLEAN, merge.NEEDS_MERGE: 1}
    assert len(merge_store.files_wanting_reading(athlete.pk)) == 1
    recompute.recompute_stale(athlete.pk)
    run_jobs()
    contents = {"uploaded": (STRAVA, uploaded), "other": (STRAVA, other)}
    assert workouts(athlete) == one_workout(contents, "uploaded", merge.TIER_SAME_SOURCE_TWICE)
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert merge_store.files_wanting_reading(athlete.pk) == []
    # The settle job itself, on another athlete: the same end.
    second = Athlete.objects.create(email="settled@example.invalid")
    (uploaded_file,) = keep(second, UPLOAD, uploaded)
    keep(second, STRAVA, other)
    run_jobs()
    merge_store.add_origins(second, STRAVA, [uploaded_file])
    run_jobs()
    assert workouts(second) == workouts(athlete)
    assert merge_entered.audit(second.pk) == CLEAN


@pytest.mark.django_db
def test_a_placeholder_serial_shared_by_unrelated_workouts_joins_nothing(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    # Unrelated workouts of one watch: the same serial, another time created each. Nothing shares a key.
    keep(athlete, STRAVA, twin(T0), twin(T0 + timedelta(days=1)))
    keep(athlete, GARMIN, twin(T0 + timedelta(days=2), watts=210))
    run_jobs()
    assert Activity.objects.of(athlete).count() == 3

    # An app that writes one serial AND one time created into every file: one key, starts days apart.
    placeholder = datetime(2020, 1, 1, tzinfo=UTC)

    def with_placeholder(data: bytes) -> Any:
        engine = read_activity(data)
        return replace(engine, identity=replace(engine.identity, serial_number=1, time_created=placeholder))

    monkeypatch.setattr(processing, "read_activity", with_placeholder)
    keep(athlete, STRAVA, twin(T0 + timedelta(days=10), watts=220))
    keep(athlete, GARMIN, twin(T0 + timedelta(days=11), watts=230))
    run_jobs()
    assert Activity.objects.of(athlete).count() == 5
    assert set(ActivitySource.objects.of(athlete).values_list("primary", "tier")) == {(True, "alone")}
    assert RawFile.objects.of(athlete).filter(fit_serial_number=1, fit_time_created=placeholder).count() == 2
    decision = merge_entered.stored_decision(athlete.pk)
    assert Counter(item.code for item in decision.counted)[merge.FILE_ID_STARTS_DIFFER] == 1
    assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_a_refused_garmin_copy_never_beats_a_readable_strava_one(athlete: Athlete,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    refused = {sha_of(from_garmin)}

    def refusing(data: bytes) -> Any:
        if sha_of(data) in refused:
            raise EngineError(ErrorCode.NO_SAMPLES, Stage.FIT)
        return read_activity(data)

    monkeypatch.setattr(processing, "read_activity", refusing)
    pair = ((GARMIN, from_garmin), (STRAVA, from_strava))
    for order in (pair, pair[::-1]):
        for kind, data in order:
            keep(athlete, kind, data)
        run_jobs()
    assert workouts(athlete) == [(sha_of(from_strava), ((sha_of(from_strava), True, "alone"),))]
    failed = RawFile.objects.of(athlete).get(sha256=sha_of(from_garmin))
    assert (failed.status, failed.error_code) == ("failed", "no_samples")
    assert not ActivitySource.objects.of(athlete).filter(raw_file=failed).exists()
    before = Activity.objects.of(athlete).get()
    # A real no_samples file of the same watch and start is refused the same way.
    scenario = Scenario((Leg(1200, 8.0, 135),), "cycling", "road", start=T0, origin=ORIGIN,
                        serial_number=SERIAL)
    keep(athlete, GARMIN, no_samples_fit(scenario))
    run_jobs()
    assert Activity.objects.of(athlete).count() == 1

    # A later engine reads Garmin's copy (the recompute retries a failed file): it joins and is the primary.
    refused.clear()
    counts = recompute.recompute_stale(athlete.pk, everything=True)
    run_jobs()
    assert counts.retried == 1
    after = Activity.objects.of(athlete).get()
    assert after.pk == before.pk
    assert workouts(athlete)[0][0] == sha_of(from_garmin)
    assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_a_recompute_of_a_secondary_leaves_the_workout_alone(athlete: Athlete) -> None:
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    keep(athlete, GARMIN, from_garmin)
    (secondary,) = keep(athlete, STRAVA, from_strava)
    run_jobs()

    def snapshot() -> tuple[Any, ...]:
        activity = Activity.objects.of(athlete).get()
        load = ActivityLoad.objects.of(athlete).get()
        efforts = BestEffort.objects.of(athlete).get()
        return (activity.updated_at, activity.avg_power, activity.streams_path, load.computed_at,
                load.picked_points, efforts.computed_at, workouts(athlete))

    before = snapshot()
    raw_before = RawFile.objects.of(athlete).get(pk=secondary)
    assert (raw_before.read_start, raw_before.read_family) == (T0, "ride")
    FitnessRecomputeMark.objects.of(athlete).delete()
    outcome = processing.process_raw_file(athlete.pk, secondary, force=True)
    assert outcome.result == "processed"
    assert snapshot() == before
    raw_after = RawFile.objects.of(athlete).get(pk=secondary)
    assert raw_after.processed_at is not None
    assert raw_before.processed_at is not None
    assert raw_after.processed_at > raw_before.processed_at  # its own facts were written again
    assert not FitnessRecomputeMark.objects.of(athlete).exists()
    assert queued() == []
    assert not files.absolute(files.streams_path(athlete.pk, raw_after.sha256)).exists()
    # The version recompute reads both files of the workout again and ends where it started.
    counts = recompute.recompute_stale(athlete.pk, everything=True)
    assert (counts.activities, counts.failed) == (1, 0)  # one workout: its other file is not counted
    assert (snapshot()[1:3], snapshot()[-1]) == (before[1:3], before[-1])
    assert not files.absolute(files.streams_path(athlete.pk, raw_after.sha256)).exists()


@pytest.mark.django_db
def test_a_primary_change_marks_the_old_day_and_the_new(athlete: Athlete) -> None:
    # 22:30 UTC: the 2nd by Budapest's clock (no offset recorded: the home zone decides); the 3rd by the
    # offset Garmin's copy recorded (UTC+2).
    late = T0.replace(hour=22, minute=30)
    from_strava = twin(late, watts=200)
    from_garmin = twin(late, watts=210, utc_offset_s=7200)
    keep(athlete, STRAVA, from_strava)
    run_jobs()
    activity = Activity.objects.of(athlete).get()
    old_day = day_of(activity, home_zone_of(athlete))
    assert not FitnessRecomputeMark.objects.of(athlete).exists()  # the fitness job ran
    (garmin_file,) = keep(athlete, GARMIN, from_garmin)
    assert processing.process_raw_file(athlete.pk, garmin_file).result == "processed"
    activity.refresh_from_db()
    new_day = day_of(activity, home_zone_of(athlete))
    assert new_day == old_day + timedelta(days=1)
    assert activity.utc_offset_min == 120
    assert FitnessRecomputeMark.objects.of(athlete).get().since == old_day  # the earlier of the two
    run_jobs()
    rows = scratch(athlete)
    stored = list(MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key"))
    assert {row.date for row in stored} == {new_day}  # nothing is left on the old day
    assert [(r.date, r.scope, r.key, r.value) for r in stored] == [(r.date, r.scope, r.key, r.value)
                                                                  for r in rows]


@pytest.mark.django_db
def test_a_recompute_that_refuses_the_primary_hands_the_workout_to_the_next_best(athlete: Athlete) -> None:
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    keep(athlete, STRAVA, from_strava)
    (garmin_file,) = keep(athlete, GARMIN, from_garmin)
    run_jobs()
    activity = Activity.objects.of(athlete).get()
    garmin_raw = RawFile.objects.of(athlete).get(pk=garmin_file)
    assert garmin_raw.stored_path is not None
    path = files.absolute(garmin_raw.stored_path)
    kept = path.read_bytes()
    path.unlink()  # the primary's file is gone from the disk

    counts = recompute.recompute_stale(athlete.pk, everything=True)
    assert counts.errors == {"raw_file_missing": 1}
    garmin_raw.refresh_from_db()
    assert (garmin_raw.status, garmin_raw.error_code) == ("failed", "raw_file_missing")
    run_jobs()  # the reread of Strava's copy, when the recompute did not get to it first
    after = Activity.objects.of(athlete).get()
    assert after.pk == activity.pk
    assert workouts(athlete) == [(sha_of(from_strava), ((sha_of(from_strava), True, "alone"),))]
    assert after.avg_power == pytest.approx(200.0, abs=1.0)
    assert merge_entered.audit(athlete.pk) == CLEAN

    # The file is back: the next full recompute reads it, and it is the primary again.
    path.write_bytes(kept)
    recompute.recompute_stale(athlete.pk, everything=True)
    run_jobs()
    assert Activity.objects.of(athlete).get().pk == activity.pk
    assert workouts(athlete)[0][0] == sha_of(from_garmin)
    assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_a_refused_secondary_leaves_and_a_refused_only_file_changes_nothing(athlete: Athlete) -> None:
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    (strava_file,) = keep(athlete, STRAVA, from_strava)
    (garmin_file,) = keep(athlete, GARMIN, from_garmin)
    run_jobs()
    activity = Activity.objects.of(athlete).get()
    strava_raw = RawFile.objects.of(athlete).get(pk=strava_file)
    assert strava_raw.stored_path is not None
    files.absolute(strava_raw.stored_path).unlink()
    outcome = processing.process_raw_file(athlete.pk, strava_file, force=True)
    assert (outcome.result, outcome.code) == ("failed", "raw_file_missing")
    assert workouts(athlete) == [(sha_of(from_garmin), ((sha_of(from_garmin), True, "alone"),))]
    assert Activity.objects.of(athlete).get().updated_at == activity.updated_at
    assert queued() == []
    # The workout's only file refused: nothing changes, as before the merge.
    garmin_raw = RawFile.objects.of(athlete).get(pk=garmin_file)
    assert garmin_raw.stored_path is not None
    files.absolute(garmin_raw.stored_path).unlink()
    with pytest.raises(processing.ProcessingRefused):
        processing.process_raw_file(athlete.pk, garmin_file, force=True)
    garmin_raw.refresh_from_db()
    assert garmin_raw.status == "processed"
    assert workouts(athlete) == [(sha_of(from_garmin), ((sha_of(from_garmin), True, "alone"),))]


@pytest.mark.django_db
def test_the_sweep_deletes_the_old_primarys_streams(athlete: Athlete) -> None:
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    keep(athlete, STRAVA, from_strava)
    run_jobs()
    old = files.streams_path(athlete.pk, sha_of(from_strava))
    new = files.streams_path(athlete.pk, sha_of(from_garmin))
    assert files.absolute(old).exists()
    keep(athlete, GARMIN, from_garmin)
    run_jobs()
    assert files.absolute(old).exists()  # no row names it now; nothing reads it
    assert old not in sweep_files.referenced(athlete.pk)
    assert new in sweep_files.referenced(athlete.pk)
    assert files.sweep(sweep_files.referenced, sweep_files.named, timedelta(0)) == 1
    assert not files.absolute(old).exists()
    assert files.absolute(new).exists()
    raws = RawFile.objects.of(athlete)
    assert all(raw.stored_path is not None and files.absolute(raw.stored_path).exists() for raw in raws)


@pytest.mark.django_db
def test_a_duplicate_from_another_source_notes_the_source_and_asks_the_rule_again(athlete: Athlete) -> None:
    shared, other = twin(watts=200), twin(watts=205)
    # Garmin's export holds ``shared``; Strava's holds ``other``: one workout.
    keep(athlete, GARMIN, shared)
    keep(athlete, STRAVA, other)
    run_jobs()
    assert len(workouts(athlete)) == 1
    # Strava's export holds ``shared`` too (the same bytes: a duplicate): Strava now has two files of the key,
    # which are still the one recording (part 4b; part 4a took them apart).
    (raw_file_id,) = keep(athlete, STRAVA, shared)
    assert RawFile.objects.of(athlete).count() == 2
    kinds = sorted(FileOrigin.objects.of(athlete).filter(raw_file_id=raw_file_id)
                   .values_list("connection__kind", flat=True))
    assert kinds == [GARMIN.value, STRAVA.value]
    assert queued() == [(merge_store.SETTLE_TASK, {"athlete_id": athlete.pk, "raw_file_id": raw_file_id})]
    run_jobs()
    assert workouts(athlete) == [(sha_of(shared), tuple(sorted(
        (sha_of(data), data is shared, merge.TIER_SAME_FILE_ID) for data in (shared, other))))]
    assert merge_entered.audit(athlete.pk) == CLEAN
    # The same duplicate again: nothing new, no job.
    keep(athlete, STRAVA, shared)
    assert queued() == []
    assert merge_store.sources_of(athlete.pk, [raw_file_id]) == {raw_file_id: [GARMIN.value, STRAVA.value]}


def _two_workouts_of_one_recording(athlete: Athlete) -> tuple[Activity, Activity]:
    """As data stored before the merge: Strava's and Garmin's copy of one recording, each with a workout of
    its own (Strava's, Garmin's), with their own derived rows."""
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    (strava_file,) = keep(athlete, STRAVA, from_strava)
    run_jobs()
    (garmin_file,) = keep(athlete, GARMIN, from_garmin)
    with connection.cursor() as cursor:  # its job is done by hand below
        cursor.execute("DELETE FROM procrastinate_jobs WHERE status = 'todo'")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(merge_store, "_neighbours", lambda file, known: {})  # as if it had no twin
        assert processing.process_raw_file(athlete.pk, garmin_file).result == "processed"
    run_jobs()
    strava_row = ActivitySource.objects.of(athlete).get(raw_file_id=strava_file).activity
    garmin_row = ActivitySource.objects.of(athlete).get(raw_file_id=garmin_file).activity
    assert strava_row.pk != garmin_row.pk
    assert merge_entered.audit(athlete.pk) == {**CLEAN, merge.NEEDS_MERGE: 1}
    return strava_row, garmin_row


@pytest.mark.django_db
@pytest.mark.parametrize("everything", [False, True])
def test_two_workouts_that_exist_and_are_one_by_the_rule_are_made_one(athlete: Athlete,
                                                                    everything: bool) -> None:
    """Part 4b: the files of one move to the other and the emptied row is deleted, with its derived rows;
    the fitness rows and the records are worked out again. A plain recompute finds it (the join's
    direction of a settle that never ran)."""
    _, garmin_row = _two_workouts_of_one_recording(athlete)
    assert MetricSnapshot.objects.of(athlete).count() == len(scratch(athlete)) > 0
    wanting = merge_store.files_wanting_reading(athlete.pk)
    assert len(wanting) == 1
    assert RawFile.objects.of(athlete).get(pk=wanting[0]).sha256 == sha_of(twin(watts=210))  # the primary
    recompute.recompute_stale(athlete.pk, everything=everything)
    run_jobs()
    after = Activity.objects.of(athlete).get()
    assert after.pk == garmin_row.pk  # no edit on either: the row of the rule's primary stays
    assert workouts(athlete) == [(sha_of(twin(watts=210)), tuple(sorted(
        (sha_of(twin(watts=w)), w == 210, merge.TIER_SAME_FILE_ID) for w in (200, 210))))]
    assert ActivityLoad.objects.of(athlete).count() == BestEffort.objects.of(athlete).count() == 1
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert merge_store.files_wanting_reading(athlete.pk) == []
    stored = MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key")
    assert [(r.date, r.scope, r.key, r.value) for r in stored] == [(r.date, r.scope, r.key, r.value)
                                                                  for r in scratch(athlete)]
    assert queued() == []


@pytest.mark.django_db
def test_a_row_that_carries_his_edit_is_never_deleted_when_two_workouts_are_made_one(
        athlete: Athlete) -> None:
    """One of the two has his edit: it is the row that stays, whichever file is the primary, and it is
    rewritten from the rule's primary with his edit counted. Both have one: they are left and counted."""
    strava_row, garmin_row = _two_workouts_of_one_recording(athlete)
    assert processing.save_edit(strava_row, name="Mine", sport_override="run", rpe=6.0) == "worked_out"
    run_jobs()
    recompute.recompute_stale(athlete.pk)
    run_jobs()
    after = Activity.objects.of(athlete).get()
    assert after.pk == strava_row.pk  # the edited row, although Garmin's file is the primary
    assert after.avg_power == pytest.approx(210.0, abs=1.0)
    assert after.streams_path == files.streams_path(athlete.pk, sha_of(twin(watts=210)))
    edit = ActivityEdit.objects.of(athlete).get()
    assert (edit.activity_id, edit.name, edit.sport_override, edit.rpe) == (strava_row.pk, "Mine", "run", 6.0)
    assert ActivityLoad.objects.of(athlete).get().family == "run"
    assert merge_entered.audit(athlete.pk) == CLEAN

    other = Athlete.objects.create(email="bothedited@example.invalid")
    strava_row, garmin_row = _two_workouts_of_one_recording(other)
    processing.save_edit(strava_row, name="One", sport_override="", rpe=None)
    processing.save_edit(garmin_row, name="Two", sport_override="", rpe=None)
    assert merge_store.files_wanting_reading(other.pk) == []  # nothing a reading would change
    recompute.recompute_stale(other.pk, everything=True)
    run_jobs()
    assert Activity.objects.of(other).count() == 2
    assert sorted(ActivityEdit.objects.of(other).values_list("name", flat=True)) == ["One", "Two"]
    assert merge_entered.audit(other.pk) == {**CLEAN, merge.NEEDS_MERGE: 1}
    # An edit emptied again is no edit: the two are made one.
    processing.save_edit(Activity.objects.of(other).get(pk=strava_row.pk), name="", sport_override="",
                         rpe=None)
    recompute.recompute_stale(other.pk)
    run_jobs()
    assert Activity.objects.of(other).get().pk == garmin_row.pk
    assert ActivityEdit.objects.of(other).get().name == "Two"
    assert merge_entered.audit(other.pk) == CLEAN


@pytest.mark.django_db
@pytest.mark.parametrize("edit", [{"name": "Mine"}, {"sport_override": "run"}, {"rpe": 6.0}],
                         ids=["name", "sport", "rating"])
def test_a_row_whose_only_edit_is_one_value_is_never_deleted(athlete: Athlete,
                                                             edit: dict[str, object]) -> None:
    """Final check, reviewer 4's M1 and M2: his sport alone, or his rating alone, is an edit too."""
    strava_row, _ = _two_workouts_of_one_recording(athlete)
    processing.save_edit(strava_row, **{"name": "", "sport_override": "", "rpe": None, **edit})
    recompute.recompute_stale(athlete.pk)
    run_jobs()
    assert Activity.objects.of(athlete).get().pk == strava_row.pk  # though Garmin's file is the primary
    kept = ActivityEdit.objects.of(athlete).get()
    assert (kept.name, kept.sport_override, kept.rpe) == (
        edit.get("name", ""), edit.get("sport_override", ""), edit.get("rpe"))


@pytest.mark.django_db
@pytest.mark.parametrize("choice", [RECORDS_LEFT_OUT, RECORDS_FINE])
def test_a_row_whose_only_edit_is_his_word_on_its_records_is_never_deleted(athlete: Athlete,
                                                                           choice: str) -> None:
    """Swim records fix, part 2: "Leave out" or "It's fine" alone (no name, sport or rating) is his edit: the
    row that carries it stays when two workouts are made one, and keeps it. One with that word and one with a
    name: both are left and counted."""
    strava_row, _ = _two_workouts_of_one_recording(athlete)
    ActivityEdit.objects.create(athlete=athlete, activity=strava_row, records_choice=choice)
    assert merge_store.edited(athlete.pk, [strava_row.pk]) == {strava_row.pk}
    recompute.recompute_stale(athlete.pk)
    run_jobs()
    after = Activity.objects.of(athlete).get()
    assert after.pk == strava_row.pk  # Garmin's file is the primary, and Strava's row stays
    assert after.streams_path == files.streams_path(athlete.pk, sha_of(twin(watts=210)))
    edit = ActivityEdit.objects.of(athlete).get()
    assert (edit.activity_id, edit.name, edit.sport_override, edit.rpe, edit.records_choice) == (
        strava_row.pk, "", "", None, choice)
    assert merge_entered.audit(athlete.pk) == CLEAN

    other = Athlete.objects.create(email="wordandname@example.invalid")
    strava_row, garmin_row = _two_workouts_of_one_recording(other)
    ActivityEdit.objects.create(athlete=other, activity=strava_row, records_choice=choice)
    processing.save_edit(garmin_row, name="Two", sport_override="", rpe=None)
    recompute.recompute_stale(other.pk, everything=True)
    run_jobs()
    assert Activity.objects.of(other).count() == 2
    assert merge_entered.audit(other.pk) == {**CLEAN, merge.NEEDS_MERGE: 1}
    # His word taken back ("" again): no edit any more, the two are made one.
    ActivityEdit.objects.of(other).filter(activity=strava_row).update(records_choice=RECORDS_AS_THEY_ARE)
    recompute.recompute_stale(other.pk)
    run_jobs()
    assert Activity.objects.of(other).get().pk == garmin_row.pk
    assert merge_entered.audit(other.pk) == CLEAN


@pytest.mark.django_db
def test_a_row_marked_not_training_is_never_deleted_and_stays_marked(athlete: Athlete) -> None:
    """"Not training" alone is his edit: the row that carries it stays when two workouts are made one, though
    Garmin's file is the primary, and the one workout counts for nothing. Marked and named: both are left."""
    strava_row, _ = _two_workouts_of_one_recording(athlete)
    assert processing.set_not_training(athlete.pk, strava_row.pk, True)
    run_jobs()
    assert merge_store.edited(athlete.pk, [strava_row.pk]) == {strava_row.pk}
    recompute.recompute_stale(athlete.pk)
    run_jobs()
    after = Activity.objects.of(athlete).get()
    assert after.pk == strava_row.pk
    assert after.streams_path == files.streams_path(athlete.pk, sha_of(twin(watts=210)))
    edit = ActivityEdit.objects.of(athlete).get()
    assert (edit.activity_id, edit.not_training) == (strava_row.pk, True)
    assert not MetricSnapshot.objects.of(athlete).exists()
    assert not Achievement.objects.of(athlete).filter(retired_at__isnull=True).exists()
    assert merge_entered.audit(athlete.pk) == CLEAN

    other = Athlete.objects.create(email="markandname@example.invalid")
    strava_row, garmin_row = _two_workouts_of_one_recording(other)
    processing.set_not_training(other.pk, strava_row.pk, True)
    processing.save_edit(garmin_row, name="Two", sport_override="", rpe=None)
    recompute.recompute_stale(other.pk, everything=True)
    run_jobs()
    assert Activity.objects.of(other).count() == 2
    assert merge_entered.audit(other.pk) == {**CLEAN, merge.NEEDS_MERGE: 1}
    # The mark taken away: no edit any more, the two are made one.
    processing.set_not_training(other.pk, strava_row.pk, False)
    recompute.recompute_stale(other.pk)
    run_jobs()
    assert Activity.objects.of(other).get().pk == garmin_row.pk
    assert merge_entered.audit(other.pk) == CLEAN


@pytest.mark.django_db
def test_a_mark_survives_the_second_copy_and_the_split(athlete: Athlete) -> None:
    """Marked, then a better copy of the recording comes and becomes the primary: the same row, marked. Then a
    third file takes the pair apart: the row he marked stays marked, the two workouts split off are new and
    count (as with a name of his, they are not his edit's)."""
    keep(athlete, STRAVA, twin(watts=200))
    run_jobs()
    marked = Activity.objects.of(athlete).get()
    processing.set_not_training(athlete.pk, marked.pk, True)
    run_jobs()
    keep(athlete, GARMIN, twin(watts=210))
    run_jobs()
    after = Activity.objects.of(athlete).get()
    assert after.pk == marked.pk
    assert after.streams_path == files.streams_path(athlete.pk, sha_of(twin(watts=210)))
    assert ActivityEdit.objects.of(athlete).get().not_training is True
    assert not MetricSnapshot.objects.of(athlete).exists()
    keep(athlete, STRAVA, late_twin())
    run_jobs()
    assert Activity.objects.of(athlete).count() == 3
    edit = ActivityEdit.objects.of(athlete).get()
    assert (edit.activity_id, edit.not_training) == (marked.pk, True)
    assert Activity.objects.of(athlete).filter(is_training()).count() == 2
    assert merge_entered.audit(athlete.pk) == CLEAN


@pytest.mark.django_db
def test_the_database_keeps_one_primary_per_workout_and_knows_the_tiers(athlete: Athlete) -> None:
    keep(athlete, STRAVA, twin(watts=200))
    keep(athlete, GARMIN, twin(watts=210))
    run_jobs()
    with pytest.raises(IntegrityError), transaction.atomic():
        ActivitySource.objects.of(athlete).update(primary=True)
    # Exactly one: a workout with files and no primary is refused when the transaction ends (here: when its
    # checks are asked for at once).
    def checked_now(change: Callable[[], Any]) -> None:
        with transaction.atomic():
            change()
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    rows = ActivitySource.objects.of(athlete)
    for change in (lambda: rows.update(primary=False),  # no primary at all
                   lambda: rows.filter(primary=True).delete()):  # the primary's row gone, another's left
        with pytest.raises(IntegrityError, match="exactly one primary"):
            checked_now(change)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL DEFERRED")
        assert rows.filter(primary=True).count() == 1
    with transaction.atomic():  # handing the primary over inside one transaction is fine
        ActivitySource.objects.of(athlete).filter(primary=True).update(primary=False)
        ActivitySource.objects.of(athlete).filter(raw_file__origins__connection__kind=STRAVA.value).update(
            primary=True)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute("SET CONSTRAINTS ALL DEFERRED")
    Activity.objects.of(athlete).filter(sources__isnull=False).distinct().get()  # still one workout
    with pytest.raises(IntegrityError), transaction.atomic():
        ActivitySource.objects.of(athlete).update(tier="guess")
    simple = Activity.objects.create(
        athlete=athlete, start_time=T0, family="swim", indoor=False, has_file=False, elapsed_s=600.0,
        timer_s=None, distance_source="none", has_gps=False, sample_count=0, streams_path="",
        engine_version="x")
    strava, garmin = (SourceConnection.objects.of(athlete).get(kind=kind.value) for kind in (STRAVA, GARMIN))
    SourceRecord.objects.create(athlete=athlete, connection=strava, source_id="1", activity=simple)
    SourceRecord.objects.create(athlete=athlete, connection=garmin, source_id="1", activity=simple)
    # Two entries of one list may share a workout since part 4b (the same workout entered twice).
    SourceRecord.objects.create(athlete=athlete, connection=strava, source_id="2", activity=simple,
                                tier="same_source_twice")
    ActivitySource.objects.of(athlete).update(tier="same_source_twice")
    with pytest.raises(IntegrityError), transaction.atomic():
        SourceRecord.objects.of(athlete).update(tier="same_file_id")
    with pytest.raises(IntegrityError), transaction.atomic():
        ActivitySource.objects.of(athlete).update(tier="entered_pair")


@pytest.mark.django_db(transaction=True)
def test_twins_processed_at_once_are_one_workout(athlete: Athlete) -> None:
    """Two workers' threads read the two copies at the same time: the file lock is per sha256, so only the
    athlete's lock, taken before the twin is looked up, keeps them from making two workouts."""
    app.perform_import_paths()
    try:
        for round_ in range(3):
            start = T0 + timedelta(days=round_)
            keep(athlete, STRAVA, twin(start, watts=200))
            keep(athlete, GARMIN, twin(start, watts=210))
            call_command("procrastinate", "worker", "--one-shot", "--concurrency", "2")
            assert Activity.objects.of(athlete).count() == round_ + 1
        assert ActivitySource.objects.of(athlete).count() == 6
        assert set(ActivitySource.objects.of(athlete).values_list("tier", flat=True)) == {"same_file_id"}
        assert merge_entered.audit(athlete.pk) == CLEAN
        # A second Strava file of the first key, 200 s off its start: the pair is split. The job that reads
        # the file that left is saved inside a worker's job (at once, on Procrastinate's own connection) and
        # run by the same worker.
        keep(athlete, STRAVA, late_twin(205))
        for _ in range(4):  # a one-shot worker stops when it finds no job, also while one still runs
            call_command("procrastinate", "worker", "--one-shot", "--concurrency", "2")
        assert Activity.objects.of(athlete).count() == 5
        assert ActivitySource.objects.of(athlete).filter(tier="alone", primary=True).count() == 3
        assert merge_entered.audit(athlete.pk) == CLEAN
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM procrastinate_jobs WHERE status IN ('todo', 'failed')")
            assert cursor.fetchone() == (0,)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")


@pytest.mark.django_db
@pytest.mark.parametrize("everything", [False, True])
def test_a_file_a_failed_reread_left_in_no_workout_is_counted_and_put_right_by_a_recompute(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch, everything: bool) -> None:
    """Review of part 4a, M1: a split's reread job fails (Procrastinate tries a job once): the file that left
    its workout is read and in no workout. The audit counts it, and a recompute, plain or ``--all``, reads it
    again into a workout of its own: three workouts, as the rule says."""
    keep(athlete, GARMIN, twin(watts=200))
    keep(athlete, STRAVA, twin(watts=205))
    run_jobs()
    assert len(workouts(athlete)) == 1
    keep(athlete, STRAVA, late_twin(210))  # a file of the key 200 s off: three workouts by the rule
    assert run_jobs_with_rereads_lost(monkeypatch) == 1
    assert len(workouts(athlete)) == 2
    assert merge_entered.audit(athlete.pk) == {**CLEAN, "read_files_in_no_workout": 1}
    left = merge_store.files_wanting_reading(athlete.pk)
    assert len(left) == 1
    assert recompute.stale_raw_files(athlete.pk, everything=False) == left  # nothing else is stale
    counts = recompute.recompute_stale(athlete.pk, everything=everything)
    assert counts.retried == 1
    assert counts.failed == 0
    run_jobs()
    assert workouts(athlete) == sorted((sha_of(data), ((sha_of(data), True, "alone"),))
                                       for data in (twin(watts=200), twin(watts=205), late_twin(210)))
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert merge_store.files_wanting_reading(athlete.pk) == []


@pytest.mark.django_db
def test_a_new_primary_whose_reread_is_lost_is_put_right_by_a_plain_recompute(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of part 4a, S2: Garmin's export turns out to hold an uploaded file, which makes it the primary
    by the rule; the job that reads it as such fails. A plain ``recompute`` (the update's) puts it right, not
    only ``recompute --all``."""
    shared, other = twin(watts=200), twin(watts=205)
    (shared_file,) = keep(athlete, UPLOAD, shared)
    keep(athlete, STRAVA, other)
    run_jobs()
    activity = Activity.objects.of(athlete).get()
    assert merge_store.add_origins(athlete, GARMIN, [shared_file]) == [shared_file]
    assert run_jobs_with_rereads_lost(monkeypatch) == 1  # the settle job ran; the reread it saved failed
    assert workouts(athlete)[0][0] == sha_of(other)
    assert merge_entered.audit(athlete.pk) == {**CLEAN, "primary_not_the_rules": 1}
    assert merge_store.files_wanting_reading(athlete.pk) == [shared_file]
    assert merge_store.wants_reading(athlete.pk, shared_file) is True
    counts = recompute.recompute_stale(athlete.pk)
    assert (counts.activities, counts.retried, counts.failed) == (1, 0, 0)
    run_jobs()
    assert workouts(athlete)[0][0] == sha_of(shared)
    assert Activity.objects.of(athlete).get().pk == activity.pk
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert merge_store.files_wanting_reading(athlete.pk) == []


@pytest.mark.django_db
def test_when_every_file_of_a_workout_is_refused_the_end_does_not_depend_on_which_is_read_first() -> None:
    """Review of part 4a, C1: both copies of a workout refused by a recompute (here: both files gone from the
    disk). Whichever the recompute reads first (it reads by row id: the file stored first), the workout keeps
    what it has, with one primary: Garmin's copy, ``processed`` as for a workout's only file; Strava's is
    marked failed and leaves. Run again, nothing changes."""
    from_strava, from_garmin = twin(watts=200), twin(watts=210)
    ends = []
    for garmin_first, athlete in zip((True, False), athletes(2), strict=True):
        order = [(GARMIN, from_garmin), (STRAVA, from_strava)]
        for kind, data in order if garmin_first else order[::-1]:
            keep(athlete, kind, data)
        run_jobs()
        activity = Activity.objects.of(athlete).get()
        for raw in RawFile.objects.of(athlete):
            assert raw.stored_path is not None
            files.absolute(raw.stored_path).unlink()
        counts = recompute.recompute_stale(athlete.pk, everything=True)
        assert counts.errors == {"raw_file_missing": 2}, garmin_first
        run_jobs()
        assert workouts(athlete) == [(sha_of(from_garmin), ((sha_of(from_garmin), True, "alone"),))]
        statuses = sorted(RawFile.objects.of(athlete).values_list("sha256", "status", "error_code"))
        assert statuses == sorted([(sha_of(from_garmin), "processed", ""),
                                   (sha_of(from_strava), "failed", "raw_file_missing")])
        assert Activity.objects.of(athlete).get().updated_at == activity.updated_at  # never written
        assert merge_entered.audit(athlete.pk) == CLEAN
        assert merge_store.files_wanting_reading(athlete.pk) == []
        assert queued() == []
        again = recompute.recompute_stale(athlete.pk, everything=True)  # the same again: nothing changes
        assert again.errors == {"raw_file_missing": 2}
        run_jobs()
        assert sorted(RawFile.objects.of(athlete).values_list("sha256", "status", "error_code")) == statuses
        ends.append((workouts(athlete), statuses, merge_entered.audit(athlete.pk)))
    assert ends[0] == ends[1]


def _holding_the_athletes_lock(athlete: Athlete) -> psycopg.Connection[Any]:
    """A second connection that holds the athlete's lock until it ends its transaction (a recompute, an
    importer's step). Only in a test whose transactions commit."""
    assert 0 < athlete.pk < 2**31  # the lock's second key is the id itself
    database = connection.settings_dict
    holder = psycopg.connect(dbname=database["NAME"], host=database["HOST"], user=database["USER"])
    holder.execute("SELECT set_config('lock_timeout', '10s', false)")  # never a test that hangs
    holder.execute("SELECT pg_advisory_xact_lock(%s::integer, %s::integer)", [locks.ATHLETE_LOCK, athlete.pk])
    return holder


def _someone_waits_for_the_athletes_lock(holder: psycopg.Connection[Any], seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        row = holder.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                             "AND classid = %s::oid", [locks.ATHLETE_LOCK]).fetchone()
        if row is not None and row[0] > 0:
            return True
        time.sleep(0.05)
    return False


def _in_a_thread(job: Callable[[], Any]) -> tuple[threading.Thread, dict[str, Any]]:
    outcome: dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["result"] = job()
        except Exception as exc:  # noqa: BLE001 (the test reads the class name)
            outcome["error"] = type(exc).__name__
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    return thread, outcome


def _forget_the_committed_jobs() -> None:
    # Procrastinate's tables are not Django's to flush after a test whose transactions commit.
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_periodic_defers")
        cursor.execute("DELETE FROM procrastinate_jobs")


@pytest.mark.django_db(transaction=True)
def test_a_holder_of_the_athletes_lock_adds_a_row_pointing_at_a_file_a_worker_holds(athlete: Athlete) -> None:
    """Review of part 4a, S3: the processing of a file holds its row while it waits for the athlete's lock. A
    transaction that holds that lock and adds a row pointing at the file (an origin here) takes a KEY SHARE
    lock on it for the foreign key at its commit: with the file's row held ``FOR UPDATE`` the two would wait
    for each other ("deadlock detected"); ``FOR NO KEY UPDATE`` lets the commit through."""
    try:
        (raw_file_id,) = keep(athlete, STRAVA, twin(watts=200))
        other = SourceConnection.objects.of(athlete).create(athlete=athlete, kind=GARMIN.value)
        holder = _holding_the_athletes_lock(athlete)
        try:
            thread, outcome = _in_a_thread(
                lambda: processing.process_raw_file(athlete.pk, raw_file_id).result)
            assert _someone_waits_for_the_athletes_lock(holder)  # the worker: the file read, its row held
            holder.execute("INSERT INTO training_fileorigin (athlete_id, raw_file_id, connection_id, "
                           "created_at) VALUES (%s, %s, %s, now())", [athlete.pk, raw_file_id, other.pk])
            holder.commit()  # the foreign key is checked here
        finally:
            holder.close()
        thread.join(30)
        assert outcome == {"result": "processed"}
        both = {raw_file_id: [GARMIN.value, STRAVA.value]}
        assert merge_store.sources_of(athlete.pk, [raw_file_id]) == both
    finally:
        _forget_the_committed_jobs()


@pytest.mark.django_db(transaction=True)
def test_a_refused_file_takes_the_athletes_lock_again_before_it_looks_at_its_workout(
        athlete: Athlete) -> None:
    """Review of part 4a, S4: when the engine refuses a file, the savepoint's rollback lets go of every lock
    taken inside it; the refusal branch takes the athlete's lock again before it looks at the file's workout
    and changes it. While another transaction holds that lock, the refused file waits."""
    try:
        from_strava, from_garmin = twin(watts=200), twin(watts=210)
        (strava_file,) = keep(athlete, STRAVA, from_strava)
        keep(athlete, GARMIN, from_garmin)
        run_jobs()
        strava_raw = RawFile.objects.of(athlete).get(pk=strava_file)
        assert strava_raw.stored_path is not None
        files.absolute(strava_raw.stored_path).unlink()  # Strava's copy, not the primary, is refused
        holder = _holding_the_athletes_lock(athlete)
        try:
            thread, outcome = _in_a_thread(
                lambda: processing.process_raw_file(athlete.pk, strava_file, force=True).result)
            assert _someone_waits_for_the_athletes_lock(holder)
            linked = holder.execute("SELECT count(*) FROM training_activitysource WHERE raw_file_id = %s",
                                    [strava_file]).fetchone()
            assert linked == (1,)
            assert thread.is_alive()
            holder.rollback()  # the other transaction ends: its lock is free
        finally:
            holder.close()
        thread.join(30)
        assert outcome == {"result": "failed"}
        assert workouts(athlete) == [(sha_of(from_garmin), ((sha_of(from_garmin), True, "alone"),))]
    finally:
        _forget_the_committed_jobs()


# ------------------------------------------------------------------ the simple pair


SWIM_START = T0 + timedelta(hours=10)


def swim(start: datetime = SWIM_START, *, seconds: float = 1800.0, distance: float | None = 1500.0,
         rating: float | None = None) -> EnteredWorkout:
    return EnteredWorkout(start=start, family="swim", sport="swim", indoor=True, elapsed_s=seconds,
                          moving_s=None, distance_m=distance, climb_m=None, rating=rating)


def enter(athlete: Athlete, kind: ConnectionKind, *items: tuple[str, str, EnteredWorkout]) -> Counter[str]:
    """What an importer does with its new entries without a file."""
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        found, _ = SourceConnection.objects.of(athlete).get_or_create(athlete=athlete, kind=kind.value)
        return merge_entered.keep_entered(found, [merge_entered.EnteredItem(*item) for item in items])


STRAVA_SWIM = ("501", "Strava's swim", swim(SWIM_START + timedelta(seconds=90), seconds=1790.0,
                                            distance=1480.0, rating=6.0))
GARMIN_SWIM = ("9001", "Garmin's swim", swim())


@pytest.mark.django_db
@pytest.mark.parametrize("garmin_first", [True, False])
def test_the_simple_pair_is_one_workout_with_garmins_values_and_stravas_name_and_rating(
        athlete: Athlete, garmin_first: bool) -> None:
    order = [(GARMIN, GARMIN_SWIM), (STRAVA, STRAVA_SWIM)]
    first, second = order if garmin_first else order[::-1]
    assert enter(athlete, first[0], first[1])["new"] == 1
    workout = Activity.objects.of(athlete).get()
    processing.save_edit(workout, name="", sport_override="", rpe=None)
    edit_made = processing.save_edit(workout, name="Mine", sport_override="", rpe=None)
    assert edit_made == "name"
    run_jobs()
    made = enter(athlete, second[0], second[1])
    assert (made["new"], made["joined"]) == (0, 1)
    after = Activity.objects.of(athlete).get()
    assert after.pk == workout.pk  # the same row: rewritten when Garmin's entry came second
    assert (after.start_time, after.elapsed_s, after.distance_m) == (SWIM_START, 1800.0, 1500.0)
    records = {r.connection.kind: r for r in SourceRecord.objects.of(athlete).select_related("connection")}
    assert {r.activity_id for r in records.values()} == {workout.pk}
    assert {r.tier for r in records.values()} == {merge.TIER_ENTERED_PAIR}
    assert records[STRAVA.value].entered["distance_m"] == 1480.0  # each entry keeps what its list said
    assert records[GARMIN.value].entered["distance_m"] == 1500.0
    assert processing.entered_rating(after) == 6.0
    load = ActivityLoad.objects.of(athlete).get()
    assert load.picked_points == pytest.approx(30 * 6 * 100 / (60 * 7), rel=0.01)  # 30 min at Strava's 6
    assert ActivityEdit.objects.of(athlete).get().name == "Mine"
    detail = activities_read.detail(athlete, workout.pk)
    assert detail is not None
    assert (detail.workout.name, detail.own_name, detail.as_recorded.perceived_exertion) == ("Mine", "Mine",
                                                                                             6.0)
    ActivityEdit.objects.of(athlete).delete()
    assert [w.name for w in activities_read.page(athlete).items] == ["Strava's swim"]
    assert merge_entered.audit(athlete.pk) == CLEAN
    run_jobs()
    stored = MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key")
    assert [(r.date, r.value) for r in stored] == [(r.date, r.value) for r in scratch(athlete)]


@pytest.mark.django_db
def test_garmins_start_moving_the_day_marks_both_days(athlete: Athlete) -> None:
    late = T0.replace(hour=22, minute=59)  # 23:59 in Budapest; Garmin's list says a minute and a half later
    strava = ("501", "Late swim", swim(late, rating=5.0))
    garmin = ("9001", "", swim(late + timedelta(seconds=90)))
    enter(athlete, STRAVA, strava)
    run_jobs()
    workout = Activity.objects.of(athlete).get()
    old_day = day_of(workout, home_zone_of(athlete))
    assert enter(athlete, GARMIN, garmin)["joined"] == 1
    workout.refresh_from_db()
    assert day_of(workout, home_zone_of(athlete)) == old_day + timedelta(days=1)
    assert FitnessRecomputeMark.objects.of(athlete).get().since == old_day
    run_jobs()
    new_day = day_of(workout, home_zone_of(athlete))
    assert {row.date for row in MetricSnapshot.objects.of(athlete)} == {new_day}


@pytest.mark.django_db
def test_two_candidates_join_nothing_in_either_order_and_a_later_one_takes_a_pair_apart() -> None:
    # A second Strava candidate of Garmin's swim that is no second copy of Strava's first (130 s before it).
    second = ("502", "Another swim", swim(SWIM_START - timedelta(seconds=40), rating=4.0))
    one, two, three = athletes(3)
    enter(one, GARMIN, GARMIN_SWIM)
    assert enter(one, STRAVA, STRAVA_SWIM, second) == Counter({"new": 2, "joined": 0, "unpaired": 0,
                                                              "merged": 0, merge.NEEDS_MERGE: 0})
    enter(two, STRAVA, STRAVA_SWIM, second)
    assert enter(two, GARMIN, GARMIN_SWIM)["new"] == 1
    # A pair first; then a later Strava export brings the second candidate.
    enter(three, GARMIN, GARMIN_SWIM)
    assert enter(three, STRAVA, STRAVA_SWIM)["joined"] == 1
    paired = Activity.objects.of(three).get()
    made = enter(three, STRAVA, second)
    assert (made["new"], made["unpaired"]) == (1, 1)

    def shape_of(athlete: Athlete) -> list[tuple[Any, ...]]:
        return sorted((a.start_time, a.elapsed_s, a.distance_m, processing.entered_rating(a),
                       tuple(sorted(SourceRecord.objects.of(athlete).filter(activity=a)
                                    .values_list("connection__kind", "source_id", "tier"))),
                       ActivityLoad.objects.of(athlete).get(activity=a).picked_points)
                      for a in Activity.objects.of(athlete))

    assert shape_of(one) == shape_of(two) == shape_of(three)
    assert len(shape_of(one)) == 3
    assert {row[4][0][2] for row in shape_of(one)} == {merge.TIER_ALONE}
    garmin_record = SourceRecord.objects.of(three).get(connection__kind=GARMIN.value)
    assert garmin_record.activity_id == paired.pk  # the better-ranked entry kept the workout
    for athlete in (one, two, three):
        assert merge_entered.audit(athlete.pk) == CLEAN


def _a_pair_stored_as_two_workouts(athlete: Athlete) -> tuple[Activity, Activity]:
    """As stored before the merge: Garmin's entry and Strava's row of one swim, each with its own workout
    (Garmin's, Strava's)."""
    enter(athlete, GARMIN, GARMIN_SWIM)
    garmin_row = Activity.objects.of(athlete).get()
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        strava, _ = SourceConnection.objects.of(athlete).get_or_create(athlete=athlete, kind=STRAVA.value)
        strava_row = entered.create(strava, STRAVA_SWIM[0], STRAVA_SWIM[1], STRAVA_SWIM[2])
    assert merge_entered.audit(athlete.pk) == {**CLEAN, merge.NEEDS_MERGE: 1}
    return garmin_row, strava_row


FAR_AWAY = ("777", "Far away", swim(SWIM_START + timedelta(days=3)))


@pytest.mark.django_db
def test_two_simple_workouts_that_exist_and_are_a_pair_are_made_one_by_the_next_import(
        athlete: Athlete) -> None:
    """Part 4b: the entries of one move to the other and the emptied row is deleted (part 4a left and counted
    them). A row with his edit is the one that stays; two edited rows are left and counted."""
    garmin_row, strava_row = _a_pair_stored_as_two_workouts(athlete)
    processing.save_edit(strava_row, name="Mine", sport_override="", rpe=None)
    run_jobs()
    made = enter(athlete, STRAVA, FAR_AWAY)
    assert (made["new"], made["merged"], made[merge.NEEDS_MERGE]) == (1, 1, 0)
    assert Activity.objects.of(athlete).count() == 2
    kept = Activity.objects.of(athlete).get(pk=strava_row.pk)  # the edited row, with Garmin's values
    assert (kept.start_time, kept.elapsed_s, kept.distance_m) == (SWIM_START, 1800.0, 1500.0)
    assert ActivityEdit.objects.of(athlete).get().activity_id == kept.pk
    assert sorted(SourceRecord.objects.of(athlete).filter(activity=kept).values_list(
        "connection__kind", "tier")) == [(GARMIN.value, merge.TIER_ENTERED_PAIR),
                                         (STRAVA.value, merge.TIER_ENTERED_PAIR)]
    assert processing.entered_rating(kept) == 6.0
    assert merge_entered.audit(athlete.pk) == CLEAN
    run_jobs()
    stored = MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key")
    assert [(r.date, r.value) for r in stored] == [(r.date, r.value) for r in scratch(athlete)]

    other = Athlete.objects.create(email="twoedits@example.invalid")
    garmin_row, strava_row = _a_pair_stored_as_two_workouts(other)
    processing.save_edit(strava_row, name="One", sport_override="", rpe=None)
    processing.save_edit(garmin_row, name="Two", sport_override="", rpe=None)
    made = enter(other, STRAVA, FAR_AWAY)
    assert (made["merged"], made[merge.NEEDS_MERGE]) == (0, 1)
    assert Activity.objects.of(other).count() == 3
    assert merge_entered.audit(other.pk) == {**CLEAN, merge.NEEDS_MERGE: 1}


@pytest.mark.django_db
def test_a_workout_entered_twice_in_one_list_is_one_workout_in_any_order() -> None:
    """Part 4b: two entries of one list, the same family, times that meet, starts within 2 minutes: one
    simple workout with both entries (the database allowed one entry per workout and connection until
    now). With Garmin's entry of the same swim it is one workout of three entries, Garmin's values."""
    again = ("502", "Swim again", swim(SWIM_START + timedelta(seconds=100), seconds=1700.0, distance=2500.0))
    steps = {"both at once": [(STRAVA, STRAVA_SWIM, again)],
             "one, then the other": [(STRAVA, STRAVA_SWIM), (STRAVA, again)],
             "the other first": [(STRAVA, again), (STRAVA, STRAVA_SWIM)],
             "garmin first": [(GARMIN, GARMIN_SWIM), (STRAVA, STRAVA_SWIM, again)],
             "garmin last": [(STRAVA, again), (STRAVA, STRAVA_SWIM), (GARMIN, GARMIN_SWIM)],
             "garmin between": [(STRAVA, STRAVA_SWIM), (GARMIN, GARMIN_SWIM), (STRAVA, again)]}

    def shape_of(athlete: Athlete) -> list[tuple[Any, ...]]:
        return sorted((a.start_time, a.elapsed_s, a.distance_m, processing.entered_rating(a),
                       tuple(sorted(SourceRecord.objects.of(athlete).filter(activity=a)
                                    .values_list("connection__kind", "source_id", "tier"))),
                       ActivityLoad.objects.of(athlete).get(activity=a).picked_points,
                       [w.name for w in activities_read.page(athlete).items])
                      for a in Activity.objects.of(athlete))

    seen = {}
    for number, (label, calls) in enumerate(steps.items()):
        athlete = Athlete.objects.create(email=f"twice{number}@example.invalid")
        for kind, *items in calls:
            enter(athlete, kind, *items)
        run_jobs()
        seen[label] = shape_of(athlete)
        assert merge_entered.audit(athlete.pk) == CLEAN, label
        assert Activity.objects.of(athlete).count() == ActivityLoad.objects.of(athlete).count() == 1, label
    twice = (STRAVA.value, "501", merge.TIER_SAME_SOURCE_TWICE), (STRAVA.value, "502",
                                                                  merge.TIER_SAME_SOURCE_TWICE)
    # Strava's two alone: the earlier one's values show; its rating and name by the readers' rule.
    start = SWIM_START + timedelta(seconds=90)
    assert seen["both at once"] == seen["one, then the other"] == seen["the other first"]
    assert seen["both at once"][0][:5] == (start, 1790.0, 1480.0, 6.0, twice)
    # With Garmin's: Garmin's values, all three entries, the tier of the workout on each.
    assert seen["garmin first"] == seen["garmin last"] == seen["garmin between"]
    assert seen["garmin first"][0][:5] == (SWIM_START, 1800.0, 1500.0, 6.0, (
        (GARMIN.value, "9001", merge.TIER_SAME_SOURCE_TWICE), *twice))
    assert seen["garmin first"][0][6] == ["Strava's swim"]


@pytest.mark.django_db
def test_marks_come_from_the_merge_only_when_something_changed(athlete: Athlete) -> None:
    """Storing the same thing again asks nothing of the fitness model."""
    keep(athlete, STRAVA, twin(watts=200))
    keep(athlete, GARMIN, twin(watts=210))
    run_jobs()
    strava_file = RawFile.objects.of(athlete).order_by("id").values_list("id", flat=True)[0]
    merge_store.settle(athlete.pk, strava_file)
    assert merge_store.wants_reading(athlete.pk, strava_file) is False
    assert queued() == []
    assert not FitnessRecomputeMark.objects.of(athlete).exists()
    assert fitness.queue_job(athlete.pk) is True


@pytest.mark.django_db
def test_an_import_that_finds_a_content_stored_already_notes_it_and_settles_its_group(
        athlete: Athlete) -> None:
    """What an importer does for a file another import stored first: ``add_origins``, which saves the job that
    settles the file (``settle``) in the transaction that writes its origin (review of part 4a, M2)."""
    shared, other = twin(watts=200), twin(watts=205)
    (shared_file,) = keep(athlete, UPLOAD, shared)
    (other_file,) = keep(athlete, STRAVA, other)
    run_jobs()
    assert workouts(athlete)[0][0] == sha_of(other)  # Strava's FIT before an upload's
    settling = (merge_store.SETTLE_TASK, {"athlete_id": athlete.pk, "raw_file_id": shared_file})
    # Garmin's export holds the uploaded bytes: that file is Garmin's now, and the primary by the rule.
    assert merge_store.add_origins(athlete, GARMIN, [shared_file]) == [shared_file]
    assert queued() == [settling]  # with the origin, in its transaction
    merge_store.settle(athlete.pk, shared_file)  # what the job does
    assert queued() == [settling,
                        (merge_store.REREAD_TASK, {"athlete_id": athlete.pk, "raw_file_id": shared_file})]
    activity = Activity.objects.of(athlete).get()
    run_jobs()
    assert Activity.objects.of(athlete).get().pk == activity.pk
    assert workouts(athlete)[0][0] == sha_of(shared)
    assert merge_entered.audit(athlete.pk) == CLEAN
    # Strava's export holds them too: Strava has two files of the key, still the one recording (part 4b).
    assert merge_store.add_origins(athlete, STRAVA, [shared_file, other_file]) == [shared_file]
    assert queued() == [settling]
    merge_store.settle(athlete.pk, shared_file)
    assert queued() == [settling]  # nothing to read again: the same workout, the same primary
    run_jobs()
    assert workouts(athlete) == [(sha_of(shared), tuple(sorted(
        (sha_of(data), data is shared, merge.TIER_SAME_FILE_ID) for data in (shared, other))))]
    assert Activity.objects.of(athlete).get().pk == activity.pk
    assert merge_entered.audit(athlete.pk) == CLEAN
    # Asked again: nothing new, nothing written, no job.
    with CaptureQueriesContext(connection) as queries:
        assert merge_store.add_origins(athlete, STRAVA, [shared_file, other_file]) == []
    assert not [q for q in queries.captured_queries if not q["sql"].lstrip().upper().startswith("SELECT")]
    merge_store.settle(athlete.pk, shared_file)
    assert queued() == []


@pytest.mark.django_db(transaction=True)
def test_the_part_4b_migrations_on_rows_as_part_4a_left_them() -> None:
    """Rows as migration 0010 left them (the shape of a database that imported with part 4a: a workout with
    two files, a simple pair), then 0011 and 0012: the tiers stay, the primary's sample count is filled in
    from its workout, the other file's stays empty and is read again by the next recompute; an empty database
    and one with an athlete and no workouts (the NAS) are touched by neither."""
    from django.db.migrations.executor import MigrationExecutor

    before, after = ("training", "0010_merge_fill"), ("training", "0012_same_source_twice_fill")
    executor = MigrationExecutor(connection)
    executor.migrate([before])
    try:
        old = executor.loader.project_state([before]).apps
        models = {name: old.get_model("training", name) for name in (
            "SourceConnection", "ImportBatch", "RawFile", "Activity", "ActivitySource", "SourceRecord",
            "FileOrigin")}
        alone = old.get_model("core", "Athlete").objects.create(email="nas@example.invalid")  # no workouts
        athlete = old.get_model("core", "Athlete").objects.create(email="part4a@example.invalid")
        strava_kind, garmin_kind = (models["SourceConnection"].objects.create(athlete=athlete, kind=kind)
                                    for kind in ("strava_archive", "garmin_export"))
        batch = models["ImportBatch"].objects.create(athlete=athlete, connection=garmin_kind, report={})
        facts = {"athlete": athlete, "batch": batch, "size_bytes": 10, "format": "fit", "gzipped": False,
                 "status": "processed", "engine_version": "0.1.1", "read_start": T0, "read_elapsed_s": 1200.0,
                 "read_family": "run", "fit_serial_number": 7, "fit_time_created": T0}
        primary = models["RawFile"].objects.create(**facts, sha256="ab" * 32, stored_path="w/1/ab/x.fit")
        second = models["RawFile"].objects.create(**facts, sha256="cd" * 32, stored_path="w/1/cd/x.fit")
        for raw, kind in ((primary, garmin_kind), (second, strava_kind)):
            models["FileOrigin"].objects.create(athlete=athlete, raw_file=raw, connection=kind)
        values = {"athlete": athlete, "start_time": T0, "indoor": False, "engine_version": "0.1.1"}
        filed = models["Activity"].objects.create(
            **values, family="run", distance_source="gps", has_gps=True, elapsed_s=1200.0, timer_s=1100.0,
            distance_m=4000.0, sample_count=1234, streams_path="w/1/ab/x.streams.npz")
        models["ActivitySource"].objects.create(athlete=athlete, activity=filed, raw_file=primary, fields=[],
                                                primary=True, tier="same_file_id")
        models["ActivitySource"].objects.create(athlete=athlete, activity=filed, raw_file=second, fields=[],
                                                primary=False, tier="same_file_id")
        simple = models["Activity"].objects.create(
            **values, family="swim", distance_source="entered", has_gps=False, has_file=False, sport="Swim",
            elapsed_s=1800.0, timer_s=None, distance_m=1500.0, sample_count=0, streams_path="")
        stored = {"start": T0.isoformat(), "family": "swim", "sport": "Swim", "indoor": False,
                  "elapsed_s": 1800.0, "moving_s": None, "distance_m": 1500.0, "climb_m": None}
        for kind in (strava_kind, garmin_kind):
            models["SourceRecord"].objects.create(athlete=athlete, connection=kind, source_id="1",
                                                  activity=simple, tier="entered_pair", entered=stored)
        executor = MigrationExecutor(connection)
        executor.migrate([after])
        # And on to the newest: what is read below goes through today's models, which name every column of
        # today (0017 added two to the raw files); the later migrations only add.
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes("training"))
        who = Athlete.objects.get(pk=athlete.pk)
        samples = dict(RawFile.objects.of(who).values_list("id", "read_samples"))
        assert samples == {primary.pk: 1234, second.pk: None}
        assert set(ActivitySource.objects.of(who).values_list("tier", flat=True)) == {"same_file_id"}
        assert set(SourceRecord.objects.of(who).values_list("tier", flat=True)) == {"entered_pair"}
        assert merge_entered.audit(who.pk) == CLEAN
        # The file whose sample count is not known is read again by a plain recompute (its own facts only).
        assert merge_store.files_wanting_reading(who.pk) == [second.pk]
        # Two entries of one list may share a workout now; the tier's code is known to both tables.
        SourceRecord.objects.create(athlete=who, connection_id=strava_kind.pk, source_id="2",
                                    activity_id=simple.pk, tier="same_source_twice")
        ActivitySource.objects.of(who).update(tier="same_source_twice")
        assert not RawFile.objects.of(alone.pk).exists()
        assert merge_entered.audit(alone.pk) == CLEAN
    finally:
        # Back to the newest migration, not ``after``: the transactional tests that run later need every
        # column (swim records fix, part 2: 0013 and 0014 were missing after this test).
        latest = MigrationExecutor(connection)
        latest.migrate(latest.loader.graph.leaf_nodes("training"))


@pytest.mark.django_db(transaction=True)
def test_the_migration_fills_in_what_was_stored_before_the_merge() -> None:
    """Rows as migration 0008 left them (a file workout, a file two sources name, a simple workout), then
    0009 to 0012: origins, each file's own reading (its sample count too), primaries, and what each entry's
    list said."""
    from django.db.migrations.executor import MigrationExecutor

    before, after = ("training", "0008_entered_workouts"), ("training", "0012_same_source_twice_fill")
    executor = MigrationExecutor(connection)
    executor.migrate([before])
    try:
        old = executor.loader.project_state([before]).apps
        models = {name: old.get_model("training", name) for name in (
            "SourceConnection", "ImportBatch", "RawFile", "Activity", "ActivitySource", "SourceRecord")}
        athlete = old.get_model("core", "Athlete").objects.create(email="before@example.invalid")
        upload, strava_kind = (models["SourceConnection"].objects.create(athlete=athlete, kind=kind)
                               for kind in ("made_up", "strava_archive"))
        batch = models["ImportBatch"].objects.create(athlete=athlete, connection=upload, report={})
        raw = models["RawFile"].objects.create(
            athlete=athlete, batch=batch, sha256="ab" * 32, size_bytes=10, format="fit", gzipped=False,
            stored_path="workouts/1/ab/x.fit", status="processed", engine_version="0.1.1")
        waiting = models["RawFile"].objects.create(
            athlete=athlete, batch=batch, sha256="cd" * 32, size_bytes=10, format="gpx", gzipped=False,
            stored_path="workouts/1/cd/x.gpx", status="waiting")
        values = {"athlete": athlete, "start_time": T0, "family": "run", "indoor": False,
                  "distance_source": "gps", "has_gps": True, "engine_version": "0.1.1"}
        filed = models["Activity"].objects.create(
            **values, elapsed_s=1200.0, timer_s=1100.0, distance_m=4000.0, sample_count=1200,
            streams_path="workouts/1/ab/x.streams.npz")
        models["ActivitySource"].objects.create(athlete=athlete, activity=filed, raw_file=raw, fields=[])
        simple = models["Activity"].objects.create(
            **{**values, "family": "swim", "distance_source": "entered", "has_gps": False},
            has_file=False, sport="Swim", elapsed_s=1800.0, timer_s=None, distance_m=1500.0, ascent_m=None,
            sample_count=0, streams_path="")
        models["SourceRecord"].objects.create(athlete=athlete, connection=strava_kind, source_id="1",
                                              raw_file=raw, name="A")
        models["SourceRecord"].objects.create(athlete=athlete, connection=strava_kind, source_id="2",
                                              raw_file=raw, name="B")
        entry_made = models["SourceRecord"].objects.create(
            athlete=athlete, connection=strava_kind, source_id="3", activity=simple, perceived_exertion=4.0)
        executor = MigrationExecutor(connection)
        executor.migrate([after])
        # And on to the newest: what is read below goes through today's models, which name every column of
        # today (0017 added two to the raw files); the later migrations only add.
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes("training"))
        who = Athlete.objects.get(pk=athlete.pk)
        assert merge_store.sources_of(who.pk, [raw.pk, waiting.pk]) == {
            raw.pk: ["made_up", "strava_archive"], waiting.pk: ["made_up"]}
        read = RawFile.objects.of(who).get(pk=raw.pk)
        assert (read.read_start, read.read_elapsed_s, read.read_family, read.read_distance_m,
                read.read_samples) == (T0, 1200.0, "run", 4000.0, 1200)
        not_read = RawFile.objects.of(who).get(pk=waiting.pk)
        assert (not_read.read_start, not_read.read_samples) == (None, None)
        link = ActivitySource.objects.of(who).get()
        assert (link.primary, link.tier) == (True, "alone")
        record = SourceRecord.objects.of(who).get(pk=entry_made.pk)
        assert record.tier == "alone"
        workout = merge_entered.workout_of(record)
        assert workout is not None
        assert (workout.start, workout.family, workout.sport, workout.elapsed_s, workout.moving_s,
                workout.distance_m, workout.rating) == (T0, "swim", "Swim", 1800.0, None, 1500.0, 4.0)
        assert SourceRecord.objects.of(who).filter(raw_file__isnull=False, entered__isnull=True).count() == 2
        assert merge_entered.audit(who.pk) == CLEAN
    finally:
        # Back to the newest migration, not ``after``: the transactional tests that run later need every
        # column (swim records fix, part 2: 0013 and 0014 were missing after this test).
        latest = MigrationExecutor(connection)
        latest.migrate(latest.loader.graph.leaf_nodes("training"))
