"""The page "Health" (``api/health.py``, ``training/health_page.py``, ``training/health.py``): the eight parts
from the made-up workouts, nights, weights and typed values, a year ago, what is refused, what can't be read
any more, and that no value is anywhere but in an answer. Every value is made up."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, time, timedelta
from io import StringIO
from typing import Any

import pytest
from api_helpers import ApiClient
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test.utils import CaptureQueriesContext
from pytest_django.fixtures import Settings
from training_helpers import plant_workouts
from withings_world import START, night, seal, seal_nights

from trailden_connectors.sealing import NoKey
from trailden_engine.days import week_start
from trailden_engine.heart_score import CholesterolUnit, Smoking, SugarUnit
from trailden_web.core.models import Athlete
from trailden_web.training import fitness, health, health_page, health_values, locks, sealing, weight
from trailden_web.training.codes import HealthKind
from trailden_web.training.health_values import Refusal, ValueRefused
from trailden_web.training.models import Activity, ActivityEdit, BestEffort, GarminSync, HealthEntry

pytestmark = pytest.mark.django_db
TODAY = date(2026, 12, 20)  # a Sunday: the last full week ended on 13 December
DAY = timedelta(days=1)
A_YEAR_AGO = TODAY - 365 * DAY
OTHER_KEY = "another-made-up-encryption-key-0123456789"
FIRST_MONDAY = date(2026, 9, 21)
YES = [True] * 16

TYPED: dict[str, dict[str, Any]] = {
    "height": {"centimetres": 180.5},
    "blood_pressure": {"upper": 118, "lower": 76, "treated": False},
    "cholesterol": {"unit": "mmol_l", "total": 5.2, "hdl": 1.4, "non_hdl": None, "treated": False},
    "blood_sugar": {"unit": "percent", "value": 5.3, "diabetes": False},
    "smoking": {"smoking": "never", "stopped_year": None, "stopped_month": None, "smoke_at_home": False},
    "food": {"answers": [True] * 12 + [False] * 4},
}
PARTS = ["blood_pressure", "cholesterol", "blood_sugar", "smoking", "food"]


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, answer.content
    return json.loads(answer.content)


@pytest.fixture(autouse=True)
def _the_clock(clock_at: Callable[[datetime], None]) -> None:
    clock_at(START)  # 9:00 in Budapest


def type_in(api: ApiClient, kind: str, value: dict[str, Any] | None = None, day: date | str = TODAY,
            status: int = 200) -> Any:
    return body(api.call("post", "health/entries", {"day": str(day), kind: value or TYPED[kind]}), status)


def page(api: ApiClient) -> Any:
    return body(api.get("health"))


def typed(side: Any, part: str) -> Any:
    return next(one for one in side["typed"] if one["part"] == part)


def workouts(athlete: Athlete, *days: tuple[date, int], family: str = "ride") -> list[int]:
    """One a day, with so many minutes of moving."""
    return list(plant_workouts(athlete, FIRST_MONDAY, [
        ((day - FIRST_MONDAY).days, family, 50.0, 20_000.0, minutes * 60, 100.0) for day, minutes in days]))


def every_week(athlete: Athlete, minutes: int, until: date = TODAY, weeks: int = 12) -> None:
    monday = week_start(until)
    workouts(athlete, *((monday - timedelta(weeks=n), minutes) for n in range(weeks, -1, -1)))


def nights(athlete: Athlete, count: int, until: date = TODAY, hours: float = 7.5, number: int = 1) -> None:
    ends = [datetime.combine(until - n * DAY, time(5, 30), UTC) for n in range(count)]
    seal_nights(athlete, *(night(number + n, end - timedelta(hours=9), end, asleep_s=round(hours * 3600))
                           for n, end in enumerate(ends)))


# ------------------------------------------------------------------ the eight parts


def test_nothing_yet(api: ApiClient) -> None:
    found = page(api)
    assert (found["today"], found["can_store"], found["entries"]) == ("2026-12-20", True, [])
    for side, day in ((found["now"], "2026-12-20"), (found["year_ago"], "2025-12-20")):
        assert (side["day"], side["total"], side["parts_there"]) == (day, None, 0)
        assert (side["activity"]["points"], side["activity"]["minutes"], side["activity"]["weeks"]) == (
            None, None, 0)
        assert len(side["activity"]["unknown"]) == 12  # no workout at all: nothing is known, never 0 minutes
        assert side["sleep"] == {"points": None, "minutes": None, "nights": 0, "unreadable": 0}
        assert side["weight"]["state"] == "no_weight"
        assert side["typed"] == [{"part": part, "state": "missing", "points": None, "entry": None}
                                 for part in PARTS]
    assert found["fitness"] == {"today": None, "four_weeks_ago": None, "building_up": True, "pending": False,
                                "outdated": False}


def test_all_eight_and_only_then_a_total(api: ApiClient, owner: Athlete) -> None:
    every_week(owner, 130)  # 90 points
    nights(owner, 20)  # 100
    seal(owner, 1, START - 3 * DAY, "84.0")  # with 180.5 cm: 25.8, 70 points
    for there, kind in enumerate(TYPED, start=2):  # the height makes the weight's part
        found = type_in(api, kind)["now"]
        assert (found["parts_there"], found["total"] is None) == (there + 1, kind != "food")
    assert found["total"] == 88  # 90 + 100 + 70 + 100 + 60 + 100 + 100 + 80 = 700 / 8 = 87.5
    assert found["activity"] == {"points": 90, "minutes": 130, "weeks": 12, "first": "2026-09-21",
                                 "last": "2026-12-13", "unknown": [], "waiting": []}
    assert found["sleep"] == {"points": 100, "minutes": 450, "nights": 20, "unreadable": 0}
    weight = found["weight"]
    assert (weight["state"], weight["points"], weight["bmi"], weight["kilograms"], weight["day"]) == (
        "there", 70, 25.8, 84.0, "2026-12-17")
    assert [(one["part"], one["points"], one["state"]) for one in found["typed"]] == [
        ("blood_pressure", 100, "there"), ("cholesterol", 60, "there"), ("blood_sugar", 100, "there"),
        ("smoking", 100, "there"), ("food", 80, "there")]


def test_what_he_typed_comes_back_as_typed(api: ApiClient) -> None:
    for kind in TYPED:
        found = type_in(api, kind)
    shown = {one["kind"]: one for one in found["entries"]}
    assert list(shown) == list(TYPED)
    for kind, value in TYPED.items():
        kept = {name: value_ for name, value_ in shown[kind].items() if name in TYPED and value_ is not None}
        assert list(kept) == [kind]
        assert {**kept[kind], **value} | ({"non_hdl": 3.8} if kind == "cholesterol" else {}) == kept[kind]
        assert (shown[kind]["day"], shown[kind]["readable"]) == ("2026-12-20", True)


@pytest.mark.parametrize(("kind", "value", "points"), [
    ("blood_pressure", {"upper": 128, "lower": 79, "treated": True}, 55),
    ("cholesterol", {"unit": "mg_dl", "non_hdl": 129.99, "treated": False}, 100),
    ("cholesterol", {"unit": "mmol_l", "total": 5.0, "hdl": 1.64, "treated": False}, 100),  # 3.36
    ("cholesterol", {"unit": "mmol_l", "total": 5.0, "hdl": 1.63, "treated": True}, 40),
    ("blood_sugar", {"unit": "mmol_mol", "value": 47, "diabetes": False}, 60),
    ("blood_sugar", {"unit": "mmol_mol", "value": 48, "diabetes": False}, 40),
    ("blood_sugar", {"unit": "percent", "value": 5.64, "diabetes": False}, 100),
    ("blood_sugar", {"unit": "percent", "value": 5.65, "diabetes": False}, 60),
    ("smoking", {"smoking": "stopped", "stopped_year": 2026, "stopped_month": 12, "smoke_at_home": False},
     25),
    ("smoking", {"smoking": "stopped", "stopped_year": 2021, "stopped_month": 12, "smoke_at_home": True}, 55),
    ("food", {"answers": [False] * 16}, 0),
])
def test_points_of_a_typed_value(api: ApiClient, kind: str, value: dict[str, Any], points: int) -> None:
    found = type_in(api, kind, value)
    assert typed(found["now"], kind)["points"] == points
    if value.get("value") == 5.65:
        assert found["entries"][0]["blood_sugar"]["shown"] == 5.7
        assert found["entries"][0]["blood_sugar"]["value"] == 5.65


# ------------------------------------------------------------------ which weeks, nights and weights


def test_a_week_nobody_can_know_is_named_and_no_zero(api: ApiClient, owner: Athlete) -> None:
    """His first workout is on a Wednesday: that week and the ones before it are not known. The newest one is
    on a Saturday, and no sync ran: its week may still get one on the Sunday."""
    workouts(owner, (date(2026, 9, 30), 300), (date(2026, 10, 5), 240), (date(2026, 12, 12), 240))
    found = page(api)["now"]["activity"]
    assert found["unknown"] == ["2026-09-21", "2026-09-28", "2026-12-07"]
    assert (found["weeks"], found["minutes"]) == (9, 27)  # 240 in the first of nine, nought in the others
    sync = GarminSync.objects.create(athlete=owner, synced_to=date(2026, 12, 13))
    assert page(api)["now"]["activity"]["unknown"][-1] == "2026-12-07"  # a run on that Sunday saw half of it
    GarminSync.objects.filter(pk=sync.pk).update(synced_to=date(2026, 12, 14))
    found = page(api)["now"]["activity"]
    assert found["unknown"] == ["2026-09-21", "2026-09-28"]
    assert (found["weeks"], found["minutes"]) == (10, 48)


def test_no_training_for_eight_known_weeks_is_no_points_and_seven_are_too_few(api: ApiClient,
                                                                              owner: Athlete) -> None:
    workouts(owner, (date(2026, 10, 12), 60))
    for synced_to, weeks, points in ((date(2026, 11, 30), 7, None), (date(2026, 12, 7), 8, 20)):
        GarminSync.objects.update_or_create(athlete=owner, defaults={"synced_to": synced_to})
        found = page(api)["now"]["activity"]
        assert (found["weeks"], found["points"]) == (weeks, points)
    Activity.objects.all().update(start_time=datetime(2026, 1, 5, 8, tzinfo=UTC))  # long before the twelve
    BestEffort.objects.all().update(start=datetime(2026, 1, 5, 8, tzinfo=UTC))
    found = page(api)["now"]["activity"]
    assert (found["weeks"], found["minutes"], found["points"]) == (11, 0, 0)


def test_what_is_no_training_is_left_out_and_a_pending_one_makes_its_week_wait(api: ApiClient,
                                                                               owner: Athlete) -> None:
    every_week(owner, 100)
    out, waits = workouts(owner, (date(2026, 11, 4), 600), (date(2026, 11, 11), 600), family="row")
    BestEffort.objects.filter(activity_id=waits).delete()
    assert page(api)["now"]["activity"]["minutes"] == 155  # 1,100 + 600 over eleven weeks
    ActivityEdit.objects.create(athlete=owner, activity_id=out, not_training=True)
    found = page(api)["now"]["activity"]
    assert (found["minutes"], found["weeks"], found["waiting"], found["unknown"]) == (
        100, 11, ["2026-11-09"], [])


def test_the_week_of_a_workout_on_its_sunday_is_known(api: ApiClient, owner: Athlete) -> None:
    """No sync ever ran: only a workout says up to when the app knows his weeks."""
    workouts(owner, (date(2026, 10, 12), 60), (date(2026, 12, 13), 60))
    found = page(api)["now"]["activity"]
    assert (found["unknown"][-1], found["weeks"]) == ("2026-10-05", 9)


def test_a_workout_that_is_no_training_still_says_up_to_when_the_weeks_are_known(api: ApiClient,
                                                                                 owner: Athlete) -> None:
    newest = workouts(owner, (date(2026, 10, 12), 60), (date(2026, 12, 15), 60))[-1]
    ActivityEdit.objects.create(athlete=owner, activity_id=newest, not_training=True)
    found = page(api)["now"]["activity"]
    assert (found["unknown"][-1], found["weeks"]) == ("2026-10-05", 9)


def test_what_another_athlete_has_changes_nothing(api: ApiClient, owner: Athlete,
                                                  other_athlete: Athlete) -> None:
    workouts(owner, (date(2026, 10, 12), 300), (date(2026, 12, 9), 300))  # the weeks around: not known
    nights(owner, 21, hours=7)
    seal(owner, 1, START - 9 * DAY, "81.0")
    found = type_in(api, "height")
    assert (found["now"]["activity"]["weeks"], found["now"]["parts_there"]) == (8, 3)
    every_week(other_athlete, 50, weeks=70)
    GarminSync.objects.create(athlete=other_athlete, synced_to=TODAY)
    nights(other_athlete, 84, hours=5, number=500)
    nights(other_athlete, 30, until=A_YEAR_AGO, hours=5, number=700)
    for number, at in enumerate((START - DAY, START - 400 * DAY), start=900):
        seal(other_athlete, number, at, "60.0")
    weight.type_in(other_athlete, TODAY, 60.0)
    health.type_in(other_athlete, TODAY, health_values.height(150))
    assert page(api) == found


def test_twenty_nights_of_the_last_84_days(api: ApiClient, owner: Athlete) -> None:
    nights(owner, 19)
    nights(owner, 5, until=TODAY - 84 * DAY, number=500)  # the day before the first of them
    assert page(api)["now"]["sleep"] == {"points": None, "minutes": None, "nights": 19, "unreadable": 0}
    nights(owner, 1, until=TODAY - 83 * DAY, hours=5, number=400)
    found = page(api)["now"]["sleep"]
    assert (found["nights"], found["minutes"], found["points"]) == (20, 443, 100)  # (19 x 450 + 300) / 20


def test_the_weight_of_the_last_90_days(api: ApiClient, owner: Athlete) -> None:
    at = START - 90 * DAY
    row = seal(owner, 1, at, "81.0")
    found = page(api)["now"]["weight"]
    assert (found["state"], found["kilograms"], found["bmi"]) == ("no_height", 81.0, None)
    assert type_in(api, "height", {"centimetres": 180})["now"]["weight"]["bmi"] == 25.0
    row.delete()
    seal(owner, 3, at - DAY, "81.0")
    assert page(api)["now"]["weight"]["state"] == "no_weight"


def test_it_is_the_smoothed_weight_not_the_newest_one(api: ApiClient, owner: Athlete) -> None:
    for number, (before, kilograms) in enumerate(((3, "80.0"), (2, "80.0"), (1, "86.0")), start=1):
        seal(owner, number, START - before * DAY, kilograms)
    found = type_in(api, "height", {"centimetres": 200})["now"]["weight"]
    assert (found["kilograms"], found["bmi"], found["day"]) == (82.0, 20.5, "2026-12-19")


def test_the_newest_height_counts_for_every_day(api: ApiClient, owner: Athlete) -> None:
    seal(owner, 1, START - 2 * DAY, "81.0")
    seal(owner, 2, START - 400 * DAY, "70.0")

    def both(found: dict[str, Any]) -> tuple[float, float]:
        return found["now"]["weight"]["bmi"], found["year_ago"]["weight"]["bmi"]
    type_in(api, "height", {"centimetres": 108}, day=A_YEAR_AGO - DAY)
    type_in(api, "height", {"centimetres": 108}, day=TODAY - 3 * DAY)
    assert both(type_in(api, "height", {"centimetres": 180})) == (25.0, 21.6)
    # of two for one day the one typed in later; one for an older day changes nothing
    assert both(type_in(api, "height", {"centimetres": 175})) == (26.4, 22.9)
    assert both(type_in(api, "height", {"centimetres": 190}, day=TODAY - DAY)) == (26.4, 22.9)


# ------------------------------------------------------------------ typed values: which one, how long


def test_a_new_one_never_takes_the_place_of_an_older_one(api: ApiClient) -> None:
    def pressure(upper: int) -> dict[str, Any]:
        return {"upper": upper, "lower": 70, "treated": False}

    type_in(api, "blood_pressure", pressure(150), day=A_YEAR_AGO - 5 * DAY)
    type_in(api, "blood_pressure", pressure(125))
    found = type_in(api, "blood_pressure", pressure(135), day=TODAY - DAY)  # typed in later, measured before
    assert [one["blood_pressure"]["upper"] for one in found["entries"]] == [150, 135, 125]
    assert [typed(found[side], "blood_pressure")["points"] for side in ("now", "year_ago")] == [75, 25]
    found = type_in(api, "blood_pressure", pressure(118))  # of two for one day the later one counts
    assert typed(found["now"], "blood_pressure")["points"] == 100
    assert len(found["entries"]) == 4


def test_a_save_sent_twice_is_stored_once(api: ApiClient) -> None:
    for _ in range(2):
        for kind in TYPED:
            found = type_in(api, kind)
    assert len(found["entries"]) == 6
    type_in(api, "height", {"centimetres": 181})
    assert len(type_in(api, "height")["entries"]) == 8  # back to the first one: a third value of that day


def test_it_counts_two_years_and_after_one_the_page_asks(api: ApiClient) -> None:
    for day, state, points in ((date(2025, 12, 21), "there", 100), (date(2025, 12, 20), "ask_again", 100),
                               (date(2024, 12, 21), "ask_again", 100), (date(2024, 12, 20), "too_old", None)):
        HealthEntry.objects.all().delete()
        found = typed(type_in(api, "food", {"answers": YES}, day=day)["now"], "food")
        assert (found["state"], found["points"]) == (state, points)
        assert found["entry"] is not None
    assert typed(page(api)["year_ago"], "food")["state"] == "ask_again"


def test_a_year_ago_is_what_was_known_then(api: ApiClient, owner: Athlete) -> None:
    """Typed in today and measured today: then nothing was known, so then has no total."""
    plant_workouts(owner, date(2025, 9, 1), [(7 * n, "ride", 50.0, 20_000.0, 160 * 60, 100.0)
                                             for n in range(68)])
    nights(owner, 25)
    nights(owner, 25, until=A_YEAR_AGO, hours=5.5, number=100)
    seal(owner, 1, START - DAY, "75.0")
    seal(owner, 2, START - 366 * DAY, "90.0")
    for kind in TYPED:
        found = type_in(api, kind)
    assert found["now"]["total"] is not None
    then = found["year_ago"]
    assert (then["total"], then["parts_there"]) == (None, 3)
    assert (then["activity"]["points"], then["sleep"]["points"], then["weight"]["points"]) == (100, 40, 70)
    for kind in PARTS:
        found = type_in(api, kind, day=A_YEAR_AGO)
    assert found["year_ago"]["total"] == 81  # (100 + 40 + 70 + 100 + 60 + 100 + 100 + 80) / 8 = 81.25
    type_in(api, "smoking", {"smoking": "stopped", "stopped_year": 2025, "stopped_month": 6,
                             "smoke_at_home": False}, day=A_YEAR_AGO)
    found = page(api)
    assert typed(found["year_ago"], "smoking")["points"] == 25


def test_remove_one(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    with_ = sealing.sealer()
    assert with_ is not None
    theirs = HealthEntry.objects.create(
        athlete=other_athlete, kind="height", day=TODAY, number=1,
        sealed=sealing.seal_health(with_, other_athlete.pk, HealthKind.HEIGHT, TODAY, 1,
                                   health_values.pack(health_values.height(190))))
    mine = type_in(api, "height")["entries"]
    assert len(mine) == 1
    assert body(api.call("delete", f"health/entries/{theirs.pk}"), 404)["code"] == "not_found"
    assert body(api.call("delete", f"health/entries/{mine[0]['id']}"))["entries"] == []
    assert body(api.call("delete", f"health/entries/{mine[0]['id']}"), 404)["code"] == "not_found"
    assert HealthEntry.objects.get() == theirs


# ------------------------------------------------------------------ refused


@pytest.mark.parametrize(("kind", "value", "code", "field"), [
    ("height", {"centimetres": 99.9}, "value_out_of_range", "centimetres"),
    ("height", {"centimetres": 250.1}, "value_out_of_range", "centimetres"),
    ("blood_pressure", {"upper": 59, "lower": 40, "treated": False}, "value_out_of_range", "upper"),
    ("blood_pressure", {"upper": 120, "lower": 201, "treated": False}, "value_out_of_range", "lower"),
    ("blood_pressure", {"upper": 80, "lower": 120, "treated": False}, "lower_not_under_upper", "lower"),
    ("blood_pressure", {"upper": 90, "lower": 90, "treated": False}, "lower_not_under_upper", "lower"),
    ("cholesterol", {"unit": "mmol_l", "total": 200, "hdl": 50, "treated": False}, "value_out_of_range",
     "total"),  # mg/dl typed as mmol/l
    ("cholesterol", {"unit": "mg_dl", "total": 5.2, "hdl": 1.4, "treated": False}, "value_out_of_range",
     "total"),
    ("cholesterol", {"unit": "mg_dl", "non_hdl": 3.4, "treated": False}, "value_out_of_range", "non_hdl"),
    ("cholesterol", {"unit": "mmol_l", "total": 2, "hdl": 2, "treated": False}, "hdl_not_under_total", "hdl"),
    ("cholesterol", {"unit": "mmol_l", "total": 5, "treated": False}, "total_and_hdl_or_non_hdl", "total"),
    ("cholesterol", {"unit": "mmol_l", "total": 5, "hdl": 1, "non_hdl": 4, "treated": False},
     "total_and_hdl_or_non_hdl", "total"),
    ("cholesterol", {"unit": "mmol_l", "treated": False}, "total_and_hdl_or_non_hdl", "total"),
    ("blood_sugar", {"unit": "percent", "value": 18.1, "diabetes": False}, "value_out_of_range", "value"),
    ("blood_sugar", {"unit": "mmol_mol", "value": 18, "diabetes": False}, "value_out_of_range", "value"),
    ("blood_sugar", {"unit": "mmol_mol", "value": 38.5, "diabetes": False}, "value_not_whole", "value"),
    ("smoking", {"smoking": "stopped", "smoke_at_home": False}, "stopped_refused", "stopped_month"),
    ("smoking", {"smoking": "stopped", "stopped_year": 2027, "stopped_month": 1, "smoke_at_home": False},
     "stopped_refused", "stopped_year"),
    ("smoking", {"smoking": "stopped", "stopped_year": 2020, "stopped_month": 13, "smoke_at_home": False},
     "stopped_refused", "stopped_month"),
    ("smoking", {"smoking": "never", "stopped_year": 2020, "stopped_month": 1, "smoke_at_home": False},
     "stopped_refused", "stopped_year"),
    ("food", {"answers": [True] * 15}, "answers_refused", "answers"),
])
def test_refused_and_nothing_stored(api: ApiClient, kind: str, value: dict[str, Any], code: str,
                                    field: str) -> None:
    assert type_in(api, kind, value, status=422) == {
        "code": code, "detail": [{"loc": ["body", field], "type": code}]}
    assert not HealthEntry.objects.exists()


@pytest.mark.parametrize("sent", [
    {}, {"day": "2026-12-20"}, {"day": "2026-12-20", "height": TYPED["height"], "food": TYPED["food"]},
    {"day": "2026-12-20", "height": {"centimetres": "180"}}, {"day": "2026-12-20", "height": None},
    {"day": "2026-12-20", "height": {"centimetres": 180, "note": "x"}}, {"height": TYPED["height"]},
    {"day": "2026-12-20", "weight": {"kilograms": 70}},
    {"day": "2026-12-20", "blood_pressure": {"upper": 120.5, "lower": 80, "treated": False}},
    {"day": "2026-12-20", "blood_pressure": {"upper": True, "lower": 80, "treated": False}},
    {"day": "2026-12-20", "blood_pressure": {"upper": 120, "lower": 80}},  # "treated" is never guessed
    {"day": "2026-12-20", "food": {"answers": [1] * 16}},
    {"day": "2026-12-20", "food": {"answers": [True] * 17}},
    {"day": "2026-12-20", "food": {"answers": [None] * 16}},  # no answer is not a "no"
    {"day": "2026-12-20", "smoking": {"smoking": "sometimes", "smoke_at_home": False}},
])
def test_a_body_of_another_shape(api: ApiClient, sent: dict[str, Any]) -> None:
    assert body(api.call("post", "health/entries", sent), 422)["code"] == "invalid_request"
    assert not HealthEntry.objects.exists()


@pytest.mark.parametrize("sent", ['{"day": "2026-12-20", "height": {"centimetres": 1e999}}',
                                  '{"day": "2026-12-20", "height": {"centimetres": NaN}}'])
def test_no_infinity(api: ApiClient, sent: str) -> None:
    answer = api.call("post", "health/entries", raw=sent)
    assert answer.status_code in (400, 422)
    assert not HealthEntry.objects.exists()


@pytest.mark.parametrize("day", ["2026-12-21", "1969-12-31", "2026-02-30"])
def test_a_day_that_cant_be(api: ApiClient, day: str) -> None:
    assert type_in(api, "height", day=day, status=422)["code"] == "day_refused"


def test_today_is_the_day_at_home(api: ApiClient, clock_at: Callable[[datetime], None]) -> None:
    clock_at(datetime(2026, 12, 20, 23, 30, tzinfo=UTC))  # 0:30 on the 21st in Budapest
    assert type_in(api, "height", day="2026-12-21")["today"] == "2026-12-21"


# ------------------------------------------------------------------ what can't be read, and the key


def test_without_a_key_nothing_is_stored(api: ApiClient, owner: Athlete, settings: Settings) -> None:
    type_in(api, "food")
    settings.TRAILDEN_ENCRYPTION_KEY = ""
    for kind in TYPED:
        assert type_in(api, kind, status=409) == {"code": "no_storage_key"}
    assert HealthEntry.objects.count() == 1
    with pytest.raises(NoKey):
        health.type_in(owner, TODAY, health_values.height(180))
    found = page(api)
    assert found["can_store"] is False
    assert typed(found["now"], "food")["state"] == "unreadable"  # never "missing"


def test_with_another_key_every_row_says_so_and_is_typed_in_again(api: ApiClient, owner: Athlete,
                                                                  settings: Settings) -> None:
    seal(owner, 1, START - DAY, "81.0")
    nights(owner, 20)
    for kind in TYPED:
        type_in(api, kind, day=TODAY - DAY)
    old = type_in(api, "food", {"answers": YES}, day=TODAY - 30 * DAY)["entries"][0]["id"]
    settings.TRAILDEN_ENCRYPTION_KEY = OTHER_KEY
    found = page(api)
    assert {(one["readable"], one["food"]) for one in found["entries"]} == {(False, None)}
    assert {one["state"] for one in found["now"]["typed"]} == {"unreadable"}
    assert found["now"]["sleep"] == {"points": None, "minutes": None, "nights": 0, "unreadable": 20}
    assert (found["now"]["weight"]["state"], found["now"]["weight"]["unreadable"]) == ("no_weight", 1)
    assert found["now"]["total"] is None
    found = type_in(api, "food", {"answers": YES}, day=TODAY - DAY)  # the same day: the new one counts
    assert (typed(found["now"], "food")["state"], typed(found["now"], "food")["points"]) == ("there", 100)
    assert len(body(api.call("delete", f"health/entries/{old}"))["entries"]) == 7  # one can be removed
    settings.TRAILDEN_ENCRYPTION_KEY = "the made-up key of nobody, which is long enough"
    assert {one["readable"] for one in page(api)["entries"]} == {False}


def test_a_height_that_cant_be_read_is_no_missing_height(api: ApiClient, owner: Athlete) -> None:
    seal(owner, 1, START - DAY, "81.0")
    seal(owner, 2, START - 400 * DAY, "70.0")
    type_in(api, "height", day=A_YEAR_AGO - DAY)  # no older one stands in for it, for no day
    newest = type_in(api, "height")["entries"][-1]["id"]
    HealthEntry.objects.filter(pk=newest).update(sealed=b"\x01")
    found = page(api)
    assert [found[when]["weight"]["state"] for when in ("now", "year_ago")] == ["height_unreadable"] * 2


def test_an_older_value_does_not_stand_in_for_one_that_cant_be_read(api: ApiClient) -> None:
    type_in(api, "food", day=TODAY - 10 * DAY)
    newer = type_in(api, "food", {"answers": YES})["entries"][-1]["id"]
    HealthEntry.objects.filter(pk=newer).update(sealed=b"")
    found = typed(page(api)["now"], "food")
    assert (found["state"], found["points"], found["entry"]) == ("unreadable", None, newer)


def test_a_row_opens_only_where_it_was_put(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    type_in(api, "blood_pressure")
    row = HealthEntry.objects.get()
    for moved in ({"day": TODAY - DAY}, {"kind": "food"}, {"number": row.number ^ 1}):
        HealthEntry.objects.filter(pk=row.pk).update(**moved)
        assert [one.value for one in health.entries(owner)] == [None]
        HealthEntry.objects.filter(pk=row.pk).update(day=row.day, kind=row.kind, number=row.number)
        assert health.entries(owner)[0].value is not None
    HealthEntry.objects.filter(pk=row.pk).update(athlete=other_athlete)
    assert [one.value for one in health.entries(other_athlete)] == [None]


VALUES: dict[HealthKind, list[health_values.Value]] = {
    HealthKind.HEIGHT: [health_values.height(100), health_values.height(250)],
    HealthKind.BLOOD_PRESSURE: [health_values.blood_pressure(61, 30, False),
                                health_values.blood_pressure(300, 200, True)],
    HealthKind.CHOLESTEROL: [
        health_values.cholesterol(CholesterolUnit.MMOL_L, None, None, 3.37, False),
        health_values.cholesterol(CholesterolUnit.MG_DL, 1200, 4, None, True)],
    HealthKind.BLOOD_SUGAR: [health_values.blood_sugar(SugarUnit.PERCENT, 5.65, False),
                             health_values.blood_sugar(SugarUnit.MMOL_MOL, 200, True)],
    HealthKind.SMOKING: [health_values.smoking(Smoking.VAPES, None, None, True, TODAY),
                         health_values.smoking(Smoking.STOPPED, 2026, 12, False, TODAY)],
    HealthKind.FOOD: [health_values.food([False] * 16),
                      health_values.food([True, False, False] * 5 + [True])],
}


def test_every_value_is_sealed_as_long_as_the_next_of_its_kind() -> None:
    """Made before and after a layout is changed: what is stored has to open for ever."""
    for kind, values in VALUES.items():
        packed = [health_values.pack(value) for value in values]
        assert len({len(one) for one in packed}) == 1
        assert [health_values.unpack(kind, one) for one in packed] == values
        for spoilt in (b"", b"\x02" + packed[0][1:], packed[0] + b"\x00", packed[0][:-1]):
            assert health_values.unpack(kind, spoilt) is None
    assert health_values.unpack(HealthKind.SMOKING, bytes.fromhex("0109000000")) is None  # a later answer
    assert {kind: health_values.pack(values[1]).hex() for kind, values in VALUES.items()} == {
        "height": "0109c4", "blood_pressure": "01012c00c801", "cholesterol": "01010001d4c000000190ffffffff01",
        "blood_sugar": "010100004e2001", "smoking": "010107ea0c00", "food": "019249"}


# ------------------------------------------------------------------ nobody finds a value


PLANTED: dict[str, dict[str, Any]] = {
    "height": {"centimetres": 187.3},
    "blood_pressure": {"upper": 167, "lower": 93, "treated": True},
    "cholesterol": {"unit": "mg_dl", "total": 287.41, "hdl": 53.19, "treated": True},
    "blood_sugar": {"unit": "percent", "value": 7.89, "diabetes": True},
    "smoking": {"smoking": "stopped", "stopped_year": 1987, "stopped_month": 7, "smoke_at_home": True},
    "food": {"answers": [True, False] * 8},
}
PRIVATE = ("187.3", "1873", "167", "287.41", "28741", "53.19", "5319", "234.22", "7.89", "1987", "mg_dl",
           "percent", "stopped", "diabetes", "treated")


@pytest.fixture
def no_jobs_left(transactional_db: None) -> Iterator[None]:
    yield
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs")


@pytest.mark.usefixtures("no_jobs_left")
@pytest.mark.django_db(transaction=True)
def test_no_value_is_in_a_dump_a_log_a_refusal_or_a_report(api: ApiClient, owner: Athlete, settings: Settings,
                                                           caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for kind, value in PLANTED.items():
        type_in(api, kind, value)
    refused = [api.call("post", "health/entries", {"day": "2026-12-20", kind: value}).content.decode()
               for kind, value in (("height", {"centimetres": 1873}), ("height", {"centimetres": "187.3"}),
                                   ("blood_pressure", {"upper": 1167, "lower": 93, "treated": True}),
                                   ("cholesterol", {"unit": "mmol_l", "total": 287.41, "treated": True}),
                                   ("blood_sugar", {"unit": "percents", "value": 7.89, "diabetes": True}))]
    where = connection.settings_dict
    dump = subprocess.run(["/usr/lib/postgresql/16/bin/pg_dump", "-h", str(where["HOST"]), "-U",
                           str(where["USER"]), "-d", str(where["NAME"]), "--data-only", "--inserts",
                           "-t", "training_healthentry"],
                          capture_output=True, check=True, env={**os.environ}).stdout.decode()
    assert dump.count("INSERT INTO") == 6
    for row in HealthEntry.objects.all():
        assert bytes(row.sealed).hex() in dump
        for planted in VALUES[HealthKind(row.kind)]:
            assert health_values.pack(planted) not in bytes(row.sealed)
        # A random number (and the sealed bytes) may hold any short number by chance.
        dump = dump.replace(bytes(row.sealed).hex(), "").replace(str(row.number), "")
    dump = re.sub(r"\d\d:\d\d:\d\d(\.\d+)?", "", dump)  # so may the time it was typed in
    dump = "\n".join(line for line in dump.splitlines() if line.startswith("INSERT"))
    found = health_page.read(owner, now=START)
    everything = [found, found.now, found.now.activity, found.now.sleep, found.now.weight, found.fitness,
                  *found.entries, *(one.value for one in found.entries), *found.now.typed.values(),
                  *HealthEntry.objects.all()]
    settings.TRAILDEN_ENCRYPTION_KEY = OTHER_KEY
    page(api)
    out = StringIO()
    call_command("status_report", stdout=out)
    assert "trailden" in out.getvalue().lower()
    for text in (dump, *refused, caplog.text, out.getvalue(), *map(repr, everything), *map(str, everything)):
        text = re.sub(r" at 0x[0-9a-f]+>", ">", text)  # so may the address of an object
        for private in PRIVATE:
            if private in ("stopped", "percent") and text in (out.getvalue(), *refused):
                continue  # words of the report's own (the worker), and of the refusal's list of units
            assert private not in text, private
    assert "healthentr" not in out.getvalue().lower()
    for refusal in (Refusal.OUT_OF_RANGE, Refusal.DAY):
        assert repr(ValueRefused(refusal, "upper")) == f"ValueRefused('{refusal.value}')"


@pytest.mark.django_db(transaction=True)
def test_a_dump_put_back_opens_with_the_same_key_only(settings: Settings) -> None:
    """After a disaster: the rows come from the dump, and bootstrap.sh has made a new key."""
    who = Athlete.objects.create(email="restored@example.invalid")
    health.type_in(who, TODAY, health_values.height(180))
    where = connection.settings_dict
    ends = ["-h", str(where["HOST"]), "-U", str(where["USER"]), "-d", str(where["NAME"])]
    dump = subprocess.run(["/usr/lib/postgresql/16/bin/pg_dump", *ends, "--data-only", "-t",
                           "training_healthentry"], capture_output=True, check=True).stdout
    HealthEntry.objects.all().delete()
    assert health.entries(who) == []
    subprocess.run(["/usr/lib/postgresql/16/bin/psql", *ends, "-q", "-v", "ON_ERROR_STOP=1"], input=dump,
                   capture_output=True, check=True)
    same = settings.TRAILDEN_ENCRYPTION_KEY
    settings.TRAILDEN_ENCRYPTION_KEY = OTHER_KEY
    assert [one.value for one in health.entries(who)] == [None]
    settings.TRAILDEN_ENCRYPTION_KEY = same  # the copy he kept, put back
    assert [one.value for one in health.entries(who)] == [health_values.height(180)]


# ------------------------------------------------------------------ Fitness, queries, the migration


def test_fitness_is_the_number_of_the_page_fitness(api: ApiClient, owner: Athlete) -> None:
    plant_workouts(owner, date(2026, 8, 3), [(2 * n, "ride", 40.0 + n, 20_000.0, 3600, 100.0)
                                             for n in range(70)])
    with transaction.atomic():
        locks.lock_athlete(owner.pk)
        fitness.recompute_from(owner.pk, None)
    line = body(api.get("fitness", first="2026-11-22", last="2026-12-20"))
    found = page(api)["fitness"]
    assert (found["today"], found["four_weeks_ago"]) == (line["fitness"][-1], line["fitness"][0])
    assert found["today"] > found["four_weeks_ago"] > 0
    assert (found["building_up"], found["pending"]) == (False, False)
    with transaction.atomic():
        locks.lock_athlete(owner.pk)
        fitness.mark_from(owner.pk, TODAY)
    assert page(api)["fitness"]["pending"] is True


def test_the_same_queries_however_much_there_is(api: ApiClient, owner: Athlete) -> None:
    def queries() -> list[str]:
        with CaptureQueriesContext(connection) as context:
            page(api)
        return [one["sql"] for one in context.captured_queries]

    every_week(owner, 100, weeks=2)
    nights(owner, 1)
    seal(owner, 1, START - DAY, "81.0")
    type_in(api, "height")
    few = queries()
    every_week(owner, 100, weeks=60)
    nights(owner, 300, number=1000)
    for n in range(2, 60):
        seal(owner, n, START - n * 10 * DAY, "81.0")
        type_in(api, "food", day=TODAY - n * DAY)
    many = queries()
    assert len(many) == len(few)
    for table, count in (("training_healthentry", 1), ("training_matnight", 2), ("training_scaleweight", 1),
                         ("training_bodymeasurement", 1), ("training_garminsync", 1)):
        assert sum(f'FROM "{table}"' in sql for sql in many) == count, table


@pytest.mark.django_db(transaction=True)
def test_back_and_forward_again_what_he_typed_is_gone_and_the_rest_stays() -> None:
    who = Athlete.objects.create(email="back@example.invalid")
    health.type_in(who, TODAY, health_values.height(180))
    seal(who, 1, START, "81.0")
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes("training")
    try:
        executor.migrate([("training", "0024_nights")])
        with connection.cursor() as cursor:
            assert "training_healthentry" not in connection.introspection.table_names(cursor)
            cursor.execute("SELECT count(*) FROM training_scaleweight")
            assert cursor.fetchone() == (1,)
    finally:
        MigrationExecutor(connection).migrate(latest)
    assert health.entries(who) == []
    health.type_in(who, TODAY, health_values.height(180))
    assert len(health.entries(who)) == 1
