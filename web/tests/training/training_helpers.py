"""Shared by the training tests: made-up workout files, and running the queued jobs in the test's transaction.

The files are built with ``trailden_engine.testing.synth``: short, so a test stays fast. Every value is made
up.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from django.db import connection
from procrastinate.contrib.django import app

from trailden_engine.days import local_day
from trailden_engine.display import ActivityRoute as EngineRoute
from trailden_engine.display import route_of
from trailden_engine.fitness import FitnessSettings, LoadRecord, MetricRow, daily_load, rows_of, run_model
from trailden_engine.load import ActivityLoad as EngineLoad
from trailden_engine.load import prepare_activity
from trailden_engine.pipeline import read_activity
from trailden_engine.records import ActivityEfforts, HistoryItem, RecordEntry, RecordSettings
from trailden_engine.records import records_of as engine_records_of
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit, to_gpx, to_tcx
from trailden_web.core.models import Athlete
from trailden_web.training import batches, files, fitness, routes, store
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.days import home_zone_of
from trailden_web.training.models import (
    Achievement,
    ActivityLoad,
    ActivityRoute,
    ActivitySource,
    BestEffort,
    ImportBatch,
)

T0 = datetime(2026, 3, 2, 7, 0, tzinfo=UTC)  # a Monday
ORIGIN = (46.2, 14.1)


def ride(start: datetime, *, minutes: int = 20, watts: int = 200, hard_watts: int | None = None,
         serial: int = 3_200_000_001, **extra: Any) -> bytes:
    """A FIT ride with power and heart rate. ``hard_watts``: 20 hard minutes in the middle of it."""
    parts: tuple[Leg | Pause, ...] = (Leg(minutes * 60, 8.0, 135, power=watts, cadence=88),)
    if hard_watts is not None:
        parts = (Leg(600, 8.0, 130, power=watts), Leg(1200, 9.0, 168, power=hard_watts),
                 Leg(600, 8.0, 132, power=watts))
    scenario = Scenario(parts, "cycling", "road", start=start, origin=ORIGIN, serial_number=serial, **extra)
    return to_fit(scenario)


def run(start: datetime, *, minutes: int = 20, fmt: str = "fit", **extra: Any) -> bytes:
    """A run with heart rate and a gentle hill, as FIT, GPX or TCX."""
    parts = (Leg(minutes * 30, 3.2, 150, cadence=84, climb_m=20.0),
             Leg(minutes * 30, 3.3, 152, cadence=84, climb_m=-20.0))
    scenario = Scenario(parts, "running", start=start, origin=ORIGIN, **extra)
    return {"fit": to_fit, "gpx": to_gpx, "tcx": to_tcx}[fmt](scenario)


def car_run(start: datetime, *, origin: tuple[float, float] = ORIGIN) -> bytes:
    """A FIT run with a car drive in the middle (five minutes at 20 m/s): the cleaning cuts it out, and the
    route keeps it as a segment of its own (``kind`` ``cut``)."""
    parts = (Leg(600, 3.0, 150, cadence=84), Leg(300, 20.0, 110), Leg(600, 3.0, 150, cadence=84))
    return to_fit(Scenario(parts, "running", start=start, origin=origin))


def virtual_ride(start: datetime) -> bytes:
    """An indoor ride whose file has positions (an app's virtual world): a route for its own page only."""
    parts = (Leg(1200, 8.0, 140, power=200, cadence=88),)
    return to_fit(Scenario(parts, "cycling", "indoor_cycling", start=start, origin=ORIGIN))


def trainer_ride(start: datetime) -> bytes:
    """An indoor ride with power and no positions: no route."""
    parts = (Leg(1200, 0.0, 140, power=200, cadence=88),)
    return to_fit(Scenario(parts, "cycling", "indoor_cycling", start=start, origin=None,
                           start_altitude_m=None))


def pool_swim(start: datetime) -> bytes:
    """A pool swim (no positions): no route."""
    parts = (Leg(240, 1.0), *((Leg(80, 1.25), Leg(20, 0.0)) * 6))
    return to_fit(Scenario(parts, "swimming", "lap_swimming", start=start, origin=None,
                           start_altitude_m=None))


def strength(start: datetime, *, minutes: int = 30) -> bytes:
    """A FIT strength session (no movement, heart rate only)."""
    parts = (Leg(minutes * 60, 0.0, 110),)
    return to_fit(Scenario(parts, "training", "strength_training", start=start, origin=None,
                           start_altitude_m=None))


def days(n: float) -> timedelta:
    return timedelta(days=n)


def store_all(athlete: Athlete, *files: bytes, kind: ConnectionKind = ConnectionKind.FILE_UPLOAD,
              close: bool = True) -> tuple[ImportBatch, list[store.StoreOutcome]]:
    batch = batches.open_batch(athlete, kind)
    outcomes = [store.store_file(athlete, data, batch) for data in files]
    if close:
        batches.close_batch(athlete, batch)
    return batch, outcomes


def queued() -> list[tuple[str, dict[str, Any]]]:
    """The jobs waiting in the queue: (task name, arguments)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT task_name, args FROM procrastinate_jobs WHERE status = 'todo' ORDER BY id")
        return [(name, _args(args)) for name, args in cursor.fetchall()]


def _args(raw: object) -> dict[str, Any]:
    # Django reads jsonb as text (its JSONField decodes it itself).
    value = json.loads(raw) if isinstance(raw, str) else raw
    assert isinstance(value, dict)
    return value


def run_jobs() -> int:
    """Run the queued jobs here, in the test's own transaction, in the worker's order (higher priority first,
    then oldest first), until none is left (a job may queue another). The real worker can't see a transaction
    that never commits; a test of the real worker is in test_training_store.py."""
    app.perform_import_paths()
    count = 0
    while True:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id, task_name, args FROM procrastinate_jobs WHERE status = 'todo' "
                           "ORDER BY priority DESC, id LIMIT 1")
            row = cursor.fetchone()
            if row is None:
                return count
            cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [row[0]])
        app.tasks[row[1]](**_args(row[2]))
        count += 1


def store_and_process(athlete: Athlete, *files: bytes) -> tuple[ImportBatch, list[store.StoreOutcome]]:
    batch, outcomes = store_all(athlete, *files)
    run_jobs()
    return ImportBatch.objects.of(athlete).get(pk=batch.pk), outcomes


def records_of(athlete: Athlete) -> list[LoadRecord]:
    """The athlete's workouts as the engine's records, made here from each load row's jsonb (not with
    ``fitness.load_records``)."""
    return [LoadRecord.of(EngineLoad.from_dict(load.data), load.activity.utc_offset_min, load.activity_id)
            for load in ActivityLoad.objects.of(athlete).select_related("activity")]


def scratch(athlete: Athlete, *, until: date | None = None,
            settings: FitnessSettings | None = None) -> list[MetricRow]:
    """The fitness rows of a full run from scratch over the stored loads (step 5b), up to the last workout's
    day (or ``until``), ordered by day, scope and key."""
    records = records_of(athlete)
    if not records:
        return []
    home = home_zone_of(athlete)
    last = max(local_day(r.start, r.utc_offset_min, home) for r in records)
    run_ = run_model(daily_load(records, home, until or last), settings or fitness.FITNESS_SETTINGS)
    return sorted(rows_of(run_), key=lambda r: (r.date, r.scope, r.key))


def stage_a_items(athlete: Athlete) -> list[HistoryItem]:
    """The athlete's stored best efforts (step 5c) as the engine's items, made here from each row's jsonb (not
    with ``records.stored_items``), with the picked points of its load row (None: no load row)."""
    points = dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "picked_points"))
    return [HistoryItem(row.activity_id, ActivityEfforts.from_dict(row.data), points.get(row.activity_id))
            for row in BestEffort.objects.of(athlete).order_by("id")]


def fresh_records(athlete: Athlete, settings: RecordSettings | None = None) -> list[RecordEntry]:
    """The records of a fresh ``records_of`` over the stored best efforts, by key."""
    found = engine_records_of(stage_a_items(athlete), home_zone_of(athlete), settings)
    return sorted(found, key=lambda entry: entry.key)


def stored_records(athlete: Athlete) -> list[RecordEntry]:
    """The stored entries that are not retired, as the engine's ``RecordEntry``, by key (made here, not with
    ``records_read``)."""
    out = []
    for row in Achievement.objects.of(athlete).filter(retired_at__isnull=True).order_by("key"):
        assert row.activity_id is not None
        out.append(RecordEntry(row.key, row.family, row.effort, row.period, row.activity_id, row.start,
                               row.day, row.value, row.score, row.rank_at_time, row.rank_now,
                               row.engine_version, row.settings_version))
    return out


def fresh_route(athlete: Athlete, activity_id: int, family: str | None = None) -> EngineRoute:
    """The engine's route of an activity, made here from a fresh read of its raw file (not with
    ``processing``), with ``family`` as an override. It holds positions: name it in no assert."""
    raw = ActivitySource.objects.of(athlete).select_related("raw_file").get(activity_id=activity_id).raw_file
    assert raw.stored_path is not None
    read = read_activity(files.absolute(raw.stored_path).read_bytes())
    if family is not None:
        read = replace(read, sport_family=family)
    return route_of(read, routes.ROUTE_SETTINGS, prepared=prepare_activity(read))


def stored_route(athlete: Athlete, activity_id: int) -> EngineRoute:
    """The stored route of an activity, read back by the engine. It holds positions: name it in no assert."""
    row = ActivityRoute.objects.of(athlete).get(activity_id=activity_id)
    return EngineRoute.from_dict(routes.route_dict(row))
