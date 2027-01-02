"""The workout tables. Every table has ``athlete``, and every query names one (``Model.objects.of(athlete)``).

The import chain (named in the plan): ``SourceConnection`` -> ``ImportBatch`` (holds the report) ->
``RawFile`` (sha256, source id, FIT file_id), and ``FileOrigin``: which sources hold a file's content.
``Activity`` is the canonical record; ``ActivitySource`` says which raw files are that workout (the same
recording from two sources, the merge: ``training.merge``), which one of them is its **primary** (the one its
values and streams come from), and why they are together. The athlete's own values (``ActivityEdit``) are
kept apart, so a recompute or a merge never overwrites them. Derived rows (``ActivityCurves``,
``ActivityLoad``, ``BestEffort``, ``ActivityRoute``, ``ActivityProgress``) hold the
engine's results as jsonb and store the ``engine_version`` that made them.

A child row's athlete is always its parent's: besides Django's foreign key, the database has a second one on
(parent id, athlete id) (migration 0002), so a row can never point at another athlete's row.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, TypeVar

from django.db import models
from django.db.models import F, Q
from django.db.models.lookups import Exact
from django.utils import timezone

from trailden_engine.days import MAX_OFFSET_MIN, MIN_OFFSET_MIN, OFFSET_STEP_MIN
from trailden_engine.load.codes import Method
from trailden_engine.readers.fit import RESTING_HR_MAX, RESTING_HR_MIN
from trailden_engine.readers.resmed import MAX_USE_S
from trailden_web.core.models import Athlete
from trailden_web.training.codes import (
    CONFIDENCES,
    ERROR_CODES,
    FILE_TIERS,
    FORMAT_UNKNOWN,
    FORMATS,
    HOME_CARD_KEYS,
    RECORD_TIERS,
    RECORDS_AS_THEY_ARE,
    RECORDS_CHOICES,
    SPORT_FAMILIES,
    SYNC_ITEM_CODES,
    THRESHOLD_BASES,
    THRESHOLD_KEYS,
    TIER_ALONE,
    BatchStatus,
    ConnectionKind,
    HealthKind,
    RawFileStatus,
    SyncItemStatus,
    SyncResult,
    WeightSource,
    choices,
)
from trailden_web.training.zones import (
    DEFAULT_HOME_ZONE,
    MAX_ZONE_NAME,
    NOT_A_PLACE,
    ZONE_NAME_SHAPE,
    checked_zone,
)

_M = TypeVar("_M", bound=models.Model)

BASIS_MANUAL, BASIS_ACCEPTED = THRESHOLD_BASES
METHODS: tuple[str, ...] = tuple(m.value for m in Method)
INFINITY = float("inf")


class ScopedQuerySet(models.QuerySet[_M]):
    def of(self, athlete: Athlete | int) -> ScopedQuerySet[_M]:
        """Only this athlete's rows (an Athlete or its id). Every query of the training app starts here."""
        athlete_id = athlete.pk if isinstance(athlete, Athlete) else athlete
        if type(athlete_id) is not int:  # also refuses an unsaved athlete, a bool, a text
            raise TypeError("an athlete, or the id of one")
        return self.filter(athlete_id=athlete_id)


def _relative_path(field: str) -> Q:
    """A path stored relative to TRAILDEN_DATA_DIR: never absolute, never stepping out of it."""
    return ~Q(**{f"{field}__startswith": "/"}) & ~Q(**{f"{field}__contains": ".."})


def _id_athlete(name: str) -> models.UniqueConstraint:
    # The target of the second foreign key of a child table (migration 0002).
    return models.UniqueConstraint(fields=["id", "athlete"], name=name)


class SourceConnection(models.Model):
    """One source of files for one athlete: an upload, an export, an account."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=32, choices=choices(tuple(k.value for k in ConnectionKind)))
    created_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "kind"], name="training_connection_one_per_kind"),
            _id_athlete("training_connection_id_athlete"),
            models.CheckConstraint(condition=Q(kind__in=[k.value for k in ConnectionKind]),
                                   name="training_connection_kind_known"),
        ]

    def __str__(self) -> str:
        return f"SourceConnection {self.pk}"


class ImportBatch(models.Model):
    """One import: the files that came in together, and its report (counts and fixed codes only)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    connection = models.ForeignKey(SourceConnection, on_delete=models.PROTECT, related_name="batches")
    status = models.CharField(max_length=16, choices=choices(tuple(s.value for s in BatchStatus)),
                              default=BatchStatus.STORING.value)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    report = models.JSONField(default=dict)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            _id_athlete("training_batch_id_athlete"),
            models.CheckConstraint(condition=Q(status__in=[s.value for s in BatchStatus]),
                                   name="training_batch_status_known"),
            models.CheckConstraint(
                condition=Q(status=BatchStatus.DONE.value, finished_at__isnull=False)
                | (~Q(status=BatchStatus.DONE.value) & Q(finished_at__isnull=True)),
                name="training_batch_finished_when_done"),
        ]

    def __str__(self) -> str:
        return f"ImportBatch {self.pk}"


