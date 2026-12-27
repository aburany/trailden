"""A pool swim's lengths in the web app: stored with the streams, worked out again the same from them, both
clocks kept with the records and sent by the API, the GPS rule, and the update's recompute (the merge does not
move). Every file is made up; the known answers are the engine tests' (``engine/tests/test_pool_lengths.py``):
eight lengths of 25 m in 20 s each, 30 s at the wall after the fourth.
"""

from __future__ import annotations

import io
import json
import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from api_helpers import ApiClient
from django.core.management import call_command
from django.db import transaction
from training_helpers import T0, days, queued, run, run_jobs, store_and_process

from trailden_engine.pipeline import read_activity
from trailden_engine.records import ActivityEfforts
from trailden_engine.testing.synth import Leg, Scenario, pool_lengths, to_fit
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import (
    batches,
    files,
    merge,
    merge_entered,
    processing,
    records,
    records_read,
    store,
    streams,
    thresholds,
)
from trailden_web.training import recompute as recompute_rows
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.management.commands import import_both
from trailden_web.training.merge import Member
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityCurves,
    ActivityEdit,
    ActivityLoad,
    ActivityRoute,
    ActivitySource,
    BestEffort,
    RawFile,
)

OLD = "0.1.1"  # the engine before the lengths were read
# A path: the merge's whole printout before and after the update's recompute, written there (to paste).
AUDIT_DUMP = os.environ.get("TRAILDEN_POOL_AUDIT_DUMP")
STRAVA, GARMIN = ConnectionKind.STRAVA_ARCHIVE, ConnectionKind.GARMIN_EXPORT
CLEAN = {merge.NEEDS_MERGE: 0, "stored_together_against_the_rule": 0, "primary_not_the_rules": 0,
         "workouts_with_files_and_no_primary": 0, "read_files_in_no_workout": 0}


def pool(start: datetime = T0, *, count: int = 8, **extra: Any) -> bytes:
    """A pool swim as most real files are: lengths, a pool length, records with no distance and no speed."""
    values: dict[str, Any] = {"lengths": True, "pool_length_m": 25.0, "device_distance": False,
                              "device_speed": False, **extra}
    return to_fit(Scenario(pool_lengths(count, 25.0, 20, rest_every=4, rest_s=30), "swimming", "lap_swimming",
                           start=start, origin=None, start_altitude_m=None, **values))


def lake(start: datetime) -> bytes:
    """An open-water swim with GPS: 400 m in 400 s."""
    return to_fit(Scenario((Leg(400, 1.0),), "swimming", "open_water", start=start))


def efforts_of(athlete: Athlete, activity: Activity) -> ActivityEfforts:
    return ActivityEfforts.from_dict(BestEffort.objects.of(athlete).get(activity=activity).data)


def clocks(athlete: Athlete, activity: Activity) -> dict[str, tuple[float, float | None]]:
    """Each distance effort of a workout: (swim time, race clock)."""
    return {e.code: (e.value, e.race_s) for e in efforts_of(athlete, activity).efforts
            if e.code.startswith("distance:")}


def entries(athlete: Athlete, effort: str) -> list[tuple[int | None, float, float | None, int]]:
    """The all-time entries of one effort: (workout, value, race clock, rank now), best first."""
    return [(row.activity_id, row.value, row.race_s, row.rank_now) for row in
            Achievement.objects.of(athlete).filter(effort=effort, period="all", retired_at__isnull=True)
            .order_by("rank_now", "start")]


