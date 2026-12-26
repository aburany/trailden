"""What the pages read to draw a workout (``display_read``): one workout's route, the heatmap, one workout's
chart. With their query counts, and the proof that the heatmap never reads a detail line.

**No position is ever named inside an assert**, nor a box, a stored line or a reader's result's values:
pytest prints what an assert names. Each check is a local yes/no or count. The query counts are taken with
``CaptureQueriesContext`` and asserted as numbers: ``django_assert_num_queries`` prints the SQL with its
parameters on a failure, and the heatmap's parameters are a box.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from django.db import ProgrammingError, connection, transaction
from django.test.utils import CaptureQueriesContext
from training_helpers import (
    T0,
    car_run,
    days,
    fresh_route,
    run,
    store_and_process,
    stored_route,
    trainer_ride,
    virtual_ride,
)

from trailden_engine.display import KIND_CUT, KIND_ROUTE, ChartSettings, RouteLine, RouteSegment, chart_of
from trailden_engine.display import ActivityRoute as EngineRoute
from trailden_engine.load import prepare_activity
from trailden_engine.pipeline import read_activity
from trailden_engine.testing.synth import Leg, Scenario, to_fit
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import days as day_rules
from trailden_web.training import display_read, files, jobs, processing, routes
from trailden_web.training.display_read import MISSING, NO_ROUTE, PENDING, ROUTE
from trailden_web.training.models import Activity, ActivityRoute, AthleteProfile, RawFile

# A planted place for the readers' own reprs: looked for in everything a result prints.
PLACE = (11.11223344, 22.33445566)
PLACE_MARKERS = ("11.1122", "22.3344")
WORLD = (-90.0, -180.0, 90.0, 180.0)


def queries(call: Callable[[], object]) -> tuple[int, list[str], object]:
    """How many queries ``call`` made, their SQL, and what it returned."""
    with CaptureQueriesContext(connection) as context:
        out = call()
    return len(context.captured_queries), [q["sql"] for q in context.captured_queries], out


def shows_no_place(text: str) -> bool:
    return not any(marker in text for marker in PLACE_MARKERS)


# ------------------------------------------------------------------ one workout's route


@pytest.mark.django_db
def test_one_workouts_route_pending_none_or_its_line(athlete: Athlete, other_athlete: Athlete) -> None:
    store_and_process(athlete, car_run(T0, origin=PLACE), trainer_ride(T0 + days(1)),
                      virtual_ride(T0 + days(2)), run(T0 + days(3)))
    car, trainer, virtual, plain = sorted(Activity.objects.of(athlete), key=lambda a: a.start_time)
    ActivityRoute.objects.of(athlete).filter(activity=plain).delete()  # not worked out yet

    count, _, found = queries(lambda: display_read.route(athlete, car.pk))
    assert count == 1
    assert isinstance(found, display_read.WorkoutRoute)
    assert (found.state, found.outdated) == (ROUTE, False)
    assert found.route is not None
    assert found.route.detail is not None
    assert [s.kind for s in found.route.detail.segments] == [KIND_ROUTE, KIND_CUT, KIND_ROUTE]
    assert all(s.seconds is not None for s in found.route.detail.segments)  # each point's second, for hover
    assert found.route.bbox is not None
    assert found.route.indoor is False
    same_as_stored = found.route == stored_route(athlete, car.pk) == fresh_route(athlete, car.pk)
    assert same_as_stored
    # It prints as counts: the planted place is in the result, not in what it prints.
    holds = not shows_no_place(str(found.route.to_dict()))
    assert holds
    assert shows_no_place(repr(found))
    assert shows_no_place(f"{found} {found.route} {found.route.detail.segments}")

    none = display_read.route(athlete, trainer.pk)
    assert none is not None
    assert (none.state, none.route is not None) == (NO_ROUTE, True)
    assert none.route is not None
    no_box = none.route.bbox is None
    assert (none.route.has_route, none.route.indoor, no_box) == (False, True, True)
    virtual_route = display_read.route(athlete, virtual.pk)
    assert virtual_route is not None
    assert virtual_route.route is not None
    assert (virtual_route.state, virtual_route.route.indoor) == (ROUTE, True)  # its own page only
    # No row, and nothing waits to make it: missing (the next update makes it). A recompute of this athlete
    # waiting or running (freshness's own test): pending, it comes in a moment. Still one query.
    missing = display_read.route(athlete, plain.pk)
    assert missing is not None
    assert (missing.state, missing.route, missing.outdated) == (MISSING, None, False)
    jobs.recompute_stale.defer(athlete_id=other_athlete.pk, everything=False)  # not this athlete's
    still = display_read.route(athlete, plain.pk)
    assert still is not None
    assert still.state == MISSING
    jobs.recompute_stale.defer(athlete_id=athlete.pk, everything=False)
    count, _, pending = queries(lambda: display_read.route(athlete, plain.pk))
    assert count == 1
    assert isinstance(pending, display_read.WorkoutRoute)
    assert (pending.state, pending.route, pending.outdated) == (PENDING, None, False)

    ActivityRoute.objects.of(athlete).filter(activity=car).update(engine_version="0.0.1")
    old = display_read.route(athlete, car.pk)
    assert old is not None
    assert (old.state, old.outdated) == (ROUTE, True)  # drawn as it is; the next update makes it again
    assert display_read.route(other_athlete, car.pk) is None  # another athlete's workout
    assert display_read.route(athlete, max(a.pk for a in Activity.objects.all()) + 1) is None
    with pytest.raises(TypeError):
        display_read.route(athlete, str(car.pk))  # type: ignore[arg-type]


# ------------------------------------------------------------------ the heatmap


def made_route(box: tuple[float, float, float, float], *, kinds: Sequence[str] = (KIND_ROUTE,),
               family: str = "run", indoor: bool = False, version: str | None = None) -> EngineRoute:
    """An engine route whose box is ``box``: each segment a straight piece from its south-west corner to its
    north-east one (the engine checks it)."""
    south, west, north, east = box
    segments = tuple(RouteSegment(kind, (south, north), (west, east)) for kind in kinds)
    timed = tuple(RouteSegment(kind, (south, north), (west, east), (2 * i, 2 * i + 1))
                  for i, kind in enumerate(kinds))
    return EngineRoute(family=family, indoor=indoor, seconds=600, detail=RouteLine(3.0, timed),
                         overview=RouteLine(25.0, segments), bbox=box,
                         settings_version=version or routes.ROUTE_SETTINGS.version())


def planted(athlete: Athlete, start: datetime, box: tuple[float, float, float, float] | None, *,
            offset: int | None = None, **route: Any) -> Activity:
    """An activity row and its route row, written directly (no file): ``box`` None is a workout without a
    route."""
    family = route.get("family", "run")
    activity = Activity.objects.create(
        athlete=athlete, start_time=start, utc_offset_min=offset, sport="running", family=family,
        indoor=route.get("indoor", False), elapsed_s=600.0, timer_s=600.0, distance_source="gps",
        has_gps=box is not None, sample_count=600, streams_path=f"made-up/{start.timestamp():.0f}.npz",
        engine_version=ENGINE_VERSION)
    found = made_route(box, **route) if box is not None else EngineRoute(
        family=family, indoor=False, seconds=600, detail=None, overview=None, bbox=None,
        settings_version=routes.ROUTE_SETTINGS.version())
    ActivityRoute.objects.create(athlete=athlete, activity=activity, **routes.route_columns(found))
    return activity


def drawn(found: display_read.Heatmap) -> list[int]:
    return [line.activity_id for line in found.lines]


def meets(row: tuple[float, float, float, float], asked: tuple[float, float, float, float]) -> bool:
    """The reference rule, worked out another way than the reader's: the row's longitudes shifted by whole
    turns, each compared with the asked span as plain intervals."""
    if row[2] < asked[0] or row[0] > asked[2]:
        return False
    if asked[3] - asked[1] >= 360.0 or row[3] - row[1] >= 360.0:
        return True
    return any(row[1] + 360.0 * k <= asked[3] and row[3] + 360.0 * k >= asked[1] for k in range(-4, 5))


@pytest.mark.django_db
def test_boxes_meet_across_the_date_line_as_a_plain_rule_says(athlete: Athlete) -> None:
    """Random boxes, past ±180 too, against random asked boxes: the reader's SQL agrees with a plain rule
    worked out here, on every one. And a few by hand."""
    rng = random.Random(7)  # noqa: S311 (made-up boxes, not a secret)
    boxes: dict[int, tuple[float, float, float, float]] = {}
    for n in range(80):
        south = rng.uniform(-80.0, 70.0)
        west = rng.choice([rng.uniform(-180.0, 180.0), rng.uniform(170.0, 180.0),
                           rng.uniform(-180.0, -170.0)])
        width = rng.choice([0.0, rng.uniform(0.0, 0.5), rng.uniform(0.0, 20.0), rng.uniform(0.0, 359.0)])
        if n % 9 == 0:
            west -= rng.uniform(0.0, 5.0)  # a line that went west across the date line: west below -180
        box = (south, west, south + rng.uniform(0.0, 10.0), west + width)
        boxes[planted(athlete, T0 + timedelta(hours=n), box).pk] = box
    disagree = 0
    for _ in range(300):
        south = rng.uniform(-90.0, 80.0)
        west = rng.uniform(-400.0, 400.0)
        asked = (south, west, min(90.0, south + rng.uniform(0.0, 40.0)),
                 west + rng.choice([0.0, rng.uniform(0.0, 30.0), rng.uniform(0.0, 400.0)]))
        expected = sorted(pk for pk, box in boxes.items() if meets(box, asked))
        got = sorted(drawn(display_read.heatmap(athlete, asked)))
        disagree += int(got != expected)
    assert disagree == 0
    # By hand: a line past 180 east is met by a box just west of it, and by the same box a turn away.
    over = planted(athlete, T0 - days(1), (10.0, 179.5, 10.5, 180.4))
    under = planted(athlete, T0 - days(2), (20.0, -180.3, 20.5, -179.6))
    for asked, wanted in (((9.0, -179.9, 11.0, -179.0), {over.pk}), ((9.0, 180.1, 11.0, 181.0), {over.pk}),
                          ((9.0, -541.0, 11.0, -540.6), set()), ((19.0, 179.0, 21.0, 180.5), {under.pk}),
                          ((19.0, 178.0, 21.0, 179.0), set()), ((10.5, 180.4, 12.0, 181.0), {over.pk})):
        found = set(drawn(display_read.heatmap(athlete, asked))) & {over.pk, under.pk}
        assert found == wanted


@pytest.mark.django_db
def test_the_heatmap_draws_outdoor_training_lines_only(athlete: Athlete, other_athlete: Athlete) -> None:
    """Through the real path: a run, a run with a car drive (its two training segments only), a workout that
    is a car drive only (not drawn), a virtual ride (indoor: not drawn), an indoor ride without positions."""
    car_only = to_fit(Scenario((Leg(600, 25.0, 100),), "running", start=T0 + days(4)))
    store_and_process(athlete, run(T0), car_run(T0 + days(1)), virtual_ride(T0 + days(2)),
                      trainer_ride(T0 + days(3)), car_only)
    store_and_process(other_athlete, run(T0))  # never on this athlete's map
    plain, car, virtual, trainer, cut_only = sorted(Activity.objects.of(athlete), key=lambda a: a.start_time)
    cut_only_row = ActivityRoute.objects.of(athlete).get(activity=cut_only)
    assert cut_only_row.overview is not None  # guards the test: it has a line, a cut one, and a box
    kinds = {s["kind"] for s in cut_only_row.overview["segments"]}
    assert kinds == {KIND_CUT}

    found = display_read.heatmap(athlete, WORLD)
    assert drawn(found) == [plain.pk, car.pk]
    assert [len(line.segments) for line in found.lines] == [1, 2]  # the car's cut segment is left out
    # The training segments are the stored overview's, point for point.
    car_route = stored_route(athlete, car.pk)
    assert car_route.overview is not None
    training = [s for s in car_route.overview.segments if s.kind == KIND_ROUTE]
    same = [(s.lat, s.lon) for s in found.lines[1].segments] == [(s.lat, s.lon) for s in training]
    assert same
    geojson = found.lines[1].segments[0].coordinates() == training[0].coordinates()
    assert geojson
    assert (found.pending, found.outdated) == (False, False)
    assert found.points == sum(line.points for line in found.lines) > 0
    # The plan's check: the lines drawn are the outdoor workouts with a line (not indoor, not without one).
    outdoor_with_line = ActivityRoute.objects.of(athlete).filter(indoor=False, detail__isnull=False).count()
    assert len(found.lines) == outdoor_with_line - 1  # minus the car-only workout: nothing to draw
    assert trainer.pk not in drawn(found)
    assert virtual.pk not in drawn(found)
    assert display_read.heatmap(athlete, WORLD, sport="ride").lines == ()
    assert drawn(display_read.heatmap(athlete, WORLD, sport="run")) == [plain.pk, car.pk]


@pytest.mark.django_db
def test_the_heatmap_by_sport_by_local_day_and_up_to_date(athlete: Athlete) -> None:
    AthleteProfile.objects.create(athlete=athlete, home_time_zone="America/New_York")
    box = (46.0, 7.0, 46.01, 7.01)
    late = datetime(2026, 3, 1, 23, 30, tzinfo=UTC)
    # 23:30 UTC on 1 March: with the watch's +1:00 it is 2 March; with none, New York's 1 March.
    east = planted(athlete, late, box, offset=60)
    home = planted(athlete, late + timedelta(minutes=10), box)
    ride = planted(athlete, late + days(5), box, family="ride")
    planted(athlete, late + days(6), None)  # no route: never drawn
    assert drawn(display_read.heatmap(athlete, WORLD)) == [east.pk, home.pk, ride.pk]
    assert drawn(display_read.heatmap(athlete, WORLD, sport="ride")) == [ride.pk]
    second = date(2026, 3, 2)
    assert drawn(display_read.heatmap(athlete, WORLD, first=second, last=second)) == [east.pk]
    assert drawn(display_read.heatmap(athlete, WORLD, last=date(2026, 3, 1))) == [home.pk]
    assert drawn(display_read.heatmap(athlete, WORLD, first=date(2026, 3, 2))) == [east.pk, ride.pk]
    assert drawn(display_read.heatmap(athlete, WORLD, first=date(2026, 3, 7), sport="run")) == []
    # The days are the day rule's.
    rule = day_rules.days_of(athlete, [east, home])
    assert (rule[east.pk], rule[home.pk]) == (date(2026, 3, 2), date(2026, 3, 1))
    # Up to date? A workout without a route row: missing, or pending while a recompute of the athlete waits
    # (the workout page's rule, review of 7b M1); a row of other settings: outdated, still drawn.
    found = display_read.heatmap(athlete, WORLD)
    assert (found.pending, found.outdated, found.missing) == (False, False, False)
    ActivityRoute.objects.of(athlete).filter(activity=ride).update(settings_version="0.0.1+0123456789abcdef")
    ActivityRoute.objects.of(athlete).filter(activity=home).delete()
    found = display_read.heatmap(athlete, WORLD)
    shown = (found.pending, found.outdated, found.missing, drawn(found))
    assert shown == (False, True, True, [east.pk, ride.pk])
    jobs.recompute_stale.defer(athlete_id=athlete.pk, everything=False)
    found = display_read.heatmap(athlete, WORLD)
    assert (found.pending, found.outdated, found.missing) == (True, True, False)


@pytest.mark.django_db
def test_the_heatmap_is_up_to_date_or_not_by_the_days_asked(athlete: Athlete) -> None:
    """Review of 7c, S4: ``pending``, ``missing`` and ``outdated`` are of the workouts of the days asked,
    chosen as the lines are (their start with two days to spare, then their local day): a line missing in
    another year marks only that year. Without days: the whole history, as before."""
    box = (46.0, 7.0, 46.01, 7.01)
    old = planted(athlete, datetime(2025, 6, 1, 7, tzinfo=UTC), box)
    planted(athlete, datetime(2026, 6, 1, 7, tzinfo=UTC), box)
    # 23:30 UTC on 31 December 2026, with the watch's +1:00: already 1 January 2027 there.
    east = planted(athlete, datetime(2026, 12, 31, 23, 30, tzinfo=UTC), box, offset=60)

    def flags(year: int | None) -> tuple[bool, bool, bool]:
        days_asked = {} if year is None else {"first": date(year, 1, 1), "last": date(year, 12, 31)}
        found = display_read.heatmap(athlete, WORLD, **days_asked)
        return found.pending, found.outdated, found.missing

    clean = (False, False, False)
    assert (flags(None), flags(2025), flags(2026), flags(2027)) == (clean,) * 4
    ActivityRoute.objects.of(athlete).filter(activity=old).delete()
    assert (flags(2025), flags(2026), flags(2027)) == ((False, False, True), clean, clean)
    assert flags(None) == (False, False, True)
    ActivityRoute.objects.of(athlete).filter(activity=east).update(settings_version="0.0.1+0123456789abcdef")
    assert (flags(2026), flags(2027)) == (clean, (False, True, False))  # its local day's year, not UTC's
    ActivityRoute.objects.of(athlete).filter(activity=east).delete()
    jobs.recompute_stale.defer(athlete_id=athlete.pk, everything=False)
    assert (flags(2025), flags(2026), flags(2027)) == ((True, False, False), clean, (True, False, False))
    assert flags(None) == (True, False, False)
    one_day = display_read.heatmap(athlete, WORLD, first=date(2026, 6, 1), last=date(2026, 6, 1))
    assert (one_day.pending, one_day.missing) == (False, False)


@pytest.mark.django_db
def test_the_heatmap_refuses_what_is_not_a_box_and_names_no_value(athlete: Athlete) -> None:
    for asked in ((1.0, 2.0, 3.0), (11.1122, 22.3344, 1.0, 23.0), (1.0, 2.0, 3.0, float("nan")),
                  (1.0, 2.0, 3.0, float("inf")), (-91.0, 0.0, 0.0, 1.0), (0.0, 0.0, 91.0, 1.0),
                  (0.0, 22.3344, 1.0, 11.1122), (True, 0.0, 1.0, 1.0), "1234", None):
        with pytest.raises(ValueError, match="box") as caught:
            display_read.heatmap(athlete, asked)  # type: ignore[arg-type]
        assert shows_no_place(str(caught.value))
    with pytest.raises(ValueError, match="family"):
        display_read.heatmap(athlete, WORLD, sport="flying")
    with pytest.raises(ValueError, match="after"):
        display_read.heatmap(athlete, WORLD, first=date(2026, 3, 2), last=date(2026, 3, 1))
    with pytest.raises(TypeError):
        display_read.heatmap(athlete, WORLD, first=datetime(2026, 3, 2, tzinfo=UTC))
    for far in (date(1, 1, 1), date(9999, 12, 31)):
        with pytest.raises(ValueError, match="a day is from"):
            display_read.heatmap(athlete, WORLD, first=far)
    assert display_read.heatmap(athlete, WORLD).lines == ()


def _never_reads_detail(sql: list[str]) -> bool:
    table = ActivityRoute._meta.db_table
    return all(f'"{table}"."detail"' not in q and f"{table}.*" not in q and "SELECT *" not in q.upper()
               for q in sql)


@pytest.mark.django_db
def test_the_heatmap_never_loads_a_detail_line_and_makes_two_or_three_queries(athlete: Athlete) -> None:
    store_and_process(athlete, run(T0), car_run(T0 + days(1)))
    count, sql, found = queries(lambda: display_read.heatmap(athlete, WORLD))
    assert count == 2  # the lines, and whether anything is pending or outdated
    assert _never_reads_detail(sql)
    assert isinstance(found, display_read.Heatmap)
    assert len(found.lines) == 2
    count, sql, _ = queries(lambda: display_read.heatmap(athlete, (46.0, 14.0, 47.0, 15.0), sport="run",
                                                         first=date(2026, 3, 1), last=date(2026, 3, 31)))
    assert count == 3  # and the home zone, for the days
    assert _never_reads_detail(sql)
    # The check would see it: the one-workout reader does read the detail.
    first = Activity.objects.of(athlete).order_by("id").first()
    assert first is not None
    _, route_sql, _ = queries(lambda: display_read.route(athlete, first.pk))
    assert not _never_reads_detail(route_sql)


@pytest.mark.django_db
def test_the_heatmap_runs_under_a_role_that_may_not_read_the_detail(athlete: Athlete) -> None:
    """The database itself says so: a role with every column of the table but ``detail``. The reader works
    under it; reading a whole row under it is refused."""
    store_and_process(athlete, run(T0), car_run(T0 + days(1)))
    table = ActivityRoute._meta.db_table
    columns = [f.column for f in ActivityRoute._meta.concrete_fields if f.column != "detail"]
    # The athlete's tables it reads besides, and Procrastinate's jobs (whether a recompute waits, or runs in a
    # worker that is there).
    others = [m._meta.db_table for m in (Activity, Athlete, AthleteProfile)] + [
        "procrastinate_jobs", "procrastinate_workers"]
    with connection.cursor() as cursor:
        cursor.execute("CREATE ROLE trailden_no_detail NOLOGIN")
        cursor.execute(f"GRANT SELECT ({', '.join(columns)}) ON {table} TO trailden_no_detail")
        cursor.execute(f"GRANT SELECT ON {', '.join(others)} TO trailden_no_detail")
        cursor.execute("SET LOCAL ROLE trailden_no_detail")
    try:
        found = display_read.heatmap(athlete, WORLD, first=date(2026, 3, 1))
        refused = False
        try:
            with transaction.atomic():
                list(ActivityRoute.objects.of(athlete))  # every column: ``detail`` too
        except ProgrammingError:
            refused = True
    finally:
        with connection.cursor() as cursor:
            cursor.execute("RESET ROLE")
    assert len(found.lines) == 2
    assert refused  # the role really lacks the column


# ------------------------------------------------------------------ one workout's chart


@pytest.mark.django_db
def test_one_workouts_chart_is_the_engines_on_its_stored_streams(athlete: Athlete, other_athlete: Athlete,
                                                                 data_dir: object) -> None:
    store_and_process(athlete, car_run(T0))
    activity = Activity.objects.of(athlete).get()
    raw = RawFile.objects.of(athlete).get()
    assert raw.stored_path is not None
    read = read_activity(files.absolute(raw.stored_path).read_bytes())

    def fresh(**window: Any) -> dict[str, Any]:
        settings = ChartSettings(max_points=window.pop("max_points", 1000))
        engine = processing.worked_out_as(read, processing.edit_of(activity))
        return chart_of(engine, settings, prepared=prepare_activity(engine), **window).to_dict()

    count, _, found = queries(lambda: display_read.chart(athlete, activity.pk))
    assert count == 1
    assert isinstance(found, display_read.WorkoutChart)
    assert found.problem == ""
    assert found.chart is not None
    same = found.chart.to_dict() == fresh()
    assert same
    zoomed = display_read.chart(athlete, activity.pk, max_points=50, first_s=300, last_s=900)
    assert zoomed is not None
    assert zoomed.chart is not None
    shape = (len(zoomed.chart), zoomed.chart.bucket_s, zoomed.chart.first_s, zoomed.chart.last_s)
    assert shape == (50, 12, 300, 900)
    same = zoomed.chart.to_dict() == fresh(max_points=50, first_s=300, last_s=900)
    assert same
    # A sport override counts, as for every row of the workout.
    processing.save_edit(activity, name="", sport_override="ride", rpe=None)
    overridden = display_read.chart(athlete, activity.pk)
    assert overridden is not None
    assert overridden.chart is not None
    assert overridden.chart.family == "ride"
    same = overridden.chart.to_dict() == fresh()
    assert same
    assert display_read.chart(other_athlete, activity.pk) is None
    assert display_read.chart(athlete, activity.pk + 1) is None
    for bad in ({"max_points": 0}, {"first_s": -1}, {"first_s": 5, "last_s": 4}, {"last_s": 10**9},
                {"first_s": 10**9}, {"max_points": 1.5}):
        with pytest.raises(ValueError, match=r"max_points|window"):
            display_read.chart(athlete, activity.pk, **bad)  # type: ignore[arg-type]
    # A window the workout doesn't have names its bound at fault (the API's 422 says which).
    for window, field in (({"first_s": 5, "last_s": 5}, "last_s"), ({"last_s": 10**9}, "last_s"),
                          ({"first_s": 10**9}, "first_s"),
                          ({"first_s": 10**9, "last_s": 10**9 + 1}, "first_s")):
        with pytest.raises(display_read.WindowRefused) as refused:
            display_read.chart(athlete, activity.pk, **window)
        assert refused.value.field == field
    # The streams file gone (a restore of the database alone): a fixed code, no chart.
    files.absolute(activity.streams_path).unlink()
    gone = display_read.chart(athlete, activity.pk)
    assert gone is not None
    assert (gone.chart, gone.problem) == (None, "streams_missing")



def test_a_failed_assert_on_two_results_prints_counts_only() -> None:
    """The results hold points: an assert that compares two of them prints their counts, never the points
    (their ``==`` is written out, so pytest does not drill into their fields)."""
    one = display_read.HeatmapSegment((PLACE[0], PLACE[0] + 0.001), (PLACE[1], PLACE[1]))
    other = display_read.HeatmapSegment((PLACE[0], PLACE[0] + 0.002), (PLACE[1], PLACE[1]))
    line = display_read.HeatmapLine(1, "run", (one,))
    pairs = [(one, other), (line, display_read.HeatmapLine(1, "run", (other,))),
             (display_read.Heatmap((line,), False, False),
              display_read.Heatmap((display_read.HeatmapLine(1, "run", (other,)),), False, False))]
    for left, right in pairs:
        with pytest.raises(AssertionError) as caught:
            assert left == right
        assert shows_no_place(str(caught.value))
    again = display_read.HeatmapSegment(one.lat, one.lon)
    equal = again == one and line == display_read.HeatmapLine(1, "run", (again,))
    assert equal
    hashable = len({one, display_read.HeatmapSegment(one.lat, one.lon)}) == 1
    assert hashable
