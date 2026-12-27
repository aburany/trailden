"""Processing a stored file, and the rows derived from an activity (its curves and its load).

``process_raw_file`` is what the job runs: read the kept file with the engine, write its streams, create or
update the activity and its source, then the curves and the load, in one transaction. A file the engine
refuses is marked ``failed`` with the ``EngineError`` code, and gets no activity.

The derived rows are always worked out from the stored activity and its streams (``rebuilt``), the same way
a recompute does: so the first result and every later one come from the same inputs. The athlete's own values
(``ActivityEdit``) count here: a sport override changes the family (and so the curves and the method), and the
RPE scores a strength session.

Every load row written here marks the athlete's fitness rows as stale from the workout's local day
(``fitness.mark_workouts``), in the same transaction; a workout whose day moved when its file was read again
marks its old day too. With the curves, the activity's best efforts (stage A of the records, step 5c) are
written too, and the athlete's records are marked as stale (``records``); its route line (``routes``); and
what it says about his level (``progress``).

**The same recording from two sources** (importer part 4a, ``training.merge``, ``merge_store``): a workout
can have several files (``ActivitySource``), one of them its **primary**. The join is made here, where the
file's identity is known: once the file is read and its own facts are stored (``RawFile``: the FIT file_id,
its start, time, family, distance and sample count), the athlete's lock is taken, **before** the file's twins
are looked up (two twins processed at once are then placed one after the other: the file lock is per sha256
and would let both find no twin), and ``merge_store.place`` asks the rule over the whole group as stored
now. The primary's processing writes the workout: the same row, rewritten when the primary changes (so the
athlete's edit stays), its values and ``streams_path`` the new primary's, the old and the new day marked
for the fitness rows. A file that is not the primary, read the first time or by a recompute, writes only its
own facts, never the workout, and no streams file. The same workout twice in one export (part 4b) is joined
the same way. No workout is deleted here; ``merge_store`` deletes one row when two workouts that exist are
one by the rule (never one that carries the athlete's edit).

**His word on a workout's records** (swim records fix, part 2: ``set_records_choice``) is his edit too, apart
from the form's three: "It's fine" or "Leave out". Setting it works nothing out again: "Leave out" coming in
or going out only marks the records (``records``), and the form's edit leaves it as it is.

**"Not training"** (``set_not_training``) is his edit too, and works as cheaply: the workout's rows are kept
as they are and left out where numbers are made (``models.is_training``), so switching it on or off only marks
the fitness rows from the workout's day and the records.

**A workout without a file** (importer part 2, ``training.entered``) has no streams to read: its rows are its
stage-A row (its totals only, which the records leave out) and its load, from its duration and a rating
(``derive_entered``, the engine's ``load_from_duration``). ``rederive``, and so an edit and a threshold
recompute, work them out the same way; nothing that needs streams is asked of it.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

import numpy as np
from django.db import transaction
from django.utils import timezone

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.load import (
    LoadPolicy,
    LoadSettings,
    ThresholdHistory,
    compute_load,
    curves_of,
    load_from_duration,
    prepare_activity,
    thresholds_at,
)
from trailden_engine.loading import MAX_INPUT_BYTES
from trailden_engine.model import Activity as EngineActivity
from trailden_engine.model import (
    DeviceTotals,
    FileIdentity,
    PauseSource,
    RawTrack,
    SourceFormat,
    Streams1Hz,
    Summary,
)
from trailden_engine.pipeline import read_activity
from trailden_engine.version import ENGINE_VERSION
from trailden_web.training import (
    batches,
    files,
    fitness,
    history,
    locks,
    merge_store,
    progress,
    records,
    routes,
    streams,
)
from trailden_web.training.codes import (
    FIRST_YEAR,
    LAST_YEAR,
    RECORDS_AS_THEY_ARE,
    RECORDS_CHOICES,
    RECORDS_LEFT_OUT,
    SOURCE_FIELDS,
    TIER_ALONE,
    ConnectionKind,
    RawFileStatus,
    StoreError,
)
from trailden_web.training.models import (
    Activity,
    ActivityCurves,
    ActivityEdit,
    ActivityLoad,
    ActivitySource,
    RawFile,
    SourceRecord,
)

LOGGER = logging.getLogger("trailden_web.training")

# Which method counts for the points is an open question (engine README): until a profile can say so, every
# load uses the engine's defaults, the cascade. Our choice for this step.
LOAD_SETTINGS = LoadSettings()
LOAD_POLICY = LoadPolicy()
# A file is refused for these (besides any EngineError): it is gone, or it is no longer the file of its row.
REFUSALS = frozenset({StoreError.RAW_FILE_MISSING.value, StoreError.RAW_FILE_CHANGED.value})
# Asked for something only a workout from a file has (its raw file, its streams): never asked by this app's
# own paths, which tell the two apart (``rederive``).
NO_FILE = "no_file"


class ProcessingRefused(Exception):
    """Re-reading the file of an activity that exists failed: nothing was changed. Only a fixed code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Outcome:
    """What processing one raw file did: ``processed``, ``failed`` (``code`` says why), ``unchanged`` (it
    was processed by this engine version already), or ``not_found`` (no such file for this athlete).
    ``wrote_workout``: a processed file that is its workout's primary wrote the workout; False for one that
    is another file of a workout (the merge: it wrote only its own facts)."""

    result: str
    code: str = ""
    wrote_workout: bool = False


