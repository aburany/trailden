"""Best efforts and records in the database (step 5c): stage A stored per activity, stage B kept up to date.

The maths is the engine's (``trailden_engine.records``, engine README "Best efforts, records, streaks and
totals"); this module stores its results. What the pages read is ``records_read``.

**Stage A** (``store_efforts``): where the curves are written (``processing.derive``), the activity's
``efforts_of`` runs on the same prepared activity and curves (after the sport override), and its result is
stored in ``BestEffort``, one row per activity. A threshold recompute (``derive(..., curves=False)``) leaves
it: the efforts don't depend on thresholds. A row of another engine version or other ``EffortSettings`` is
stale, and so is a missing one: the version recompute (``recompute.stale_raw_files``) reads those again,
so the update's ``recompute --defer`` fills in the rows of workouts stored before this step. When the engine
refuses the efforts of one activity (it never should), the activity keeps its curves and load, has no row,
and is tried again by every version recompute (our choice: a bug in the records must not lose a workout).

A workout without a file (importer part 2) has a stage-A row too (``store_entered``): its totals only, no
effort, which the streaks and the totals read; stage B leaves it out (no records: Ákos, 8 Dec).

**Stage B** (``recompute``): the athlete's records (``records_of`` over every stored stage-A row) kept in
``Achievement``, one row per key. Our choices:

- **A full pass every time**: 0.14 s for ten years in the engine. The pass reads every stored row and writes
  only what changed: a key found for the first time is inserted, a key whose values moved is updated, a key no
  longer made is **retired** (``retired_at``), never deleted, and one that is made again comes back in place.
  So ``found_at`` is the first time a key was ever found, and a pass with nothing changed writes nothing.
- **"New" is decided once**, when a key is first found (``announced``): it is new when it was found within
  ``FRESH_WITHIN`` (7 days, a guess) of its activity's start (``is_fresh``). A file synced the day after the
  workout announces its records; a year of old history imported at once announces none of them, nor does a
  key that appears because an older import, a deletion, a sport override, a home-zone change or a new setting
  moved an old activity up. A key that was retired and comes back is never announced again.
- **Mixed versions** (while a version recompute works through the files): every stored row is used, whatever
  its version. The keys don't depend on a version, so an entry stays under its key and only its values move;
  and a row that the new engine refuses to make again (its file can no longer be read) keeps counting with its
  old numbers, instead of the records waiting for it forever. The worker runs one job at a time and the
  records job after the others (its priority), so the records of a version recompute are normally worked out
  once, when every file was read again.

**Up to date**: every change that can move the records marks the athlete's records as stale
(``RecordsRecomputeMark``, one row per athlete; it holds nothing) and saves the job
``trailden.recompute_records(athlete_id)``, unless one is waiting already (as the fitness job, step 5b):

- a stage-A row written (``processing.derive``: a new file, a version recompute, an edit's sport override);
- a stage-A row removed, which is also how an activity's deletion shows here (a ``post_delete`` receiver on
  ``BestEffort``, connected in ``TrainingConfig.ready``; Django sends it for a cascade too, inside the
  deletion's transaction);
- a home-zone change that moves the day of a stored row (``days.set_home_zone``: an entry stores its day);
- entries of other ``RecordSettings`` or another engine version, or rows of a step before this one, found by
  ``mark_if_outdated``, which the version recompute (every update) runs;
- his "Leave out" coming in or going out (``processing.set_records_choice``, swim records fix part 2): a
  workout he left out is in no record (``ranked_rows``);
- "Not training" switched on or off (``processing.set_not_training``): the same.

The job's priority is under every other job's (as the fitness job's), so an import of a year ends with one
pass. It takes the athlete's lock, reads and deletes the mark, and runs the pass, in one transaction. Only
counts are logged. An unexpected failure is logged by its class name, and the mark stays for the next change
or the next update. No key, value, day or offset goes into a log line, an error or a job's arguments.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any

from django.db import connection, transaction
from django.db.models import QuerySet
from django.utils import timezone
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued

from trailden_engine.days import local_day
from trailden_engine.errors import EngineError
from trailden_engine.load import ActivityCurves, PreparedActivity
from trailden_engine.model import Activity as EngineActivity
from trailden_engine.records import (
    ActivityEfforts,
    EffortSettings,
    HistoryItem,
    RecordEntry,
    RecordSettings,
    StreakSettings,
    efforts_of,
    records_of,
)
from trailden_engine.version import ENGINE_VERSION
from trailden_web.training import days, locks
from trailden_web.training.codes import RECORDS_LEFT_OUT
from trailden_web.training.models import (
    Achievement,
    Activity,
    BestEffort,
    RecordsRecomputeMark,
    is_training,
)

LOGGER = logging.getLogger("trailden_web.training")

# The engine's defaults (named in the plan or its guesses). There is no profile to change them yet. Another
# setting gives another settings version: stage A is then read again by the version recompute, and stage B is
# worked out again (``mark_if_outdated``).
EFFORT_SETTINGS = EffortSettings()
RECORD_SETTINGS = RecordSettings()
STREAK_SETTINGS = StreakSettings()

RECOMPUTE_RECORDS_TASK = "trailden.recompute_records"
# Under every other job's priority (0), as the fitness job's: the worker first processes the files that wait.
RECORDS_PRIORITY = -1
# A key found within this of its activity's start is a "new" entry for the pages (a guess).
FRESH_WITHIN = timedelta(days=7)

# The fields of an Achievement that a pass may change (``keep``): the engine's entry, and the retirement.
UPDATED_FIELDS: tuple[str, ...] = (
    "activity", "family", "effort", "period", "start", "day", "value", "race_s", "score", "rank_at_time",
    "rank_now", "engine_version", "settings_version", "retired_at", "updated_at")


def clock() -> datetime:
    """Now. The tests set it, to say when a key was found."""
    return timezone.now()


def is_fresh(found_at: datetime, start: datetime) -> bool:
    """A key found at ``found_at`` for an activity that started at ``start`` is a "new" entry."""
    return found_at - start <= FRESH_WITHIN


@dataclass(frozen=True)
class RecordsRecompute:
    """What a records pass did, in counts only (safe to log)."""

    done: bool = False  # False: there was no mark, nothing to do
    entries: int = 0  # the entries the pass made
    found: int = 0  # keys found for the first time
    changed: int = 0  # stored keys whose values moved (a retired one that came back counts here too)
    retired: int = 0  # stored keys no longer made
    announced: int = 0  # of the keys found for the first time, those that are "new"

    def line(self) -> str:
        if not self.done:
            return "nothing to do"
        return (f"entries={self.entries} found={self.found} changed={self.changed} retired={self.retired} "
                f"announced={self.announced}")


# ------------------------------------------------------------------ stage A


def effort_columns(found: ActivityEfforts) -> dict[str, Any]:
    """The columns of a ``BestEffort`` row for a stage-A result."""
    return {"family": found.family, "start": found.start, "utc_offset_min": found.utc_offset_min,
            "distance_m": found.distance_m, "moving_s": int(found.moving_s), "climb_m": found.climb_m,
            "data": found.to_dict(), "engine_version": found.engine_version,
            "settings_version": found.settings_version}


def store_efforts(activity: Activity, engine: EngineActivity, prepared: PreparedActivity,
                  curves: ActivityCurves, now: datetime) -> None:
    """Stage A of one activity, from the prepared activity and the curves ``processing.derive`` just made
    (the sport override applied). The caller holds the athlete's lock, in a transaction, and marks the
    records (``mark_stale``)."""
    try:
        found = efforts_of(engine, EFFORT_SETTINGS, prepared=prepared, curves=curves)
    except EngineError as exc:
        # The activity keeps its curves and load. Its old row (another sport, another version) is gone: it
        # would rank the activity as it was. The version recompute tries again (a missing row is stale).
        LOGGER.warning("activity %s: best efforts not worked out: %s", activity.pk, exc.code.value)
        BestEffort.objects.of(activity.athlete_id).filter(activity=activity).delete()
        return
    BestEffort.objects.update_or_create(athlete_id=activity.athlete_id, activity=activity,
                                        defaults={**effort_columns(found), "computed_at": now})


def store_entered(activity: Activity, family: str, seconds: int, now: datetime) -> None:
    """The stage-A row of a workout without a file (importer part 2): its totals only, no effort (it has no
    samples): its start, family (the override counts), training seconds, distance and climbing, as the
    source's list gives them. The streaks and the totals read it as they read any row (``records_read``);
    **the records never do** (``stored_items`` leaves it out: Ákos, 8 Dec), so writing it marks nothing. The
    caller holds the athlete's lock, in a transaction."""
    found = ActivityEfforts(
        start=activity.start_time, utc_offset_min=activity.utc_offset_min, family=family,
        indoor=activity.indoor, cut=None, gpx_altitude=False, distance_source=activity.distance_source,
        distance_m=activity.distance_m, moving_s=seconds, climb_m=activity.ascent_m, efforts=(),
        engine_version=ENGINE_VERSION, settings_version=EFFORT_SETTINGS.version())
    BestEffort.objects.update_or_create(athlete_id=activity.athlete_id, activity=activity,
                                        defaults={**effort_columns(found), "computed_at": now})


