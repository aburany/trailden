"""The fitness rows in MetricSnapshot (step 5b): after every kind of change, a full run's rows from scratch.

Each test makes a change through the real path (a file stored and processed, a threshold, an edit, a home
zone, a version recompute), runs the queued jobs, and compares the stored rows with the engine's rows of a
full run over the stored loads, made here independently (from each load row's jsonb). Exact equality: every
value and every explanation, bit for bit. Each test also checks which way the job went (continued from a
stored day, or the whole history), and that a continued job left the rows before its day untouched: an
"always run everything" job would pass the equality and fail that.
"""

from __future__ import annotations

import io
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from django.core.management import call_command
from django.db import connection, transaction
from training_helpers import (
    T0,
    days,
    queued,
    ride,
    run,
    run_jobs,
    scratch,
    store_all,
    store_and_process,
    strength,
)

from trailden_engine.fitness import FitnessSettings, MetricRow
from trailden_web.core.models import Athlete
from trailden_web.training import files, fitness, jobs, processing, recompute, thresholds
from trailden_web.training.days import set_home_zone
from trailden_web.training.jobs import (
    PROCESS_TASK,
    RECOMPUTE_FITNESS_TASK,
    RECOMPUTE_LOAD_TASK,
    RECOMPUTE_RECORDS_TASK,
    RECOMPUTE_TASK,
)
from trailden_web.training.models import (
    Activity,
    ActivityLoad,
    FitnessRecomputeMark,
    MetricSnapshot,
)

D0 = T0.date()  # 2 March 2026; 07:00 UTC is 08:00 in Budapest: every T0 + n days is on day D0 + n
H = 3600

Key = tuple[date, str, str]


def stored(athlete: Athlete) -> list[MetricRow]:
    rows = MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key")
    return [fitness.metric_row(row) for row in rows]


def computed(athlete: Athlete) -> dict[Key, datetime]:
    return {(row.date, row.scope, row.key): row.computed_at for row in MetricSnapshot.objects.of(athlete)}


def assert_like_scratch(athlete: Athlete) -> None:
    rows = stored(athlete)
    assert rows  # a test with no rows would prove nothing
    assert rows == scratch(athlete)
    assert not FitnessRecomputeMark.objects.of(athlete).exists()


def assert_untouched_before(before: dict[Key, datetime], after: dict[Key, datetime], day: date) -> None:
    """The rows before ``day`` kept their ``computed_at`` (the job went on from the day before); the rows from
    ``day`` on were written again."""
    assert {k: v for k, v in after.items() if k[0] < day} == {k: v for k, v in before.items() if k[0] < day}
    assert all(v not in before.values() for k, v in after.items() if k[0] >= day)
    assert any(k[0] >= day for k in after)


@pytest.fixture
def results(monkeypatch: pytest.MonkeyPatch) -> list[fitness.FitnessRecompute]:
    """What every fitness job did, in order (the job calls ``fitness.recompute_marked``)."""
    found: list[fitness.FitnessRecompute] = []
    real = fitness.recompute_marked

    def spy(athlete_id: int) -> fitness.FitnessRecompute:
        result = real(athlete_id)
        found.append(result)
        return result

    monkeypatch.setattr(fitness, "recompute_marked", spy)
    return found


def run_task(name: str) -> None:
    """Run the oldest waiting job of one task (out of the worker's order), in the test's transaction."""
    from procrastinate.contrib.django import app

    with connection.cursor() as cursor:
        cursor.execute("SELECT id, args FROM procrastinate_jobs WHERE status = 'todo' AND task_name = %s "
                       "ORDER BY id LIMIT 1", [name])
        found = cursor.fetchone()
        assert found is not None
        cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [found[0]])
    args = json.loads(found[1]) if isinstance(found[1], str) else found[1]
    app.tasks[name](**args)


def done(found: list[fitness.FitnessRecompute]) -> list[bool]:
    """Which jobs ran a full history (True) or continued (False); jobs that found no mark left out."""
    return [r.full for r in found if r.done]


# ------------------------------------------------------------------ new files, and the coalescing


