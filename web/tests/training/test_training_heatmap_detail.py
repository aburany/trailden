"""The heatmap's detailed lines (heatmap round 2: ``display_read.heatmap_detail``): the stored 3 m line of
each outdoor workout that passes through a box, clipped to it (``display_read.clipped``), newest first under
two caps; never a cut segment, never an indoor workout; the box filter on the stored box first, so a detail
line is loaded only for a workout whose box meets the one asked.

**No position is ever named inside an assert**, nor a box or a line's values: pytest prints what an assert
names. Each check is a local yes/no or count. Made-up lines at sea.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_training_display_read import PLACE, queries, shows_no_place

from trailden_engine.display import KIND_CUT, KIND_ROUTE, RouteLine, RouteSegment
from trailden_engine.display import ActivityRoute as EngineRoute
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import display_read, routes
from trailden_web.training.models import Activity, ActivityRoute

Point = tuple[float, float]  # latitude, longitude
T0 = datetime(2026, 3, 2, 7, 0, tzinfo=UTC)
BOX = (10.0, -30.0, 10.2, -29.8)  # made-up, at sea


def lined(athlete: Athlete, start: datetime, *parts: Sequence[Point], kinds: Sequence[str] | None = None,
          family: str = "run", indoor: bool = False, offset: int | None = None) -> Activity:
    """A workout whose detail line is ``parts`` (one segment each, of ``kinds``: training ones by default),
    its overview the first and last point of each, its box the points' box. Written directly, as the reader's
    other tests plant theirs."""
    kinds = kinds or [KIND_ROUTE] * len(parts)
    detail = tuple(RouteSegment(kind, tuple(p[0] for p in part), tuple(p[1] for p in part),
                                tuple(range(len(part)))) for kind, part in zip(kinds, parts, strict=True))
    overview = tuple(RouteSegment(kind, (part[0][0], part[-1][0]), (part[0][1], part[-1][1]))
                     for kind, part in zip(kinds, parts, strict=True))
    points = [p for part in parts for p in part]
    box = (min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points),
           max(p[1] for p in points))
    found = EngineRoute(family=family, indoor=indoor, seconds=600, detail=RouteLine(3.0, detail),
                        overview=RouteLine(25.0, overview), bbox=box,
                        settings_version=routes.ROUTE_SETTINGS.version())
    activity = Activity.objects.create(
        athlete=athlete, start_time=start, utc_offset_min=offset, sport="running", family=family,
        indoor=indoor, elapsed_s=600.0, timer_s=600.0, distance_source="gps", has_gps=True, sample_count=600,
        streams_path=f"made-up/{start.timestamp():.0f}.npz", engine_version=ENGINE_VERSION)
    ActivityRoute.objects.create(athlete=athlete, activity=activity, **routes.route_columns(found))
    return activity


def drawn(found: display_read.HeatmapDetail) -> list[int]:
    return [line.activity_id for line in found.lines]


def points_of(found: display_read.HeatmapDetail, activity_id: int) -> list[list[Point]]:
    """The parts of one workout's clipped line, as (latitude, longitude) points."""
    line = next(line for line in found.lines if line.activity_id == activity_id)
    return [list(zip(segment.lat, segment.lon, strict=True)) for segment in line.segments]


def piece_meets(a: Point, b: Point, box: Sequence[float]) -> bool:
    """The reference rule, worked out another way than the reader's: the piece's own box against the asked
    one, its longitudes shifted by whole turns, compared as plain intervals."""
    south, west, north, east = box
    if max(a[0], b[0]) < south or min(a[0], b[0]) > north:
        return False
    low, high = min(a[1], b[1]), max(a[1], b[1])
    return east - west >= 360.0 or any(low + 360.0 * k <= east and high + 360.0 * k >= west
                                       for k in range(-4, 5))


def reference(segment: Sequence[Point], box: Sequence[float]) -> list[list[Point]]:
    """The runs of pieces that meet ``box``, each with both ends of its pieces."""
    parts: list[list[Point]] = []
    open_run = False
    for a, b in pairwise(segment):
        if piece_meets(a, b, box):
            if open_run:
                parts[-1].append(b)
            else:
                parts.append([a, b])
            open_run = True
        else:
            open_run = False
    return parts


