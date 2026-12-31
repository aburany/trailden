"""The made-up athlete: the command, through the real store path and a real worker, on the test database."""

from __future__ import annotations

import io
import json
import math
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from pytest_django.fixtures import Settings
from training_helpers import fresh_records, scratch, stored_records

from trailden_connectors.withings import Night
from trailden_engine.display import route_of
from trailden_engine.geo import EARTH_RADIUS_M, haversine_steps
from trailden_engine.load import prepare_activity
from trailden_engine.pipeline import read_activity
from trailden_engine.testing.synth import (
    LOOP,
    OUT_AND_BACK,
    Course,
    Leg,
    Pause,
    Point,
    Scenario,
    build,
    loop,
)
from trailden_web.core.models import Athlete
from trailden_web.training import (
    days,
    display_read,
    fitness,
    fitness_read,
    madeup,
    madeup_trails,
    recompute,
    records_read,
)
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityCurves,
    ActivityEdit,
    ActivityLoad,
    ActivityRoute,
    BestEffort,
    FitnessRecomputeMark,
    ImportBatch,
    MetricSnapshot,
    RawFile,
    RecordsRecomputeMark,
    ThresholdEntry,
)

EMAIL = "made-up-athlete@example.invalid"
DAYS = 21  # three weeks: a year is only the command's default


@pytest.fixture
def allowed(settings: Settings) -> Iterator[None]:
    settings.TRAILDEN_MADE_UP_DATA_ALLOWED = True
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")


def make(*args: str) -> str:
    out = io.StringIO()
    call_command("made_up_athlete", *args, stdout=out)
    return out.getvalue()


def everything(data_dir: Path) -> tuple[object, ...]:
    """What the command could change: the rows and the files."""
    tables = (Athlete, RawFile, Activity, ActivityLoad, ActivityCurves, ImportBatch, ThresholdEntry,
              MetricSnapshot, BestEffort, Achievement, ActivityRoute)
    return (tuple(model.objects.count() for model in tables),
            sorted(str(p) for p in data_dir.rglob("*") if p.is_file()))


def test_the_plan_of_three_weeks_counted_by_hand() -> None:
    """Monday rest; Tuesday and Thursday runs; Wednesday and Saturday rides; a swim on Friday in weeks 0
    and 2; a hike on the Sunday of week 0, long runs on the others."""
    plan = madeup.plan(days=DAYS)
    assert Counter(w.family for w in plan) == {"run": 8, "ride": 6, "swim": 2, "walk_hike": 1}
    assert Counter(w.fmt for w in plan) == {"fit": 14, "gpx": 2, "tcx": 1}  # GPX: hills (week 1), the hike
    assert [madeup.block_of(day, DAYS) for day in (5, 7, 9, 12, 13, 16, 17)] == [
        "normal", "easy", "easy", "normal", "hard", "hard", "normal"]
    assert madeup.ftp_change_day(DAYS) == 17
    # Compared in locals: a failed assert that named a plan, a scenario or a file would print the places.
    same_seed_same_plan = madeup.plan(days=DAYS) == plan
    assert same_seed_same_plan
    same_files = [w.file_bytes() for w in plan[:3]] == [w.file_bytes() for w in madeup.plan(days=DAYS)[:3]]
    assert same_files
    other_seed_other_plan = madeup.plan(seed=2, days=DAYS) != plan
    assert other_seed_other_plan
    assert madeup.DEFAULT_START.weekday() == 0
    assert madeup.DEFAULT_DAYS == 365
    # The two single workouts, placed like the blocks: the long run of day 13 (the first Sunday from 20 % on
    # that is not a hike's) ends with a car drive; the Wednesday of day 16 (the first from 50 %) is a virtual
    # ride. A year has them on days 76 and 184.
    variants = {w.day: w.variant for w in plan if w.variant}
    assert variants == {13: madeup.CAR_DRIVE, 16: madeup.VIRTUAL_RIDE}
    car, virtual = (next(w.scenario for w in plan if w.variant == kind)
                    for kind in (madeup.CAR_DRIVE, madeup.VIRTUAL_RIDE))
    speeds = [round(leg.speed_mps) for leg in car.parts if isinstance(leg, Leg)]
    assert speeds == [3, 15]
    virtual_with_positions = (virtual.sub_sport, virtual.origin is not None)
    assert virtual_with_positions == ("virtual_activity", True)
    start = madeup.DEFAULT_START
    assert (madeup.car_drive_day(start, 365), madeup.virtual_ride_day(start, 365)) == (76, 184)
    assert madeup.car_drive_day(start, 5) is None  # a span too short for one: none
    # Where the routes go, by name (never a position in a test's words): the trip's five outdoor workouts at
    # the park there, the virtual ride in its world, the rest from home; a year adds the hikes' trailheads.
    three_weeks, year = places(plan), places(madeup.plan())
    assert three_weeks == {"home": 7, "park": 5, "virtual": 1, "indoors": 4}
    assert year == {"home": 190, "trailheads": 13, "park": 5, "virtual": 1, "indoors": 77}
    shapes = Counter(w.scenario.course.kind for w in plan if w.scenario.course)
    assert shapes == {"out_and_back": 7, "loop": 6}  # the car drive is a loop (step 7b)


