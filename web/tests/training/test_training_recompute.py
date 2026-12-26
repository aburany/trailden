"""Recompute after an engine version bump (command and job), and the athlete's own values (ActivityEdit)."""

from __future__ import annotations

import io
from typing import Any

import pytest
from django.core.management import call_command
from training_helpers import T0, days, queued, ride, run, run_jobs, store_and_process, strength

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_web.core.models import Athlete
from trailden_web.training import files, processing, thresholds
from trailden_web.training import recompute as recompute_module
from trailden_web.training.jobs import RECOMPUTE_FITNESS_TASK, RECOMPUTE_RECORDS_TASK, RECOMPUTE_TASK
from trailden_web.training.models import (
    Activity,
    ActivityCurves,
    ActivityEdit,
    ActivityLoad,
    LoadRecomputeMark,
    RawFile,
)

OLD = "0.0.0-old"


def recompute(*args: str) -> str:
    out = io.StringIO()
    call_command("recompute", *args, stdout=out)
    return out.getvalue()


def snapshot(athlete: Athlete) -> dict[int, tuple[object, ...]]:
    return {row.activity_id: (row.computed_at, row.data, row.engine_version)
            for row in ActivityLoad.objects.of(athlete)}


@pytest.mark.django_db
def test_rows_of_another_engine_version_are_worked_out_again_and_a_second_run_does_nothing(
        athlete: Athlete) -> None:
    thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0, "run.critical_speed": 3.5})
    broken = bytearray(ride(T0 + days(9)))
    broken[-1] ^= 0xFF
    store_and_process(athlete, ride(T0), run(T0 + days(1)), ride(T0 + days(2)), bytes(broken))
    first, second, third = Activity.objects.of(athlete).order_by("start_time")
    # As if these had been made by an older engine.
    Activity.objects.of(athlete).filter(pk=first.pk).update(engine_version=OLD)
    ActivityLoad.objects.of(athlete).filter(activity=second).update(engine_version=OLD)
    RawFile.objects.of(athlete).filter(status="failed").update(engine_version=OLD)
    before = snapshot(athlete)

    out = recompute()
    assert out == f"athlete {athlete.pk}: activities=2 retried=0 failed=1 errors=fit_integrity_failed=1\n"
    after = snapshot(athlete)
    assert {a for a in after if after[a][0] != before[a][0]} == {first.pk, second.pk}
    assert after[third.pk] == before[third.pk]
    for activity in Activity.objects.of(athlete):
        assert activity.engine_version != OLD
        assert after[activity.pk][1] == before[activity.pk][1]  # the same engine: the same numbers
    assert RawFile.objects.of(athlete).get(status="failed").engine_version != OLD
    # Idempotent: nothing is left to do.
    assert recompute() == f"athlete {athlete.pk}: activities=0 retried=0 failed=0 errors=none\n"
    assert snapshot(athlete) == after


@pytest.mark.django_db
def test_all_recomputes_every_activity_to_the_same_rows_and_the_job_does_the_same(athlete: Athlete) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(1), fmt="gpx"))
    before = snapshot(athlete)
    assert recompute("--all", "--athlete-id", str(athlete.pk)).startswith(
        f"athlete {athlete.pk}: activities=2 retried=0 failed=0")
    after = snapshot(athlete)
    assert all(after[a][0] != before[a][0] and after[a][1:] == before[a][1:] for a in before)

    assert recompute("--all", "--defer") == f"athlete {athlete.pk}: job saved\n"
    # (The recompute above left one fitness job and one records job, for the worker.)
    assert queued() == [(RECOMPUTE_FITNESS_TASK, {"athlete_id": athlete.pk}),
                        (RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk}),
                        (RECOMPUTE_TASK, {"athlete_id": athlete.pk, "everything": True})]
    run_jobs()
    again = snapshot(athlete)
    assert all(again[a][0] != after[a][0] and again[a][1:] == after[a][1:] for a in after)


@pytest.mark.django_db
def test_a_file_changed_on_disk_is_refused_and_its_activity_stays_as_it_was(athlete: Athlete) -> None:
    store_and_process(athlete, ride(T0))
    raw = RawFile.objects.of(athlete).get()
    assert raw.stored_path is not None
    files.write_atomic(raw.stored_path, run(T0))  # not the bytes its sha256 names
    before = snapshot(athlete)
    assert recompute("--all").endswith("failed=1 errors=raw_file_changed=1\n")
    assert snapshot(athlete) == before
    raw.refresh_from_db()
    assert raw.status == "processed"


@pytest.mark.django_db
def test_the_load_reads_the_rpe_from_the_athletes_edit(athlete: Athlete) -> None:
    store_and_process(athlete, strength(T0, minutes=30))
    activity = Activity.objects.of(athlete).get()
    load = ActivityLoad.objects.of(athlete).get()
    assert (activity.family, load.picked_method) == ("strength", "fallback")
    assert "no_rpe" in load.data["methods"][0]["reasons"]

    processing.save_edit(activity, name="Legs", sport_override="", rpe=8.0)
    load = ActivityLoad.objects.of(athlete).get()
    seconds = load.data["seconds_active"]
    assert load.picked_method == "rpe"
    assert load.picked_points == pytest.approx(seconds / 60 * 8 * 100 / (60 * 7))
    # A recompute never overwrites the edit, and the load keeps reading it.
    recompute("--all")
    assert ActivityEdit.objects.of(athlete).get().rpe == 8.0
    assert ActivityLoad.objects.of(athlete).get().picked_method == "rpe"


