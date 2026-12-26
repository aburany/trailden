"""A worker that dies leaves its job at ``doing``: it goes back into the queue and ends right (``lost_jobs``).

With real worker processes, killed with SIGKILL in the middle of a load recompute and of the reading of a
file; and with a worker that is stopping, but still at work: its job is never taken. The process is made
slow (``WORKER``); nothing else of it is made up. A test doesn't wait for a clock: it writes the dead
worker's last sign of life a minute back, and frees the minute's heartbeat for the next worker.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.conf import settings
from django.db import connection, transaction
from procrastinate.contrib.django import app
from training_helpers import T0, days, ride, run_jobs, store_all

from trailden_web import jobs as web_jobs
from trailden_web import lost_jobs
from trailden_web.core.models import Athlete, WorkerHeartbeat
from trailden_web.training import fitness, freshness_read, locks, thresholds
from trailden_web.training.jobs import (
    PROCESS_TASK,
    RECOMPUTE_FITNESS_TASK,
    RECOMPUTE_LOAD_TASK,
    RECOMPUTE_RECORDS_TASK,
)
from trailden_web.training.models import Activity, ActivityLoad, LoadRecomputeMark, MetricSnapshot, RawFile

# Runs the same command as the NAS. ``slow``: seconds slept after each part of a load recompute, and before a
# file is written (its transaction is open). ``grace``: the worker's shutdown_graceful_timeout.
WORKER = """
import sys, time, django
django.setup()
import trailden_web.status
trailden_web.status.SYSTEMCTL = "/nonexistent/systemctl"
from django.core.management import call_command
from procrastinate.contrib.django import app
from trailden_web.training import processing, recompute
slow, grace = float(sys.argv[1]), sys.argv[2]
if grace != "none":
    app.worker_defaults["shutdown_graceful_timeout"] = float(grace)
recompute.LOAD_BATCH = 2
def after(call):
    def slowly(*args, **kwargs):
        out = call(*args, **kwargs)
        time.sleep(slow)
        return out
    return slowly
recompute._recompute_part = after(recompute._recompute_part)
processing._process = after(processing._process)
call_command("procrastinate", "worker")
"""


class Workers:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.started: list[subprocess.Popen[bytes]] = []

    def start(self, *, slow: float = 0.0, grace: str = "none") -> subprocess.Popen[bytes]:
        found = connection.settings_dict
        env = {**os.environ, "DJANGO_SETTINGS_MODULE": "trailden_web.settings_dev",
               "TRAILDEN_DB_HOST": str(found["HOST"]), "TRAILDEN_DB_NAME": str(found["NAME"]),
               "TRAILDEN_DB_USER": str(found["USER"]), "TRAILDEN_DATA_DIR": str(settings.TRAILDEN_DATA_DIR)}
        with (self.folder / f"worker-{len(self.started)}.log").open("wb") as log:
            process = subprocess.Popen([sys.executable, "-c", WORKER, str(slow), grace], env=env,
                                       stdout=log, stderr=log)
        self.started.append(process)
        return process

    def words(self) -> str:
        return "\n".join(p.read_text() for p in sorted(self.folder.glob("worker-*.log")))


@pytest.fixture
def workers(tmp_path: Path) -> Iterator[Workers]:
    found = Workers(tmp_path)
    try:
        yield found
    finally:
        for process in found.started:
            if process.poll() is None:
                process.kill()
            process.wait()
        with connection.cursor() as cursor:
            for table in ("periodic_defers", "jobs", "workers"):
                cursor.execute(f"DELETE FROM procrastinate_{table}")  # noqa: S608 (fixed names)


def jobs(task: str | None = None) -> list[tuple[str, str, int]]:
    """Task, status and lost runs of every job but the heartbeat's."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT task_name, status::text, attempts FROM procrastinate_jobs "
                       "WHERE task_name <> %s AND (%s::text IS NULL OR task_name = %s) ORDER BY id",
                       [web_jobs.HEARTBEAT_TASK, task, task])
        return cursor.fetchall()


