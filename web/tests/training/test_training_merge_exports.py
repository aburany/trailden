"""The merge on the made-up exports (importer part 4a): the same Strava and Garmin exports imported in either
order, with the processing jobs in any order, and imported again, end in the same workouts; and the rule asked
over the two folders alone (the combined dry run's facts) says what the import stores.

The exports are ``trailden_engine.testing.archives.build_garmin_export`` and ``build_strava_export_sharing``
(Strava's holds some of Garmin's workouts: the same bytes, the same file_id in other bytes, a GPX near in
time, rows without a file over a Garmin workout's time). No real data, ever. A comparison of two states shows
only field names and digests when it fails, never a value.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from procrastinate.contrib.django import app
from training_helpers import queued, run_jobs

from trailden_engine.archive import unpack
from trailden_engine.testing.archives import (
    PERSONA,
    CombinedExports,
    GarminExport,
    StravaSharing,
    build_combined_exports,
    build_garmin_export,
    build_strava_export_sharing,
    build_twice_exports,
    garmin_workout_fit,
)
from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, files, merge, merge_entered, merge_store, store
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.importers import both, garmin, strava
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityCurves,
    ActivityLoad,
    ActivityRoute,
    ActivitySource,
    BestEffort,
    FileOrigin,
    MetricSnapshot,
    RawFile,
    SourceRecord,
)

CLEAN = {merge.NEEDS_MERGE: 0, "stored_together_against_the_rule": 0, "primary_not_the_rules": 0,
         "workouts_with_files_and_no_primary": 0, "read_files_in_no_workout": 0}
# The made-up exports together: Garmin's 14 files and 3 simple workouts, Strava's 7 files and 3 rows without a
# file; one file is the same bytes, one the same file_id, one simple workout is in both lists, and Strava's
# two GPX files of one hike are the same workout twice in one export (part 4b).
WORKOUTS = 17 + 10 - 3 - 1
# The exports of the same workout twice in one export (``build_twice_exports``). Garmin's: 3 plain files, two
# watches (one workout), a chain of three (three), a swim entered twice (one). Strava's own: a FIT and a GPX
# (one), two FIT files (one), a FIT and a row by hand (two: counted), a swim entered twice (one), its ride and
# its row by hand.
TWICE_WORKOUTS = 3 + 1 + 3 + 1 + 1 + 1 + 2 + 1 + 2
NOT_COMPARED = {"id", "athlete", "created_at", "updated_at", "streams_path"}
VALUES = [f.name for f in Activity._meta.fields if f.name not in NOT_COMPARED]


@dataclass(frozen=True)
class Exports:
    garmin: GarminExport
    sharing: StravaSharing
    garmin_analysis: garmin.Analysis
    strava_analysis: strava.Analysis


@pytest.fixture
def exports(tmp_path: Path) -> Exports:
    export = build_garmin_export(tmp_path / "garmin.zip")
    sharing = build_strava_export_sharing(tmp_path / "strava.zip", export)
    unpack(export.path, tmp_path / "unpacked-garmin")
    unpack(sharing.path, tmp_path / "unpacked-strava")
    return Exports(export, sharing, garmin.analyse(tmp_path / "unpacked-garmin"),
                   strava.analyse(tmp_path / "unpacked-strava"))


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _sources(athlete: Athlete) -> dict[int, tuple[str, ...]]:
    found: dict[int, list[str]] = {}
    for raw_file_id, kind in FileOrigin.objects.of(athlete).values_list("raw_file_id", "connection__kind"):
        found.setdefault(raw_file_id, []).append(kind)
    return {pk: tuple(sorted(kinds)) for pk, kinds in found.items()}


def state(athlete: Athlete) -> dict[str, dict[str, str]]:
    """Everything the merge decides or changes, as digests by workout and field: the workouts, their values,
    files, primaries, tier codes, entries, names, ratings and derived rows; then the files, the fitness rows
    and the records. No row id, no batch, no ``RawFile.source_id``, no time of writing."""
    sources = _sources(athlete)
    shown = {w.id: w for w in activities_read.page(athlete, 0, 200).items}
    out: dict[str, dict[str, str]] = {}
    for activity in Activity.objects.of(athlete):
        links = list(ActivitySource.objects.of(athlete).filter(activity=activity).select_related("raw_file"))
        primary = [link.raw_file.sha256 for link in links if link.primary]
        assert len(primary) == (1 if activity.has_file else 0)
        if primary:
            assert activity.streams_path == files.streams_path(athlete.pk, primary[0])
        entries = sorted(
            (r.connection.kind, r.source_id, r.name, r.perceived_exertion, r.tier, digest(r.entered))
            for r in SourceRecord.objects.of(athlete).filter(activity=activity).select_related("connection"))
        named = sorted(SourceRecord.objects.of(athlete).filter(raw_file__source__activity=activity)
                       .values_list("connection__kind", "source_id", "name"))
        detail = activities_read.detail(athlete, activity.pk)
        assert detail is not None
        load = ActivityLoad.objects.of(athlete).filter(activity=activity).first()
        efforts = BestEffort.objects.of(athlete).filter(activity=activity).first()
        curves = ActivityCurves.objects.of(athlete).filter(activity=activity).first()
        route = ActivityRoute.objects.of(athlete).filter(activity=activity).first()
        key = primary[0] if primary else f"no file {digest([activity.start_time, activity.family])}"
        assert key not in out
        out[key] = {
            "values": digest([getattr(activity, name) for name in VALUES]),
            "files": digest(sorted((link.raw_file.sha256, link.primary, link.tier, link.fields,
                                    sources[link.raw_file_id]) for link in links)),
            "entries": digest(entries),
            "records naming its files": digest(named),
            "name": digest(shown[activity.pk].name),
            "rating": digest(detail.as_recorded.perceived_exertion),
            "list numbers": digest([shown[activity.pk].distance_m, shown[activity.pk].moving_s,
                                    shown[activity.pk].load_points, shown[activity.pk].pending]),
            "load": digest(None if load is None else [load.family, load.picked_method, load.picked_points,
                                                      load.data]),
            "best efforts": digest(None if efforts is None else [efforts.family, efforts.data]),
            "curves": digest(None if curves is None else [curves.family, curves.data]),
            "route": digest(None if route is None else [route.family, route.detail, route.overview,
                                                        route.counts]),
        }
    out["(files)"] = {raw.sha256[:12]: digest([
        raw.status, raw.error_code, raw.format, raw.fit_serial_number, raw.fit_time_created, raw.read_start,
        raw.read_elapsed_s, raw.read_family, raw.read_distance_m, raw.read_samples, sources[raw.pk],
        ActivitySource.objects.of(athlete).filter(raw_file=raw).exists()])
        for raw in RawFile.objects.of(athlete)}
    out["(all)"] = {
        "workouts": digest(Activity.objects.of(athlete).count()),
        "entries": digest(sorted(SourceRecord.objects.of(athlete).values_list(
            "connection__kind", "source_id", "name", "perceived_exertion", "tier"))),
        "fitness rows": digest(list(MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key")
                                    .values_list("date", "scope", "key", "value", "low", "high",
                                                 "model_version", "explanation"))),
        "records": digest(sorted(Achievement.objects.of(athlete).filter(retired_at__isnull=True)
                                 .values_list("family", "effort", "period", "start", "day", "value",
                                              "score", "rank_at_time", "rank_now"))),
    }
    return out


def differences(one: dict[str, dict[str, str]], other: dict[str, dict[str, str]]) -> list[str]:
    """Where two states differ: workout keys and field names only."""
    found = [f"only in one: {key[:12]}" for key in sorted(set(one) ^ set(other))]
    for key in sorted(set(one) & set(other)):
        found.extend(f"{key[:12]}: {name}" for name in sorted(set(one[key]) | set(other[key]))
                     if one[key].get(name) != other[key].get(name))
    return found


def run_jobs_shuffled(seed: int) -> None:
    """Run the queued jobs in a made-up order, until none is left."""
    app.perform_import_paths()
    rng = random.Random(seed)  # noqa: S311 (a made-up order, not a secret)
    while True:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id, task_name, args FROM procrastinate_jobs WHERE status = 'todo'")
            rows = sorted(cursor.fetchall())
            if not rows:
                return
            job_id, name, args = rng.choice(rows)
            cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [job_id])
        app.tasks[name](**(json.loads(args) if isinstance(args, str) else args))


def sha_of(data: bytes) -> str:
    return store.identify(data).sha256


Step = Callable[[Athlete], Any]


@pytest.fixture
def twice(tmp_path: Path) -> Exports:
    """The exports of the same workout twice in one export (part 4b), unpacked and read."""
    built = build_twice_exports(tmp_path / "garmin.zip", tmp_path / "strava.zip")
    unpack(built.garmin.path, tmp_path / "unpacked-garmin")
    unpack(built.strava.path, tmp_path / "unpacked-strava")
    return Exports(built.garmin, built.strava, garmin.analyse(tmp_path / "unpacked-garmin"),
                   strava.analyse(tmp_path / "unpacked-strava"))


@pytest.mark.django_db
def test_the_exports_end_the_same_in_either_order_with_the_jobs_in_any_order_and_imported_again(
        exports: Exports) -> None:
    order_gate(exports, WORKOUTS, "order")


@pytest.mark.django_db
def test_the_same_workout_twice_in_one_export_ends_the_same_in_every_order(twice: Exports) -> None:
    """The order gate over the exports of part 4b's cases: two files of one export within 2 min (a FIT and a
    GPX; two FIT files with other sample counts; two watches, one of them in the other export too), a file
    and an entry of one export, two entries of one export (in each list), a chain of three with its middle
    one in the other export too."""
    assert strava.refusal(twice.strava_analysis) is None
    assert garmin.refusal(twice.garmin_analysis) is None
    athlete = order_gate(twice, TWICE_WORKOUTS, "twice")
    dry = merge.decide([*strava.merge_members(twice.strava_analysis),
                        *garmin.merge_members(twice.garmin_analysis)])
    stored = merge_entered.stored_decision(athlete.pk)
    assert dry.summary() == stored.summary()
    tiers = Counter(group.tier for group in dry.groups)
    assert tiers[merge.TIER_SAME_SOURCE_TWICE] == 5  # two watches, FIT and GPX, two FITs, a swim in each list
    counted = Counter(item.code for item in dry.counted)
    assert counted[merge.SAME_SOURCE_CHAIN] == 1
    assert counted[merge.OVERLAP_SAME_SOURCE_FILE_AND_ENTERED] == 1  # the fallback: counted, not joined
    # The better file shows: Garmin's two watches by the samples, Strava's FIT over its GPX, the denser FIT.
    by_key = {w.key: w for w in twice.garmin.workouts}
    shown = {w.id: w.name for w in activities_read.page(athlete, 0, 200).items}
    watches = ActivitySource.objects.of(athlete).get(
        raw_file__sha256=sha_of(garmin_workout_fit(by_key["two_watches"])))
    assert (watches.primary, watches.tier) == (True, merge.TIER_SAME_SOURCE_TWICE)
    assert ActivitySource.objects.of(athlete).filter(activity_id=watches.activity_id).count() == 2
    assert shown[watches.activity_id] == f"{PERSONA.first_name} on Strava"  # Strava's name, as ever
    joined = ActivitySource.objects.of(athlete).filter(tier=merge.TIER_SAME_SOURCE_TWICE)
    primaries = set(joined.filter(primary=True).values_list("raw_file__format", flat=True))
    others = sorted(joined.filter(primary=False).values_list("raw_file__format", flat=True))
    assert primaries == {"fit"}
    assert others == ["fit", "fit", "gpx"]
    # The swim entered twice, in each list: one simple workout with two entries of one source.
    for kind in (ConnectionKind.STRAVA_ARCHIVE.value, ConnectionKind.GARMIN_EXPORT.value):
        twice_entered = SourceRecord.objects.of(athlete).filter(connection__kind=kind,
                                                                tier=merge.TIER_SAME_SOURCE_TWICE)
        assert twice_entered.count() == 2
        assert len(set(twice_entered.values_list("activity_id", flat=True))) == 1


def order_gate(exports: Exports, workouts: int, label: str) -> Athlete:
    """Both exports imported in either order, with the jobs in any order, each imported again: the same
    workouts, values, primaries, names, ratings, tier codes and derived rows every time, and a further import
    writes nothing. Returns the last athlete."""
    def from_strava(athlete: Athlete) -> Any:
        return strava.import_for_real(athlete, exports.strava_analysis)

    def from_garmin(athlete: Athlete) -> Any:
        return garmin.import_for_real(athlete, exports.garmin_analysis)

    def jobs(athlete: Athlete) -> None:
        run_jobs()

    def shuffled(seed: int) -> Step:
        return lambda athlete: run_jobs_shuffled(seed)

    scenarios: list[tuple[Step, ...]] = [
        (from_strava, from_garmin, jobs),
        (from_garmin, from_strava, jobs),
        (from_strava, jobs, from_garmin, jobs),
        (from_garmin, jobs, from_strava, jobs),
        (from_strava, from_garmin, shuffled(1)),
        (from_garmin, from_strava, shuffled(2)),
        (from_strava, shuffled(3), from_garmin, shuffled(4)),
        (from_garmin, shuffled(5), from_strava, shuffled(6)),
        # Each imported a second time before its jobs ran, and a third time after.
        (from_strava, from_strava, from_garmin, from_garmin, shuffled(7), from_garmin, from_strava, jobs),
        (from_garmin, from_strava, from_garmin, shuffled(8), from_strava, jobs),
    ]
    first: dict[str, dict[str, str]] | None = None
    for number, steps in enumerate(scenarios):
        athlete = Athlete.objects.create(email=f"{label}{number}@example.invalid")
        for step in steps:
            step(athlete)
        assert queued() == []
        found = state(athlete)
        assert Activity.objects.of(athlete).count() == workouts, number
        assert merge_entered.audit(athlete.pk) == CLEAN, number
        if first is None:
            first = found
        assert differences(first, found) == [], number
        # Imported again, both, in the other order: nothing is written, nothing changes.
        again = [from_garmin, from_strava] if steps[0] is from_strava else [from_strava, from_garmin]
        with CaptureQueriesContext(connection) as queries:
            counts = [step(athlete) for step in again]
        writes = [q["sql"].split(None, 1)[0].upper() for q in queries.captured_queries]
        assert not {"INSERT", "UPDATE", "DELETE"} & set(writes), number
        assert queued() == []
        assert all(c["files_new"] == 0 and c["files_stored_already_new_to_this_source"] == 0 for c in counts)
        assert differences(first, state(athlete)) == [], number
    return athlete


@pytest.mark.django_db
def test_what_the_merge_makes_of_the_made_up_exports(exports: Exports, athlete: Athlete,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    garmin.import_for_real(athlete, exports.garmin_analysis)
    counts = strava.import_for_real(athlete, exports.strava_analysis)
    assert (counts["entered_new"], counts["entered_joined"]) == (2, 1)
    assert counts["files_stored_already_new_to_this_source"] == 1  # the same bytes
    run_jobs()
    # Nothing of the exports in a log line: no name, place, address, serial number or source id.
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "processed" in logged
    markers = [PERSONA.first_name, PERSONA.last_name, PERSONA.city, PERSONA.email, str(PERSONA.serial),
               *PERSONA.gear, *(str(value) for value in exports.garmin.ids.values()), *exports.sharing.ids]
    assert not [marker for marker in markers if marker in logged]
    by_key = {w.key: w for w in exports.garmin.workouts}
    shown = {w.id: w.name for w in activities_read.page(athlete, 0, 200).items}
    strava_name = f"{PERSONA.first_name} on Strava"

    # The same bytes: one stored file that both exports hold, one workout, Strava's name.
    same_bytes = RawFile.objects.of(athlete).get(sha256=sha_of(garmin_workout_fit(by_key["run_same_bytes"])))
    link = ActivitySource.objects.of(athlete).get(raw_file=same_bytes)
    assert (link.primary, link.tier) == (True, merge.TIER_ALONE)
    assert sorted(FileOrigin.objects.of(athlete).filter(raw_file=same_bytes)
                  .values_list("connection__kind", flat=True)) == ["garmin_export", "strava_archive"]
    assert shown[link.activity_id] == strava_name

    # The same file_id in other bytes: one workout with two files, Garmin's the primary, Strava's name.
    garmin_copy = RawFile.objects.of(athlete).get(
        sha256=sha_of(garmin_workout_fit(by_key["ride_same_file_id"])))
    link = ActivitySource.objects.of(athlete).get(raw_file=garmin_copy)
    others = ActivitySource.objects.of(athlete).filter(activity_id=link.activity_id).exclude(pk=link.pk)
    assert (link.primary, link.tier) == (True, merge.TIER_SAME_FILE_ID)
    assert [(o.primary, o.tier, o.fields) for o in others] == [(False, merge.TIER_SAME_FILE_ID, [])]
    assert [kind for kind, in FileOrigin.objects.of(athlete).filter(raw_file=others[0].raw_file)
            .values_list("connection__kind")] == ["strava_archive"]
    assert shown[link.activity_id] == strava_name

    # The simple workout both lists hold: one workout, Garmin's list values, Strava's name.
    pair = SourceRecord.objects.of(athlete).get(connection__kind="garmin_export",
                                                source_id=str(exports.garmin.ids["list_only"]))
    both = SourceRecord.objects.of(athlete).filter(activity_id=pair.activity_id)
    assert sorted(both.values_list("connection__kind", "tier")) == [
        ("garmin_export", merge.TIER_ENTERED_PAIR), ("strava_archive", merge.TIER_ENTERED_PAIR)]
    spin = Activity.objects.of(athlete).get(pk=pair.activity_id)
    assert (spin.sport, spin.elapsed_s, spin.distance_m) == ("indoor_cycling", pytest.approx(2460.0),
                                                             pytest.approx(19200.0))
    assert shown[spin.pk] == strava_name

    # Strava's two GPX of the one hike are the same workout twice in one export (part 4b): one workout, the
    # one with more samples the primary (the earlier, when they have as many).
    hike = ActivitySource.objects.of(athlete).filter(tier=merge.TIER_SAME_SOURCE_TWICE)
    assert sorted(hike.values_list("raw_file__format", "primary")) == [("gpx", False), ("gpx", True)]
    assert len(set(hike.values_list("activity_id", flat=True))) == 1
    assert shown[hike[0].activity_id] == strava_name

    # Everything else stays apart and is counted.
    decision = merge_entered.stored_decision(athlete.pk)
    assert Activity.objects.of(athlete).count() == len(decision.groups) == WORKOUTS
    tiers = Counter(group.tier for group in decision.groups)
    assert (tiers[merge.TIER_SAME_BYTES], tiers[merge.TIER_SAME_FILE_ID], tiers[merge.TIER_ENTERED_PAIR],
            tiers[merge.TIER_SAME_SOURCE_TWICE]) == (1, 1, 1, 1)
    counted = Counter(item.code for item in decision.counted)
    assert counted[merge.FUZZY_FILES] == 2  # a GPX of a Garmin run; Strava's hike (two GPX) of Garmin's
    assert counted[merge.FUZZY_FILE_AND_ENTERED] >= 2  # a row by hand over a file; a file over a list entry
    assert counted[merge.OVERLAP_SAME_SOURCE_FILES] == 0  # Strava's two GPX of the one hike: joined now
    assert merge_entered.audit(athlete.pk) == CLEAN


@dataclass(frozen=True)
class Combined:
    """The combined dry run's made-up exports (``build_combined_exports``), unpacked and read."""

    exports: CombinedExports
    strava_analysis: strava.Analysis
    garmin_analysis: garmin.Analysis