@pytest.mark.django_db
def test_a_line_is_clipped_to_the_box_in_parts_of_stored_points(athlete: Athlete) -> None:
    """In from the west, inside, out to the east, back in, out again: two parts. Every point sent is a stored
    one; a piece that crosses the box with both ends outside is kept; a segment that never comes near is left
    out."""
    there_and_back = [(10.1, -30.5), (10.1, -29.95), (10.12, -29.9), (10.1, -29.5), (10.1, -29.4),
                      (10.15, -29.85), (10.15, -29.0)]
    across = [(10.1, -30.4), (10.1, -29.4)]  # both ends outside, the piece through the box
    away = [(12.0, -30.4), (12.0, -29.4)]
    one = lined(athlete, T0, there_and_back, across, away)
    found = display_read.heatmap_detail(athlete, BOX)
    assert drawn(found) == [one.pk]
    parts = points_of(found, one.pk)
    assert [len(part) for part in parts] == [4, 3, 2]  # in to out; back in and out; the crossing piece
    stored = set(there_and_back + across)
    assert all(point in stored for part in parts for point in part)
    same = parts == reference(there_and_back, BOX) + reference(across, BOX)
    assert same
    assert found.points == 9
    assert not found.capped
    assert shows_no_place(repr(found))


@pytest.mark.django_db
def test_the_clip_is_a_plain_rule_on_random_lines_across_the_date_line(athlete: Athlete) -> None:
    """Random wandering lines, past 180 too (longitudes continuous along a workout), against random boxes a
    turn away or not: the reader's parts are the reference rule's, on every one. Yes or no only."""
    rng = random.Random(11)  # noqa: S311 (made-up lines, not a secret)
    lines: dict[int, list[Point]] = {}
    for n in range(40):
        lat = rng.uniform(-60.0, 60.0)
        lon = rng.choice([rng.uniform(-180.0, 180.0), rng.uniform(179.0, 180.0)])
        line = [(lat, lon)]
        for _ in range(rng.randint(2, 60)):
            lat = min(89.0, max(-89.0, lat + rng.uniform(-0.05, 0.05)))
            lon += rng.uniform(-0.05, 0.08)  # drifts east: some cross 180 and run past it
            line.append((lat, lon))
        lines[lined(athlete, T0 + timedelta(hours=n), line).pk] = line
    disagree = 0
    for _ in range(150):
        pk = rng.choice(list(lines))
        lat, lon = rng.choice(lines[pk])
        south = lat - rng.uniform(0.0, 0.3)
        west = lon - rng.uniform(0.0, 0.3) + 360.0 * rng.choice([-1, 0, 0, 1])
        box = (south, west, min(90.0, south + rng.uniform(0.0, 0.3)), west + rng.uniform(0.0, 0.3))
        found = display_read.heatmap_detail(athlete, box)
        for activity_id, line in lines.items():
            expected = reference(line, box)
            got = points_of(found, activity_id) if activity_id in drawn(found) else []
            disagree += int(got != expected)
    assert disagree == 0


@pytest.mark.django_db
def test_only_outdoor_training_lines_of_the_sport_and_the_days_asked(athlete: Athlete,
                                                                    other_athlete: Athlete) -> None:
    through = [(10.1, -30.5), (10.1, -29.5)]
    run = lined(athlete, T0, through)
    lined(athlete, T0 + timedelta(days=1), through, indoor=True, family="ride")  # a virtual ride: never
    # A car drive through the box, its training segments elsewhere: nothing of it here.
    lined(athlete, T0 + timedelta(days=2), [(12.0, -30.4), (12.0, -29.4)], through,
          [(13.0, -30.4), (13.0, -29.4)], kinds=[KIND_ROUTE, KIND_CUT, KIND_ROUTE])
    ride = lined(athlete, T0 + timedelta(days=3), through, family="ride")
    # New Year's Eve in New York, already New Year's Day in UTC: 2025's by its local day.
    eve = lined(athlete, datetime(2026, 1, 1, 0, 30, tzinfo=UTC), through, offset=-300)
    theirs = lined(other_athlete, T0, through)  # never on this athlete's map
    assert drawn(display_read.heatmap_detail(athlete, BOX)) == [eve.pk, run.pk, ride.pk]
    assert drawn(display_read.heatmap_detail(other_athlete, BOX)) == [theirs.pk]
    assert drawn(display_read.heatmap_detail(athlete, BOX, sport="ride")) == [ride.pk]
    year_2026 = {"first": date(2026, 1, 1), "last": date(2026, 12, 31)}
    assert drawn(display_read.heatmap_detail(athlete, BOX, **year_2026)) == [run.pk, ride.pk]
    year_2025 = {"first": date(2025, 1, 1), "last": date(2025, 12, 31)}
    assert drawn(display_read.heatmap_detail(athlete, BOX, **year_2025)) == [eve.pk]


