"""The training app's background tasks. Thin: each one calls one function and turns a failure into a code.

Registered when Django starts (``TrainingConfig.ready`` imports this module), so the worker knows them. A
job's arguments are integer ids only: Procrastinate logs them, and a log must never hold a value from a file.

A failure no one expected (a full disk, a lost database) is logged with the error's class name only, never its
text (an ``OSError`` names a path, an ``IntegrityError`` quotes key values), and the job then fails with a
fixed text, so it is counted on the status page. A file the engine refuses is not a failed job: its raw file
is marked ``failed`` with the engine's code.
"""

from __future__ import annotations

import logging

from django.db import transaction
from procrastinate import JobContext
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued

from trailden_web import clock, lost_jobs
from trailden_web.training import (
    explored,
    fitness,
    freshness_read,
    garmin_sync_state,
    merge_store,
    old_files,
    processing,
    progress,
    recompute,
    records,
    withings_state,
)

LOGGER = logging.getLogger("trailden_web.training")

PROCESS_TASK = "trailden.process_raw_file"
REREAD_TASK = merge_store.REREAD_TASK
SETTLE_TASK = merge_store.SETTLE_TASK
RECOMPUTE_LOAD_TASK = "trailden.recompute_load"
RECOMPUTE_TASK = "trailden.recompute"
RECOMPUTE_FITNESS_TASK = fitness.RECOMPUTE_FITNESS_TASK
RECOMPUTE_RECORDS_TASK = records.RECOMPUTE_RECORDS_TASK
GARMIN_SYNC_TASK = "trailden.garmin_sync"
GARMIN_SYNC_NOW_TASK = garmin_sync_state.SYNC_NOW_TASK
WITHINGS_LOOK_TASK = "trailden.withings_look"
PROGRESS_LOOK_TASK = "trailden.progress_look"
READ_TASK = freshness_read.READ_TASK
FILL_TASK = freshness_read.FILL_TASK
# After everything else that waits: the pages are right without it.
READ_PRIORITY = min(fitness.FITNESS_PRIORITY, records.RECORDS_PRIORITY) - 1
# Before that one: some seconds, and the explored areas wait for it.
FILL_PRIORITY = READ_PRIORITY + 1
INTERNAL = "internal_error"


class JobFailed(Exception):
    """A job that failed. Its text is a fixed code: Procrastinate logs it with the traceback."""


@app.task(name=PROCESS_TASK, retry=lost_jobs.AGAIN)
def process_raw_file(athlete_id: int, raw_file_id: int) -> None:
    """Read one stored file and make its activity (see processing.process_raw_file)."""
    try:
        processing.process_raw_file(athlete_id, raw_file_id)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("process_raw_file failed: %s", type(exc).__name__)
        if not lost_jobs.cut_off():  # then it isn't the file's fault: the job runs again
            try:
                processing.record_internal_failure(athlete_id, raw_file_id, INTERNAL)
            except Exception as again:  # noqa: BLE001 (the database itself may be the problem)
                LOGGER.error("process_raw_file could not record the failure: %s", type(again).__name__)
        raise JobFailed(INTERNAL) from None


# A file that is lost with its worker each time ends as a file that failed, not as one that waits for ever.
lost_jobs.ON_GIVEN_UP[PROCESS_TASK] = lambda ids: processing.record_internal_failure(
    ids["athlete_id"], ids["raw_file_id"], INTERNAL)


