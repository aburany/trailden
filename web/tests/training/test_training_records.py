"""Best efforts and records in the database (step 5c): stage A per activity, stage B kept up to date by key.

Each test makes a change through the real path (a file stored and processed, an edit, a deletion, a home zone,
a setting, a version recompute), runs the queued jobs, and compares the stored entries with a fresh
``records_of`` over the stored best efforts, made here independently (from each row's jsonb). Exact equality.
Keys are checked too: a key once found keeps its first-found time and its "new" flag, whatever comes after.
"""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from django.core.management import call_command
from django.db import transaction
from training_helpers import (
    ORIGIN,
    T0,
    days,
    fresh_records,
    queued,
    ride,
    run_jobs,
    stage_a_items,
    store_all,
    store_and_process,
    stored_records,
    strength,
)

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.records import ActivityEfforts, RecordSettings
from trailden_engine.testing.synth import Leg, Scenario, to_fit, to_gpx
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import jobs, processing, recompute, records, records_read, thresholds
from trailden_web.training.days import set_home_zone
from trailden_web.training.jobs import PROCESS_TASK, RECOMPUTE_FITNESS_TASK, RECOMPUTE_RECORDS_TASK
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityCurves,
    ActivityLoad,
    BestEffort,
    RawFile,
    RecordsRecomputeMark,
)

H = 3600
OLD = "0.0.0-old"
ONE_K = "distance:1k"


def fast_run(start: datetime, speed: float, *, minutes: int = 20, fmt: str = "fit", **extra: Any) -> bytes:
    """A flat run at one speed: its 1 km takes 1000 / speed seconds."""
    scenario = Scenario((Leg(minutes * 60, speed, 150, cadence=84),), "running", start=start, origin=ORIGIN,
                        **extra)
    return {"fit": to_fit, "gpx": to_gpx}[fmt](scenario)


def assert_like_fresh(athlete: Athlete, settings: RecordSettings | None = None) -> None:
    """The stored entries are a fresh ``records_of``'s, the mark is gone, and every other stored key is
    retired."""
    stored = stored_records(athlete)
    assert stored  # a test with no entries would prove nothing
    assert stored == fresh_records(athlete, settings)
    assert not RecordsRecomputeMark.objects.of(athlete).exists()
    made = {entry.key for entry in stored}
    assert all(row.retired_at is not None for row in Achievement.objects.of(athlete) if row.key not in made)


def snapshot(athlete: Athlete) -> dict[str, dict[str, object]]:
    """Every stored row, retired ones too, with every column."""
    return {row["key"]: row for row in Achievement.objects.of(athlete).values()}


def first_found(athlete: Athlete) -> dict[str, tuple[datetime, bool]]:
    """Each stored key's first-found time and whether it was announced."""
    return {key: (found, announced) for key, found, announced in
            Achievement.objects.of(athlete).values_list("key", "found_at", "announced")}


def keys_of(athlete: Athlete, activity: Activity) -> set[str]:
    """The keys of an activity's entries that are not retired."""
    return set(Achievement.objects.of(athlete).filter(activity=activity, retired_at__isnull=True)
               .values_list("key", flat=True))


def by_start(athlete: Athlete) -> dict[datetime, Activity]:
    return {a.start_time: a for a in Activity.objects.of(athlete)}


@pytest.fixture
def results(monkeypatch: pytest.MonkeyPatch) -> list[records.RecordsRecompute]:
    """What every records job did, in order (the job calls ``records.recompute_marked``)."""
    found: list[records.RecordsRecompute] = []
    real = records.recompute_marked

    def spy(athlete_id: int) -> records.RecordsRecompute:
        result = real(athlete_id)
        found.append(result)
        return result

    monkeypatch.setattr(records, "recompute_marked", spy)
    return found


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """Sets the moment a records pass is run at (when its new keys are found)."""

    def set_to(moment: datetime) -> None:
        monkeypatch.setattr(records, "clock", lambda: moment)

    return set_to


def done(found: list[records.RecordsRecompute]) -> list[records.RecordsRecompute]:
    return [r for r in found if r.done]


# ------------------------------------------------------------------ stage A