class RawFile(models.Model):
    """One workout file as it came in, kept for good: streams and every derived number are rebuilt from it.

    ``sha256`` is the engine's: of the file's content after gzip, so ``x.fit`` and ``x.fit.gz`` are the same
    file. Bytes the loader refused before it could unpack them are hashed as they came (``format`` empty)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT, related_name="raw_files")
    sha256 = models.CharField(max_length=64)
    size_bytes = models.BigIntegerField()  # as received (gzipped or not)
    format = models.CharField(max_length=8, blank=True, choices=choices((*FORMATS, FORMAT_UNKNOWN)))
    gzipped = models.BooleanField()
    # Relative to TRAILDEN_DATA_DIR. None when nothing was kept (an empty file, or one over the size limit).
    stored_path = models.CharField(max_length=255, null=True, blank=True)
    source_id = models.CharField(max_length=200, blank=True)  # the source's own id for the file, if any
    # The FIT file_id (FIT files only): what identifies the recording across sources. The serial number is
    # private: it is never logged or shown.
    fit_type = models.TextField(null=True, blank=True)
    fit_manufacturer = models.TextField(null=True, blank=True)
    fit_product = models.TextField(null=True, blank=True)
    fit_serial_number = models.BigIntegerField(null=True, blank=True)
    fit_time_created = models.DateTimeField(null=True, blank=True)
    # What the engine read of **this** file when it last processed it (None: not read): its start (UTC), its
    # elapsed time, its sport family, its distance and how many samples it has. The merge compares these
    # (``training.merge``): a file that is not its workout's primary has its own reading nowhere else.
    # ``read_samples`` is None also for a file read before importer part 4b that is not a primary, until it
    # is read again (the merge then ranks it last among the files of its source and format).
    read_start = models.DateTimeField(null=True, blank=True)
    read_elapsed_s = models.FloatField(null=True, blank=True)
    read_family = models.CharField(max_length=16, blank=True)
    read_distance_m = models.FloatField(null=True, blank=True)
    read_samples = models.IntegerField(null=True, blank=True)
    # The resting heart rate the watch wrote into this file (the engine's ``watch_resting_hr``, whole beats a
    # minute): the watch's number of that day, not measured in the workout. Health data: never logged or in a
    # report. ``watch_values_read``: whether the file was looked at for it (False: read by a release before
    # v0.5.0; ``watch_values`` reads those once more). The database's own default is False too, so an older
    # release can still store files on a database that has the column.
    fit_resting_hr = models.SmallIntegerField(null=True, blank=True)
    watch_values_read = models.BooleanField(default=False, db_default=False)
    # Which watch and heart-rate sensor, and which power meter, recorded this file: the engine's opaque words
    # (``progress.sensor_key``, ``Activity.power_meter``), hashes of serial numbers. Database only: never in a
    # log, an answer or a report. ``sensor_word`` empty: the file was not looked at for them (``progress``
    # does that once); the engine's own word is never empty. ``meter_word`` empty: no meter named.
    sensor_word = models.CharField(max_length=32, blank=True, default="", db_default="")
    meter_word = models.CharField(max_length=32, blank=True, default="", db_default="")
    # The one-time reads of old files (``old_files``): how often in a row the disk would not give this file or
    # not take what was made of it, and when last. At ``old_files.MAX_TRIES`` it is given up: "no value".
    look_tries = models.PositiveSmallIntegerField(default=0, db_default=0)
    look_failed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=choices(tuple(s.value for s in RawFileStatus)),
                              default=RawFileStatus.WAITING.value)
    error_code = models.CharField(max_length=40, blank=True, choices=choices(ERROR_CODES))
    engine_version = models.CharField(max_length=32, blank=True)  # the engine that gave the outcome
    received_at = models.DateTimeField(default=timezone.now)
    processed_at = models.DateTimeField(null=True, blank=True)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "sha256"], name="training_rawfile_one_per_sha256"),
            _id_athlete("training_rawfile_id_athlete"),
            models.CheckConstraint(condition=Q(sha256__regex=r"^[0-9a-f]{64}$"),
                                   name="training_rawfile_sha256_hex"),
            models.CheckConstraint(condition=Q(size_bytes__gte=0), name="training_rawfile_size"),
            models.CheckConstraint(condition=Q(format__in=[*FORMATS, FORMAT_UNKNOWN]),
                                   name="training_rawfile_format_known"),
            models.CheckConstraint(condition=Q(status__in=[s.value for s in RawFileStatus]),
                                   name="training_rawfile_status_known"),
            models.CheckConstraint(condition=Q(error_code="") | Q(error_code__in=list(ERROR_CODES)),
                                   name="training_rawfile_error_code_known"),
            # A failed file has a code, and only a failed file has one.
            models.CheckConstraint(
                condition=Q(status=RawFileStatus.FAILED.value, error_code__in=list(ERROR_CODES))
                | (~Q(status=RawFileStatus.FAILED.value) & Q(error_code="")),
                name="training_rawfile_failed_has_code"),
            models.CheckConstraint(condition=Q(stored_path__isnull=True) | _relative_path("stored_path"),
                                   name="training_rawfile_path_relative"),
            models.CheckConstraint(
                condition=Q(fit_resting_hr__isnull=True)
                | (Q(fit_resting_hr__gte=RESTING_HR_MIN) & Q(fit_resting_hr__lte=RESTING_HR_MAX)),
                name="training_rawfile_resting_hr_range"),
        ]
        indexes = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.Index(fields=["athlete", "status"], name="training_rawfile_status"),
            # The merge's strong key: the files of one recording (``merge_store``).
            models.Index(fields=["athlete", "fit_serial_number", "fit_time_created"],
                         name="training_rawfile_file_id"),
            # The merge's same workout twice in one export: the files that start near a file (part 4b).
            models.Index(fields=["athlete", "read_start"], name="training_rawfile_read_start"),
        ]

    def __str__(self) -> str:
        return f"RawFile {self.pk}"  # never the hash, a path or a serial number: it would end up in logs


class FileOrigin(models.Model):
    """A source that holds a stored file's content: one row per file and connection (importer part 4a).

    A file is stored once (by its sha256), by whichever import brought it first; ``RawFile.batch`` and
    ``RawFile.source_id`` are that first import's. This says which exports hold it, whatever the order:
    ``store.store_file`` writes the row with the file (and for a duplicate), an importer writes it for a
    content it found stored already. **The source of a file, for the merge, is read here**, never from the
    batch: a file both exports hold has two rows, and a Garmin file that linked to no entry of Garmin's list
    (no ``SourceRecord``) still has Garmin's."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    raw_file = models.ForeignKey(RawFile, on_delete=models.CASCADE, related_name="origins")
    connection = models.ForeignKey(SourceConnection, on_delete=models.PROTECT, related_name="origins")
    created_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["raw_file", "connection"], name="training_fileorigin_once"),
        ]

    def __str__(self) -> str:
        return f"FileOrigin {self.pk}"


def with_file() -> Q:
    """The activities (a filter on ``Activity``) that came from a file: the only ones with streams, curves,
    best efforts of their own, a route and charts. **One test for "has a file"**: every rule about a row that
    is missing or stale for want of a file (the version recompute, the freshness answers, the route readers)
    asks it, so a workout without a file is never read as pending, missing or outdated for that."""
    return Q(has_file=True)


def is_training(activity: str = "") -> Q:
    """The workouts that count: all but the ones he marked "Not training" (``ActivityEdit.not_training``: a
    boat trip, a drive, a watch left running). **One test for "does it count"**: whatever works out load,
    fitness, records, streaks, totals or suggestions asks it, so a marked workout counts for nothing there;
    the list, the calendar, its own page and the heatmap show it. ``activity``: the way from the model asked
    to its activity (``"activity__"`` for a load row). ``test_training_not_training.py`` fails for a new
    reader that was not looked at for it.

    Negated, never ``not_training=False``: most workouts have no edit row, and that would drop them all."""
    return ~Q(**{f"{activity}edit__not_training": True})