def test_the_workouts_entered_by_hand_counted_by_hand() -> None:
    """Every Monday (a rest day for the files): a gym session with a rating in even weeks, a walk without one
    in the weeks after them, a circuit with a rating in the weeks before. Their own random generator: the
    files' plan is the same with or without them."""
    three_weeks = madeup.plan_entered(days=DAYS)
    assert [(w.day, w.family, w.rating is not None, w.distance_m is not None) for w in three_weeks] == [
        (0, "strength", True, False), (7, "walk_hike", False, True), (14, "strength", True, False)]
    year = madeup.plan_entered()
    assert Counter(w.family for w in year) == {"strength": 27, "walk_hike": 13, "other": 13}
    assert sum(w.rating is None for w in year) == 13
    assert all((madeup.DEFAULT_START + timedelta(days=w.day)).weekday() == 0 for w in year)
    same = madeup.plan_entered(days=DAYS) == three_weeks
    assert same
    workout = three_weeks[0].workout()
    shape = (workout.family, workout.indoor, workout.elapsed_s == workout.moving_s)
    assert shape == ("strength", False, True)


def test_the_boat_trips_are_apart_from_everything_else() -> None:
    """Two in a year and in the browser check's 200 days from any weekday, on free Fridays (no other file that
    day); none in three weeks. As the owner's own trips: "Other", with positions and no heart rate."""
    boats = madeup.plan_boats()
    assert [(w.day, w.variant) for w in boats] == [(151, madeup.BOAT_MARKED), (333, madeup.BOAT_NOT_MARKED)]
    assert not {w.day for w in boats} & {w.day for w in madeup.plan()}
    assert madeup.plan_boats(days=DAYS) == []
    for weekday in range(7):
        start = madeup.DEFAULT_START + timedelta(days=weekday)
        found = madeup.plan_boats(start=start, days=200)
        assert [w.variant for w in found] == [madeup.BOAT_MARKED, madeup.BOAT_NOT_MARKED]
        assert not {w.day for w in found} & {w.day for w in madeup.plan(start=start, days=200)}
    read = read_activity(boats[0].file_bytes())
    shape = (read.sport, read.sport_family, read.indoor, read.summary.avg_heart_rate)
    assert shape == ("boating", "other", False, None)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("allowed")
def test_the_command_marks_the_first_boat_trip_and_leaves_the_second() -> None:
    days_ = 40  # the shortest span with both
    make("--days", str(days_))
    athlete = Athlete.objects.get(email=EMAIL)
    trips = {w.variant: Activity.objects.of(athlete).get(start_time=w.scenario.start)
             for w in madeup.plan_boats(days=days_)}
    assert set(trips) == {madeup.BOAT_MARKED, madeup.BOAT_NOT_MARKED}
    marked = ActivityEdit.objects.of(athlete).get()
    assert (marked.activity_id, marked.not_training) == (trips[madeup.BOAT_MARKED].pk, True)
    counted = {ref for ref, *_ in fitness.load_rows(athlete.pk)}
    assert trips[madeup.BOAT_MARKED].pk not in counted
    assert trips[madeup.BOAT_NOT_MARKED].pk in counted
    assert not FitnessRecomputeMark.objects.of(athlete).exists()
    assert not RecordsRecomputeMark.objects.of(athlete).exists()


def test_the_browser_checks_span_has_both_single_workouts_from_any_weekday() -> None:
    """The browser check makes 84 days up to today, so its span can start on any weekday: both single
    workouts are in it every time, and the car drive is cut out of its run (also when it falls on the
    trip)."""
    found = []
    for weekday in range(7):
        start = madeup.DEFAULT_START + timedelta(days=weekday)
        plan = madeup.plan(start=start, days=84)
        by_variant = {w.variant: w for w in plan if w.variant}
        car = by_variant[madeup.CAR_DRIVE]
        cut_s = prepare_activity(read_activity(car.file_bytes())).seconds_cut
        cut_out = cut_s == car.scenario.parts[1].duration_s
        found.append((sorted(by_variant), cut_out))
    assert found == [([madeup.CAR_DRIVE, madeup.VIRTUAL_RIDE], True)] * 7


def places(plan: list[madeup.PlannedWorkout]) -> Counter[str]:
    names = {madeup.HOME: "home", madeup.TRIP_PARK: "park", madeup.VIRTUAL_WORLD: "virtual", None: "indoors",
             **dict.fromkeys(madeup_trails.TRAILHEADS, "trailheads")}
    return Counter(names.get(w.scenario.origin, "elsewhere") for w in plan)


