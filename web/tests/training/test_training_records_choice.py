"""His word on a workout's records (swim records fix, part 2): ``ActivityEdit.records_choice``, the switch
that sets it (``processing.set_records_choice``), what the records leave out (``records.stored_items``), the
edit form (it keeps the value), and migration 0014. The merge's side is in ``test_training_merge.py``.

Every value is made up.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, connection, transaction
from training_helpers import T0, days, pool_swim, queued, run_jobs, stage_a_items, store_all, stored_records

from trailden_engine.records import RecordEntry, records_of
from trailden_engine.testing.synth import Leg, Scenario, to_fit
from trailden_web.core.models import Athlete
from trailden_web.training import locks, processing, records, records_read
from trailden_web.training.codes import RECORDS_AS_THEY_ARE, RECORDS_FINE, RECORDS_LEFT_OUT
from trailden_web.training.days import home_zone_of
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityCurves,
    ActivityEdit,
    ActivityLoad,
    ActivitySource,
    BestEffort,
    RecordsRecomputeMark,
)

APP = "training"
BEFORE_0014 = (APP, "0013_pool_race_clock")


def refused(make: Callable[[], object]) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        make()


def workout(athlete: Athlete, start: datetime = T0, *, family: str = "swim",
            has_file: bool = True) -> Activity:
    """A bare workout row (no file read): enough for the edit's own rules."""
    values: dict[str, object] = {"athlete": athlete, "start_time": start, "family": family, "indoor": True,
                                 "distance_source": "device", "has_gps": False, "engine_version": "made-up"}
    if has_file:
        return Activity.objects.create(**values, elapsed_s=1800.0, timer_s=1700.0, sample_count=1800,
                                       streams_path="workouts/1/ab/x.streams.npz")
    return Activity.objects.create(**values, has_file=False, elapsed_s=1800.0, sample_count=0,
                                   streams_path="")


def columns(table: str) -> set[str]:
    with connection.cursor() as cursor:
        return {column.name for column in connection.introspection.get_table_description(cursor, table)}


# ------------------------------------------------------------------ the column and migration 0014


@pytest.mark.django_db
def test_the_records_choice_is_one_of_three_words_and_none_by_default(athlete: Athlete) -> None:
    activity = workout(athlete)
    edit = ActivityEdit.objects.create(athlete=athlete, activity=activity, name="Morning swim")
    edit.refresh_from_db()
    assert edit.records_choice == RECORDS_AS_THEY_ARE == ""
    for word in (RECORDS_FINE, RECORDS_LEFT_OUT, RECORDS_AS_THEY_ARE):
        ActivityEdit.objects.filter(pk=edit.pk).update(records_choice=word)
    refused(lambda: ActivityEdit.objects.filter(pk=edit.pk).update(records_choice="maybe"))
    refused(lambda: ActivityEdit.objects.filter(pk=edit.pk).update(records_choice="Left_out"))


@pytest.mark.django_db
def test_a_row_written_without_the_column_reads_as_nothing_said(athlete: Athlete) -> None:
    """The database's own default: a release before this one, on a database that has the column (gone back by
    hand without migrating down), still writes its edit rows."""
    activity = workout(athlete)
    with connection.cursor() as cursor:
        cursor.execute("INSERT INTO training_activityedit (athlete_id, activity_id, name, sport_override, "
                       "rpe, updated_at) VALUES (%s, %s, '', '', NULL, now())", [athlete.pk, activity.pk])
    assert ActivityEdit.objects.of(athlete).get(activity=activity).records_choice == RECORDS_AS_THEY_ARE


def _latest() -> list[tuple[str, str]]:
    from django.db.migrations.executor import MigrationExecutor

    return MigrationExecutor(connection).loader.graph.leaf_nodes(APP)


@pytest.mark.django_db(transaction=True)
def test_migration_0014_down_drops_the_choices_and_up_brings_an_empty_column_back() -> None:
    """Going back (``ops/README.md``, "Back from v0.3.9"): migrating 0014 down drops the column and his
    choices with it; the edit rows stay with their name, sport and rating. Up again, every row reads "nothing
    said"."""
    from django.db.migrations.executor import MigrationExecutor

    athlete = Athlete.objects.create(email="back@example.invalid")
    left, fine = workout(athlete), workout(athlete, datetime(2026, 3, 3, 7, tzinfo=UTC))
    ActivityEdit.objects.create(athlete=athlete, activity=left, name="Old pool swim",
                                records_choice=RECORDS_LEFT_OUT)
    ActivityEdit.objects.create(athlete=athlete, activity=fine, rpe=6.0, records_choice=RECORDS_FINE)
    latest = _latest()
    try:
        MigrationExecutor(connection).migrate([BEFORE_0014])
        assert "records_choice" not in columns("training_activityedit")
        old = MigrationExecutor(connection).loader.project_state([BEFORE_0014]).apps
        rows = old.get_model(APP, "ActivityEdit").objects.order_by("activity_id")
        assert [(row.activity_id, row.name, row.rpe) for row in rows] == [
            (left.pk, "Old pool swim", None), (fine.pk, "", 6.0)]
        MigrationExecutor(connection).migrate(latest)
        assert "records_choice" in columns("training_activityedit")
        assert sorted(ActivityEdit.objects.of(athlete).values_list("records_choice", flat=True)) == ["", ""]
    finally:
        MigrationExecutor(connection).migrate(latest)