@pytest.mark.django_db
def test_an_import_saves_one_fitness_job_and_its_rows_are_a_full_runs(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    files_ = [ride(T0), run(T0 + days(1)), strength(T0 + days(3)), ride(T0 + days(5)), run(T0 + days(5))]
    store_all(athlete, *files_)
    assert [name for name, _ in queued()] == [PROCESS_TASK] * 5
    assert run_jobs() == 7  # five files, then one fitness job for all five (and one records job)
    assert done(results) == [True]  # nothing was stored: the whole history
    assert_like_scratch(athlete)
    rows = MetricSnapshot.objects.of(athlete)
    assert sorted({r.scope for r in rows}) == ["all", "sport:ride", "sport:run", "sport:strength"]
    # From the first workout's day to the last one's, every day (rest days in between too).
    assert sorted({r.date for r in rows}) == [D0 + timedelta(days=n) for n in range(6)]
    assert results[0].written == rows.count()


@pytest.mark.django_db
def test_a_later_workout_continues_from_the_last_stored_day(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(2)), ride(T0 + days(4)))
    before = computed(athlete)
    store_and_process(athlete, ride(T0 + days(7)))
    assert done(results) == [True, False]
    assert results[-1].removed == 0  # nothing after the last stored day was there
    assert_like_scratch(athlete)
    assert_untouched_before(before, computed(athlete), D0 + timedelta(days=5))


@pytest.mark.django_db
def test_a_workout_in_the_middle_continues_from_its_day(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(3)), ride(T0 + days(8)))
    before = computed(athlete)
    store_and_process(athlete, run(T0 + days(5)))
    assert done(results) == [True, False]
    assert_like_scratch(athlete)
    assert_untouched_before(before, computed(athlete), D0 + timedelta(days=5))


@pytest.mark.django_db
def test_a_workout_on_or_before_the_first_day_runs_the_whole_history(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(3)))
    store_and_process(athlete, ride(T0 - days(4)))
    assert_like_scratch(athlete)
    assert min(r.date for r in stored(athlete)) == D0 - timedelta(days=4)
    store_and_process(athlete, run(T0 - days(4) + timedelta(hours=3)))  # the first day itself
    assert done(results) == [True, True, True]
    assert_like_scratch(athlete)


@pytest.mark.django_db
def test_a_sports_first_load_runs_the_whole_history(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    store_and_process(athlete, ride(T0), ride(T0 + days(2)))
    store_and_process(athlete, run(T0 + days(6)))
    assert done(results) == [True, True]  # a run series starts on the history's first day, not on day 6
    assert_like_scratch(athlete)
    assert min(r.date for r in stored(athlete) if r.scope == "sport:run") == D0


# ------------------------------------------------------------------ re-derived loads


@pytest.mark.django_db
def test_a_threshold_change_recomputes_from_the_earliest_local_day_touched(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    """The new FTP is valid from 5 March 00:00 UTC. A ride that starts three hours later on a trip west
    (UTC-5) counts on 4 March: its load changes, so the rows of 4 March must change too."""
    thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0})
    valid_from = datetime(2026, 3, 5, tzinfo=UTC)
    trip = ride(valid_from + timedelta(hours=3), utc_offset_s=-5 * H)
    store_and_process(athlete, ride(T0), trip, ride(T0 + days(6)), run(T0 + days(7)))
    before = computed(athlete)
    thresholds.type_in(athlete, valid_from, {"ride.ftp": 300.0})
    assert run_jobs() == 2  # the load recompute, then the fitness rows
    assert done(results) == [True, False]
    assert_like_scratch(athlete)
    assert_untouched_before(before, computed(athlete), date(2026, 3, 4))