class Activity(models.Model):
    """One workout: the canonical record. The values are the engine's; the athlete's own are apart
    (ActivityEdit).

    **A workout without a file** (``has_file`` False, importer part 2: a row of Strava's list entered by
    hand) is a simple workout: its values are the source's list's (``training.entered``), with no streams
    (``streams_path`` ""), no positions, no samples. It counts in the list, the calendar, the totals, the
    streaks and the fitness model; it has no curves, no route, no charts and no records. Its source's entry
    (``SourceRecord.activity``) holds its identity and the source's name and rating."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    start_time = models.DateTimeField()  # UTC
    # The offset from UTC the device recorded, in minutes (the engine's Activity.utc_offset_min). None: the
    # file recorded none, and the athlete's home zone decides the day. No local date is stored: for a file
    # without an offset it would go stale when the home zone changes. Which day: days.day_of.
    utc_offset_min = models.SmallIntegerField(null=True, blank=True)
    sport = models.TextField(null=True, blank=True)  # as the file says (without a file: as the source's list)
    sub_sport = models.TextField(null=True, blank=True)
    family = models.CharField(max_length=16, choices=choices(SPORT_FAMILIES))
    indoor = models.BooleanField()
    # True: it came from a file (``ActivitySource``). False: a workout without a file (see above).
    has_file = models.BooleanField(default=True)
    # The engine's Summary. Without a file: the source's elapsed and moving time, each None when the source
    # gave none that reads cleanly (never both: ``training.entered``).
    elapsed_s = models.FloatField(null=True, blank=True)
    timer_s = models.FloatField(null=True, blank=True)
    distance_m = models.FloatField(null=True, blank=True)
    distance_source = models.CharField(max_length=16)
    ascent_m = models.FloatField(null=True, blank=True)
    descent_m = models.FloatField(null=True, blank=True)
    avg_speed_mps = models.FloatField(null=True, blank=True)
    avg_heart_rate = models.FloatField(null=True, blank=True)
    max_heart_rate = models.FloatField(null=True, blank=True)
    avg_power = models.FloatField(null=True, blank=True)
    max_power = models.FloatField(null=True, blank=True)
    avg_cadence = models.FloatField(null=True, blank=True)
    has_gps = models.BooleanField()
    sample_count = models.IntegerField()
    # The second-by-second streams: one compressed numpy file next to the raw file (relative path).
    streams_path = models.CharField(max_length=255)
    engine_version = models.CharField(max_length=32)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            _id_athlete("training_activity_id_athlete"),
            models.CheckConstraint(condition=Q(family__in=list(SPORT_FAMILIES)),
                                   name="training_activity_family_known"),
            models.CheckConstraint(condition=_relative_path("streams_path"),
                                   name="training_activity_streams_relative"),
            # A workout from a file has its summary's times and a streams file; one without a file has no
            # streams, no samples, no positions, and at least one of its two times.
            models.CheckConstraint(
                condition=Q(has_file=True, elapsed_s__isnull=False, timer_s__isnull=False)
                & ~Q(streams_path="")
                | (Q(has_file=False, streams_path="", sample_count=0, has_gps=False)
                   & (Q(elapsed_s__isnull=False) | Q(timer_s__isnull=False))),
                name="training_activity_file_or_entered"),
            # The engine's bounds (trailden_engine.days): UTC-12:00 to UTC+14:00, in 15-minute steps.
            models.CheckConstraint(
                condition=Q(utc_offset_min__isnull=True)
                | (Q(utc_offset_min__gte=MIN_OFFSET_MIN) & Q(utc_offset_min__lte=MAX_OFFSET_MIN)
                   & Q(Exact(F("utc_offset_min") % OFFSET_STEP_MIN, 0))),
                name="training_activity_offset_plausible"),
        ]
        indexes = [models.Index(fields=["athlete", "start_time"], name="training_activity_start")]  # noqa: RUF012

    def __str__(self) -> str:
        return f"Activity {self.pk}"


class ActivitySource(models.Model):
    """A raw file of an activity: one row per file that is this workout (the same recording from two sources
    is one workout with two files: ``training.merge``).

    ``primary``: the one file the workout's values and streams come from, **exactly one per workout that has
    files**, and the database says so: at most one by the partial unique index below, at least one by a
    constraint trigger checked at the commit (migration 0009: a transaction may take the primary from one
    file and give it to another). Which one: the best-ranked source the engine read (``merge_store``).
    ``fields``: the parts it gave (``codes.SOURCE_FIELDS``: all of them for the primary, none for another
    file). ``tier``: why the file is in this workout, the merge's code (``alone``: its only content;
    ``same_file_id``: joined by the FIT file_id; ``same_source_twice``: the workout needed the join of the
    same workout twice in one export), so a later review or split needs nothing new."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, related_name="sources")
    # A raw file gives at most one activity.
    raw_file = models.OneToOneField(RawFile, on_delete=models.PROTECT, related_name="source")
    fields = models.JSONField(default=list)
    primary = models.BooleanField(default=True)
    tier = models.CharField(max_length=24, default=TIER_ALONE, choices=choices(FILE_TIERS))
    created_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["activity"], condition=Q(primary=True),
                                    name="training_activitysource_one_primary"),
            models.CheckConstraint(condition=Q(tier__in=list(FILE_TIERS)),
                                   name="training_activitysource_tier_known"),
        ]

    def __str__(self) -> str:
        return f"ActivitySource {self.pk}"


class ActivityEdit(models.Model):
    """The athlete's own values for one activity. Never written by an import or a recompute.

    ``sport_override`` names a sport family (the engine's: ``run``, ``ride``, ``strength`` ...): the load is
    worked out per family, so that is what an override has to say. ``rpe`` is the CR-10 rating of the session
    (strength is scored by it).

    ``records_choice`` (swim records fix, part 2): what he said about the workout's records, apart from the
    form's three (``processing.set_records_choice``): ``""`` nothing, ``fine`` (he checked it: its records
    are real) or ``left_out`` (in no record, "longest" included: ``records.stored_items``). A row may hold
    this alone, and it is still his edit: the merge never deletes it (``merge_store.edited``). The database's
    default is ``""`` too, so a release before this one can still write an edit row on a database that has the
    column.

    ``not_training``: he said the workout is no training (``processing.set_not_training``): it stays in the
    lists and on the heatmap and counts for nothing (``is_training``, the one rule). Kept as
    ``records_choice`` is: by the form, by the merge, and with a database default."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    activity = models.OneToOneField(Activity, on_delete=models.CASCADE, related_name="edit")
    name = models.TextField(blank=True)
    sport_override = models.CharField(max_length=16, blank=True, choices=choices(SPORT_FAMILIES))
    rpe = models.FloatField(null=True, blank=True)
    records_choice = models.CharField(max_length=16, blank=True, default=RECORDS_AS_THEY_ARE,
                                      db_default=RECORDS_AS_THEY_ARE, choices=choices(RECORDS_CHOICES))
    not_training = models.BooleanField(default=False, db_default=False)
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.CheckConstraint(
                condition=Q(sport_override="") | Q(sport_override__in=list(SPORT_FAMILIES)),
                name="training_edit_sport_known"),
            models.CheckConstraint(condition=Q(rpe__isnull=True) | (Q(rpe__gt=0) & Q(rpe__lte=10)),
                                   name="training_edit_rpe_range"),
            models.CheckConstraint(condition=Q(records_choice__in=list(RECORDS_CHOICES)),
                                   name="training_edit_records_choice_known"),
        ]

    def __str__(self) -> str:
        return f"ActivityEdit {self.pk}"


class SourceRecord(models.Model):
    """One entry of a source's own list of workouts: for now a row of Strava's ``activities.csv``. It holds
    the source's id for the workout and the source's **name** for it, kept apart from the athlete's own
    (``ActivityEdit.name``), so his edit always wins and a re-import or a merge can tell the two apart.

    ``raw_file``: the stored file with this entry's file content, when it has one. That may be a file another
    source stored first (the same content): the entry still names it. Several entries can name one file (the
    same recording uploaded twice); which name a page shows is a fixed rule (``activities_read``). ``name`` is
    the name after the edit form's rule (``names.checked_source_name``): ``""`` when the source gave none or
    the rule refused it.

    ``activity``: the workout of this entry when it has **no file** (entered by hand: importer part 2). Never
    both a file and such a workout. Other entries may share the workout: one of another source (the same
    simple workout in both lists: the merge's ``entered_pair``) and, since importer part 4b, one of the same
    source (the same workout twice in one list: ``same_source_twice``; until then the database allowed one
    entry per workout and connection); ``tier`` says why. ``entered``: what **this** entry's list said of the
    workout (``entered.to_stored``), kept also when the workout shows another entry's values, so the merge
    can decide again and a later split needs nothing new. ``perceived_exertion``: the source's rating of
    the session (CR-10), kept for such a workout only (its load counts it unless the athlete gave his own:
    ``ActivityEdit.rpe``); an entry with a file keeps its name only (Ákos, 8 Dec)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    connection = models.ForeignKey(SourceConnection, on_delete=models.PROTECT, related_name="records")
    source_id = models.CharField(max_length=200)  # the source's own id for the workout (never logged)
    raw_file = models.ForeignKey(RawFile, on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="source_records")
    # Set to NULL when the workout is deleted: a later import of the entry then makes it again.
    activity = models.ForeignKey(Activity, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="source_records")
    name = models.TextField(blank=True)
    perceived_exertion = models.FloatField(null=True, blank=True)
    entered = models.JSONField(null=True, blank=True)  # this entry's own list values (no file); None: none
    # The list calls the entry a ride on an electric bike (Strava's types; its file often says "cycling"). The
    # progress answers leave such a ride out of the comparisons (``progress``); nothing else reads it.
    e_bike = models.BooleanField(default=False, db_default=False)
    tier = models.CharField(max_length=24, default=TIER_ALONE, choices=choices(RECORD_TIERS))
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "connection", "source_id"],
                                    name="training_sourcerecord_one_per_id"),
            models.CheckConstraint(condition=~Q(source_id=""), name="training_sourcerecord_id_given"),
            models.CheckConstraint(condition=Q(tier__in=list(RECORD_TIERS)),
                                   name="training_sourcerecord_tier_known"),
            models.CheckConstraint(condition=Q(raw_file__isnull=True) | Q(activity__isnull=True),
                                   name="training_sourcerecord_file_or_workout"),
            models.CheckConstraint(
                condition=Q(perceived_exertion__isnull=True)
                | (Q(raw_file__isnull=True) & Q(perceived_exertion__gt=0) & Q(perceived_exertion__lte=10)),
                name="training_sourcerecord_rating"),
        ]

    def __str__(self) -> str:
        return f"SourceRecord {self.pk}"  # never the source's id or name: they would end up in logs