@app.task(name=REREAD_TASK, retry=lost_jobs.AGAIN)
def reread_raw_file(athlete_id: int, raw_file_id: int) -> None:
    """The merge's rule (importer part 4a) says this file is to be read again: it left a workout it was
    joined to and makes its own, or it is its workout's primary now and the workout is written from it
    (``merge_store``). Nothing to do when neither holds any more (a later job did the work, or the change
    that asked for it was rolled back)."""
    try:
        if merge_store.wants_reading(athlete_id, raw_file_id):
            processing.process_raw_file(athlete_id, raw_file_id, force=True)
    except processing.ProcessingRefused as refused:
        LOGGER.info("reread of raw file %s refused: %s", raw_file_id, refused.code)  # nothing was changed
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("reread_raw_file failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None


@app.task(name=SETTLE_TASK, retry=lost_jobs.AGAIN)
def settle_raw_file(athlete_id: int, raw_file_id: int) -> None:
    """A stored file got one more source (a duplicate from another kind of import): the merge's rule is asked
    again for its group (``merge_store.settle``; no file is read here)."""
    try:
        merge_store.settle(athlete_id, raw_file_id)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("settle_raw_file failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None


@app.task(name=RECOMPUTE_LOAD_TASK, retry=lost_jobs.AGAIN)
def recompute_load(athlete_id: int) -> None:
    """After a threshold changed: the load from the athlete's mark on. A worker that is asked to stop, and
    waited its ``shutdown_graceful_timeout``, stops it between two parts: a new job goes on from the mark."""
    try:
        result = recompute.recompute_marked_load(athlete_id, stop=lost_jobs.asked_to_stop)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("recompute_load failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None
    if result.stopped:
        recompute_load.defer(athlete_id=athlete_id)


@app.task(name=RECOMPUTE_TASK, retry=lost_jobs.AGAIN)
def recompute_stale(athlete_id: int, everything: bool) -> None:
    """Rows of another engine version (or all, ``everything``) worked out again. Then a job works out the
    squares of the lines that have none (``fill_squares``), and one reads the old files that a new release
    needs something of (``read_old_files``)."""
    try:
        recompute.recompute_stale(athlete_id, everything=everything, old=False)
        if explored.unfilled(athlete_id).exists():
            _soon(FILL_TASK, athlete_id)
        if recompute.old_files_due(athlete_id):
            _soon(READ_TASK, athlete_id)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("recompute failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None


@app.task(name=READ_TASK, priority=READ_PRIORITY)
def read_old_files(athlete_id: int) -> None:
    """His old files read once more, for about a minute; when some are left, the same job again, behind what
    waits meanwhile. Files that fail are taken up by the look of the next hour (``old_files``)."""
    try:
        if recompute.read_old_files(athlete_id, seconds=old_files.GO_S, stop=lost_jobs.asked_to_stop).more:
            _soon(READ_TASK, athlete_id)
        else:
            progress.refresh(athlete_id)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("read_old_files failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None


@app.task(name=FILL_TASK, priority=FILL_PRIORITY)
def fill_squares(athlete_id: int) -> None:
    """The squares of stored lines that have none yet (``explored.fill``), for about a minute; when some are
    left, the same job again, behind what waits meanwhile. Only when it got somewhere, or it would never end:
    the look of the next hour tries again."""
    try:
        before = explored.unfilled(athlete_id).count()
        explored.fill(athlete_id, seconds=old_files.GO_S, stop=lost_jobs.asked_to_stop)
        if 0 < explored.unfilled(athlete_id).count() < before:
            _soon(FILL_TASK, athlete_id)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("fill_squares failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None


def _soon(task: str, athlete_id: int) -> None:
    """One such job waits per athlete, at most."""
    try:
        with transaction.atomic():
            app.configure_task(task, queueing_lock=f"{task}:{athlete_id}").defer(athlete_id=athlete_id)
    except AlreadyEnqueued:
        return


@app.task(name=RECOMPUTE_FITNESS_TASK, priority=fitness.FITNESS_PRIORITY, retry=lost_jobs.AGAIN)
def recompute_fitness(athlete_id: int) -> None:
    """After a load or a workout's day changed: the fitness rows from the athlete's mark on. At most one waits
    per athlete (``fitness.queue_job``), and it runs after the files that wait to be processed."""
    try:
        fitness.recompute_marked(athlete_id)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("recompute_fitness failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None
    # Every change of a workout saves this job: the moment to look at what the page "Progress" says too. A
    # failure there is not this job's: the look of every hour (``progress_look``) tries again.
    try:
        progress.refresh(athlete_id)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("progress after fitness failed: %s", type(exc).__name__)
        if lost_jobs.cut_off():
            raise JobFailed(INTERNAL) from None


@app.task(name=RECOMPUTE_RECORDS_TASK, priority=records.RECORDS_PRIORITY, retry=lost_jobs.AGAIN)
def recompute_records(athlete_id: int) -> None:
    """After a stage-A row was written or removed, a day moved, or a setting or the engine version changed:
    the athlete's records, from every stored stage-A row. At most one waits per athlete
    (``records.queue_job``), and it runs after the files that wait to be processed."""
    try:
        records.recompute_marked(athlete_id)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("recompute_records failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None


# The jobs of every five minutes do what one of these left undone, and both parts say themselves how it goes.
# The look at the progress answers comes every hour and saves the jobs that read the old files and fill the
# squares; the page and Status say when the answers don't come.
lost_jobs.COMES_AGAIN.update((GARMIN_SYNC_TASK, GARMIN_SYNC_NOW_TASK, WITHINGS_LOOK_TASK,
                              withings_state.FETCH_TASK, PROGRESS_LOOK_TASK, READ_TASK, FILL_TASK))


@app.periodic(cron="7 * * * *")
@app.task(name=PROGRESS_LOOK_TASK, queueing_lock=PROGRESS_LOOK_TASK, priority=fitness.FITNESS_PRIORITY)
def progress_look(timestamp: int) -> None:
    """Every hour: are the answers of the page "Progress" of this Monday and of these workouts
    (``progress.refresh``), and are there old files left to read, or lines without their squares? Mostly all
    is there: a few small queries. ``timestamp`` is the scheduled time."""
    failed = False
    for athlete_id in recompute.athletes_with_data():
        try:
            if explored.unfilled(athlete_id).exists():
                _soon(FILL_TASK, athlete_id)
            if recompute.old_files_due(athlete_id):
                _soon(READ_TASK, athlete_id)
            progress.refresh(athlete_id)
        except Exception as exc:  # noqa: BLE001 (one athlete's failure stops no other: its class name only)
            LOGGER.error("progress_look failed: %s", type(exc).__name__)
            if lost_jobs.cut_off():
                raise JobFailed(INTERNAL) from None
            failed = True
    if failed:
        raise JobFailed(INTERNAL)


@app.periodic(cron="*/5 * * * *")
@app.task(name=GARMIN_SYNC_TASK, queueing_lock=GARMIN_SYNC_TASK, pass_context=True)
def garmin_sync(context: JobContext, timestamp: int) -> None:
    """Every five minutes: does a Garmin sync have to run (``garmin_sync``)? Mostly not: a few small queries.
    Garmin itself is asked once an hour. ``timestamp`` is the scheduled time."""
    # Here, not at the top: only the worker loads the Garmin client, never the web process.
    from trailden_web.training import garmin_sync as sync

    try:
        sync.run_all(context.should_abort)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("garmin_sync failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None


@app.task(name=GARMIN_SYNC_NOW_TASK, pass_context=True)
def garmin_sync_now(context: JobContext, athlete_id: int) -> None:
    """The sync was turned on, or "Sync now" was pressed (``garmin_sync_state``)."""
    from trailden_web.training import garmin_sync as sync

    try:
        sync.run(athlete_id, context.should_abort)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("garmin_sync_now failed: %s", type(exc).__name__)
        raise JobFailed(INTERNAL) from None


@app.periodic(cron="*/5 * * * *")
@app.task(name=WITHINGS_LOOK_TASK, queueing_lock=WITHINGS_LOOK_TASK, pass_context=True)
def withings_look(context: JobContext, timestamp: int) -> None:
    """Every five minutes: fetch the weights and nights of every connection that is due (``withings_sync``).
    Before that, delete a login's file or nights that belong to none, and seal what an older release left in
    the clear."""
    from trailden_web.training import sealing, sleep, withings_sync  # the client is loaded when it is used

    failed = False
    for tidy, trouble in ((withings_state.forget_strays, "a login without a connection stays"),
                          (withings_state.seal_logins, "a login stays in the clear"),
                          (sealing.move_all_clear, "weights stay in the clear"),
                          (sleep.forget_strays, "nights of an account that is gone stay")):
        try:
            tidy()
        except Exception as exc:  # noqa: BLE001 (class name only)
            LOGGER.error("withings: %s: %s", trouble, type(exc).__name__)
            failed = True
    for athlete_id in withings_sync.due(clock.now()):
        if context.should_abort():
            return
        failed = not _withings(context, athlete_id) or failed
    if failed:
        raise JobFailed(INTERNAL)


@app.task(name=withings_state.FETCH_TASK, pass_context=True)
def withings_fetch(context: JobContext, athlete_id: int) -> None:
    """He pressed "Fetch now", or just connected."""
    if not _withings(context, athlete_id):
        raise JobFailed(INTERNAL)


def _withings(context: JobContext, athlete_id: int) -> bool:
    """False: a failure no one expected. (One Withings gave is a result, not a failed job.)"""
    from trailden_web.training import withings_sync

    try:
        withings_sync.run(athlete_id, context.should_abort)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("withings fetch failed: %s", type(exc).__name__)
        return False
    return True