@pytest.mark.django_db
def test_each_activity_has_one_row_of_best_efforts_its_columns_copied_from_the_result(
        athlete: Athlete) -> None:
    store_and_process(athlete, fast_run(T0, 3.5), ride(T0 + days(1), minutes=30),
                      fast_run(T0 + days(2), 3.4, utc_offset_s=-5 * H), strength(T0 + days(3)))
    rows = list(BestEffort.objects.of(athlete).select_related("activity"))
    assert len(rows) == Activity.objects.of(athlete).count() == 4
    for row in rows:
        assert json.loads(json.dumps(row.data, allow_nan=False)) == row.data
        found = ActivityEfforts.from_dict(row.data)
        assert (row.family, row.start, row.utc_offset_min, row.distance_m, row.moving_s, row.climb_m,
                row.engine_version, row.settings_version) == (
            found.family, found.start, found.utc_offset_min, found.distance_m, found.moving_s, found.climb_m,
            found.engine_version, found.settings_version)
        assert (row.start, row.utc_offset_min) == (row.activity.start_time, row.activity.utc_offset_min)
        assert row.engine_version == ENGINE_VERSION
        assert row.settings_version == records.EFFORT_SETTINGS.version()
    assert {row.family for row in rows} == {"run", "ride", "strength"}
    assert BestEffort.objects.of(athlete).get(family="ride").data["efforts"][0]["code"] == "distance:10k"


@pytest.mark.django_db
def test_a_threshold_recompute_leaves_the_best_efforts_and_saves_no_records_job(athlete: Athlete) -> None:
    thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0})
    store_and_process(athlete, ride(T0, minutes=30), ride(T0 + days(2), minutes=30))
    stage_a = {row.pk: (row.computed_at, row.data) for row in BestEffort.objects.of(athlete)}
    entries = snapshot(athlete)
    points = dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "picked_points"))
    thresholds.type_in(athlete, T0 + days(1), {"ride.ftp": 300.0})
    assert run_jobs() == 2  # the load recompute, then the fitness rows: no records job
    assert {row.pk: (row.computed_at, row.data) for row in BestEffort.objects.of(athlete)} == stage_a
    assert snapshot(athlete) == entries
    assert dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "picked_points")) != points


@pytest.mark.django_db
def test_activities_without_best_efforts_or_of_another_version_are_read_again_by_the_update(
        athlete: Athlete, results: list[records.RecordsRecompute]) -> None:
    """As after the update that brings this step: the workouts stored before it have no best efforts and no
    entries. The update's version recompute reads them again, and the records follow."""
    store_and_process(athlete, fast_run(T0, 3.4), fast_run(T0 + days(1), 3.6), fast_run(T0 + days(2), 3.5))
    first, second, third = Activity.objects.of(athlete).order_by("start_time")
    BestEffort.objects.of(athlete).filter(activity=first).delete()
    BestEffort.objects.of(athlete).filter(activity=second).update(engine_version=OLD)
    BestEffort.objects.of(athlete).filter(activity=third).update(settings_version="0.0.0+0123456789abcdef")
    Achievement.objects.of(athlete).delete()
    RecordsRecomputeMark.objects.of(athlete).delete()
    run_jobs()  # the job the deletion saved finds no mark
    raws = dict(RawFile.objects.of(athlete).values_list("source__activity_id", "id"))
    assert recompute.stale_raw_files(athlete.pk, everything=False) == sorted(raws.values())

    out = io.StringIO()
    call_command("recompute", "--defer", stdout=out)  # what every update runs
    assert out.getvalue() == f"athlete {athlete.pk}: job saved\n"
    run_jobs()
    assert recompute.stale_raw_files(athlete.pk, everything=False) == []
    assert {(r.engine_version, r.settings_version) for r in BestEffort.objects.of(athlete)} == {
        (ENGINE_VERSION, records.EFFORT_SETTINGS.version())}
    assert_like_fresh(athlete)
    assert len(done(results)) == 2  # the deletion's job found no mark; then one pass for the three files
    assert recompute.recompute_stale(athlete.pk).line() == "activities=0 retried=0 failed=0 errors=none"
    assert queued() == []