def _finite(value: float | None) -> float | None:
    return None if value is None or not math.isfinite(value) else float(value)


def activity_values(engine: EngineActivity, streams_path: str) -> dict[str, Any]:
    """The columns of an Activity row, from the engine's activity."""
    s = engine.summary
    return {
        "start_time": s.start_time, "sport": engine.sport, "sub_sport": engine.sub_sport,
        "family": engine.sport_family, "indoor": engine.indoor, "elapsed_s": float(s.elapsed_s),
        "timer_s": float(s.timer_s), "distance_m": _finite(s.distance_m),
        "distance_source": s.distance_source,
        "ascent_m": _finite(s.ascent_m), "descent_m": _finite(s.descent_m),
        "avg_speed_mps": _finite(s.avg_speed_mps), "avg_heart_rate": _finite(s.avg_heart_rate),
        "max_heart_rate": _finite(s.max_heart_rate), "avg_power": _finite(s.avg_power),
        "max_power": _finite(s.max_power), "avg_cadence": _finite(s.avg_cadence), "has_gps": s.has_gps,
        "sample_count": int(s.sample_count), "streams_path": streams_path,
        "engine_version": engine.engine_version,
        # Read again from the file by every version recompute; a threshold recompute never touches it.
        "utc_offset_min": engine.utc_offset_min,
    }


def rebuilt(activity: Activity, raw: RawFile, stream_data: Streams1Hz) -> EngineActivity:
    """The engine's activity, from the stored row and its streams: all the load code reads.

    The load code reads the streams, the sport family, whether it was indoors, the format (GPX altitude) and
    the start. The raw track is not kept (the streams are made from it), so an empty one stands in."""
    if not activity.has_file or activity.elapsed_s is None or activity.timer_s is None:
        raise ProcessingRefused(NO_FILE)  # a workout without a file has no streams (the constraint's rule)
    summary = Summary(
        start_time=activity.start_time, elapsed_s=activity.elapsed_s, timer_s=activity.timer_s,
        distance_m=activity.distance_m, distance_source=activity.distance_source, ascent_m=activity.ascent_m,
        descent_m=activity.descent_m, avg_speed_mps=activity.avg_speed_mps,
        avg_heart_rate=activity.avg_heart_rate, max_heart_rate=activity.max_heart_rate,
        avg_power=activity.avg_power, max_power=activity.max_power, avg_cadence=activity.avg_cadence,
        has_gps=activity.has_gps, sample_count=activity.sample_count)
    track = RawTrack(t=np.zeros(0), channels={}, active=(), pause_source=PauseSource.NONE)
    identity = FileIdentity(sha256=raw.sha256, format=SourceFormat(raw.format), was_gzipped=raw.gzipped)
    return EngineActivity(
        identity=identity, sport=activity.sport, sub_sport=activity.sub_sport, sport_family=activity.family,
        indoor=activity.indoor, track=track, streams=stream_data, summary=summary,
        device_totals=DeviceTotals(), engine_version=activity.engine_version,
        utc_offset_min=activity.utc_offset_min)


