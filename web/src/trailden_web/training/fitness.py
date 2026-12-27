"""Fitness, fatigue and form in ``MetricSnapshot``: the engine's daily rows, kept up to date (step 5b).

The numbers are the engine's (``trailden_engine.fitness``, engine README "Fitness, fatigue and form"); this
module feeds it the stored loads and writes its rows. What the pages read is ``fitness_read``.

**The rows** (``recompute_from``): one ``LoadRecord`` per activity that has a load row (its start, the offset
its watch recorded, the family and the picked points of the load row, and its id as ``ref``), the home zone
from ``days.home_zone_of``, then ``daily_load``, the model and ``rows_of``: one ``MetricSnapshot`` row per
``MetricRow``, column for column, the explanation as it is. The rows run from the first workout's local day to
the last workout's (our choice): the rest days after it, up to today, are worked out when they are read. So
the stored rows depend on the loads, the home zone and the settings only, never on a clock.

**Up to date** (our choices):

- Every change of a load or of a workout's day calls ``mark_from(athlete, day)`` in the transaction that made
  it, under the athlete's lock: a load row written (a file processed or read again, a threshold recompute, an
  edit: ``processing.derive``), "Not training" switched on or off (``processing.set_not_training``), a load
  row removed, a workout whose day moved when its file was read again,
  and a home-zone change (``days.set_home_zone``: the engine's ``first_moved_day``). The mark
  (``FitnessRecomputeMark``, one row per athlete) keeps the earliest day; ``None`` means the whole history.
  The day is in that table, never in a job's arguments: they are logged.
- It also saves the job ``trailden.recompute_fitness(athlete_id)``, unless one is waiting for the athlete
  already (it looks first; Procrastinate's queueing lock refuses a second one saved at the same moment). Its
  priority is under every other job's, so the worker processes the files that wait first: an import of a year
  (hundreds of process jobs) ends with one recompute, not one per file. Outside the worker (an edit, a
  home-zone change, a command) the job is saved in the change's transaction. Inside a worker job (processing,
  a recompute) Procrastinate saves it on the worker's own connection, at once: before the mark is committed.
  Either way a mark is never committed without a job saved for it, and a job whose change was rolled back
  finds no mark and does nothing (it waits for the athlete's lock, so it can't read a mark half made).
- The job (``recompute_marked``) takes the athlete's lock, reads and clears the mark, and goes on from the
  stored rows of the day before the mark (``state_from_rows`` + ``continue_model``) when that gives exactly
  the rows of a full run. Otherwise it runs the whole history (``run_model``): the cases the engine README
  names (a workout on or before the first day, the first day's only workout gone, a sport's first or last
  load, rows of other settings or another engine version, a missing stored day). Every row from the start
  day on is replaced, so a day that lost its form row loses it here too.
- A change of the fitness settings or of the engine version (another ``model_version`` in the stored rows) is
  found by ``mark_if_outdated``, which the version recompute runs; every update runs that.

Only counts are logged (no day, value or offset). An unexpected failure of the job is logged by its class
name and leaves the mark where it was, so the next change (or the next update) saves the job again.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

from django.db import connection, transaction
from django.db.models import Max, QuerySet
from django.utils import timezone
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued

from trailden_engine.days import local_day
from trailden_engine.errors import EngineError
from trailden_engine.fitness import (
    KEY_FATIGUE,
    KEY_FITNESS,
    FitnessRun,
    FitnessSettings,
    LoadRecord,
    MetricRow,
    ModelState,
    continue_model,
    daily_load,
    family_of,
    rows_of,
    run_model,
    state_from_rows,
)
from trailden_web.training import days, locks
from trailden_web.training.models import ActivityLoad, FitnessRecomputeMark, MetricSnapshot, is_training

LOGGER = logging.getLogger("trailden_web.training")

# The model's numbers: the engine's defaults (named in the plan, or its guesses). There is no profile to
# change them yet. A change gives another ``model_version``, and every row is then worked out again.
FITNESS_SETTINGS = FitnessSettings()

RECOMPUTE_FITNESS_TASK = "trailden.recompute_fitness"
# Under every other job's priority (0): the worker first processes the files that wait, then the fitness.
FITNESS_PRIORITY = -1
# Rows are built and written a year at a time, so ten years never sit in memory at once.
WRITE_DAYS = 366

ONE_DAY = timedelta(days=1)


@dataclass(frozen=True)
class FitnessRecompute:
    """What a fitness recompute did, in counts only (safe to log)."""

    done: bool = False  # False: there was no mark, nothing to do
    full: bool = False  # True: the whole history was run again; False: continued from a stored day
    written: int = 0  # rows written
    removed: int = 0  # rows deleted: those replaced, and those of days that have no numbers any more

    def line(self) -> str:
        if not self.done:
            return "nothing to do"
        how = "full" if self.full else "continued"
        return f"{how} written={self.written} removed={self.removed}"


def counted_loads(athlete_id: int) -> QuerySet[ActivityLoad]:
    """The load rows that count: every one but those of workouts he marked "Not training" (``is_training``).
    Their rows are kept, and kept up to date, so taking the mark away brings every number back."""
    return ActivityLoad.objects.of(athlete_id).filter(is_training("activity__"))


def load_rows(athlete_id: int) -> Iterable[tuple[int, datetime, int | None, str, float]]:
    """The load rows ``load_records`` is made of, oldest first: the activity's id, its start, the offset its
    watch recorded, the load row's family and picked points. One query."""
    return (counted_loads(athlete_id).order_by("activity__start_time", "activity_id")
            .values_list("activity_id", "activity__start_time", "activity__utc_offset_min", "family",
                         "picked_points"))


