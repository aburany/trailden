"""The explored areas (``training.explored``, ``explored_read``, ``GET explored``): the squares stored beside
each line, the job that fills them for the workouts from before, and what the pages read of them.

Every workout is made up. Planted ones are given as squares from a made-up corner (``CORNER``), and checked
against a plain count worked out here (``by_hand``). **No position is ever named inside an assert** (pytest
prints what it names): a square is one only as its distance from that corner, and every other check is a local
yes or no.
"""

from __future__ import annotations

import logging
import math
import random
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pytest
from api_helpers import ApiClient
from django.db import ProgrammingError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from test_training_display_read import queries
from training_helpers import (
    T0,
    car_run,
    days,
    queued,
    run,
    run_jobs,
    store_and_process,
    stored_route,
    strength,
    trainer_ride,
    virtual_ride,
)

from trailden_engine.display import (
    GRID_SIDE,
    KIND_ROUTE,
    RouteLine,
    RouteSegment,
    columns_and_rows,
    packed,
    squares_of,
    unpacked,
)
from trailden_engine.display import ActivityRoute as EngineRoute
from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import (
    explored,
    explored_read,
    files,
    freshness_read,
    jobs,
    recompute,
    records_read,
    routes,
)
from trailden_web.training.days import set_home_zone
from trailden_web.training.models import Activity, ActivityEdit, ActivityRoute, AthleteProfile

CORNER = (8500, 5800)  # a column and a row (made up)
Square = tuple[int, int]
FILL = jobs.FILL_TASK


def at(square: Square, x: float, y: float) -> tuple[float, float]:
    """A spot in a square: the web map's formula backwards."""
    column, row = CORNER[0] + square[0] + x, CORNER[1] + square[1] + y
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / GRID_SIDE))))
    return round(lat, 6), round(column / GRID_SIDE * 360 - 180, 6)


def line_in(squares: Iterable[Square]) -> RouteLine:
    """A line with a short piece in each square."""
    parts = []
    for n, square in enumerate(sorted(squares)):
        one, two = at(square, 0.4, 0.4), at(square, 0.6, 0.6)
        parts.append(RouteSegment(KIND_ROUTE, (one[0], two[0]), (one[1], two[1]), (2 * n, 2 * n + 1)))
    return RouteLine(3.0, tuple(parts))


def workout(athlete: Athlete, start: datetime, squares: Iterable[Square], *, family: str = "run",
            offset: int | None = None, indoor: bool = False, filled: bool = True,
            overview: Iterable[Square] | None = None) -> Activity:
    """A workout that was in just these squares, its rows written directly. ``filled`` False: as a release
    before this one left it. ``overview``: the squares of its light line, when they are others."""
    line = line_in(squares)
    lats = [v for s in line.segments for v in s.lat]
    lons = [v for s in line.segments for v in s.lon]
    activity = Activity.objects.create(
        athlete=athlete, start_time=start, utc_offset_min=offset, sport=family, family=family, indoor=indoor,
        elapsed_s=600.0, timer_s=600.0, distance_source="gps", has_gps=True, sample_count=600,
        streams_path=f"made-up/{start.timestamp():.0f}.npz", engine_version=ENGINE_VERSION)
    light = line if overview is None else line_in(overview)
    route = EngineRoute(family=family, indoor=indoor, seconds=600, detail=line, overview=light,
                        bbox=(min(lats), min(lons), max(lats), max(lons)),
                        settings_version=routes.ROUTE_SETTINGS.version())
    row = ActivityRoute.objects.create(athlete=athlete, activity=activity, **routes.route_columns(route))
    if filled:
        ActivityRoute.objects.filter(pk=row.pk).update(**explored.columns(line, row.computed_at))
    return activity


def from_corner(stored: bytes | memoryview | None) -> set[Square]:
    columns, rows = columns_and_rows(unpacked(bytes(stored or b"")))
    return {(c - CORNER[0], r - CORNER[1]) for c, r in zip(columns.tolist(), rows.tolist(), strict=True)}


def unfill(athlete: Athlete) -> None:
    """Every row as the release before this one left it."""
    ActivityRoute.objects.of(athlete).update(squares=None, squares_grid="", squares_line=None)



def rows_of(found: explored_read.Explored) -> dict[Square, tuple[int, int, date, int, date, int]]:
    """An answer as ``by_hand`` gives it: a square's workouts, those of the year, the first and the newest."""
    s, out = found.squares, {}
    for column, row, workouts, in_year, first, newest in zip(
            s.column, s.row, s.workouts, s.in_year, s.first, s.newest, strict=True):
        one, two = found.visits[first], found.visits[newest]
        out[column - CORNER[0], row - CORNER[1]] = (workouts, in_year, one.day, one.activity_id, two.day,
                                                    two.activity_id)
    return out


