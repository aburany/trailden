"""One freshness answer per athlete (step 7a, design review S3): pending, outdated and stalled.

"Stalled" reads Procrastinate's job table and the worker's heartbeat, which belong to no athlete: the scope
scan exempts them by name (``test_training_scope.py``), so the athlete scoping is tested here. Jobs are
planted with SQL (Procrastinate's models are read-only), with the arguments a training job has.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from api_helpers import History, history_plan, load_history
from django.db import connection
from pytest_django import DjangoAssertNumQueries

from trailden_web.core.models import WORKER_HEARTBEAT, Athlete, WorkerHeartbeat
from trailden_web.report import WORKER_STALE_MINUTES
from trailden_web.training import fitness_read, freshness_read, records_read, routes
from trailden_web.training.freshness_read import (
    JOB_FAILED,
    NO_JOB,
    RECOMPUTE_TASK,
    WORKER_SILENT,
    AthleteFreshness,
)
from trailden_web.training.models import (
    Activity,
    ActivityRoute,
    FitnessRecomputeMark,
    LoadRecomputeMark,
    MetricSnapshot,
    RawFile,
    RecordsRecomputeMark,
)

NOW = datetime(2026, 4, 2, 12, 0, tzinfo=UTC)
UP_TO_DATE = AthleteFreshness(pending=False, outdated=False, stalled=False, why=())
SILENT = AthleteFreshness(pending=True, outdated=False, stalled=True, why=(WORKER_SILENT,))


def job(athlete: Athlete | None, status: str, task: str = "trailden.recompute_records") -> None:
    """A Procrastinate job row; ``athlete`` None: the heartbeat's (no arguments). One at ``doing`` has a
    worker that is there (one whose worker is gone: ``test_training_lost_jobs.py``)."""
    args = {} if athlete is None else {"athlete_id": athlete.pk}
    with connection.cursor() as cursor:
        cursor.execute(
            "WITH worker AS (INSERT INTO procrastinate_workers DEFAULT VALUES RETURNING id) "
            "INSERT INTO procrastinate_jobs "
            "(queue_name, task_name, args, status, abort_requested, worker_id) "
            "SELECT 'default', %s, %s, %s::procrastinate_job_status, false, "
            "CASE WHEN %s = 'doing' THEN id END FROM worker",
            [task, json.dumps(args), status, status])


def heartbeat(minutes_ago: float) -> None:
    WorkerHeartbeat.objects.update_or_create(name=WORKER_HEARTBEAT,
                                             defaults={"seen_at": NOW - timedelta(minutes=minutes_ago)})


def mark(athlete: Athlete) -> None:
    RecordsRecomputeMark.objects.create(athlete=athlete)


def state(athlete: Athlete) -> AthleteFreshness:
    return freshness_read.freshness(athlete, now=NOW)


@pytest.mark.django_db
def test_nothing_waits_nothing_is_stale(athlete: Athlete) -> None:
    assert state(athlete) == UP_TO_DATE
    assert state(athlete).up_to_date
    heartbeat(60)  # a silent worker doesn't matter while nothing waits
    assert state(athlete) == UP_TO_DATE


@pytest.mark.django_db
def test_pending_with_a_job_of_this_athlete_and_a_worker_that_answers(athlete: Athlete) -> None:
    mark(athlete)
    heartbeat(1)
    job(athlete, "todo")
    assert state(athlete) == AthleteFreshness(pending=True, outdated=False, stalled=False, why=())


@pytest.mark.django_db
def test_a_running_job_keeps_it_alive_unless_the_worker_is_silent(athlete: Athlete) -> None:
    mark(athlete)
    job(athlete, "doing")
    heartbeat(WORKER_STALE_MINUTES)  # five whole minutes: the status page's limit, not past it
    assert state(athlete).stalled is False
    heartbeat(WORKER_STALE_MINUTES + 1)
    assert state(athlete) == SILENT


@pytest.mark.django_db
def test_no_job_is_stalled_and_a_failed_one_says_so(athlete: Athlete) -> None:
    mark(athlete)
    heartbeat(0)
    assert state(athlete) == AthleteFreshness(pending=True, outdated=False, stalled=True, why=(NO_JOB,))
    job(athlete, "failed")
    assert state(athlete).why == (NO_JOB, JOB_FAILED)
    for done in ("succeeded", "cancelled", "aborted"):
        job(athlete, done)
    assert state(athlete).why == (NO_JOB, JOB_FAILED)  # finished jobs work on nothing either


@pytest.mark.django_db
def test_a_worker_never_seen_is_silent(athlete: Athlete) -> None:
    mark(athlete)
    job(athlete, "todo")
    assert state(athlete) == SILENT


@pytest.mark.django_db
def test_another_athletes_job_or_the_heartbeat_never_makes_this_one_look_alive(
        athlete: Athlete, other_athlete: Athlete) -> None:
    """The job table belongs to no athlete: only a job whose arguments name this athlete counts."""
    mark(athlete)
    heartbeat(0)
    job(other_athlete, "todo")
    job(other_athlete, "doing", task="trailden.process_raw_file")
    job(None, "todo", task="trailden.heartbeat")
    job(other_athlete, "failed")
    assert state(athlete) == AthleteFreshness(pending=True, outdated=False, stalled=True, why=(NO_JOB,))
    # The other athlete: nothing waits for them, whatever their jobs.
    assert state(other_athlete) == UP_TO_DATE
    job(athlete, "todo")  # positive control: this athlete's own job
    assert state(athlete).stalled is False


@pytest.mark.django_db
@pytest.mark.parametrize("plant", ["records", "fitness", "load", "file"])
def test_every_part_of_pending(athlete: Athlete, plant: str) -> None:
    heartbeat(0)
    job(athlete, "todo")
    if plant == "records":
        mark(athlete)
    elif plant == "fitness":
        FitnessRecomputeMark.objects.create(athlete=athlete, since=None)
    elif plant == "load":
        LoadRecomputeMark.objects.create(athlete=athlete, since=NOW)
    else:
        load_history(athlete, ())  # one file waiting, one refused
        RawFile.objects.of(athlete).filter(status="failed").delete()
    found = state(athlete)
    assert (found.pending, found.outdated, found.stalled) == (True, False, False)
    assert found.pending == (records_read.freshness(athlete).pending
                             or fitness_read.series(athlete, date(2026, 4, 1), date(2026, 4, 1)).pending)


def routes_stale(athlete: Athlete) -> bool:
    """A workout of the athlete whose route row is missing or stale: the version recompute's own rule
    (``recompute.stale_raw_files`` reads ``routes.stale_route`` too)."""
    return Activity.objects.of(athlete).filter(routes.stale_route()).exists()


def recomputing(athlete: Athlete) -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM procrastinate_jobs WHERE task_name = %s "
                       "AND status IN ('todo', 'doing') AND args->>'athlete_id' = %s",
                       [RECOMPUTE_TASK, str(athlete.pk)])
        return bool(cursor.fetchone()[0])


@pytest.mark.django_db
def test_it_agrees_with_the_records_and_the_fitness_readers(history: History, other_athlete: Athlete) -> None:
    """Not a third definition: pending and outdated are the records' and the fitness readers' together, and
    the route lines (step 7b): a missing or stale route row is pending while a recompute of the athlete waits
    or runs, outdated otherwise (the version recompute's own rule, ``routes.stale_route``)."""

    def agrees(athlete: Athlete) -> AthleteFreshness:
        found = state(athlete)
        theirs = records_read.freshness(athlete)
        series = fitness_read.series(athlete, date(2026, 3, 1), date(2026, 3, 2), today=date(2026, 3, 2))
        stale, alive = routes_stale(athlete), recomputing(athlete)
        assert found.pending == (theirs.pending or series.pending or (stale and alive))
        assert found.outdated == (theirs.outdated or series.outdated or (stale and not alive))
        return found

    # The history: a file waits (pending), a workout without best efforts (outdated).
    assert (agrees(history.athlete).pending, agrees(history.athlete).outdated) == (True, True)
    RawFile.objects.of(history.athlete).filter(status="waiting").delete()
    assert agrees(history.athlete).pending is False
    # A fitness row of another model version: outdated, through the fitness reader.
    load_history(other_athlete, tuple(w for w in history_plan() if w.key == "run"))
    RawFile.objects.of(other_athlete).delete()
    assert agrees(other_athlete) == UP_TO_DATE
    MetricSnapshot.objects.create(athlete=other_athlete, date=date(2026, 3, 2), scope="all", key="load",
                                  value=1.0, model_version="an older model")
    assert agrees(other_athlete).outdated is True
    MetricSnapshot.objects.of(other_athlete).delete()
    # A route row of other settings: outdated; with a recompute of this athlete waiting, pending instead.
    ActivityRoute.objects.of(other_athlete).update(settings_version="other settings")
    assert (agrees(other_athlete).pending, agrees(other_athlete).outdated) == (False, True)
    heartbeat(0)
    job(other_athlete, "todo", task=RECOMPUTE_TASK)
    assert agrees(other_athlete) == AthleteFreshness(pending=True, outdated=False, stalled=False, why=())


@pytest.mark.django_db
@pytest.mark.parametrize("stale", ["missing", "engine", "settings", "family"])
def test_a_stale_route_is_pending_while_a_recompute_waits_or_runs(owner: Athlete, stale: str) -> None:
    """After the first update with routes every workout lacks its line for minutes: the pages say "updating"
    while the recompute works, and "outdated" (no notice) when nothing will make it."""
    load_history(owner, tuple(w for w in history_plan() if w.key in ("run", "override")))
    RawFile.objects.of(owner).delete()
    heartbeat(0)
    assert state(owner) == UP_TO_DATE
    rows = ActivityRoute.objects.of(owner).filter(activity__start_time=datetime(2026, 3, 8, 9, 0, tzinfo=UTC))
    if stale == "missing":
        rows.delete()
    elif stale == "engine":
        rows.update(engine_version="0.0.1")
    elif stale == "settings":
        rows.update(settings_version="other settings")
    else:
        rows.update(family="ride")  # made for the file's sport, not for the athlete's override ("other")
    assert state(owner) == AthleteFreshness(pending=False, outdated=True, stalled=False, why=())
    # Another kind of job, or another athlete's recompute, is not a recompute of this athlete's.
    job(owner, "todo", task="trailden.process_raw_file")
    job(None, "todo", task=RECOMPUTE_TASK)
    assert state(owner).pending is False
    for status in ("todo", "doing"):
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_jobs WHERE task_name = %s", [RECOMPUTE_TASK])
        job(owner, status, task=RECOMPUTE_TASK)
        assert state(owner) == AthleteFreshness(pending=True, outdated=False, stalled=False, why=())
    heartbeat(WORKER_STALE_MINUTES + 1)  # the recompute waits, but the worker is silent
    assert state(owner) == AthleteFreshness(pending=True, outdated=False, stalled=True, why=(WORKER_SILENT,))
    with connection.cursor() as cursor:
        cursor.execute("UPDATE procrastinate_jobs SET status = 'succeeded' WHERE task_name = %s",
                       [RECOMPUTE_TASK])
    assert state(owner) == AthleteFreshness(pending=False, outdated=True, stalled=False, why=())


def test_the_recompute_task_is_the_jobs() -> None:
    from trailden_web.training.jobs import RECOMPUTE_TASK as THE_JOBS

    assert RECOMPUTE_TASK == THE_JOBS


@pytest.mark.django_db
def test_one_query(history: History, django_assert_num_queries: DjangoAssertNumQueries) -> None:
    heartbeat(0)
    job(history.athlete, "todo")
    with django_assert_num_queries(1):
        found = state(history.athlete)
    assert found.pending


def test_the_worker_rule_is_the_status_pages() -> None:
    assert freshness_read.worker_silent(None, NOW)
    assert not freshness_read.worker_silent(NOW - timedelta(minutes=WORKER_STALE_MINUTES, seconds=59), NOW)
    assert freshness_read.worker_silent(NOW - timedelta(minutes=WORKER_STALE_MINUTES + 1), NOW)
    assert not freshness_read.worker_silent(NOW + timedelta(minutes=3), NOW)  # a clock a little ahead
    with pytest.raises(ValueError, match="time zone"):
        freshness_read.freshness(1, now=NOW.replace(tzinfo=None))