@pytest.mark.django_db
def test_best_efforts_the_engine_refuses_leave_the_workout_and_are_tried_again(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    real = records.efforts_of

    def refuse(*args: object, **kwargs: object) -> ActivityEfforts:
        raise EngineError(ErrorCode.INTERNAL, Stage.RECORDS)

    store_and_process(athlete, fast_run(T0, 3.4))
    monkeypatch.setattr(records, "efforts_of", refuse)
    store_and_process(athlete, fast_run(T0 + days(1), 3.6))
    refused = by_start(athlete)[T0 + days(1)]
    assert ActivityLoad.objects.of(athlete).filter(activity=refused).exists()
    assert ActivityCurves.objects.of(athlete).filter(activity=refused).exists()
    assert not BestEffort.objects.of(athlete).filter(activity=refused).exists()
    assert set(RawFile.objects.of(athlete).values_list("status", flat=True)) == {"processed"}
    assert f"activity {refused.pk}: best efforts not worked out: internal_error" in caplog.text
    raw = RawFile.objects.of(athlete).get(source__activity=refused)
    assert recompute.stale_raw_files(athlete.pk, everything=False) == [raw.pk]
    assert_like_fresh(athlete)  # the records of the other workout

    # An activity that had its row loses it when the engine refuses it later (an edit), and it is marked.
    kept = by_start(athlete)[T0]
    processing.save_edit(kept, name="", sport_override="ride", rpe=None)
    assert not BestEffort.objects.of(athlete).exists()
    assert (RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk}) in queued()
    run_jobs()
    assert not Achievement.objects.of(athlete).filter(retired_at__isnull=True).exists()

    monkeypatch.setattr(records, "efforts_of", real)
    recompute.recompute_stale(athlete.pk)
    run_jobs()
    assert BestEffort.objects.of(athlete).count() == 2
    assert_like_fresh(athlete)


# ------------------------------------------------------------------ stage B: an import, older history


@pytest.mark.django_db
def test_an_import_saves_one_records_job_and_its_entries_are_a_fresh_records_of(
        athlete: Athlete, results: list[records.RecordsRecompute]) -> None:
    files_ = [fast_run(T0, 3.4), ride(T0 + days(1), minutes=30), fast_run(T0 + days(2), 3.6),
              strength(T0 + days(3)), fast_run(T0 + days(4), 3.5)]
    store_all(athlete, *files_)
    assert [name for name, _ in queued()] == [PROCESS_TASK] * 5
    assert run_jobs() == 7  # five files, then the fitness job and the records job, once each
    assert len(done(results)) == 1
    assert_like_fresh(athlete)
    rows = Achievement.objects.of(athlete)
    assert set(rows.values_list("family", flat=True)) == {"run", "ride", "strength"}
    assert set(rows.values_list("period", flat=True)) == {"all", "year:2026"}
    # Workouts of March, found in December (the test's real now): old history, nothing is new.
    assert not rows.filter(announced=True).exists()
    assert done(results)[0].found == rows.count()
    assert done(results)[0].announced == 0
    assert len(set(rows.values_list("found_at", flat=True))) == 1


@pytest.mark.django_db
def test_older_history_moves_the_ranks_of_later_entries_under_their_keys_and_retires_the_ones_pushed_out(
        athlete: Athlete) -> None:
    store_and_process(athlete, fast_run(T0, 3.0), fast_run(T0 + days(1), 3.2), fast_run(T0 + days(2), 3.4))
    later = by_start(athlete)
    first_key = Achievement.objects.of(athlete).get(activity=later[T0], effort=ONE_K, period="all")
    assert (first_key.rank_at_time, first_key.rank_now) == (1, 3)
    before = first_found(athlete)

    # One older run, faster than the first later one: its rank at the time falls to 2, under the same key.
    store_and_process(athlete, fast_run(T0 - days(28), 3.1))
    assert_like_fresh(athlete)
    moved = Achievement.objects.of(athlete).get(key=first_key.key)
    assert (moved.rank_at_time, moved.rank_now, moved.retired_at) == (2, 4, None)
    assert all(first_found(athlete)[key] == found for key, found in before.items())

    # Two more, faster than all of them: the first later run's 1 km is now fifth at its time: no entry.
    store_and_process(athlete, fast_run(T0 - days(30), 4.0), fast_run(T0 - days(29), 4.1))
    assert_like_fresh(athlete)
    assert Achievement.objects.of(athlete).get(key=first_key.key).retired_at is not None
    assert all(first_found(athlete)[key] == found for key, found in before.items())  # retired, not deleted
    assert not Achievement.objects.of(athlete).filter(announced=True).exists()