class ActivityCurves(models.Model):
    """The activity's mean-maximal curves, ``curves_of(...).to_dict()``: also what the thresholds are
    estimated from."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    activity = models.OneToOneField(Activity, on_delete=models.CASCADE, related_name="curves")
    family = models.CharField(max_length=16, choices=choices(SPORT_FAMILIES))  # the one used (edits count)
    data = models.JSONField()
    engine_version = models.CharField(max_length=32)
    computed_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    def __str__(self) -> str:
        return f"ActivityCurves {self.pk}"


class ActivityLoad(models.Model):
    """The activity's load: the engine's result (``to_dict()``) as jsonb, the picked numbers as columns."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    # One load row per activity.
    activity = models.OneToOneField(Activity, on_delete=models.CASCADE, related_name="load")
    family = models.CharField(max_length=16, choices=choices(SPORT_FAMILIES))
    picked_method = models.CharField(max_length=24, choices=choices(METHODS))
    picked_points = models.FloatField()
    picked_confidence = models.CharField(max_length=8, choices=choices(CONFIDENCES))
    # The valid_from of the threshold set that was used (None: no threshold was in force yet).
    thresholds_valid_from = models.DateTimeField(null=True, blank=True)
    data = models.JSONField()
    engine_version = models.CharField(max_length=32)
    computed_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.CheckConstraint(condition=Q(picked_points__gte=0) & Q(picked_points__lt=INFINITY),
                                   name="training_load_points_finite"),
            models.CheckConstraint(condition=Q(picked_method__in=list(METHODS)),
                                   name="training_load_method_known"),
            models.CheckConstraint(condition=Q(picked_confidence__in=list(CONFIDENCES)),
                                   name="training_load_confidence_known"),
        ]

    def __str__(self) -> str:
        return f"ActivityLoad {self.pk}"


def _offset_plausible(name: str) -> models.CheckConstraint:
    """An offset is none, or from UTC-12:00 to UTC+14:00 in 15-minute steps (the engine's bounds)."""
    return models.CheckConstraint(
        condition=Q(utc_offset_min__isnull=True)
        | (Q(utc_offset_min__gte=MIN_OFFSET_MIN) & Q(utc_offset_min__lte=MAX_OFFSET_MIN)
           & Q(Exact(F("utc_offset_min") % OFFSET_STEP_MIN, 0))),
        name=name)


class BestEffort(models.Model):
    """Stage A of the records (step 5c): what one activity gives to them, ``efforts_of(...).to_dict()``.

    The plan's ``BestEffort``, as **one row per activity** (our choice): the engine works out an activity's
    best efforts together (every distance, every duration, its own totals) and stage B reads them together,
    so one jsonb per activity is what is written and read; a row per effort would only be split up and put
    together again. The columns next to the jsonb are copies of the result's own values, the ones streaks
    and totals read (``records_read``), so a page never parses ten years of jsonb. Written with the curves
    (``processing.derive``); a threshold recompute leaves it (the efforts don't depend on thresholds)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    activity = models.OneToOneField(Activity, on_delete=models.CASCADE, related_name="best_efforts")
    family = models.CharField(max_length=16, choices=choices(SPORT_FAMILIES))  # the one used (edits count)
    start = models.DateTimeField()  # the result's start (UTC): its day, week, year and record keys
    utc_offset_min = models.SmallIntegerField(null=True, blank=True)  # the result's: the watch's offset
    distance_m = models.FloatField(null=True, blank=True)  # the cleaned distance; None: none
    moving_s = models.IntegerField()  # training seconds
    climb_m = models.FloatField(null=True, blank=True)  # None: no altitude
    data = models.JSONField()
    engine_version = models.CharField(max_length=32)
    settings_version = models.CharField(max_length=32)  # ``EffortSettings.version()``
    computed_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.CheckConstraint(condition=Q(family__in=list(SPORT_FAMILIES)),
                                   name="training_besteffort_family_known"),
            models.CheckConstraint(condition=Q(moving_s__gte=0), name="training_besteffort_moving"),
            models.CheckConstraint(
                condition=(Q(distance_m__isnull=True) | (Q(distance_m__gte=0) & Q(distance_m__lt=INFINITY)))
                & (Q(climb_m__isnull=True) | (Q(climb_m__gte=0) & Q(climb_m__lt=INFINITY))),
                name="training_besteffort_sums"),
            _offset_plausible("training_besteffort_offset_plausible"),
        ]

    def __str__(self) -> str:
        return f"BestEffort {self.pk}"


class ActivityRoute(models.Model):
    """The route line of one activity: the engine's ``route_of(...).to_dict()`` (``trailden_engine.display``),
    what its map and the heatmap draw. Named after the engine's result, as ``ActivityCurves`` and
    ``ActivityLoad`` are (our choice; the plan names no table for it). Written with the best efforts
    (``routes.store_route``); a threshold recompute leaves it.

    **One row per activity, also when it has no route** (no position at all, or nothing that makes a line):
    then ``detail``, ``overview`` and the box are all None. So "worked out, no route" (a row) differs from
    "not worked out yet" (no row).

    **The two lines are two columns** (each a ``RouteLine.to_dict()``: its tolerance and its segments), so
    the heatmap reads ``overview`` and never loads ``detail`` (``display_read``). The rest of the result is
    plain columns: the box (``south``, ``west``, ``north``, ``east``: a heatmap filters on it), ``indoor``
    (the heatmap leaves indoor workouts out), ``family`` (the one used: edits count), the grid's length, the
    counts, the versions. ``routes.route_dict`` puts ``to_dict()`` back together.

    **It holds positions**: where the athlete trains. They never go into a log line, an error, a job's
    arguments or a report; the row prints as its id. Longitudes are continuous along a workout: one that
    crosses the date line has values past ±180, and so can its box (no range check on them).

    **The map's squares its detail line was in** (``squares``: the engine's ``packed``, four bytes each;
    empty: none) are written with the line and are positions too. They say which grid they are of
    (``squares_grid``) and which line they were made from (``squares_line``: that line's ``computed_at``),
    and count only when both are this row's (``explored.fresh``): a release without these columns may write
    a new line beside them. None with a grid: the line could not be read."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    activity = models.OneToOneField(Activity, on_delete=models.CASCADE, related_name="route")
    family = models.CharField(max_length=16, choices=choices(SPORT_FAMILIES))  # the one used (edits count)
    indoor = models.BooleanField()  # a virtual ride with positions: its own page only, never the heatmap
    seconds = models.IntegerField()  # the length of the activity's 1 Hz grid
    # The box of the training segments (of the cut ones when there is nothing else), in degrees. All None: no
    # route.
    south = models.FloatField(null=True, blank=True)
    west = models.FloatField(null=True, blank=True)
    north = models.FloatField(null=True, blank=True)
    east = models.FloatField(null=True, blank=True)
    detail = models.JSONField(null=True, blank=True)  # the line for the workout's map (3 m); None: no route
    overview = models.JSONField(null=True, blank=True)  # the line for the heatmap (25 m); None: no route
    counts = models.JSONField(default=dict)  # whole numbers by fixed name (the engine's ``COUNT_*``)
    engine_version = models.CharField(max_length=32)
    settings_version = models.CharField(max_length=32)  # ``RouteSettings.version()``
    computed_at = models.DateTimeField(default=timezone.now)
    squares = models.BinaryField(null=True, blank=True)
    squares_grid = models.CharField(max_length=16, blank=True, default="", db_default="")  # ``GRID_VERSION``
    squares_line = models.DateTimeField(null=True, blank=True)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.CheckConstraint(condition=Q(family__in=list(SPORT_FAMILIES)),
                                   name="training_route_family_known"),
            models.CheckConstraint(condition=Q(seconds__gte=0), name="training_route_seconds"),
            # The engine's rules for a box: four numbers or none; south not above north, both within ±90;
            # west not above east; all finite (NaN fails every comparison but its own). No range on west and
            # east (the date line). Each side is asked to be there: a comparison with NULL is NULL, which a
            # check lets pass.
            models.CheckConstraint(
                condition=Q(south__isnull=True, west__isnull=True, north__isnull=True, east__isnull=True)
                | (Q(south__isnull=False, west__isnull=False, north__isnull=False, east__isnull=False)
                   & Q(south__gte=-90.0) & Q(south__lte=F("north")) & Q(north__lte=90.0)
                   & Q(west__gt=-INFINITY) & Q(west__lte=F("east")) & Q(east__lt=INFINITY)),
                name="training_route_box"),
            # A route has both lines and a box; no route has none of them.
            models.CheckConstraint(
                condition=Q(detail__isnull=True, overview__isnull=True, south__isnull=True)
                | Q(detail__isnull=False, overview__isnull=False, south__isnull=False),
                name="training_route_lines"),
        ]

    def __str__(self) -> str:
        return f"ActivityRoute {self.pk}"  # never a position: it would end up in logs