# ------------------------------------------------------------------ the mark and the job


def queue_job(athlete_id: int) -> bool:
    """Save the records job of the athlete, unless one is waiting already (Procrastinate's queueing lock): as
    ``fitness.queue_job``. True: a new job was saved."""
    lock = f"{RECOMPUTE_RECORDS_TASK}:{athlete_id}"
    if app.job_manager.list_jobs(queueing_lock=lock, status="todo"):
        return False  # most calls of an import end here
    try:
        # A savepoint: a job saved by another transaction in the meantime is refused by the queueing lock,
        # which is a unique violation that would otherwise end the caller's transaction.
        with transaction.atomic():
            app.configure_task(RECOMPUTE_RECORDS_TASK, allow_unknown=False, queueing_lock=lock).defer(
                athlete_id=athlete_id)
    except AlreadyEnqueued:
        return False
    return True


def mark_stale(athlete_id: int) -> None:
    """The athlete's records must be worked out again. Call it in the transaction that made the change: the
    mark is committed with it, and the job is saved for it. It takes the athlete's lock (callers that write
    derived rows hold it already)."""
    if not connection.in_atomic_block:
        raise RuntimeError("mark_stale needs a transaction")
    locks.lock_athlete(athlete_id)
    RecordsRecomputeMark.objects.get_or_create(athlete_id=athlete_id)
    # Also when the mark was there already: a job that failed left its mark and no waiting job.
    queue_job(athlete_id)