# ------------------------------------------------------------------ the edit form keeps his word


def swim_of(athlete: Athlete, start: datetime = T0) -> Activity:
    """A made-up pool swim (no lengths: the watch's distance), stored and read through the real path."""
    _, (outcome,) = store_all(athlete, pool_swim(start))
    run_jobs()
    return ActivitySource.objects.of(athlete).select_related("activity").get(
        raw_file_id=outcome.raw_file_id).activity


def word_of(athlete: Athlete, activity: Activity) -> str | None:
    """His word on the workout's records as stored (None: no edit row)."""
    return (ActivityEdit.objects.of(athlete).filter(activity=activity)
            .values_list("records_choice", flat=True).first())


@pytest.mark.django_db
def test_the_edit_form_leaves_his_word_on_the_records_as_it_is(athlete: Athlete) -> None:
    """A rename, then a sport change, keep "Leave out"; the form's three as stored (an edit row made by the
    switch alone has none of them) change nothing."""
    activity = swim_of(athlete)
    ActivityEdit.objects.create(athlete=athlete, activity=activity, records_choice=RECORDS_LEFT_OUT)
    stamp = ActivityEdit.objects.of(athlete).get().updated_at
    assert processing.save_edit(activity, name="", sport_override="", rpe=None) == processing.EDIT_UNCHANGED
    assert ActivityEdit.objects.of(athlete).get().updated_at == stamp
    renamed = processing.save_edit(activity, name="Old pool swim", sport_override="", rpe=None)
    assert renamed == processing.EDIT_NAME
    assert word_of(athlete, activity) == RECORDS_LEFT_OUT
    assert processing.save_edit(activity, name="Old pool swim", sport_override="other",
                                rpe=5.0) == processing.EDIT_WORKED_OUT
    edit = ActivityEdit.objects.of(athlete).get()
    assert (edit.name, edit.sport_override, edit.rpe, edit.records_choice) == (
        "Old pool swim", "other", 5.0, RECORDS_LEFT_OUT)
    assert processing.edit_workout(athlete.pk, activity.pk, name="", sport_override="", rpe=None)
    assert word_of(athlete, activity) == RECORDS_LEFT_OUT


# ------------------------------------------------------------------ the switch


def marked(athlete: Athlete) -> bool:
    return RecordsRecomputeMark.objects.of(athlete).exists()


def settle(athlete: Athlete) -> None:
    """The records worked out (the jobs run), so nothing is marked."""
    run_jobs()
    assert not marked(athlete)
    assert queued() == []


@pytest.mark.django_db
def test_leave_out_writes_his_word_and_marks_the_records_and_nothing_else(athlete: Athlete,
                                                                          data_dir: Path) -> None:
    """No rederive, no read of the streams file (it is gone here), no load or curves written: his word, the
    records' mark and their job. The same word again writes nothing."""
    activity = swim_of(athlete)
    settle(athlete)
    derived = {model.__name__: list(model.objects.of(athlete).values_list("computed_at", flat=True))
               for model in (ActivityCurves, ActivityLoad, BestEffort)}
    (data_dir / activity.streams_path).unlink()
    assert processing.set_records_choice(athlete.pk, activity.pk, RECORDS_LEFT_OUT) == processing.CHOICE_SET
    assert word_of(athlete, activity) == RECORDS_LEFT_OUT
    edit = ActivityEdit.objects.of(athlete).get()
    assert (edit.name, edit.sport_override, edit.rpe) == ("", "", None)
    assert marked(athlete)
    assert [name for name, _ in queued()] == [records.RECOMPUTE_RECORDS_TASK]
    assert derived == {model.__name__: list(model.objects.of(athlete).values_list("computed_at", flat=True))
                       for model in (ActivityCurves, ActivityLoad, BestEffort)}
    run_jobs()
    stamp = ActivityEdit.objects.of(athlete).get().updated_at
    again = processing.set_records_choice(athlete.pk, activity.pk, RECORDS_LEFT_OUT)
    assert again == processing.CHOICE_UNCHANGED
    assert ActivityEdit.objects.of(athlete).get().updated_at == stamp
    assert not marked(athlete)
    assert queued() == []


