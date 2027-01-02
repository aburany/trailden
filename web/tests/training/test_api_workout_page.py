"""The endpoints of one workout's page (step 7b): ``GET workouts/{workout_id}`` (the workout, its edit, what
its file said, its records at the time, whether its rows are out of date), ``.../route`` (the line for its
map) and ``.../chart`` (its thinned streams). Through the real store path and jobs, made-up files only. The
door (sign-in, JSON errors) is ``test_api.py``'s walk.

**No position is ever named inside an assert**, nor a route answer: pytest prints what an assert names. A
route's checks are local yes/no or counts, and ``body`` prints nothing of an answer that fails.
"""

from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from typing import Annotated, Any

import psycopg
import pytest
from api_helpers import ApiClient
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from pydantic import Field, TypeAdapter, ValidationError
from training_helpers import (
    T0,
    car_run,
    days,
    fresh_route,
    pool_swim,
    queued,
    ride,
    run,
    run_jobs,
    store_and_process,
    strength,
    trainer_ride,
    virtual_ride,
)

from trailden_engine.display import KIND_CUT, KIND_ROUTE
from trailden_engine.version import ENGINE_VERSION
from trailden_web.api.schemas import RPE_MAX, WORKOUT_NAME_MAX, WORKOUT_NAME_PATTERN, RouteState
from trailden_web.api.workout import CHART_POINTS_MAX, GRID_MAX_S, ID_MAX, unit_of
from trailden_web.core.models import Athlete
from trailden_web.training import (
    activities_read,
    display_read,
    entered,
    files,
    jobs,
    locks,
    processing,
    streams,
    thresholds,
)
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.madeup import FIRST_THRESHOLDS
from trailden_web.training.models import (
    Activity,
    ActivityCurves,
    ActivityEdit,
    ActivityLoad,
    ActivityRoute,
    ActivitySource,
    BestEffort,
    FitnessRecomputeMark,
    LoadRecomputeMark,
    RawFile,
    RecordsRecomputeMark,
    SourceConnection,
    SourceRecord,
)

ROUTE_KEYS = {"state", "outdated", "indoor", "box", "segments"}


def body(answer: Any, status: int = 200) -> Any:
    """The answer's JSON. A failure names the status only: a route answer holds positions."""
    same_status = answer.status_code == status
    assert same_status, f"status {answer.status_code}, not {status}"
    is_json = answer["Content-Type"] == "application/json; charset=utf-8"
    assert is_json
    return json.loads(answer.content)


def refused(answer: Any, code: str) -> list[dict[str, Any]]:
    found = body(answer, 422)
    assert found["code"] == code
    return list(found["detail"])


def queries(call: Any) -> tuple[int, Any]:
    with CaptureQueriesContext(connection) as context:
        out = call()
    return len(context.captured_queries), out


def stored(owner: Athlete, *files_: bytes) -> list[Activity]:
    """The files stored and processed for the signed-in owner, through the real path and jobs, by start."""
    thresholds.type_in(owner, T0 - days(30), FIRST_THRESHOLDS)
    store_and_process(owner, *files_)
    return sorted(Activity.objects.of(owner), key=lambda a: a.start_time)


# --- GET workouts/{workout_id} -----------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_workout_its_numbers_its_file_and_its_records(api: ApiClient, owner: Athlete) -> None:
    first, second = stored(owner, ride(T0, watts=180), ride(T0 + days(1), minutes=40, watts=230))
    found = body(api.get(f"workouts/{second.pk}"))
    assert set(found) == {"workout", "edit", "records_choice", "as_recorded", "avg_heart_rate", "avg_power",
                          "load_method", "load_confidence", "outdated", "records", "records_pending",
                          "records_outdated", "source_name", "new_squares"}
    # The workout as the list shows it (the 7a shape, the cleaned numbers).
    listed = activities_read.detail(owner, second.pk)
    assert listed is not None
    assert found["workout"]["id"] == second.pk
    assert found["workout"]["sport"] == "ride"
    assert found["workout"]["pending"] is False
    assert found["workout"]["distance_m"] == listed.workout.distance_m
    assert found["workout"]["moving_s"] == listed.workout.moving_s
    assert found["edit"] == {"name": "", "sport_override": None, "rpe": None}
    assert found["source_name"] == ""  # a file alone brings no title
    assert found["records_choice"] == "none"  # his word on its records: nothing said (no edit row)
    # What the file said, apart: not the cleaned numbers.
    assert found["as_recorded"]["sport"] == "cycling"
    assert found["as_recorded"]["sub_sport"] == "road"
    assert found["as_recorded"]["elapsed_s"] == second.elapsed_s
    assert found["as_recorded"]["avg_power"] == second.avg_power
    # The averages are the chart reader's whole-workout mean of the cleaned streams: the same as the load's
    # own (its power and heart-rate methods average the training seconds), to the chart's one decimal.
    load = ActivityLoad.objects.of(owner).get(activity=second).data
    by_method = {m["method"]: m["detail"] for m in load["methods"] if m["possible"]}
    assert abs(found["avg_power"] - by_method["power"]["average"]) < 0.051
    assert abs(found["avg_heart_rate"] - by_method["heart_rate"]["average_hr"]) < 0.051
    assert found["avg_power"] == 230.0
    assert (found["load_method"], found["outdated"]) == ("power", False)
    # Its records at the time: the longer ride was the best of all it did, all-time and in its year.
    assert (found["records_pending"], found["records_outdated"]) == (False, False)
    badges = found["records"]
    assert badges, "the second ride holds records"
    assert {badge["year"] for badge in badges} == {None, 2026}
    years = [badge["year"] for badge in badges]
    assert years == sorted(years, key=lambda year: year is not None)  # all-time first
    for badge in badges:
        assert set(badge) == {"effort", "year", "rank_at_time", "rank_now", "value", "unit", "race_clock_s"}
        assert badge["race_clock_s"] is None  # no pool swim with lengths here: no second clock
        assert badge["unit"] == unit_of(badge["effort"]).value
        assert 1 <= badge["rank_at_time"] <= badge["rank_now"]
    power = [b for b in badges if b["effort"] == "duration:power:1200" and b["year"] is None]
    assert [(b["rank_at_time"], b["unit"], b["value"]) for b in power] == [(1, "W", 230.0)]
    # The first ride's badges: what it was when it was done (best then), and what it is now (second).
    early = body(api.get(f"workouts/{first.pk}"))["records"]
    early_power = [b for b in early if b["effort"] == "duration:power:300" and b["year"] is None]
    assert [(b["rank_at_time"], b["rank_now"]) for b in early_power] == [(1, 2)]