def box_around(place: tuple[float, float]) -> tuple[float, float, float, float]:
    """About 30 km each way of a made-up place: (south, west, north, east)."""
    lat, lon = place
    return (lat - 0.3, lon - 0.4, lat + 0.3, lon + 0.4)


def metres_from_first(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """How far each point is from the first one (great circle, the engine's Earth radius)."""
    phi, lam = np.radians(lat), np.radians(lon)
    a = (np.sin((phi - phi[0]) / 2) ** 2
         + np.cos(phi[0]) * np.cos(phi) * np.sin((lam - lam[0]) / 2) ** 2)
    metres: np.ndarray = 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.minimum(a, 1.0)))
    return metres


def test_the_courses_through_the_engine() -> None:
    """The three weeks' files read back: every outdoor route a line of many points with no point thrown out,
    loops back where they began, out-and-backs farthest half way along, the distance between the points
    what the file recorded (within 0.5 %); the car drive cut out of the run and its own segment; the virtual
    ride a line, indoors. Asserts on metres, seconds and counts only."""
    loops = backs = 0
    for workout in madeup.plan(days=DAYS):
        activity = read_activity(workout.file_bytes())
        route = route_of(activity)
        if workout.scenario.origin is None:
            assert not route.has_route
            continue
        lat, lon, along = (activity.streams.channels[name] for name in ("lat", "lon", "distance"))
        has = ~np.isnan(lat)
        lat, lon, along = lat[has], lon[has], along[has]
        recorded = sum(p.speed_mps * p.duration_s for p in workout.scenario.parts if isinstance(p, Leg))
        between = float(np.sum(haversine_steps(lat, lon)))
        close_to_recorded = abs(between - recorded) < 0.005 * recorded
        assert close_to_recorded
        from_start = metres_from_first(lat, lon)
        course = workout.scenario.course
        assert course is not None
        if course.kind == LOOP:
            loops += 1
            comes_back = float(from_start[-1]) < 20.0
            assert comes_back
        else:
            backs += 1
            farthest = float(along[int(np.argmax(from_start))] / along[-1])  # the share of the distance
            turns_half_way = abs(farthest - 0.5) < 0.01
            assert turns_half_way
        assert route.detail is not None
        kinds = [segment.kind for segment in route.detail.segments]
        points = min(len(segment.lat) for segment in route.detail.segments)
        assert points > 5
        thrown_out = route.counts.get("jumped", 0) + route.counts.get("impossible", 0)
        assert thrown_out == 0
        # Locals again: a failed assert that named the workout or the prepared form would print the places.
        cut_s = prepare_activity(activity).seconds_cut
        variant, indoor = workout.variant, route.indoor
        if variant == madeup.CAR_DRIVE:
            car_s = workout.scenario.parts[1].duration_s
            assert kinds == ["route", "cut"]
            assert cut_s == car_s
        else:
            assert "cut" not in kinds
            assert cut_s == 0
        assert indoor is (variant == madeup.VIRTUAL_RIDE)
    assert (loops, backs) == (6, 7)


def flat_from(origin: tuple[float, float], points: list[Point]) -> np.ndarray:
    """The points as metres east and north of ``origin``, one row each."""
    lat = np.array([p.lat for p in points], dtype=float)
    lon = np.array([p.lon for p in points], dtype=float)
    north = np.radians(lat - origin[0]) * EARTH_RADIUS_M
    return np.column_stack([np.radians(lon - origin[1]) * EARTH_RADIUS_M * np.cos(np.radians(lat)), north])


def test_the_hikes_walk_on_paths_that_they_share() -> None:
    """Five years of hikes (65): every trailhead has several, there and back and round; each walks its first
    1.7 km at least on the same ground as all the others from there, and they part later. A path is as high on
    the way back as on the way there, highest half way along. It bends to both sides: no straight line, no
    circle. Asserts on yes, no and counts only."""
    hikes = [w.scenario for w in madeup.plan(days=1826) if w.family == "walk_hike"]
    assert len(hikes) == 65
    walked: dict[tuple[float, float], list[np.ndarray]] = {}
    kinds: dict[tuple[float, float], set[str]] = {}
    for scenario in hikes:
        origin, course = scenario.origin, scenario.course
        assert origin is not None
        assert course is not None
        points = build(scenario).points
        along = np.array([p.distance for p in points])
        high = np.array([p.altitude for p in points], dtype=float)
        at = flat_from(origin, points)
        out = np.arange(0.0, along[-1] / 2, 20.0)  # the way there, and the same places on the way back
        ways = [np.column_stack([np.interp(metres, along, column) for column in (at[:, 0], at[:, 1], high)])
                for metres in (out, along[-1] - out)]
        there, back = ways
        climb_fits = bool(np.abs(there[:, 2] - back[:, 2]).max() < 1.0)
        assert climb_fits
        highest_half_way = bool(np.interp(along[-1] / 2, along, high) == high.max() == 550.0)
        assert highest_half_way
        apart = np.hypot(*(there - back)[:, :2].T)
        round_trip = bool(apart.max() > 300.0)
        assert round_trip is (course.kind == LOOP)
        same_first_path = bool(apart[out < 1700.0].max() < 2.0)
        assert same_first_path
        steps = np.diff(there[::5, :2], axis=0)  # every 100 m
        turns = np.sin(np.diff(np.arctan2(steps[:, 1], steps[:, 0])))
        both_sides = bool(0.25 < (turns > 0).mean() < 0.75)
        assert both_sides
        bends = bool(out[-1] > 1.15 * math.hypot(*there[-1, :2]))
        assert bends
        walked.setdefault(origin, []).append(there[:, :2])
        kinds.setdefault(origin, set()).add(course.kind)
    assert len(walked) == len(madeup_trails.TRAILHEADS) == 4
    assert all(found == {LOOP, OUT_AND_BACK} for found in kinds.values())
    for grounds in walked.values():
        assert len(grounds) >= 6
        parted = []  # how far each walks with the first one, in metres
        for other in grounds[1:]:
            both = min(len(grounds[0]), len(other))
            gone = np.hypot(*(grounds[0][:both] - other[:both]).T) > 50.0
            parted.append(20 * int(np.argmax(gone)) if gone.any() else None)
        assert None in parted  # one of them again
        part = [metres for metres in parted if metres is not None]
        assert min(part) >= 1700  # and none leaves before the fork


