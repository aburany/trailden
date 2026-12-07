"""The route line of each workout in the database (``ActivityRoute``, ``routes.py``): written with the best
efforts, equal to the engine's on a fresh read of the file, one row also when there is no route, left alone by
a threshold recompute, made again for a sport override, and stale exactly when part 1 says (missing, another
engine version or other settings, another sport), so the update's recompute fills it in.

**No position is ever named inside an assert** (pytest prints what an assert names, both sides of a
comparison and the arguments of a call): every check is worked out into a local yes/no or count first, and
the local is asserted. A route prints as counts, so naming one is safe.
"""

from __future__ import annotations

import io
import json
import logging

import pytest
from django.core.management import call_command
from training_helpers import (
    T0,
    car_run,
    days,
    fresh_route,
    pool_swim,
    ride,
    run,
    run_jobs,
    store_and_process,
    stored_route,
    strength,
    trainer_ride,
    virtual_ride,
)

from trailden_engine.display import KIND_CUT, KIND_ROUTE, route_of
from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import processing, recompute, routes, thresholds
from trailden_web.training.models import (
    Activity,
    ActivityCurves,
    ActivityLoad,
    ActivityRoute,
    BestEffort,
    RawFile,
)

OLD = "0.0.1"  # an engine version that is not this one


def by_start(athlete: Athlete) -> dict[object, Activity]:
    return {a.start_time: a for a in Activity.objects.of(athlete)}


def like_fresh(athlete: Athlete) -> int:
    """How many stored routes differ from the engine's on a fresh read of their file (with the override)."""
    differ = 0
    for row in ActivityRoute.objects.of(athlete).select_related("activity__edit"):
        edit = getattr(row.activity, "edit", None)
        override = edit.sport_override if edit is not None and edit.sport_override else None
        fresh = fresh_route(athlete, row.activity_id, override)
        stored = stored_route(athlete, row.activity_id)
        differ += int(not (stored == fresh and routes.route_dict(row) == fresh.to_dict()))
    return differ


@pytest.mark.django_db
def test_every_workout_gets_one_row_equal_to_the_engines_on_a_fresh_read(athlete: Athlete) -> None:
    files = {"fit run": run(T0), "gpx run": run(T0 + days(1), fmt="gpx"),
             "tcx run": run(T0 + days(2), fmt="tcx"), "ride": ride(T0 + days(3)),
             "car run": car_run(T0 + days(4)), "virtual ride": virtual_ride(T0 + days(5)),
             "trainer ride": trainer_ride(T0 + days(6)),
             "pool swim": pool_swim(T0 + days(7)), "strength": strength(T0 + days(8))}
    store_and_process(athlete, *files.values())
    found = by_start(athlete)
    names = dict(zip(sorted(found), files, strict=True))  # in the order of their start
    assert ActivityRoute.objects.of(athlete).count() == len(files)  # one row per workout, with or without
    assert recompute.stale_raw_files(athlete.pk, everything=False) == []
    assert like_fresh(athlete) == 0
    with_line = set()
    for start, activity in found.items():
        row = ActivityRoute.objects.of(athlete).get(activity=activity)
        data = routes.route_dict(row)
        # Strict JSON, and the columns are the result's own values.
        plain = json.loads(json.dumps(data, allow_nan=False)) == data
        box = data["bbox"]
        columns_agree = (row.family == activity.family and row.indoor == activity.indoor
                         and (box is None) == (row.detail is None) == (row.overview is None)
                         and (box is None or [row.south, row.west, row.north, row.east] == box)
                         and row.engine_version == ENGINE_VERSION
                         and row.settings_version == routes.ROUTE_SETTINGS.version())
        assert plain
        assert columns_agree
        if row.detail is not None:
            with_line.add(names[start])
    assert with_line == {"fit run", "gpx run", "tcx run", "ride", "car run", "virtual ride"}
    # The car drive is a segment of its own, kind "cut", in both lines; the virtual ride is marked indoor.
    car = stored_route(athlete, found[sorted(found)[4]].pk)
    assert car.detail is not None
    assert car.overview is not None
    assert [s.kind for s in car.detail.segments] == [KIND_ROUTE, KIND_CUT, KIND_ROUTE]
    assert [s.kind for s in car.overview.segments] == [KIND_ROUTE, KIND_CUT, KIND_ROUTE]
    virtual = ActivityRoute.objects.of(athlete).get(activity=found[sorted(found)[5]])
    assert (virtual.indoor, virtual.detail is not None) == (True, True)
    trainer = ActivityRoute.objects.of(athlete).get(activity=found[sorted(found)[6]])
    nothing = trainer.detail is None and trainer.overview is None and trainer.south is None
    assert (trainer.indoor, nothing) == (True, True)
    # SQL NULL, not a JSON null: "no route" is found by a plain IS NULL.
    assert ActivityRoute.objects.of(athlete).filter(detail__isnull=True).count() == 3


