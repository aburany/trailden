"""Jobs whose worker is gone: back into the queue, and a job that is lost each time ends as failed.

A worker that dies without a word (a power cut, ``kill -9``, the memory killer, systemd's patience at a stop)
leaves its job at ``doing``. Procrastinate never takes such a job up again by itself. ``take_up`` does: the
minute's heartbeat job calls it (``jobs.heartbeat``), which a starting worker runs among its first jobs.

**A living worker's job is never taken.** Both of these must say that the worker is gone:

- **no sign of life**: a worker writes one every 10 s (``procrastinate_workers.last_heartbeat``). None for
  ``GONE_AFTER_S``, or its row is gone (a starting worker deletes the rows without a sign of life);
- **its lock is free**: every running job holds a PostgreSQL lock (``holding``), on the connection of its
  own thread. PostgreSQL lets it go when that process dies, whatever it died of. A worker that was
  asked to stop needs this: it gives no sign of life any more while it still finishes its job.

**Every task may run twice**, also after a run that was cut off (the tests kill a real worker). A task works
in transactions, under the athlete's or the file's lock, and looks first at what there is to do: a file that
was read is left alone, a recompute goes on from its mark, a reread or a settle asks the rule again.

**Not for ever:** a job that lost its worker ``MAX_RUNS`` times (a file that eats the memory) ends as
``failed``: the status page counts it, and the pages of the app say "Stuck". ``ON_GIVEN_UP`` lets the owner
of a task do what its own failure would have done.

Nothing here logs a job's arguments: its task and its own id only.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from datetime import timedelta
from typing import Any

from django.db import connection, transaction
from django.db.models import Q
from django.db.models.functions import Now
from django.utils import timezone
from procrastinate import JobContext, sql
from procrastinate.contrib.django.models import ProcrastinateJob

LOGGER = logging.getLogger("trailden_web.jobs")

# The first of an advisory lock's two keys (the training locks use ..001 and ..002: ``training/locks.py``).
JOB_LOCK = 74_656_003
GONE_AFTER_S = 30  # as Procrastinate's own ``stalled_worker_timeout``: three signs of life missed
# What the pages go by (``working``). Longer: a worker asked to stop has up to 60 s for its job without a sign
# of life, and a lost job is back in the queue within about this time. "Stuck" is for what stays so.
PAGES_GONE_AFTER_S = 120
MAX_RUNS = 3

# The job that runs in this thread.
_RUNNING: ContextVar[JobContext | None] = ContextVar("trailden_running_job", default=None)

# Called in the transaction that ends a lost job as failed, with the job's arguments, by the task's name.
ON_GIVEN_UP: dict[str, Callable[[Mapping[str, Any]], None]] = {}


def worker_gone() -> Q:
    """The jobs (a filter on ``ProcrastinateJob``) at ``doing`` whose worker gave no sign of life."""
    return Q(status="doing") & (Q(worker__isnull=True)
                                | Q(worker__last_heartbeat__lt=Now() - timedelta(seconds=GONE_AFTER_S)))


def working() -> Q:
    """The jobs that wait, or run in a worker that is there: what the pages call "on its way"."""
    return Q(status="todo") | Q(status="doing", worker__last_heartbeat__gte=Now()
                                - timedelta(seconds=PAGES_GONE_AFTER_S))


def asked_to_stop() -> bool:
    """Whether the job that runs here should end soon: its worker is stopping, and has waited its
    ``shutdown_graceful_timeout`` (without one it waits as long as the job takes). False outside a worker."""
    context = _RUNNING.get()
    return context is not None and context.should_abort()


def _key(job_id: int) -> int:
    return job_id % (1 << 31)


def holding(call_next: Callable[[], Any], context: JobContext, worker: object) -> Any:
    """A Procrastinate task middleware (``jobs.py`` adds it to every worker): the job's lock, held by the
    connection of the thread the task runs in, for as long as it runs."""
    assert context.job.id is not None
    key = [JOB_LOCK, _key(context.job.id)]
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s::integer, %s::integer)", key)
    token = _RUNNING.set(context)
    try:
        return call_next()
    finally:
        _RUNNING.reset(token)
        # A connection the task lost took the lock with it.
        if connection.connection is not None and connection.is_usable():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s::integer, %s::integer)", key)


def _held(job_id: int) -> bool:
    """Whether any connection to this database holds the job's lock (this one too)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
                       "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                       "AND classid = %s::bigint::oid AND objid = %s::bigint::oid AND objsubid = 2)",
                       [JOB_LOCK, _key(job_id)])
        return bool(cursor.fetchone()[0])


def take_up() -> int:
    """Every lost job back into the queue, or ended when it was lost too often. Returns how many it moved.
    Each in a transaction of its own, its row locked: two workers at once move a job once."""
    moved = 0
    for job_id in ProcrastinateJob.objects.filter(worker_gone()).order_by("id").values_list("id", flat=True):
        with transaction.atomic():
            job = (ProcrastinateJob.objects.select_for_update(skip_locked=True, of=("self",))
                   .filter(worker_gone(), pk=job_id).first())
            if job is None or _held(job.pk):
                continue
            _move(job)
            moved += 1
    return moved


def _move(job: ProcrastinateJob) -> None:
    runs = job.attempts + 1  # ``attempts`` counts the runs that were lost before this one
    if runs >= MAX_RUNS:
        _finish(job, "failed", delete=False)
        LOGGER.error("job %s (%s) failed: its worker was gone %s times", job.pk, job.task_name, runs)
        given_up = ON_GIVEN_UP.get(job.task_name)
        if given_up is not None:
            given_up(job.args)
    elif job.queueing_lock and ProcrastinateJob.objects.filter(status="todo",
                                                               queueing_lock=job.queueing_lock).exists():
        # Only one of these may wait at a time, and one saved since does this one's work too.
        _finish(job, "succeeded", delete=True)
        LOGGER.warning("job %s (%s) dropped: its worker is gone, and another one waits", job.pk,
                       job.task_name)
    else:
        # Procrastinate's own statements, on this connection: in a worker its methods use another one, and
        # would wait for the row this transaction holds.
        with connection.cursor() as cursor:
            cursor.execute(sql.queries["retry_job"], {
                "job_id": job.pk, "retry_at": timezone.now(), "new_priority": None, "new_queue_name": None,
                "new_lock": None})
        LOGGER.warning("job %s (%s) back in the queue: its worker is gone", job.pk, job.task_name)


def _finish(job: ProcrastinateJob, status: str, *, delete: bool) -> None:
    with connection.cursor() as cursor:
        cursor.execute(sql.queries["finish_job"], {"job_id": job.pk, "status": status, "delete_job": delete})