def load_records(athlete_id: int) -> list[LoadRecord]:
    """One record per activity that has a load row, oldest first: its start, the offset its watch recorded,
    the family and the picked points of the load row (an edit's sport override is there), its id as ``ref``.
    An activity without a load row (its streams could not be read) counts as no workout until it has one."""
    return [LoadRecord(start, offset, family, float(points), ref)
            for ref, start, offset, family, points in load_rows(athlete_id)]


def queue_job(athlete_id: int) -> bool:
    """Save the fitness job of the athlete, unless one is waiting already (one waiting job per athlete:
    Procrastinate's queueing lock). In the caller's transaction, except inside a worker job: the worker
    command gives Procrastinate a connection of its own, which saves the job at once. True: a new job was
    saved."""
    lock = f"{RECOMPUTE_FITNESS_TASK}:{athlete_id}"
    if app.job_manager.list_jobs(queueing_lock=lock, status="todo"):
        return False  # most calls of an import end here, without a refused insert in the database's log
    try:
        # One saved by another transaction in the meantime is refused by the queueing lock. A savepoint: the
        # refusal is a unique violation, which would otherwise end the caller's transaction.
        with transaction.atomic():
            app.configure_task(RECOMPUTE_FITNESS_TASK, allow_unknown=False, queueing_lock=lock).defer(
                athlete_id=athlete_id)
    except AlreadyEnqueued:
        return False
    return True


def mark_from(athlete_id: int, since: date | None) -> None:
    """The athlete's fitness rows are stale from the local day ``since`` on (None: the whole history). Call it
    in the transaction that changed the load or the day: the mark is committed with the change, and the job
    is saved for it (``queue_job``). It takes the athlete's lock (callers that write derived rows hold it
    already)."""
    if not connection.in_atomic_block:
        raise RuntimeError("mark_from needs a transaction")
    locks.lock_athlete(athlete_id)
    mark = FitnessRecomputeMark.objects.of(athlete_id).select_for_update().first()
    if mark is None:
        FitnessRecomputeMark.objects.create(athlete_id=athlete_id, since=since)
    elif mark.since is not None and (since is None or since < mark.since):
        mark.since = since
        mark.save(update_fields=["since"])
    # Also when the mark was there already: a job that failed left its mark and no waiting job.
    queue_job(athlete_id)


def mark_workouts(athlete_id: int, starts: Iterable[tuple[datetime, int | None]]) -> None:
    """Mark from the earliest local day of these workouts, each given as (start, recorded offset): the day
    rule of ``days.day_of``, with the home zone read under the athlete's lock."""
    found = list(starts)
    if not found:
        return
    locks.lock_athlete(athlete_id)
    home = days.home_zone_of(athlete_id)
    mark_from(athlete_id, min(local_day(start, offset, home) for start, offset in found))


def mark_if_outdated(athlete_id: int, *, everything: bool = False) -> bool:
    """For the version recompute, which every update runs. Marks the whole history when the stored rows were
    made by other settings or another engine version (``model_version``), when there are loads but no rows or
    rows but no loads (rows of a step before this one), or when ``everything`` is asked for. A mark that a
    failed job left gets its job again. True: a job is waiting."""
    with transaction.atomic():
        locks.lock_athlete(athlete_id)
        stored = MetricSnapshot.objects.of(athlete_id)
        outdated = (everything or stored.exists() != counted_loads(athlete_id).exists()
                    or stored.exclude(model_version=FITNESS_SETTINGS.model_version()).exists())
        if outdated:
            mark_from(athlete_id, None)
            return True
        if FitnessRecomputeMark.objects.of(athlete_id).exists():
            queue_job(athlete_id)
            return True
    return False