@pytest.mark.django_db
def test_a_pool_swim_is_stored_with_its_lengths_and_both_clocks(owner: Athlete, api: ApiClient) -> None:
    data = pool()
    store_and_process(owner, data)
    activity = Activity.objects.of(owner).get()
    assert (activity.family, activity.indoor, activity.sample_count) == ("swim", True, 191)
    assert (activity.distance_m, activity.distance_source) == (pytest.approx(200.0), "lengths")
    assert activity.avg_speed_mps == pytest.approx(200.0 / 190.0)
    # What the merge reads of the file: the records' own count and times; the distance is the lengths' now.
    raw = RawFile.objects.of(owner).get()
    assert (raw.read_samples, raw.read_elapsed_s, raw.read_family, raw.read_start) == (191, 190.0, "swim", T0)
    assert raw.read_distance_m == pytest.approx(200.0)
    # The lengths are kept with the streams, as the engine read them.
    stored = streams.read(activity.streams_path)
    engine = read_activity(data)
    assert stored.pool is not None
    assert stored.pool == engine.streams.pool
    assert len(stored.pool.lengths) == 9  # eight lengths and a rest
    np.testing.assert_array_equal(stored.channels["distance"], engine.streams.channels["distance"])
    np.testing.assert_array_equal(stored.channels["speed"], engine.streams.channels["speed"])
    # Stage A: swim time is the value, the race clock next to it.
    assert clocks(owner, activity) == {"distance:100m": (80.0, 80.0), "distance:200m": (160.0, 190.0)}
    row = BestEffort.objects.of(owner).get()
    assert row.distance_m == pytest.approx(200.0)
    # Stage B: the race clock is on the distance entries only.
    assert entries(owner, "distance:200m") == [(activity.pk, 160.0, 190.0, 1)]
    assert entries(owner, "distance:100m") == [(activity.pk, 80.0, 80.0, 1)]
    assert entries(owner, "longest:distance") == [(activity.pk, pytest.approx(200.0), None, 1)]
    assert not Achievement.objects.of(owner).exclude(effort__startswith="distance:").filter(
        race_s__isnull=False).exists()
    # The API sends both clocks: the records page, what is new, and the workout's own badges.
    found = json.loads(api.get("records", sport="swim").content)
    by_effort = {effort["effort"]: effort["entries"] for effort in found["sports"][0]["efforts"]}
    assert [(e["value"], e["race_clock_s"], e["unit"]) for e in by_effort["distance:200m"]] == [
        (160.0, 190.0, "s")]
    assert by_effort["longest:distance"][0]["race_clock_s"] is None
    assert by_effort["duration:swim_speed:60"][0]["race_clock_s"] is None
    page = json.loads(api.get(f"workouts/{activity.pk}").content)
    badges = {(badge["effort"], badge["year"]): badge for badge in page["records"]}
    assert badges[("distance:200m", None)]["value"] == 160.0
    assert badges[("distance:200m", None)]["race_clock_s"] == 190.0
    assert badges[("longest:moving_time", None)]["race_clock_s"] is None
    assert page["as_recorded"]["distance_source"] == "lengths"
    assert page["workout"]["distance_m"] == pytest.approx(200.0)


@pytest.mark.django_db
def test_a_pool_swims_moving_time_leaves_the_rests_out_and_moves_no_load(owner: Athlete,
                                                                         api: ApiClient) -> None:
    """Item 12 (Ákos, 14 Dec): a pool swim's moving time is its swim time, as on Garmin's page and Strava.
    28 lengths of 25 m in 20 s each (560 s swum, 9:20) and six rests of 30 s at the wall: 740 s (12:20) on the
    timer. Everything that reads the moving time follows; the file's own times and the load don't move."""
    store_and_process(owner, pool(count=28))
    activity = Activity.objects.of(owner).get()
    page = json.loads(api.get(f"workouts/{activity.pk}").content)
    assert page["workout"]["moving_s"] == 560
    assert page["workout"]["avg_speed_mps"] == pytest.approx(700.0 / 560.0)  # the pace: 1:20 /100 m
    assert (page["as_recorded"]["elapsed_s"], page["as_recorded"]["timer_s"]) == (740.0, 740.0)
    listed = json.loads(api.get("workouts").content)["items"]
    assert [(w["id"], w["moving_s"]) for w in listed] == [(activity.pk, 560)]
    assert entries(owner, "longest:moving_time") == [(activity.pk, 560.0, None, 1)]
    assert [t.moving_s for t in records_read.totals(owner, "year", T0.date(), T0.date()).totals] == [560]
    # The streak's 10 minutes: 12:20 on the timer was a workout day; 9:20 swum is not.
    now = T0 + days(1) / 12
    assert not records_read.streaks(owner, now=now).streaks.today_counts
    # The load keeps its seconds: with no threshold, the fallback over the timer's 740 s, as before item 12.
    load = ActivityLoad.objects.of(owner).get(activity=activity)
    assert (load.picked_method, load.picked_points) == ("fallback", pytest.approx(740 / 3600 * 50))
    # The other side of the streak line: 80 s more swum the same day (four lengths, no rest) make it 10:40.
    store_and_process(owner, pool(T0 + days(1) / 24, count=4))
    assert records_read.streaks(owner, now=now).streaks.today_counts


