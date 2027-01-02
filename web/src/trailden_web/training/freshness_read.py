"""Whether what the pages show of an athlete is up to date: one answer per athlete (design review, S3;
step 7a). A page polls it while something is pending and asks for its data again when it clears.

The four states a page needs:

- **not settled**: a number whose history is too short to trust. Per number, in the rows themselves
  (``fitness_read``'s ``settled``): not here.
- **pending**: something waits for the worker that will change what is shown: files not processed yet, or a
  mark that a recompute is due (the records, the fitness rows, the load after a threshold change). The same
  parts as ``records_read.freshness`` and the fitness readers' ``pending`` together (a test holds them equal),
  and the route lines (step 7b) below.
- **outdated**: stored rows of another engine version or other settings (best efforts, records, fitness rows),
  or a workout without its best efforts: the next update's version recompute works them out again. The same
  parts as the records' and the fitness readers' ``outdated`` together. (So a workout without best efforts
  is ``pending`` in a list, with no numbers, while this says ``outdated``, not pending: nothing the worker
  will do now fills it in.)
- **The route lines** (step 7b): a workout whose route row is missing or stale (``routes.stale_route``, the
  version recompute's own rule) is **pending while a recompute of this athlete waits or runs** (a
  ``trailden.recompute`` job, ``lost_jobs.working``: after an update every workout lacks its line for minutes,
  and the pages must say they are updating), and **outdated** otherwise (the next update makes it). The same
  test (``recompute_alive``) tells a workout's own route apart: ``pending`` or ``missing`` (``display_read``).
- **The squares of the explored areas** (``explored``): **pending while a job is on its way to them**
  (``filling_alive``), so every page is asked again once they are there. Without one they are not counted
  here: the look of every hour saves the job, and the page that shows them says it itself.
- **stalled**: pending, but nothing is working on it. Either **no job of this athlete** waits or runs (a job
  that failed leaves its mark and no waiting job; ``job_failed`` says when one of theirs failed; a job at
  ``doing`` whose worker is gone runs no more: ``lost_jobs.working``), or **the
  worker is silent**: its heartbeat is older than the status page's limit (``report.WORKER_STALE_MINUTES``) or
  was never seen. A job is this athlete's when its arguments name them (``athlete_id``: every training job
  takes it): another athlete's job, or the worker's own heartbeat, never makes this one look alive.

**A workout without a file** (entered by hand, importer part 2) never makes this answer pending, missing or
outdated for want of what a file gives: it has a stage-A row and a load (``processing.derive_entered``), and
the route rule asks only workouts from a file (``routes.stale_route``, ``models.with_file``). Its rows of
another engine version are outdated like any other (the version recompute brings them up).

The status page reads the same two things for everyone (the heartbeat, the failed jobs); this reads them for
one athlete, in one query, with ``now`` from the caller (``trailden_web.clock``). Nothing here writes, and
nothing is logged.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.db.models import BooleanField, Case, Exists, QuerySet, Subquery, Value, When
from procrastinate.contrib.django.models import ProcrastinateJob

from trailden_engine.version import ENGINE_VERSION
from trailden_web import lost_jobs
from trailden_web.core.models import WORKER_HEARTBEAT, Athlete, WorkerHeartbeat
from trailden_web.report import WORKER_STALE_MINUTES
from trailden_web.training import explored, fitness, records, routes
from trailden_web.training.codes import RawFileStatus
from trailden_web.training.models import (
    Achievement,
    Activity,
    BestEffort,
    FitnessRecomputeMark,
    LoadRecomputeMark,
    MetricSnapshot,
    RawFile,
    RecordsRecomputeMark,
)

# Why a pending state is stalled (``AthleteFreshness.why``), in this order.
WORKER_SILENT = "worker_silent"  # the worker's heartbeat is older than WORKER_STALE_MINUTES, or never seen
NO_JOB = "no_job"  # no job of this athlete waits or runs
JOB_FAILED = "job_failed"  # with no_job: a job of this athlete failed (the status page lists failed jobs)
REASONS = (WORKER_SILENT, NO_JOB, JOB_FAILED)

FAILED = "failed"
# The version recompute's job: ``jobs.RECOMPUTE_TASK`` (a test holds them equal; ``jobs`` loads the worker).
RECOMPUTE_TASK = "trailden.recompute"
# The job that reads his old files once more (``jobs.READ_TASK``; the same test).
READ_TASK = "trailden.read_old_files"

# The job that works out the squares of stored lines (``jobs.FILL_TASK``; the same test).
FILL_TASK = "trailden.fill_squares"


@dataclass(frozen=True)
class AthleteFreshness:
    pending: bool  # something waits for the worker (also when it is stalled)
    outdated: bool  # rows of another engine version or other settings: the next update works them out
    stalled: bool  # pending, and nothing is working on it (``why``)
    why: tuple[str, ...]  # empty unless stalled: codes of ``REASONS``

    @property
    def up_to_date(self) -> bool:
        return not self.pending and not self.outdated


def _athlete_id(athlete: Athlete | int) -> int:
    athlete_id = athlete.pk if isinstance(athlete, Athlete) else athlete
    if type(athlete_id) is not int:
        raise TypeError("an athlete, or the id of one")
    return athlete_id


def recompute_alive(athlete_id: int) -> QuerySet[ProcrastinateJob]:
    """The recompute jobs of this athlete that wait or run (``trailden.recompute``, ``lost_jobs.working``, its
    ``athlete_id``): the one test of "a recompute is on its way", for this answer's route lines and for
    ``display_read`` (a workout without its route row is ``pending`` only while one exists, else
    ``missing``)."""
    return ProcrastinateJob.objects.filter(lost_jobs.working(), args__athlete_id=athlete_id,
                                           task_name=RECOMPUTE_TASK)


def reading_alive(athlete_id: int) -> QuerySet[ProcrastinateJob]:
    """This athlete's jobs that wait or run and read old files once more: that job itself, or a recompute,
    which saves it at its end. What the page "Progress" and the resting heart rate's suggestion wait for."""
    return ProcrastinateJob.objects.filter(lost_jobs.working(), args__athlete_id=athlete_id,
                                           task_name__in=(RECOMPUTE_TASK, READ_TASK))


