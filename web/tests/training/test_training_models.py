"""The database's own checks: what a row may hold, whatever code writes it."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime

import pytest
from django.db import IntegrityError, transaction
from training_helpers import T0, ride, store_and_process

from trailden_web.core.models import Athlete
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityEdit,
    ActivityRoute,
    BestEffort,
    Dismissal,
    ImportBatch,
    MetricSnapshot,
    RawFile,
    ThresholdEntry,
)

WHEN = datetime(2026, 1, 5, tzinfo=UTC)


def refused(make: Callable[[], object]) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        make()


@pytest.mark.django_db
def test_a_threshold_row_keeps_the_engines_rules_for_one_entry(athlete: Athlete) -> None:
    def entry(**values: object) -> Callable[[], object]:
        row = {"athlete": athlete, "key": "ride.ftp", "value": 250.0, "valid_from": WHEN, "basis": "manual",
               "confidence": "high", **values}
        return lambda: ThresholdEntry.objects.create(**row)

    entry()()
    refused(entry())  # one value per key and instant
    refused(entry(valid_from=T0, value=0.0))
    refused(entry(valid_from=T0, value=float("nan")))
    refused(entry(valid_from=T0, value=float("inf")))
    refused(entry(valid_from=T0, key="ride.vo2max"))
    refused(entry(valid_from=T0, suggestion_made_at=WHEN))  # typed in: no suggestion
    refused(entry(valid_from=T0, confidence="medium"))  # typed in: high
    refused(entry(valid_from=T0, back_dated=True))
    refused(entry(valid_from=T0, basis="accepted_suggestion"))  # accepted: which suggestion
    refused(entry(valid_from=T0, basis="accepted_suggestion", suggestion_made_at=WHEN, confidence="low"))
    refused(entry(valid_from=T0, basis="estimate"))
    entry(valid_from=T0, basis="accepted_suggestion", suggestion_made_at=WHEN, confidence="medium")()
    refused(lambda: Dismissal.objects.create(athlete=athlete, key="ride.ftp", value=-1.0, at=WHEN))


@pytest.mark.django_db
def test_a_raw_file_row_holds_a_hash_a_code_when_failed_and_a_relative_path(athlete: Athlete) -> None:
    batch, _ = store_and_process(athlete, ride(T0))
    raw = RawFile.objects.of(athlete).get()

    def update(**values: object) -> Callable[[], object]:
        return lambda: RawFile.objects.filter(pk=raw.pk).update(**values)

    refused(update(sha256="X" * 64))
    refused(update(sha256="ab"))
    refused(update(status="failed"))  # a failed file says why
    refused(update(error_code="xml_malformed"))  # and only a failed one has a code
    refused(update(status="failed", error_code="something_new"))
    refused(update(stored_path="/etc/passwd"))
    refused(update(stored_path="workouts/1/../../x"))
    refused(update(status="lost"))
    refused(lambda: ImportBatch.objects.filter(pk=batch.pk).update(finished_at=None))  # done: finished
    activity = Activity.objects.of(athlete).get()
    refused(lambda: Activity.objects.filter(pk=activity.pk).update(family="yoga"))
    refused(lambda: ActivityEdit.objects.create(athlete=athlete, activity=activity, rpe=11.0))
    refused(lambda: ActivityEdit.objects.create(athlete=athlete, activity=activity, rpe=0.0))
    refused(lambda: ActivityEdit.objects.create(athlete=athlete, activity=activity, sport_override="yoga"))


@pytest.mark.django_db
def test_the_metric_snapshot_table_is_empty_and_takes_one_number_per_day_scope_and_key(
        athlete: Athlete) -> None:
    assert not MetricSnapshot.objects.exists()
    row = {"athlete": athlete, "date": date(2026, 1, 5), "scope": "all", "key": "fitness", "value": 41.5,
           "low": 39.0, "high": 44.0, "model_version": "5b-draft", "explanation": {"codes": ["made_up"]}}
    MetricSnapshot.objects.create(**row)
    refused(lambda: MetricSnapshot.objects.create(**row))
    assert MetricSnapshot.objects.of(athlete).get().explanation == {"codes": ["made_up"]}


@pytest.mark.django_db
def test_the_records_tables_keep_one_row_per_activity_and_one_per_key_of_sane_values(
        athlete: Athlete) -> None:
    store_and_process(athlete, ride(T0, minutes=30))
    activity = Activity.objects.of(athlete).get()
    best = BestEffort.objects.of(athlete).get()
    row = {"athlete": athlete, "activity": activity, "family": "ride", "start": T0, "moving_s": 1,
           "data": {}, "engine_version": "x", "settings_version": "y"}
    refused(lambda: BestEffort.objects.create(**row))  # one per activity

    def update(**values: object) -> Callable[[], object]:
        return lambda: BestEffort.objects.filter(pk=best.pk).update(**values)

    refused(update(family="yoga"))
    refused(update(moving_s=-1))
    refused(update(distance_m=-1.0))
    refused(update(climb_m=float("inf")))
    refused(update(utc_offset_min=7))  # not in 15-minute steps
    refused(update(utc_offset_min=15 * 60))  # past UTC+14:00

    entry = Achievement.objects.of(athlete).first()
    assert entry is not None
    values = {f.attname: getattr(entry, f.attname) for f in Achievement._meta.concrete_fields
              if f.attname != "id"}
    refused(lambda: Achievement.objects.create(**values))  # one per athlete and key

    def change(**new: object) -> Callable[[], object]:
        return lambda: Achievement.objects.filter(pk=entry.pk).update(**new)

    refused(change(key="X" * 32))
    refused(change(key="ab"))
    refused(change(period="year:26"))
    refused(change(period="month:2026-01"))
    refused(change(family="yoga"))
    refused(change(rank_at_time=0))
    refused(change(rank_at_time=3, rank_now=2))  # today's rank is never better than the one at the time


@pytest.mark.django_db
def test_a_route_row_is_one_per_activity_and_holds_a_box_and_both_lines_or_none(athlete: Athlete) -> None:
    store_and_process(athlete, ride(T0, minutes=30))
    route = ActivityRoute.objects.of(athlete).get()
    assert route.south is not None
    assert route.west is not None
    columns = {f.attname: getattr(route, f.attname) for f in ActivityRoute._meta.concrete_fields
               if f.attname != "id"}
    refused(lambda: ActivityRoute.objects.create(**columns))  # one per activity

    def change(**values: object) -> Callable[[], object]:
        return lambda: ActivityRoute.objects.filter(pk=route.pk).update(**values)

    refused(change(family="yoga"))
    refused(change(seconds=-1))
    for name in ("south", "west", "north", "east"):
        refused(change(**{name: None}))  # a box is four numbers or none
    refused(change(detail=None))  # a route has both lines and a box
    refused(change(overview=None))
    refused(change(detail=None, overview=None))  # ... and no route has a box
    refused(change(north=route.south - 1.0))  # south above north
    refused(change(north=90.5))
    refused(change(south=-90.5))
    refused(change(east=route.west - 1.0))  # west above east
    for name in ("south", "west", "north", "east"):
        refused(change(**{name: float("nan")}))
    refused(change(east=float("inf")))
    refused(change(west=float("-inf")))
    # Past the date line is a place (longitudes are continuous along a workout); no route is a row too.
    change(west=179.5, east=180.5)()
    change(west=-180.5, east=-179.5)()
    change(detail=None, overview=None, south=None, west=None, north=None, east=None)()