class ActivityProgress(models.Model):
    """What one workout from a file says about his level: the engine's ``ActivityMarkers.to_dict()``
    (``progress.markers_of``: output per heart beat on steady stretches, the pace of a swim). Written with the
    best efforts (``progress.store``). One row per workout with a file, also when nothing in it can be
    compared (the reasons are in it): no row means "its file is still to be read"
    (``progress.read_missing``). A workout without a file has none (``by_hand`` is made with the answers).

    It holds health data and a sensor's word: never in a log, and the row prints as its id."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    # The database's own foreign key is the one on (activity, athlete) of migration 0019, with ON DELETE
    # CASCADE: the release before this table deletes a workout without knowing its row here.
    activity = models.OneToOneField(Activity, on_delete=models.CASCADE, related_name="progress",
                                    db_constraint=False)
    family = models.CharField(max_length=16, choices=choices(SPORT_FAMILIES))  # the one used (edits count)
    data = models.JSONField()
    settings_version = models.CharField(max_length=32)  # ``MarkerSettings.version()``: the engine's is in it
    computed_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.CheckConstraint(condition=Q(family__in=list(SPORT_FAMILIES)),
                                   name="training_progress_family_known"),
        ]

    def __str__(self) -> str:
        return f"ActivityProgress {self.pk}"


class ProgressAnswers(models.Model):
    """The answers of the page "Progress", as the worker last worked them out (``progress.refresh``): one row
    per athlete. ``as_of``: the Monday they were asked for (only workouts before it count). ``made_from``: a
    hash of the workouts and rows they were made from; ``made_with``: the versions of the engine's settings
    and of ``data``'s layout. Either differs from now: worked out again."""

    athlete = models.OneToOneField(Athlete, on_delete=models.PROTECT, related_name="+")
    as_of = models.DateTimeField()
    made_from = models.CharField(max_length=64)
    made_with = models.CharField(max_length=96)
    data = models.JSONField()
    computed_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    def __str__(self) -> str:
        return f"ProgressAnswers {self.pk}"


class ProgressDue(models.Model):
    """The answers of the page "Progress" have to be worked out since ``since``. The worker writes it before
    it works them out, or when it finds files still to be read for them, and deletes it with the new answers
    (``progress.refresh``). So whatever goes wrong, also a worker that dies, leaves it there: after
    ``progress.FAILING_AFTER`` the page and Status say so."""

    athlete = models.OneToOneField(Athlete, on_delete=models.PROTECT, related_name="+")
    since = models.DateTimeField()

    objects = ScopedQuerySet.as_manager()

    def __str__(self) -> str:
        return f"ProgressDue {self.pk}"


class Achievement(models.Model):
    """Stage B of the records (step 5c): one ``RecordEntry`` of the engine, kept by its key.

    One row per athlete and ``key``, ever (our choice): a key that is no longer made (an older import pushed
    the activity below the third place, its sport changed, it was deleted) is **retired** (``retired_at``),
    not deleted, and comes back in place, with its first ``found_at``, when it is made again.
    So a key is announced at most once (``announced`` is decided once, when it is first found:
    ``records.is_fresh``). Only ``records.py`` writes them, under the athlete's lock. The key is a hash of
    things that can be guessed: like the value, it never goes into a log line, an error or a job's arguments.

    ``activity`` is set to NULL when its activity is deleted (the records job, which the deletion marks, then
    retires the row), so a re-import of the same file finds its key again and does not announce it twice. The
    pages read only rows that are not retired and have an activity (``records_read``)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    activity = models.ForeignKey(Activity, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="achievements")
    key = models.CharField(max_length=32)
    family = models.CharField(max_length=16, choices=choices(SPORT_FAMILIES))
    effort = models.CharField(max_length=64)  # "distance:5k", "duration:power:300", "longest:distance" ...
    period = models.CharField(max_length=16)  # "all" or "year:<year>"
    start = models.DateTimeField()  # the activity's start (UTC)
    day = models.DateField()  # its local day (``days.day_of``'s rule)
    value = models.FloatField()  # as measured: seconds, W, m/s or metres
    # A pool swim's distance entry only (``value`` is its swim time, the rests at the wall left out): the race
    # clock's time for the same distance, in seconds, the rests in. None: every other entry. Shown next to the
    # value; it ranks nothing.
    race_s = models.FloatField(null=True, blank=True)
    score = models.BigIntegerField()  # the same in the whole steps ranks compare
    rank_at_time = models.IntegerField()
    rank_now = models.IntegerField()
    engine_version = models.CharField(max_length=32)
    settings_version = models.CharField(max_length=32)  # ``RecordSettings.version()``
    found_at = models.DateTimeField()  # when the key was first found: never changed
    announced = models.BooleanField()  # a "new" entry for the pages: decided once, when first found
    retired_at = models.DateTimeField(null=True, blank=True)  # None: made by the last pass
    updated_at = models.DateTimeField()  # when the stored values last changed

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "key"], name="training_achievement_one_per_key"),
            models.CheckConstraint(condition=Q(key__regex=r"^[0-9a-f]{32}$"),
                                   name="training_achievement_key"),
            models.CheckConstraint(condition=Q(family__in=list(SPORT_FAMILIES)),
                                   name="training_achievement_family_known"),
            models.CheckConstraint(condition=Q(period__regex=r"^(all|year:[0-9]{4})$"),
                                   name="training_achievement_period"),
            models.CheckConstraint(condition=Q(rank_at_time__gte=1) & Q(rank_now__gte=F("rank_at_time")),
                                   name="training_achievement_ranks"),
            models.CheckConstraint(
                condition=Q(race_s__isnull=True) | (Q(race_s__gt=0) & Q(race_s__lt=INFINITY)),
                name="training_achievement_race_clock"),
        ]
        indexes = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.Index(fields=["athlete", "family", "period"], name="training_achievement_list"),
            models.Index(fields=["athlete", "found_at"], name="training_achievement_found"),
        ]

    def __str__(self) -> str:
        return f"Achievement {self.pk}"  # never the key: it would end up in logs


class ThresholdEntry(models.Model):
    """One value the athlete set: the engine's ``ThresholdEntry``, column for column.

    Typed in (basis ``manual``), or an accepted suggestion (basis ``accepted_suggestion``, with the Monday the
    suggestion was made; its key and value are the entry's own, as the engine requires). The checks below are
    the engine's rules for one entry. The rules across entries (a threshold heart rate under its max) are
    checked by the engine before anything is written."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    key = models.CharField(max_length=32, choices=choices(THRESHOLD_KEYS))
    value = models.FloatField()
    valid_from = models.DateTimeField()
    basis = models.CharField(max_length=24, choices=choices(THRESHOLD_BASES))
    confidence = models.CharField(max_length=8, choices=choices(CONFIDENCES))
    suggestion_made_at = models.DateTimeField(null=True, blank=True)
    back_dated = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "key", "valid_from"],
                                    name="training_threshold_one_per_key_and_instant"),
            models.CheckConstraint(condition=Q(key__in=list(THRESHOLD_KEYS)), name="training_threshold_key"),
            models.CheckConstraint(condition=Q(value__gt=0) & Q(value__lt=INFINITY),
                                   name="training_threshold_value"),
            models.CheckConstraint(condition=Q(confidence__in=list(CONFIDENCES)),
                                   name="training_threshold_confidence"),
            models.CheckConstraint(
                condition=Q(basis=BASIS_MANUAL, suggestion_made_at__isnull=True, confidence="high",
                            back_dated=False)
                | (Q(basis=BASIS_ACCEPTED, suggestion_made_at__isnull=False) & ~Q(confidence="low")),
                name="training_threshold_basis"),
        ]

    def __str__(self) -> str:
        return f"ThresholdEntry {self.pk}"


