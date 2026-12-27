"""Shared by the training tests: made-up workout files, and running the queued jobs in the test's transaction.

The files are built with ``trailden_engine.testing.synth``: short, so a test stays fast. Every value is made
up.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.core.management.base import CommandError
from django.db import connection
from procrastinate.contrib.django import app

from trailden_engine.days import local_day
from trailden_engine.display import ActivityRoute as EngineRoute
from trailden_engine.display import route_of
from trailden_engine.fitness import FitnessSettings, LoadRecord, MetricRow, daily_load, rows_of, run_model
from trailden_engine.load import ActivityLoad as EngineLoad
from trailden_engine.load import prepare_activity
from trailden_engine.pipeline import read_activity
from trailden_engine.progress import ActivityMarkers, markers_of
from trailden_engine.records import ActivityEfforts, HistoryItem, RecordEntry, RecordSettings
from trailden_engine.records import records_of as engine_records_of
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit, to_gpx, to_tcx
from trailden_web.core.models import Athlete
from trailden_web.training import (
    batches,
    files,
    fitness,
    jobs,
    merge_entered,
    merge_store,
    processing,
    routes,
    store,
)
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.days import home_zone_of
from trailden_web.training.importers import both as both_importer
from trailden_web.training.importers import garmin as garmin_importer
from trailden_web.training.importers import layout
from trailden_web.training.importers import strava as strava_importer
from trailden_web.training.models import (
    Achievement,
    Activity,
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


def without_row_ids(text: str) -> str:
    """A log without our own row ids ("raw file 219 stored"): they count up over a whole test run, so one can
    happen to be a made-up heart rate or year that a leak test looks for. Only the number after the word
    goes."""
    return re.sub(r"\b(raw file|activity|athlete) \d+\b", r"\1 #", text)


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
        task = app.tasks[row[1]]
        task(*([SimpleNamespace(should_abort=lambda: False)] if task.pass_context else []), **_args(row[2]))
        count += 1


def run_jobs_with_rereads_lost(monkeypatch: pytest.MonkeyPatch) -> int:
    """``run_jobs``, but every reread job fails (the worker killed in it, a lost connection: Procrastinate
    tries a job once, and the app asks for no retry): the merge's reread that never ran (review of part 4a,
    M1 and S2). Returns how many failed."""
    real = processing.process_raw_file

    def lost(athlete_id: int, raw_file_id: int, *, force: bool = False) -> processing.Outcome:
        if force:  # a reread reads with force; the first reading of a new file does not
            raise OSError("made up: the worker is killed in the reread")
        return real(athlete_id, raw_file_id, force=force)

    return _run_jobs_with(monkeypatch, processing, "process_raw_file", lost)


def run_jobs_with_settles_lost(monkeypatch: pytest.MonkeyPatch) -> int:
    """``run_jobs``, but every settle job fails: the merge's settle step that never ran. Returns how many
    failed."""
    def lost(athlete_id: int, raw_file_id: int) -> None:
        raise OSError("made up: the worker is killed in the settle")

    return _run_jobs_with(monkeypatch, merge_store, "settle", lost)


def _run_jobs_with(monkeypatch: pytest.MonkeyPatch, owner: object, name: str, stand_in: object) -> int:
    app.perform_import_paths()
    failed = 0
    with monkeypatch.context() as patch:
        patch.setattr(owner, name, stand_in)
        while True:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id, task_name, args FROM procrastinate_jobs WHERE status = 'todo' "
                               "ORDER BY priority DESC, id LIMIT 1")
                row = cursor.fetchone()
                if row is None:
                    return failed
                cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [row[0]])
            try:
                app.tasks[row[1]](**_args(row[2]))
            except jobs.JobFailed:
                failed += 1


def import_one_for_real(name: str, folder: Path, *args: str) -> str:
    """One export alone through its importer's real path (``strava.import_for_real`` /
    ``garmin.import_for_real``), printed as the real import of both prints an export's counts, then the merge
    against the stored workouts. **For tests only**: since importer part 4b no command imports one export
    alone (both go in together: ``import_both --import-for-real``, which calls these same paths); the
    importers' own tests still drive each path by itself. ``name``: ``"strava"`` or ``"garmin"``. ``args``:
    ``--athlete-id N``, ``--number N``. A refusal is a ``CommandError`` with the importer's fixed code, as
    the commands say it."""
    options = dict(zip(args[::2], args[1::2], strict=True))
    assert set(options) <= {"--athlete-id", "--number"}, sorted(options)
    module: Any = strava_importer if name == "strava" else garmin_importer
    command = f"import_{name}"
    number = int(options.get("--number", "1"))
    if "--athlete-id" in options:
        athletes = list(Athlete.objects.filter(pk=int(options["--athlete-id"])))
    else:
        athletes = list(Athlete.objects.order_by("pk")[:2])
        if len(athletes) > 1:
            raise CommandError(f"{command}: refused: athlete_ambiguous (give --athlete-id)")
    if not athletes:
        raise CommandError(f"{command}: refused: no_athlete")
    try:
        if name == "garmin":
            if folder.is_symlink() or not folder.is_dir():
                raise strava_importer.ImportRefused("folder_missing")
            found = layout.kind_of(folder)
            if found is not layout.ExportKind.GARMIN:
                raise CommandError(f"{command}: refused: {layout.refusal(number, found)}")
        counts = module.import_for_real(athletes[0], module.analyse(folder))
    except strava_importer.ImportRefused as refused:
        raise CommandError(f"{command}: refused: {refused.code}") from None
    title = f"TRAILDEN {name.upper()} IMPORT, REAL: archive #{number}"
    return both_importer.counts_text(title, counts) + "\n" + merge_entered.audit_text(athletes[0].pk) + "\n"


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
    """The records of a fresh ``records_of`` over the stored best efforts of the workouts from a file (one
    without a file has a row for the streaks and totals, and never a record: importer part 2), by key."""
    from_files = set(Activity.objects.of(athlete).filter(has_file=True).values_list("id", flat=True))
    items = [item for item in stage_a_items(athlete) if item.ref in from_files]
    found = engine_records_of(items, home_zone_of(athlete), settings)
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
    raw = (ActivitySource.objects.of(athlete).select_related("raw_file")
           .get(activity_id=activity_id, primary=True).raw_file)
    assert raw.stored_path is not None
    read = read_activity(files.absolute(raw.stored_path).read_bytes())
    if family is not None:
        read = replace(read, sport_family=family)
    return route_of(read, routes.ROUTE_SETTINGS, prepared=prepare_activity(read))


def stored_route(athlete: Athlete, activity_id: int) -> EngineRoute:
    """The stored route of an activity, read back by the engine. It holds positions: name it in no assert."""
    row = ActivityRoute.objects.of(athlete).get(activity_id=activity_id)
    return EngineRoute.from_dict(routes.route_dict(row))


# The families' hours of a planted day (UTC), so two workouts of a day never share a start.
_PLANT_HOURS = {"ride": 6, "run": 7, "swim": 8, "walk_hike": 9, "ski": 10, "row": 11, "other": 12,
                "multisport": 13, "strength": 14}


def plant_loads(athlete: Athlete, first: date, loads: list[tuple[int, str, float]], *,
                recompute: bool = True) -> dict[int, tuple[str, float]]:
    """Workouts with a load row and nothing else, written straight into the tables (no files, no engine), and
    the athlete's fitness rows worked out by the real recompute (``fitness.recompute_from``, under the lock):
    a season of hundreds of days in a second. ``loads``: (the day after ``first``, family, points); each
    starts at its family's hour UTC with Budapest's winter offset recorded (its local day is that day).
    ``recompute`` False: the rows are left as they are (a load written before the worker runs). Returns each
    activity's id with its family and points. Every value is made up."""
    from django.db import transaction

    from trailden_engine.version import ENGINE_VERSION
    from trailden_web.training import locks
    from trailden_web.training.models import Activity

    planted: dict[int, tuple[str, float]] = {}
    for n, family, points in loads:
        start = datetime.combine(first + timedelta(days=n), datetime.min.time(), UTC).replace(
            hour=_PLANT_HOURS[family])
        activity = Activity.objects.create(
            athlete=athlete, start_time=start, utc_offset_min=60, sport=family, sub_sport=None, family=family,
            indoor=False, elapsed_s=3_600.0, timer_s=3_600.0, distance_m=None, distance_source="none",
            ascent_m=None, descent_m=None, avg_speed_mps=None, avg_heart_rate=None, max_heart_rate=None,
            avg_power=None, max_power=None, avg_cadence=None, has_gps=False, sample_count=3_600,
            streams_path=f"made/up/{n}-{family}.npz", engine_version=ENGINE_VERSION)
        ActivityLoad.objects.create(
            athlete=athlete, activity=activity, family=family, picked_method="heart_rate",
            picked_points=points, picked_confidence="medium", data={}, engine_version=ENGINE_VERSION)
        planted[activity.pk] = (family, points)
    if recompute:
        with transaction.atomic():
            locks.lock_athlete(athlete.pk)
            fitness.recompute_from(athlete.pk, None)
    return planted


