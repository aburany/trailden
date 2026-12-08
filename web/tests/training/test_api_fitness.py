"""``GET fitness`` and ``GET fitness/day`` (step 7c): the form chart's numbers through the API, one day of
them explained, every parameter bounded, ``pending`` and ``outdated`` said, and no day sent in a log or an
error. The season is ``training_helpers.fitness_season`` (planted rows, the real recompute). Every value is
made up.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_helpers import API, ApiClient
from django.db import connection
from django.test.utils import CaptureQueriesContext
from training_helpers import FITNESS_SEASON_LAST, FITNESS_SEASON_START, fitness_season, plant_loads

from trailden_engine.fitness import KEY_FATIGUE, KEY_FITNESS, KEY_FORM
from trailden_web.api.fitness import RANGE_DAYS_MAX, SHARES_DEFAULT, SHARES_MAX
from trailden_web.api.schemas import FitnessScope, Sport, UsualReason
from trailden_web.core.models import Athlete
from trailden_web.training import fitness_read
from trailden_web.training.models import FitnessRecomputeMark, MetricSnapshot

D0 = FITNESS_SEASON_START
TODAY = 200


def day(n: int) -> date:
    return D0 + timedelta(days=n)


def text(n: int) -> str:
    return day(n).isoformat()


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, (answer.status_code, answer.content[:300])
    assert answer["Content-Type"] == "application/json; charset=utf-8"
    assert answer["Cache-Control"] == "no-store"
    return json.loads(answer.content)


def refused(answer: Any, code: str, *loc: str) -> None:
    found = body(answer, 422)
    assert found["code"] in (code, "invalid_request"), found
    assert [list(item["loc"]) for item in found["detail"]] == [["query", *loc]], found
    assert found["detail"][0]["type"] == code, found


@pytest.fixture
def planted(owner: Athlete, clock_at: Callable[[datetime], None]) -> dict[int, tuple[str, float]]:
    found = plant_loads(owner, D0, fitness_season())
    clock_at(datetime.combine(day(TODAY), datetime.min.time(), UTC).replace(hour=12))  # noon UTC: day 200
    return found


def test_the_scopes_are_all_and_every_sport() -> None:
    assert [scope.value for scope in FitnessScope] == ["all", *(f"sport:{sport.value}" for sport in Sport)]


@pytest.mark.django_db
def test_the_chart_is_the_readers(api: ApiClient, owner: Athlete,
                                  planted: dict[int, tuple[str, float]]) -> None:
    for scope in ("sport:run", "all", "sport:strength"):
        found = body(api.get("fitness", first=text(0), last=text(TODAY), scope=scope))
        reader = fitness_read.chart(owner, day(0), day(TODAY), [scope], today=day(TODAY))
        line = reader.lines[0]
        assert found["scope"] == scope
        assert found["form_unit"] == ("points" if scope == "all" else "percent")
        assert (found["first"], found["last"], found["today"]) == (text(0), text(TODAY), text(TODAY))
        assert found["days"] == [d.isoformat() for d in reader.days]
        for key in ("load", "fitness", "fatigue", "form", "form_reason"):
            assert found[key] == list(getattr(line, key)), (scope, key)
        assert found["settled_from"] == {key: None if value is None else value.isoformat()
                                         for key, value in line.settled_from.items()}
        assert found["usual"] == (None if line.usual is None else list(line.usual))
        assert found["usual_reason"] == (None if line.usual_reason is None else list(line.usual_reason))
        assert found["scopes"] == ["all", "sport:ride", "sport:run", "sport:strength", "sport:swim"]
        assert (found["pending"], found["outdated"]) == (False, False)
    run = body(api.get("fitness", first=text(150), last=text(150), scope="sport:run"))
    assert run["days"] == [text(150)]
    assert run["usual"][0] == pytest.approx(-30.0, abs=10.0)  # a run next to as much riding: below zero
    classic = body(api.get("fitness", first=text(0), last=text(TODAY)))  # the scope defaults to all
    assert (classic["scope"], classic["usual"], classic["usual_reason"]) == ("all", None, None)


@pytest.mark.django_db
def test_today_is_the_athletes_from_the_one_clock(api: ApiClient, owner: Athlete,
                                                   planted: dict[int, tuple[str, float]],
                                                   clock_at: Callable[[datetime], None]) -> None:
    clock_at(datetime.combine(day(180), datetime.min.time(), UTC).replace(hour=12))
    found = body(api.get("fitness", first=text(170), last=text(TODAY), scope="sport:run"))
    assert found["today"] == text(180)
    assert found["days"][-1] == text(180)  # rest days up to today, none after it
    # 23:30 UTC is already the next day in Budapest (the home zone): today follows the athlete's zone.
    clock_at(datetime.combine(day(180), datetime.min.time(), UTC).replace(hour=23, minute=30))
    assert body(api.get("fitness", first=text(170), last=text(TODAY)))["today"] == text(181)


@pytest.mark.django_db
def test_every_parameter_is_bounded_and_no_value_comes_back(api: ApiClient, owner: Athlete,
                                                           caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    good = {"first": "2026-01-05", "last": "2026-03-05"}
    for field in ("first", "last"):
        for wrong in ("2026-1-5", "MARKER-2026-03-02", "2026-13-01", "2026-03-32", "", "20260305"):
            refused(api.get("fitness", **{**good, field: wrong}), "string_pattern_mismatch", field)
        for wrong in ("2026-02-30", "1899-12-31", "9999-01-01"):  # the shape of a day, not a day of the years
            refused(api.get("fitness", **{**good, field: wrong}), "day_refused", field)
        refused(api.get("fitness", **{key: value for key, value in good.items() if key != field}), "missing",
                field)
    refused(api.get("fitness", first="2026-03-05", last="2026-03-04"), "range_refused", "last")
    longest = date(2026, 1, 5) + timedelta(days=RANGE_DAYS_MAX - 1)
    assert body(api.get("fitness", first="2026-01-05", last=longest.isoformat()))["days"] == []
    refused(api.get("fitness", first="2026-01-04", last=longest.isoformat()), "range_refused", "first")
    refused(api.get("fitness", **good, scope="sport:flying"), "enum", "scope")
    refused(api.get("fitness", **good, scope="run"), "enum", "scope")
    # One day explained.
    refused(api.get("fitness/day"), "missing", "day")
    refused(api.get("fitness/day", day="2026-02-29"), "day_refused", "day")  # 2026 is no leap year
    refused(api.get("fitness/day", day="MARKER"), "string_pattern_mismatch", "day")
    for limit in (0, SHARES_MAX + 1, "x"):
        answer = api.get("fitness/day", day="2026-03-05", limit=limit)
        assert body(answer, 422)["detail"][0]["loc"] == ["query", "limit"]
    assert body(api.get("fitness/day", day="2026-03-05", limit=SHARES_MAX))["load"] is None
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for sent in ("MARKER", "2026-", "1899", "9999", "flying"):
        assert sent not in logged


@pytest.mark.django_db
def test_a_day_explained_adds_up_and_links_its_workouts(api: ApiClient, owner: Athlete,
                                                       planted: dict[int, tuple[str, float]]) -> None:
    for n in (150, 190):  # a stored day, a rest day
        found = body(api.get("fitness/day", day=text(n), scope="sport:run"))
        chart = body(api.get("fitness", first=text(n - 1), last=text(n), scope="sport:run"))
        assert (found["day"], found["scope"], found["form_unit"], found["today"]) == (
            text(n), "sport:run", "percent", text(TODAY))
        assert found["stored"] is (n <= FITNESS_SEASON_LAST)
        assert found["load"]["value"] == chart["load"][1]
        for key in (KEY_FITNESS, KEY_FATIGUE):
            number = found[key]
            assert number["value"] == chart[key][1]
            assert number["previous"] == chart[key][0]
            assert number["settled"] is True
            assert number["explain_en"]
            by = number["by"]
            assert len(by["workouts"]) == SHARES_DEFAULT
            assert by["others"] > 0
            listed = [w["share"] for w in by["workouts"]]
            assert listed == sorted(listed, reverse=True)
            assert min(listed) >= by["others_share"] / by["others"]  # every one left out adds less
            total = by["carried"] + math.fsum(listed) + by["others_share"]
            assert total == pytest.approx(by["value"], abs=1e-9)
            assert by["value"] == pytest.approx(number["value"], abs=1e-9)
            for w in by["workouts"]:
                assert planted[w["workout_id"]] == (w["sport"], w["load_points"])
                assert date.fromisoformat(w["day"]) == day(n) - timedelta(days=w["days_ago"])
        form = found["form"]
        assert (form["value"], form["settled"], form["reason"]) == (chart["form"][1], True, None)
        assert form["made_from_day"] == text(n - 1)  # the day before's fitness and fatigue
        assert (form["fitness"], form["fatigue"]) == (chart["fitness"][0], chart["fatigue"][0])
        assert form["fitness"] is not None
        assert form["fatigue"] is not None
        made = (form["fitness"] - form["fatigue"]) / form["fitness"] * 100
        assert form["value"] == pytest.approx(made, abs=1e-9)
        usual = found["usual"]
        assert (usual["value"], usual["reason"]) == (chart["usual"][1], None)
        assert usual["fitness"] == form["fitness"]
        assert usual["value"] == (usual["fitness"] - usual["slow_fatigue"]) / usual["fitness"] * 100.0
    everything = body(api.get("fitness/day", day=text(150), limit=SHARES_MAX))
    assert everything["usual"] is None  # the classic number: always 0, the zero line
    assert everything["form_unit"] == "points"
    assert len(everything["fitness"]["by"]["workouts"]) == SHARES_MAX
    assert {w["weight"] for w in everything["fitness"]["by"]["workouts"]} == {1.0}


@pytest.mark.django_db
def test_a_day_without_numbers_or_without_a_form(api: ApiClient, owner: Athlete,
                                                planted: dict[int, tuple[str, float]]) -> None:
    for n in (-1, TODAY + 1):  # before the first workout, after today
        found = body(api.get("fitness/day", day=text(n), scope="sport:run"))
        keys = ("stored", "load", "fitness", "fatigue", "form", "usual")
        assert {key: found[key] for key in keys} == dict.fromkeys(keys)
    early = body(api.get("fitness/day", day=text(20), scope="sport:run"))
    assert (early["usual"]["value"], early["usual"]["reason"]) == (None, UsualReason.NOT_SETTLED.value)
    assert early["form"]["settled"] is False
    strength = body(api.get("fitness/day", day=text(150), scope="sport:strength"))
    assert (strength["form"]["value"], strength["form"]["reason"]) == (None, "not_enough_fitness")
    assert strength["usual"]["reason"] == "not_enough_fitness"
    assert "No form is shown" in strength["fitness"]["explain_en"]  # the engine's own sentence says why


@pytest.mark.django_db
def test_pending_and_outdated_are_said(api: ApiClient, owner: Athlete,
                                       planted: dict[int, tuple[str, float]]) -> None:
    FitnessRecomputeMark.objects.create(athlete=owner, since=day(10))
    for path, params in (("fitness", {"first": text(140), "last": text(150)}),
                         ("fitness/day", {"day": text(150)})):
        assert body(api.get(path, **params))["pending"] is True
    FitnessRecomputeMark.objects.of(owner).delete()
    MetricSnapshot.objects.of(owner).update(model_version="older")
    chart = body(api.get("fitness", first=text(140), last=text(150), scope="sport:run"))
    assert (chart["pending"], chart["outdated"]) == (False, True)
    assert set(chart["usual_reason"]) == {"outdated"}
    assert set(chart["usual"]) == {None}
    assert body(api.get("fitness/day", day=text(150), scope="sport:run"))["outdated"] is True


@pytest.mark.django_db
def test_another_athletes_rows_never_show(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    theirs = plant_loads(other_athlete, D0, fitness_season())
    chart = body(api.get("fitness", first=text(0), last=text(TODAY), scope="sport:run"))
    assert (chart["days"], chart["scopes"]) == ([], [])
    found = body(api.get("fitness/day", day=text(150), scope="sport:run"))
    assert found["fitness"] is None
    mine = plant_loads(owner, D0, [(140, "run", 40.0)])
    found = body(api.get("fitness/day", day=text(150), scope="sport:run"))
    ids = {w["workout_id"] for w in found["fitness"]["by"]["workouts"]}
    assert ids == set(mine)
    assert not ids & set(theirs)


@pytest.mark.django_db
def test_the_queries_of_each(api: ApiClient, owner: Athlete, planted: dict[int, tuple[str, float]]) -> None:
    """The chart: the login's, the home zone (today), the reader's (``test_training_fitness_usual``). The day:
    ``series``, the chart of that day, the loads once for both contributions."""
    api.token()
    for path, params, most in (("fitness", {"first": text(0), "last": text(TODAY), "scope": "sport:run"}, 10),
                               ("fitness/day", {"day": text(150), "scope": "sport:run"}, 18)):
        with CaptureQueriesContext(connection) as context:
            assert api.get(path, **params).status_code == 200
        assert len(context.captured_queries) <= most, (path, len(context.captured_queries))


def test_the_endpoints_are_in_the_contract() -> None:
    contract = json.loads((Path(__file__).parents[2] / "openapi.json").read_text())
    for path, operation in (("fitness", "fitness_chart"), ("fitness/day", "fitness_day")):
        assert contract["paths"][API + path]["get"]["operationId"] == operation
    schemas = contract["components"]["schemas"]
    assert schemas["FitnessScope"]["enum"] == [scope.value for scope in FitnessScope]
    assert schemas["UsualReason"]["enum"] == list(fitness_read.USUAL_REASONS)
    assert KEY_FORM in schemas["FitnessChart"]["properties"]