@pytest.mark.django_db
def test_an_rpe_edit_continues_and_a_sport_override_that_ends_a_sport_runs_everything(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    store_and_process(athlete, ride(T0), strength(T0 + days(1)), run(T0 + days(3)), strength(T0 + days(4)))
    by_start = {a.start_time: a for a in Activity.objects.of(athlete)}
    before = computed(athlete)

    processing.save_edit(by_start[T0 + days(4)], name="", sport_override="", rpe=8.0)
    run_jobs()
    assert done(results) == [True, False]
    assert_like_scratch(athlete)
    assert_untouched_before(before, computed(athlete), D0 + timedelta(days=4))

    # The only run becomes a ride: the run series has no load left. The engine would go on with it; a full
    # run has none, so the job must run everything.
    processing.save_edit(by_start[T0 + days(3)], name="", sport_override="ride", rpe=None)
    run_jobs()
    assert done(results) == [True, False, True]
    assert_like_scratch(athlete)
    assert "sport:run" not in {r.scope for r in stored(athlete)}

    # And back: the run series is new again.
    processing.save_edit(by_start[T0 + days(3)], name="", sport_override="", rpe=None)
    run_jobs()
    assert done(results) == [True, False, True, True]
    assert_like_scratch(athlete)


@pytest.mark.django_db
def test_a_version_recompute_that_moves_a_workouts_day_marks_its_old_day_too(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    """The file says UTC+10: 14:30 UTC on 7 March is 00:30 on 8 March. The stored activity says UTC-5 (7
    March), as if an older engine had read it so. The version recompute reads the file again: the workout
    moves from the 7th to the 8th, and the rows of the 7th lose its load."""
    moving = datetime(2026, 3, 7, 14, 30, tzinfo=UTC)
    store_and_process(athlete, ride(T0), run(moving, utc_offset_s=10 * H), ride(T0 + days(9)))
    activity = Activity.objects.of(athlete).get(start_time=moving)
    Activity.objects.of(athlete).filter(pk=activity.pk).update(utc_offset_min=-300)
    with transaction.atomic():  # the rows as an older engine's day would have made them
        fitness.mark_from(athlete.pk, None)
    run_jobs()
    assert date(2026, 3, 7) in {r.date for r in stored(athlete) if r.scope == "sport:run" and r.key == "load"
                                and r.value > 0}
    before = computed(athlete)

    Activity.objects.of(athlete).filter(pk=activity.pk).update(engine_version="0.0.0-old")
    call_command("recompute", stdout=io.StringIO())
    assert Activity.objects.of(athlete).get(pk=activity.pk).utc_offset_min == 600
    assert queued() == [(RECOMPUTE_FITNESS_TASK, {"athlete_id": athlete.pk}),
                        (RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]
    run_jobs()
    assert done(results) == [True, True, False]
    assert_like_scratch(athlete)
    assert_untouched_before(before, computed(athlete), date(2026, 3, 7))


@pytest.mark.django_db
@pytest.mark.parametrize("lost", ["middle", "last", "first"])
def test_a_load_row_removed_for_unreadable_streams_marks_its_day(
        athlete: Athlete, results: list[fitness.FitnessRecompute], lost: str) -> None:
    """A threshold recompute that can't read a workout's streams removes its load row: the fitness rows count
    it no more, until the version recompute reads its file again. (The fitness job is run before the version
    recompute here, to look at the rows in between.) The lost workout in the middle: the job goes on from its
    day. The last one: nothing is left to work out, the rows after the new last day go. The first day's only
    one: the history starts later, the whole of it is run again."""
    thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0})
    # The rides: the lost one, then two more; all but the "kept" ones of "last" start after the new FTP.
    starts = {"middle": (T0 + days(2), [T0 - days(3), T0 + days(4)]),
              "last": (T0 + days(4), [T0 - days(3), T0 - days(1)]),
              "first": (T0 + days(1), [T0 + days(3), T0 + days(5)])}
    lost_start, kept = starts[lost]
    store_and_process(athlete, ride(lost_start), *(ride(start) for start in kept))
    activity = Activity.objects.of(athlete).get(start_time=lost_start)
    files.absolute(activity.streams_path).unlink()
    before = computed(athlete)
    thresholds.type_in(athlete, T0, {"ride.ftp": 300.0})
    run_task(RECOMPUTE_LOAD_TASK)
    assert [name for name, _ in queued()] == [RECOMPUTE_FITNESS_TASK, RECOMPUTE_TASK]
    run_task(RECOMPUTE_FITNESS_TASK)
    assert not ActivityLoad.objects.of(athlete).filter(activity=activity).exists()
    assert_like_scratch(athlete)
    if lost == "middle":
        assert done(results) == [True, False]
        assert_untouched_before(before, computed(athlete), D0 + timedelta(days=2))
    elif lost == "last":
        assert done(results) == [True, False]
        assert results[-1].written == 0  # nothing to work out: only the rows after the new last day went
        assert results[-1].removed > 0
        assert max(r.date for r in stored(athlete)) == (T0 - days(1)).date()
        assert computed(athlete) == {k: v for k, v in before.items() if k[0] < D0}
    else:
        assert done(results) == [True, True]
        assert min(r.date for r in stored(athlete)) == D0 + timedelta(days=3)
    run_jobs()  # the version recompute reads the file again
    assert done(results)[-1] is (lost == "first")  # its day is the first again: the whole history
    assert len(done(results)) == 3
    assert_like_scratch(athlete)
    assert min(r.date for r in stored(athlete)) == min(lost_start, *kept).date()


# ------------------------------------------------------------------ the home zone


@pytest.mark.django_db
def test_a_home_zone_change_recomputes_from_the_first_day_that_moves(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    """23:30 UTC on 7 March is 00:30 on the 8th in Budapest and 18:30 on the 7th in New York. A file with a
    recorded offset keeps its day."""
    late = datetime(2026, 3, 7, 23, 30, tzinfo=UTC)
    store_and_process(athlete, ride(T0, utc_offset_s=H), run(late, fmt="gpx"), ride(T0 + days(9)))
    before = computed(athlete)
    set_home_zone(athlete, "America/New_York")
    assert FitnessRecomputeMark.objects.of(athlete).get().since == date(2026, 3, 7)
    run_jobs()
    assert done(results) == [True, False]
    assert_like_scratch(athlete)
    assert_untouched_before(before, computed(athlete), date(2026, 3, 7))
    # A zone in which no day moves (Paris is Budapest's offset all year) marks nothing.
    set_home_zone(athlete, "Europe/Budapest")
    run_jobs()
    set_home_zone(athlete, "Europe/Paris")
    assert queued() == []
    assert not FitnessRecomputeMark.objects.of(athlete).exists()
    assert_like_scratch(athlete)


@pytest.mark.django_db
def test_a_home_zone_change_that_moves_the_first_day_runs_the_whole_history(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    late = datetime(2026, 3, 1, 23, 30, tzinfo=UTC)
    store_and_process(athlete, run(late, fmt="gpx"), ride(T0 + days(5), utc_offset_s=H))
    assert min(r.date for r in stored(athlete)) == date(2026, 3, 2)
    set_home_zone(athlete, "America/New_York")
    run_jobs()
    assert done(results) == [True, True]
    assert_like_scratch(athlete)
    assert min(r.date for r in stored(athlete)) == date(2026, 3, 1)


# ------------------------------------------------------------------ settings and engine versions


@pytest.mark.django_db
def test_rows_of_other_settings_are_found_by_the_version_recompute_and_run_again(
        athlete: Athlete, results: list[fitness.FitnessRecompute], monkeypatch: pytest.MonkeyPatch) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(2)), ride(T0 + days(5)))
    out = io.StringIO()
    call_command("recompute", stdout=out)  # nothing is stale: nothing is marked
    assert out.getvalue() == f"athlete {athlete.pk}: activities=0 retried=0 failed=0 errors=none\n"
    assert queued() == []

    other = FitnessSettings(fitness_days=40.0)
    monkeypatch.setattr(fitness, "FITNESS_SETTINGS", other)
    call_command("recompute", stdout=out)  # every update runs it
    assert queued() == [(RECOMPUTE_FITNESS_TASK, {"athlete_id": athlete.pk})]
    assert FitnessRecomputeMark.objects.of(athlete).get().since is None
    run_jobs()
    assert done(results) == [True, True]
    assert {r.model_version for r in stored(athlete)} == {other.model_version()}
    assert stored(athlete) == scratch(athlete, settings=other)


@pytest.mark.django_db
def test_a_change_after_a_new_engine_version_runs_everything_and_rows_appear_for_older_loads(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(2)))
    MetricSnapshot.objects.of(athlete).update(model_version="0.0.0+0123456789abcdef")
    store_and_process(athlete, ride(T0 + days(6)))  # a continuation is possible, but not from such rows
    assert done(results) == [True, True]
    assert_like_scratch(athlete)

    # Loads stored before this step have no rows: the version recompute (every update) marks them.
    MetricSnapshot.objects.of(athlete).delete()
    call_command("recompute", stdout=io.StringIO())
    run_jobs()
    assert done(results) == [True, True, True]
    assert_like_scratch(athlete)


