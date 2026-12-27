"""Am I getting better? What the page "Progress" is made from (batch 6). The maths is the engine's
(``trailden_engine.progress``, engine README "Progress"); this module stores what it needs, brings the old
files up to it once, and keeps the answers. What the pages read is ``progress_read``.

**One row per workout with a file** (``ActivityProgress``): what the workout says about his level. Written
with the other derived rows (``processing.derive``: an upload, an import, the sync, another sport), so it is
always the sport he gave it. A workout without a file has no row: it counts as training, and that is made when
the answers are (``by_hand``).

**What stored streams don't know** is kept beside the file: which watch, heart-rate sensor and power meter
recorded it, as opaque words (``RawFile.sensor_word``, ``meter_word``), and the stroke of each pool length (a
fifth column in the stored lengths, ``streams``).

**The old files are read once** (``read_missing``, in goes of a minute after the recompute every update runs:
``old_files``): each
workout whose row is missing or stale (``stale_progress``). The same reading brings the watch's resting heart
rate when that is still to come too (``watch_values``). Nothing else of the workout is touched, no engine
version changes, so every other page stays right meanwhile; the page "Progress" says that files are still
read, and answers nothing: half of the files could say something else.

**The answers are kept** (``ProgressAnswers``), as asked on Monday 0:00 in his home zone, from the workouts
before it. So they change once a week, a word that has to hold four weeks is asked in steps, and two looks at
the page never differ. Working them out takes seconds, too long for a page. ``refresh`` does it in the worker,
only when something they rest on has changed (``made_from``), and notes since when they are due
(``ProgressDue``): after the fitness job, which every change of a
workout saves; at the end of the recompute; and once an hour (``jobs.progress_look``: a new Monday, and
whatever the others missed).

**A sport's words need its ranges to fit his own past** (the engine's back-test, ``ranges_fit``): it is asked
with the answers and stored with them, never set by hand.

Nothing here logs a value, a day, a sport or a word of a sensor: ids and counts only.
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, time, timedelta, tzinfo
from statistics import median
from typing import Any

from django.db import InterfaceError, OperationalError, transaction
from django.db.models import (
    BooleanField,
    Exists,
    ExpressionWrapper,
    F,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
)
from django.db.models.functions import Coalesce, NullIf
from django.utils import timezone

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.load import PreparedActivity, prepare_activity
from trailden_engine.loading import MAX_INPUT_BYTES
from trailden_engine.model import Activity as EngineActivity
from trailden_engine.model import PoolLength, PoolSwim, Streams1Hz
from trailden_engine.pipeline import read_activity
from trailden_engine.progress import (
    AGAINST,
    FOLLOWED,
    KIND_FAMILY,
    KINDS,
    ActivityMarkers,
    AnswerSettings,
    BacktestReport,
    Comparison,
    Followed,
    Level,
    LevelPoint,
    MarkerSettings,
    SportAnswer,
    as_e_bike,
    backtest,
    by_hand,
    follow,
    markers_of,
    sensor_key,
    too_few,
    verdict_en,
)
from trailden_engine.progress.answer import AGAINST_YEAR, CANT_SAY
from trailden_engine.progress.markers import NO_OUTPUT, NOT_READ
from trailden_engine.progress.settings import SWIM_PACE, UNTOLD
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.training import days, files, locks, old_files, streams
from trailden_web.training.codes import StoreError
from trailden_web.training.models import (
    Activity,
    ActivityCurves,
    ActivityEdit,
    ActivityProgress,
    ActivitySource,
    ProgressAnswers,
    ProgressDue,
    RawFile,
    SourceRecord,
    is_training,
    with_file,
)

LOGGER = logging.getLogger("trailden_web.training")

# The engine's defaults: there is no profile to change them. Other settings (or another engine version, which
# is in both versions) make every row and every answer stale.
MARKER_SETTINGS = MarkerSettings()
ANSWER_SETTINGS = AnswerSettings()
MARKERS_VERSION = MARKER_SETTINGS.version()
LAYOUT = 4  # of ``ProgressAnswers.data``: another number, and the answers are worked out again
MADE_WITH = f"{LAYOUT}|{MARKERS_VERSION}|{ANSWER_SETTINGS.version()}"

LINE_STEP = timedelta(days=14)  # between two points of the chart's line
MAX_LINE_POINTS = 1600  # sixty years of them
PACE_DAYS = timedelta(days=90)  # whose swims say how fast he swims now (the engine's "now")
FAILING_AFTER = timedelta(days=1)  # answers due for so long: the page and Status say it


# ---------------------------------------------------------------- the row of a workout


def words_of(engine: EngineActivity) -> tuple[str, str]:
    """The opaque words of a file just read: its watch and heart-rate sensor, and its power meter ("": none
    named)."""
    return sensor_key(engine), engine.power_meter or ""


def store(activity: Activity, raw: RawFile, engine: EngineActivity, prepared: PreparedActivity | None,
          now: datetime) -> None:
    """The row of one workout, from the activity ``processing.derive`` works its other rows out from (his
    sport override applied). The caller holds the athlete's lock, in a transaction.

    A file that was not looked at for its words yet (stored by an older release, and edited before the
    update's one read came to it) gets no row: a row without them would be a wrong one. The read makes it."""
    if not raw.sensor_word:
        ActivityProgress.objects.of(activity.athlete_id).filter(activity=activity).delete()
        return
    try:
        found = markers_of(engine, MARKER_SETTINGS, prepared=prepared, sensor=raw.sensor_word,
                           meter=raw.meter_word)
    except EngineError as exc:
        # A row all the same: without one the page would wait for this workout for ever.
        LOGGER.warning("activity %s: progress not worked out: %s", activity.pk, exc.code.value)
        found = _nothing(activity, engine.sport_family)
    pool = engine.streams.pool
    if raw.look_tries >= old_files.MAX_TRIES and pool is not None \
            and all(length.stroke is None for length in pool.lengths):
        # The strokes are not known because the file could not be read: not "it names none".
        found = _nothing(activity, engine.sport_family, NOT_READ)
    _write(activity, found, now)


def _nothing(activity: Activity, family: str, why: str = NO_OUTPUT) -> ActivityMarkers:
    """A workout that was training and gives nothing to compare."""
    return ActivityMarkers(
        start=activity.start_time, utc_offset_min=activity.utc_offset_min, family=family, sensor=UNTOLD,
        markers=(), reasons={kind: why for kind in KINDS if KIND_FAMILY[kind] == family},
        settings_version=MARKERS_VERSION)


def _write(activity: Activity, found: ActivityMarkers, now: datetime) -> None:
    ActivityProgress.objects.update_or_create(
        athlete_id=activity.athlete_id, activity=activity,
        defaults={"family": found.family, "data": found.to_dict(), "settings_version": found.settings_version,
                  "computed_at": now})


# ---------------------------------------------------------------- the one read of the old files


def _family() -> Coalesce:
    """The family a workout's rows are worked out for: his own, else the file's or the list's."""
    return Coalesce(NullIf(F("edit__sport_override"), Value("")), F("family"))


def stale_progress() -> Q:
    """The activities (a filter on ``Activity``) whose row is missing, of other settings, made for another
    sport, or older than their curves (a release that doesn't know the row wrote the workout again)."""
    return with_file() & (
        Q(progress__isnull=True) | ~Q(progress__settings_version=MARKERS_VERSION)
        | ~Q(progress__family=_family()) | Q(progress__computed_at__lt=F("curves__computed_at")))


def unread(athlete: Athlete | int) -> QuerySet[Activity]:
    """His workouts whose file is still to be read for this."""
    return Activity.objects.of(athlete).filter(stale_progress())


@dataclass(frozen=True)
class FilesRead:
    """What ``read_missing`` did, in counts."""

    workouts: int = 0
    resting_hr: int = 0  # of their files, the ones that were still to be read for the resting heart rate too


def due(athlete: Athlete | int) -> QuerySet[Activity]:
    """Those of ``unread`` whose file didn't fail a moment ago (``old_files``)."""
    failed = ActivitySource.objects.of(athlete).filter(old_files.resting("raw_file__"),
                                                       activity=OuterRef("pk"), primary=True)
    return unread(athlete).exclude(Exists(failed))


def _untried_first(those: QuerySet[Activity]) -> QuerySet[Activity]:
    """Oldest first, but those whose file failed before behind all others: one that kills the worker must not
    be the first of every go."""
    tries = (ActivitySource.objects.filter(athlete_id=OuterRef("athlete_id"), activity=OuterRef("pk"),
                                           primary=True).values("raw_file__look_tries")[:1])
    return those.order_by(Coalesce(Subquery(tries), 0), "start_time", "id")


def read_missing(athlete_id: int, go: old_files.Go | None = None) -> FilesRead:
    """Read the file of every workout of ``unread`` once more, one small write each, for as long as ``go``
    lasts (None: until all are read). A file that is gone, or that the engine refuses now, gives what the
    stored streams say, and the workout then never asks again; so does one that the disk would not give
    several times (``old_files``: until then it is left as it is, and the others go on). Run twice, the
    second run finds nothing; a run that is cut off is taken up where it was."""
    go = go or old_files.Go(athlete_id)
    done = resting = refused = 0
    for pk in list(_untried_first((unread if go.all else due)(athlete_id)).values_list("id", flat=True)):
        if go.over():
            break
        link = (ActivitySource.objects.of(athlete_id).filter(activity_id=pk, primary=True)
                .select_related("raw_file").first())
        if link is None:
            continue
        raw = link.raw_file
        with locks.file_lock(athlete_id, raw.sha256):
            read: EngineActivity | None = None
            try:
                try:
                    if go.begin(raw.pk):
                        read = _read(raw)
                        go.came(raw.stored_path or "")
                    else:
                        refused += 1
                except EngineError:
                    go.fine(raw.pk)
                    refused += 1
                except files.StorageError as exc:
                    if raw.stored_path and exc.code not in old_files.GONE:
                        raise
                    if not go.gone(raw.pk, exc.code):
                        continue
                    refused += 1
                resting += _bring_up(athlete_id, pk, raw.pk, read)
            except (InterfaceError, OperationalError):
                raise  # the database itself, not this file
            except Exception as exc:  # noqa: BLE001 (one file's failure stops no other: a code or a class name)
                code = exc.code if isinstance(exc, files.StorageError) else ErrorCode.INTERNAL.value
                if not isinstance(exc, files.StorageError):
                    LOGGER.error("progress: raw file %s failed: %s", raw.pk, type(exc).__name__)
                if not go.trouble(raw.pk, code):
                    continue
                refused += 1
                resting += _bring_up(athlete_id, pk, raw.pk, None)
        done += 1
    if done:
        LOGGER.info("progress: %s files read, %s of them refused", done, refused)
    return FilesRead(done, resting)


def _read(raw: RawFile) -> EngineActivity:
    read = read_activity(files.read_bytes(raw.stored_path or "", MAX_INPUT_BYTES))
    if read.identity.sha256 != raw.sha256:
        raise files.StorageError(StoreError.RAW_FILE_CHANGED.value)
    return read


@transaction.atomic
def _bring_up(athlete_id: int, activity_id: int, raw_file_id: int, read: EngineActivity | None) -> bool:
    """The words of the file, the strokes of its lengths and the workout's row, from ``read`` (None: the file
    gave nothing). All of it or nothing. The caller holds the file's lock. Nothing when the file is no longer
    the workout's primary (its new one was read by then). Returns whether the file was still to be read for
    the resting heart rate as well."""
    # Here, not at the top: ``processing`` writes the row through this module.
    from trailden_web.training import processing

    locks.lock_athlete(athlete_id)
    link = (ActivitySource.objects.of(athlete_id)
            .filter(activity_id=activity_id, raw_file_id=raw_file_id, primary=True)
            .select_related("activity", "raw_file").first())
    if link is None:
        RawFile.objects.of(athlete_id).filter(pk=raw_file_id).update(look_tries=0, look_failed_at=None)
        return False
    activity, raw = link.activity, link.raw_file
    raw.sensor_word, raw.meter_word = (UNTOLD, "") if read is None else words_of(read)
    changed = ["sensor_word", "meter_word"]
    if read is not None:
        raw.look_tries, raw.look_failed_at = 0, None
        changed += ["look_tries", "look_failed_at"]
    first = not raw.watch_values_read
    if first:
        raw.fit_resting_hr, raw.watch_values_read = None if read is None else read.watch_resting_hr, True
        changed += ["fit_resting_hr", "watch_values_read"]
    raw.save(update_fields=changed)
    # Never older than the curves (a clock was ahead when they were made): the row would be stale at once.
    now = max([timezone.now(), *ActivityCurves.objects.of(athlete_id).filter(activity=activity)
               .values_list("computed_at", flat=True)])
    try:
        stored = streams.read(activity.streams_path)
    except files.StorageError as exc:
        LOGGER.warning("activity %s: its streams could not be read: %s", activity.pk, exc.code)
        if read is None:
            _write(activity, _nothing(activity, _used_family(activity)), now)
            return first
        stored, with_strokes = read.streams, None
    else:
        with_strokes = None if read is None else _with_strokes(stored, read.streams.pool)
    engine = processing.worked_out_as(
        processing.rebuilt(activity, raw, with_strokes or stored), processing.edit_of(activity))
    try:
        prepared = prepare_activity(engine)
    except EngineError as exc:
        LOGGER.warning("activity %s: progress not worked out: %s", activity.pk, exc.code.value)
        _write(activity, _nothing(activity, engine.sport_family), now)
        return first
    store(activity, raw, engine, prepared, now)
    if with_strokes is not None:
        streams.write(activity.streams_path, with_strokes)  # last: a failure above leaves the file as it was
    return first


def _used_family(activity: Activity) -> str:
    edit = ActivityEdit.objects.of(activity.athlete_id).filter(activity=activity).first()
    return edit.sport_override if edit is not None and edit.sport_override else activity.family


def _with_strokes(stored: Streams1Hz, read: PoolSwim | None) -> Streams1Hz | None:
    """The stored streams with the strokes the file names; None when it names none, or isn't these lengths."""
    if stored.pool is None or read is None or stored.pool == read:
        return None
    without = replace(read, lengths=tuple(_unnamed(length) for length in read.lengths))
    same = without == replace(stored.pool, lengths=tuple(_unnamed(length) for length in stored.pool.lengths))
    return replace(stored, pool=read) if same else None


def _unnamed(length: PoolLength) -> PoolLength:
    return replace(length, stroke=None)


# ---------------------------------------------------------------- the answers


def monday(now: datetime, home: tzinfo) -> datetime:
    """The last Monday 0:00 of his home zone: the moment the answers are asked for."""
    today = now.astimezone(home).date()
    return datetime.combine(today - timedelta(days=today.weekday()), time(), home)


def _counted(athlete: Athlete | int, as_of: datetime) -> QuerySet[Any]:
    """The workouts the answers rest on: those before ``as_of`` that are training."""
    on_the_list = SourceRecord.objects.of(athlete).filter(raw_file__source__activity=OuterRef("pk"),
                                                          e_bike=True)
    return (Activity.objects.of(athlete).filter(is_training(), start_time__lt=as_of)
            .annotate(used_family=_family(),
                      e_bike=ExpressionWrapper(Exists(on_the_list), output_field=BooleanField())))


def made_from(athlete: Athlete | int, as_of: datetime) -> str:
    """A hash of everything the answers for ``as_of`` rest on: which workouts, when, their sport, and when the
    row of each was made. One query, no row's content is loaded."""
    told = hashlib.sha256()
    for row in (_counted(athlete, as_of).order_by("id")
                .values_list("id", "start_time", "utc_offset_min", "used_family", "has_file",
                             "progress__computed_at", "e_bike")):
        told.update(repr(row).encode())
    return told.hexdigest()


def markers_before(athlete: Athlete | int, as_of: datetime) -> list[ActivityMarkers]:
    """What the engine reads: one entry per workout before ``as_of`` that is training, those without a file
    too, of the sports it follows. Rows of other settings are left out (``refresh`` waits until there are
    none)."""
    found = []
    for start, offset, family, has_file, version, data, e_bike in (
            _counted(athlete, as_of).filter(used_family__in=FOLLOWED).order_by("start_time", "id")
            .values_list("start_time", "utc_offset_min", "used_family", "has_file",
                         "progress__settings_version", "progress__data", "e_bike")):
        if not has_file:
            found.append(by_hand(start, offset, family, MARKER_SETTINGS))
        elif version == MARKERS_VERSION:
            made = ActivityMarkers.from_dict(data)
            found.append(as_e_bike(made) if e_bike else made)
    return found


def refresh(athlete_id: int) -> bool:
    """Work the answers out again when they are not of this Monday, of these workouts and of these settings.
    Nothing while files are still to be read. Returns whether it did.

    No lock: what they are made from is noted first and read after, so a change in between makes them stale,
    never wrong for good."""
    as_of = monday(clock.now(), days.home_zone_of(athlete_id))
    if unread(athlete_id).exists():
        _note_due(athlete_id)
        return False
    noted = made_from(athlete_id, as_of)
    stored = ProgressAnswers.objects.of(athlete_id).first()
    if stored is not None and (stored.as_of, stored.made_from, stored.made_with) == (as_of, noted, MADE_WITH):
        ProgressDue.objects.of(athlete_id).delete()
        return False
    _note_due(athlete_id)  # before, so that a worker that dies over it leaves it said
    data = work_out(markers_before(athlete_id, as_of), as_of)
    with transaction.atomic():
        ProgressAnswers.objects.update_or_create(
            athlete_id=athlete_id, defaults={"as_of": as_of, "made_from": noted, "made_with": MADE_WITH,
                                             "data": data, "computed_at": timezone.now()})
        ProgressDue.objects.of(athlete_id).delete()
    LOGGER.info("progress: answers of athlete %s worked out", athlete_id)
    return True


def _note_due(athlete_id: int) -> None:
    ProgressDue.objects.get_or_create(athlete_id=athlete_id, defaults={"since": clock.now()})


def failing(since: datetime | None, now: datetime) -> bool:
    """Have answers been due (``ProgressDue.since``) for longer than a look of every hour explains?"""
    return since is not None and now - since > FAILING_AFTER


def longest_due() -> datetime | None:
    """Since when the answers of any athlete are due (Status). None: they are all there."""
    return ProgressDue.objects.order_by("since").values_list("since", flat=True).first()


def headline(comparisons: Sequence[Comparison]) -> Comparison | None:
    """The comparison a sport is told by: the first that has a word, a year ago before three and five; when
    none has, the one with a year ago. None: the sport is never compared."""
    asked = sorted(comparisons, key=lambda c: AGAINST[c.against])
    with_a_word = [c for c in asked if c.verdict != CANT_SAY]
    a_year = [c for c in asked if c.against == AGAINST_YEAR]
    return next(iter((*with_a_word, *a_year, *asked)), None)


def work_out(markers: Sequence[ActivityMarkers], as_of: datetime,
             report: BacktestReport | None = None) -> dict[str, Any]:
    """``ProgressAnswers.data``. ``sports``: the most trained of the last year first, each with the engine's
    answer, the chart's line, his pace now (swims) and whether the ranges fit his past (``report``: the
    back-test of these markers, when the caller has it). ``home``: the sports that have a word now, for
    Home."""
    followed = follow(markers, ANSWER_SETTINGS)
    checks = {check.family: check for check in (
        report or backtest(markers, ANSWER_SETTINGS, as_of=as_of)).sports}
    year_ago = as_of - timedelta(days=365)
    lately = Counter(m.family for m in markers if m.start >= year_ago)
    ever = Counter(m.family for m in markers)
    sports: list[dict[str, Any]] = []
    home: list[dict[str, str]] = []
    for family in sorted(ever, key=lambda f: (-lately[f], -ever[f], f)):
        answer = followed.answer(family, as_of)
        check = checks[family]
        sports.append({
            "answer": answer.to_dict(), "workouts": ever[family],
            "line": [p.to_dict() for p in _line(followed, answer)],
            "pace_s_per_100m": _pace_now(markers, answer.level),
            "ranges_fit": check.ranges_fit, "doubts": list(check.doubts),
            "elsewhere": followed.elsewhere(family, as_of),
            "few": asdict(too_few(markers, family)) if answer.level is None else None})
        told = headline(answer.comparisons)
        if check.ranges_fit and told is not None and told.verdict != CANT_SAY:
            home.append({"family": family, "words": verdict_en(told)})
    return {"sports": sports, "home": home}


def _line(followed: Followed, answer: SportAnswer) -> Iterable[LevelPoint]:
    """The level every two weeks, back from the day the answer is told for to the first workout's time."""
    level = answer.level
    if level is None:
        return ()
    history = followed.lead(answer.family, answer.as_of.timestamp() / 86400.0)
    if history is None:
        return ()
    first = history.found[0][0].start
    wanted = [level.now]
    while wanted[-1] - LINE_STEP >= first and len(wanted) < MAX_LINE_POINTS:
        wanted.append(wanted[-1] - LINE_STEP)
    return followed.line(answer.family, answer.as_of, list(reversed(wanted)), as_years=True)


def _pace_now(markers: Iterable[ActivityMarkers], level: Level | None) -> float | None:
    """Swims only: the middle pace of the last weeks' swims that are followed, in seconds per 100 m."""
    if level is None or level.kind != SWIM_PACE:
        return None
    speeds = [marker.output for m in markers if level.now - PACE_DAYS <= m.start <= level.now
              for marker in m.markers if (marker.kind, marker.group) == (level.kind, level.group)]
    return 100.0 / median(speeds) if speeds else None


__all__ = ["ANSWER_SETTINGS", "FAILING_AFTER", "MADE_WITH", "MARKERS_VERSION", "MARKER_SETTINGS", "FilesRead",
           "due", "failing", "headline", "longest_due", "made_from", "markers_before", "monday",
           "read_missing", "refresh", "stale_progress", "store", "unread", "words_of", "work_out"]