@pytest.mark.django_db
def test_an_edit_and_a_threshold_recompute_work_the_same_efforts_out_from_the_stored_streams(
        athlete: Athlete) -> None:
    """Every derived row is worked out from the stored row and streams alone: the lengths must be there."""
    store_and_process(athlete, pool())
    activity = Activity.objects.of(athlete).get()
    first = efforts_of(athlete, activity)
    assert clocks(athlete, activity) == {"distance:100m": (80.0, 80.0), "distance:200m": (160.0, 190.0)}
    # No threshold set: the fallback, the time alone (190 s at 50 points an hour).
    load = ActivityLoad.objects.of(athlete).get()
    assert (load.picked_method, load.picked_points) == ("fallback", pytest.approx(190 / 3600 * 50))
    # An RPE: the rows are worked out again from the stored streams.
    assert processing.save_edit(activity, name="", sport_override="", rpe=6.0) == processing.EDIT_WORKED_OUT
    assert efforts_of(athlete, activity) == first
    curves = ActivityCurves.objects.of(athlete).get().data["curves"]
    assert curves["swim_speed"]["points"][0] == {"duration_s": 5, "value": pytest.approx(1.25), "start_s": 0}
    # A critical swim speed: the load takes the swim pace (160 s swum at exactly 1.25 m/s); the efforts stay.
    thresholds.type_in(athlete, T0 - days(30), {"swim.css": 1.25})
    run_jobs()
    load = ActivityLoad.objects.of(athlete).get()
    assert (load.picked_method, load.picked_points) == ("swim_pace", pytest.approx(160 / 3600 * 100))
    assert efforts_of(athlete, activity) == first
    # His own sport change away from swimming: no lengths rule, no race clock. And back: as it was.
    processing.save_edit(activity, name="", sport_override="other", rpe=6.0)
    changed = efforts_of(athlete, activity)
    assert changed.family == "other"
    assert all(effort.race_s is None for effort in changed.efforts)
    processing.save_edit(activity, name="", sport_override="", rpe=6.0)
    assert efforts_of(athlete, activity) == first
    run_jobs()
    assert entries(athlete, "distance:200m") == [(activity.pk, 160.0, 190.0, 1)]