@pytest.mark.django_db
def test_a_threshold_recompute_leaves_the_routes(athlete: Athlete) -> None:
    thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0})
    store_and_process(athlete, ride(T0, minutes=30), ride(T0 + days(2), minutes=30))
    before = {row.pk: (row.computed_at, routes.route_dict(row)) for row in ActivityRoute.objects.of(athlete)}
    points = dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "picked_points"))
    thresholds.type_in(athlete, T0 + days(1), {"ride.ftp": 300.0})
    run_jobs()
    after = {row.pk: (row.computed_at, routes.route_dict(row)) for row in ActivityRoute.objects.of(athlete)}
    unchanged = after == before
    assert unchanged
    assert dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "picked_points")) != points


@pytest.mark.django_db
def test_a_sport_override_makes_the_line_again_for_its_sport_and_back(athlete: Athlete) -> None:
    store_and_process(athlete, car_run(T0))
    activity = Activity.objects.of(athlete).get()
    as_run = stored_route(athlete, activity.pk)
    processing.save_edit(activity, name="", sport_override="ride", rpe=None)
    row = ActivityRoute.objects.of(athlete).get()
    as_ride = stored_route(athlete, activity.pk)
    assert row.family == "ride"
    assert like_fresh(athlete) == 0  # the engine's with the override
    changed = as_ride != as_run  # a ride's top speed and cut rules differ from a run's
    assert changed
    assert recompute.stale_raw_files(athlete.pk, everything=False) == []
    processing.save_edit(activity, name="", sport_override="", rpe=None)
    back = stored_route(athlete, activity.pk) == as_run
    assert back
    assert ActivityRoute.objects.of(athlete).get().family == "run"


@pytest.mark.django_db
def test_stale_routes_are_found_and_the_update_fills_them_in(athlete: Athlete) -> None:
    """As after the update that brings this step: workouts stored before it have no route. And part 1's other
    rules: another engine version, other settings, a line made for another sport."""
    store_and_process(athlete, *(run(T0 + days(n)) for n in range(5)), car_run(T0 + days(5)))
    first, second, third, fourth, fifth, sixth = sorted(Activity.objects.of(athlete),
                                                         key=lambda a: a.start_time)
    rows = ActivityRoute.objects.of(athlete)
    rows.filter(activity=first).delete()
    rows.filter(activity=second).update(engine_version=OLD)
    rows.filter(activity=third).update(settings_version="0.0.1+0123456789abcdef")
    rows.filter(activity=fourth).update(family="ride")  # made for another sport than its rows
    # An override whose line is the override's is current; the same line with an override it wasn't made for
    # is not.
    processing.save_edit(fifth, name="", sport_override="ride", rpe=None)
    processing.save_edit(sixth, name="", sport_override="ride", rpe=None)
    rows.filter(activity=sixth).update(family="run")
    raws = dict(RawFile.objects.of(athlete).values_list("source__activity_id", "id"))
    stale = recompute.stale_raw_files(athlete.pk, everything=False)
    assert stale == sorted(raws[a.pk] for a in (first, second, third, fourth, sixth))

    out = io.StringIO()
    call_command("recompute", "--defer", stdout=out)  # what every update runs
    assert out.getvalue() == f"athlete {athlete.pk}: job saved\n"
    run_jobs()
    assert recompute.stale_raw_files(athlete.pk, everything=False) == []
    assert ActivityRoute.objects.of(athlete).count() == 6
    assert {(r.engine_version, r.settings_version) for r in ActivityRoute.objects.of(athlete)} == {
        (ENGINE_VERSION, routes.ROUTE_SETTINGS.version())}
    assert like_fresh(athlete) == 0
    assert recompute.recompute_stale(athlete.pk).line() == "activities=0 retried=0 failed=0 errors=none"


@pytest.mark.django_db
def test_a_route_the_engine_refuses_leaves_the_workout_and_is_tried_again(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    def refuse(*args: object, **kwargs: object) -> object:
        raise EngineError(ErrorCode.INTERNAL, Stage.ROUTE)

    store_and_process(athlete, run(T0))
    kept = Activity.objects.of(athlete).get()
    monkeypatch.setattr(routes, "route_of", refuse)
    store_and_process(athlete, run(T0 + days(1)))
    refused = by_start(athlete)[T0 + days(1)]
    for model in (ActivityLoad, ActivityCurves, BestEffort):
        assert model.objects.of(athlete).filter(activity=refused).exists()
    assert not ActivityRoute.objects.of(athlete).filter(activity=refused).exists()  # "pending"
    assert set(RawFile.objects.of(athlete).values_list("status", flat=True)) == {"processed"}
    assert f"activity {refused.pk}: route not worked out: internal_error" in caplog.text
    raw = RawFile.objects.of(athlete).get(source__activity=refused)
    assert recompute.stale_raw_files(athlete.pk, everything=False) == [raw.pk]
    # A refusal on a later pass removes the old line: it would draw the workout as it was.
    processing.save_edit(kept, name="", sport_override="ride", rpe=None)
    assert not ActivityRoute.objects.of(athlete).exists()
    monkeypatch.setattr(routes, "route_of", route_of)
    recompute.recompute_stale(athlete.pk)
    assert ActivityRoute.objects.of(athlete).count() == 2
    assert like_fresh(athlete) == 0