def edit_of(activity: Activity) -> ActivityEdit | None:
    return ActivityEdit.objects.of(activity.athlete_id).filter(activity=activity).first()


def worked_out_as(engine: EngineActivity, edit: ActivityEdit | None) -> EngineActivity:
    """The engine's activity as its derived rows are worked out: with the athlete's sport override, if any
    (the cleaning, the curves and the load depend on the family). The chart reader does the same."""
    if edit is not None and edit.sport_override:
        return replace(engine, sport_family=edit.sport_override)
    return engine


def derive(activity: Activity, raw: RawFile, engine: EngineActivity, threshold_history: ThresholdHistory,
           edit: ActivityEdit | None, *, curves: bool = True) -> None:
    """Write the activity's curves, best efforts, route line and progress row (unless ``curves`` is False: a
    threshold recompute, which changes none of them) and its load, and mark the athlete's fitness rows as
    stale from the activity's local day, and the records when the best efforts were written. ``raw``: its
    primary file (``progress.store``). Raises ``EngineError`` (the curves or the load); best efforts or a
    route the engine refuses leave the activity without them (``records.store_efforts``,
    ``routes.store_route``). The caller holds the athlete's lock, in a transaction."""
    engine = worked_out_as(engine, edit)
    prepared = prepare_activity(engine)
    now = timezone.now()
    if curves:
        found = curves_of(prepared)
        ActivityCurves.objects.update_or_create(
            athlete_id=activity.athlete_id, activity=activity,
            defaults={"family": found.family, "data": found.to_dict(), "engine_version": found.engine_version,
                      "computed_at": now})
        records.store_efforts(activity, engine, prepared, found, now)
        routes.store_route(activity, engine, prepared, now)
        progress.store(activity, raw, engine, prepared, now)
    rpe = edit.rpe if edit is not None else None
    in_force = thresholds_at(threshold_history, prepared.start)
    load = compute_load(prepared, in_force, LOAD_SETTINGS, LOAD_POLICY, rpe=rpe)
    ActivityLoad.objects.update_or_create(
        athlete_id=activity.athlete_id, activity=activity,
        defaults={"family": load.family, "picked_method": load.picked_method.value,
                  "picked_points": load.picked_points, "picked_confidence": load.picked_confidence.value,
                  "thresholds_valid_from": load.thresholds_valid_from, "data": load.to_dict(),
                  "engine_version": load.engine_version, "computed_at": now})
    fitness.mark_workouts(activity.athlete_id, [(activity.start_time, activity.utc_offset_min)])
    if curves:
        records.mark_stale(activity.athlete_id)


def counted_seconds(activity: Activity) -> int:
    """The training seconds of a workout without a file: its moving time, else its elapsed time (the source's
    list may lack one of the two, never both: the constraint), in whole seconds. What its load, its stage-A
    row (the streaks and totals) and its list entry count."""
    moving = activity.timer_s
    seconds = moving if moving is not None and moving > 0 else activity.elapsed_s
    return max(0, round(seconds or 0.0))


def entered_rating(activity: Activity) -> float | None:
    """The source's rating of a workout without a file (``SourceRecord.perceived_exertion``), None: none.
    When two sources' entries share the workout (the merge's ``entered_pair``): of the entries that have a
    rating, Strava's first (Ákos: the rating comes from Strava), then the smallest source id (as the name:
    ``activities_read``)."""
    strava = ConnectionKind.STRAVA_ARCHIVE.value
    found = sorted((kind != strava, len(source_id), source_id, float(rating))
                   for kind, source_id, rating in SourceRecord.objects.of(activity.athlete_id)
                   .filter(activity=activity, perceived_exertion__isnull=False)
                   .values_list("connection__kind", "source_id", "perceived_exertion") if rating is not None)
    return found[0][3] if found else None