class Dismissal(models.Model):
    """A suggestion the athlete said no to: the engine's ``Dismissal``, column for column."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    key = models.CharField(max_length=32, choices=choices(THRESHOLD_KEYS))
    value = models.FloatField()
    at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "key", "value", "at"], name="training_dismissal_once"),
            models.CheckConstraint(condition=Q(key__in=list(THRESHOLD_KEYS)), name="training_dismissal_key"),
            models.CheckConstraint(condition=Q(value__gt=0) & Q(value__lt=INFINITY),
                                   name="training_dismissal_value"),
        ]

    def __str__(self) -> str:
        return f"Dismissal {self.pk}"


class LoadRecomputeMark(models.Model):
    """The earliest instant from which an athlete's load must be worked out again (a threshold changed).

    The recompute job reads and clears it under the athlete's lock. It is kept here, not in the job's
    arguments, because a job's arguments are logged and this instant can be a workout's start."""

    athlete = models.OneToOneField(Athlete, on_delete=models.PROTECT, related_name="+")
    since = models.DateTimeField()

    objects = ScopedQuerySet.as_manager()

    def __str__(self) -> str:
        return f"LoadRecomputeMark {self.pk}"


class FitnessRecomputeMark(models.Model):
    """The earliest local day from which an athlete's fitness rows (``MetricSnapshot``) must be worked out
    again: a load or the day of a workout changed (``fitness.mark_from``). ``since`` None: the whole history.

    The fitness job reads and clears it under the athlete's lock. It is kept here, not in the job's arguments,
    because a job's arguments are logged and a day is a hint at the athlete's life. At most one row per
    athlete: a later change only moves ``since`` to the earlier day, so an import of a year leaves one
    mark."""

    athlete = models.OneToOneField(Athlete, on_delete=models.PROTECT, related_name="+")
    since = models.DateField(null=True, blank=True)

    objects = ScopedQuerySet.as_manager()

    def __str__(self) -> str:
        return f"FitnessRecomputeMark {self.pk}"  # never the day: it would end up in logs


class RecordsRecomputeMark(models.Model):
    """An athlete's records (``Achievement``) must be worked out again: a stage-A row was written or removed,
    the home zone moved a workout's day, or the settings or the engine version changed
    (``records.mark_stale``). The row is the mark: it holds nothing, because the job always works out the
    whole history (a tenth of a second for ten years). At most one per athlete; the records job deletes it."""

    athlete = models.OneToOneField(Athlete, on_delete=models.PROTECT, related_name="+")

    objects = ScopedQuerySet.as_manager()

    def __str__(self) -> str:
        return f"RecordsRecomputeMark {self.pk}"


class AthleteProfile(models.Model):
    """The athlete's own settings for the training app. At most one row; no row means the defaults.

    ``home_time_zone``: a named IANA zone (``Europe/Budapest`` unless changed). It decides the day of a
    workout whose file recorded no offset (``days.day_of``). It is checked whenever the row is saved
    (``save``, and so ``days.set_home_zone``); the database checks its shape. Changing it rewrites no
    workout: the day is worked out each time it is asked for. Only the fitness rows of the days it moves are
    worked out again, by a job (``days.set_home_zone``)."""

    athlete = models.OneToOneField(Athlete, on_delete=models.PROTECT, related_name="+")
    home_time_zone = models.CharField(max_length=MAX_ZONE_NAME, default=DEFAULT_HOME_ZONE)
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.CheckConstraint(
                condition=Q(home_time_zone__regex=ZONE_NAME_SHAPE) & ~Q(home_time_zone__in=list(NOT_A_PLACE)),
                name="training_profile_zone_shape"),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        checked_zone(self.home_time_zone)  # raises ZoneRefused: a name that is not a zone is never stored
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"AthleteProfile {self.pk}"  # never the zone: it would end up in logs


class MetricSnapshot(models.Model):
    """Long and narrow (named in the plan): one number per day, scope and key, e.g. fitness of all sports.

    The engine's fitness, fatigue and form rows (``trailden_engine.fitness.rows_of``): one ``MetricRow`` per
    row, column for column, its explanation as it is. Only ``fitness.py`` writes them, under the athlete's
    lock. Every change of a load or of a workout's day marks the athlete's rows as stale from that day
    (``FitnessRecomputeMark``), and the fitness job works them out again from there. The rows run from the
    first workout's day to the last workout's day; the rest days after it, up to today, are worked out when
    they are read (``fitness_read.series``), never stored by a clock.

    A ``date`` is the local day of ``days.day_of``: the recorded offset, else the athlete's home zone. A
    change of the home zone marks the first day it moves (``days.set_home_zone``)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    date = models.DateField()
    # "all" (every sport summed: the classic number), or "sport:<family>", such as "sport:run".
    scope = models.CharField(max_length=32)
    key = models.CharField(max_length=64)
    value = models.FloatField()
    low = models.FloatField(null=True, blank=True)
    high = models.FloatField(null=True, blank=True)
    model_version = models.CharField(max_length=32)
    explanation = models.JSONField(default=dict)  # fixed codes and numbers only
    computed_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "date", "scope", "key"],
                                    name="training_metric_one_per_day"),
        ]

    def __str__(self) -> str:
        return f"MetricSnapshot {self.pk}"