def test_without_a_course_the_points_still_run_due_north() -> None:
    """The opt-in leaves the default alone: every other test's file is what it was."""
    scenario = Scenario((Leg(300, 3.0), Pause(30), Leg(300, 4.0)), origin=madeup.HOME)
    points = build(scenario).points
    first = points[0]
    north = all(p.lon == first.lon and p.lat == first.lat + math.degrees(p.distance / EARTH_RADIUS_M)
                for p in points)
    assert north
    shaped = build(replace(scenario, course=loop())).points
    moved = [(p.lat, p.lon) for p in shaped] != [(p.lat, p.lon) for p in points]
    assert moved
    same_otherwise = [(p.t, p.distance, p.speed) for p in shaped] == [
        (p.t, p.distance, p.speed) for p in points]
    assert same_otherwise
    with pytest.raises(ValueError, match="once"):
        Course(OUT_AND_BACK, ((0.0, 0.0), (1.0, 0.0)), laps=2)
    with pytest.raises(ValueError, match="starts at"):
        Course(LOOP, ((5.0, 0.0), (1.0, 0.0)))


def test_the_trip_of_three_weeks_counted_by_hand() -> None:
    """The trip: nine days from day 3 (the first at 10 % of 21), in New York. The watch's files there carry
    UTC-5: the Thursday run, the Friday swim, the Saturday ride, the next Tuesday's run. At home a watch's
    file carries Budapest's +1 (December); GPX, TCX and the three indoor rides carry none."""
    assert madeup.trip_days(DAYS) == range(3, 12)
    plan = madeup.plan(days=DAYS)
    offsets = {w.day: w.scenario.utc_offset_s for w in plan}
    assert [day for day, offset in offsets.items() if offset == -5 * 3600] == [3, 4, 5, 8]
    assert Counter(offsets.values()) == {3600: 7, None: 6, -5 * 3600: 4}
    # The runs on the trip are at 23:15 in New York: 04:15 UTC the next day.
    runs = {w.day: w.scenario.start for w in plan if w.family == "run" and w.day in madeup.trip_days(DAYS)}
    assert runs == {3: datetime(2025, 12, 5, 4, 15, tzinfo=UTC), 8: datetime(2025, 12, 10, 4, 15, tzinfo=UTC),
                    10: datetime(2025, 12, 12, 4, 15, tzinfo=UTC)}  # day 10: the hills, a GPX file
    assert madeup.trip_days(365) == range(37, 46)
    assert madeup.trip_days(5) == range(1, 5)  # a short span still has one, cut at its end


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("allowed")
def test_the_command_makes_the_athlete_and_a_second_run_changes_nothing(data_dir: Path) -> None:
    out = make("--days", str(DAYS))
    athlete = Athlete.objects.get(email=EMAIL)
    assert out == (f"made-up athlete {athlete.pk}: received=17 new=17 duplicate=0 processed=17 failed=0 "
                   "waiting=0 entered=3 weights=13 nights=9 machine_nights=19\n")
    # The files' 17, and the three workouts entered by hand (Mondays: two gym sessions, a walk).
    families = Counter(Activity.objects.of(athlete).values_list("family", flat=True))
    assert families == {"run": 8, "ride": 6, "swim": 2, "walk_hike": 2, "strength": 2}
    by_hand = Activity.objects.of(athlete).filter(has_file=False)
    assert sorted(by_hand.values_list("family", flat=True)) == ["strength", "strength", "walk_hike"]
    assert ActivityLoad.objects.of(athlete).count() == 20
    assert ActivityCurves.objects.of(athlete).count() == 17
    assert sorted(ActivityLoad.objects.of(athlete).filter(activity__has_file=False)
                  .values_list("picked_method", flat=True)) == ["fallback", "rpe", "rpe"]
    assert set(RawFile.objects.of(athlete).values_list("status", flat=True)) == {"processed"}
    assert RawFile.objects.of(athlete).filter(gzipped=True).count() >= 1
    # Typed-in thresholds (not suggestions): the first set, and the higher FTP after the hard block.
    entries = ThresholdEntry.objects.of(athlete)
    assert set(entries.values_list("basis", flat=True)) == {"manual"}
    later = datetime(2025, 12, 18, tzinfo=UTC)  # day 17
    assert entries.get(key="ride.ftp", valid_from=later).value == madeup.FTP_AFTER_HARD_BLOCK
    for load in ActivityLoad.objects.of(athlete).filter(activity__has_file=True).select_related("activity"):
        expected = later if load.activity.start_time >= later else datetime(2025, 12, 1, tzinfo=UTC)
        assert load.thresholds_valid_from == expected
        if load.family == "ride":
            assert load.picked_method == "power" or load.activity.avg_power is None
    assert ActivityLoad.objects.of(athlete).filter(family="run", picked_method="grade_adjusted_pace").exists()
    assert ActivityLoad.objects.of(athlete).filter(family="ride", picked_method="heart_rate").exists()
    # Which day: every workout on the day it was planned for (the trip's runs too, at 04:15 UTC the next day),
    # except the GPX run on the trip: its file recorded no offset, so the home zone puts it on the next day.
    activities = list(Activity.objects.of(athlete))
    assert Counter(a.utc_offset_min for a in activities) == {60: 7, None: 9, -300: 4}
    found = days.days_of(athlete, activities)
    by_start = {a.start_time: found[a.pk] for a in activities}
    planned = {w.scenario.start: madeup.DEFAULT_START + timedelta(days=w.day) for w in madeup.plan(days=DAYS)}
    planned[datetime(2025, 12, 12, 4, 15, tzinfo=UTC)] = date(2025, 12, 12)  # day 10 is the 11th
    planned.update({w.start: madeup.DEFAULT_START + timedelta(days=w.day)
                    for w in madeup.plan_entered(days=DAYS)})  # no offset: the home zone's day
    assert by_start == planned
    assert by_start[datetime(2025, 12, 5, 4, 15, tzinfo=UTC)] == date(2025, 12, 4)  # it crosses midnight
    # The fitness rows (step 5b): there, a full run's, from the first workout's day to the last one's.
    stored = MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key")
    rows = [fitness.metric_row(r) for r in stored]
    assert rows == scratch(athlete)
    assert (rows[0].date, rows[-1].date) == (min(found.values()), max(found.values()))
    assert {r.scope for r in rows} == {"all", "sport:run", "sport:ride", "sport:swim", "sport:walk_hike",
                                       "sport:strength"}
    assert not FitnessRecomputeMark.objects.of(athlete).exists()
    # And what a page reads goes on to today.
    today = fitness_read.local_today(days.home_zone_of(athlete))
    assert fitness_read.series(athlete, madeup.DEFAULT_START, today).days[-1].date == today
    # The best efforts and the records (step 5c): there, a fresh records_of's; streaks and totals read.
    assert BestEffort.objects.of(athlete).count() == 20  # a workout without a file: its totals only
    assert Achievement.objects.of(athlete).filter(retired_at__isnull=True).exists()
    assert not Achievement.objects.of(athlete).filter(activity__has_file=False).exists()
    assert stored_records(athlete) == fresh_records(athlete)
    assert not RecordsRecomputeMark.objects.of(athlete).exists()
    assert records_read.family_records(athlete, "run").efforts
    assert records_read.streaks(athlete).streaks.days_longest.length >= 2
    months = records_read.totals(athlete, "month", madeup.DEFAULT_START, max(found.values())).totals
    assert sum(t.count for t in months if t.scope == "all") == 20
    # The route lines (step 7): one row per workout, a line for each one with positions (the runs, the outdoor
    # rides, the hike, the virtual ride), none for the indoor rides and the pool swims; the heatmap draws the
    # outdoor lines, the virtual ride's not (indoors). The made-up routes are loops and out-and-backs (step
    # 7b): many points a segment, seven lines around home, five at the trip's park.
    lines = ActivityRoute.objects.of(athlete)
    assert lines.count() == 17
    assert lines.filter(detail__isnull=False).count() == 13
    assert sorted(lines.filter(detail__isnull=True).values_list("family", "indoor")) == [
        ("ride", True)] * 2 + [("swim", True)] * 2  # a pool is indoors
    assert recompute.stale_raw_files(athlete.pk, everything=False) == []
    assert recompute.stale_entered(athlete.pk, everything=False) == []
    heatmap = display_read.heatmap(athlete, (-90.0, -180.0, 90.0, 180.0))
    assert (len(heatmap.lines), heatmap.pending, heatmap.outdated) == (12, False, False)
    fewest = min(len(segment) for line in heatmap.lines for segment in line.segments)
    assert fewest > 5
    around = {name: len(display_read.heatmap(athlete, box_around(place)).lines)
              for name, place in (("home", madeup.HOME), ("park", madeup.TRIP_PARK))}
    assert around == {"home": 7, "park": 5}
    first_run = lines.filter(family="run").order_by("activity__start_time").first()
    assert first_run is not None
    page = display_read.route(athlete, first_run.activity_id)
    assert page is not None
    assert page.state == display_read.ROUTE
    # The car drive is a segment of its own (the map draws it dimmed); the virtual ride a line, indoors.
    single = {w.variant: w.scenario.start for w in madeup.plan(days=DAYS) if w.variant}
    shown = {}
    for variant, start in single.items():
        found = display_read.route(athlete, Activity.objects.of(athlete).get(start_time=start).pk)
        assert found is not None
        assert found.route is not None
        assert found.route.detail is not None
        shown[variant] = (found.state, found.route.indoor, [s.kind for s in found.route.detail.segments])
    assert shown == {madeup.CAR_DRIVE: (display_read.ROUTE, False, ["route", "cut"]),
                     madeup.VIRTUAL_RIDE: (display_read.ROUTE, True, ["route"])}

    before = everything(data_dir)
    with pytest.raises(CommandError, match="exists already"):
        make("--days", str(DAYS))
    assert everything(data_dir) == before