@pytest.mark.django_db
def test_the_averages_are_the_cleaned_ones(api: ApiClient, owner: Athlete) -> None:
    """A run with a car drive in it (heart rate 150 running, 110 in the car): the page's average is the
    cleaned one, the load's own (the car cut out), not the file's."""
    (activity,) = stored(owner, car_run(T0))
    found = body(api.get(f"workouts/{activity.pk}"))
    load = ActivityLoad.objects.of(owner).get(activity=activity).data
    by_method = {m["method"]: m["detail"] for m in load["methods"] if m["possible"]}
    assert abs(found["avg_heart_rate"] - by_method["heart_rate"]["average_hr"]) < 0.051
    assert found["avg_heart_rate"] == 150.0
    assert found["as_recorded"]["avg_heart_rate"] < 145.0  # the file's own counts the car
    assert found["avg_power"] is None  # no power stream


def test_the_units_of_the_records() -> None:
    assert [unit_of(code).value for code in (
        "distance:5k", "duration:power:1200", "duration:grade_adjusted_speed:300", "duration:swim_speed:60",
        "longest:distance", "longest:moving_time", "most:climb")] == ["s", "W", "m/s", "m/s", "m", "s", "m"]


@pytest.mark.django_db
def test_a_pending_workout_has_no_numbers_and_no_averages(api: ApiClient, owner: Athlete) -> None:
    (activity,) = stored(owner, ride(T0))
    BestEffort.objects.of(owner).filter(activity=activity).delete()
    found = body(api.get(f"workouts/{activity.pk}"))
    numbers = {key: found["workout"][key] for key in ("distance_m", "moving_s", "climb_m", "avg_speed_mps",
                                                      "load_points")}
    assert found["workout"]["pending"] is True
    assert set(numbers.values()) == {None}
    assert (found["avg_heart_rate"], found["avg_power"]) == (None, None)
    # A missing row is pending (the 7a meaning), not out of date: no row is there to be out of date.
    assert found["outdated"] is False
    assert found["as_recorded"]["elapsed_s"] == activity.elapsed_s  # the file's own still shows, apart


@pytest.mark.django_db
def test_a_sport_override_shows_the_new_sport_at_once(api: ApiClient, owner: Athlete) -> None:
    """The edit works the rows out again in its own transaction (``processing.save_edit``): the page shows the
    new sport with its numbers straight away, and says the records wait for their job."""
    (activity,) = stored(owner, ride(T0))
    processing.save_edit(activity, name="Not a ride", sport_override="other", rpe=6.0)
    found = body(api.get(f"workouts/{activity.pk}"))
    shown = (found["workout"]["sport"], found["workout"]["pending"], found["outdated"])
    assert shown == ("other", False, False)
    assert found["workout"]["name"] == "Not a ride"
    assert found["edit"] == {"name": "Not a ride", "sport_override": "other", "rpe": 6.0}
    assert found["records_pending"] is True  # the records job waits
    assert RecordsRecomputeMark.objects.of(owner).exists()


@pytest.mark.django_db
def test_rows_worked_out_for_another_sport_name_the_new_one_with_no_numbers(api: ApiClient,
                                                                            owner: Athlete) -> None:
    """Planted: an override its rows were never worked out for (no edit path leaves this, but a page must
    never show the old sport as if it were the workout's)."""
    (activity,) = stored(owner, ride(T0))
    ActivityEdit.objects.create(athlete=owner, activity=activity, name="", sport_override="run")
    found = body(api.get(f"workouts/{activity.pk}"))
    assert (found["workout"]["sport"], found["workout"]["pending"], found["outdated"]) == ("run", True, True)
    assert found["workout"]["distance_m"] is None
    listed = body(api.get("workouts"))["items"][0]
    assert listed["sport"] == "ride"  # the list keeps the rows' sport (step 7a) until they are worked out


@pytest.mark.django_db
def test_rows_of_another_engine_version_are_outdated_with_their_numbers(api: ApiClient,
                                                                        owner: Athlete) -> None:
    (activity,) = stored(owner, ride(T0))
    assert body(api.get(f"workouts/{activity.pk}"))["outdated"] is False
    for model in (BestEffort, ActivityLoad, ActivityRoute):
        model.objects.of(owner).update(engine_version="0.0.1")  # type: ignore[attr-defined]
        found = body(api.get(f"workouts/{activity.pk}"))
        assert (found["outdated"], found["workout"]["pending"]) == (True, False), model.__name__
        model.objects.of(owner).update(engine_version=ENGINE_VERSION)  # type: ignore[attr-defined]
    ActivityRoute.objects.of(owner).update(family="run")  # made for another sport than its rows
    assert body(api.get(f"workouts/{activity.pk}"))["outdated"] is True


@pytest.mark.django_db
def test_another_athletes_workout_or_none_is_a_404(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                                   caplog: pytest.LogCaptureFixture) -> None:
    store_and_process(other_athlete, run(T0))
    theirs = Activity.objects.of(other_athlete).get()
    for path in (f"workouts/{theirs.pk}", f"workouts/{theirs.pk}/route", f"workouts/{theirs.pk}/chart",
                 "workouts/987654321", "workouts/987654321/route", "workouts/987654321/chart"):
        assert body(api.get(path), 404) == {"code": "not_found"}, path
    # Not a number, or one past the database's: refused before any query, never a 500.
    for raw in ("abc", "1.5", "-1"):
        assert body(api.get(f"workouts/{raw}"), 404) == {"code": "not_found"}  # no route matches
    for number in (0, ID_MAX + 1, 10**30):
        detail = refused(api.get(f"workouts/{number}"), "invalid_request")
        assert [item["loc"] for item in detail] == [["path", "workout_id"]]
        refused(api.get(f"workouts/{number}/route"), "invalid_request")
    assert "Internal Server Error" not in caplog.text