@pytest.mark.django_db
def test_recompute_all_marks_everything_and_the_job_does_it_once(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(2)), ride(T0 + days(5)))
    call_command("recompute", "--all", stdout=io.StringIO())
    assert queued() == [(RECOMPUTE_FITNESS_TASK, {"athlete_id": athlete.pk}),
                        (RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]
    assert FitnessRecomputeMark.objects.of(athlete).get().since is None
    assert run_jobs() == 2
    assert done(results) == [True, True]
    assert_like_scratch(athlete)


@pytest.mark.django_db
def test_without_workouts_there_are_no_rows(athlete: Athlete,
                                            results: list[fitness.FitnessRecompute]) -> None:
    store_and_process(athlete, ride(T0))
    ActivityLoad.objects.of(athlete).delete()  # as if its streams could not be read
    with transaction.atomic():
        fitness.mark_from(athlete.pk, D0)
    run_jobs()
    assert not MetricSnapshot.objects.of(athlete).exists()
    assert results[-1].removed > 0


# ------------------------------------------------------------------ the mark and the job


@pytest.mark.django_db
def test_the_mark_keeps_the_earliest_day_and_one_job_waits(athlete: Athlete) -> None:
    with transaction.atomic():
        fitness.mark_from(athlete.pk, date(2026, 3, 9))
        fitness.mark_from(athlete.pk, date(2026, 3, 4))
        fitness.mark_from(athlete.pk, date(2026, 3, 7))
    assert FitnessRecomputeMark.objects.of(athlete).get().since == date(2026, 3, 4)
    assert queued() == [(RECOMPUTE_FITNESS_TASK, {"athlete_id": athlete.pk})]  # one job, ids only
    with transaction.atomic():
        fitness.mark_from(athlete.pk, None)
        fitness.mark_from(athlete.pk, date(2026, 3, 1))  # the whole history stays the whole history
        assert not fitness.queue_job(athlete.pk)  # one is waiting: none is saved
    assert FitnessRecomputeMark.objects.of(athlete).get().since is None
    assert len(queued()) == 1


@pytest.mark.django_db
def test_a_job_saved_at_the_same_moment_is_refused_and_the_transaction_goes_on(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two changes at once: neither sees the other's job when it looks, so the second insert is refused by the
    queueing lock. That refusal is a unique violation: in a savepoint, so the change itself is kept."""
    from procrastinate.contrib.django import app

    with transaction.atomic():
        assert fitness.queue_job(athlete.pk)
    monkeypatch.setattr(app.job_manager, "list_jobs", lambda **kwargs: [])  # as if it hadn't been seen
    with transaction.atomic():
        fitness.mark_from(athlete.pk, date(2026, 3, 4))  # its own insert is refused
        assert not fitness.queue_job(athlete.pk)
        FitnessRecomputeMark.objects.of(athlete).update(since=date(2026, 3, 3))  # the transaction goes on
    assert FitnessRecomputeMark.objects.of(athlete).get().since == date(2026, 3, 3)
    assert queued() == [(RECOMPUTE_FITNESS_TASK, {"athlete_id": athlete.pk})]


@pytest.mark.django_db
def test_a_mark_left_by_a_failed_job_gets_a_job_again(athlete: Athlete,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    store_and_process(athlete, ride(T0), ride(T0 + days(3)))

    def boom(*args: object, **kwargs: object) -> int:
        raise RuntimeError("no space left")

    monkeypatch.setattr(fitness, "_write", boom)
    store_all(athlete, ride(T0 + days(6)))
    with pytest.raises(jobs.JobFailed):
        run_jobs()
    assert FitnessRecomputeMark.objects.of(athlete).get().since == D0 + timedelta(days=6)  # kept
    # The failed job is no longer waiting (the records job, saved after it, still is).
    assert queued() == [(RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]
    monkeypatch.undo()
    assert recompute.recompute_stale(athlete.pk).line() == "activities=0 retried=0 failed=0 errors=none"
    assert queued() == [(RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk}),
                        (RECOMPUTE_FITNESS_TASK, {"athlete_id": athlete.pk})]
    run_jobs()
    assert_like_scratch(athlete)


@pytest.mark.django_db(transaction=True)
def test_a_real_worker_processes_the_files_first_and_recomputes_once(
        athlete: Athlete, results: list[fitness.FitnessRecompute]) -> None:
    """The worker's order: the fitness job's priority is under the process jobs', so one run covers them all,
    however the jobs were saved."""
    try:
        store_all(athlete, ride(T0), run(T0 + days(2)), ride(T0 + days(4)))
        with transaction.atomic():  # a fitness job saved before the files' jobs: it still runs last
            fitness.mark_from(athlete.pk, None)
        store_all(athlete, run(T0 + days(6)))
        call_command("procrastinate", "worker", "--one-shot")
        assert done(results) == [True]
        assert_like_scratch(athlete)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")


@pytest.mark.django_db
def test_the_rows_are_one_athletes(athlete: Athlete, other_athlete: Athlete) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(2)))
    store_and_process(other_athlete, run(T0 + days(1)))
    theirs = computed(other_athlete)
    store_and_process(athlete, ride(T0 - days(3)))
    assert computed(other_athlete) == theirs
    assert stored(other_athlete) == scratch(other_athlete)
    assert stored(athlete) == scratch(athlete)