@pytest.mark.django_db
@pytest.mark.usefixtures("allowed")
@pytest.mark.parametrize("email", ["someone@example.com", "x@example.invalid.example.com",
                                   "x@sub.example.invalid", "not an email"])
def test_an_email_outside_example_invalid_is_refused(email: str, data_dir: Path) -> None:
    with pytest.raises(CommandError, match=r"example\.invalid"):
        make("--email", email, "--days", "7")
    assert not Athlete.objects.exists()
    assert not any(data_dir.iterdir())


@pytest.mark.django_db
def test_without_the_development_settings_it_refuses(data_dir: Path) -> None:
    with pytest.raises(CommandError, match="development settings only"):
        make("--days", "7")
    assert not Athlete.objects.exists()
    assert not any(data_dir.iterdir())


@pytest.mark.django_db
def test_a_production_data_folder_is_refused(settings: Settings) -> None:
    settings.TRAILDEN_MADE_UP_DATA_ALLOWED = True
    settings.TRAILDEN_DATA_DIR = Path("/srv/training/data")
    with pytest.raises(CommandError, match="production"):
        make("--days", "7")
    assert not Athlete.objects.exists()


def test_the_production_settings_refuse_it_before_touching_anything(tmp_path: Path) -> None:
    """The real command line, with the production settings: refused before the database is even asked."""
    env = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "trailden_web.settings",
           "TRAILDEN_SECRET_KEY": "k" * 40, "TRAILDEN_DB_HOST": "/nonexistent/no-database-here",
           "TRAILDEN_DATA_DIR": str(tmp_path / "prod-data")}
    reply = subprocess.run([sys.executable, "-m", "trailden_web.manage", "made_up_athlete", "--days", "7"],
                           env=env, capture_output=True, text=True, check=False, timeout=120)
    assert reply.returncode != 0
    assert "refused: made-up data is for the development settings only" in reply.stderr
    assert not (tmp_path / "prod-data").exists()