# The usual level's season (step 7c), planted with ``plant_loads``: a run of 50 and a ride of 50 every day for
# 160 days (0 to 159), strength of 10 on Mondays from day 30 (strength's fitness counts no other sport: under
# the floor of 5, so no form and no usual level; it still counts for every sport's fatigue), one swim of 15 on
# day 100 (a sport done once: its fitness is mostly the other endurance sports', at 0.25). Day 0 is a Monday.
FITNESS_SEASON_START = date(2026, 1, 5)
FITNESS_SEASON_LAST = 159


def fitness_season() -> list[tuple[int, str, float]]:
    loads = [(n, family, 50.0) for n in range(FITNESS_SEASON_LAST + 1) for family in ("run", "ride")]
    loads += [(n, "strength", 10.0) for n in range(30, FITNESS_SEASON_LAST + 1) if n % 7 == 0]
    loads.append((100, "swim", 15.0))
    return loads


# A planted workout: (the day after the first, family, points, distance in metres or None, moving seconds,
# climbing in metres).
Planted = tuple[int, str, float, float | None, int, float]


def plant_workouts(athlete: Athlete, first: date, workouts: list[Planted], *,
                   now: datetime | None = None) -> dict[int, tuple[int, str]]:
    """Workouts with their best-efforts row (the cleaned totals, no efforts of their own) and a load row,
    written straight into the tables, and the records worked out by the real pass (``records.recompute``,
    under the lock, found at ``now``): the whole-workout records (longest distance and time, most climbing),
    streaks and totals of a long history in seconds. ``workouts``: (the day after ``first``, family, points,
    distance in metres or None, moving seconds, climbing in metres); each starts at its family's hour UTC with
    Budapest's winter offset. Returns each activity's id with its day and family. Every value is made up."""
    from django.db import transaction

    from trailden_engine.version import ENGINE_VERSION
    from trailden_web.training import locks, records
    from trailden_web.training.models import Activity

    planted: dict[int, tuple[int, str]] = {}
    for n, family, points, distance, moving, climb in workouts:
        start = datetime.combine(first + timedelta(days=n), datetime.min.time(), UTC).replace(
            hour=_PLANT_HOURS[family])
        activity = Activity.objects.create(
            athlete=athlete, start_time=start, utc_offset_min=60, sport=family, sub_sport=None, family=family,
            indoor=distance is None, elapsed_s=moving + 300.0, timer_s=moving + 60.0, distance_m=distance,
            distance_source="none" if distance is None else "gps", ascent_m=climb, descent_m=climb,
            avg_speed_mps=None, avg_heart_rate=None, max_heart_rate=None, avg_power=None, max_power=None,
            avg_cadence=None, has_gps=distance is not None, sample_count=moving,
            streams_path=f"made/up/{n}-{family}.npz", engine_version=ENGINE_VERSION)
        efforts = ActivityEfforts(
            start=start, utc_offset_min=60, family=family, indoor=distance is None, cut=None,
            gpx_altitude=False, distance_source="none" if distance is None else "gps", distance_m=distance,
            moving_s=moving, climb_m=climb, efforts=(), engine_version=ENGINE_VERSION,
            settings_version=records.EFFORT_SETTINGS.version())
        BestEffort.objects.create(
            athlete=athlete, activity=activity, family=family, start=start, utc_offset_min=60,
            distance_m=distance, moving_s=moving, climb_m=climb, data=efforts.to_dict(),
            engine_version=ENGINE_VERSION, settings_version=records.EFFORT_SETTINGS.version())
        ActivityLoad.objects.create(
            athlete=athlete, activity=activity, family=family, picked_method="heart_rate",
            picked_points=points, picked_confidence="medium", data={}, engine_version=ENGINE_VERSION)
        ActivityRoute.objects.create(
            athlete=athlete, activity=activity, family=family, indoor=distance is None, seconds=moving + 300,
            counts={}, engine_version=ENGINE_VERSION, settings_version=routes.ROUTE_SETTINGS.version())
        planted[activity.pk] = (n, family)
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        records.recompute(athlete.pk, now=now)
    return planted