def best_effort_removed(sender: type[BestEffort], instance: BestEffort, **kwargs: object) -> None:
    """``post_delete`` of a ``BestEffort`` row: removed on its own, or with its activity (a cascade). Django
    sends it inside the deletion's transaction."""
    mark_stale(instance.athlete_id)


def mark_if_days_move(athlete_id: int, old: tzinfo, new: tzinfo) -> bool:
    """After a home-zone change: mark the records when the local day of a stored stage-A row moves (an entry
    stores its day, and a day can cross New Year). Only the rows the records read (``ranked_rows``: not one
    without a file, not one he left out). True: marked. The caller holds the athlete's lock."""
    rows = ranked_rows(athlete_id).values_list("start", "utc_offset_min")
    if any(local_day(start, offset, old) != local_day(start, offset, new) for start, offset in rows):
        mark_stale(athlete_id)
        return True
    return False


def mark_if_outdated(athlete_id: int, *, everything: bool = False) -> bool:
    """For the version recompute, which every update runs. Marks the records when entries were made by
    other ``RecordSettings`` or another engine version, when there are stage-A rows but no entries were ever
    stored, or entries but no stage-A rows, or when ``everything`` is asked for. A mark that a failed job left
    gets its job again. True: a job is waiting."""
    with transaction.atomic():
        locks.lock_athlete(athlete_id)
        current = Achievement.objects.of(athlete_id).filter(retired_at__isnull=True)
        # Only the rows the records read: a workout without a file has a row, and never an entry; nor has a
        # workout he left out of the records or marked as no training.
        has_rows = ranked_rows(athlete_id).exists()
        outdated = (everything
                    or (has_rows and not Achievement.objects.of(athlete_id).exists())
                    or (not has_rows and current.exists())
                    or current.exclude(engine_version=ENGINE_VERSION).exists()
                    or current.exclude(settings_version=RECORD_SETTINGS.version()).exists())
        if outdated:
            mark_stale(athlete_id)
            return True
        if RecordsRecomputeMark.objects.of(athlete_id).exists():
            queue_job(athlete_id)
            return True
    return False


