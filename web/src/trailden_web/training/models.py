"""The workout tables. Every table has ``athlete``, and every query names one (``Model.objects.of(athlete)``).

The import chain (named in the plan): ``SourceConnection`` -> ``ImportBatch`` (holds the report) ->
``RawFile`` (sha256, source id, FIT file_id). ``Activity`` is the canonical record; ``ActivitySource`` says
which raw file gave which of its parts. The athlete's own values (``ActivityEdit``) are kept apart, so a
recompute never overwrites them. Derived rows (``ActivityCurves``, ``ActivityLoad``) hold the engine's
results as jsonb and store the ``engine_version`` that made them.

A child row's athlete is always its parent's: besides Django's foreign key, the database has a second one on
(parent id, athlete id) (migration 0002), so a row can never point at another athlete's row.
"""

from __future__ import annotations

from typing import Any, TypeVar

from django.db import models
from django.db.models import F, Q
from django.db.models.lookups import Exact
from django.utils import timezone

from trailden_engine.days import MAX_OFFSET_MIN, MIN_OFFSET_MIN, OFFSET_STEP_MIN
from trailden_engine.load.codes import Method
from trailden_web.core.models import Athlete
from trailden_web.training.codes import (
    CONFIDENCES,
    ERROR_CODES,
    FORMAT_UNKNOWN,
    FORMATS,
    SPORT_FAMILIES,
    THRESHOLD_BASES,
    THRESHOLD_KEYS,
    BatchStatus,
    ConnectionKind,
    RawFileStatus,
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
        ]
        indexes = [models.Index(fields=["athlete", "status"], name="training_rawfile_status")]  # noqa: RUF012

    def __str__(self) -> str:
        return f"RawFile {self.pk}"  # never the hash, a path or a serial number: it would end up in logs


class Activity(models.Model):
    """One workout: the canonical record. The values are the engine's; the athlete's own are apart
    (ActivityEdit)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    start_time = models.DateTimeField()  # UTC
    # The offset from UTC the device recorded, in minutes (the engine's Activity.utc_offset_min). None: the
    # file recorded none, and the athlete's home zone decides the day. No local date is stored: for a file
    # without an offset it would go stale when the home zone changes. Which day: days.day_of.
    utc_offset_min = models.SmallIntegerField(null=True, blank=True)
    sport = models.TextField(null=True, blank=True)  # as the file says
    sub_sport = models.TextField(null=True, blank=True)
    family = models.CharField(max_length=16, choices=choices(SPORT_FAMILIES))
    indoor = models.BooleanField()
    # The engine's Summary.
    elapsed_s = models.FloatField()
    timer_s = models.FloatField()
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
    """Which raw file gave an activity, and which of its parts (codes.SOURCE_FIELDS)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, related_name="sources")
    # A raw file gives at most one activity.
    raw_file = models.OneToOneField(RawFile, on_delete=models.PROTECT, related_name="source")
    fields = models.JSONField(default=list)
    created_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    def __str__(self) -> str:
        return f"ActivitySource {self.pk}"


class ActivityEdit(models.Model):
    """The athlete's own values for one activity. Never written by an import or a recompute.

    ``sport_override`` names a sport family (the engine's: ``run``, ``ride``, ``strength`` ...): the load is
    worked out per family, so that is what an override has to say. ``rpe`` is the CR-10 rating of the session
    (strength is scored by it)."""

    athlete = models.ForeignKey(Athlete, on_delete=models.PROTECT, related_name="+")
    activity = models.OneToOneField(Activity, on_delete=models.CASCADE, related_name="edit")
    name = models.TextField(blank=True)
    sport_override = models.CharField(max_length=16, blank=True, choices=choices(SPORT_FAMILIES))
    rpe = models.FloatField(null=True, blank=True)
    updated_at = models.DateTimeField(default=timezone.now)

    objects = ScopedQuerySet.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            models.CheckConstraint(
                condition=Q(sport_override="") | Q(sport_override__in=list(SPORT_FAMILIES)),
                name="training_edit_sport_known"),
            models.CheckConstraint(condition=Q(rpe__isnull=True) | (Q(rpe__gt=0) & Q(rpe__lte=10)),
                                   name="training_edit_rpe_range"),
        ]

    def __str__(self) -> str:
        return f"ActivityEdit {self.pk}"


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