# ------------------------------------------------------------------ stage B: deletions


@pytest.mark.django_db
def test_a_deleted_activity_retires_its_entries_and_its_reimport_finds_the_same_keys(
        athlete: Athlete, results: list[records.RecordsRecompute]) -> None:
    store_and_process(athlete, fast_run(T0, 3.2), fast_run(T0 + days(1), 3.6), fast_run(T0 + days(2), 3.4))
    gone = by_start(athlete)[T0 + days(1)]
    raw = RawFile.objects.of(athlete).get(source__activity=gone)
    its = keys_of(athlete, gone)
    before = first_found(athlete)
    with transaction.atomic():
        Activity.objects.of(athlete).get(pk=gone.pk).delete()
    assert queued() == [(RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]  # ids only
    assert RecordsRecomputeMark.objects.of(athlete).exists()
    run_jobs()
    assert_like_fresh(athlete)
    rows = Achievement.objects.of(athlete).filter(key__in=its)
    assert rows.count() == len(its)
    assert all(r.activity_id is None and r.retired_at for r in rows)
    third = Achievement.objects.of(athlete).get(activity=by_start(athlete)[T0 + days(2)], effort=ONE_K,
                                                period="all")
    assert third.rank_now == 1  # it moved up

    # Its kept file read again (a re-import): the same keys come back, with their first-found time.
    processing.process_raw_file(athlete.pk, raw.pk, force=True)
    run_jobs()
    assert_like_fresh(athlete)
    back = by_start(athlete)[T0 + days(1)]
    assert back.pk != gone.pk
    assert keys_of(athlete, back) == its
    assert first_found(athlete) == before


@pytest.mark.django_db
def test_a_row_of_best_efforts_removed_on_its_own_marks_the_records(
        athlete: Athlete, results: list[records.RecordsRecompute]) -> None:
    store_and_process(athlete, fast_run(T0, 3.2), fast_run(T0 + days(1), 3.6))
    lost = by_start(athlete)[T0 + days(1)]
    with transaction.atomic():
        BestEffort.objects.of(athlete).filter(activity=lost).delete()
    assert queued() == [(RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]
    run_jobs()
    assert_like_fresh(athlete)
    assert not Achievement.objects.of(athlete).filter(activity=lost, retired_at__isnull=True).exists()
    assert len(done(results)) == 2


# ------------------------------------------------------------------ stage B: edits and the home zone


@pytest.mark.django_db
def test_a_sport_override_moves_the_entries_to_the_new_family_and_back_under_the_old_keys(
        athlete: Athlete, results: list[records.RecordsRecompute]) -> None:
    store_and_process(athlete, fast_run(T0, 3.2), fast_run(T0 + days(1), 3.4))
    moved = by_start(athlete)[T0 + days(1)]
    run_keys = keys_of(athlete, moved)
    before = first_found(athlete)

    processing.save_edit(moved, name="", sport_override="ride", rpe=None)
    run_jobs()
    assert_like_fresh(athlete)
    assert BestEffort.objects.of(athlete).get(activity=moved).family == "ride"
    current = Achievement.objects.of(athlete).filter(activity=moved, retired_at__isnull=True)
    assert set(current.values_list("family", flat=True)) == {"ride"}
    assert not run_keys & set(current.values_list("key", flat=True))
    assert all(r.retired_at for r in Achievement.objects.of(athlete).filter(key__in=run_keys))
    ride_keys = set(current.values_list("key", flat=True))

    processing.save_edit(moved, name="", sport_override="", rpe=None)
    run_jobs()
    assert_like_fresh(athlete)
    current = Achievement.objects.of(athlete).filter(activity=moved, retired_at__isnull=True)
    assert set(current.values_list("key", flat=True)) == run_keys
    assert all(first_found(athlete)[key] == found for key, found in before.items())
    assert all(r.retired_at for r in Achievement.objects.of(athlete).filter(key__in=ride_keys))
    assert len(done(results)) == 3


@pytest.mark.django_db
def test_a_home_zone_change_that_moves_a_workout_across_new_year_moves_its_year_entries(
        athlete: Athlete, results: list[records.RecordsRecompute]) -> None:
    """23:30 UTC on 31 December 2025 is 00:30 on 1 January in Budapest and 18:30 on 31 December in New York.
    The GPX file has no offset: its year follows the home zone. Its all-time keys stay, their day moved."""
    late = datetime(2025, 12, 31, 23, 30, tzinfo=UTC)
    store_and_process(athlete, fast_run(late, 3.4, fmt="gpx"), fast_run(T0, 3.2, utc_offset_s=H))
    moving = by_start(athlete)[late]
    rows = Achievement.objects.of(athlete).filter(activity=moving)
    assert set(rows.values_list("period", flat=True)) == {"all", "year:2026"}
    all_time = {r.key: r.found_at for r in rows.filter(period="all")}
    in_2026 = set(rows.filter(period="year:2026").values_list("key", flat=True))

    set_home_zone(athlete, "America/New_York")
    assert (RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk}) in queued()
    run_jobs()
    assert_like_fresh(athlete)
    current = Achievement.objects.of(athlete).filter(activity=moving, retired_at__isnull=True)
    assert set(current.values_list("period", flat=True)) == {"all", "year:2025"}
    assert {r.key: r.found_at for r in current.filter(period="all")} == all_time
    assert {r.day for r in current} == {date(2025, 12, 31)}
    assert all(r.retired_at for r in Achievement.objects.of(athlete).filter(key__in=in_2026))

    # A zone in which no day moves (Toronto keeps New York's offset all year) marks nothing.
    set_home_zone(athlete, "America/Toronto")
    assert queued() == []
    assert len(done(results)) == 2


# ------------------------------------------------------------------ stage B: settings and versions


@pytest.mark.django_db
def test_other_record_settings_are_found_by_the_version_recompute(
        athlete: Athlete, results: list[records.RecordsRecompute], monkeypatch: pytest.MonkeyPatch) -> None:
    store_and_process(athlete, *(fast_run(T0 + days(n), 3.6 - 0.1 * n) for n in range(5)))  # each slower
    before = first_found(athlete)
    call_command("recompute", stdout=io.StringIO())  # nothing is stale: nothing is marked
    assert queued() == []

    other = RecordSettings(max_rank=5)
    monkeypatch.setattr(records, "RECORD_SETTINGS", other)
    call_command("recompute", stdout=io.StringIO())  # every update runs it
    assert queued() == [(RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]
    run_jobs()
    assert_like_fresh(athlete, other)
    versions = set(Achievement.objects.of(athlete).values_list("settings_version", flat=True))
    assert versions == {other.version()}
    assert Achievement.objects.of(athlete).filter(effort=ONE_K, period="all").count() == 5  # ranks 4 and 5
    assert all(first_found(athlete)[key] == found for key, found in before.items())
    assert not Achievement.objects.of(athlete).filter(announced=True).exists()


@pytest.mark.django_db
def test_entries_of_another_engine_version_are_worked_out_again_in_place(
        athlete: Athlete, results: list[records.RecordsRecompute]) -> None:
    store_and_process(athlete, fast_run(T0, 3.2), fast_run(T0 + days(1), 3.4), ride(T0 + days(2), minutes=30))
    before = first_found(athlete)
    Achievement.objects.of(athlete).update(engine_version=OLD)
    call_command("recompute", stdout=io.StringIO())
    assert queued() == [(RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]
    run_jobs()
    assert_like_fresh(athlete)
    assert set(Achievement.objects.of(athlete).values_list("engine_version", flat=True)) == {ENGINE_VERSION}
    assert first_found(athlete) == before
    assert done(results)[-1].changed == len(before)
    assert done(results)[-1].found == 0


@pytest.mark.django_db
def test_a_pass_with_nothing_changed_writes_nothing(athlete: Athlete,
                                                    results: list[records.RecordsRecompute]) -> None:
    store_and_process(athlete, fast_run(T0, 3.2), fast_run(T0 + days(1), 3.4), ride(T0 + days(2), minutes=30))
    # Three faster runs before them: some keys are retired, and stay as they are.
    store_and_process(athlete, *(fast_run(T0 - days(n), 4.0 + 0.1 * n) for n in (5, 6, 7)))
    assert Achievement.objects.of(athlete).filter(retired_at__isnull=False).exists()
    before = snapshot(athlete)
    with transaction.atomic():
        records.mark_stale(athlete.pk)
    run_jobs()
    entries = len(stored_records(athlete))
    assert done(results)[-1] == records.RecordsRecompute(done=True, entries=entries)
    assert snapshot(athlete) == before  # every column, first-found and updated times too
    # Every file read again by the same engine (``recompute --all``): the same.
    call_command("recompute", "--all", stdout=io.StringIO())
    run_jobs()
    assert done(results)[-1] == records.RecordsRecompute(done=True, entries=entries)
    assert snapshot(athlete) == before


@pytest.mark.django_db
def test_a_version_recompute_halfway_never_makes_an_entry_come_back_as_new(
        athlete: Athlete, results: list[records.RecordsRecompute], clock: Callable[[datetime], None]) -> None:
    """The best efforts are first made "by an older engine" (other values, another version), then the files
    are read again one at a time, oldest first, as the version recompute does, with a records pass in the
    middle. The third run's 1 km is second at its time under the old numbers, fourth halfway (the first two
    were read again and are faster now), and first at the end: its key is retired halfway and comes back with
    its first-found time. Every pass is run within days of the workouts, so a key found again would be "new".
    """
    speeds = (4.2, 4.1, 3.6, 4.4)  # the runs' real speeds: the fourth is the fastest
    old_factor = (1.6, 1.6, 0.9, 1.15)  # the old engine's 1 km: 381, 390, 250, 261 s
    store_and_process(athlete, *(fast_run(T0 + days(n), speed) for n, speed in enumerate(speeds)))
    runs = [by_start(athlete)[T0 + days(n)] for n in range(4)]
    raws = [RawFile.objects.of(athlete).get(source__activity=a).pk for a in runs]
    for activity, factor in zip(runs, old_factor, strict=True):
        row = BestEffort.objects.of(athlete).get(activity=activity)
        data = dict(row.data, engine_version=OLD)
        data["efforts"] = [dict(e, value=e["value"] * factor) if e["code"].startswith("distance:") else e
                           for e in data["efforts"]]
        BestEffort.objects.of(athlete).filter(pk=row.pk).update(data=data, engine_version=OLD)
    Achievement.objects.of(athlete).delete()

    passes = [T0 + days(4), T0 + days(5), T0 + days(6)]
    clock(passes[0])
    with transaction.atomic():
        records.mark_stale(athlete.pk)
    run_jobs()  # the old engine's records
    key = Achievement.objects.of(athlete).get(activity=runs[3], effort=ONE_K, period="all")
    assert (key.rank_at_time, key.announced, key.found_at) == (2, True, passes[0])
    seen = first_found(athlete)

    clock(passes[1])
    for raw in raws[:2]:  # halfway: the first two files read again
        processing.process_raw_file(athlete.pk, raw, force=True)
    run_jobs()
    assert Achievement.objects.of(athlete).get(key=key.key).retired_at is not None
    assert all(first_found(athlete)[k] == found for k, found in seen.items())
    seen = first_found(athlete)

    clock(passes[2])
    call_command("recompute", stdout=io.StringIO())  # the rest
    run_jobs()
    assert_like_fresh(athlete)
    back = Achievement.objects.of(athlete).get(key=key.key)
    assert (back.retired_at, back.rank_at_time, back.found_at, back.announced) == (None, 1, passes[0], True)
    assert all(first_found(athlete)[k] == found for k, found in seen.items())
    assert records_read.new_entries(athlete, passes[2], now=passes[2]).records == ()
    assert len(done(results)) == 4  # the import's pass, then the three


# ------------------------------------------------------------------ "new"


@pytest.mark.django_db
def test_only_a_key_found_within_a_week_of_its_workout_is_new_and_only_once(
        athlete: Athlete, clock: Callable[[datetime], None]) -> None:
    now = T0 + days(60)
    clock(now)
    # Seven weeks of history imported at once: nothing is new.
    store_and_process(athlete, *(fast_run(T0 + days(n), 3.0 + 0.01 * n) for n in range(0, 49, 7)))
    assert Achievement.objects.of(athlete).count() > 7
    assert not Achievement.objects.of(athlete).filter(announced=True).exists()

    # Yesterday's run, the fastest: its entries are new. One eight days old is not.
    store_and_process(athlete, fast_run(now - days(1), 3.6), fast_run(now - days(8), 3.5))
    fresh, late = by_start(athlete)[now - days(1)], by_start(athlete)[now - days(8)]
    assert keys_of(athlete, fresh)
    assert keys_of(athlete, late)
    assert all(r.announced for r in Achievement.objects.of(athlete).filter(activity=fresh))
    assert not Achievement.objects.of(athlete).filter(activity=late, announced=True).exists()
    listed = records_read.new_entries(athlete, now=now).records
    assert {r.entry.key for r in listed} == keys_of(athlete, fresh)

    # Retired and back: the same key, found once, listed once.
    before = first_found(athlete)
    later = now + days(1)
    clock(later)
    processing.save_edit(fresh, name="", sport_override="ride", rpe=None)
    run_jobs()
    processing.save_edit(fresh, name="", sport_override="", rpe=None)
    run_jobs()
    after = first_found(athlete)
    assert all(after[key] == found for key, found in before.items())
    assert records_read.new_entries(athlete, later, now=later).records == ()  # back: not new a second time
    listed = records_read.new_entries(athlete, now=later).records  # found yesterday: still new this week
    assert {r.entry.key for r in listed} == keys_of(athlete, fresh)
    assert records.is_fresh(now, now - records.FRESH_WITHIN)
    assert not records.is_fresh(now, now - records.FRESH_WITHIN - timedelta(seconds=1))


# ------------------------------------------------------------------ the mark and the job


@pytest.mark.django_db
def test_one_job_waits_and_a_mark_left_by_a_failed_job_gets_a_job_again(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    with transaction.atomic():
        records.mark_stale(athlete.pk)
        records.mark_stale(athlete.pk)
        assert not records.queue_job(athlete.pk)  # one is waiting: none is saved
    assert RecordsRecomputeMark.objects.of(athlete).count() == 1
    assert queued() == [(RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]  # one job, ids only

    store_all(athlete, fast_run(T0, 3.4))

    def boom(*args: object, **kwargs: object) -> object:
        raise RuntimeError("no space left")

    monkeypatch.setattr(records, "keep", boom)
    with pytest.raises(jobs.JobFailed):
        run_jobs()
    assert RecordsRecomputeMark.objects.of(athlete).exists()  # kept
    assert [name for name, _ in queued()] == [RECOMPUTE_FITNESS_TASK]  # the failed job is no longer waiting
    monkeypatch.undo()
    run_jobs()
    assert recompute.recompute_stale(athlete.pk).line() == "activities=0 retried=0 failed=0 errors=none"
    assert queued() == [(RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]
    run_jobs()
    assert_like_fresh(athlete)


@pytest.mark.django_db
def test_the_records_are_one_athletes(athlete: Athlete, other_athlete: Athlete) -> None:
    store_and_process(athlete, fast_run(T0, 3.2), fast_run(T0 + days(1), 3.4))
    store_and_process(other_athlete, fast_run(T0, 3.2), fast_run(T0 + days(1), 3.0))
    theirs = snapshot(other_athlete)
    assert set(theirs) & set(snapshot(athlete))  # the same workouts give the same keys, each athlete's own
    store_and_process(athlete, fast_run(T0 - days(3), 4.0))
    assert snapshot(other_athlete) == theirs
    assert_like_fresh(athlete)
    assert_like_fresh(other_athlete)
    assert {i.ref for i in stage_a_items(other_athlete)} == set(
        Activity.objects.of(other_athlete).values_list("id", flat=True))
