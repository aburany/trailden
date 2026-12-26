"""A worker that dies leaves its job at ``doing``: it goes back into the queue and ends right (``lost_jobs``).

With real worker processes, killed with SIGKILL in the middle of a load recompute and of the reading of a
file; and with a worker that is stopping, but still at work: its job is never taken. The process is made
slow (``WORKER``); nothing else of it is made up. A test doesn't wait for a clock: it writes the dead
worker's last sign of life a minute back, and frees the minute's heartbeat for the next worker.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from django.conf import settings
from django.db import connection, transaction
from procrastinate import JobContext
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob
from procrastinate.jobs import Job
from training_helpers import T0, days, ride, run_jobs, store_all

from trailden_web import jobs as web_jobs
from trailden_web import lost_jobs
from trailden_web.core.models import Athlete, WorkerHeartbeat
from trailden_web.training import fitness, freshness_read, locks, thresholds
from trailden_web.training.jobs import (
    GARMIN_SYNC_NOW_TASK,
    GARMIN_SYNC_TASK,
    PROCESS_TASK,
    RECOMPUTE_FITNESS_TASK,
    RECOMPUTE_LOAD_TASK,
    RECOMPUTE_RECORDS_TASK,
    JobFailed,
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
def test_a_job_whose_database_was_started_again_is_a_lost_one(
        athlete: Athlete, workers: Workers, restart_postgres: Callable[[], None]) -> None:
    """Review M3: the worker ends by itself, and with exit code 0 (so its unit says ``Restart=always``). The
    job it had was ``failed`` for good, and its file waited until the next update."""
    store_all(athlete, ride(T0))
    worker = workers.start(slow=3)
    until(lambda: jobs(PROCESS_TASK) == [(PROCESS_TASK, "doing", 0)] and any(
        settings.TRAILDEN_DATA_DIR.rglob("*.streams.npz")))
    restart_postgres()
    assert worker.wait(40) == 0
    assert RawFile.objects.of(athlete).get().status == "waiting"
    assert [status for _task, status, _runs in jobs(PROCESS_TASK)] in (["todo"], ["doing"])
    a_minute_passes()
    with connection.cursor() as cursor:
        cursor.execute("UPDATE procrastinate_jobs SET scheduled_at = now() WHERE status = 'todo'")
    workers.start()
    until(lambda: not jobs())
    assert RawFile.objects.of(athlete).get().status == "processed"
    assert "its database connection was cut" in workers.words()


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
def test_one_that_cannot_be_taken_up_holds_up_no_other(caplog: pytest.LogCaptureFixture,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """Review C1: a job whose last step fails (here: it has no arguments) stopped the round, each minute."""
    lost(PROCESS_TASK, runs=lost_jobs.MAX_RUNS - 1)
    lost("odd")
    lost("c")
    real = lost_jobs._move

    def move(job: ProcrastinateJob) -> None:
        if job.task_name == "odd":
            raise ValueError("VALUEMARKER")
        real(job)

    monkeypatch.setattr(lost_jobs, "_move", move)
    assert lost_jobs.take_up() == 2
    assert jobs() == [(PROCESS_TASK, "failed", lost_jobs.MAX_RUNS), ("odd", "doing", 0), ("c", "todo", 1)]
    assert "KeyError" in caplog.text
    assert "ValueError" in caplog.text
    assert "VALUEMARKER" not in caplog.text


@pytest.mark.django_db
@pytest.mark.parametrize("task", [GARMIN_SYNC_TASK, GARMIN_SYNC_NOW_TASK])
def test_a_sync_leaves_no_failed_job(task: str) -> None:
    """Review C2: the next look does its work, and the sync itself says when it fails. A failed job would
    show on the status page for good."""
    lost(task, runs=lost_jobs.MAX_RUNS - 1)
    lost(task, status="failed")  # an older release didn't know it, after a rollback
    lost("another", status="failed")
    assert lost_jobs.take_up() == 1
    assert jobs() == [("another", "failed", 0)]


# --- a database connection that is cut ----------------------------------------------------------------------


class Cut:
    """In place of the job's own connection: it was cut while the task ran."""

    broken = True


def run_cut_off(task: str, attempts: int, lock: str | None = None, *,
                broken: bool = True) -> Exception | None:
    """The middleware around a task that fails, on a connection that is cut."""
    job = SimpleNamespace(id=4242, task_name=task, task_kwargs={"athlete_id": 1, "raw_file_id": 2},
                          attempts=attempts, queueing_lock=lock)
    context = SimpleNamespace(job=job, should_abort=lambda: False)

    def fails() -> None:
        lost_jobs._CONNECTION.set(Cut() if broken else None)
        raise JobFailed("internal_error")

    try:
        lost_jobs.holding(fails, cast("JobContext", context), None)
    except Exception as exc:  # noqa: BLE001 (it is what is looked at)
        return exc
    return None


@pytest.fixture
def stays_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test's own connection holds its transaction."""
    monkeypatch.setattr(connection, "close", lambda: None)


@pytest.mark.django_db
def test_a_job_cut_off_runs_again_but_not_for_ever(stays_open: None, monkeypatch: pytest.MonkeyPatch) -> None:
    given_up: list[object] = []
    monkeypatch.setitem(lost_jobs.ON_GIVEN_UP, PROCESS_TASK, given_up.append)

    def again(attempts: int, *, broken: bool = True) -> bool:
        exc = run_cut_off(PROCESS_TASK, attempts, broken=broken)
        assert exc is not None
        job = cast("Job", SimpleNamespace(attempts=attempts))
        return app.tasks[PROCESS_TASK].get_retry_exception(exc, job) is not None

    assert [again(n) for n in range(lost_jobs.MAX_RUNS)] == [True, True, False]
    assert given_up == [{"athlete_id": 1, "raw_file_id": 2}]
    assert not again(0, broken=False)  # any other failure is one


@pytest.mark.django_db
def test_a_job_cut_off_gives_way_to_one_that_waits_for_the_same(stays_open: None) -> None:
    assert isinstance(run_cut_off(RECOMPUTE_FITNESS_TASK, 0, "only one"), lost_jobs.ConnectionLost)
    lost(RECOMPUTE_FITNESS_TASK, lock="only one", status="todo")
    assert run_cut_off(RECOMPUTE_FITNESS_TASK, 0, "only one") is None  # done: the other one does its work


def test_every_task_is_made_for_it() -> None:
    ours = {name: task for name, task in app.tasks.items() if name.startswith("trailden.")}
    assert len(ours) >= 10
    for name, task in ours.items():
        assert (task.retry_strategy is lost_jobs.AGAIN) != (name in lost_jobs.COMES_AGAIN), name


def test_no_code_a_task_runs_closes_its_connection() -> None:
    """Review C7: the job's lock lives on it. (``lost_jobs`` itself does, when it is cut already.)"""
    source = Path(lost_jobs.__file__).parent
    closes = re.compile(r"close_old_connections|connections?\b[^\n]*\.close\(|close_all\(")
    found = [path.name for path in source.rglob("*.py") if closes.search(path.read_text())]
    assert found == ["lost_jobs.py"]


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
    assert len(numbers) >= 4
    assert len({*numbers, lost_jobs.JOB_LOCK}) == len(numbers) + 1