@pytest.mark.django_db
def test_a_swim_with_gps_sets_no_distance_record_and_keeps_its_longest(athlete: Athlete) -> None:
    store_and_process(athlete, lake(T0), pool(T0 + days(1)))
    open_water, in_pool = Activity.objects.of(athlete).order_by("start_time")
    assert (open_water.has_gps, open_water.indoor, in_pool.indoor) == (True, False, True)
    # The open-water swim has its efforts (stage A leaves nothing out): 100 m in 100 s, no race clock of its
    # own. Its time is made faster than the pool's here (60 s), so the rule shows and not the order.
    assert clocks(athlete, open_water)["distance:100m"] == (pytest.approx(100.0), None)
    row = BestEffort.objects.of(athlete).get(activity=open_water)
    for effort in row.data["efforts"]:
        if effort["code"] == "distance:100m":
            effort["value"] = 60.0
    row.save()
    with transaction.atomic():
        records.mark_stale(athlete.pk)
    run_jobs()
    assert entries(athlete, "distance:100m") == [(in_pool.pk, 80.0, 80.0, 1)]
    assert entries(athlete, "distance:200m") == [(in_pool.pk, 160.0, 190.0, 1)]
    # Its longest distance and time still count: 400 m and 400 s against the pool's 200 m and 190 s.
    assert [(pk, rank) for pk, _, _, rank in entries(athlete, "longest:distance")] == [
        (open_water.pk, 1), (in_pool.pk, 2)]
    assert [(pk, rank) for pk, _, _, rank in entries(athlete, "longest:moving_time")] == [
        (open_water.pk, 1), (in_pool.pk, 2)]


def keep(athlete: Athlete, kind: ConnectionKind, *data: bytes) -> list[int]:
    """Store files as an import of ``kind`` would (their jobs are saved, not run)."""
    batch = batches.open_batch(athlete, kind)
    found = [store.store_file(athlete, one, batch).raw_file_id for one in data]
    batches.close_batch(athlete, batch)
    return found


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


def recompute(*args: str) -> str:
    out = io.StringIO()
    call_command("recompute", *args, stdout=out)
    return out.getvalue()