# --- routes from a file (heatmap round 3) ---------------------------------------------------------

SEA = (10.0, -30.0)  # an invented place in open sea: the tiny files' home (latitude, longitude)


def invented(kind: str, km: float) -> list[list[float]]:
    """An invented route from ``SEA``, ``km`` long, as a routes file holds it ([longitude, latitude]): a
    square round trip, or a line one way."""
    corners = [(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)] if kind == "square" else [(0, 0), (0, 4)]
    side = km * 1000 / 4
    per_degree = math.radians(1.0) * EARTH_RADIUS_M
    return [[SEA[1] + x * side / (per_degree * math.cos(math.radians(SEA[0] + y * side / per_degree))),
             SEA[0] + y * side / per_degree] for x, y in corners]


def routes_file(tmp_path: Path, content: object) -> Path:
    path = tmp_path / "routes.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    return path


def off_the_route(lat: float, lon: float, route: list[list[float]]) -> float:
    """How far a point is from an invented route, in metres (flat, near ``SEA``)."""
    per_degree = math.radians(1.0) * EARTH_RADIUS_M

    def flat(at_lon: float, at_lat: float) -> tuple[float, float]:
        return (at_lon - SEA[1]) * per_degree * math.cos(math.radians(at_lat)), (at_lat - SEA[0]) * per_degree

    px, py = flat(lon, lat)
    best = math.inf
    for (lon0, lat0), (lon1, lat1) in pairwise(route):
        (x0, y0), (x1, y1) = flat(lon0, lat0), flat(lon1, lat1)
        along = ((px - x0) * (x1 - x0) + (py - y0) * (y1 - y0)) / math.hypot(x1 - x0, y1 - y0) ** 2
        along = max(0.0, min(1.0, along))
        best = min(best, math.hypot(px - x0 - along * (x1 - x0), py - y0 - along * (y1 - y0)))
    return best