def until(what: Callable[[], bool], seconds: float = 40.0) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, f"waited {seconds} s; jobs: {jobs()}"
        time.sleep(0.05)


def a_minute_passes() -> None:
    """For every worker so far: its last sign of life is a minute old, and this minute's heartbeat may run."""
    with connection.cursor() as cursor:
        cursor.execute("UPDATE procrastinate_workers "
                       "SET last_heartbeat = last_heartbeat - interval '1 minute'")
        cursor.execute("DELETE FROM procrastinate_periodic_defers")
    WorkerHeartbeat.objects.all().delete()


def methods(athlete: Athlete) -> list[str]:
    return list(ActivityLoad.objects.of(athlete).order_by("activity__start_time")
                .values_list("picked_method", flat=True))


def rides(athlete: Athlete, workers: Workers, count: int = 8) -> None:
    store_all(athlete, *(ride(T0 + days(n)) for n in range(count)))
    first = workers.start()
    until(lambda: Activity.objects.of(athlete).count() == count and not jobs())
    first.terminate()
    first.wait(30)


def load_cut_off(athlete: Athlete, workers: Workers, *, grace: str = "none",
                 slow: float = 1.0) -> subprocess.Popen[bytes]:
    """A worker in the middle of a load recompute: two of the eight loads are the new ones, or a few more."""
    rides(athlete, workers)
    thresholds.set_values(athlete, {"ride.ftp": 250.0}, None, now=datetime.now(UTC))
    worker = workers.start(slow=slow, grace=grace)
    until(lambda: methods(athlete).count("power") >= 2)
    return worker


def ended_right(athlete: Athlete) -> None:
    """Nothing waits, and every load and fitness row is what a run from nothing gives."""
    until(lambda: not jobs())
    assert not LoadRecomputeMark.objects.of(athlete).exists()
    assert methods(athlete) == ["power"] * 8
    WorkerHeartbeat.objects.update(seen_at=datetime.now(UTC))
    assert freshness_read.freshness(athlete, now=datetime.now(UTC)).up_to_date
    found = fitness_rows(athlete)
    with transaction.atomic():
        fitness.mark_from(athlete.pk, None)
    fitness.recompute_marked(athlete.pk)
    assert found == fitness_rows(athlete)


def fitness_rows(athlete: Athlete) -> list[tuple[object, ...]]:
    return list(MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key")
                .values_list("date", "scope", "key", "value"))


@pytest.mark.django_db(transaction=True)
def test_a_load_recompute_whose_worker_is_killed_goes_on_in_the_next(athlete: Athlete,
                                                                     workers: Workers) -> None:
    worker = load_cut_off(athlete, workers)
    worker.send_signal(signal.SIGKILL)
    worker.wait(10)
    assert (RECOMPUTE_LOAD_TASK, "doing", 0) in jobs()
    assert "fallback" in methods(athlete)
    a_minute_passes()
    workers.start()
    ended_right(athlete)
    assert "back in the queue: its worker is gone" in workers.words()


@pytest.mark.django_db(transaction=True)
def test_a_file_whose_worker_is_killed_is_read_by_the_next(athlete: Athlete, workers: Workers) -> None:
    store_all(athlete, ride(T0))
    worker = workers.start(slow=60)
    until(lambda: jobs(PROCESS_TASK) == [(PROCESS_TASK, "doing", 0)] and any(
        settings.TRAILDEN_DATA_DIR.rglob("*.streams.npz")))  # read, its transaction not ended
    worker.send_signal(signal.SIGKILL)
    worker.wait(10)
    assert RawFile.objects.of(athlete).get().status == "waiting"
    a_minute_passes()
    workers.start()
    until(lambda: not jobs())
    assert RawFile.objects.of(athlete).get().status == "processed"
    assert Activity.objects.of(athlete).count() == ActivityLoad.objects.of(athlete).count() == 1


