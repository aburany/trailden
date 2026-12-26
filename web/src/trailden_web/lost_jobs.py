"""Jobs whose worker is gone: back into the queue, and a job that is lost each time ends as failed.

A worker that dies without a word (a power cut, ``kill -9``, the memory killer, systemd's patience at a stop)
leaves its job at ``doing``. Procrastinate never takes such a job up again by itself. ``take_up`` does: the
minute's heartbeat job calls it (``jobs.heartbeat``), which a starting worker runs among its first jobs.

**A living worker's job is never taken.** Both of these must say that the worker is gone:

- **no sign of life**: a worker writes one every 10 s (``procrastinate_workers.last_heartbeat``). None for
  ``GONE_AFTER_S``, or its row is gone (a starting worker deletes the rows without a sign of life);
- **its lock is free**: every running job holds a PostgreSQL lock (``holding``), on the connection of its
  own thread. PostgreSQL lets it go when that process dies, whatever it died of. A worker that was
  asked to stop needs this: it gives no sign of life any more while it still finishes its job. So a task
  must never close its database connection (``close_old_connections`` does too): the lock goes with it.

**A job whose database connection was cut** (PostgreSQL was started again) is a lost one too, not a failed
one: ``AGAIN``, which every task is made with, puts it back into the queue (``holding`` tells the two apart).

**Every task may run twice**, also after a run that was cut off (the tests kill a real worker). A task works
in transactions, under the athlete's or the file's lock, and looks first at what there is to do: a file that
was read is left alone, a recompute goes on from its mark, a reread or a settle asks the rule again.

**Not for ever:** a job that lost its worker ``MAX_RUNS`` times (a file that eats the memory) ends as
``failed``: the status page counts it, and the pages of the app say "Stuck". ``ON_GIVEN_UP`` lets the owner
of a task do what its own failure would have done. A task whose next job does the same work anyway
(``COMES_AGAIN``: the Garmin sync, which keeps its own record of how it goes) leaves no failed job behind.

Nothing here logs a job's arguments: its task and its own id only.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from datetime import timedelta
from typing import Any

from django.db import InterfaceError, OperationalError, connection, transaction
from django.db.models import Q
from django.db.models.functions import Now
from django.utils import timezone
from procrastinate import BaseRetryStrategy, JobContext, RetryDecision, sql
from procrastinate.contrib.django.models import ProcrastinateJob
from procrastinate.jobs import Job

LOGGER = logging.getLogger("trailden_web.jobs")

# The first of an advisory lock's two keys (the training locks use ..001 to ..004: ``training/locks.py``).
JOB_LOCK = 74_656_005
GONE_AFTER_S = 30  # as Procrastinate's own ``stalled_worker_timeout``: three signs of life missed
# What the pages go by (``working``). Longer: a worker asked to stop has up to 60 s for its job without a sign
# of life, and a lost job is back in the queue within about this time. "Stuck" is for what stays so.
PAGES_GONE_AFTER_S = 120
MAX_RUNS = 3

# The job that runs in this thread.
_RUNNING: ContextVar[JobContext | None] = ContextVar("trailden_running_job", default=None)

# The database connection that job began with (psycopg's own object).
_CONNECTION: ContextVar[Any] = ContextVar("trailden_job_connection", default=None)

# Called when a lost job ends as failed, with the job's arguments, by the task's name.
ON_GIVEN_UP: dict[str, Callable[[Mapping[str, Any]], None]] = {}
# The names of the tasks that leave no failed job.
COMES_AGAIN: set[str] = set()


class ConnectionLost(Exception):
    """The job failed because its database connection was cut."""


class _Again(BaseRetryStrategy):
    def get_retry_decision(self, *, exception: BaseException, job: Job) -> RetryDecision | None:
        if not isinstance(exception, ConnectionLost) or job.attempts + 1 >= MAX_RUNS:
            return None
        return RetryDecision(retry_in={"seconds": 10})


# Every task is made with it (``retry=lost_jobs.AGAIN``; a test holds them to it). Not one of ``COMES_AGAIN``.
AGAIN = _Again()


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


def cut_off() -> bool:
    """Whether the job that runs here lost the database connection it began with. False outside a worker."""
    began_with = _CONNECTION.get()
    return began_with is not None and bool(began_with.broken)


def _key(job_id: int) -> int:
    return job_id % (1 << 31)


def holding(call_next: Callable[[], Any], context: JobContext, worker: object) -> Any:
    """A Procrastinate task middleware (``jobs.py`` adds it to every worker): the job's lock, held by the
    connection of the thread the task runs in, for as long as it runs."""
    assert context.job.id is not None
    key = [JOB_LOCK, _key(context.job.id)]
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s::integer, %s::integer)", key)
    token, its_connection = _RUNNING.set(context), _CONNECTION.set(connection.connection)
    try:
        return call_next()
    except Exception:
        if not cut_off():
            raise
        job = context.job
        LOGGER.warning("job %s (%s): its database connection was cut", job.id, job.task_name)
        connection.close()  # Django opens a new one, if the database is there again
        if _another_waits(job.queueing_lock):
            return None
        if job.attempts + 1 >= MAX_RUNS:
            _give_up(job.task_name, job.task_kwargs)
        raise ConnectionLost from None
    finally:
        _CONNECTION.reset(its_connection)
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
    Each in a transaction of its own, its row locked: two workers at once move a job once. One that can't be
    moved holds up no other."""
    # Failed ones of ``COMES_AGAIN``: also a job that an older release didn't know, after a rollback.
    ProcrastinateJob.objects.filter(status="failed", task_name__in=COMES_AGAIN).delete()
    moved = 0
    for job_id in ProcrastinateJob.objects.filter(worker_gone()).order_by("id").values_list("id", flat=True):
        try:
            with transaction.atomic():
                job = (ProcrastinateJob.objects.select_for_update(skip_locked=True, of=("self",))
                       .filter(worker_gone(), pk=job_id).first())
                if job is None or _held(job.pk):
                    continue
                _move(job)
                moved += 1
        except (InterfaceError, OperationalError):
            raise  # the database itself: the next minute tries again
        except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
            LOGGER.error("job %s could not be taken up: %s", job_id, type(exc).__name__)
    return moved