@pytest.mark.django_db
def test_newest_first_under_both_caps(athlete: Athlete) -> None:
    """At most ``max_lines`` lines read and ``max_points`` points kept, the newest first; the answer is oldest
    first and says ``capped`` when a line was left out."""
    through = [(10.1, -30.5), (10.1, -29.9), (10.12, -29.85), (10.1, -29.5)]  # 4 points kept each
    made = [lined(athlete, T0 + timedelta(days=n), through).pk for n in range(4)]
    every = display_read.heatmap_detail(athlete, BOX)
    assert (drawn(every), every.points, every.capped) == (made, 16, False)
    two = display_read.heatmap_detail(athlete, BOX, max_lines=2)
    assert (drawn(two), two.capped) == (made[2:], True)
    assert display_read.heatmap_detail(athlete, BOX, max_lines=4).capped is False
    points = display_read.heatmap_detail(athlete, BOX, max_points=9)
    assert (drawn(points), points.points, points.capped) == (made[2:], 8, True)
    assert display_read.heatmap_detail(athlete, BOX, max_points=16).capped is False


def _detail_queries(sql: list[str]) -> list[str]:
    table = ActivityRoute._meta.db_table
    return [q for q in sql if f'"{table}"."detail"' in q]


@pytest.mark.django_db
def test_detail_is_loaded_only_for_workouts_whose_box_meets_and_the_queries_are_counted(
        athlete: Athlete) -> None:
    """The stored box filters first, in SQL: the one query that names ``detail`` returns rows of workouts
    whose box meets the box asked, and no other (run again here, its rows counted). One query; two with days
    (the home zone)."""
    inside = [lined(athlete, T0 + timedelta(days=n), [(10.1, -30.5), (10.1, -29.5)]).pk for n in range(3)]
    far = [lined(athlete, T0 + timedelta(days=5 + n), [(40.0 + n, 50.0), (40.1 + n, 50.1)]).pk
           for n in range(3)]
    count, sql, found = queries(lambda: display_read.heatmap_detail(athlete, BOX))
    assert count == 1
    assert isinstance(found, display_read.HeatmapDetail)
    assert drawn(found) == inside
    loading = _detail_queries(sql)
    assert len(loading) == 1
    with connection.cursor() as cursor:
        cursor.execute(loading[0])
        loaded = sorted(row[0] for row in cursor.fetchall())
    assert loaded == sorted(inside)
    assert not set(loaded) & set(far)
    count, sql, _ = queries(lambda: display_read.heatmap_detail(athlete, BOX, first=date(2026, 1, 1),
                                                                 last=date(2026, 12, 31)))
    assert count == 2
    assert len(_detail_queries(sql)) == 1


@pytest.mark.django_db
def test_the_overview_reader_still_never_names_the_detail(athlete: Athlete) -> None:
    lined(athlete, T0, [(10.1, -30.5), (10.1, -29.5)])
    with CaptureQueriesContext(connection) as context:
        display_read.heatmap(athlete, BOX)
    assert _detail_queries([q["sql"] for q in context.captured_queries]) == []


@pytest.mark.django_db
def test_refuses_what_is_not_a_box_and_names_no_value(athlete: Athlete) -> None:
    for asked in ((1.0, 2.0, 3.0), (11.1122, 22.3344, 1.0, 23.0), (1.0, 2.0, 3.0, float("nan")),
                  (0.0, 22.3344, 1.0, 11.1122), (True, 0.0, 1.0, 1.0), None):
        with pytest.raises(ValueError, match="box") as caught:
            display_read.heatmap_detail(athlete, asked)  # type: ignore[arg-type]
        assert shows_no_place(str(caught.value))
    with pytest.raises(ValueError, match="family"):
        display_read.heatmap_detail(athlete, BOX, sport="flying")
    with pytest.raises(ValueError, match="after"):
        display_read.heatmap_detail(athlete, BOX, first=date(2026, 3, 2), last=date(2026, 3, 1))
    for bad in ({"max_lines": 0}, {"max_points": 0}, {"max_lines": True}):
        with pytest.raises(ValueError, match="cap"):
            display_read.heatmap_detail(athlete, BOX, **bad)  # type: ignore[arg-type]
    assert display_read.heatmap_detail(athlete, BOX).lines == ()


def test_the_results_print_as_counts() -> None:
    segment = display_read.HeatmapSegment((PLACE[0], PLACE[0]), (PLACE[1], PLACE[1]))
    found = display_read.HeatmapDetail((display_read.HeatmapLine(7, "run", (segment,)),), capped=True)
    assert shows_no_place(f"{found!r} {found} {found.lines}")
    assert repr(found) == "HeatmapDetail(lines=1, points=2, capped=True)"
