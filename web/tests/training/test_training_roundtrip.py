"""Round trips: every jsonb column is plain JSON and turns back into the engine's types; the threshold tables
give back the engine's objects exactly; the stored streams are the engine's streams; and what is worked out
from the stored activity equals what a fresh read of the file gives."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import numpy as np
import pytest
from training_helpers import T0, days, ride, run, store_and_process, strength

from trailden_engine.load import ActivityCurves as EngineCurves
from trailden_engine.load import ActivityLoad as EngineLoad
from trailden_engine.load import (
    Dismissal,
    LoadPolicy,
    LoadSettings,
    SuggestionRef,
    ThresholdEntry,
    build_history,
    compute_load,
    curves_of,
    prepare_activity,
    thresholds_at,
)
from trailden_engine.load.codes import Confidence
from trailden_engine.pipeline import read_activity
from trailden_engine.records import ActivityEfforts, efforts_of
from trailden_engine.testing.synth import Leg, Scenario, to_fit
from trailden_web.core.models import Athlete
from trailden_web.training import files, history, records, streams, thresholds
from trailden_web.training.codes import REPORT_COUNTS, SOURCE_FIELDS
from trailden_web.training.models import (
    Activity,
    ActivityCurves,
    ActivityLoad,
    ActivitySource,
    BestEffort,
    ImportBatch,
    MetricSnapshot,
    RawFile,
)
from trailden_web.training.models import Dismissal as DismissalRow


def swim(start: datetime) -> bytes:
    parts = (Leg(240, 1.0), *((Leg(80, 1.25), Leg(20, 0.0)) * 6))
    return to_fit(Scenario(parts, "swimming", "lap_swimming", start=start, origin=None,
                           start_altitude_m=None))


def plain_json(value: object) -> object:
    return json.loads(json.dumps(value, allow_nan=False))


@pytest.mark.django_db
def test_every_jsonb_column_is_plain_json_and_gives_back_the_engines_results(athlete: Athlete) -> None:
    thresholds.type_in(athlete, T0 - days(30), {
        "ride.ftp": 250.0, "run.critical_speed": 3.5, "run.max_hr": 190.0, "run.threshold_hr": 170.0,
        "swim.css": 1.1})
    sources = [ride(T0), run(T0 + days(1)), run(T0 + days(2), fmt="gpx"), run(T0 + days(3), fmt="tcx"),
               swim(T0 + days(4)), strength(T0 + days(5))]
    batch, _ = store_and_process(athlete, *sources)
    threshold_history = history.history_for(athlete)
    raws = {raw.pk: raw for raw in RawFile.objects.of(athlete)}
    assert len(raws) == 6
    assert Activity.objects.of(athlete).count() == 6
    for source in ActivitySource.objects.of(athlete).select_related("activity"):
        raw = raws[source.raw_file_id]
        assert raw.stored_path is not None
        read = read_activity(files.absolute(raw.stored_path).read_bytes())
        fresh = prepare_activity(read)
        curves = ActivityCurves.objects.of(athlete).get(activity=source.activity)
        load = ActivityLoad.objects.of(athlete).get(activity=source.activity)
        # Plain JSON, no NaN or infinity, and back into the engine's types: equal to a fresh read of the file.
        assert plain_json(curves.data) == curves.data
        assert plain_json(load.data) == load.data
        assert EngineCurves.from_dict(curves.data) == curves_of(fresh)
        in_force = thresholds_at(threshold_history, fresh.start)
        expected = compute_load(fresh, in_force, LoadSettings(), LoadPolicy())
        assert EngineLoad.from_dict(load.data) == expected
        assert (load.picked_method, load.picked_points, load.picked_confidence, load.family) == (
            expected.picked_method.value, expected.picked_points, expected.picked_confidence.value,
            expected.family)
        assert plain_json(source.fields) == list(SOURCE_FIELDS)
        # The best efforts (step 5c): equal to stage A on a fresh read.
        efforts = BestEffort.objects.of(athlete).get(activity=source.activity)
        assert plain_json(efforts.data) == efforts.data
        assert ActivityEfforts.from_dict(efforts.data) == efforts_of(
            read, records.EFFORT_SETTINGS, prepared=fresh, curves=curves_of(fresh))
    report = ImportBatch.objects.of(athlete).get(pk=batch.pk).report
    assert plain_json(report) == report
    assert set(report) == {*REPORT_COUNTS, "errors"}
    # The fitness rows (step 5b): their explanations too.
    explanations = list(MetricSnapshot.objects.of(athlete).values_list("explanation", flat=True))
    assert explanations
    assert all(plain_json(e) == e for e in explanations)


@pytest.mark.django_db
def test_the_stored_streams_are_the_engines_streams(athlete: Athlete) -> None:
    for data in (ride(T0), run(T0 + days(1), fmt="gpx"), swim(T0 + days(2))):
        store_and_process(athlete, data)
        activity = Activity.objects.of(athlete).order_by("-id").first()
        assert activity is not None
        fresh = read_activity(data).streams
        stored = streams.read(activity.streams_path)
        assert stored.start_epoch == fresh.start_epoch
        assert stored.active.dtype == np.bool_
        assert np.array_equal(stored.active, fresh.active)
        assert sorted(stored.channels) == sorted(fresh.channels)
        for name, values in fresh.channels.items():
            assert stored.channels[name].dtype == np.float64
            assert np.array_equal(stored.channels[name], values, equal_nan=True)


@pytest.mark.django_db
def test_threshold_entries_and_dismissals_give_back_the_engines_objects_exactly(athlete: Athlete) -> None:
    first = datetime(2026, 1, 5, 6, 30, 15, 123456, tzinfo=UTC)
    monday = datetime(2026, 2, 2, tzinfo=UTC)
    entries = [
        ThresholdEntry("ride.ftp", 251.5, first),
        ThresholdEntry("run.critical_speed", 3.6123456789, first),
        ThresholdEntry("ride.max_hr", 187.0, first, "accepted_suggestion", Confidence.MEDIUM,
                       SuggestionRef("ride.max_hr", monday, 187.0), back_dated=True),
        ThresholdEntry("ride.ftp", 263.25, monday, "accepted_suggestion", Confidence.HIGH,
                       SuggestionRef("ride.ftp", monday, 263.25)),
        ThresholdEntry("athlete.resting_hr", 48.0, monday),
    ]
    wanted = build_history(entries)
    assert history.save(athlete, wanted) == first
    assert history.history_for(athlete) == wanted
    assert history.entries_of(athlete) == list(wanted.entries)
    assert history.history_for(athlete).to_dict() == wanted.to_dict()
    assert history.save(athlete, wanted) is None  # nothing changed: nothing to recompute

    dismissal = Dismissal("ride.ftp", 271.123, datetime(2026, 2, 9, 12, 0, 0, 1, tzinfo=UTC))
    DismissalRow.objects.create(athlete=athlete, key=dismissal.key, value=dismissal.value, at=dismissal.at)
    assert history.dismissals_of(athlete) == (dismissal,)
