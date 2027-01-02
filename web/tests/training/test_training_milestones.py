"""Milestones, Eddington numbers and best months on read (``records_read.milestones`` and
``milestones_since``) and ``GET records/milestones``: the engine's own answer over the full stored rows, "Not
training" out and entered by hand in, the athlete's own, bounded in queries, nothing written. The history is
planted (``training_helpers.plant_workouts``). Every value is made up.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_helpers import API, ApiClient
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_training_entered import hand_workout, make
from training_helpers import Planted, plant_workouts, run_jobs, stage_a_items

from trailden_engine.records import milestones_of
from trailden_engine.records.milestones import MEASURES, NAMED_GOALS
from trailden_web.api.schemas import MilestoneMeasure, MilestoneName
from trailden_web.core.models import Athlete
from trailden_web.training import processing, records_read
from trailden_web.training.days import home_zone_of
from trailden_web.training.models import Achievement, BestEffort, RecordsRecomputeMark

D0 = date(2025, 11, 3)  # a Monday
NOW = datetime(2026, 2, 10, 20, tzinfo=UTC)


def winter() -> list[Planted]:
    """Fourteen weeks: a swim of 2 km on Mondays and Thursdays, a hike of 1,200 m of climbing on every second
    Saturday, a ride on Wednesdays, strength on Fridays."""
    found: list[Planted] = []
    for week in range(14):
        found += [(7 * week, "swim", 40.0, 2000.0, 2700, 0.0),
                  (7 * week + 3, "swim", 40.0, 2000.0, 2700, 0.0),
                  (7 * week + 2, "ride", 80.0, 45_000.0 + 500 * week, 6000, 300.0),
                  (7 * week + 4, "strength", 20.0, None, 2400, 0.0)]
        if week % 2 == 0:
            found.append((7 * week + 5, "walk_hike", 90.0, 14_000.0, 15_000, 1200.0))
    return found


@pytest.fixture
def planted(owner: Athlete, clock_at: Callable[[datetime], None]) -> dict[int, tuple[int, str]]:
    found = plant_workouts(owner, D0, winter(), now=NOW)
    clock_at(NOW)
    return found


def answer(api: ApiClient) -> dict[str, Any]:
    reply = api.get("records/milestones")
    assert reply.status_code == 200, reply.status_code
    assert reply["Cache-Control"] == "no-store"
    found: dict[str, Any] = json.loads(reply.content)
    return found


def sport(found: dict[str, Any], name: str | None) -> dict[str, Any]:
    (one,) = [s for s in found["sports"] if s["sport"] == name]
    return dict(one)


def ladder(one: dict[str, Any], measure: str) -> dict[str, Any]:
    (found,) = [measured for measured in one["ladders"] if measured["measure"] == measure]
    return dict(found)


@pytest.mark.django_db
def test_the_reader_is_the_engines_over_the_full_stored_rows(owner: Athlete,
                                                             planted: dict[int, tuple[int, str]]) -> None:
    before = list(BestEffort.objects.of(owner).order_by("id").values())
    found = records_read.milestones(owner, now=NOW)
    assert found.milestones == milestones_of(stage_a_items(owner), home_zone_of(owner), NOW)
    assert found.freshness.up_to_date
    assert [s.scope for s in found.milestones.sports] == [
        "all", "sport:ride", "sport:swim", "sport:walk_hike", "sport:strength"]
    assert list(BestEffort.objects.of(owner).order_by("id").values()) == before


@pytest.mark.django_db
def test_the_api_says_the_steps_with_their_day_and_workout(api: ApiClient, owner: Athlete,
                                                           planted: dict[int, tuple[int, str]]) -> None:
    found = answer(api)
    assert (found["today"], found["pending"], found["outdated"]) == ("2026-02-10", False, False)
    swim = sport(found, "swim")
    # Two swims a week of 2 km: 10 km with the 5th (the third Monday), 25 km with the 13th, 50 with the 25th.
    distance = ladder(swim, "distance")
    assert [(s["goal"], s["day"]) for s in distance["steps"]] == [
        (goal, (D0 + timedelta(days=day)).isoformat())
        for goal, day in ((10_000, 14), (25_000, 42), (50_000, 84))]
    assert distance["total"] == 56_000.0
    assert distance["next"] == {"goal": 100_000, "name": None, "missing": 44_000.0}
    for one in found["sports"]:
        for measured in one["ladders"]:
            for step in measured["steps"]:
                day, family = planted[step["workout_id"]]
                assert (D0 + timedelta(days=day)).isoformat() == step["day"]
                assert one["sport"] in (None, family)
    # Seven hikes of 1,200 m: 8,400 m of climbing, and the next step has a name.
    climb = ladder(sport(found, "walk_hike"), "climb")
    assert [(s["goal"], s["name"]) for s in climb["steps"]] == [(1000, None), (2500, None), (5000, None)]
    assert climb["next"] == {"goal": 8849, "name": "everest", "missing": 449.0}
    assert swim["eddington"] == {"number": 20, "unit_m": 100, "days_missing": 21}
    assert sport(found, "strength")["eddington"] is None
    assert sport(found, "strength")["best"]["measure"] == "moving_time"
    assert swim["best"] == {
        "measure": "distance", "month": {"first_day": "2025-12-01", "value": 18_000.0},
        "year": {"first_day": "2025-01-01", "value": 34_000.0},
        "this_month": {"first_day": "2026-02-01", "value": 4000.0},
        "this_year": {"first_day": "2026-01-01", "value": 22_000.0}}
    everything = sport(found, None)
    assert [measured["measure"] for measured in everything["ladders"]] == ["workouts", "moving_time"]
    assert (everything["best"], everything["eddington"]) == (None, None)
    # The numbers are the page's totals.
    for name in ("swim", "ride", "walk_hike", "strength"):
        years = json.loads(api.get("totals", period="year", count=3, scope=f"sport:{name}").content)["totals"]
        one = sport(found, name)
        assert ladder(one, "workouts")["total"] == sum(t["workouts"] for t in years)
        if name != "strength":
            assert ladder(one, "distance")["total"] == sum(t["distance_m"] for t in years)
            assert one["best"]["year"]["value"] == max(t["distance_m"] for t in years)
            assert one["best"]["this_year"]["value"] == years[-1]["distance_m"]


@pytest.mark.django_db
def test_not_training_is_out_and_entered_by_hand_is_in(api: ApiClient, owner: Athlete,
                                                       planted: dict[int, tuple[int, str]]) -> None:
    first = min(pk for pk, (_, family) in planted.items() if family == "swim")
    assert processing.set_not_training(owner.pk, first, True)
    run_jobs()
    distance = ladder(sport(answer(api), "swim"), "distance")
    assert distance["total"] == 54_000.0
    assert distance["steps"][0]["day"] == (D0 + timedelta(days=17)).isoformat()  # a swim later: the Thursday
    (hand,) = make(owner, hand_workout(start=datetime(2025, 6, 1, 8, tzinfo=UTC), family="swim", sport="Swim",
                                       distance_m=12_000.0, climb_m=None))
    distance = ladder(sport(answer(api), "swim"), "distance")
    assert distance["total"] == 66_000.0
    assert distance["steps"][0] == {"goal": 10_000, "name": None, "day": "2025-06-01", "workout_id": hand.pk}


@pytest.mark.django_db
def test_the_steps_since_a_day_most_telling_first(owner: Athlete,
                                                  planted: dict[int, tuple[int, str]]) -> None:
    every = records_read.milestones_since(owner, date.min)
    counted = sum(len(measured.steps) for one in records_read.milestones(owner, now=NOW).milestones.sports
                  for measured in one.ladders)
    assert len(every) == counted > 15
    # On 26 January the 25th swim, which is also the swims' 50 km: the further up its ladder comes first.
    found = records_read.milestones_since(owner, date(2026, 1, 25))
    assert [(r.scope, r.measure, r.step.goal, r.step.day, r.name) for r in found] == [
        ("sport:swim", "distance", 50_000, date(2026, 1, 26), None),
        ("sport:swim", "workouts", 25, date(2026, 1, 26), None)]
    assert all(planted[r.activity_id][1] == "swim" for r in found)
    assert records_read.milestones_since(owner, date(2026, 2, 9)) == ()
    # A step with a name comes before any other, however far up the others are.
    plant_workouts(owner, date(2026, 2, 9), [(0, "walk_hike", 90.0, 14_000.0, 15_000, 1200.0),
                                             (0, "ride", 90.0, 2_000_000.0, 15_000, 300.0)], now=NOW)
    top = records_read.milestones_since(owner, date(2026, 2, 9))
    assert (top[0].scope, top[0].measure, top[0].name) == ("sport:walk_hike", "climb", "everest")
    assert (top[1].measure, top[1].step.goal) == ("distance", 2_500_000)


@pytest.mark.django_db
def test_the_queries_dont_grow_with_the_history(api: ApiClient, owner: Athlete,
                                                planted: dict[int, tuple[int, str]]) -> None:
    api.token()

    def counted() -> tuple[int, int, int]:
        counts = []
        for call in (lambda: api.get("records/milestones"), lambda: records_read.milestones(owner, now=NOW),
                     lambda: records_read.milestones_since(owner, D0)):
            with CaptureQueriesContext(connection) as context:
                call()
            counts.append(len(context.captured_queries))
        return counts[0], counts[1], counts[2]

    first = counted()
    assert first[1:] == (4, 3)  # the rows, the home zone, the explored squares; and the freshness
    assert first[0] == 5  # with the login's
    plant_workouts(owner, date(2024, 1, 1), winter(), now=NOW)
    assert counted() == first


@pytest.mark.django_db
def test_pending_outdated_nothing_and_another_athletes(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                                       clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)
    plant_workouts(other_athlete, D0, winter(), now=NOW)
    assert answer(api) == {"today": "2026-02-10", "sports": [], "pending": False, "outdated": False}
    assert records_read.milestones_since(owner, D0) == ()
    mine = plant_workouts(owner, D0, [(1, "swim", 40.0, 12_000.0, 2700, 0.0)], now=NOW)
    ids = {s["workout_id"] for one in answer(api)["sports"] for m in one["ladders"] for s in m["steps"]}
    assert ids == set(mine)
    RecordsRecomputeMark.objects.create(athlete=owner)
    assert (answer(api)["pending"], answer(api)["outdated"]) == (True, False)
    RecordsRecomputeMark.objects.of(owner).delete()
    Achievement.objects.of(owner).update(settings_version="older")
    assert (answer(api)["pending"], answer(api)["outdated"]) == (False, True)


@pytest.mark.django_db
def test_what_was_sent_and_what_is_answered_stay_out_of_the_log(api: ApiClient, owner: Athlete,
                                                                planted: dict[int, tuple[int, str]],
                                                                caplog: pytest.LogCaptureFixture,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """No parameter is read, none comes back or is logged; nor any day, value or workout; a sport the contract
    no longer names is left out and said by a fixed code."""
    caplog.set_level(logging.DEBUG)
    reply = api.get("records/milestones", sport="MARKER", since="2025-11-03")
    assert reply.status_code == 200
    assert "MARKER" not in reply.content.decode()
    monkeypatch.setattr("trailden_web.api.records.as_known",
                        lambda kind, value: None if value == "ride" else kind(value))
    assert [s["sport"] for s in answer(api)["sports"]] == [None, "swim", "walk_hike", "strength"]
    own = [r.getMessage() for r in caplog.records if r.name == "trailden_web.api"]
    assert own == ["api: records_milestones: 1 stored sport value(s) no longer known, left out "
                   "(unknown_value)"]
    logged = "\n".join([caplog.text, *(repr(r.args) for r in caplog.records)])
    for marker in ("MARKER", "2025-", "56000", "44000", "everest"):
        assert marker not in logged, marker
    # What the readers return says no number at all when it is printed (a traceback, a failed test).
    said = repr(records_read.milestones(owner, now=NOW)) + repr(records_read.milestones_since(owner, D0))
    assert "SportMilestones" not in said
    assert not [char for char in said if char.isdigit()]


def test_the_codes_are_the_engines() -> None:
    assert [m.value for m in MilestoneMeasure] == list(MEASURES)
    assert [n.value for n in MilestoneName] == list(NAMED_GOALS.values())
    contract = json.loads((Path(__file__).parents[2] / "openapi.json").read_text())
    assert contract["paths"][API + "records/milestones"]["get"]["operationId"] == "records_milestones"