def derive_entered(activity: Activity, edit: ActivityEdit | None) -> None:
    """The rows of a workout without a file: its stage-A row (its totals only: the streaks and the totals read
    it, the records never do) and its load, by the engine's ``load_from_duration`` on its training seconds
    (``counted_seconds``) and a rating: **his own** (``ActivityEdit.rpe``) when he gave one, else **the
    source's** (``SourceRecord.perceived_exertion``), else none (the time alone). The family is his override,
    else the source's. Marks the fitness rows from its day; the records are not marked (they never read it).
    Raises ``EngineError`` (nothing stored: the caller's transaction). The caller holds the athlete's lock, in
    a transaction."""
    family = edit.sport_override if edit is not None and edit.sport_override else activity.family
    own = edit.rpe if edit is not None else None
    rpe = own if own is not None else entered_rating(activity)
    seconds = counted_seconds(activity)
    load = load_from_duration(activity.start_time, family, seconds, LOAD_SETTINGS, LOAD_POLICY, rpe=rpe)
    now = timezone.now()
    records.store_entered(activity, load.family, seconds, now)
    ActivityLoad.objects.update_or_create(
        athlete_id=activity.athlete_id, activity=activity,
        defaults={"family": load.family, "picked_method": load.picked_method.value,
                  "picked_points": load.picked_points, "picked_confidence": load.picked_confidence.value,
                  "thresholds_valid_from": load.thresholds_valid_from, "data": load.to_dict(),
                  "engine_version": load.engine_version, "computed_at": now})
    fitness.mark_workouts(activity.athlete_id, [(activity.start_time, activity.utc_offset_min)])


def source_raw_file(activity: Activity) -> RawFile:
    """The raw file an activity's values and streams came from: its primary source."""
    source = (ActivitySource.objects.of(activity.athlete_id).filter(activity=activity, primary=True)
              .select_related("raw_file").first())
    if source is None:
        raise ProcessingRefused("no_source")
    return source.raw_file


def rederive(activity: Activity, threshold_history: ThresholdHistory, *, curves: bool) -> None:
    """Work out the derived rows again from the stored streams (no re-reading of the raw file). A workout
    without a file: its rows again from its stored values (``derive_entered``; no threshold counts there). The
    caller holds the athlete's lock."""
    if not activity.has_file:
        derive_entered(activity, edit_of(activity))
        return
    raw = source_raw_file(activity)
    engine = rebuilt(activity, raw, streams.read(activity.streams_path))
    derive(activity, raw, engine, threshold_history, edit_of(activity), curves=curves)