@pytest.mark.django_db
@pytest.mark.parametrize(("before", "after", "marks"), [
    (RECORDS_AS_THEY_ARE, RECORDS_FINE, False),
    (RECORDS_FINE, RECORDS_AS_THEY_ARE, False),
    (RECORDS_AS_THEY_ARE, RECORDS_LEFT_OUT, True),
    (RECORDS_LEFT_OUT, RECORDS_AS_THEY_ARE, True),
    (RECORDS_LEFT_OUT, RECORDS_FINE, True),
    (RECORDS_FINE, RECORDS_LEFT_OUT, True),
])
def test_only_leave_out_in_or_out_marks_the_records(athlete: Athlete, before: str, after: str,
                                                    marks: bool) -> None:
    activity = swim_of(athlete)
    if before:
        ActivityEdit.objects.create(athlete=athlete, activity=activity, name="Mine", records_choice=before)
    settle(athlete)
    assert processing.set_records_choice(athlete.pk, activity.pk, after) == processing.CHOICE_SET
    assert word_of(athlete, activity) == after
    assert ActivityEdit.objects.of(athlete).get().name == ("Mine" if before else "")
    assert marked(athlete) is marks
    assert bool(queued()) is marks


@pytest.mark.django_db
def test_nothing_said_on_a_workout_without_an_edit_makes_no_row(athlete: Athlete) -> None:
    activity = swim_of(athlete)
    settle(athlete)
    nothing = processing.set_records_choice(athlete.pk, activity.pk, RECORDS_AS_THEY_ARE)
    assert nothing == processing.CHOICE_UNCHANGED
    assert not ActivityEdit.objects.of(athlete).exists()
    assert not marked(athlete)


@pytest.mark.django_db
def test_a_workout_entered_by_hand_takes_no_word(athlete: Athlete) -> None:
    """It has no records (the records leave it out), so "fine" and "left out" mean nothing for it: refused
    (``CHOICE_NO_RECORDS``), nothing stored, nothing marked. "Nothing said" is taken (it writes nothing, or
    clears a word stored before this was refused)."""
    hand = workout(athlete, has_file=False)
    for word in (RECORDS_LEFT_OUT, RECORDS_FINE):
        assert processing.set_records_choice(athlete.pk, hand.pk, word) == processing.CHOICE_NO_RECORDS
    assert not ActivityEdit.objects.exists()
    assert not marked(athlete)
    nothing = processing.set_records_choice(athlete.pk, hand.pk, RECORDS_AS_THEY_ARE)
    assert nothing == processing.CHOICE_UNCHANGED
    ActivityEdit.objects.create(athlete=athlete, activity=hand, records_choice=RECORDS_LEFT_OUT)
    assert processing.set_records_choice(athlete.pk, hand.pk, RECORDS_AS_THEY_ARE) == processing.CHOICE_SET
    assert word_of(athlete, hand) == RECORDS_AS_THEY_ARE


@pytest.mark.django_db
def test_a_home_zone_change_leaves_a_left_out_workout_out(athlete: Athlete) -> None:
    """Its day moves, but it is in no record: the records are not marked for it (as ``stored_items``)."""
    swim = swim_of_bytes(athlete, fast_swim(datetime(2026, 3, 2, 23, 30, tzinfo=UTC)))
    BestEffort.objects.of(athlete).filter(activity=swim).update(utc_offset_min=None)  # no offset in its file
    processing.set_records_choice(athlete.pk, swim.pk, RECORDS_LEFT_OUT)
    run_jobs()
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        assert records.mark_if_days_move(athlete.pk, ZoneInfo("UTC"), ZoneInfo("Europe/Budapest")) is False
    assert not marked(athlete)


@pytest.mark.django_db
def test_the_switch_is_the_athletes_own(athlete: Athlete, other_athlete: Athlete) -> None:
    """Another athlete's workout, or none: None, and nothing is written. Ids and words are checked."""
    activity = swim_of(athlete)
    settle(athlete)
    assert processing.set_records_choice(other_athlete.pk, activity.pk, RECORDS_LEFT_OUT) is None
    assert processing.set_records_choice(athlete.pk, activity.pk + 1000, RECORDS_LEFT_OUT) is None
    assert not ActivityEdit.objects.exists()
    assert not RecordsRecomputeMark.objects.exists()
    with pytest.raises(ValueError, match="records"):
        processing.set_records_choice(athlete.pk, activity.pk, "maybe")
    with pytest.raises(TypeError):
        processing.set_records_choice(athlete.pk, str(activity.pk), RECORDS_LEFT_OUT)  # type: ignore[arg-type]
    assert not ActivityEdit.objects.exists()