# ------------------------------------------------------------------ stored with the line


@pytest.mark.django_db
def test_a_workouts_squares_are_stored_with_its_line(athlete: Athlete) -> None:
    store_and_process(athlete, run(T0), car_run(T0 + days(1)), virtual_ride(T0 + days(2)),
                      trainer_ride(T0 + days(3)), strength(T0 + days(4)))
    rows = list(ActivityRoute.objects.of(athlete).order_by("activity__start_time"))
    assert len(rows) == 5
    counts = [len(bytes(row.squares)) // 4 for row in rows]  # type: ignore[arg-type]
    assert counts[0] > 0
    assert counts[3:] == [0, 0]  # no positions: none, and that is known
    for row in rows:
        detail = stored_route(athlete, row.activity_id).detail
        right = bytes(row.squares) == packed(squares_of(detail))  # type: ignore[arg-type]
        assert right
        assert row.squares_line == row.computed_at
    assert explored.unfilled(athlete.pk).count() == 0
    # Written again with the line: a correct row stays correct.
    recompute.recompute_stale(athlete.pk, everything=True)
    assert explored.unfilled(athlete.pk).count() == 0


@pytest.mark.django_db
def test_the_squares_are_the_detailed_lines(athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """The light line cuts corners: a square it misses still counts. Both when a line is stored and when an
    old one is filled."""
    old = workout(athlete, T0, {(0, 0), (1, 0), (2, 0)}, filled=False, overview={(0, 0), (7, 7)})
    explored.fill(athlete.pk)
    filled = ActivityRoute.objects.of(athlete).get(activity=old).squares
    assert from_corner(filled) == {(0, 0), (1, 0), (2, 0)}
    real = routes.route_of

    def other_light_line(*args: Any, **kwargs: Any) -> EngineRoute:
        return replace(real(*args, **kwargs), detail=line_in({(3, 3), (4, 4)}), overview=line_in({(3, 3)}))

    monkeypatch.setattr(routes, "route_of", other_light_line)
    store_and_process(athlete, run(T0 + days(1)))
    newest = ActivityRoute.objects.of(athlete).order_by("-activity__start_time")[0]
    assert from_corner(newest.squares) == {(3, 3), (4, 4)}


@pytest.mark.django_db
def test_squares_that_fail_dont_cost_the_line(athlete: Athlete, caplog: pytest.LogCaptureFixture,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(line: object) -> None:
        raise EngineError(ErrorCode.INTERNAL, Stage.ROUTE)

    monkeypatch.setattr(explored, "squares_of", fails)
    store_and_process(athlete, run(T0))
    row = ActivityRoute.objects.of(athlete).get()
    assert row.detail is not None
    assert row.squares is None
    assert explored.unfilled(athlete.pk).count() == 0  # not tried for ever
    assert "could not be worked out: internal_error" in caplog.text


# ------------------------------------------------------------------ the workouts from before


@pytest.mark.django_db
def test_the_old_lines_get_their_squares_without_a_file(athlete: Athlete, other_athlete: Athlete,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    store_and_process(athlete, run(T0), car_run(T0 + days(1)), trainer_ride(T0 + days(2)))
    store_and_process(other_athlete, run(T0))
    before = [bytes(s) for s in ActivityRoute.objects.of(athlete).order_by("pk")
              .values_list("squares", flat=True) if s is not None]
    made = ActivityRoute.objects.of(athlete).order_by("pk").values_list("computed_at", flat=True)
    computed = list(made.all())
    unfill(athlete)
    unfill(other_athlete)
    monkeypatch.setattr(files, "read_bytes", None)  # no file is asked for
    assert explored.fill(athlete.pk) == 3
    after = [bytes(s) for s in ActivityRoute.objects.of(athlete).order_by("pk")
             .values_list("squares", flat=True) if s is not None]
    same = after == before
    assert same
    assert list(made.all()) == computed
    assert explored.fill(athlete.pk) == 0
    assert explored.unfilled(other_athlete.pk).count() == 1  # his own only


@pytest.mark.django_db
def test_squares_of_another_line_or_grid_are_made_again(athlete: Athlete) -> None:
    """A rollback: v0.11.0 writes a line again and knows nothing of the squares beside it."""
    old = workout(athlete, T0, {(0, 0), (1, 0)})
    row = ActivityRoute.objects.of(athlete).filter(activity=old)
    row.update(detail=line_in({(5, 5)}).to_dict(), computed_at=T0 + days(9))
    assert explored.unfilled(athlete.pk).count() == 1
    assert explored_read.explored(athlete).total == 0  # never the squares of a line that is gone
    assert explored.fill(athlete.pk) == 1
    assert from_corner(row.get().squares) == {(5, 5)}
    row.update(squares_grid="z13-1")
    assert explored.unfilled(athlete.pk).count() == 1


@pytest.mark.django_db
def test_a_broken_line_is_taken_up_once(athlete: Athlete, caplog: pytest.LogCaptureFixture) -> None:
    """It is said to be missing: the workout after it may not have been the first there. It may stay so for
    good, so it holds up nothing."""
    broken = workout(athlete, T0, {(0, 0)}, filled=False)
    after = workout(athlete, T0 + days(1), {(c, 0) for c in range(120)}, filled=False)
    ActivityRoute.objects.of(athlete).filter(activity=broken).update(detail={"segments": "47.123456"})
    assert explored.fill(athlete.pk) == 2
    assert explored.fill(athlete.pk) == 0
    assert explored.unfilled(athlete.pk).count() == 0
    found = explored_read.explored(athlete)
    assert (found.total, found.pending, found.missing) == (120, False, True)
    assert explored_read.new_squares(athlete, after.pk) == 120
    assert explored_read.new_squares(athlete, broken.pk) is None  # nobody knows
    reached = explored_read.ladder(athlete)
    assert reached is not None
    assert [step.ref for step in reached.steps] == [after.pk]
    # An indoor one's doesn't matter, whatever it is.
    ActivityRoute.objects.of(athlete).filter(activity=broken).update(indoor=True)
    assert explored_read.explored(athlete).missing is False
    assert "47.123456" not in caplog.text
    assert "a stored line could not be read" in caplog.text


DAMAGED = (b"abc", b"\xff" * 4, b"\xff" * 7, b"\x00\x00\x00\x10")


@pytest.mark.django_db
@pytest.mark.parametrize("damaged", DAMAGED)
def test_damaged_squares_are_made_again(athlete: Athlete, damaged: bytes) -> None:
    """A stored value that can't be squares counts as one still to come: the readers go on without it and the
    job makes it again."""
    one = workout(athlete, T0, {(0, 0), (1, 0)})
    two = workout(athlete, T0 + days(1), {(c, 0) for c in range(120)})
    row = ActivityRoute.objects.of(athlete).filter(activity=one)
    good = bytes(row.get().squares or b"")
    for value in (damaged, good + damaged, damaged + good):
        row.update(squares=value)
        found = explored_read.explored(athlete)
        assert (found.total, found.pending, found.missing) == (120, True, False)
        assert [explored_read.new_squares(athlete, a.pk) for a in (one, two)] == [None, None]
        assert explored_read.ladder(athlete) is None
        assert records_read.milestones_since(athlete, T0.date()) == ()
        jobs.progress_look(0)
        assert [name for name, _ in queued()].count(FILL) == 1
        run_jobs()
        assert [name for name, _ in queued()].count(FILL) == 0
        same = bytes(row.get().squares or b"") == good
        assert same
        assert [explored_read.new_squares(athlete, a.pk) for a in (one, two)] == [2, 118]


@pytest.mark.django_db
def test_the_database_and_the_engine_agree_on_what_is_damaged(athlete: Athlete) -> None:
    rng = random.Random(7)  # noqa: S311 (made-up bytes)
    one = workout(athlete, T0, {(0, 0)})
    row = ActivityRoute.objects.of(athlete).filter(activity=one)
    values = [b"", *DAMAGED, packed(np.array([0, GRID_SIDE ** 2 - 1]))]
    for _ in range(300):
        size = rng.choice([4, 8, 8, 40, rng.randrange(12)])
        any_byte = [rng.randrange(256) for _ in range(size)]
        any_byte[3::4] = [rng.choice([0, 9, 15, 15, b]) for b in any_byte[3::4]]
        values.append(bytes(any_byte))
    refused = 0
    for value in values:
        row.update(squares=value)
        try:
            unpacked(value)
            good = True
        except EngineError:
            good = False
        refused += not good
        said = (row.filter(explored.fresh()).exists(), explored.unfilled(athlete.pk).exists())
        assert said == (good, not good), len(value)
    assert 50 < refused < 250


@pytest.mark.django_db
def test_the_job_ends_when_what_it_writes_doesnt_count(athlete: Athlete,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """It never should be so; if it is, the job ends and does not come back at once."""
    workout(athlete, T0, {(0, 0)}, filled=False)
    workout(athlete, T0 + days(1), {(1, 0)}, filled=False)
    monkeypatch.setattr(explored, "packed", lambda squares: b"abc")
    jobs.fill_squares(athlete.pk)
    assert queued() == []
    assert explored.unfilled(athlete.pk).count() == 2


@pytest.mark.django_db
def test_a_line_written_meanwhile_keeps_its_own(athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    one = workout(athlete, T0, {(0, 0)}, filled=False)
    row = ActivityRoute.objects.of(athlete).filter(activity=one)
    real = explored.locks.lock_athlete

    def rewritten_first(athlete_id: int) -> None:  # a job that came in between the reading and the writing
        now = T0 + days(9)
        row.update(detail=line_in({(7, 7)}).to_dict(), computed_at=now,
                   **explored.columns(line_in({(7, 7)}), now))
        real(athlete_id)

    monkeypatch.setattr(explored.locks, "lock_athlete", rewritten_first)
    assert explored.fill(athlete.pk) == 0
    assert from_corner(row.get().squares) == {(7, 7)}


@pytest.mark.django_db
def test_the_job_goes_in_steps_and_comes_back_until_all_is_there(athlete: Athlete,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(explored, "STEP", 2)
    monkeypatch.setattr(jobs.old_files, "GO_S", 0.0)  # one step a job
    for n in range(5):
        workout(athlete, T0 + days(n), {(n, 0)}, filled=False)
    jobs.fill_squares(athlete.pk)
    newest_first = list(ActivityRoute.objects.of(athlete).filter(explored.fresh())
                        .order_by("activity__start_time").values_list("activity__start_time", flat=True))
    assert newest_first == [T0 + days(3), T0 + days(4)]
    assert queued() == [(FILL, {"athlete_id": athlete.pk})]  # an id and nothing else, one at a time
    jobs.fill_squares(athlete.pk)
    assert len(queued()) == 1
    run_jobs()
    assert explored.unfilled(athlete.pk).count() == 0
    assert queued() == []


@pytest.mark.django_db
def test_an_update_and_the_look_of_every_hour_save_the_job(athlete: Athlete) -> None:
    store_and_process(athlete, run(T0))
    run_jobs()
    jobs.recompute_stale(athlete.pk, everything=False)
    assert FILL not in [name for name, _ in queued()]  # nothing to fill: no job
    unfill(athlete)
    jobs.recompute_stale(athlete.pk, everything=False)
    jobs.progress_look(0)
    assert [name for name, _ in queued()].count(FILL) == 1
    run_jobs()
    assert explored.unfilled(athlete.pk).count() == 0
    unfill(athlete)
    jobs.progress_look(0)
    assert [name for name, _ in queued()].count(FILL) == 1


@pytest.mark.django_db
def test_old_lines_without_squares_make_no_other_page_old(athlete: Athlete) -> None:
    """Nothing is read again and nothing said to be outdated; while a job is on its way, the pages are told to
    ask again."""
    store_and_process(athlete, run(T0))
    run_jobs()
    unfill(athlete)
    assert list(recompute.stale_raw_files(athlete.pk, everything=False)) == []

    def now() -> tuple[bool, bool]:
        found = freshness_read.freshness(athlete, now=T0 + days(1))
        return found.pending, found.outdated

    assert now() == (False, False)
    jobs.fill_squares.defer(athlete_id=athlete.pk)
    assert now() == (True, False)
    run_jobs()
    assert now() == (False, False)
    counts = recompute.recompute_stale(athlete.pk)
    assert (counts.squares, "squares" in counts.line()) == (0, False)
    unfill(athlete)
    assert recompute.recompute_stale(athlete.pk).squares == 1  # the command does it in one piece


# ------------------------------------------------------------------ what the pages read


def by_hand(workouts: list[tuple[int, date, str, set[Square]]], year: int | None, sport: str | None,
            ) -> tuple[dict[Square, tuple[int, int, date, int, date, int]], int | None]:
    """The plain count: every square, one after the other, over the workouts in the order of time."""
    own = [w for w in workouts if sport is None or w[2] == sport]
    out, new = {}, 0
    for square in {s for _, day, _, squares in own if year is None or day.year == year for s in squares}:
        there = [(pk, day) for pk, day, _, squares in own if square in squares]
        in_year = [day for _, day in there if year is None or day.year == year]
        new += year is not None and there[0][1].year == year
        out[square] = (len(there), len(in_year), there[0][1], there[0][0], there[-1][1], there[-1][0])
    return out, None if year is None else new


@pytest.mark.django_db
def test_the_squares_of_a_random_history(athlete: Athlete, other_athlete: Athlete) -> None:
    rng = random.Random(3)  # noqa: S311 (a made-up history)
    plan: list[tuple[int, date, str, set[Square]]] = []
    for _ in range(60):
        start = datetime(2024, 1, 1, 12, tzinfo=UTC) + timedelta(days=rng.randrange(1000))
        family = rng.choice(["run", "ride", "other"])
        low = (rng.randrange(8), rng.randrange(8))
        squares = {(low[0] + rng.randrange(4), low[1] + rng.randrange(4)) for _ in range(rng.randrange(9))}
        if not squares:
            continue
        made = workout(athlete, start, squares, family=family, offset=60)
        plan.append((made.pk, start.date(), family, squares))
    plan.sort(key=lambda w: (w[1], w[0]))
    workout(other_athlete, T0, {(50, 50)})
    for year in (None, 2023, 2024, 2025, 2026):
        for sport in (None, "run", "ride", "other", "swim"):
            found = explored_read.explored(athlete, year=year, sport=sport)
            rows, new = by_hand(plan, year, sport)
            right = rows_of(found) == rows
            assert right, (year, sport)
            assert (found.total, found.new) == (len(rows), new)
            assert found.block == max((n for n in range(1, 12) for c, r in rows if all(
                (c + i, r + j) in rows for i in range(n) for j in range(n))), default=0)
            assert set(found.sports) == {w[2] for w in plan if year is None or w[1].year == year}
            assert (found.pending, found.missing) == (False, False)
    # In how many squares each was the first, counted one after the other.
    seen: set[Square] = set()
    for pk, _, _, squares in plan:
        assert explored_read.new_squares(athlete, pk) == len(squares - seen)
        seen |= squares


@pytest.mark.django_db
def test_what_counts(athlete: Athlete, other_athlete: Athlete) -> None:
    """Not an indoor one (a virtual ride has positions), not one marked "Not training"; "Other" does. A year
    is the local day's."""
    AthleteProfile.objects.create(athlete=athlete, home_time_zone="America/New_York")
    indoor = workout(athlete, T0, {(0, 0)}, family="ride", indoor=True)
    boat = workout(athlete, T0 + days(1), {(1, 0), (9, 9)})
    walk = workout(athlete, T0 + days(2), {(1, 0), (2, 0)}, family="other")
    ActivityEdit.objects.create(athlete=athlete, activity=boat, not_training=True)
    assert set(rows_of(explored_read.explored(athlete))) == {(1, 0), (2, 0)}
    assert [explored_read.new_squares(athlete, one.pk) for one in (indoor, boat, walk)] == [None, None, 2]
    ActivityEdit.objects.of(athlete).update(not_training=False)  # he takes his word back
    assert [explored_read.new_squares(athlete, one.pk) for one in (indoor, boat, walk)] == [None, 2, 1]
    # 02:00 UTC on 1 January: still 2026 at home in New York, already 2027 for a watch in Budapest.
    new_year = datetime(2027, 1, 1, 2, tzinfo=UTC)
    workout(athlete, new_year, {(20, 0)})
    workout(athlete, new_year, {(21, 0)}, offset=60)
    assert set(rows_of(explored_read.explored(athlete, year=2027))) == {(21, 0)}
    assert (20, 0) in rows_of(explored_read.explored(athlete, year=2026))
    assert explored_read.explored(other_athlete).total == 0
    assert explored_read.new_squares(other_athlete, walk.pk) is None


@pytest.mark.django_db
def test_two_that_start_together_go_by_their_id_and_history_moves(athlete: Athlete) -> None:
    one, two = workout(athlete, T0, {(0, 0), (1, 0)}), workout(athlete, T0, {(1, 0), (2, 0)})
    late = workout(athlete, T0 + days(3), {(2, 0), (3, 0)})
    assert [explored_read.new_squares(athlete, a.pk) for a in (one, two, late)] == [2, 1, 1]
    workout(athlete, T0 - days(3), {(0, 0), (3, 0)})  # an older one comes in later
    assert [explored_read.new_squares(athlete, a.pk) for a in (one, two, late)] == [1, 1, 0]
    one.delete()
    assert [explored_read.new_squares(athlete, a.pk) for a in (two, late)] == [2, 0]


@pytest.mark.django_db
def test_every_reader_has_two_that_start_together_in_the_same_order(athlete: Athlete) -> None:
    """By their id, also when the database has the first of them stored last."""
    one = workout(athlete, T0, {(c, 0) for c in range(60)})
    two = workout(athlete, T0, {(c, 0) for c in range(50, 120)})
    Activity.objects.of(athlete).filter(pk=one.pk).update(elapsed_s=601.0)  # written again: last in its table
    ActivityRoute.objects.of(athlete).filter(activity=one).update(seconds=601)
    shared = rows_of(explored_read.explored(athlete))[55, 0]
    assert (shared[3], shared[5]) == (one.pk, two.pk)  # the first visit, and the newest
    reached = explored_read.ladder(athlete)
    assert reached is not None
    assert [step.ref for step in reached.steps] == [two.pk]
    assert [explored_read.new_squares(athlete, a.pk) for a in (one, two)] == [60, 60]


@pytest.mark.django_db
def test_nothing_is_said_to_be_new_while_older_workouts_are_missing(athlete: Athlete) -> None:
    """A half filled history would call everything new. The map shows what there is and says so."""
    workout(athlete, T0, {(c, 0) for c in range(60)}, filled=False)
    mine = workout(athlete, T0 + days(1), {(c, 0) for c in range(120)})
    found = explored_read.explored(athlete)
    assert (found.total, found.pending, found.missing) == (120, True, False)
    assert explored_read.new_squares(athlete, mine.pk) is None
    assert explored_read.ladder(athlete) is None
    explored.fill(athlete.pk)
    assert explored_read.new_squares(athlete, mine.pk) == 60
    reached = explored_read.ladder(athlete)
    assert reached is not None
    assert [(s.goal, s.ref) for s in reached.steps] == [(100, mine.pk)]
    # A later one that is still to be filled changes nothing of an earlier one's.
    workout(athlete, T0 + days(2), {(500, 0)}, filled=False)
    assert explored_read.new_squares(athlete, mine.pk) == 60
    explored.fill(athlete.pk)
    # A workout without a line: nothing makes it now (it may stay so): said, and it holds nothing up. With a
    # recompute on its way: wait for it.
    gone = workout(athlete, T0 - days(5), {(0, 0)})
    ActivityRoute.objects.of(athlete).filter(activity=gone).delete()
    found = explored_read.explored(athlete)
    assert (found.pending, found.missing) == (False, True)
    assert explored_read.new_squares(athlete, mine.pk) == 60
    jobs.recompute_stale.defer(athlete_id=athlete.pk, everything=False)
    found = explored_read.explored(athlete)
    assert (found.pending, found.missing) == (True, False)
    assert explored_read.new_squares(athlete, mine.pk) is None
    assert explored_read.ladder(athlete) is None


@pytest.mark.django_db
def test_the_squares_of_all_sports_are_a_milestone(athlete: Athlete) -> None:
    set_home_zone(athlete, "America/New_York")
    first = workout(athlete, T0, {(c, 0) for c in range(99)}, family="ride")

    def told() -> list[tuple[str, int, int]]:
        found = records_read.milestones(athlete, now=T0 + days(9)).milestones
        return [(one.scope, step.goal, step.ref) for one in found.sports for ladder in one.ladders
                if ladder.measure == "squares" for step in ladder.steps]

    def since(day: date) -> list[tuple[str, int, date, int]]:
        return [(one.scope, one.step.goal, one.step.day, one.activity_id)
                for one in records_read.milestones_since(athlete, day) if one.measure == "squares"]

    store_and_process(athlete, strength(T0 - days(1)))  # a real one: without any, no sport is listed
    assert told() == []  # 99: nothing said, no "1 to go"
    late = T0.replace(hour=2) + days(3)  # the evening before, at home
    walk = workout(athlete, late, {(98, 0), (200, 0)}, family="walk_hike")
    assert told() == [("all", 100, walk.pk)]
    assert since(T0.date() + days(2)) == [("all", 100, T0.date() + days(2), walk.pk)]
    assert since(T0.date() + days(3)) == []
    workout(athlete, T0 + days(5), {(c, 5) for c in range(400)})
    assert [goal for _, goal, _ in told()] == [100, 250, 500]
    first.delete()  # the history changed: so do the days
    assert walk.pk not in [ref for _, _, ref in told()]


@pytest.mark.django_db
def test_more_squares_than_one_answer_holds(athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(explored_read, "SQUARES_MAX", 5)
    workout(athlete, T0, {(c, 0) for c in range(4)} | {(c, 1) for c in range(4)})
    workout(athlete, T0 + days(1), {(0, 0), (30, 0), (31, 0)})
    found = explored_read.explored(athlete)
    assert len(found.squares) == 5
    assert {(0, 0), (30, 0), (31, 0)} <= set(rows_of(found))  # the ones visited last
    assert (found.total, found.block) == (10, 2)  # the numbers are of them all


@pytest.mark.django_db
def test_the_readers_ask_the_same_few_queries_and_never_for_a_line(athlete: Athlete) -> None:
    def asked() -> list[int]:
        last = Activity.objects.of(athlete).order_by("-start_time").values_list("pk", flat=True)[0]
        counts = []
        for call in (lambda: explored_read.explored(athlete),
                     lambda: explored_read.explored(athlete, year=2026),
                     lambda: explored_read.new_squares(athlete, last), lambda: explored_read.ladder(athlete)):
            count, sql, _ = queries(call)
            table = ActivityRoute._meta.db_table
            assert not any(f'"{table}"."{name}"' in q for name in ("detail", "overview") for q in sql)
            counts.append(count)
        return counts

    workout(athlete, T0, {(0, 0)})
    assert asked() == [3, 3, 2, 1]
    for n in range(30):
        workout(athlete, T0 + days(n), {(c, n) for c in range(5)})
    assert asked() == [3, 3, 2, 3]  # with a step reached: the days of its workouts


@pytest.mark.django_db
def test_the_readers_run_under_a_role_that_may_not_read_a_line(athlete: Athlete) -> None:
    """The database itself says so, as for the heatmap: a deferred column read one by one would show here."""
    store_and_process(athlete, run(T0))
    own = Activity.objects.of(athlete).get().pk
    lines = {"detail", "overview"}
    columns = [f.column for f in ActivityRoute._meta.concrete_fields if f.column not in lines]
    others = [m._meta.db_table for m in (Activity, ActivityEdit, Athlete, AthleteProfile)] + [
        "procrastinate_jobs", "procrastinate_workers"]
    table = ActivityRoute._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute("CREATE ROLE trailden_no_line NOLOGIN")
        cursor.execute(f"GRANT SELECT ({', '.join(columns)}) ON {table} TO trailden_no_line")
        cursor.execute(f"GRANT SELECT ON {', '.join(others)} TO trailden_no_line")
        cursor.execute("SET LOCAL ROLE trailden_no_line")
    try:
        found = explored_read.explored(athlete, year=2026)
        new = explored_read.new_squares(athlete, own)
        refused = False
        try:
            with transaction.atomic():
                list(ActivityRoute.objects.of(athlete))
        except ProgrammingError:
            refused = True
    finally:
        with connection.cursor() as cursor:
            cursor.execute("RESET ROLE")
    assert refused
    assert found.total == found.new == new
    assert found.total > 0


@pytest.mark.django_db
def test_nothing_prints_a_place(athlete: Athlete, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    workout(athlete, T0, {(0, 0), (1, 0)}, filled=False)
    explored.fill(athlete.pk)
    found = explored_read.explored(athlete, year=2026)
    row = ActivityRoute.objects.of(athlete).get()
    every, _, _ = explored_read._workouts(athlete.pk)
    assert repr(found) == "Explored(squares=2, pending=False, missing=False)"
    assert repr(found.squares) == "Squares(2)"
    texts = [repr(found), str(found.squares), repr(found.visits), repr(every), repr(row), str(row)]
    stored = unpacked(bytes(row.squares or b"")).tolist()
    numbers = [str(n) for n in (*stored, *found.squares.column, *found.squares.row)]
    said = "\n".join([*texts, *(r.getMessage() for r in caplog.records if r.name.startswith("trailden"))])
    shown = sum(number in said for number in numbers) + ("2026-03-02" in said)
    assert shown == 0


# ------------------------------------------------------------------ the API


def body(response: Any, status: int = 200) -> Any:
    assert response.status_code == status
    return response.json()


@pytest.mark.django_db
def test_the_answer(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    one = workout(owner, T0 - days(400), {(0, 0), (1, 0)})
    two = workout(owner, T0, {(1, 0), (2, 0)}, family="ride")
    workout(other_athlete, T0, {(70, 70)})
    found = api.get("explored?year=2026")
    assert found["Cache-Control"] == "no-store"
    answer = body(found)
    squares = answer.pop("squares")
    right = squares == {"column": [CORNER[0] + 1, CORNER[0] + 2], "row": [CORNER[1]] * 2, "workouts": [2, 1],
                        "in_year": [1, 1], "first": [0, 1], "newest": [1, 1]}
    assert right
    days_right = answer.pop("visits") == [{"workout_id": one.pk, "day": (T0 - days(400)).date().isoformat()},
                                          {"workout_id": two.pk, "day": T0.date().isoformat()}]
    assert days_right
    assert answer == {"year": 2026, "sport": None, "total": 2, "new": 1, "block": 1, "sports": ["ride"],
                      "capped": False, "pending": False, "missing": False}
    every = body(api.get("explored"))
    assert (every["year"], every["total"], every["new"]) == (None, 3, None)
    runs = body(api.get("explored?year=2026&sport=run"))
    assert (runs["sport"], runs["total"], runs["new"], runs["block"]) == ("run", 0, 0, 0)
    assert runs["sports"] == ["ride"]
    # By ride alone the shared square is a new one.
    assert body(api.get("explored?year=2026&sport=ride"))["new"] == 2


@pytest.mark.django_db
def test_what_is_asked_is_checked_and_a_place_is_never_read(api: ApiClient, owner: Athlete) -> None:
    workout(owner, T0, {(0, 0)})
    for asked in ("year=1899", "year=9999", "year=11.1122", "year=x", "sport=11.1122", "sport=RUN"):
        answer = api.get(f"explored?{asked}")
        assert answer.status_code == 422
        assert b"11.11" not in answer.content
    plain = api.get("explored?year=2026").content
    same = api.get("explored?year=2026&south=11.1122&column=8500").content == plain
    assert same
    assert Client().get("/api/v1/explored").status_code == 403  # nobody without the sign-in


@pytest.mark.django_db
def test_the_queries_and_the_cap_of_the_answer(api: ApiClient, owner: Athlete,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    workout(owner, T0, {(0, 0), (5, 5), (6, 6)})
    api.get("me")
    count, _, _ = queries(lambda: api.get("explored?year=2026"))
    assert count == 4  # with the login's
    monkeypatch.setattr(explored_read, "SQUARES_MAX", 2)
    answer = body(api.get("explored"))
    assert (answer["capped"], answer["total"], len(answer["squares"]["row"])) == (True, 3, 2)


@pytest.mark.django_db
def test_a_workouts_page_says_what_was_new(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    workout(other_athlete, T0 - days(9), {(0, 0), (1, 0)})  # where another was is new to him
    old = workout(owner, T0, {(0, 0), (1, 0)}, filled=False)
    new = workout(owner, T0 + days(1), {(1, 0), (2, 0)})

    def said(one: Activity) -> Any:
        return body(api.get(f"workouts/{one.pk}"))["new_squares"]

    assert (said(old), said(new)) == (None, None)
    explored.fill(owner.pk)
    assert (said(old), said(new)) == (2, 1)


@pytest.mark.django_db
@pytest.mark.parametrize("damaged", DAMAGED)
def test_damaged_squares_break_no_page(api: ApiClient, owner: Athlete, damaged: bytes) -> None:
    store_and_process(owner, run(T0))
    run_jobs()
    one = Activity.objects.of(owner).get()
    ActivityRoute.objects.of(owner).update(squares=damaged)
    assert body(api.get("explored"))["pending"] is True
    assert body(api.get(f"workouts/{one.pk}"))["new_squares"] is None
    for page in ("home", "records/milestones", "freshness"):
        body(api.get(page))


# ------------------------------------------------------------------ the migration

BEFORE = ("training", "0025_health_entries")


@pytest.mark.django_db(transaction=True)
def test_the_migration_there_and_back_and_the_release_before_it() -> None:
    """Rows stored before get empty columns and are filled from their lines; v0.11.0's own insert works on the
    new table; going back drops the columns and keeps the rows."""
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        MigrationExecutor(connection).migrate([BEFORE])
        old = MigrationExecutor(connection).loader.project_state([BEFORE]).apps
        person = old.get_model("core", "Athlete").objects.create(email="old@example.invalid")
        activities, lines = old.get_model("training", "Activity"), old.get_model("training", "ActivityRoute")

        def as_before(start: datetime, squares: set[Square]) -> Any:
            line = line_in(squares)
            activity = activities.objects.create(
                athlete=person, start_time=start, sport="running", family="run", indoor=False,
                elapsed_s=600.0, timer_s=600.0, distance_source="gps", has_gps=True, sample_count=600,
                streams_path=f"made-up/{start.timestamp():.0f}.npz", engine_version=ENGINE_VERSION)
            lats = [v for s in line.segments for v in s.lat]
            lons = [v for s in line.segments for v in s.lon]
            found = EngineRoute(family="run", indoor=False, seconds=600, detail=line, overview=line,
                                bbox=(min(lats), min(lons), max(lats), max(lons)),
                                settings_version=routes.ROUTE_SETTINGS.version())
            return lines.objects.create(athlete=person, activity=activity, **routes.route_columns(found))

        as_before(T0, {(0, 0)})
        MigrationExecutor(connection).migrate(latest)
        row = as_before(T0 + days(1), {(0, 0), (4, 4)})  # v0.11.0 on the new database: it names its columns
        assert explored.unfilled(person.pk).count() == 2
        assert explored.fill(person.pk) == 2
        row.computed_at = T0 + days(9)  # it writes a line again
        row.save()
        assert explored.unfilled(person.pk).count() == 1
        lines.objects.get(pk=row.pk).delete()
        MigrationExecutor(connection).migrate([BEFORE])
        assert lines.objects.count() == 1
        MigrationExecutor(connection).migrate(latest)
        assert explored.unfilled(person.pk).count() == 1
    finally:
        MigrationExecutor(connection).migrate(latest)