def process_raw_file(athlete_id: int, raw_file_id: int, *, force: bool = False) -> Outcome:
    """Read one stored file with the engine and make (or update) its activity and derived rows.

    Idempotent: a file processed by this engine version already is left alone, unless ``force``. A file the
    engine refuses is marked failed with the engine's code, and no activity is made.

    **When the file of an activity that exists is refused** (a recompute): if no other file of that workout
    reads, nothing is changed and ``ProcessingRefused`` says why (the workout keeps what it has). If another
    one does (the same recording from two sources), the refused file is marked failed and is no longer the
    workout's: a file that was not the primary leaves it at once; the primary stays until the best-ranked
    file that reads has been read again in its place (a job, ``merge_store``: "the best-ranked source the
    engine read"), which then rewrites the workout. The outcome is ``failed``. **When every file of the
    workout is refused**, the end is the same whichever is read first: the workout keeps its values and its
    primary (``processed``, as for a workout's only file), and the others are marked failed and leave
    (``_refused_where_none_reads``)."""
    first = RawFile.objects.of(athlete_id).filter(pk=raw_file_id).only("sha256").first()
    if first is None:
        return Outcome("not_found")
    with locks.file_lock(athlete_id, first.sha256):
        streams_rel: str | None = None
        created = False
        wrote = False
        try:
            with transaction.atomic(durable=True):
                # FOR NO KEY UPDATE: this row is held while the athlete's lock is waited for (``_process``);
                # a holder of that lock adding a row that points at this file (an origin, a record, a link:
                # its foreign key takes a KEY SHARE lock at the commit) must not wait for it, or the two wait
                # for each other (review of part 4a, S3).
                raw = RawFile.objects.of(athlete_id).select_for_update(no_key=True).get(pk=raw_file_id)
                done = raw.status == RawFileStatus.PROCESSED.value and raw.engine_version == ENGINE_VERSION
                stored_path = raw.stored_path
                if stored_path is None or (done and not force):
                    return Outcome("unchanged")
                try:
                    with transaction.atomic():
                        streams_rel = files.streams_path(athlete_id, raw.sha256)
                        wrote, created = _process(raw, stored_path, streams_rel)
                except (EngineError, files.StorageError) as exc:
                    # Only the file itself can be refused: the engine's verdict, or our file gone or changed.
                    # Anything else (no space, no permission, no data folder) is not the file's fault: it
                    # leaves as it is, and the job counts it as a failure no one expected.
                    if isinstance(exc, files.StorageError) and exc.code not in REFUSALS:
                        raise
                    if created and streams_rel is not None:
                        files.remove(streams_rel)
                        created = False
                    code = exc.code.value if isinstance(exc, EngineError) else exc.code
                    # The savepoint's locks went with it: the athlete's lock again, before the file's workout
                    # is looked at.
                    locks.lock_athlete(athlete_id)
                    link = ActivitySource.objects.of(athlete_id).filter(raw_file=raw).first()
                    if link is not None:
                        if merge_store.sole_reader(raw):
                            return _refused_where_none_reads(raw, link, code)
                        _mark_failed(raw, code)
                        merge_store.settle_locked(raw)
                        LOGGER.info("raw file %s refused: %s (its workout has another file)", raw.pk, code)
                        return Outcome(RawFileStatus.FAILED.value, code)
                    _mark_failed(raw, code)
                    LOGGER.info("raw file %s refused: %s", raw.pk, code)
                    return Outcome(RawFileStatus.FAILED.value, code)
                LOGGER.info("raw file %s processed", raw.pk)
                return Outcome(RawFileStatus.PROCESSED.value, wrote_workout=wrote)
        except BaseException:
            if created and streams_rel is not None:
                files.remove(streams_rel)
            raise


def _process(raw: RawFile, stored_path: str, streams_rel: str) -> tuple[bool, bool]:
    """Read the file and store its own facts; place it (``merge_store.place``: its twin's workout, or one of
    its own); when it is the workout's primary, write the activity, its source and the derived rows, then the
    streams file, last, so a file that is refused halfway never changes the streams of an activity that
    exists. A file that is not the primary leaves the workout alone. Returns whether it wrote the workout, and
    whether the streams file is new. Raises EngineError, or StorageError (``REFUSALS``) for a refused file."""
    data = files.read_bytes(stored_path, MAX_INPUT_BYTES)
    engine = read_activity(data)
    if engine.identity.sha256 != raw.sha256:
        raise files.StorageError(StoreError.RAW_FILE_CHANGED.value)
    if not FIRST_YEAR <= engine.summary.start_time.year <= LAST_YEAR:
        raise EngineError(ErrorCode.INVALID_INPUT, Stage.SUMMARY)
    identity = engine.identity
    raw.fit_type = identity.fit_type
    raw.fit_manufacturer = identity.manufacturer
    raw.fit_product = identity.product
    raw.fit_serial_number = identity.serial_number
    raw.fit_time_created = identity.time_created
    raw.read_start = engine.summary.start_time
    raw.read_elapsed_s = float(engine.summary.elapsed_s)
    raw.read_family = engine.sport_family
    raw.read_distance_m = _finite(engine.summary.distance_m)
    raw.read_samples = int(engine.summary.sample_count)
    raw.fit_resting_hr = engine.watch_resting_hr
    raw.watch_values_read = True
    raw.sensor_word, raw.meter_word = progress.words_of(engine)
    raw.look_tries, raw.look_failed_at = 0, None
    raw.status = RawFileStatus.PROCESSED.value
    raw.error_code = ""
    raw.engine_version = ENGINE_VERSION
    raw.processed_at = timezone.now()
    raw.save()
    # From here on the file's twins are looked up and the thresholds are read: take the athlete's lock first
    # (see locks.py). Twins processed at once are placed one after the other.
    locks.lock_athlete(raw.athlete_id)
    placed = merge_store.place(raw)
    if not placed.write:
        batches.refresh_report(raw.athlete_id, raw.batch_id)
        return False, False
    values = activity_values(engine, streams_rel)
    moved_from: tuple[datetime, int | None] | None = None
    if placed.activity_id is not None:
        activity = Activity.objects.of(raw.athlete_id).get(pk=placed.activity_id)
        before = (activity.start_time, activity.utc_offset_min)
        if before != (values["start_time"], values["utc_offset_min"]):
            moved_from = before  # its day may move: the fitness rows of the old day are stale too
        for name, value in values.items():
            setattr(activity, name, value)
        activity.updated_at = timezone.now()
        activity.save()
    else:
        activity = Activity.objects.create(athlete_id=raw.athlete_id, **values)
        ActivitySource.objects.create(athlete_id=raw.athlete_id, activity=activity, raw_file=raw,
                                      fields=list(SOURCE_FIELDS), primary=True, tier=TIER_ALONE)
    derive(activity, raw, rebuilt(activity, raw, engine.streams), history.history_for(raw.athlete_id),
           edit_of(activity))
    if moved_from is not None:
        fitness.mark_workouts(raw.athlete_id, [moved_from])
    batches.refresh_report(raw.athlete_id, raw.batch_id)
    return True, streams.write(streams_rel, engine.streams)