def merge_printout(athlete: Athlete) -> str:
    """All that ``ops/manage.sh merge_audit`` prints."""
    out = io.StringIO()
    call_command("merge_audit", "--athlete-id", str(athlete.pk), stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_the_updates_recompute_reads_every_pool_swim_again_and_the_merge_does_not_move(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """As after the update: every row is of the engine before (0.1.1), the pool swims without a distance. One
    plain recompute (the update's ``recompute --defer`` and its jobs) ends with no job left, the merge's check
    all 0, the same workouts with the same files and primaries, and the pool swims worked out from their
    lengths. All that ``merge_audit`` prints is the same before and after, line for line: also the "counted,
    not joined" line of two pool files of two exports that are one swim by their times alone (two recordings:
    other bytes, another file_id). Neither had a distance before and both have the lengths' now, so the pair
    is counted as before."""
    same = pool(T0)  # the same bytes in both exports
    twin_garmin = pool(T0 + days(1), serial_number=3_400_000_077)  # one recording in two files (one file_id)
    twin_strava = pool(T0 + days(1), serial_number=3_400_000_077, product_name="another copy")
    # One swim on two watches: 100 m, the same times, nothing else in common. Counted, never joined.
    near_garmin = pool(T0 + days(5), count=4, serial_number=3_400_000_101)
    near_strava = pool(T0 + days(5), count=4, serial_number=3_400_000_202)
    keep(athlete, GARMIN, same, twin_garmin, pool(T0 + days(2), count=64), near_garmin)
    keep(athlete, STRAVA, same, twin_strava, run(T0 + days(3)), lake(T0 + days(4)), near_strava)
    run_jobs()
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert Activity.objects.of(athlete).count() == 7
    # The state the update finds: rows of the engine before, pool swims with no distance and no efforts.
    pools = Activity.objects.of(athlete).filter(sub_sport="lap_swimming")
    assert pools.count() == 5
    pools.update(distance_m=None, distance_source="none", avg_speed_mps=None)
    pool_files = RawFile.objects.of(athlete).filter(source__activity__in=pools)
    assert pool_files.count() == 6  # the twin's workout has two
    pool_files.update(read_distance_m=None)
    for model in (Activity, ActivityCurves, ActivityLoad, BestEffort, ActivityRoute, RawFile, Achievement):
        model.objects.of(athlete).update(engine_version=OLD)  # type: ignore[attr-defined]
    for row in BestEffort.objects.of(athlete).filter(activity__in=pools):
        row.data = {**row.data, "efforts": [], "distance_m": None, "engine_version": OLD}
        row.distance_m = None
        row.save()
    Achievement.objects.of(athlete).update(race_s=None)
    before = workouts(athlete)
    samples = dict(RawFile.objects.of(athlete).values_list("sha256", "read_samples"))
    starts = dict(RawFile.objects.of(athlete).values_list("sha256", "read_start"))
    stored_rule = merge_entered.stored_decision(athlete.pk).summary()
    assert dict(stored_rule)[f"counted, not joined: {merge.FUZZY_FILES}"] == 1
    printed_before = merge_printout(athlete)
    assert records_read.freshness(athlete).outdated

    # Every file is read exactly once by the update's recompute (no second pass), and nothing is left to read.
    every_file = sorted(RawFile.objects.of(athlete).values_list("id", flat=True))
    assert recompute_rows.stale_raw_files(athlete.pk, everything=False) == every_file
    read: list[int] = []
    real = processing.process_raw_file

    def counted(athlete_id: int, raw_file_id: int, *, force: bool = False) -> processing.Outcome:
        read.append(raw_file_id)
        return real(athlete_id, raw_file_id, force=force)

    monkeypatch.setattr(processing, "process_raw_file", counted)
    assert recompute("--defer") == f"athlete {athlete.pk}: job saved\n"
    assert run_jobs() >= 1
    monkeypatch.undo()
    assert sorted(read) == every_file
    assert recompute_rows.stale_raw_files(athlete.pk, everything=False) == []
    assert queued() == []  # no job left
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert workouts(athlete) == before  # the same workouts, files and primaries
    assert dict(RawFile.objects.of(athlete).values_list("sha256", "read_samples")) == samples
    assert dict(RawFile.objects.of(athlete).values_list("sha256", "read_start")) == starts
    assert merge_entered.stored_decision(athlete.pk).summary() == stored_rule
    printed_after = merge_printout(athlete)
    if AUDIT_DUMP:
        Path(AUDIT_DUMP).write_text(f"===== before the recompute =====\n{printed_before}"
                                    f"===== after the recompute and its jobs =====\n{printed_after}")
    assert printed_after == printed_before  # every line: the totals, the tiers, the primaries, the counted
    assert printed_after.rstrip("\n").endswith(import_both.FINAL)
    assert records_read.freshness(athlete).up_to_date
    for model in (Activity, ActivityCurves, ActivityLoad, BestEffort, ActivityRoute, RawFile):
        versions = set(model.objects.of(athlete).values_list("engine_version", flat=True))  # type: ignore[attr-defined]
        assert versions == {ENGINE_VERSION}, model.__name__
    current = Achievement.objects.of(athlete).filter(retired_at__isnull=True)
    assert set(current.values_list("engine_version", flat=True)) == {ENGINE_VERSION}
    # The pool swims are worked out from their lengths now; all three files of them have the distance.
    assert sorted(pools.values_list("distance_m", "distance_source")) == [
        (100.0, "lengths"), (100.0, "lengths"), (200.0, "lengths"), (200.0, "lengths"), (1600.0, "lengths")]
    assert sorted(pool_files.values_list("read_distance_m", flat=True)) == [
        100.0, 100.0, 200.0, 200.0, 200.0, 1600.0]
    long_swim = pools.get(distance_m=1600.0)
    assert clocks(athlete, long_swim)["distance:1500m"] == (1200.0, 1200.0 + 14 * 30)
    assert entries(athlete, "distance:1500m") == [(long_swim.pk, 1200.0, 1620.0, 1)]
    hundreds = entries(athlete, "distance:100m")
    assert [(value, race, rank) for _, value, race, rank in hundreds] == [
        (80.0, 80.0, 1), (80.0, 80.0, 2), (80.0, 80.0, 3)]  # equal in whole seconds: the earlier stays ahead
    lake_swim = Activity.objects.of(athlete).get(sub_sport="open_water")
    assert lake_swim.pk not in {pk for pk, _, _, _ in hundreds}  # the GPS swim (100 s) is in no distance list
    assert not Achievement.objects.of(athlete).filter(activity=lake_swim, effort__startswith="distance:",
                                                      retired_at__isnull=True).exists()
    # A second recompute finds nothing to do.
    assert recompute() == f"athlete {athlete.pk}: activities=0 retried=0 failed=0 errors=none\n"
    assert queued() == []
    assert workouts(athlete) == before


def primaries(athlete: Athlete) -> dict[int, int]:
    """Each workout's primary file (row ids)."""
    return dict(ActivitySource.objects.of(athlete).filter(primary=True).values_list("activity_id",
                                                                                    "raw_file_id"))


@pytest.mark.django_db
def test_a_recompute_cut_off_between_a_pairs_two_files_is_finished_by_a_plain_one(athlete: Athlete) -> None:
    """The review's S3 (its web probe W3). Two files of ONE export that are one swim and tie on everything the
    primary is picked by before the distance. The update's recompute is cut off after it read the file that
    is not the primary (the worker killed): that file has the lengths' distance, the stored primary none
    yet, so the primary flips, and the workout's rows are all of the new engine. A plain recompute must still
    read the file that was missed: it is a processed file of another engine."""
    one = pool(T0 + days(1), serial_number=3_400_000_500)
    two = pool(T0 + days(1), serial_number=3_400_000_500, product_name="another copy")
    ids = keep(athlete, GARMIN, one, two)
    run_jobs()
    before = primaries(athlete)
    (workout, stored_primary), = before.items()
    other = next(pk for pk in ids if pk != stored_primary)
    processing.save_edit(Activity.objects.of(athlete).get(), name="my swim", sport_override="", rpe=7.0)
    run_jobs()
    edit = list(ActivityEdit.objects.of(athlete).values_list("id", "activity_id", "name", "rpe"))
    assert edit == [(edit[0][0], workout, "my swim", 7.0)]
    # The state the update finds, then the run that is cut off: one file read, the worker gone.
    pools = Activity.objects.of(athlete).filter(sub_sport="lap_swimming")
    pools.update(distance_m=None, distance_source="none", avg_speed_mps=None)
    RawFile.objects.of(athlete).update(read_distance_m=None)
    for model in (Activity, ActivityCurves, ActivityLoad, BestEffort, ActivityRoute, RawFile, Achievement):
        model.objects.of(athlete).update(engine_version=OLD)  # type: ignore[attr-defined]
    assert processing.process_raw_file(athlete.pk, other, force=True).wrote_workout
    run_jobs()
    assert primaries(athlete) == {workout: other}  # flipped: the file read has a distance, its twin none
    assert merge_entered.audit(athlete.pk) == CLEAN  # the merge's check agrees with the flipped state
    assert sorted(RawFile.objects.of(athlete).values_list("engine_version", flat=True)) == [OLD,
                                                                                           ENGINE_VERSION]
    # The file that was missed is in a plain recompute's list, and only it.
    assert recompute_rows.stale_raw_files(athlete.pk, everything=False) == [stored_primary]
    assert recompute() == f"athlete {athlete.pk}: activities=1 retried=0 failed=0 errors=none\n"
    run_jobs()
    assert primaries(athlete) == before  # the primary as before the update
    assert list(ActivityEdit.objects.of(athlete).values_list("id", "activity_id", "name", "rpe")) == edit
    assert list(Activity.objects.of(athlete).values_list("id", flat=True)) == [workout]
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert queued() == []
    assert set(RawFile.objects.of(athlete).values_list("engine_version", "read_distance_m")) == {
        (ENGINE_VERSION, 200.0)}
    # Nothing is left to read: a second plain recompute does nothing.
    assert recompute_rows.stale_raw_files(athlete.pk, everything=False) == []
    assert recompute() == f"athlete {athlete.pk}: activities=0 retried=0 failed=0 errors=none\n"
    assert queued() == []


def member(ref: str, source: ConnectionKind, sha: str, *, distance: float | None, samples: int = 191,
           serial: int | None = 3_400_000_077, start: float = 1000.0) -> Member:
    return Member(ref=ref, source=source.value, fmt="fit", sha256=sha, fit_serial=serial, fit_created=1000.0,
                  start=start, elapsed_s=190.0, family="swim", distance_m=distance, read=True,
                  samples=samples)


def shape(decision: merge.Decision) -> list[tuple[tuple[str, ...], str, str]]:
    return sorted((tuple(sorted(group.refs)), group.primary.ref, group.tier) for group in decision.groups)


def test_the_merges_joins_and_primaries_do_not_read_a_files_distance() -> None:
    """A pool file's distance moves with this fix (none before, the lengths' now), also halfway through a
    recompute, when one file of a workout has it and its twin not yet. The rule joins files by their bytes,
    their file_id and their times, and picks the primary by source, format and sample count: none of that
    reads the distance."""
    for garmin, strava, other in ((None, None, None), (200.0, None, None), (None, 200.0, 200.0),
                                  (200.0, 200.0, 200.0), (200.0, 400.0, None)):
        decision = merge.decide([
            member("1", GARMIN, "aa", distance=garmin), member("2", STRAVA, "bb", distance=strava),
            member("3", STRAVA, "cc", distance=other, samples=150),
            member("4", GARMIN, "dd", distance=garmin, serial=None, start=90_000.0),
            member("4", STRAVA, "dd", distance=garmin, serial=None, start=90_000.0)])
        assert shape(decision) == [(("1", "2", "3"), "1", merge.TIER_SAME_FILE_ID),
                                   (("4",), "4", merge.TIER_SAME_BYTES)]
    # The one place it is read for files: the last tie break but one, between two files of one source and
    # format with the same sample count, start and elapsed time. Both are read by the same engine, so both
    # have the lengths' distance in the end, and the sha256 decides as before.
    tied = [member("1", STRAVA, "bb", distance=None), member("2", STRAVA, "aa", distance=None)]
    assert merge.decide(tied).groups[0].primary.ref == "2"
    after = [member("1", STRAVA, "bb", distance=200.0), member("2", STRAVA, "aa", distance=200.0)]
    assert merge.decide(after).groups[0].primary.ref == "2"


def counted(decision: merge.Decision) -> dict[str, int]:
    """The "counted, not joined" lines above 0."""
    return {label.removeprefix("counted, not joined: "): value for label, value in decision.summary()
            if label.startswith("counted, not joined: ") and value}


def test_the_counted_lines_a_pool_files_distance_can_move() -> None:
    """The one thing of the merge's printout that reads a file's distance: whether two workouts of two exports
    that are near each other in time are counted as "fuzzy" (the distances agree within 5 %, or neither has
    one) or as an "overlap" (they don't). A pool file had no distance before and has the lengths' now, so a
    pair with one such file can change its line. Nothing is joined either way: the workouts, the tiers and the
    primaries are the same."""
    def pair(distance: float | None, other: Member) -> merge.Decision:
        # A pool file of Garmin's and something of Strava's at the same time, with nothing else in common.
        return merge.decide([member("1", GARMIN, "aa", distance=distance, serial=101), other])

    def unjoined(decision: merge.Decision) -> list[tuple[tuple[str, ...], str, str]]:
        return [(group.refs, group.primary.ref, group.tier) for group in decision.groups]

    cases = (
        # Strava's copy is a file with a distance of its own (no lengths in it: a TCX, say): the two did not
        # agree (none against 200 m), and agree now.
        (member("2", STRAVA, "bb", distance=200.0, serial=None), {merge.OVERLAP_OTHER_SOURCE: 1},
         {merge.FUZZY_FILES: 1}),
        # Strava's copy is a file with no distance at all: they agreed (none, none), and don't now.
        (member("2", STRAVA, "bb", distance=None, serial=None), {merge.FUZZY_FILES: 1},
         {merge.OVERLAP_OTHER_SOURCE: 1}),
        # Strava has the swim only as a row of its list, with a distance.
        (Member(ref="2", source=STRAVA.value, entered=True, start=1000.0, elapsed_s=190.0, family="swim",
                distance_m=200.0), {merge.OVERLAP_OTHER_SOURCE: 1}, {merge.FUZZY_FILE_AND_ENTERED: 1}),
        # Two pool files with lengths (two watches): neither had a distance, both have the same now.
        (member("2", STRAVA, "bb", distance=None, serial=202), {merge.FUZZY_FILES: 1}, None),
    )
    for other, before, after in cases:
        was = pair(None, other)
        now = pair(200.0, replace(other, distance_m=200.0) if after is None else other)
        assert (counted(was), counted(now)) == (before, before if after is None else after)
        assert unjoined(was) == unjoined(now)
        assert len(was.groups) == 2  # never joined


@pytest.mark.django_db
def test_the_streams_file_keeps_its_layout_and_refuses_broken_lengths(athlete: Athlete) -> None:
    store_and_process(athlete, pool(), run(T0 + days(1)))
    swim, other = Activity.objects.of(athlete).order_by("start_time")

    def arrays(activity: Activity) -> dict[str, np.ndarray]:
        with np.load(files.absolute(activity.streams_path), allow_pickle=False) as npz:
            return {name: npz[name] for name in npz.files}

    # A workout without lengths is laid out exactly as before: no key of the pool.
    assert not {name for name in arrays(other) if name.startswith("pool")}
    assert streams.read(other.streams_path).pool is None
    stored = arrays(swim)
    assert {name for name in stored if name.startswith("pool")} == {"pool_m", "pool_unit", "pool_lengths"}
    assert stored["pool_lengths"].shape == (9, 4)
    assert float(stored["pool_m"]) == 25.0
    assert str(stored["pool_unit"]) == "metric"
    good = streams.read(swim.streams_path)

    def written(changed: dict[str, np.ndarray]) -> str:
        path = files.absolute(swim.streams_path)
        with path.open("wb") as handle:
            np.savez_compressed(handle, **changed)  # type: ignore[arg-type]
        try:
            return "read" if streams.read(swim.streams_path) is not None else ""
        except files.StorageError as exc:
            return exc.code

    assert written(stored) == "read"
    rows = stored["pool_lengths"]
    for broken in (
        {k: v for k, v in stored.items() if k != "pool_unit"},  # not all three
        {**stored, "pool_m": np.array(0.0)}, {**stored, "pool_m": np.array(np.nan)},
        {**stored, "pool_m": np.array([25.0])}, {**stored, "pool_unit": np.array("furlongs")},
        {**stored, "pool_unit": np.array(3)}, {**stored, "pool_lengths": rows[:, :3]},
        {**stored, "pool_lengths": rows.astype(np.float32)},
        {**stored, "pool_lengths": np.where(rows == 1.0, 2.0, rows)},  # neither active nor idle
        {**stored, "pool_lengths": rows[rows[:, 0] == 0.0]},  # no active length
        {**stored, "pool_extra": np.array(1.0)},
    ):
        assert written(broken) == "streams_unreadable"
    assert written(stored) == "read"
    assert streams.read(swim.streams_path).pool == good.pool
    # The next release stores a stroke per length in a fifth column: read here as well, without it, so going
    # back from that release loses no swim. A sixth column is nobody's.
    strokes = np.full((len(rows), 1), np.nan)
    strokes[0] = 2.0
    assert written({**stored, "pool_lengths": np.hstack([rows, strokes])}) == "read"
    assert streams.read(swim.streams_path).pool == good.pool
    assert written({**stored, "pool_lengths": np.hstack([rows, strokes, strokes])}) == "streams_unreadable"
