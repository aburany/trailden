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
from typing import Any

import pytest
from api_helpers import ApiClient
from django.db import connection
from django.test.utils import CaptureQueriesContext
from training_helpers import (
    T0,
    car_run,
    days,
    fresh_route,
    pool_swim,
    ride,
    run,
    store_and_process,
    strength,
    trainer_ride,
    virtual_ride,
)

from trailden_engine.display import KIND_CUT, KIND_ROUTE
from trailden_engine.version import ENGINE_VERSION
from trailden_web.api.schemas import RPE_MAX, WORKOUT_NAME_MAX
from trailden_web.api.workout import CHART_POINTS_MAX, GRID_MAX_S, ID_MAX, unit_of
from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, display_read, files, processing, thresholds
from trailden_web.training.madeup import FIRST_THRESHOLDS
from trailden_web.training.models import (
    Activity,
    ActivityEdit,
    ActivityLoad,
    ActivityRoute,
    BestEffort,
    RecordsRecomputeMark,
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
    assert set(found) == {"workout", "edit", "as_recorded", "avg_heart_rate", "avg_power", "load_method",
                          "load_confidence", "outdated", "records", "records_pending", "records_outdated"}
    # The workout as the list shows it (the 7a shape, the cleaned numbers).
    listed = activities_read.detail(owner, second.pk)
    assert listed is not None
    assert found["workout"]["id"] == second.pk
    assert found["workout"]["sport"] == "ride"
    assert found["workout"]["pending"] is False
    assert found["workout"]["distance_m"] == listed.workout.distance_m
    assert found["workout"]["moving_s"] == listed.workout.moving_s
    assert found["edit"] == {"name": "", "sport_override": None, "rpe": None}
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
        assert set(badge) == {"effort", "year", "rank_at_time", "rank_now", "value", "unit"}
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
    # chart reader's activity (and the streams file).
    assert count == 6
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
    found = body(api.get(f"workouts/{car.pk}/route"))
    keys = set(found)  # a local: an assert that named the answer would print its points
    assert keys == ROUTE_KEYS
    assert (found["state"], found["outdated"], found["indoor"]) == ("route", False, False)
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
        assert (none["state"], none["indoor"], none["box"], none["segments"]) == (
            "none", activity.indoor, None, [])


@pytest.mark.django_db
def test_a_route_not_worked_out_yet_is_pending_and_an_old_one_outdated(api: ApiClient,
                                                                       owner: Athlete) -> None:
    (activity,) = stored(owner, run(T0))
    ActivityRoute.objects.of(owner).update(settings_version="old settings")
    old = body(api.get(f"workouts/{activity.pk}/route"))
    kept = (old["state"], old["outdated"], len(old["segments"]) > 0)
    assert kept == ("route", True, True)
    ActivityRoute.objects.of(owner).delete()
    pending = body(api.get(f"workouts/{activity.pk}/route"))
    assert pending == {"state": "pending", "outdated": False, "indoor": None, "box": None, "segments": []}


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
    # A window that holds no second, or ends after the workout (601 seconds): refused by the endpoint.
    for params in ({"first_s": 10, "last_s": 10}, {"first_s": 20, "last_s": 10}, {"last_s": 602},
                   {"first_s": 700}):
        detail = refused(api.get(path, **params), "window_refused")
        assert detail == [{"loc": ["query", "last_s"], "type": "window_refused"}], params
    assert body(api.get(path, last_s=601))["chart"]["last_s"] == 601  # to the end, exactly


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
@pytest.mark.parametrize(("sent", "where", "rule"), [
    ({"rpe": 0}, "rpe", "greater_than"),
    ({"rpe": 10.5}, "rpe", "less_than_equal"),
    ({"rpe": "seven"}, "rpe", "float_parsing"),
    ({"name": "n" * (WORKOUT_NAME_MAX + 1)}, "name", "string_too_long"),
    ({"name": "two\nlines"}, "name", "string_pattern_mismatch"),
    ({"name": "a\x00b"}, "name", "string_pattern_mismatch"),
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