def _refused_where_none_reads(raw: RawFile, link: ActivitySource, code: str) -> Outcome:
    """``raw`` was refused, and no other file of its workout reads: **the workout keeps what it has, with one
    primary**, whichever of its files is refused first (review of part 4a, C1). The caller holds the athlete's
    lock and ``raw``'s row, in a transaction.

    - ``raw`` is the primary: nothing changes (``ProcessingRefused``), as for a workout's only file; but a
      primary marked failed earlier (refused while another file of the workout still read, which has been
      refused since) is put back as its workout was read from it (``processed``, the workout's engine
      version), and the outcome is ``failed``.
    - ``raw`` is another file (the primary was refused before it, while it still read): it is marked failed
      and leaves the workout, as it would have had it been refused first, and a job reads the primary again,
      whose own processing puts it back (its row is written under its own lock only)."""
    raw.refresh_from_db()
    if link.primary:
        if raw.status != RawFileStatus.FAILED.value:
            raise ProcessingRefused(code) from None
        activity = Activity.objects.of(raw.athlete_id).get(pk=link.activity_id)
        raw.status = RawFileStatus.PROCESSED.value
        raw.error_code = ""
        raw.engine_version = activity.engine_version
        raw.save(update_fields=["status", "error_code", "engine_version"])
        batches.refresh_report(raw.athlete_id, raw.batch_id)
        LOGGER.info("raw file %s refused: %s (no file of its workout reads: it stays the primary)", raw.pk,
                    code)
        return Outcome(RawFileStatus.FAILED.value, code)
    _mark_failed(raw, code)
    primary = (ActivitySource.objects.of(raw.athlete_id).filter(activity_id=link.activity_id, primary=True)
               .values_list("raw_file_id", flat=True).first())
    link.delete()
    if primary is not None:
        merge_store.defer_reread(raw.athlete_id, primary)
    LOGGER.info("raw file %s refused: %s (no file of its workout reads: it leaves)", raw.pk, code)
    return Outcome(RawFileStatus.FAILED.value, code)


def _mark_failed(raw: RawFile, code: str) -> None:
    raw.status = RawFileStatus.FAILED.value
    raw.error_code = code
    raw.engine_version = ENGINE_VERSION
    raw.processed_at = timezone.now()
    raw.save(update_fields=["status", "error_code", "engine_version", "processed_at"])
    batches.refresh_report(raw.athlete_id, raw.batch_id)


def record_internal_failure(athlete_id: int, raw_file_id: int, code: str) -> None:
    """After an unexpected failure: a file still waiting is marked failed with ``code``, so it shows in its
    batch's report and a recompute retries it. A file that has an outcome already keeps it."""
    with transaction.atomic():
        raw = RawFile.objects.of(athlete_id).select_for_update(no_key=True).filter(pk=raw_file_id).first()
        if raw is not None and raw.status == RawFileStatus.WAITING.value:
            _mark_failed(raw, code)