def recompute_marked(athlete_id: int) -> FitnessRecompute:
    """The job's work: the rows from the athlete's mark on, and the mark cleared, in one transaction under
    the athlete's lock. Nothing to do when there is no mark (an earlier job did the work)."""
    with transaction.atomic():
        locks.lock_athlete(athlete_id)
        mark = FitnessRecomputeMark.objects.of(athlete_id).select_for_update().first()
        if mark is None:
            return FitnessRecompute()
        since = mark.since
        mark.delete()
        result = recompute_from(athlete_id, since)
    LOGGER.info("fitness rows of athlete %s: %s", athlete_id, result.line())
    return result


def recompute_from(athlete_id: int, since: date | None) -> FitnessRecompute:
    """Work the athlete's rows out again from the local day ``since`` on (None: the whole history). The caller
    holds the athlete's lock, in a transaction."""
    home = days.home_zone_of(athlete_id)
    records = load_records(athlete_id)
    stored = MetricSnapshot.objects.of(athlete_id)
    if not records:  # no workout with a load: no history, no rows
        removed, _ = stored.delete()
        return FitnessRecompute(done=True, full=True, removed=removed)
    record_days = [local_day(r.start, r.utc_offset_min, home) for r in records]
    first, last = min(record_days), max(record_days)
    plan = None if since is None else _continuation(athlete_id, records, home, since, first, last)
    if plan is None:
        run = run_model(daily_load(records, home, last), FITNESS_SETTINGS)
        removed, _ = stored.delete()
        return FitnessRecompute(done=True, full=True, written=_write(athlete_id, run), removed=removed)
    cut, later = plan
    removed, _ = stored.filter(date__gte=cut).delete()
    written = 0 if later is None else _write(athlete_id, later)
    return FitnessRecompute(done=True, full=False, written=written, removed=removed)


def _continuation(athlete_id: int, records: list[LoadRecord], home: tzinfo, since: date, first: date,
                  last: date) -> tuple[date, FitnessRun | None] | None:
    """Where a continued series starts (every row from that day on is replaced) and the run from there (None:
    no day is left to work out, only the rows after the last workout's day go). None: only a full run gives
    the right rows (engine README, "Working out again from a day")."""
    stored = MetricSnapshot.objects.of(athlete_id)
    stored_last = stored.aggregate(last=Max("date"))["last"]
    if stored_last is None or stored.exclude(model_version=FITNESS_SETTINGS.model_version()).exists():
        return None  # nothing stored, or rows of other settings or another engine version
    cut = min(since, stored_last + ONE_DAY, last + ONE_DAY)
    if cut <= first:
        return None  # a workout on or before the first day changed: the history may start on another day
    state = stored_state(athlete_id, cut - ONE_DAY)
    if state is None:
        return None  # the day before is not stored whole
    loaded = {record.family for record in records if record.points > 0}
    known = {family for family in (family_of(scope) for scope in state.values) if family is not None}
    if state.history_first_day != first or loaded != known:
        # The history starts on another day, or a sport got its first load or lost its last one. The engine
        # refuses the first case and a new sport, but would go on with a sport that has no load any more.
        return None
    if cut > last:
        return cut, None
    try:
        return cut, continue_model(state, daily_load(records, home, last, since=cut), FITNESS_SETTINGS)
    except EngineError:
        return None


def stored_state(athlete_id: int, day: date) -> ModelState | None:
    """The state of one stored day (fitness and fatigue of every scope): what a series goes on from. None:
    the day's rows are missing, incomplete or of mixed versions."""
    rows = MetricSnapshot.objects.of(athlete_id).filter(date=day, key__in=(KEY_FITNESS, KEY_FATIGUE))
    try:
        return state_from_rows([metric_row(row) for row in rows])
    except EngineError:
        return None


def metric_row(row: MetricSnapshot) -> MetricRow:
    """A stored row as the engine's ``MetricRow`` (column for column). Raises ``EngineError`` for a row the
    engine would never have made."""
    return MetricRow(row.date, row.scope, row.key, row.value, row.low, row.high, row.model_version,
                     row.explanation)


def _write(athlete_id: int, run: FitnessRun) -> int:
    """Insert the rows of ``run``, a year at a time, all with one ``computed_at``. Returns how many."""
    now = timezone.now()
    written = 0
    day = run.first_day
    while day <= run.last_day:
        until = min(day + timedelta(days=WRITE_DAYS - 1), run.last_day)
        batch = [MetricSnapshot(athlete_id=athlete_id, date=r.date, scope=r.scope, key=r.key, value=r.value,
                                low=r.low, high=r.high, model_version=r.model_version,
                                explanation=r.explanation, computed_at=now)
                 for r in rows_of(run, since=day, until=until)]
        MetricSnapshot.objects.of(athlete_id).bulk_create(batch, batch_size=2000)
        written += len(batch)
        day = until + ONE_DAY
    return written