class GarminSync(models.Model):
    """The Garmin sync of one athlete (``garmin_sync``): his switch, when it may ask Garmin again, how far it
    has come and how the last run ended. All of it is here, not in the worker's memory, so a wait Garmin asked
    for holds over a restart. Counts, times and fixed codes only: nothing of a workout.

    Garmin's key belongs to one person, so at most one athlete has it on (the constraint)."""

    athlete = models.OneToOneField(Athlete, on_delete=models.PROTECT, related_name="+")
    enabled = models.BooleanField(default=False)
    asked_at = models.DateTimeField(null=True, blank=True)  # "Sync now" pressed, not begun yet
    started_at = models.DateTimeField(null=True, blank=True)  # a run is on (or was killed: an old time)
    next_at = models.DateTimeField(null=True, blank=True)  # the next regular run (None: at once)
    # No request before this, not even on "Sync now": Garmin refused us, or said how long to wait.
    hold_until = models.DateTimeField(null=True, blank=True)
    refusals = models.PositiveSmallIntegerField(default=0)  # in a row: the wait grows with them
    outages = models.PositiveSmallIntegerField(default=0)  # in a row: no answer, a failing one, or cut off
    window_from = models.DateField(null=True, blank=True)  # catching up from this day (None: up to date)
    synced_to = models.DateField(null=True, blank=True)  # the day of the last complete run
    looked_back_on = models.DateField(null=True, blank=True)  # the day of the last longer look back
    units_backed = models.BooleanField(default=False)  # files showed that the list is in seconds and metres
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_ok_at = models.DateTimeField(null=True, blank=True)
    failing_since = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=32, blank=True, choices=choices(tuple(r.value for r in SyncResult)))
    counts = models.JSONField(default=dict)  # SYNC_COUNTS of the last run
    came_total = models.PositiveIntegerField(default=0)  # workouts that came since it was first turned on
    key_mark = models.CharField(max_length=16, blank=True)  # tells a replaced key from the refused one

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["enabled"], condition=Q(enabled=True),
                                    name="training_garminsync_one_on"),
            models.CheckConstraint(condition=Q(result__in=[r.value for r in SyncResult]),
                                   name="training_garminsync_result_known"),
        ]

    def __str__(self) -> str:
        return f"GarminSync {self.pk}"


class GarminSyncItem(models.Model):
    """A workout in Garmin's list that didn't simply come in: its download failed, or it has no recording. The
    row goes when the workout comes. It keeps what the import needs to try again without asking for the list:
    the start, the title (the rule of ``names``) and, for a workout without a file, the list's own values
    (``entered.to_stored``)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    source_id = models.CharField(max_length=200)  # Garmin's id (never logged)
    status = models.CharField(max_length=16, choices=choices(tuple(s.value for s in SyncItemStatus)))
    code = models.CharField(max_length=32, choices=choices(SYNC_ITEM_CODES))
    tries = models.PositiveSmallIntegerField(default=0)
    next_try_at = models.DateTimeField(null=True, blank=True)
    start_time = models.DateTimeField(null=True, blank=True)  # as Garmin's list says it (None: unreadable)
    name = models.TextField(blank=True)
    entered = models.JSONField(null=True, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "source_id"], name="training_syncitem_one_per_id"),
            models.CheckConstraint(condition=Q(status__in=[s.value for s in SyncItemStatus]),
                                   name="training_syncitem_status_known"),
            models.CheckConstraint(condition=Q(code__in=list(SYNC_ITEM_CODES)),
                                   name="training_syncitem_code_known"),
        ]

    def __str__(self) -> str:
        return f"GarminSyncItem {self.pk}"  # never Garmin's id or the title: they would end up in logs


class BodyMeasurement(models.Model):
    """A weight he typed in (``source`` "typed"), in kilograms to the gram: the ``day`` alone, at most one a
    day; for its day it wins over the scale's.

    **The scale's own are in ``ScaleWeight``, sealed.** Up to v0.7.0 they were here, in the clear (``source``
    "withings"), and that release still writes them here when it runs on this database: the shape stays
    allowed for it. This one reads none of them, and seals what it finds (``sealing.move_clear``)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    source = models.CharField(max_length=16, choices=choices(tuple(s.value for s in WeightSource)))
    source_id = models.BigIntegerField(null=True, blank=True)
    measured_at = models.DateTimeField(null=True, blank=True)
    day = models.DateField(null=True, blank=True)
    kilograms = models.DecimalField(max_digits=6, decimal_places=3)
    # First not found in a complete list of Withings' then. Gone only when a later list lacks it too.
    missing_since = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "source_id"], name="training_body_one_per_source_id"),
            models.UniqueConstraint(fields=["athlete", "day"], name="training_body_one_typed_a_day"),
            models.CheckConstraint(
                condition=(Q(source=WeightSource.WITHINGS.value, source_id__isnull=False,
                             measured_at__isnull=False, day__isnull=True)
                           | Q(source=WeightSource.TYPED.value, source_id__isnull=True,
                               measured_at__isnull=True, day__isnull=False)),
                name="training_body_source_shape"),
            models.CheckConstraint(condition=Q(kilograms__gte=20) & Q(kilograms__lte=400),
                                   name="training_body_weight_possible"),
        ]

    def __str__(self) -> str:
        return f"BodyMeasurement {self.pk}"  # never the weight, nor its day


class ScaleWeight(models.Model):
    """A weight of his Withings scale, **encrypted** (``training.sealing``). ``sealed`` opens only as this
    athlete's and this entry's, with the server's key.

    In the clear, because rows are matched and put in order by them: ``source_id``, Withings' id of the entry,
    so nothing doubles, and ``measured_at``, its moment in UTC. **Its local day is not stored**: it is worked
    out when it is read, in his home zone (``training.weight``), as a workout's is."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    source_id = models.BigIntegerField()
    measured_at = models.DateTimeField()
    sealed = models.BinaryField()
    # First not found in a complete list of Withings' then. Gone only when a later list lacks it too.
    missing_since = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "source_id"], name="training_scale_one_per_source_id"),
        ]

    def __str__(self) -> str:
        return f"ScaleWeight {self.pk}"


class MatNight(models.Model):
    """One time in bed on his Withings mat, a night or a nap, **encrypted** (``training.sealing``): its start
    and end, its zone and every number. ``sealed`` opens only as this athlete's and this entry's, with the
    server's key. What makes a night, and its day, is worked out when it is read (``training.sleep``).

    In the clear, because rows are matched and cut out by them: ``source_id``, Withings' id of the entry, and
    ``ended_on``, the date (UTC) it ended on, no time."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    source_id = models.BigIntegerField()
    ended_on = models.DateField()
    sealed = models.BinaryField()
    # First not found in a complete list of Withings' then. Gone only when a later list lacks it too.
    missing_since = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "source_id"], name="training_mat_one_per_source_id"),
        ]
        indexes = [  # noqa: RUF012 (the same)
            models.Index(fields=["athlete", "ended_on"], name="training_mat_by_day"),
        ]

    def __str__(self) -> str:
        return f"MatNight {self.pk}"


class HealthEntry(models.Model):
    """One value he typed in on the page "Health", **encrypted** (``training.sealing``). ``sealed`` opens only
    as this athlete's, of this kind and day and with this ``number``, with the server's key.

    In the clear are what it is (``kind``), the ``day`` it was measured and when it was typed in, because the
    rows are chosen by them, and ``number``, a random one. A new value never takes the place of an older one.

    **No other copy of it exists**: a weight or a night of Withings' can be fetched again, this can't. With
    the key lost he has to type it again."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=16, choices=choices(tuple(k.value for k in HealthKind)))
    day = models.DateField()
    number = models.BigIntegerField()
    sealed = models.BinaryField()
    created_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "number"], name="training_health_one_per_number"),
            models.CheckConstraint(condition=Q(kind__in=[k.value for k in HealthKind]),
                                   name="training_health_kind_known"),
        ]

    def __str__(self) -> str:
        return f"HealthEntry {self.pk}"  # never what it is, nor its day


def mask_on_s(use_s: int, whole: bool, machine_use_min: int | None) -> int:
    """How long the mask was on in a night with the ResMed machine. When recordings of it could not be read
    (it isn't whole, and they hold clearly less than the machine's own time), the machine's own time."""
    own = (machine_use_min or 0) * 60
    return own if not whole and own - use_s > MachineNight.RECORDINGS_MISSING_S else use_s