def _another_waits(queueing_lock: str | None) -> bool:
    """Whether a job that does this one's work too waits already: only one of these may. (Not known while the
    database is away: then the job stays where it is, and is a lost one when its worker has ended.)"""
    try:
        return queueing_lock is not None and ProcrastinateJob.objects.filter(
            status="todo", queueing_lock=queueing_lock).exists()
    except (InterfaceError, OperationalError):
        return False


def _move(job: ProcrastinateJob) -> None:
    runs = job.attempts + 1  # ``attempts`` counts the runs that were lost before this one
    if runs >= MAX_RUNS:
        _finish(job, "failed", delete=job.task_name in COMES_AGAIN)
        LOGGER.error("job %s (%s) failed: its worker was gone %s times", job.pk, job.task_name, runs)
        _give_up(job.task_name, job.args)
    elif job.queueing_lock and _another_waits(job.queueing_lock):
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


def _give_up(task: str, args: Mapping[str, Any]) -> None:
    """What the task's owner does about it. If that fails, the job is over all the same."""
    given_up = ON_GIVEN_UP.get(task)
    if given_up is None:
        return
    try:
        with transaction.atomic():
            given_up(args)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("%s: giving up a job failed: %s", task, type(exc).__name__)


def _finish(job: ProcrastinateJob, status: str, *, delete: bool) -> None:
    with connection.cursor() as cursor:
        cursor.execute(sql.queries["finish_job"], {"job_id": job.pk, "status": status, "delete_job": delete})