@pytest.mark.django_db(transaction=True)
def test_a_stopping_worker_that_still_works_keeps_its_job(athlete: Athlete, workers: Workers) -> None:
    """Asked to stop, it gives no sign of life any more; another worker deletes its row, not its job."""
    worker = load_cut_off(athlete, workers, slow=1.5)
    worker.send_signal(signal.SIGTERM)
    until(lambda: "Stop requested" in workers.words() or worker.poll() is None)
    a_minute_passes()
    workers.start()
    until(lambda: WorkerHeartbeat.objects.exists())  # the other worker looked for lost jobs
    if worker.poll() is None:
        assert (RECOMPUTE_LOAD_TASK, "doing", 0) in jobs()
    worker.wait(30)
    ended_right(athlete)
    assert "back in the queue" not in workers.words()


@pytest.mark.django_db(transaction=True)
def test_a_worker_with_a_grace_time_stops_between_two_parts(athlete: Athlete, workers: Workers) -> None:
    """With ``shutdown_graceful_timeout``: the running part ends, a new job goes on from the mark."""
    worker = load_cut_off(athlete, workers, grace="5", slow=4)
    started = time.monotonic()
    worker.send_signal(signal.SIGTERM)
    worker.wait(30)
    assert 4 <= time.monotonic() - started < 11
    assert (RECOMPUTE_LOAD_TASK, "todo", 0) in jobs()
    assert "fallback" in methods(athlete)
    workers.start()
    ended_right(athlete)


# --- without a process -------------------------------------------------------------------------------------


def lost(task: str, args: str = "{}", *, runs: int = 0, lock: str | None = None, seen_s: int | None = None,
         status: str = "doing") -> int:
    """A job of a worker that gave its last sign of life ``seen_s`` ago (None: its row is gone)."""
    with connection.cursor() as cursor:
        worker = None
        if seen_s is not None:
            cursor.execute("INSERT INTO procrastinate_workers (last_heartbeat) "
                           "VALUES (now() - make_interval(secs => %s)) RETURNING id", [seen_s])
            worker = cursor.fetchone()[0]
        cursor.execute("INSERT INTO procrastinate_jobs (queue_name, task_name, args, status, attempts, "
                       "queueing_lock, worker_id) VALUES ('default', %s, %s, %s::procrastinate_job_status, "
                       "%s, %s, %s) RETURNING id", [task, args, status, runs, lock, worker])
        return int(cursor.fetchone()[0])


@pytest.mark.django_db
def test_only_a_job_whose_worker_is_gone_is_taken_up() -> None:
    lost("a", seen_s=5)
    lost("b", seen_s=lost_jobs.GONE_AFTER_S + 5)
    lost("c")
    lost("d", status="failed")
    held = lost("e", seen_s=lost_jobs.GONE_AFTER_S + 5)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s, %s)", [lost_jobs.JOB_LOCK, held])
        try:
            web_jobs.heartbeat(timestamp=0)  # the minute's job does it
        finally:
            cursor.execute("SELECT pg_advisory_unlock(%s, %s)", [lost_jobs.JOB_LOCK, held])
    assert jobs() == [("a", "doing", 0), ("b", "todo", 1), ("c", "todo", 1), ("d", "failed", 0),
                      ("e", "doing", 0)]
    assert lost_jobs.take_up() == 1  # e's process has ended since