def filling_alive(athlete_id: int) -> QuerySet[ProcrastinateJob]:
    """This athlete's jobs that wait or run and work out the squares of stored lines (``explored.fill``): that
    job itself, or a recompute, which saves it at its end."""
    return ProcrastinateJob.objects.filter(lost_jobs.working(), args__athlete_id=athlete_id,
                                           task_name__in=(RECOMPUTE_TASK, FILL_TASK))


def worker_silent(seen_at: datetime | None, now: datetime) -> bool:
    """The status page's rule (``status._worker_minutes_ago`` and ``report``): whole minutes since the
    heartbeat, more than ``WORKER_STALE_MINUTES`` is silent; never seen is silent."""
    if seen_at is None:
        return True
    return max(0, int((now - seen_at).total_seconds() // 60)) > WORKER_STALE_MINUTES


def freshness(athlete: Athlete | int, *, now: datetime) -> AthleteFreshness:
    """The athlete's state, for the moment ``now`` (aware). One query, each part an ``EXISTS``."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must carry a time zone")
    athlete_id = _athlete_id(athlete)
    jobs = ProcrastinateJob.objects.filter(args__athlete_id=athlete_id)
    current = Achievement.objects.of(athlete_id).filter(retired_at__isnull=True)
    found = Athlete.objects.filter(pk=athlete_id).values_list(
        # pending: the parts of records_read.freshness and of the fitness readers
        Exists(RecordsRecomputeMark.objects.of(athlete_id)),
        Exists(FitnessRecomputeMark.objects.of(athlete_id)),
        Exists(LoadRecomputeMark.objects.of(athlete_id)),
        Exists(RawFile.objects.of(athlete_id).filter(status=RawFileStatus.WAITING.value)),
        # outdated: the same
        Exists(BestEffort.objects.of(athlete_id).exclude(
            engine_version=ENGINE_VERSION, settings_version=records.EFFORT_SETTINGS.version())),
        Exists(Activity.objects.of(athlete_id).filter(best_efforts__isnull=True)),
        Exists(current.exclude(engine_version=ENGINE_VERSION,
                               settings_version=records.RECORD_SETTINGS.version())),
        Exists(MetricSnapshot.objects.of(athlete_id).exclude(
            model_version=fitness.FITNESS_SETTINGS.model_version())),
        # stalled: this athlete's jobs, and the worker's heartbeat
        Exists(jobs.filter(lost_jobs.working())),
        Exists(jobs.filter(status=FAILED)),
        # the route lines: a missing or stale row, and whether a recompute of this athlete waits or runs
        Exists(Activity.objects.of(athlete_id).filter(routes.stale_route())),
        Exists(recompute_alive(athlete_id)),
        # the squares of the explored areas: whether a job is on its way to some, and only then whether there
        # are any (it looks at every row's squares: some ms)
        Case(When(Exists(filling_alive(athlete_id)), then=Exists(explored.unfilled(athlete_id))),
             default=Value(False), output_field=BooleanField()),
        Subquery(WorkerHeartbeat.objects.filter(name=WORKER_HEARTBEAT).values("seen_at")[:1])).first()
    if found is None:
        return AthleteFreshness(pending=False, outdated=False, stalled=False, why=())  # no such athlete
    *flags, seen_at = found
    marks, outdated_parts, (alive, failed) = flags[:4], flags[4:8], flags[8:10]
    stale_routes, recomputing = bool(flags[10]), bool(flags[11])
    pending = any(bool(flag) for flag in marks) or (stale_routes and recomputing) or bool(flags[12])
    outdated = any(bool(flag) for flag in outdated_parts) or (stale_routes and not recomputing)
    silent = worker_silent(seen_at, now)
    why: list[str] = []
    if pending and silent:
        why.append(WORKER_SILENT)
    if pending and not alive:
        why.append(NO_JOB)
        if failed:
            why.append(JOB_FAILED)
    return AthleteFreshness(pending=pending, outdated=outdated, stalled=bool(why), why=tuple(why))