@pytest.fixture
def combined(tmp_path: Path) -> Combined:
    exports = build_combined_exports(tmp_path / "garmin.zip", tmp_path / "strava.zip")
    unpack(exports.garmin.path, tmp_path / "unpacked-garmin")
    unpack(exports.strava.path, tmp_path / "unpacked-strava")
    return Combined(exports, strava.analyse(tmp_path / "unpacked-strava"),
                    garmin.analyse(tmp_path / "unpacked-garmin"))


def facts(member: merge.Member) -> tuple[object, ...]:
    """A member's facts, without its ``ref`` (a sha256 in the dry run, a row's id in the database)."""
    return (member.source, member.entered, member.fmt, member.sha256, member.file_id, member.start,
            member.elapsed_s, member.family, member.distance_m, member.read, member.samples)


def unmatched(one: list[merge.Member], other: list[merge.Member]) -> list[str]:
    """The members ``one`` has and ``other`` has not: their source and whether a file, never a value."""
    missing = Counter(map(facts, one)) - Counter(map(facts, other))
    return sorted(f"{found[0]} {'entry' if found[1] else 'file'}" for found in missing.elements())


@pytest.mark.django_db
@pytest.mark.parametrize("order", ["strava first, jobs between", "garmin first, jobs shuffled at the end"])
def test_the_rule_over_the_two_folders_says_what_the_import_stores(combined: Combined, athlete: Athlete,
                                                                  order: str) -> None:
    """The combined dry run's facts and merge section (no database) against the stored rows after the real
    import of both, in either order, every job run until none is left (a reread or settle job saves
    others: a queue that was empty once is not settled)."""
    dry_members = [*strava.merge_members(combined.strava_analysis),
                   *garmin.merge_members(combined.garmin_analysis)]
    dry = merge.decide(dry_members)
    if order.startswith("strava"):
        strava.import_for_real(athlete, combined.strava_analysis)
        run_jobs()
        garmin.import_for_real(athlete, combined.garmin_analysis)
        run_jobs()
    else:
        garmin.import_for_real(athlete, combined.garmin_analysis)
        strava.import_for_real(athlete, combined.strava_analysis)
        run_jobs_shuffled(11)
    assert queued() == []
    stored = merge_entered.stored_decision(athlete.pk)
    assert merge_entered.audit(athlete.pk) == CLEAN

    # Every record as the rule sees it: the same facts, member for member (the format the loader reads, a
    # refused file with none of the engine's facts, no no_samples file, the entries that come in).
    files_stored = list(RawFile.objects.of(athlete).order_by("id"))
    stored_members = [m for found in merge_store.members_of(athlete.pk, files_stored).values() for m in found]
    stored_members += merge_entered.stored_entered(athlete.pk)[0]
    assert unmatched(dry_members, stored_members) == []
    assert unmatched(stored_members, dry_members) == []

    # The rule's answer, and the whole merge section the combined dry run prints, read over the stored rows.
    assert dry.summary() == stored.summary()
    links = garmin.link_kinds(combined.garmin_analysis)
    samples = both.samples_of(combined.strava_analysis, combined.garmin_analysis)
    assert both.merge_sections(dry, links, samples) == both.merge_sections(stored, links, samples)
    # 48 before part 4b; five fewer by the same workout twice in one export (three files on one key are one
    # workout, as are Strava's two GPX of a hike, Garmin's two watches and a swim entered twice), and the ten
    # workouts of the part 4b cases.
    assert len(dry.groups) == Activity.objects.of(athlete).count() == 48 - 5 + 10
    tiers = Counter(group.tier for group in dry.groups)
    assert tiers[merge.TIER_SAME_SOURCE_TWICE] == 3 + 5
    assert Counter(item.code for item in dry.counted)[merge.SAME_SOURCE_CHAIN] == 1

    # The same workouts, file by file: each group's contents and its primary's content.
    with_files = sorted((tuple(sorted(group.contents)), group.primary.sha256, group.link_tier)
                        for group in dry.groups if not group.entered)
    in_database = []
    for activity in Activity.objects.of(athlete).filter(has_file=True):
        found = list(ActivitySource.objects.of(athlete).filter(activity=activity).select_related("raw_file"))
        in_database.append((tuple(sorted(link.raw_file.sha256 for link in found)),
                            next(link.raw_file.sha256 for link in found if link.primary), found[0].tier))
    assert digest(with_files) == digest(sorted(in_database))
    simple = Counter(group.tier for group in dry.groups if group.entered)
    assert simple[merge.TIER_ENTERED_PAIR] == SourceRecord.objects.of(athlete).filter(
        tier=merge.TIER_ENTERED_PAIR, connection__kind=ConnectionKind.GARMIN_EXPORT.value).count() == 1
    assert sum(simple.values()) == Activity.objects.of(athlete).filter(has_file=False).count()

    # Garmin's links (both passes) are what is stored: a linked file's Garmin record names its row.
    named = set(SourceRecord.objects.of(athlete).filter(
        connection__kind=ConnectionKind.GARMIN_EXPORT.value, raw_file__isnull=False)
        .values_list("raw_file__sha256", flat=True))
    linked = {sha for sha, kind in links.items()
              if kind in (garmin.LINK_KIND_FIRST, garmin.LINK_KIND_SECOND)}
    assert (len(named), digest(sorted(named))) == (len(linked), digest(sorted(linked)))
    assert Counter(links.values())[garmin.LINK_KIND_SECOND] == 2
    # Only fixed words and counts in what the dry run prints.
    text = "\n".join(f"{label}: {value}" for _, lines in both.merge_sections(dry, links, samples)
                      for label, value in lines)
    for marker in (PERSONA.first_name, PERSONA.last_name, PERSONA.city, PERSONA.email, str(PERSONA.serial)):
        assert marker not in text