@pytest.mark.django_db
def test_the_queries_of_a_workouts_page(api: ApiClient, owner: Athlete) -> None:
    (activity,) = stored(owner, ride(T0))
    api.get("me")
    count, _ = queries(lambda: body(api.get(f"workouts/{activity.pk}")))
    # The login's athlete; the workout with its rows and the home zone; its records and their freshness; the
    # chart reader's activity (and the streams file); its squares, and those of every workout before it.
    assert count == 8
    count, _ = queries(lambda: body(api.get(f"workouts/{activity.pk}/route")))
    assert count == 2
    count, _ = queries(lambda: body(api.get(f"workouts/{activity.pk}/chart")))
    assert count == 2


# --- GET workouts/{workout_id}/route ----------------------------------------------------------------------


@pytest.mark.django_db
def test_the_route_of_each_kind_of_workout(api: ApiClient, owner: Athlete) -> None:
    car, virtual, trainer, swim, gym = stored(
        owner, car_run(T0), virtual_ride(T0 + days(1)), trainer_ride(T0 + days(2)), pool_swim(T0 + days(3)),
        strength(T0 + days(4)))
    answer = api.get(f"workouts/{car.pk}/route")
    found = body(answer)
    cache = answer["Cache-Control"]
    assert cache == "no-store"  # the answer that holds positions is kept by no cache on the way
    keys = set(found)  # a local: an assert that named the answer would print its points
    assert keys == ROUTE_KEYS
    flags = (found["state"], found["outdated"], found["indoor"])  # a local: never the answer in an assert
    assert flags == ("route", False, False)
    kinds = [segment["kind"] for segment in found["segments"]]
    assert kinds == [KIND_ROUTE, KIND_CUT, KIND_ROUTE]  # the car drive: its own segment, to draw dimmed
    # Each point with its second, in the order of time; the segments meet where the car begins and ends.
    timed = all(len(s["seconds"]) == len(s["coordinates"]) >= 2
                and all(a < b for a, b in zip(s["seconds"], s["seconds"][1:], strict=False))
                for s in found["segments"])
    assert timed
    meet = all(a["seconds"][-1] == b["seconds"][0] and a["coordinates"][-1] == b["coordinates"][0]
               for a, b in zip(found["segments"], found["segments"][1:], strict=False))
    assert meet
    # The engine's own line, as a fresh read of the file gives it: GeoJSON's order, longitude first.
    engine = fresh_route(owner, car.pk)
    assert engine.detail is not None
    assert engine.bbox is not None
    same_points = ([s["coordinates"] for s in found["segments"]]
                   == [s.coordinates() for s in engine.detail.segments])
    same_seconds = [s["seconds"] for s in found["segments"]] == [list(s.seconds or ()) for s in
                                                                engine.detail.segments]
    same_box = [found["box"][side] for side in ("south", "west", "north", "east")] == list(engine.bbox)
    assert same_points
    assert same_seconds
    assert same_box
    # A virtual ride: a line, indoors (its own page only). No positions: worked out, nothing to draw.
    inside = body(api.get(f"workouts/{virtual.pk}/route"))
    drawn = (inside["state"], inside["indoor"], len(inside["segments"]) > 0)
    assert drawn == ("route", True, True)
    for activity in (trainer, swim, gym):
        none = body(api.get(f"workouts/{activity.pk}/route"))
        shown = (none["state"], none["indoor"], none["box"], none["segments"])  # a local: never the answer
        assert shown == ("none", activity.indoor, None, [])


def test_the_contracts_route_states_are_the_readers() -> None:
    assert [state.value for state in RouteState] == list(display_read.STATES)


@pytest.mark.django_db
def test_a_route_not_there_is_pending_only_while_a_recompute_waits(api: ApiClient, owner: Athlete) -> None:
    """Review of 7b, M1: a missing route row is ``pending`` (the page asks again) only while a recompute of
    the athlete waits or runs, the freshness answer's own test; else ``missing`` (made at the next update:
    the page stops asking). An old row is drawn as it is, ``outdated``."""
    (activity,) = stored(owner, run(T0))
    ActivityRoute.objects.of(owner).update(settings_version="old settings")
    old = body(api.get(f"workouts/{activity.pk}/route"))
    kept = (old["state"], old["outdated"], len(old["segments"]) > 0)
    assert kept == ("route", True, True)
    ActivityRoute.objects.of(owner).delete()  # the engine refused the line, or a recompute failed
    missing = body(api.get(f"workouts/{activity.pk}/route"))
    shown = (missing["state"], missing["outdated"], missing["indoor"], missing["box"], missing["segments"])
    assert shown == ("missing", False, None, None, [])
    assert body(api.get("freshness"))["pending"] is False  # nothing works on it: no notice, no poll
    jobs.recompute_stale.defer(athlete_id=owner.pk, everything=False)  # an update's recompute waits
    pending = body(api.get(f"workouts/{activity.pk}/route"))
    shown = (pending["state"], pending["outdated"], pending["indoor"], pending["box"], pending["segments"])
    assert shown == ("pending", False, None, None, [])
    assert body(api.get("freshness"))["pending"] is True  # the same test as the freshness answer's