# ------------------------------------------------------------------ the records leave a left-out workout out


def fast_swim(start: datetime, speed: float = 1.5, seconds: int = 600) -> bytes:
    """A made-up pool swim of the old kind (no lengths: the watch's own distance), at one speed between two
    easy stretches."""
    parts = (Leg(120, 1.0), Leg(seconds, speed), Leg(120, 1.0))
    return to_fit(Scenario(parts, "swimming", "lap_swimming", start=start, origin=None,
                           start_altitude_m=None))


def fresh_without(athlete: Athlete, *left_out: int) -> list[RecordEntry]:
    """A fresh ``records_of`` over the stored best efforts of the workouts from a file, but ``left_out``, made
    here from each row's jsonb (not with ``records.stored_items``), by key."""
    items = [item for item in stage_a_items(athlete) if item.ref not in left_out]
    with_file = set(Activity.objects.of(athlete).filter(has_file=True).values_list("id", flat=True))
    found = records_of([item for item in items if item.ref in with_file], home_zone_of(athlete))
    return sorted(found, key=lambda entry: entry.key)


@pytest.mark.django_db
def test_a_left_out_workout_is_in_no_record_and_in_every_total(athlete: Athlete) -> None:
    """A history where most workouts have no edit row, one has an edit without the word (a name), one is left
    out and one is fine. The left-out one is the fastest and longest swim: in no record ("longest" included);
    the totals, the streaks and its own row of best efforts keep it. Put back, it holds them again."""
    plain, named, left, fine = (swim_of_bytes(athlete, fast_swim(T0 + days(i), speed, seconds))
                                for i, speed, seconds in ((0, 1.2, 600), (1, 1.3, 600), (2, 1.8, 900),
                                                          (3, 1.4, 700)))
    ActivityEdit.objects.create(athlete=athlete, activity=named, name="Mine")
    ActivityEdit.objects.create(athlete=athlete, activity=fine, records_choice=RECORDS_FINE)
    run_jobs()
    assert {e.ref for e in stored_records(athlete) if e.rank_now == 1 and e.period == "all"} == {left.pk}
    assert processing.set_records_choice(athlete.pk, left.pk, RECORDS_LEFT_OUT) == processing.CHOICE_SET
    run_jobs()
    assert [item.ref for item in records.stored_items(athlete.pk)] == sorted([plain.pk, named.pk, fine.pk])
    assert stored_records(athlete) == fresh_without(athlete, left.pk)
    assert left.pk not in {entry.ref for entry in stored_records(athlete)}
    assert {e.effort for e in stored_records(athlete) if e.ref == fine.pk and e.rank_now == 1} >= {
        "longest:distance", "longest:moving_time", "distance:100m"}
    assert records_read.activity_entries(athlete, left.pk).records == ()
    # Its own row of best efforts, the totals and the streaks keep it.
    assert BestEffort.objects.of(athlete).filter(activity=left).exists()
    month = records_read.totals(athlete, "month", T0.date(), T0.date())
    assert month.totals[0].count == 4
    assert records_read.streaks(athlete, now=T0 + days(3.5)).streaks.days_current.length == 4
    # Put back: it holds the records again.
    assert processing.set_records_choice(athlete.pk, left.pk, RECORDS_AS_THEY_ARE) == processing.CHOICE_SET
    run_jobs()
    assert stored_records(athlete) == fresh_without(athlete)
    assert {e.ref for e in stored_records(athlete) if e.rank_now == 1 and e.period == "all"} == {left.pk}


def swim_of_bytes(athlete: Athlete, data: bytes) -> Activity:
    _, (outcome,) = store_all(athlete, data)
    run_jobs()
    return ActivitySource.objects.of(athlete).select_related("activity").get(
        raw_file_id=outcome.raw_file_id).activity


@pytest.mark.django_db
def test_every_workout_left_out_is_not_outdated_at_every_update(athlete: Athlete) -> None:
    """Every workout from a file left out before its records were ever worked out: no entry is stored, and the
    update's check (``records.mark_if_outdated``) leaves it at that, as for a history with no workouts. (Were
    the left-out rows counted there, every update would mark the records again.)"""
    swim = swim_of_bytes(athlete, fast_swim(T0))
    Achievement.objects.of(athlete).delete()  # as if its records had never been worked out
    assert processing.set_records_choice(athlete.pk, swim.pk, RECORDS_LEFT_OUT) == processing.CHOICE_SET
    run_jobs()
    assert not Achievement.objects.of(athlete).exists()
    assert records.mark_if_outdated(athlete.pk) is False
    assert not marked(athlete)
    assert queued() == []
