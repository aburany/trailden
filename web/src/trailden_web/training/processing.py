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
written too, and the athlete's records are marked as stale (``records``); and its route line (``routes``).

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

from trailden_engine.errors import EngineError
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
from trailden_web.training import batches, files, fitness, history, locks, records, routes, streams
from trailden_web.training.codes import SOURCE_FIELDS, RawFileStatus, StoreError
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
    was processed by this engine version already), or ``not_found`` (no such file for this athlete)."""

    result: str
    code: str = ""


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


def derive(activity: Activity, engine: EngineActivity, threshold_history: ThresholdHistory,
           edit: ActivityEdit | None, *, curves: bool = True) -> None:
    """Write the activity's curves, best efforts and route line (unless ``curves`` is False: a threshold
    recompute, which changes none of them) and its load, and mark the athlete's fitness rows as stale from the
    activity's local day, and the records when the best efforts were written. Raises ``EngineError`` (the
    curves or the load); best efforts or a route the engine refuses leave the activity without them
    (``records.store_efforts``, ``routes.store_route``). The caller holds the athlete's lock, in a
    transaction."""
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
    """The source's rating of a workout without a file (``SourceRecord.perceived_exertion``), None: none."""
    found = (SourceRecord.objects.of(activity.athlete_id).filter(activity=activity)
             .values_list("perceived_exertion", flat=True).first())
    return float(found) if found is not None else None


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
    """The raw file an activity's streams came from."""
    source = (ActivitySource.objects.of(activity.athlete_id).filter(activity=activity)
              .select_related("raw_file").order_by("id").first())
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
    derive(activity, engine, threshold_history, edit_of(activity), curves=curves)


def process_raw_file(athlete_id: int, raw_file_id: int, *, force: bool = False) -> Outcome:
    """Read one stored file with the engine and make (or update) its activity and derived rows.

    Idempotent: a file processed by this engine version already is left alone, unless ``force``. A file the
    engine refuses is marked failed with the engine's code, and no activity is made. When the file of an
    activity that exists is refused (a recompute), nothing is changed and ``ProcessingRefused`` says why."""
    first = RawFile.objects.of(athlete_id).filter(pk=raw_file_id).only("sha256").first()
    if first is None:
        return Outcome("not_found")
    with locks.file_lock(athlete_id, first.sha256):
        streams_rel: str | None = None
        created = False
        try:
            with transaction.atomic(durable=True):
                raw = RawFile.objects.of(athlete_id).select_for_update().get(pk=raw_file_id)
                done = raw.status == RawFileStatus.PROCESSED.value and raw.engine_version == ENGINE_VERSION
                stored_path = raw.stored_path
                if stored_path is None or (done and not force):
                    return Outcome("unchanged")
                existing = ActivitySource.objects.of(athlete_id).filter(raw_file=raw).first()
                try:
                    with transaction.atomic():
                        streams_rel = files.streams_path(athlete_id, raw.sha256)
                        created = _process(raw, stored_path, streams_rel)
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
                    if existing is not None:
                        raise ProcessingRefused(code) from None
                    _mark_failed(raw, code)
                    LOGGER.info("raw file %s refused: %s", raw.pk, code)
                    return Outcome(RawFileStatus.FAILED.value, code)
                LOGGER.info("raw file %s processed", raw.pk)
                return Outcome(RawFileStatus.PROCESSED.value)
        except BaseException:
            if created and streams_rel is not None:
                files.remove(streams_rel)
            raise


def _process(raw: RawFile, stored_path: str, streams_rel: str) -> bool:
    """Read the file; write the activity, its source and the derived rows; then the streams file, last, so a
    file that is refused halfway never changes the streams of an activity that exists. Returns whether the
    streams file is new. Raises EngineError, or StorageError (``REFUSALS``) for a refused file."""
    data = files.read_bytes(stored_path, MAX_INPUT_BYTES)
    engine = read_activity(data)
    if engine.identity.sha256 != raw.sha256:
        raise files.StorageError(StoreError.RAW_FILE_CHANGED.value)
    values = activity_values(engine, streams_rel)
    source = ActivitySource.objects.of(raw.athlete_id).filter(raw_file=raw).select_related("activity").first()
    moved_from: tuple[datetime, int | None] | None = None
    if source is not None:
        activity = source.activity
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
                                      fields=list(SOURCE_FIELDS))
    identity = engine.identity
    raw.fit_type = identity.fit_type
    raw.fit_manufacturer = identity.manufacturer
    raw.fit_product = identity.product
    raw.fit_serial_number = identity.serial_number
    raw.fit_time_created = identity.time_created
    raw.status = RawFileStatus.PROCESSED.value
    raw.error_code = ""
    raw.engine_version = ENGINE_VERSION
    raw.processed_at = timezone.now()
    raw.save()
    # From here on the thresholds are read: take the athlete's lock first (see locks.py).
    locks.lock_athlete(raw.athlete_id)
    derive(activity, rebuilt(activity, raw, engine.streams), history.history_for(raw.athlete_id),
           edit_of(activity))
    if moved_from is not None:
        fitness.mark_workouts(raw.athlete_id, [moved_from])
    batches.refresh_report(raw.athlete_id, raw.batch_id)
    return streams.write(streams_rel, engine.streams)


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
        raw = RawFile.objects.of(athlete_id).select_for_update().filter(pk=raw_file_id).first()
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