# What an edit did (``save_edit``).
EDIT_UNCHANGED = "unchanged"  # the edit as it is stored: nothing written
EDIT_NAME = "name"  # only the name changed: the name written, nothing worked out again, no mark, no job
EDIT_WORKED_OUT = "worked_out"  # the sport or the RPE changed: stored, and the rows worked out again

# How long the API's edit waits for the athlete's lock (review of 7b, S3). A recompute holds it for its whole
# run, which can be minutes: a person gets "busy" after a few seconds instead of a request that hangs (and
# that the app server kills at 60 s).
EDIT_LOCK_WAIT_S = 3.0


def save_edit(activity: Activity, *, name: str, sport_override: str, rpe: float | None) -> str:
    """Store the athlete's own values for an activity (all three, as a form would): ``EDIT_*`` says what that
    did. The activity is read again once the athlete's lock is held (whatever changed it meanwhile counts).
    Raises ``EngineError`` (nothing stored) when the load can't be worked out."""
    with transaction.atomic():
        locks.lock_athlete(activity.athlete_id)
        current = Activity.objects.of(activity.athlete_id).get(pk=activity.pk)
        return _store_edit(current, name=name, sport_override=sport_override, rpe=rpe)


def _store_edit(activity: Activity, *, name: str, sport_override: str, rpe: float | None) -> str:
    """The edit of ``save_edit``: the caller holds the athlete's lock, in a transaction, and read ``activity``
    after taking it.

    **Only the name changed** (the sport and the RPE as stored, or as none is stored: no override, no
    rating): the name is written and nothing else (review of 7b, S1). No rederive, no mark, no job, and no
    read of the streams, so a rename works when the streams file is gone. The same edit again writes
    nothing. **The sport or the RPE changed**: all three are stored and the rows worked out again in this
    transaction (``rederive``: the curves, the best efforts, the route, the load; the records and the fitness
    rows are marked for the worker)."""
    stored = edit_of(activity)
    was = (stored.name, stored.sport_override, stored.rpe) if stored is not None else ("", "", None)
    if was == (name, sport_override, rpe):
        return EDIT_UNCHANGED
    now = timezone.now()
    if was[1:] == (sport_override, rpe):
        ActivityEdit.objects.update_or_create(athlete_id=activity.athlete_id, activity=activity,
                                              defaults={"name": name, "updated_at": now})
        return EDIT_NAME
    ActivityEdit.objects.update_or_create(
        athlete_id=activity.athlete_id, activity=activity,
        defaults={"name": name, "sport_override": sport_override, "rpe": rpe, "updated_at": now})
    rederive(activity, history.history_for(activity.athlete_id), curves=True)
    return EDIT_WORKED_OUT


# What his word on a workout's records did (``set_records_choice``).
CHOICE_UNCHANGED = "unchanged"  # the word as it is stored: nothing written
CHOICE_SET = "set"  # stored (and the records marked when "left out" came in or went out)
CHOICE_NO_RECORDS = "no_records"  # refused: a workout without a file has no records (nothing stored)