@pytest.mark.django_db
def test_the_load_and_the_curves_read_the_sport_override_from_the_athletes_edit(athlete: Athlete) -> None:
    thresholds.type_in(athlete, T0 - days(30), {"run.critical_speed": 3.5, "run.max_hr": 190.0,
                                               "run.threshold_hr": 170.0})
    store_and_process(athlete, run(T0))
    activity = Activity.objects.of(athlete).get()
    assert ActivityLoad.objects.of(athlete).get().picked_method == "grade_adjusted_pace"
    assert "grade_adjusted_speed" in ActivityCurves.objects.of(athlete).get().data["curves"]

    processing.save_edit(activity, name="", sport_override="walk_hike", rpe=None)
    load = ActivityLoad.objects.of(athlete).get()
    curves = ActivityCurves.objects.of(athlete).get()
    assert (load.family, load.picked_method, curves.family) == ("walk_hike", "heart_rate", "walk_hike")
    assert "grade_adjusted_speed" not in curves.data["curves"]  # a pace marker only for runs
    activity.refresh_from_db()
    assert activity.family == "run"  # the file's own value stays: the edit is kept apart
    recompute("--all")
    assert ActivityLoad.objects.of(athlete).get().family == "walk_hike"


@pytest.mark.django_db
def test_a_threshold_change_keeps_his_sport(athlete: Athlete) -> None:
    """Final check, reviewer 4's M18: the load after a new threshold is his sport's, not the file's."""
    thresholds.type_in(athlete, T0 - days(30), {"run.critical_speed": 3.5})
    store_and_process(athlete, run(T0))
    processing.save_edit(Activity.objects.of(athlete).get(), name="", sport_override="walk_hike", rpe=None)
    run_jobs()
    thresholds.type_in(athlete, T0 - days(1), {"run.critical_speed": 3.7})
    run_jobs()
    load = ActivityLoad.objects.of(athlete).get()
    assert (load.family, load.thresholds_valid_from) == ("walk_hike", T0 - days(1))


@pytest.mark.django_db
@pytest.mark.parametrize("failure", [EngineError(ErrorCode.INTERNAL, Stage.POINTS),
                                     processing.ProcessingRefused("no_source")], ids=["engine", "refused"])
def test_a_workout_whose_load_cant_be_worked_out_doesnt_stop_the_others(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch, failure: Exception) -> None:
    """Final check, reviewer 4's S1: the whole recompute stopped there, and so did every update's."""
    thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0})
    store_and_process(athlete, ride(T0), ride(T0 + days(1)), ride(T0 + days(2)))
    bad = list(Activity.objects.of(athlete).order_by("start_time"))[1]
    real = processing.rederive

    def refuses_one(activity: Activity, *args: Any, **more: Any) -> None:
        if activity.pk == bad.pk:
            raise failure
        real(activity, *args, **more)

    monkeypatch.setattr(processing, "rederive", refuses_one)
    thresholds.type_in(athlete, T0 - days(1), {"ride.ftp": 300.0})
    found = recompute_module.recompute_marked_load(athlete.pk)
    assert (found.done, found.unreadable) == (2, 1)
    assert not LoadRecomputeMark.objects.of(athlete).exists()
    left = dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "thresholds_valid_from"))
    assert bad.pk not in left  # made with thresholds that no longer hold: gone, not shown as if it held
    assert set(left.values()) == {T0 - days(1)}
    # The version recompute, asked for with it, reads its file again: that one works here.
    assert (RECOMPUTE_TASK, {"athlete_id": athlete.pk, "everything": False}) in queued()
    run_jobs()
    assert ActivityLoad.objects.of(athlete).get(activity=bad).thresholds_valid_from == T0 - days(1)


@pytest.mark.django_db
def test_streams_that_cant_be_read_hand_the_activity_to_the_version_recompute(athlete: Athlete) -> None:
    thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0})
    store_and_process(athlete, ride(T0), ride(T0 + days(1)))
    lost, kept = Activity.objects.of(athlete).order_by("start_time")
    files.absolute(lost.streams_path).unlink()  # e.g. after a restore of the database alone
    thresholds.type_in(athlete, T0 - days(1), {"ride.ftp": 300.0})
    # The load recompute, then the version recompute it saved, then one fitness recompute for both, and the
    # records (the version recompute wrote the lost one's best efforts again).
    assert run_jobs() == 4
    for activity in (lost, kept):
        load = ActivityLoad.objects.of(athlete).get(activity=activity)
        assert load.thresholds_valid_from == T0 - days(1)
    assert files.absolute(lost.streams_path).exists()  # rebuilt from the kept raw file