class MachineNight(models.Model):
    """One night with his ResMed machine, read from a copy of its card (``importers.card``; what is read, and
    which day a night belongs to: ``trailden_engine.readers.resmed``). One row a night; ``nights`` reads them.

    Not sealed: that is for what Withings sends. It is therapy data all the same: no time and no value of it
    in a log, an error or a report."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    day = models.DateField()  # the day he woke up: the morning the machine's day of noon to noon ends on
    began_at = models.DateTimeField()  # the first time the mask was on
    use_s = models.PositiveIntegerField()  # how long it was on, all together, by the recordings (``mask_s``)
    counted = models.PositiveSmallIntegerField()  # the apneas and hypopneas (no arousals)
    # Everything of the night on the card could be read. If not, there may have been more events than these.
    whole = models.BooleanField()
    # The machine's own numbers for the day. None: not on the card.
    machine_use_min = models.PositiveSmallIntegerField(null=True, blank=True)
    machine_per_hour = models.FloatField(null=True, blank=True)
    leak_median = models.FloatField(null=True, blank=True)  # litres a minute
    leak_95 = models.FloatField(null=True, blank=True)
    # In whole seconds that really passed after ``began_at``: [[start, length], ...], by start.
    uses = models.JSONField()
    # {kind: [[the time the machine wrote, length], ...]}, ``EventKind``'s words; a kind that didn't happen is
    # left out. That time is the event's end (``resmed.event_start_s``).
    events = models.JSONField()
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    # A recording counts in whole minutes, so ours are some minutes under the machine's anyway.
    RECORDINGS_MISSING_S = 600

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "day"], name="training_night_one_a_day"),
            models.CheckConstraint(condition=Q(use_s__gte=1) & Q(use_s__lte=MAX_USE_S),
                                   name="training_night_length_possible"),
        ]

    def __str__(self) -> str:
        return f"MachineNight {self.pk}"  # never its day

    @property
    def ended_at(self) -> datetime:
        """When the mask came off for the last time."""
        return self.began_at + timedelta(seconds=max(start + length for start, length in self.uses))

    @property
    def mask_s(self) -> int:
        """How long the mask was on, for a page (``mask_on_s``)."""
        return mask_on_s(self.use_s, self.whole, self.machine_use_min)

    @property
    def per_hour(self) -> float | None:
        """Apneas and hypopneas in an hour of use, as we count them. None: the night isn't whole."""
        return self.counted * 3600 / self.use_s if self.whole else None


class WithingsLink(models.Model):
    """An athlete's connection to Withings: whether there is one, and how the fetching goes. At most one row.

    **The login itself is not here** (the database's dumps are the backups): it is in a file of the app user
    (``trailden_connectors.withings_login``). ``mark`` is a random word made for each connect, the same in the
    file and here; empty: not connected. Whoever stores something for a connection checks it first, under this
    row's lock, so a fetch that was running when he disconnected stores nothing.

    ``account``: a sha256 of Withings' number for him, to tell when he signs in as someone else.
    ``counts``: how many weights and nights the last fetch added and left out; never a weight.

    **A release up to v0.7.2 doesn't know the columns ``nights_...``**, so what is in them may be older than a
    connection or a disconnect it made: a moment there counts only when it is after ``connected_at``, and the
    stored nights only when ``nights_account`` is ``account`` (``sleep``)."""

    athlete = models.OneToOneField(Athlete, on_delete=models.PROTECT, related_name="+")
    mark = models.CharField(max_length=64, default="", blank=True)
    account = models.CharField(max_length=64, default="", blank=True)
    connected_at = models.DateTimeField(null=True, blank=True)
    # A sign-in on its way: the sha256 of the word he must come back with, once, before this moment.
    state_hash = models.CharField(max_length=64, default="", blank=True)
    state_until = models.DateTimeField(null=True, blank=True)
    # What has been fetched: changes up to here, and when the whole history was last read.
    changes_until = models.DateTimeField(null=True, blank=True)
    whole_at = models.DateTimeField(null=True, blank=True)
    # The same for the nights. ``nights_back_to``: the whole list is being read week by week, and has come so
    # far back. ``nights_refused_at``: Withings said that sleep isn't allowed (he left it out).
    # ``nights_account``: whose nights are stored (as ``account``). ``nights_result``,
    # ``nights_failing_since``: the nights alone fail, while the weights come.
    nights_until = models.DateTimeField(null=True, blank=True)
    nights_whole_at = models.DateTimeField(null=True, blank=True)
    nights_back_to = models.DateField(null=True, blank=True)
    nights_refused_at = models.DateTimeField(null=True, blank=True)
    nights_account = models.CharField(max_length=64, null=True, blank=True)
    nights_result = models.CharField(max_length=32, null=True, blank=True)  # of ``WITHINGS_RESULTS``
    nights_failing_since = models.DateTimeField(null=True, blank=True)
    # The fetching: when it was asked for, runs, is next, and must wait after a refusal.
    asked_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    next_at = models.DateTimeField(null=True, blank=True)
    hold_until = models.DateTimeField(null=True, blank=True)
    refusals = models.PositiveIntegerField(default=0)
    outages = models.PositiveIntegerField(default=0)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_ok_at = models.DateTimeField(null=True, blank=True)
    failing_since = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=32, default="", blank=True)  # of ``WITHINGS_RESULTS``
    counts = models.JSONField(default=dict)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            # A code's shape, not the list: a code added later needs no migration.
            models.CheckConstraint(condition=Q(result__regex=r"^[a-z_]*$"),
                                   name="training_withings_result_is_a_code"),
        ]

    def __str__(self) -> str:
        return f"WithingsLink {self.pk}"


class HomeCard(models.Model):
    """A card he has on Home (``home_cards``): a sport's, his weight's or his sleep's. No row: no card. The
    cards stand in the order they were added (the id)."""

    # Gone with the athlete, in the database itself too (migration 0020): the release before this one doesn't
    # know the table.
    athlete = models.ForeignKey(Athlete, on_delete=models.CASCADE, related_name="+", db_constraint=False)
    key = models.CharField(max_length=16, choices=choices(HOME_CARD_KEYS))

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "key"], name="training_homecard_one_per_key"),
            models.CheckConstraint(condition=Q(key__in=list(HOME_CARD_KEYS)),
                                   name="training_homecard_key_known"),
        ]

    def __str__(self) -> str:
        return f"HomeCard {self.pk}"


class HomeSnooze(models.Model):
    """When he last said something about a card: shown, hidden, or "Not now" to its suggestion. For a while
    after it (``home_cards.QUIET_DAYS``) nothing is suggested about that card."""

    athlete = models.ForeignKey(Athlete, on_delete=models.CASCADE, related_name="+", db_constraint=False)
    key = models.CharField(max_length=16, choices=choices(HOME_CARD_KEYS))
    at = models.DateTimeField()

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.UniqueConstraint(fields=["athlete", "key"], name="training_homesnooze_one_per_key"),
            models.CheckConstraint(condition=Q(key__in=list(HOME_CARD_KEYS)),
                                   name="training_homesnooze_key_known"),
        ]

    def __str__(self) -> str:
        return f"HomeSnooze {self.pk}"