def set_records_choice(athlete_id: int, activity_id: int, choice: str) -> str | None:
    """Store the athlete's word on his workout ``activity_id``'s records (swim records fix, part 2):
    ``codes.RECORDS_AS_THEY_ARE`` (nothing said), ``RECORDS_FINE`` ("It's fine") or ``RECORDS_LEFT_OUT``
    ("Leave out"). Its own call, apart from the edit form: the form's three values are left as they are.

    It waits at most ``EDIT_LOCK_WAIT_S`` for the athlete's lock (``locks.AthleteBusy``: nothing stored) and
    looks the workout up once it holds it. **"Left out" coming in or going out marks the records** (their job
    works them out again: ``records.stored_items`` leaves the workout out); "It's fine" changes no record.
    Nothing else: no rederive, no read of the streams file. The same word again writes nothing, and nothing
    said on a workout without an edit row makes no row. **A workout without a file has no records**: "fine" or
    "left out" for it is refused (``CHOICE_NO_RECORDS``, nothing stored); "nothing said" is taken. Returns
    ``CHOICE_SET``, ``CHOICE_UNCHANGED`` or ``CHOICE_NO_RECORDS``; None when the athlete has no such workout
    (another athlete's too): nothing is stored."""
    if type(athlete_id) is not int or type(activity_id) is not int:
        raise TypeError("the ids of an athlete and an activity")
    if choice not in RECORDS_CHOICES:
        raise ValueError("not a word on the records")
    with transaction.atomic():
        locks.lock_athlete(athlete_id, wait_s=EDIT_LOCK_WAIT_S)
        activity = (Activity.objects.of(athlete_id).filter(pk=activity_id)
                    .only("id", "athlete_id", "has_file").first())
        if activity is None:
            return None
        if not activity.has_file and choice != RECORDS_AS_THEY_ARE:
            return CHOICE_NO_RECORDS
        stored = edit_of(activity)
        was = stored.records_choice if stored is not None else RECORDS_AS_THEY_ARE
        if was == choice:
            return CHOICE_UNCHANGED
        ActivityEdit.objects.update_or_create(
            athlete_id=athlete_id, activity=activity,
            defaults={"records_choice": choice, "updated_at": timezone.now()})
        if RECORDS_LEFT_OUT in (was, choice):
            records.mark_stale(athlete_id)
    return CHOICE_SET


def set_not_training(athlete_id: int, activity_id: int, not_training: bool) -> bool | None:
    """Store whether the athlete's workout ``activity_id`` is no training: a boat trip, a drive, a watch left
    running. It then counts for nothing (``models.is_training``), and nothing of it is deleted: its rows stay
    and are kept up to date, so taking the mark away brings every number back. Any workout, one without a file
    too. His other edits, his word on its records included, stay as they are.

    A change marks the fitness rows from the workout's day and, for a workout from a file, the records; no
    rederive, no read of the streams file. The same again writes nothing. Waits at most ``EDIT_LOCK_WAIT_S``
    for the athlete's lock (``locks.AthleteBusy``: nothing stored). Returns whether it changed; None when the
    athlete has no such workout (another athlete's too)."""
    if type(athlete_id) is not int or type(activity_id) is not int:
        raise TypeError("the ids of an athlete and an activity")
    if type(not_training) is not bool:
        raise TypeError("yes or no")
    with transaction.atomic():
        locks.lock_athlete(athlete_id, wait_s=EDIT_LOCK_WAIT_S)
        activity = (Activity.objects.of(athlete_id).filter(pk=activity_id)
                    .only("id", "athlete_id", "has_file", "start_time", "utc_offset_min").first())
        if activity is None:
            return None
        stored = edit_of(activity)
        if (stored is not None and stored.not_training) == not_training:
            return False
        ActivityEdit.objects.update_or_create(
            athlete_id=athlete_id, activity=activity,
            defaults={"not_training": not_training, "updated_at": timezone.now()})
        fitness.mark_workouts(athlete_id, [(activity.start_time, activity.utc_offset_min)])
        if activity.has_file:
            records.mark_stale(athlete_id)
    return True


def edit_workout(athlete_id: int, activity_id: int, *, name: str, sport_override: str,
                 rpe: float | None) -> bool:
    """``save_edit`` for the athlete's workout ``activity_id`` (the API's edit form, step 7b). It waits at
    most ``EDIT_LOCK_WAIT_S`` for the athlete's lock (``locks.AthleteBusy``: nothing stored), and looks the
    workout up once it holds it (review of 7b, S4: a recompute that changed the row meanwhile counts). False
    when the athlete has no such workout (another athlete's too): nothing is stored. Raises ``EngineError``
    as ``save_edit`` does."""
    if type(athlete_id) is not int or type(activity_id) is not int:
        raise TypeError("the ids of an athlete and an activity")
    with transaction.atomic():
        locks.lock_athlete(athlete_id, wait_s=EDIT_LOCK_WAIT_S)
        activity = Activity.objects.of(athlete_id).filter(pk=activity_id).first()
        if activity is None:
            return False
        _store_edit(activity, name=name, sport_override=sport_override, rpe=rpe)
    return True

