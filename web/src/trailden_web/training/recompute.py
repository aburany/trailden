"""Working derived rows out again.

- ``recompute_marked_load``: after a threshold changed. The load of every activity whose start is on or after
  the athlete's ``LoadRecomputeMark`` is worked out again from the stored streams (curves don't depend on
  thresholds), in parts, so a change he makes meanwhile gets the lock. Every sport: the swim and "other"
  heart rates are copies of the run and ride ones.
- ``recompute_stale``: after an engine version bump (or for everything, ``everything=True``). An activity
  whose own row, curves or load were made by another engine version is read again from its raw file:
  streams, activity and derived rows. So is one whose best efforts (stage A of the records, step 5c) are
  missing or of another engine version or other effort settings: an update fills in the rows of workouts
  stored before step 5c. And one whose route line is missing, of another engine version or other route
  settings, or made for another sport than its rows are worked out for (``routes``): an update fills in the
  routes of workouts stored before that step. A raw file that failed under another engine version (or with
  an internal error) is tried again, and one still waiting is processed. Then the fitness rows and the
  records: those made by other settings or another engine version are marked to be worked out again by their
  jobs (``fitness.mark_if_outdated``, ``records.mark_if_outdated``). Before those two, a load recompute that
  never ended (its mark is still there) is finished. Idempotent: run twice, the second run
  finds nothing to do.
- A workout without a file (importer part 2) has no raw file to read again: its rows (its load and stage-A
  row) are worked out again from its stored values when one is missing or of another engine version, and its
  own engine version is brought up (``stale_entered``, ``recompute_entered``). A threshold recompute works
  its load out again too (``processing.rederive``): no threshold counts there, so it comes out the same.

**A TCX file stored as failed** before the reader read past the white space before its declaration (part 2)
is read again by this same path: ``stale_raw_files`` takes every failed file of another engine version (the
release that ships the tolerant reader sets a new ``ENGINE_VERSION``: the update's ``recompute --defer``),
and with ``everything`` (``recompute --all``) every failed file whatever its version.

**A workout with several files** (the same recording from two sources: importer part 4a, ``training.merge``):
every one of its files is read again (``stale_raw_files``). The primary's reading writes the workout; another
file's writes only its own facts (``processing``). A file that is refused while another file of the workout
reads is marked failed and leaves the workout, the primary once the best-ranked file that reads has taken its
place (a ``reread`` job: ``merge_store``); the workout's only file refused changes nothing, as before, and
neither does a workout none of whose files reads, whichever is refused first (it keeps its primary).

**A version recompute that was cut off** (the worker killed halfway) leaves files it did not reach: processed
by the engine before. A workout with two files can then have all its rows of this engine (one file was read
and wrote them) and its other file not read, so nothing of the workout is stale. A plain recompute still
reads that file: ``stale_raw_files`` also takes **every processed file whose own engine version is not this
engine's**. (Seen with the engine that reads a pool swim's lengths, 0.1.2: of two files of one export that
tie, the one read first has a distance and its twin none yet, so it becomes the primary, and stayed it until
``recompute --all``.) In a run that ends this adds nothing: those files are already listed through their
workouts, and each file is read once.

**The merge's rereads and settles that never ran** (a job whose worker was killed, or that failed once:
Procrastinate retries nothing) are taken in both modes, so a plain recompute puts them right: a file the
engine read that is in no workout (it left a workout and its own was never made), a workout's primary by the
rule that is not stored as such, and files stored in one workout that the rule puts apart
(``merge_store.files_wanting_reading``; review of part 4a, M1 and S2).

**The watch's resting heart rate** of files read before the app took it (release v0.5.0) is read last,
from the kept files, and nothing else of them changes (``watch_values``): no engine version is bumped for it,
so no page's numbers are out of date meanwhile. So is what the page "Progress" needs of files read before it
(``progress.read_missing``); a file that both want is read once (``read_old_files``). Then its answers
(``progress.refresh``). In the worker that is a job of its own, in goes of a minute (``old_files``); the
command does it in one piece.

**The squares of the explored areas** (``explored``) come from the stored lines: a line without them is
never a reason to read its file again. In the worker that is a job of its own too.

Every load row these write or remove marks the athlete's fitness rows as stale from its day (``fitness``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import (
    explored,
    files,
    fitness,
    history,
    locks,
    merge_store,
    old_files,
    processing,
    progress,
    records,
    routes,
    watch_values,
)
from trailden_web.training.codes import RawFileStatus
from trailden_web.training.models import (
    Activity,
    ActivityLoad,
    ActivitySource,
    LoadRecomputeMark,
    RawFile,
    with_file,
)

LOGGER = logging.getLogger("trailden_web.training")

# How many activities a threshold recompute works out in one transaction: well under a second of the athlete's
# lock on the box this was measured on (1,696 workouts in 12 s), so his next change gets it in time.
LOAD_BATCH = 50
RECOMPUTE_TASK = "trailden.recompute"  # ``jobs.recompute_stale``


@dataclass
class Counts:
    """What a recompute did, in numbers only (safe to print and paste)."""

    activities: int = 0  # activities whose rows were worked out again
    retried: int = 0  # raw files without an activity that were read again
    failed: int = 0  # files refused or failing (nothing of theirs changed)
    errors: dict[str, int] = field(default_factory=dict)
    watch_values: int = 0  # files read once more for what the watch wrote into them
    progress: int = 0  # files read once more for the page "Progress"
    squares: int = 0  # stored lines whose squares were worked out (``explored``)
    left: int = 0  # files still to be read once more, for either

    def add_error(self, code: str) -> None:
        self.failed += 1
        self.errors[code] = self.errors.get(code, 0) + 1

    def line(self) -> str:
        errors = ", ".join(f"{code}={n}" for code, n in sorted(self.errors.items())) or "none"
        looked = "".join(f" {name}={count}" for name, count in (("watch_values", self.watch_values),
                                                                ("progress", self.progress),
                                                                ("squares", self.squares),
                                                                ("left", self.left)) if count)
        return (f"activities={self.activities} retried={self.retried} failed={self.failed} errors={errors}"
                f"{looked}")


def mark_from(athlete: Athlete, since: datetime) -> bool:
    """Note that the load must be worked out again from ``since`` on (the caller holds the athlete's lock).
    Returns whether a job must do it. If no activity is affected, nothing is noted, and only a mark that is
    there already asks for one: a job that failed leaves its mark and no waiting job."""
    mark = LoadRecomputeMark.objects.of(athlete).select_for_update().first()
    if not Activity.objects.of(athlete).filter(start_time__gte=since).exists():
        return mark is not None
    if mark is None:
        LoadRecomputeMark.objects.create(athlete=athlete, since=since)
    elif since < mark.since:
        mark.since = since
        mark.save(update_fields=["since"])
    return True


@dataclass
class LoadRecompute:
    """What a load recompute did: activities worked out again, and activities whose streams could not be read
    or whose load the engine refused (their load row was removed: it was made with thresholds that no longer
    hold, and the version recompute reads their raw file again, streams and all)."""

    done: int = 0
    unreadable: int = 0
    stopped: bool = False  # asked to stop between two parts: the mark is still there


def recompute_marked_load(athlete_id: int, *, stop: Callable[[], bool] = lambda: False) -> LoadRecompute:
    """Work out the load of the activities from the athlete's mark on, and clear the mark. Nothing to do when
    there is no mark (a later job did the work already).

    **In parts of ``LOAD_BATCH`` activities, oldest first, each in a transaction of its own** under the
    athlete's lock: five years take 10 seconds and more, and a change he makes meanwhile must not wait for
    all of it (it would be told "busy"). Each part moves the mark to the first activity it left. A change
    between two parts moves the mark back to its own ``valid_from`` when that is earlier (``mark_from``), and
    every part reads the thresholds anew: whatever is worked out with an older history is worked out again.
    The mark goes away with the last part, so until then the pages say that numbers are on their way, and a
    job that is cut off leaves it where it came to: the next one goes on from there (``lost_jobs``, and
    ``recompute_stale`` at every update). ``stop`` is asked between two parts."""
    result = LoadRecompute()
    while (part := _recompute_part(athlete_id)) is not None:
        result.done += part.done
        result.unreadable += part.unreadable
        if stop() and LoadRecomputeMark.objects.of(athlete_id).exists():
            result.stopped = True
            break
    LOGGER.info("load recomputed for %s activities (%s unreadable)", result.done, result.unreadable)
    return result


def _recompute_part(athlete_id: int) -> LoadRecompute | None:
    """The next part from the mark on (None: there is no mark). Activities that start at one instant stay
    together: the mark is an instant, so it can't stand between them."""
    with transaction.atomic():
        locks.lock_athlete(athlete_id)
        mark = LoadRecomputeMark.objects.of(athlete_id).select_for_update().first()
        if mark is None:
            return None
        since = mark.since
        starts = (Activity.objects.of(athlete_id).filter(start_time__gte=since).order_by("start_time")
                  .values_list("start_time", flat=True))
        part = list(starts[:LOAD_BATCH + 1])
        until = part[LOAD_BATCH] if len(part) > LOAD_BATCH else None
        if until is not None and until == part[0]:
            until = starts.filter(start_time__gt=until).first()
        if until is None:
            mark.delete()
        else:
            mark.since = until
            mark.save(update_fields=["since"])
        result = recompute_load_since(athlete_id, since, until=until)
        if result.unreadable:
            _defer_reading_again(athlete_id)
        return result


def _defer_reading_again(athlete_id: int) -> None:
    """Workouts lost their load because their streams could not be read: a job reads their raw files again
    (the version recompute, ``recompute_stale``). Saved with the part that lost them, so a worker that dies
    before the last part leaves no workout without a load and without a word. One waits at a time."""
    try:
        with transaction.atomic():
            app.configure_task(RECOMPUTE_TASK, allow_unknown=False,
                               queueing_lock=f"{RECOMPUTE_TASK}:unreadable:{athlete_id}").defer(
                athlete_id=athlete_id, everything=False)
    except AlreadyEnqueued:
        return


def recompute_load_since(athlete_id: int, since: datetime, *, until: datetime | None = None) -> LoadRecompute:
    """The load of every activity starting at or after ``since`` (and before ``until``, when given), from the
    stored streams. The caller holds the athlete's lock, in a transaction. An activity whose streams can't be
    read, or whose load can't be worked out, loses its (outdated) load row, so the version recompute picks it
    up; the others go on."""
    threshold_history = history.history_for(athlete_id)
    result = LoadRecompute()
    affected = Activity.objects.of(athlete_id).filter(start_time__gte=since).order_by("start_time", "id")
    if until is not None:
        affected = affected.filter(start_time__lt=until)
    for activity in affected:
        try:
            processing.rederive(activity, threshold_history, curves=False)
        except (files.StorageError, EngineError, processing.ProcessingRefused) as exc:
            LOGGER.warning("activity %s: load not recomputed: %s", activity.pk, exc.code)
            ActivityLoad.objects.of(athlete_id).filter(activity=activity).delete()
            # Its load is gone until the version recompute reads it again: the fitness rows count it no more.
            fitness.mark_workouts(athlete_id, [(activity.start_time, activity.utc_offset_min)])
            result.unreadable += 1
            continue
        result.done += 1
    return result


def _there_but_not(relation: str, field: str, value: str) -> Q:
    """A row of ``relation`` that is there, with another ``field`` than ``value`` (a negated filter alone
    would also match a missing row)."""
    return Q(**{f"{relation}__isnull": False}) & ~Q(**{f"{relation}__{field}": value})


def outdated_rows() -> Q:
    """The activities (a filter on ``Activity``) whose rows are there but out of date: read by another
    engine, or a row of another engine version or settings (curves, load, best efforts, route; the route also
    when made for another family than the one its rows are worked out for: ``routes.outdated_route``). The
    workout page says it (``activities_read.detail``); a missing row is ``missing_rows``."""
    return (~Q(engine_version=ENGINE_VERSION)
            | _there_but_not("curves", "engine_version", ENGINE_VERSION)
            | _there_but_not("load", "engine_version", ENGINE_VERSION)
            | _there_but_not("best_efforts", "engine_version", ENGINE_VERSION)
            | _there_but_not("best_efforts", "settings_version", records.EFFORT_SETTINGS.version())
            | routes.outdated_route())


def missing_rows() -> Q:
    """The activities whose curves, load, best efforts or route row is not there. A workout without a file has
    a load and a stage-A row only (``processing.derive_entered``): no curves and no route are ever missing
    there (``models.with_file``)."""
    return (Q(load__isnull=True) | Q(best_efforts__isnull=True)
            | (with_file() & (Q(curves__isnull=True) | Q(route__isnull=True))))


def stale_activity() -> Q:
    """The activities whose rows the version recompute works out again: a row missing, or out of date."""
    return missing_rows() | outdated_rows()


def stale_raw_files(athlete_id: int, *, everything: bool) -> list[int]:
    """The raw files to read again, oldest first."""
    activities = Activity.objects.of(athlete_id)
    if not everything:
        activities = activities.filter(stale_activity())
    from_activities = set(ActivitySource.objects.of(athlete_id).filter(activity__in=activities)
                          .values_list("raw_file_id", flat=True))
    failed = RawFile.objects.of(athlete_id).filter(status=RawFileStatus.FAILED.value,
                                                   stored_path__isnull=False)
    if not everything:
        failed = failed.filter(~Q(engine_version=ENGINE_VERSION) | Q(error_code=ErrorCode.INTERNAL.value))
    waiting = RawFile.objects.of(athlete_id).filter(status=RawFileStatus.WAITING.value)
    ids = from_activities | set(failed.values_list("id", flat=True))
    ids |= set(waiting.values_list("id", flat=True))
    if not everything:
        # Read by another engine, and its workout not stale (a version recompute was cut off before it came
        # to this file: the module text). With ``everything`` its workout lists it already.
        missed = RawFile.objects.of(athlete_id).filter(status=RawFileStatus.PROCESSED.value,
                                                       stored_path__isnull=False)
        ids |= set(missed.exclude(engine_version=ENGINE_VERSION).values_list("id", flat=True))
    # The merge's rereads and settles that never ran (``merge_store.files_wanting_reading``), in both modes:
    # a file the engine read that is in no workout (it left one), a primary by the rule not stored as such,
    # files in one workout that the rule puts apart.
    ids |= set(merge_store.files_wanting_reading(athlete_id))
    return sorted(ids)


def stale_entered(athlete_id: int, *, everything: bool) -> list[int]:
    """The workouts without a file whose rows the version recompute works out again, oldest first: every one
    with ``everything``, else those with a row missing or out of date (``stale_activity``: for them, the load,
    the stage-A row, or the activity's own engine version). They have no raw file to read again."""
    found = Activity.objects.of(athlete_id).filter(has_file=False)
    if not everything:
        found = found.filter(stale_activity())
    return list(found.order_by("start_time", "id").values_list("id", flat=True))


def recompute_entered(athlete_id: int, activity_id: int) -> bool:
    """The rows of one workout without a file worked out again from its stored values, and its engine version
    brought up to this one (its values are the source's, so nothing else of it changes). False: no such
    workout. Its own transaction, under the athlete's lock."""
    with transaction.atomic():
        locks.lock_athlete(athlete_id)
        activity = Activity.objects.of(athlete_id).select_for_update().filter(pk=activity_id,
                                                                              has_file=False).first()
        if activity is None:
            return False
        if activity.engine_version != ENGINE_VERSION:
            activity.engine_version = ENGINE_VERSION
            activity.updated_at = timezone.now()
            activity.save(update_fields=["engine_version", "updated_at"])
        processing.derive_entered(activity, processing.edit_of(activity))
    return True


@dataclass(frozen=True)
class OldFiles:
    """What one go at the old files did, in counts, and whether another one has something to do now."""

    progress: int
    watch_values: int
    errors: dict[str, int]
    left: int
    more: bool


def read_old_files(athlete_id: int, *, seconds: float | None = None,
                   stop: Callable[[], bool] = lambda: False) -> OldFiles:
    """One go at the files that are to be read once more (``old_files``): what the page "Progress" needs, then
    the watches' resting heart rates. A file that both want is read once."""
    go = old_files.Go(athlete_id, seconds=seconds, stop=stop)
    before = _headway(athlete_id)
    looked = progress.read_missing(athlete_id, go)
    values = looked.resting_hr + watch_values.read_missing(athlete_id, go)
    left = max(progress.unread(athlete_id).count(), watch_values.unread(athlete_id).count())
    more = _headway(athlete_id) < before and not go.disk_failed and old_files_due(athlete_id)
    return OldFiles(looked.workouts, values, dict(go.errors), left, more)


def _headway(athlete_id: int) -> int:
    """``old_files.headway`` of the files that either read still wants."""
    unread = ActivitySource.objects.of(athlete_id).filter(primary=True,
                                                          activity__in=progress.unread(athlete_id))
    return old_files.headway(RawFile.objects.of(athlete_id).filter(
        Q(pk__in=unread.values("raw_file")) | Q(pk__in=watch_values.unread(athlete_id))))


def old_files_due(athlete_id: int) -> bool:
    """Is there a file to be read once more that didn't fail a moment ago?"""
    return (progress.due(athlete_id).exists()
            or watch_values.unread(athlete_id).exclude(old_files.resting()).exists())


def recompute_stale(athlete_id: int, *, everything: bool = False, old: bool = True) -> Counts:
    """Read again the raw files of stale activities, and retry failed or waiting files. ``old``: also the
    files to be read once more (``read_old_files``) and the squares of stored lines (``explored.fill``), all
    in one piece; the worker's job leaves them to jobs of their own. Each file in a transaction of its own.
    Then the workouts without a file whose rows are stale (``stale_entered``): their rows again from their
    stored values, each in a transaction of its own."""
    counts = Counts()
    for raw_file_id in stale_raw_files(athlete_id, everything=everything):
        had_activity = ActivitySource.objects.of(athlete_id).filter(raw_file_id=raw_file_id).exists()
        try:
            outcome = processing.process_raw_file(athlete_id, raw_file_id, force=True)
        except processing.ProcessingRefused as refused:
            counts.add_error(refused.code)
            continue
        except Exception as exc:  # noqa: BLE001 (one file's failure stops no other: its class name only)
            LOGGER.error("recompute of raw file %s failed: %s", raw_file_id, type(exc).__name__)
            counts.add_error(ErrorCode.INTERNAL.value)
            continue
        if outcome.result == RawFileStatus.FAILED.value:
            counts.add_error(outcome.code)
        elif outcome.result == RawFileStatus.PROCESSED.value:
            if not had_activity:
                counts.retried += 1
            elif outcome.wrote_workout:  # another file of a workout wrote only its own facts: not counted
                counts.activities += 1
    for activity_id in stale_entered(athlete_id, everything=everything):
        try:
            done = recompute_entered(athlete_id, activity_id)
        except EngineError as exc:
            counts.add_error(exc.code.value)
            continue
        except Exception as exc:  # noqa: BLE001 (one workout's failure stops no other: its class name only)
            LOGGER.error("recompute of activity %s failed: %s", activity_id, type(exc).__name__)
            counts.add_error(ErrorCode.INTERNAL.value)
            continue
        counts.activities += done
    # A load recompute that failed, or was lost with its worker for good, left its mark: finished here.
    recompute_marked_load(athlete_id)
    # The fitness rows and the records: those of other settings or another engine version, or all with
    # ``everything``. The activities read again above marked them already.
    fitness.mark_if_outdated(athlete_id, everything=everything)
    records.mark_if_outdated(athlete_id, everything=everything)
    if old:
        counts.squares = explored.fill(athlete_id)  # the worker has a job of its own for it
    if old:  # last: it changes no number of another page, and takes a while the first time
        looked = read_old_files(athlete_id)
        counts.progress, counts.watch_values, counts.left = looked.progress, looked.watch_values, looked.left
        for code, times in looked.errors.items():
            counts.failed += times
            counts.errors[code] = counts.errors.get(code, 0) + times
    progress.refresh(athlete_id)
    LOGGER.info("recompute: %s", counts.line())
    return counts


def athletes_with_data() -> list[int]:
    """The athletes that have raw files or workouts (one without a file has no raw file): the ones a recompute
    of everybody looks at."""
    return sorted(set(RawFile.objects.values_list("athlete_id", flat=True).distinct())
                  | set(Activity.objects.values_list("athlete_id", flat=True).distinct()))