def plant_markers(athlete: Athlete, markers: list[ActivityMarkers]) -> list[int]:
    """Workouts with only their row for the page "Progress" (``ActivityProgress``), written straight into the
    tables: twelve years of made-up markers in a second. Those without a marker because they were typed in
    (``by_hand``) become workouts without a file. Returns the activities' ids, in the markers' order."""
    from trailden_engine.version import ENGINE_VERSION
    from trailden_web.training.models import Activity, ActivityProgress

    typed = [set(m.reasons.values()) == {"by_hand"} for m in markers]
    made = Activity.objects.bulk_create([Activity(
        athlete=athlete, start_time=m.start, utc_offset_min=m.utc_offset_min, sport=m.family, sub_sport=None,
        family=m.family, indoor=False, elapsed_s=3_600.0, timer_s=3_600.0, distance_m=None,
        distance_source="none", ascent_m=None, descent_m=None, avg_speed_mps=None, avg_heart_rate=None,
        max_heart_rate=None, avg_power=None, max_power=None, avg_cadence=None, has_gps=False,
        has_file=not by_hand, sample_count=0 if by_hand else 3_600,
        streams_path="" if by_hand else f"made/up/{n}.npz", engine_version=ENGINE_VERSION)
        for n, (m, by_hand) in enumerate(zip(markers, typed, strict=True))])
    ActivityProgress.objects.bulk_create([ActivityProgress(
        athlete=athlete, activity=activity, family=m.family, data=m.to_dict(),
        settings_version=m.settings_version)
        for activity, m, by_hand in zip(made, markers, typed, strict=True) if not by_hand])
    return [activity.pk for activity in made]


def fresh_markers(athlete: Athlete, activity: Activity) -> dict[str, Any]:
    """What a workout's row for the page "Progress" holds when it is made from nothing: its primary file read
    now, his sport applied, nothing of the app's rows or streams used."""
    raw = ActivitySource.objects.of(athlete).get(activity=activity, primary=True).raw_file
    engine = read_activity(files.read_bytes(raw.stored_path or "", 10**8))
    edit = processing.edit_of(activity)
    if edit is not None and edit.sport_override:
        engine = replace(engine, sport_family=edit.sport_override)
    return markers_of(engine).to_dict()
