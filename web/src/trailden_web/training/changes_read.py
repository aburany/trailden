"""Has anything he sees changed? One short word per athlete that changes when it has (``GET freshness``,
``changed``). An open page asks for it once a minute and asks for its data again when it differs.

**How:** PostgreSQL keeps in every row the number of the transaction that wrote it (``xmin``). The word is a
hash of the sum of those numbers over the athlete's rows of each table in ``seen``. A row added, changed or
deleted moves the sum, whoever wrote it, also when nobody thought of an ``updated_at``. One query, no
migration, nothing to keep up with the writes. The athlete's own today is in the word too: at midnight "this
week" is another week.

**What can change without moving it**, each on purpose (``NOT_SEEN`` says why, a test holds the two lists to
the models): the daily fitness rows (too many to add up each minute; the page sees their job as pending, and
asks again when it is done), and how a sync is doing (the settings ask for that themselves). A new release of
the app doesn't move it, nor does a status that only time changes, such as Home's "The Garmin sync doesn't
work" after a day.
**What moves it for nothing:** a row written again with the same values. The page then asks once too often.

The word says nothing: it is a hash, the same length always. Nothing here writes, and nothing is logged.
"""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Any

from django.db.models import DecimalField, F, Func, QuerySet, Subquery

from trailden_web.core.models import Athlete
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityCurves,
    ActivityEdit,
    ActivityLoad,
    ActivityProgress,
    ActivityRoute,
    ActivitySource,
    AthleteProfile,
    BestEffort,
    BodyMeasurement,
    Dismissal,
    FileOrigin,
    FitnessRecomputeMark,
    GarminSync,
    GarminSyncItem,
    HealthEntry,
    HomeCard,
    HomeSnooze,
    ImportBatch,
    LoadRecomputeMark,
    MachineNight,
    MatNight,
    MetricSnapshot,
    ProgressAnswers,
    ProgressDue,
    RawFile,
    RecordsRecomputeMark,
    ScaleWeight,
    SourceConnection,
    SourceRecord,
    ThresholdEntry,
    WithingsLink,
)

NOT_SEEN = {
    MetricSnapshot: "the daily fitness rows: their job shows as pending, and its end asks again",
    LoadRecomputeMark: "says pending", FitnessRecomputeMark: "says pending",
    RecordsRecomputeMark: "says pending",
    GarminSync: "changes with every sync; the settings ask for it themselves",
    GarminSyncItem: "the same", WithingsLink: "the same",
    SourceConnection: "behind the workouts, not on a page", ImportBatch: "the same",
    FileOrigin: "the same", ActivitySource: "the same",
    ActivityCurves: "written with the best efforts",
    ActivityProgress: "the same; the page shows the answers made from them",
    ProgressDue: "says pending; that the answers fail shows after a day, which only time changes",
}


def seen(athlete_id: int) -> tuple[QuerySet[Any], ...]:
    """The athlete's rows the pages show, or work their numbers out from."""
    return (
        Activity.objects.of(athlete_id),
        ActivityEdit.objects.of(athlete_id),
        SourceRecord.objects.of(athlete_id),
        ActivityLoad.objects.of(athlete_id),
        BestEffort.objects.of(athlete_id),
        ActivityRoute.objects.of(athlete_id),
        Achievement.objects.of(athlete_id),
        ThresholdEntry.objects.of(athlete_id),
        Dismissal.objects.of(athlete_id),
        BodyMeasurement.objects.of(athlete_id),
        ScaleWeight.objects.of(athlete_id),
        MatNight.objects.of(athlete_id),
        MachineNight.objects.of(athlete_id),
        HealthEntry.objects.of(athlete_id),
        AthleteProfile.objects.of(athlete_id),
        RawFile.objects.of(athlete_id),
        ProgressAnswers.objects.of(athlete_id),
        HomeCard.objects.of(athlete_id),
        HomeSnooze.objects.of(athlete_id),
    )


class _Written(Func):
    """The sum of the numbers of the transactions that wrote these rows (None: no rows)."""

    template = "SUM(xmin::text::bigint)"
    output_field = DecimalField(max_digits=40, decimal_places=0)


def changed(athlete: Athlete | int, *, today: date, outdated: bool) -> str:
    """The word: 16 characters. ``today``: the athlete's; ``outdated``: ``freshness_read``'s (the pages say
    it)."""
    athlete_id = athlete.pk if isinstance(athlete, Athlete) else athlete
    if type(athlete_id) is not int:
        raise TypeError("an athlete, or the id of one")
    sums = Athlete.objects.filter(pk=athlete_id).values_list(
        *(Subquery(rows.order_by().values(written=_Written())) for rows in seen(athlete_id)),
        F("pk")).first()
    return hashlib.sha256(repr((sums, today.isoformat(), outdated)).encode()).hexdigest()[:16]
