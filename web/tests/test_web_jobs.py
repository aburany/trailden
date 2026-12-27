"""The background jobs: the heartbeat task is registered, writes one row, and a real worker runs it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from django.core.management import call_command
from django.db import connection
from procrastinate.contrib.django import app

from trailden_web import jobs
from trailden_web.core.models import WORKER_HEARTBEAT, WorkerHeartbeat
from trailden_web.training.jobs import WITHINGS_LOOK_TASK


def test_the_heartbeat_task_is_registered_and_periodic() -> None:
    app.perform_import_paths()  # what the worker does at start: imports PROCRASTINATE_IMPORT_PATHS
    assert jobs.HEARTBEAT_TASK in app.tasks
    periodic = app.periodic_registry.periodic_tasks
    assert {task.task.name: task.cron for task in periodic.values()} == {
        jobs.HEARTBEAT_TASK: "* * * * *", "trailden.garmin_sync": "*/5 * * * *",
        WITHINGS_LOOK_TASK: "*/5 * * * *", "trailden.progress_look": "7 * * * *"}


def test_nothing_else_is_searched_for_tasks() -> None:
    from django.conf import settings

    assert settings.PROCRASTINATE_IMPORT_PATHS == ["trailden_web.jobs"]
    assert not settings.PROCRASTINATE_AUTODISCOVER_MODULE_NAME
    assert settings.PROCRASTINATE_WORKER_DEFAULTS == {"delete_jobs": "successful",
                                                      "shutdown_graceful_timeout": 5}


@pytest.mark.django_db
def test_the_heartbeat_keeps_one_row_and_moves_its_time() -> None:
    jobs.heartbeat(timestamp=0)
    first = WorkerHeartbeat.objects.get(name=WORKER_HEARTBEAT)
    assert abs(first.seen_at - datetime.now(UTC)) < timedelta(minutes=1)
    WorkerHeartbeat.objects.update(seen_at=datetime(2000, 1, 1, tzinfo=UTC))
    jobs.heartbeat(timestamp=60)
    assert WorkerHeartbeat.objects.count() == 1
    assert WorkerHeartbeat.objects.get().seen_at > first.seen_at - timedelta(seconds=1)


@pytest.mark.django_db(transaction=True)
def test_a_real_worker_runs_a_queued_heartbeat_and_deletes_the_finished_job() -> None:
    """The whole path, through the same command the NAS runs: a queued job, a worker, the row, the cleanup."""
    app.perform_import_paths()
    assert not WorkerHeartbeat.objects.exists()
    try:
        jobs.heartbeat.defer(timestamp=0)
        with connection.cursor() as cursor:
            cursor.execute("SELECT status::text FROM procrastinate_jobs")
            assert cursor.fetchall() == [("todo",)]
        # "--one-shot": stop when the queue is empty, instead of waiting for more.
        call_command("procrastinate", "worker", "--one-shot")
        assert WorkerHeartbeat.objects.get(name=WORKER_HEARTBEAT).seen_at > datetime.now(UTC) - timedelta(
            minutes=1)
        with connection.cursor() as cursor:
            # A finished job is deleted, so the table does not grow. (The worker may also have queued the
            # current minute's heartbeat by itself: that one is still waiting, which is fine.)
            cursor.execute("SELECT count(*) FROM procrastinate_jobs WHERE status <> 'todo'")
            assert cursor.fetchone() == (0,)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")