def test_with_a_routes_file_the_outdoor_workouts_from_home_follow_it(tmp_path: Path) -> None:
    """Each run and ride from home goes along a route of the file, at the route's own size and from its start;
    the trip, the hike, the virtual ride and the indoor workouts are what they are without the file. Asserts
    on metres and counts only."""
    listed = [invented("square", 8.0)] * 4 + [invented("square", 9.0), invented("square", 17.0),
                                              invented("square", 60.0), invented("line", 15.0)]
    routes = madeup.read_routes(routes_file(tmp_path, listed))
    assert [round(route.length_m) for route in routes] == [8000] * 4 + [9000, 17000, 60000, 30000]
    plain, routed = madeup.plan(days=DAYS), madeup.plan(days=DAYS, routes=routes)
    assert [(w.day, w.family, w.fmt, w.variant) for w in routed] == [
        (w.day, w.family, w.fmt, w.variant) for w in plain]
    followed = 0
    for before, after in zip(plain, routed, strict=True):
        from_home = before.scenario.origin == madeup.HOME
        unchanged = before == after
        assert unchanged is not from_home
        if not from_home:
            continue
        followed += 1
        points = build(after.scenario).points
        far = min(max(off_the_route(p.lat, p.lon, route) for p in points[::20]
                      if p.lat is not None and p.lon is not None) for route in listed)
        on_a_route = far < 1.0
        assert on_a_route
        same_start = after.scenario.start == before.scenario.start
        assert same_start
        # The speeds stay (but for the whole seconds): the workout lasts as long as its route.
        parts = zip(before.scenario.parts, after.scenario.parts, strict=True)
        changed = [abs(a.speed_mps / b.speed_mps - 1) for b, a in parts
                   if isinstance(b, Leg) and isinstance(a, Leg)]
        assert max(changed) < 0.005
    assert followed == 7
    same_again = madeup.plan(days=DAYS, routes=routes) == routed
    assert same_again


def test_a_route_is_picked_by_its_distance_and_a_usual_one_often(tmp_path: Path) -> None:
    """A year: the runs take the run-long routes and the rides the ride-long ones; a loop that is in the file
    many times is taken many times, one that is in it once at most once while others are left."""
    listed = [*([invented("square", 8.5)] * 100), *[invented("square", 7.0 + n / 100) for n in range(100)],
              *([invented("square", 17.0)] * 30), *([invented("square", 55.0)] * 40),
              *[invented("square", 40.0 + n) for n in range(40)]]
    routes = madeup.read_routes(routes_file(tmp_path, listed))
    taken: dict[str, Counter[int]] = {"run": Counter(), "ride": Counter()}
    for workout in madeup.plan(routes=routes):
        scenario = workout.scenario
        if workout.variant or scenario.origin is None or abs(scenario.origin[0] - SEA[0]) > 1:
            continue
        metres = sum(p.speed_mps * p.duration_s for p in scenario.parts if isinstance(p, Leg))
        taken[workout.family][round(metres / 10)] += 1
    assert sum(taken["run"].values()) == 138
    assert sum(taken["ride"].values()) == 51
    assert max(taken["run"]) <= 1700
    assert min(taken["ride"]) >= 4000
    assert taken["run"][850] > 20
    assert taken["ride"][5500] > 10
    once = [n for metres, n in taken["run"].items() if metres not in (850, 1700)]
    assert max(once) == 1


BAD_ROUTES = {
    "not JSON": "[[[1, 2]",
    "a list of routes": {"routes": []},
    "no route in it": [],
    "route 2 has fewer than two points": [[[-30, 10], [-30, 10.1]], [[-30, 10]]],
    "route 1 has a point that is not": [[[-30, 10], [-30, "10.123456"]]],
    "route 1 has a point that is not [longitude": [[[-30, 10], [-30, 10.1, 5]]],
    "route 1 has a point that is off the map": [[[-30, 10], [-30, 97.123456]]],
    "route 1 has a point that is off": "[[[-30, 10], [NaN, 10.1]]]",
    "route 1 goes nowhere": [[[-30, 10], [-30, 10]]],
}


@pytest.mark.parametrize("what", list(BAD_ROUTES))
def test_a_bad_routes_file_is_refused_with_plain_words(what: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=re.escape(what)) as refused:
        madeup.read_routes(routes_file(tmp_path, BAD_ROUTES[what]))
    assert "123456" not in str(refused.value)  # what is wrong and in which route, never a place


