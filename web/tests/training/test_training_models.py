"""The database's own checks: what a row may hold, whatever code writes it."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime

import pytest
from django.db import IntegrityError, transaction
from training_helpers import T0, ride, store_and_process

from trailden_web.core.models import Athlete
from trailden_web.training.models import (
    Activity,
    ActivityEdit,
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