@pytest.mark.django_db
def test_a_route_answer_reaches_no_log(api: ApiClient, owner: Athlete,
                                       caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    (activity,) = stored(owner, car_run(T0, origin=(11.11223344, 22.33445566)))
    caplog.clear()
    sent = api.get(f"workouts/{activity.pk}/route").content.decode()
    holds_the_place = "11.1122" in sent and "22.3344" in sent
    assert holds_the_place
    logged = caplog.text + " ".join(str(r.args) for r in caplog.records)
    leaked = "11.1122" in logged or "22.3344" in logged
    assert not leaked


# --- GET workouts/{workout_id}/chart ----------------------------------------------------------------------


@pytest.mark.django_db
def test_the_chart_is_the_readers(api: ApiClient, owner: Athlete) -> None:
    (activity,) = stored(owner, ride(T0, minutes=30))
    found = body(api.get(f"workouts/{activity.pk}/chart"))
    assert found["problem"] is None
    chart = found["chart"]
    reader = display_read.chart(owner, activity.pk)
    assert reader is not None
    assert reader.chart is not None
    data = reader.chart.to_dict()
    assert {k: chart[k] for k in ("seconds", "first_s", "last_s", "bucket_s", "elapsed_s", "distance_m",
                                  "distance_total_m")} == {
        k: data[k] for k in ("seconds", "first_s", "last_s", "bucket_s", "elapsed_s", "distance_m",
                             "distance_total_m")}
    assert {name for name, series in chart["channels"].items() if series is not None} == set(data["channels"])
    assert chart["channels"]["power"] == data["channels"]["power"]
    assert chart["bucket_s"] == 2  # 1801 seconds in at most 1000 buckets
    assert len(chart["elapsed_s"]) <= 1000
    # A window, finer: the reader's own with the same arguments.
    window = body(api.get(f"workouts/{activity.pk}/chart", max_points=100, first_s=600, last_s=700))["chart"]
    shape = (window["first_s"], window["last_s"], window["bucket_s"], len(window["elapsed_s"]))
    assert shape == (600, 700, 1, 100)
    # The whole stream for a short workout when the cap allows it, never more than the cap.
    capped = body(api.get(f"workouts/{activity.pk}/chart", max_points=CHART_POINTS_MAX))["chart"]
    assert len(capped["elapsed_s"]) <= CHART_POINTS_MAX


@pytest.mark.django_db
def test_every_chart_parameter_is_bounded(api: ApiClient, owner: Athlete) -> None:
    (activity,) = stored(owner, ride(T0, minutes=10))
    path = f"workouts/{activity.pk}/chart"
    for params in ({"max_points": 0}, {"max_points": CHART_POINTS_MAX + 1}, {"max_points": 10**30},
                   {"max_points": "nan"}, {"max_points": "1e3"}, {"first_s": -1}, {"first_s": GRID_MAX_S},
                   {"last_s": 0}, {"last_s": GRID_MAX_S + 1}, {"last_s": "inf"}):
        detail = refused(api.get(path, **params), "invalid_request")
        assert [item["loc"] for item in detail] == [["query", next(iter(params))]], params
    # A window that holds no second of the workout (601 seconds), refused on the bound at fault: an end not
    # after the start, or after the workout's end, is last_s's; a start at or after the workout's end is
    # first_s's (with or without an end).
    for params, where in (({"first_s": 10, "last_s": 10}, "last_s"),
                          ({"first_s": 20, "last_s": 10}, "last_s"),
                          ({"last_s": 602}, "last_s"), ({"first_s": 10, "last_s": 602}, "last_s"),
                          ({"first_s": 601}, "first_s"), ({"first_s": 700}, "first_s"),
                          ({"first_s": 700, "last_s": 800}, "first_s")):
        detail = refused(api.get(path, **params), "window_refused")
        assert detail == [{"loc": ["query", where], "type": "window_refused"}], params
    assert body(api.get(path, last_s=601))["chart"]["last_s"] == 601  # to the end, exactly
    last = body(api.get(path, first_s=600))["chart"]  # the last second alone
    assert (last["first_s"], last["last_s"], len(last["elapsed_s"])) == (600, 601, 1)


@pytest.mark.django_db
def test_only_a_refused_window_is_a_422(api: ApiClient, owner: Athlete, monkeypatch: pytest.MonkeyPatch,
                                        caplog: pytest.LogCaptureFixture) -> None:
    """The endpoint catches the reader's ``WindowRefused`` only: any other ``ValueError`` of the reader is a
    fault of the app (a 500, logged by its class), never ``window_refused``."""
    (activity,) = stored(owner, ride(T0, minutes=10))

    def broken(*args: object, **kwargs: object) -> None:
        raise ValueError("a fault of the reader")

    monkeypatch.setattr(display_read, "chart", broken)
    assert body(api.get(f"workouts/{activity.pk}/chart"), 500) == {"code": "internal_error"}
    assert "workout_chart" in caplog.text
    assert "a fault of the reader" not in caplog.text


@pytest.mark.django_db
def test_the_page_survives_a_chart_the_engine_refuses(api: ApiClient, owner: Athlete,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """The averages come from the chart reader: an ``EngineError`` there costs the page its averages, never
    the page (a 500 before)."""
    from trailden_engine.errors import EngineError, ErrorCode, Stage

    (activity,) = stored(owner, ride(T0))

    def refuse(*args: object, **kwargs: object) -> None:
        raise EngineError(ErrorCode.INVALID_INPUT, Stage.CHART)

    monkeypatch.setattr(display_read, "chart", refuse)
    found = body(api.get(f"workouts/{activity.pk}"))
    shown = (found["workout"]["pending"], found["avg_heart_rate"], found["avg_power"])
    assert shown == (False, None, None)


@pytest.mark.django_db
def test_a_chart_without_its_streams_says_so(api: ApiClient, owner: Athlete) -> None:
    (activity,) = stored(owner, strength(T0))
    chart = body(api.get(f"workouts/{activity.pk}/chart"))["chart"]
    # Heart rate, and the speed of 0 the made-up file writes; no power, no altitude, no cadence.
    shown = {name for name, series in chart["channels"].items() if series is not None}
    assert shown == {"heart_rate", "speed"}
    files.absolute(activity.streams_path).unlink()
    assert body(api.get(f"workouts/{activity.pk}/chart")) == {"chart": None, "problem": "streams_missing"}
    # The page still has its workout (no averages: the chart reader can't read the streams).
    page = body(api.get(f"workouts/{activity.pk}"))
    assert (page["workout"]["pending"], page["avg_heart_rate"]) == (False, None)


# --- PUT workouts/{workout_id}/edit ----------------------------------------------------------------------

MARKUP = '<img src=x onerror="alert(1)"><b>bold</b> & "quoted"'


def edit_of(owner: Athlete, activity: Activity) -> tuple[str, str, float | None] | None:
    found = ActivityEdit.objects.of(owner).filter(activity=activity).values_list(
        "name", "sport_override", "rpe").first()
    return None if found is None else (found[0], found[1], found[2])


@pytest.mark.django_db
def test_the_edit_is_stored_and_the_page_comes_back(api: ApiClient, owner: Athlete) -> None:
    (activity,) = stored(owner, ride(T0))
    sent = {"name": MARKUP, "sport_override": "other", "rpe": 7.5}
    found = body(api.put(f"workouts/{activity.pk}/edit", sent))
    # Stored as typed, through save_edit: the rows worked out again for the new sport in the same request.
    assert edit_of(owner, activity) == (MARKUP, "other", 7.5)
    assert found["edit"] == sent
    assert (found["workout"]["name"], found["workout"]["sport"], found["workout"]["pending"]) == (
        MARKUP, "other", False)
    assert found["outdated"] is False
    # The records and the fitness rows wait for the worker: the page and the freshness answer say so.
    assert found["records_pending"] is True
    assert body(api.get("freshness"))["pending"] is True
    assert body(api.get(f"workouts/{activity.pk}")) == found
    # Back to what the file says: no name, no sport of its own, no rating.
    cleared = body(api.put(f"workouts/{activity.pk}/edit", {"name": "", "sport_override": None, "rpe": None}))
    assert edit_of(owner, activity) == ("", "", None)
    assert (cleared["workout"]["name"], cleared["workout"]["sport"], cleared["edit"]) == (
        "", "ride", {"name": "", "sport_override": None, "rpe": None})
    # The longest name the form takes.
    longest = "n" * WORKOUT_NAME_MAX
    assert body(api.put(f"workouts/{activity.pk}/edit", {"name": longest, "sport_override": None,
                                                          "rpe": RPE_MAX}))["edit"]["name"] == longest


@pytest.mark.django_db
def test_the_title_it_came_with_is_there_under_his_own_name(api: ApiClient, owner: Athlete) -> None:
    """Page fixes, S2: the edit form says what an empty name gives, so the page's answer names the title the
    workout came with, also while his own name hides it. The edit itself stays his own only."""
    (activity,) = stored(owner, ride(T0))
    source, _ = SourceConnection.objects.of(owner).get_or_create(
        athlete=owner, kind=ConnectionKind.MADE_UP.value)
    raw = RawFile.objects.of(owner).get(source__activity=activity)
    SourceRecord.objects.create(athlete=owner, connection=source, source_id="1", raw_file=raw,
                                name="Made-up title")
    path = f"workouts/{activity.pk}"
    before = body(api.get(path))
    assert (before["workout"]["name"], before["source_name"], before["edit"]["name"]) == (
        "Made-up title", "Made-up title", "")
    empty = {"name": "", "sport_override": None, "rpe": None}
    named = body(api.put(f"{path}/edit", {**empty, "name": "Mine"}))
    assert (named["workout"]["name"], named["source_name"], named["edit"]["name"]) == (
        "Mine", "Made-up title", "Mine")
    cleared = body(api.put(f"{path}/edit", empty))
    assert (cleared["workout"]["name"], cleared["source_name"]) == ("Made-up title", "Made-up title")


@pytest.mark.django_db
def test_what_an_empty_rating_means(api: ApiClient, owner: Athlete) -> None:
    """Page fixes, S3: the words of the edit form, held to what the load does. Without a file: his rating,
    else the list's, else the time, for any sport. With a file: only a strength session's load comes from it,
    else from the time alone."""
    def method(pk: int, rpe: float | None) -> tuple[str, float | None]:
        edit = {"name": "", "sport_override": None, "rpe": rpe}
        found = body(api.put(f"workouts/{pk}/edit", edit))
        return found["load_method"], found["as_recorded"]["perceived_exertion"]

    source, _ = SourceConnection.objects.of(owner).get_or_create(
        athlete=owner, kind=ConnectionKind.MADE_UP.value)
    made = []
    with transaction.atomic():
        locks.lock_athlete(owner.pk)
        for n, rating in enumerate((7.0, None)):
            made.append(entered.create(source, f"hand-{n}", "", entered.EnteredWorkout(
                start=T0 + days(20 + n), family="run", sport="Run", indoor=False, elapsed_s=3600.0,
                moving_s=3500.0, distance_m=10_000.0, climb_m=None, rating=rating)))
    rated, unrated = made
    assert method(rated.pk, None) == ("rpe", 7.0)  # empty: the list's rating
    assert method(rated.pk, 4.0) == ("rpe", 7.0)
    assert method(unrated.pk, None) == ("fallback", None)  # empty: no rating, the time alone
    assert method(unrated.pk, 4.0) == ("rpe", None)
    lifting, riding = stored(owner, strength(T0), ride(T0 + days(1)))[:2]  # the two above come after them
    assert method(lifting.pk, None) == ("fallback", None)
    assert method(lifting.pk, 8.0) == ("rpe", None)
    assert method(riding.pk, None) == method(riding.pk, 8.0) != ("rpe", None)


@pytest.mark.django_db
@pytest.mark.parametrize(("sent", "where", "rule"), [
    ({"rpe": 0}, "rpe", "greater_than"),
    ({"rpe": 10.5}, "rpe", "less_than_equal"),
    # A JSON number only (strict): never a text or a boolean read as a number.
    ({"rpe": "seven"}, "rpe", "float_type"),
    ({"rpe": "7"}, "rpe", "float_type"),
    ({"rpe": True}, "rpe", "float_type"),
    ({"name": "n" * (WORKOUT_NAME_MAX + 1)}, "name", "string_too_long"),
    # One line of text (review of 7b, S5): no control character (C0, DEL, C1), no line or paragraph
    # separator, no bidi control (marks, embeddings, overrides, isolates), anywhere, ends included.
    ({"name": "two\nlines"}, "name", "string_pattern_mismatch"),
    ({"name": "Hill repeats\n"}, "name", "string_pattern_mismatch"),
    ({"name": "a\tb"}, "name", "string_pattern_mismatch"),
    ({"name": "a\x00b"}, "name", "string_pattern_mismatch"),
    ({"name": "a\x7fb"}, "name", "string_pattern_mismatch"),
    ({"name": "a\x85b"}, "name", "string_pattern_mismatch"),
    ({"name": f"a{chr(0x2028)}b"}, "name", "string_pattern_mismatch"),
    ({"name": f"a{chr(0x2029)}"}, "name", "string_pattern_mismatch"),
    ({"name": f"{chr(0x202E)}stnemelpmi"}, "name", "string_pattern_mismatch"),
    ({"name": f"a{chr(0x202A)}b"}, "name", "string_pattern_mismatch"),
    ({"name": f"a{chr(0x2066)}b{chr(0x2069)}"}, "name", "string_pattern_mismatch"),
    ({"name": f"a{chr(0x200F)}b"}, "name", "string_pattern_mismatch"),
    ({"name": f"a{chr(0x061C)}b"}, "name", "string_pattern_mismatch"),
    ({"name": 42}, "name", "string_type"),
    ({"sport_override": "rowing"}, "sport_override", "enum"),
])
def test_a_refused_edit_stores_nothing(api: ApiClient, owner: Athlete, sent: dict[str, Any], where: str,
                                       rule: str) -> None:
    (activity,) = stored(owner, ride(T0))
    whole = {"name": "Before", "sport_override": None, "rpe": 5.0}
    body(api.put(f"workouts/{activity.pk}/edit", whole))
    detail = refused(api.put(f"workouts/{activity.pk}/edit", {**whole, **sent}), "invalid_request")
    assert detail == [{"loc": ["body", where], "type": rule}]
    assert edit_of(owner, activity) == ("Before", "", 5.0)


@pytest.mark.django_db
def test_an_edit_must_be_whole_finite_and_nothing_else(api: ApiClient, owner: Athlete,
                                                       caplog: pytest.LogCaptureFixture) -> None:
    (activity,) = stored(owner, ride(T0))
    path = f"workouts/{activity.pk}/edit"
    missing = refused(api.put(path, {"name": "x", "sport_override": None}), "invalid_request")
    assert missing == [{"loc": ["body", "rpe"], "type": "missing"}]
    extra = refused(api.put(path, {"name": "x", "sport_override": None, "rpe": None, "MARKER-FIELD": 1}),
                    "invalid_request")
    assert [item["type"] for item in extra] == ["extra_forbidden"]  # the client's field name is left out
    endless = refused(api.call("put", path, raw='{"name": "x", "sport_override": null, "rpe": 1e999}'),
                      "invalid_request")
    assert endless == [{"loc": ["body", "rpe"], "type": "finite_number"}]
    # A lone surrogate (half of a character, as JSON can write it): refused, not stored.
    lone = '{"name": "a' + "\\" + 'ud800b", "sport_override": null, "rpe": null}'
    answer = api.call("put", path, raw=lone)
    assert answer.status_code in (400, 422)
    marker = "MARKER-NAME-q9 " * 30  # too long: refused, and never echoed or logged
    answer = api.put(path, {"name": marker, "sport_override": None, "rpe": None})
    assert answer.status_code == 422
    assert "MARKER" not in answer.content.decode()
    assert "MARKER" not in caplog.text
    assert edit_of(owner, activity) is None


@pytest.mark.django_db
def test_another_athletes_workout_is_never_edited(api: ApiClient, owner: Athlete,
                                                  other_athlete: Athlete) -> None:
    store_and_process(other_athlete, run(T0))
    theirs = Activity.objects.of(other_athlete).get()
    sent = {"name": "Mine now", "sport_override": None, "rpe": None}
    for path in (f"workouts/{theirs.pk}/edit", "workouts/987654321/edit"):
        assert body(api.put(path, sent), 404) == {"code": "not_found"}
    assert not ActivityEdit.objects.filter(activity=theirs).exists()


@pytest.mark.django_db
def test_an_edit_the_engine_refuses_or_without_streams_stores_nothing(
        api: ApiClient, owner: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    from trailden_engine.errors import EngineError, ErrorCode, Stage

    (activity,) = stored(owner, ride(T0))
    path = f"workouts/{activity.pk}/edit"
    sent = {"name": "x", "sport_override": "strength", "rpe": None}

    def refuse(*args: object, **kwargs: object) -> None:
        raise EngineError(ErrorCode.INVALID_INPUT, Stage.LOAD)

    with monkeypatch.context() as patch:
        patch.setattr(processing, "rederive", refuse)  # inside save_edit's transaction: rolled back
        detail = refused(api.put(path, sent), "edit_refused")
    assert detail == [{"loc": ["body", "sport_override"], "type": "edit_refused"}]
    assert edit_of(owner, activity) is None
    files.absolute(activity.streams_path).unlink()
    assert body(api.put(path, sent), 409) == {"code": "streams_missing"}
    assert edit_of(owner, activity) is None


@pytest.mark.django_db
def test_the_other_refusals_of_an_edit(api: ApiClient, owner: Athlete, monkeypatch: pytest.MonkeyPatch,
                                       caplog: pytest.LogCaptureFixture) -> None:
    """A workout whose file's row is gone: ``409 no_source`` (was a 500). Streams that can't be read: 409
    with that code. Any other storage failure is the server's: a 500, logged with its fixed code only.
    Nothing is stored in any of them."""
    (activity,) = stored(owner, ride(T0))
    path = f"workouts/{activity.pk}/edit"
    sent = {"name": "x", "sport_override": "other", "rpe": None}

    def fails(code: str) -> Any:
        def read(*args: object, **kwargs: object) -> None:
            raise files.StorageError(code)
        return read

    for code, status, answered in (("streams_unreadable", 409, "streams_unreadable"),
                                   ("storage_failed", 500, "internal_error"),
                                   ("data_dir_missing", 500, "internal_error")):
        caplog.clear()
        with monkeypatch.context() as patch:
            patch.setattr(streams, "read", fails(code))
            assert body(api.put(path, sent), status) == {"code": answered}, code
        assert edit_of(owner, activity) is None
        if status == 500:
            assert f"api: set_workout_edit failed (storage: {code})" in caplog.text
    ActivitySource.objects.of(owner).filter(activity=activity).delete()
    assert body(api.put(path, sent), 409) == {"code": "no_source"}
    assert edit_of(owner, activity) is None


def snapshot(owner: Athlete, activity: Activity) -> dict[str, Any]:
    """When each derived row of the workout was last written, the marks, and the jobs that wait."""
    def written(rows: Any) -> Any:
        return rows.of(owner).filter(activity=activity).values_list("computed_at", flat=True).first()

    return {
        "curves": written(ActivityCurves.objects), "load": written(ActivityLoad.objects),
        "efforts": written(BestEffort.objects), "route": written(ActivityRoute.objects),
        "marks": (RecordsRecomputeMark.objects.of(owner).exists(),
                  FitnessRecomputeMark.objects.of(owner).exists(),
                  LoadRecomputeMark.objects.of(owner).exists()),
        "jobs": queued(),
    }


@pytest.mark.django_db
def test_a_new_name_alone_writes_the_name_only(api: ApiClient, owner: Athlete) -> None:
    """Review of 7b, S1: with the sport and the RPE as stored, an edit writes the name and nothing else: no
    rederive (no row written again), no mark, no job, so no "updating" either; and no read of the streams, so
    it works without them. The same edit again writes nothing at all."""
    (activity,) = stored(owner, ride(T0))
    path = f"workouts/{activity.pk}/edit"
    body(api.put(path, {"name": "", "sport_override": None, "rpe": 6.0}))  # an RPE: worked out again
    run_jobs()  # the worker: nothing waits
    before = snapshot(owner, activity)
    assert (before["marks"], before["jobs"]) == ((False, False, False), [])
    files.absolute(activity.streams_path).unlink()  # a rename never reads them
    found = body(api.put(path, {"name": "Hill repeats", "sport_override": None, "rpe": 6.0}))
    assert edit_of(owner, activity) == ("Hill repeats", "", 6.0)
    assert (found["workout"]["name"], found["edit"]["name"], found["records_pending"]) == (
        "Hill repeats", "Hill repeats", False)
    assert snapshot(owner, activity) == before
    assert body(api.get("freshness"))["pending"] is False
    written = ActivityEdit.objects.of(owner).get(activity=activity).updated_at
    body(api.put(path, {"name": "Hill repeats", "sport_override": None, "rpe": 6.0}))  # asked twice
    assert snapshot(owner, activity) == before
    assert ActivityEdit.objects.of(owner).get(activity=activity).updated_at == written
    # A workout without an edit row: a name alone makes the row with that name, and nothing else.
    store_and_process(owner, run(T0 + days(1)))
    other = Activity.objects.of(owner).exclude(pk=activity.pk).get()
    untouched = snapshot(owner, other)
    body(api.put(f"workouts/{other.pk}/edit", {"name": "Easy", "sport_override": None, "rpe": None}))
    assert edit_of(owner, other) == ("Easy", "", None)
    assert snapshot(owner, other) == untouched
    # The RPE changed without the streams: refused, and nothing stored (the name stays as it was).
    assert body(api.put(path, {"name": "Tempo", "sport_override": None, "rpe": 7.0}), 409) == {
        "code": "streams_missing"}
    assert edit_of(owner, activity) == ("Hill repeats", "", 6.0)


@pytest.mark.django_db
def test_the_same_edit_twice_works_nothing_out_again(api: ApiClient, owner: Athlete) -> None:
    """``PUT`` replaces the edit: the second of two equal edits writes nothing and queues nothing."""
    (activity,) = stored(owner, ride(T0))
    path = f"workouts/{activity.pk}/edit"
    sent = {"name": "Not a ride", "sport_override": "other", "rpe": 6.0}
    body(api.put(path, sent))
    assert snapshot(owner, activity)["jobs"] != []  # the first: the records and fitness jobs
    run_jobs()
    before = snapshot(owner, activity)
    again = body(api.put(path, sent))
    assert snapshot(owner, activity) == before
    assert (again["edit"]["sport_override"], again["records_pending"]) == ("other", False)


def test_the_name_refuses_exactly_cc_zl_zp_and_the_bidi_controls() -> None:
    """Review of 7b, S5: the characters the pattern refuses, derived from ``unicodedata``, and held to the
    pattern as pydantic runs it (its own regex engine, as the schema's) over every code point (surrogates
    aside: no text holds one). The bidi controls (Unicode's Bidi_Control, which ``unicodedata`` doesn't hold):
    every character of an explicit bidi class (embeddings, overrides, isolates and their ends) and UAX #9's
    three implicit marks, by name. The rest of Cf passes: a joined emoji's joiner, a flag's tags."""
    explicit = {"LRE", "RLE", "PDF", "LRO", "RLO", "LRI", "RLI", "FSI", "PDI"}
    implicit = {unicodedata.lookup(name) for name in ("LEFT-TO-RIGHT MARK", "RIGHT-TO-LEFT MARK",
                                                       "ARABIC LETTER MARK")}

    def derived(char: str) -> bool:
        return (unicodedata.category(char) in ("Cc", "Zl", "Zp")
                or unicodedata.bidirectional(char) in explicit or char in implicit)

    line: TypeAdapter[str] = TypeAdapter(Annotated[str, Field(pattern=WORKOUT_NAME_PATTERN)])

    def refused(char: str) -> bool:
        try:
            line.validate_python(char)
        except ValidationError:
            return True
        return False

    codes = [code for code in range(0x110000) if not 0xD800 <= code <= 0xDFFF]
    differ = [hex(code) for code in codes if refused(chr(code)) != derived(chr(code))]
    assert differ == []
    explicit_codes = [hex(code) for code in codes if unicodedata.bidirectional(chr(code)) in explicit]
    assert explicit_codes == ["0x202a", "0x202b", "0x202c", "0x202d", "0x202e", "0x2066", "0x2067", "0x2068",
                              "0x2069"]
    assert re.fullmatch(WORKOUT_NAME_PATTERN, "a\n") is None  # as pydantic: no line end before the end
    assert WORKOUT_NAME_PATTERN.isascii()  # the contract's pattern holds no invisible character itself


@pytest.mark.django_db
def test_half_an_emoji_is_refused_not_stored(api: ApiClient, owner: Athlete) -> None:
    """A browser can send one (a text cut in the middle of an emoji); PostgreSQL can't store it."""
    (activity,) = stored(owner, ride(T0))
    sent = {"name": "Run \ud83c", "sport_override": None, "rpe": None}
    reply = api.put(f"workouts/{activity.pk}/edit", sent)
    assert reply.status_code in (400, 422)
    assert edit_of(owner, activity) is None


@pytest.mark.django_db
@pytest.mark.parametrize(("typed", "kept"), [
    ("  Hill repeats  ", "Hill repeats"),  # white space at the ends: gone
    ("   ", ""),  # nothing shows: no name
    (chr(0x200B), ""),  # a zero-width space alone
    (f" {chr(0x200B)} {chr(0xFE0F)} {chr(0x3164)} ", ""),  # invisible things only
    (f"Pair {chr(0x1F469)}{chr(0x200D)}{chr(0x1F4BB)} coding",  # a joined emoji: its joiner stays
     f"Pair {chr(0x1F469)}{chr(0x200D)}{chr(0x1F4BB)} coding"),
    (f"Climb {chr(0x1F3F4)}{''.join(chr(0xE0000 + ord(c)) for c in 'gbsct')}{chr(0xE007F)}",  # a flag
     f"Climb {chr(0x1F3F4)}{''.join(chr(0xE0000 + ord(c)) for c in 'gbsct')}{chr(0xE007F)}"),
    ("Très   facile", "Très   facile"),  # inside: as typed
])
def test_a_name_is_stored_without_its_invisible_ends(api: ApiClient, owner: Athlete, typed: str,
                                                     kept: str) -> None:
    (activity,) = stored(owner, ride(T0))
    sent = {"name": typed, "sport_override": None, "rpe": None}
    found = body(api.put(f"workouts/{activity.pk}/edit", sent))
    stored_name = edit_of(owner, activity)
    assert (stored_name[0] if stored_name else "", found["edit"]["name"], found["workout"]["name"]) == (
        kept, kept, kept)


def holding_the_lock(athlete: Athlete) -> psycopg.Connection[Any]:
    """A second connection to the tests' database that holds the athlete's lock until it rolls back: a
    recompute at work. Only in a test whose transactions commit (``transaction=True``): in a test's one
    transaction, its own writes hold the lock to the end and the holder would wait for it forever."""
    assert 0 < athlete.pk < 2**31  # the lock's second key is the id itself
    database = connection.settings_dict
    holder = psycopg.connect(dbname=database["NAME"], host=database["HOST"], user=database["USER"])
    holder.execute("SELECT set_config('lock_timeout', '5s', false)")  # never a test that hangs
    holder.execute("SELECT pg_advisory_xact_lock(%s::integer, %s::integer)", [locks.ATHLETE_LOCK, athlete.pk])
    return holder


@pytest.mark.django_db(transaction=True)
def test_an_edit_waits_a_few_seconds_for_the_athletes_lock_then_says_busy(
        api: ApiClient, owner: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of 7b, S3: a recompute holds the athlete's lock for its whole run. The edit waits at most
    ``EDIT_LOCK_WAIT_S`` (shortened here), then answers ``409 busy`` with nothing stored. Once the lock is
    free the same edit is stored."""
    (activity,) = stored(owner, ride(T0))
    path = f"workouts/{activity.pk}/edit"
    sent = {"name": "x", "sport_override": "other", "rpe": None}
    monkeypatch.setattr(processing, "EDIT_LOCK_WAIT_S", 0.3)
    try:
        holder = holding_the_lock(owner)
        try:
            started = time.monotonic()
            answer = api.put(path, sent)
            waited = time.monotonic() - started
        finally:
            holder.rollback()  # the "recompute" ends: its lock is free
            holder.close()
        assert body(answer, 409) == {"code": "busy"}
        assert 0.3 <= waited < 3.0
        assert edit_of(owner, activity) is None
        assert body(api.put(path, sent))["edit"]["sport_override"] == "other"
        assert edit_of(owner, activity) == ("x", "other", None)
    finally:
        # The edit's jobs were committed: Procrastinate's tables are not Django's to flush after the test.
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")


@pytest.mark.django_db(transaction=True)
def test_a_busy_lock_leaves_the_transaction_usable(owner: Athlete) -> None:
    """``AthleteBusy`` rolls back to the wait's own savepoint: the caller's transaction goes on."""
    holder = holding_the_lock(owner)
    try:
        with transaction.atomic():
            with pytest.raises(locks.AthleteBusy):
                locks.lock_athlete(owner.pk, wait_s=0.2)
            assert Activity.objects.of(owner).count() == 0  # the transaction still answers
    finally:
        holder.rollback()
        holder.close()


@pytest.mark.django_db
def test_a_bounded_wait_leaves_the_lock_timeout_as_it_was(owner: Athlete) -> None:
    """The wait is the lock statement's only: once the lock is held, the transaction's ``lock_timeout`` is
    what it was, so nothing later in it (a row lock) times out."""
    def timeout() -> Any:
        with connection.cursor() as cursor:
            cursor.execute("SHOW lock_timeout")
            return cursor.fetchone()

    with transaction.atomic():
        before = timeout()
        locks.lock_athlete(owner.pk, wait_s=0.5)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                           "AND pid = pg_backend_pid() AND classid = %s AND objid = %s",
                           [locks.ATHLETE_LOCK, owner.pk])
            held = cursor.fetchone()
        assert (held, timeout()) == ((1,), before)
    assert before == ("0",)
    with pytest.raises(ValueError, match="above 0"), transaction.atomic():
        locks.lock_athlete(owner.pk, wait_s=0)


@pytest.mark.django_db
def test_an_edit_reads_the_workout_after_taking_the_lock(api: ApiClient, owner: Athlete,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of 7b, S4: the workout is looked up once the athlete's lock is held, so a change committed by
    whoever held it (a recompute that read the file again) is what the edit works out from. Planted: the row
    changes the moment the lock is taken."""
    (activity,) = stored(owner, ride(T0))
    real = locks.lock_athlete

    def taken(athlete_id: int, **kwargs: Any) -> None:
        real(athlete_id, **kwargs)
        Activity.objects.of(owner).filter(pk=activity.pk).update(indoor=True)

    monkeypatch.setattr(locks, "lock_athlete", taken)
    body(api.put(f"workouts/{activity.pk}/edit", {"name": "", "sport_override": None, "rpe": 6.0}))
    made = ActivityRoute.objects.of(owner).filter(activity=activity).values_list("indoor", flat=True).first()
    assert made is True  # worked out from the row as it was once the lock was held