def recompute_marked(athlete_id: int) -> RecordsRecompute:
    """The job's work: the pass and the mark cleared, in one transaction under the athlete's lock. Nothing to
    do when there is no mark (an earlier job did the work)."""
    with transaction.atomic():
        locks.lock_athlete(athlete_id)
        mark = RecordsRecomputeMark.objects.of(athlete_id).select_for_update().first()
        if mark is None:
            return RecordsRecompute()
        mark.delete()
        result = recompute(athlete_id)
    LOGGER.info("records of athlete %s: %s", athlete_id, result.line())
    return result


# ------------------------------------------------------------------ stage B


def ranked_rows(athlete_id: int) -> QuerySet[BestEffort]:
    """The stored stage-A rows the records are worked out from (``stored_items``): **a workout without a file
    is left out** (Ákos, 8 Dec: no records): its row holds its totals only, for the streaks and the totals
    (``store_entered``); and **so is a workout he left out of the records** ("Leave out", swim records fix
    part 2: ``ActivityEdit.records_choice``), from every record, "longest" included. Its row stays for the
    totals, the streaks and its own page. A workout that is no training is in no record either
    (``is_training``).

    ``exclude``, never a filter on the word: most workouts have no edit row, and a filter through the reverse
    one-to-one would drop them all."""
    return (BestEffort.objects.of(athlete_id).filter(is_training("activity__"), activity__has_file=True)
            .exclude(activity__edit__records_choice=RECORDS_LEFT_OUT))


def stored_items(athlete_id: int) -> list[HistoryItem]:
    """Every stored stage-A row the records are worked out from (``ranked_rows``) as the engine's
    ``HistoryItem`` (the activity's id as ``ref``), whatever its version (see the module's text). No points:
    the records don't read them."""
    rows = ranked_rows(athlete_id).order_by("activity_id").values_list("activity_id", "data")
    return [HistoryItem(ref, ActivityEfforts.from_dict(data)) for ref, data in rows]


def recompute(athlete_id: int, *, now: datetime | None = None) -> RecordsRecompute:
    """The records of the athlete's whole history, kept by key (see the module's text). The caller holds the
    athlete's lock, in a transaction."""
    entries = records_of(stored_items(athlete_id), days.home_zone_of(athlete_id), RECORD_SETTINGS)
    return keep(athlete_id, entries, clock() if now is None else now)


def _columns(entry: RecordEntry) -> dict[str, Any]:
    return {"activity_id": entry.ref, "family": entry.family, "effort": entry.effort, "period": entry.period,
            "start": entry.start, "day": entry.day, "value": entry.value, "race_s": entry.race_s,
            "score": entry.score, "rank_at_time": entry.rank_at_time, "rank_now": entry.rank_now,
            "engine_version": entry.engine_version, "settings_version": entry.settings_version}


def keep(athlete_id: int, entries: Sequence[RecordEntry], now: datetime) -> RecordsRecompute:
    """Store a pass's entries by key: insert the new keys, update the ones whose values moved (and bring back
    a retired one), retire the ones no longer made. A key's ``found_at`` and ``announced`` never change."""
    stored = {row.key: row for row in Achievement.objects.of(athlete_id)}
    made: set[str] = set()
    new: list[Achievement] = []
    changed: list[Achievement] = []
    for entry in entries:
        made.add(entry.key)
        values = _columns(entry)
        row = stored.get(entry.key)
        if row is None:
            new.append(Achievement(athlete_id=athlete_id, key=entry.key, found_at=now,
                                   announced=is_fresh(now, entry.start), retired_at=None, updated_at=now,
                                   **values))
            continue
        if row.retired_at is None and all(getattr(row, name) == value for name, value in values.items()):
            continue
        for name, value in values.items():
            setattr(row, name, value)
        row.retired_at = None
        row.updated_at = now
        changed.append(row)
    retired = [row for key, row in stored.items() if key not in made and row.retired_at is None]
    for row in retired:
        row.retired_at = now
        row.updated_at = now
    rows = Achievement.objects.of(athlete_id)
    rows.bulk_create(new, batch_size=2000)
    rows.bulk_update(changed + retired, list(UPDATED_FIELDS), batch_size=1000)
    return RecordsRecompute(done=True, entries=len(entries), found=len(new), changed=len(changed),
                            retired=len(retired), announced=sum(1 for row in new if row.announced))