@pytest.mark.django_db
def test_a_job_that_is_lost_each_time_ends_as_failed(athlete: Athlete,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    store_all(athlete, ride(T0))
    raw = RawFile.objects.of(athlete).get()
    ids = f'{{"athlete_id": {athlete.pk}, "raw_file_id": {raw.pk}}}'
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs")
    lost(PROCESS_TASK, ids)
    for runs in range(1, lost_jobs.MAX_RUNS):
        assert lost_jobs.take_up() == 1
        assert jobs() == [(PROCESS_TASK, "todo", runs)]
        with connection.cursor() as cursor:
            cursor.execute("UPDATE procrastinate_jobs SET status = 'doing'")
    assert lost_jobs.take_up() == 1
    assert jobs() == [(PROCESS_TASK, "failed", lost_jobs.MAX_RUNS)]  # the status page counts it
    raw.refresh_from_db()
    assert (raw.status, raw.error_code) == ("failed", "internal_error")  # an update tries it again
    assert lost_jobs.take_up() == 0
    said = [r for r in caplog.records if r.name == "trailden_web.jobs"]
    assert [r.levelname for r in said] == ["WARNING"] * (lost_jobs.MAX_RUNS - 1) + ["ERROR"]
    assert "athlete_id" not in caplog.text  # the task and the job's own number, never its arguments
    assert "raw_file_id" not in caplog.text


@pytest.mark.django_db
def test_a_lost_job_gives_way_to_one_that_waits_for_the_same(athlete: Athlete) -> None:
    lost(RECOMPUTE_FITNESS_TASK, lock="only one")
    lost(RECOMPUTE_FITNESS_TASK, lock="only one", status="todo")
    assert lost_jobs.take_up() == 1
    assert jobs() == [(RECOMPUTE_FITNESS_TASK, "todo", 0)]


@pytest.mark.django_db
def test_a_failure_there_leaves_the_heartbeat(monkeypatch: pytest.MonkeyPatch,
                                              caplog: pytest.LogCaptureFixture) -> None:
    def broken() -> int:
        raise OSError("made up: a secret path")

    monkeypatch.setattr(lost_jobs, "take_up", broken)
    web_jobs.heartbeat(timestamp=0)
    assert WorkerHeartbeat.objects.exists()
    assert "OSError" in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.django_db
def test_a_dead_job_does_not_look_alive_to_the_pages(athlete: Athlete) -> None:
    LoadRecomputeMark.objects.create(athlete=athlete, since=T0)
    web_jobs.heartbeat(timestamp=0)
    now = datetime.now(UTC)
    ids = f'{{"athlete_id": {athlete.pk}}}'
    lost(RECOMPUTE_LOAD_TASK, ids, seen_s=lost_jobs.PAGES_GONE_AFTER_S + 5)
    assert freshness_read.freshness(athlete, now=now).why == (freshness_read.NO_JOB,)
    lost(RECOMPUTE_LOAD_TASK, ids, seen_s=50)  # a stopping worker still at work, or soon in the queue again
    assert not freshness_read.freshness(athlete, now=now).stalled


@pytest.mark.django_db
@pytest.mark.parametrize("task", [RECOMPUTE_FITNESS_TASK, RECOMPUTE_RECORDS_TASK, PROCESS_TASK])
def test_a_task_that_runs_twice_changes_nothing(athlete: Athlete, task: str) -> None:
    """The second run finds its work done. (A reread and a settle ask the rule again: test_training_merge.)"""
    store_all(athlete, ride(T0), ride(T0 + days(1)))
    run_jobs()

    def rows() -> list[object]:
        return [list(ActivityLoad.objects.of(athlete).order_by("id").values_list("id", "computed_at")),
                list(MetricSnapshot.objects.of(athlete).order_by("id").values_list("id", "value"))]

    before = rows()
    ids = {"athlete_id": athlete.pk}
    if task == PROCESS_TASK:
        ids["raw_file_id"] = RawFile.objects.of(athlete).earliest("id").pk
    app.tasks[task](**ids)
    assert rows() == before


def test_every_advisory_lock_has_a_number_of_its_own() -> None:
    """Two locks with one number would hold each other up: a job's and the Garmin sync's once had the same."""
    numbers = [value for name, value in vars(locks).items() if name.endswith("_LOCK")]
    assert len(numbers) >= 3
    assert len({*numbers, lost_jobs.JOB_LOCK}) == len(numbers) + 1