@pytest.mark.django_db
@pytest.mark.usefixtures("allowed")
def test_the_command_refuses_a_bad_or_absent_routes_file_before_making_anything(
        tmp_path: Path, data_dir: Path) -> None:
    with pytest.raises(CommandError, match="refused: the routes file is not JSON"):
        make("--days", "7", "--routes", str(routes_file(tmp_path, "nonsense")))
    with pytest.raises(CommandError, match="refused: the routes file can't be read"):
        make("--days", "7", "--routes", str(tmp_path / "none.json"))
    assert not Athlete.objects.exists()
    assert not any(data_dir.iterdir())


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("allowed", "data_dir")
def test_the_command_takes_a_routes_file(tmp_path: Path) -> None:
    out = make("--days", "14", "--routes", str(routes_file(tmp_path, [invented("square", 8.0)] * 20)))
    athlete = Athlete.objects.get(email=EMAIL)
    assert "failed=0 waiting=0" in out
    at_sea = display_read.heatmap(athlete, box_around(SEA)).lines
    planned = [w for w in madeup.plan(days=14) if w.scenario.origin == madeup.HOME]
    assert len(at_sea) == len(planned) > 0
    left = display_read.heatmap(athlete, box_around(madeup.HOME)).lines  # the boats keep their lake
    assert [line.family for line in left] == ["other"] * len(madeup.plan_boats(days=14))


def test_the_development_settings_allow_it_and_keep_files_in_an_ignored_folder_of_the_checkout() -> None:
    import trailden_web.settings_dev as dev

    repo = Path(dev.__file__).resolve().parents[3]
    assert dev.TRAILDEN_MADE_UP_DATA_ALLOWED is True
    if "TRAILDEN_DATA_DIR" not in os.environ:
        assert repo / "data" / "dev" == dev.TRAILDEN_DATA_DIR
    assert "/data/" in (repo / ".gitignore").read_text().splitlines()
    assert date(2025, 12, 1) == madeup.DEFAULT_START


def test_the_years_for_the_progress_page_hold_the_one_true_change() -> None:
    """``plan_years``: the same arguments give the same plan, its counts are his rhythm, the break is one, and
    the swims are ``YEARS_BETTER`` faster at the end, as the lengths in the files say."""
    last = date(2026, 12, 27)
    made = madeup.plan_years(1, last, 3)
    assert made == madeup.plan_years(1, last, 3)
    assert made != madeup.plan_years(2, last, 3)
    assert madeup.plan_years(1, last, 0) == []
    counts = Counter(workout.family for workout in made)
    assert (counts["ride"], counts["walk_hike"], counts["run"]) == (91, 91, 5)
    assert 240 < counts["swim"] < 260
    swims = [w for w in made if w.family == "swim"]
    gaps = [b.day - a.day for a, b in pairwise(swims)]
    assert max(gaps) >= madeup.YEARS_BREAK[0] - madeup.YEARS_BREAK[1]
    assert sum(gap > 4 for gap in gaps) == 1

    def pace(workouts: list[madeup.PlannedWorkout]) -> float:
        return float(np.median([seconds for w in workouts for seconds in w.scenario.length_times_s or ()
                                if seconds != 20.0]))

    days_in_all = 3 * 365
    late = [w for w in swims if w.day >= days_in_all - madeup.YEARS_BETTER_DAYS]
    before = [w for w in swims if w.day < days_in_all - madeup.YEARS_BETTER_DAYS]
    assert pace(before) / pace(late) == pytest.approx(1 + madeup.YEARS_BETTER["swim"], abs=0.02)
    assert read_activity(late[-1].file_bytes()).streams.pool is not None
    assert max(w.scenario.start.date() for w in made) <= last


@pytest.mark.django_db
@pytest.mark.parametrize("years", ["-1", "13"])
def test_the_command_refuses_too_many_years(allowed: None, years: str) -> None:
    with pytest.raises(CommandError, match="--progress-years"):
        call_command("made_up_athlete", "--progress-years", years)


def test_the_mask_goes_on_and_comes_off_near_the_time_in_bed() -> None:
    """The two sources of a made-up night fit: a page that shows both on one line looks like a night."""
    start, home = date(2026, 1, 1), ZoneInfo("Europe/Budapest")
    slept: dict[date, list[Night]] = {}
    for one in madeup.plan_nights(1, start, 365):
        slept.setdefault(one.end.astimezone(home).date(), []).append(one)
    both = several = 0
    for made in madeup.plan_machine_nights(1, start, 365):
        day = made.evening + timedelta(days=1)
        assert start <= day < start + timedelta(days=365)
        uses = [use for use in made.uses if use.start.hour >= 18 or use.start.date() == day]
        if day not in slept or not uses:
            continue
        both, several = both + 1, several + (len(uses) > 1)
        bed = slept[day][0].start.astimezone(home).replace(tzinfo=None)
        assert timedelta(0) < uses[0].start - bed < timedelta(minutes=30)
        for use in uses:
            assert all(event.at_s <= use.minutes * 60 for event in use.events)
    assert both > 200
    assert several > both / 2
