"""The endpoints of the page "Thresholds" (``api/thresholds.py``): the values in force and their history,
values typed in, suggestions accepted and dismissed one at a time, a value taken back, and the load worked out
again after each. Through the real store path and jobs, made-up files only. The door (sign-in, JSON errors) is
``test_api.py``'s walk."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import pytest
from api_helpers import ApiClient
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_api_workout_page import holding_the_lock
from test_training_entered import hand_workout, make
from training_helpers import ORIGIN, T0, days, pool_swim, queued, ride, run, run_jobs, store_and_process

from trailden_engine.load import estimates, resting, suggestions
from trailden_engine.load.thresholds import ALL_KEYS
from trailden_engine.testing.synth import Leg, Scenario, to_fit
from trailden_web.api.schemas import (
    RestingFiles,
    ThresholdBasis,
    ThresholdConfidence,
    ThresholdKey,
    ThresholdWarning,
)
from trailden_web.core.models import Athlete
from trailden_web.training import (
    files,
    history,
    processing,
    recompute,
    thresholds,
    thresholds_read,
    watch_values,
)
from trailden_web.training.codes import CONFIDENCES
from trailden_web.training.days import set_home_zone
from trailden_web.training.jobs import RECOMPUTE_LOAD_TASK
from trailden_web.training.models import (
    Activity,
    ActivityLoad,
    Dismissal,
    LoadRecomputeMark,
    ThresholdEntry,
)

NOW = datetime(2026, 3, 18, 12, tzinfo=UTC)  # a Wednesday, two weeks after the workouts below
EARLY = T0 - days(60)
Clock = Callable[[datetime], None]


@pytest.fixture(autouse=True)
def _the_clock(clock_at: Clock) -> None:
    clock_at(NOW)


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, answer.content
    return json.loads(answer.content) if answer.content else None


def post(api: ApiClient, path: str, sent: Any, status: int = 200) -> Any:
    return body(api.call("post", path, sent), status)


def type_in(api: ApiClient, values: dict[str, float], since: str | None, status: int = 200) -> Any:
    return post(api, "thresholds/entries",
                {"since": since, "values": [{"key": k, "value": v} for k, v in values.items()]}, status)


def remove(api: ApiClient, entry: dict[str, Any], status: int = 200) -> Any:
    """As the page does: the value's id, and the value it shows."""
    return post(api, "thresholds/remove", {"id": entry["id"], "value": entry["value"]}, status)


def key_of(page: dict[str, Any], key: str) -> dict[str, Any]:
    return next(k for k in page["keys"] if k["key"] == key)


def offers(api: ApiClient, which: str = "open") -> dict[str, dict[str, Any]]:
    """The list's suggestions by key (the last of a key, for the steps)."""
    return {o["key"]: o for o in body(api.get("thresholds/offers", offers=which))["items"]}


def ref(offer: dict[str, Any]) -> dict[str, Any]:
    return {name: offer[name] for name in ("key", "made_at", "value")}


def points(athlete: Athlete) -> dict[datetime, tuple[str, float]]:
    return {row.activity.start_time: (row.picked_method, row.picked_points)
            for row in ActivityLoad.objects.of(athlete).select_related("activity")}


def stored_rows(athlete: Athlete) -> list[tuple[Any, ...]]:
    return list(ThresholdEntry.objects.of(athlete).order_by("id")
                .values_list("key", "value", "valid_from", "basis"))


def ridden(start: datetime, *, watts: int = 300, bpm: int = 178) -> bytes:
    """A ride with 20 hard minutes at ``watts`` and ``bpm``."""
    parts = (Leg(600, 8.0, 115, power=150), Leg(1200, 9.0, bpm, power=watts), Leg(600, 8.0, 118, power=150))
    return to_fit(Scenario(parts, "cycling", "road", start=start, origin=ORIGIN))


def easy(start: datetime) -> bytes:
    parts = (Leg(1800, 7.0, 112, power=130),)
    return to_fit(Scenario(parts, "cycling", "road", start=start, origin=ORIGIN))


def hard_rides(athlete: Athlete, start: datetime = T0, *, watts: int = 300, bpm: int = 178) -> None:
    """Four easy rides, then three hard ones in the week from ``start`` (a Monday): the Monday after it
    suggests an FTP and a max heart rate (and a threshold one, once a max is set)."""
    store_and_process(athlete, *(easy(start - days(n)) for n in (2, 4, 6, 8)),
                      *(ridden(start + days(n), watts=watts, bpm=bpm) for n in (0, 2, 4)))


# --- the values --------------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_nothing_set_shows_every_key_and_the_guess(api: ApiClient) -> None:
    page = body(api.get("thresholds"))
    assert page["today"] == "2026-03-18"
    assert [k["key"] for k in page["keys"]] == list(ALL_KEYS) == [k.value for k in ThresholdKey]
    resting = key_of(page, "athlete.resting_hr")
    assert resting["in_force"] == {"value": 60.0, "source": "assumed", "confidence": "low", "since": None,
                                   "back_dated": False}
    assert all(k["in_force"] is None for k in page["keys"] if k is not resting)
    assert all(k["entries"] == [] and 0 < k["low"] < k["high"] for k in page["keys"])


@pytest.mark.django_db
def test_a_typed_value_counts_from_the_day_at_midnight_at_home(api: ApiClient, owner: Athlete) -> None:
    set_home_zone(owner, "America/New_York")
    page = type_in(api, {"run.max_hr": 190.0, "run.threshold_hr": 171.0}, "2026-03-10")
    row = ThresholdEntry.objects.of(owner).get(key="run.max_hr")
    assert row.valid_from == datetime(2026, 3, 10, 4, tzinfo=UTC)  # 00:00 in New York, summer time
    found = key_of(page, "run.max_hr")
    assert found["in_force"] == {"value": 190.0, "source": "typed", "confidence": "high",
                                 "since": "2026-03-10", "back_dated": False}
    assert found["entries"] == [{"id": row.pk, "value": 190.0, "since": "2026-03-10", "accepted": False,
                                 "confidence": "high", "back_dated": False, "made_on": None}]
    # Swims and other sports take the run's, and say so.
    assert key_of(page, "swim.max_hr")["in_force"] == {
        "value": 190.0, "source": "copied_from_run", "confidence": "medium", "since": "2026-03-10",
        "back_dated": False}
    assert key_of(page, "swim.max_hr")["entries"] == []
    assert key_of(page, "other.threshold_hr")["in_force"]["source"] == "copied_from_run"


@pytest.mark.django_db
def test_a_value_of_a_later_day_is_in_the_history_and_todays_is_in_force(api: ApiClient, owner: Athlete,
                                                                        clock_at: Clock) -> None:
    type_in(api, {"ride.ftp": 240.0}, "2026-01-05")
    type_in(api, {"ride.ftp": 250.0}, "2026-03-18")
    clock_at(datetime(2026, 3, 17, 12, tzinfo=UTC))
    found = key_of(body(api.get("thresholds")), "ride.ftp")
    assert (found["in_force"]["value"], found["in_force"]["since"]) == (240.0, "2026-01-05")
    assert [(e["value"], e["since"]) for e in found["entries"]] == [(240.0, "2026-01-05"),
                                                                   (250.0, "2026-03-18")]


@pytest.mark.django_db
def test_a_change_works_the_load_out_again_from_its_day(api: ApiClient, owner: Athlete) -> None:
    store_and_process(owner, ride(T0), ride(T0 + days(2)))
    before = points(owner)
    assert {method for method, _ in before.values()} != {"power"}
    type_in(api, {"ride.ftp": 250.0}, (T0 + days(2)).date().isoformat())
    assert queued() == [(RECOMPUTE_LOAD_TASK, {"athlete_id": owner.pk})]
    assert body(api.get("freshness"))["pending"] is True
    run_jobs()
    assert body(api.get("freshness"))["pending"] is False
    after = points(owner)
    assert after[T0] == before[T0]
    assert after[T0 + days(2)][0] == "power"
    assert after[T0 + days(2)] != before[T0 + days(2)]


@pytest.mark.django_db
def test_a_critical_swim_speed_moves_the_load_of_the_swims(api: ApiClient, owner: Athlete) -> None:
    """The brief's check: swims' load is a guess by the hour until a critical swim speed is set."""
    store_and_process(owner, pool_swim(T0), pool_swim(T0 + days(2)))
    before = points(owner)
    assert {method for method, _ in before.values()} == {"fallback"}
    type_in(api, {"swim.css": 1.2}, None)
    run_jobs()
    first = points(owner)
    assert {method for method, _ in first.values()} == {"swim_pace"}
    assert all(first[start][1] != before[start][1] for start in before)
    type_in(api, {"swim.css": 1.0}, None)  # slower at threshold: the same swim was harder for him
    run_jobs()
    assert all(points(owner)[start][1] > first[start][1] for start in first)


@pytest.mark.django_db
def test_all_my_past_workouts_covers_them_all_and_what_counted_from_the_first(api: ApiClient,
                                                                             owner: Athlete) -> None:
    """Null for the day: before any workout there can be, a file imported later too. A value that counted from
    his first workout on (an accepted first value) gives way to it, a later one stays."""
    store_and_process(owner, ride(T0), ride(T0 + days(3)))
    ThresholdEntry.objects.create(athlete=owner, key="ride.ftp", value=230.0, valid_from=T0,
                                  basis="accepted_suggestion", confidence="medium", suggestion_made_at=T0,
                                  back_dated=True)
    type_in(api, {"ride.ftp": 260.0}, "2026-03-04")
    found = key_of(type_in(api, {"ride.ftp": 245.0}, None), "ride.ftp")
    assert [(e["value"], e["since"], e["accepted"]) for e in found["entries"]] == [
        (245.0, None, False), (260.0, "2026-03-04", False)]
    assert LoadRecomputeMark.objects.of(owner).get().since == thresholds.FROM_THE_START
    run_jobs()
    store_and_process(owner, ride(T0 - days(4000)))  # a workout of eleven years before, imported now
    assert points(owner)[T0 - days(4000)][0] == "power"


@pytest.mark.django_db
def test_all_my_past_workouts_takes_the_place_of_an_accepted_first_value(api: ApiClient,
                                                                         owner: Athlete) -> None:
    """An accepted first value counts from the first workout with a file; an older one without a file makes it
    start after the first workout there is."""
    hard_rides(owner)
    make(owner, hand_workout(start=T0 - days(300)))
    ftp = offers(api)["ride.ftp"]
    assert ftp["back_dated"]
    post(api, "thresholds/accept", {"offers": "open", "accept": [ref(ftp)]})
    page = type_in(api, {"ride.ftp": 200.0}, None)
    assert [(e["value"], e["since"]) for e in key_of(page, "ride.ftp")["entries"]] == [(200.0, None)]
    assert key_of(page, "ride.ftp")["in_force"]["value"] == 200.0


@pytest.mark.django_db
def test_a_value_typed_for_a_day_takes_the_place_of_one_that_starts_on_it(api: ApiClient,
                                                                         owner: Athlete) -> None:
    """An accepted first value counts from his first workout on, in the middle of a day: left in place, it
    would hide the one typed in for that day from the workout itself."""
    store_and_process(owner, ride(T0))
    ThresholdEntry.objects.create(athlete=owner, key="ride.ftp", value=230.0, valid_from=T0,
                                  basis="accepted_suggestion", confidence="medium", suggestion_made_at=T0,
                                  back_dated=True)
    found = key_of(type_in(api, {"ride.ftp": 250.0}, T0.date().isoformat()), "ride.ftp")
    assert [(e["value"], e["accepted"]) for e in found["entries"]] == [(250.0, False)]
    run_jobs()
    assert ActivityLoad.objects.of(owner).get().thresholds_valid_from == datetime(2026, 3, 1, 23, tzinfo=UTC)


@pytest.mark.django_db
def test_the_same_value_again_changes_nothing(api: ApiClient, owner: Athlete) -> None:
    store_and_process(owner, ride(T0))
    type_in(api, {"ride.ftp": 250.0}, "2026-03-01")
    run_jobs()
    type_in(api, {"ride.ftp": 250.0}, "2026-03-01")
    assert queued() == []
    assert len(stored_rows(owner)) == 1


@pytest.mark.django_db
@pytest.mark.parametrize(("since", "values", "loc", "code"), [
    ("2026-03-19", [("ride.ftp", 250.0)], ["body", "since"], "day_refused"),  # tomorrow
    ("1969-12-31", [("ride.ftp", 250.0)], ["body", "since"], "day_refused"),
    ("2026-03-01", [("ride.ftp", 2500.0)], ["body", "values", 0, "value"], "value_out_of_range"),
    ("2026-03-01", [("ride.ftp", 250.0), ("swim.css", 4.0)], ["body", "values", 1, "value"],
     "value_out_of_range"),
    ("2026-03-01", [("run.max_hr", 180.0), ("run.threshold_hr", 180.0)], ["body", "values", 1, "value"],
     "threshold_not_under_max"),
    ("2026-03-01", [("ride.threshold_hr", 189.0)], ["body", "values", 0, "value"],
     "threshold_not_under_max"),
    ("2025-06-01", [("ride.threshold_hr", 175.0)], ["body", "values", 0, "value"],
     "threshold_not_under_max"),  # fits under today's max, not under the one from January on
    ("2026-03-01", [("ride.ftp", 250.0), ("ride.max_hr", 190.5)], ["body", "values", 1, "value"],
     "beats_not_whole"),
    ("2026-03-01", [("ride.ftp", 250.0), ("ride.ftp", 251.0)], ["body", "values", 1, "key"],
     "repeated_key"),
])
def test_a_refused_value_says_which_and_stores_nothing(
        api: ApiClient, owner: Athlete, since: str, values: list[tuple[str, float]], loc: list[str | int],
        code: str) -> None:
    thresholds.type_in(owner, EARLY, {"ride.max_hr": 170.0})
    thresholds.type_in(owner, T0 - days(5), {"ride.max_hr": 188.0})
    before = stored_rows(owner)
    store_and_process(owner, ride(T0))
    sent = {"since": since, "values": [{"key": k, "value": v} for k, v in values]}
    assert post(api, "thresholds/entries", sent, 422) == {
        "code": code, "detail": [{"loc": loc, "type": code}]}
    assert stored_rows(owner) == before
    assert queued() == []


@pytest.mark.django_db
@pytest.mark.parametrize("sent", [
    {"values": [{"key": "ride.ftp", "value": 250.0}]},  # no day: never read as "all"
    {"since": "2026-03-01", "values": []},
    {"since": "2026-03-01", "values": [{"key": "ride.ftp", "value": "250"}]},
    {"since": "2026-03-01", "values": [{"key": "ride.ftp", "value": True}]},
    {"since": "2026-03-01", "values": [{"key": "ride.ftp", "value": -1.0}]},
    {"since": "2026-03-01", "values": [{"key": "ride.power", "value": 250.0}]},
    {"since": 0, "values": [{"key": "ride.ftp", "value": 250.0}]},  # not 1 January 1970
    {"since": "2026-03-01T00:00:00", "values": [{"key": "ride.ftp", "value": 250.0}]},
    {"since": "2026-02-30", "values": [{"key": "ride.ftp", "value": 250.0}]},
    {"since": "2026-03-01", "values": [{"key": "ride.ftp", "value": 250.0}], "all": True},
    {"since": "2026-03-01", "values": [{"key": "ride.ftp", "value": 250.0}] * 13},
])
def test_what_is_typed_must_be_whole_and_nothing_else(api: ApiClient, owner: Athlete, sent: Any) -> None:
    assert post(api, "thresholds/entries", sent, 422)["code"] == "invalid_request"
    raw = '{"since": "2026-03-01", "values": [{"key": "ride.ftp", "value": 1e999}]}'
    assert api.call("post", "thresholds/entries", raw=raw).status_code == 422
    assert stored_rows(owner) == []


# --- a value taken back ------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_value_taken_back_puts_the_one_before_it_in_force_again(api: ApiClient, owner: Athlete) -> None:
    store_and_process(owner, ride(T0), ride(T0 + days(2)), ride(T0 + days(4)))
    type_in(api, {"ride.ftp": 250.0}, None)
    run_jobs()
    right = points(owner)
    page = type_in(api, {"ride.ftp": 25.0}, (T0 + days(2)).date().isoformat())  # the slip
    run_jobs()
    assert points(owner)[T0 + days(4)] != right[T0 + days(4)]
    computed = {r.activity_id: r.computed_at for r in ActivityLoad.objects.of(owner)}

    slip = key_of(page, "ride.ftp")["entries"][1]
    page = remove(api, slip)
    assert [e["value"] for e in key_of(page, "ride.ftp")["entries"]] == [250.0]
    assert key_of(page, "ride.ftp")["in_force"]["value"] == 250.0
    run_jobs()
    assert points(owner) == right
    # From the slip's day on, not the workout before it.
    first = Activity.objects.of(owner).get(start_time=T0).pk
    assert {r.activity_id for r in ActivityLoad.objects.of(owner)
            if r.computed_at == computed[r.activity_id]} == {first}


@pytest.mark.django_db
def test_the_only_value_taken_back_leaves_none(api: ApiClient, owner: Athlete) -> None:
    store_and_process(owner, ride(T0))
    before = points(owner)
    page = type_in(api, {"ride.ftp": 250.0}, None)
    run_jobs()
    assert points(owner) != before
    page = remove(api, key_of(page, "ride.ftp")["entries"][0])
    assert key_of(page, "ride.ftp")["in_force"] is None
    run_jobs()
    assert points(owner) == before


@pytest.mark.django_db
def test_a_max_that_a_threshold_heart_rate_depends_on_is_not_taken_back(api: ApiClient,
                                                                        owner: Athlete) -> None:
    def take_back(key: str, at: datetime, status: int) -> Any:
        row = ThresholdEntry.objects.of(owner).get(key=key, valid_from=at)
        return remove(api, {"id": row.pk, "value": row.value}, status)

    later = EARLY + days(20)
    thresholds.type_in(owner, EARLY, {"run.max_hr": 185.0, "run.threshold_hr": 170.0})
    thresholds.type_in(owner, later, {"run.max_hr": 195.0})
    thresholds.type_in(owner, later + days(1), {"run.threshold_hr": 188.0})
    before = stored_rows(owner)
    assert take_back("run.max_hr", EARLY, 409) == {"code": "max_needed"}  # 170 would have no max for a while
    assert take_back("run.max_hr", later, 409) == {"code": "threshold_not_under_max"}  # 188 under 185
    assert stored_rows(owner) == before
    take_back("run.threshold_hr", later + days(1), 200)
    take_back("run.max_hr", later, 200)
    take_back("run.threshold_hr", EARLY, 200)
    take_back("run.max_hr", EARLY, 200)
    assert stored_rows(owner) == []


@pytest.mark.django_db
def test_only_the_value_he_saw_is_taken_back(api: ApiClient, owner: Athlete) -> None:
    """A value typed again for the same day keeps its row: another tab still shows the old one."""
    seen = key_of(type_in(api, {"ride.ftp": 250.0}, "2026-03-01"), "ride.ftp")["entries"][0]
    typed_since = key_of(type_in(api, {"ride.ftp": 262.0}, "2026-03-01"), "ride.ftp")["entries"][0]
    assert typed_since["id"] == seen["id"]
    before = stored_rows(owner)
    assert remove(api, seen, 409) == {"code": "entry_changed"}
    assert stored_rows(owner) == before
    assert key_of(remove(api, typed_since), "ride.ftp")["entries"] == []


@pytest.mark.django_db
def test_another_athletes_value_is_a_404(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    thresholds.type_in(other_athlete, EARLY, {"ride.ftp": 200.0})
    theirs = ThresholdEntry.objects.of(other_athlete).get()
    assert remove(api, {"id": theirs.pk, "value": 200.0}, 404) == {"code": "not_found"}
    assert key_of(body(api.get("thresholds")), "ride.ftp")["entries"] == []
    assert ThresholdEntry.objects.of(other_athlete).count() == 1


# --- suggestions -------------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_an_open_suggestion_says_what_and_why(api: ApiClient, owner: Athlete) -> None:
    thresholds.type_in(owner, EARLY, {"ride.ftp": 250.0})
    hard_rides(owner)
    ids = {a.start_time: a.pk for a in Activity.objects.of(owner)}
    found = offers(api)
    ftp = found["ride.ftp"]
    assert ftp["value"] > 250.0
    assert (ftp["in_force"], ftp["step_before"]) == (250.0, None)
    assert (ftp["made_on"], ftp["since"], ftp["back_dated"]) == ("2026-03-09", "2026-03-09", False)
    assert (ftp["confidence"], ftp["basis"]) == ("high", "best_20min_power_x095")
    assert (ftp["needs"], ftp["fits"]) == (None, True)
    assert {(e["workout_id"], e["day"], e["sport"], e["hard"]) for e in ftp["evidence"]} == {
        (ids[T0], "2026-03-02", "ride", True), (ids[T0 + days(2)], "2026-03-04", "ride", True),
        (ids[T0 + days(4)], "2026-03-06", "ride", True)}
    assert all(290 < e["best_20min_power_w"] < 310 and e["best_3min_speed_mps"] is None
               for e in ftp["evidence"])
    # A first max heart rate always says that it may be under his real one, and counts from the first day.
    top = found["ride.max_hr"]
    assert "first_max_hr" in top["warnings"]
    assert (top["in_force"], top["back_dated"], top["since"]) == (None, True, "2026-02-22")
    assert "first_max_hr" not in ftp["warnings"]


@pytest.mark.django_db
def test_a_workout_without_a_file_at_the_same_instant_is_not_in_the_way(api: ApiClient,
                                                                        owner: Athlete) -> None:
    """A watch's file and an entry without a file of the same workout stay two workouts, often with one
    start: the suggestions rest on the one with a file."""
    hard_rides(owner)
    before = {which: offers(api, which) for which in ("open", "steps")}
    make(owner, hand_workout(start=T0))
    assert {which: offers(api, which) for which in ("open", "steps")} == before


@pytest.mark.django_db
def test_a_max_heart_rate_that_is_not_the_first_has_no_first_warning(api: ApiClient, owner: Athlete) -> None:
    thresholds.type_in(owner, EARLY, {"ride.max_hr": 150.0})
    hard_rides(owner)
    top = offers(api)["ride.max_hr"]
    assert top["in_force"] == 150.0
    assert "first_max_hr" not in top["warnings"]


@pytest.mark.django_db
def test_accepting_one_changes_that_one_only(api: ApiClient, owner: Athlete) -> None:
    thresholds.type_in(owner, EARLY, {"ride.ftp": 250.0})
    hard_rides(owner)
    ftp = offers(api)["ride.ftp"]
    page = post(api, "thresholds/accept", {"offers": "open", "accept": [ref(ftp)]})
    found = key_of(page, "ride.ftp")
    assert [(e["value"], e["since"], e["accepted"], e["made_on"]) for e in found["entries"]][1] == (
        ftp["value"], "2026-03-09", True, "2026-03-09")
    assert found["in_force"]["source"] == "accepted"
    assert key_of(page, "ride.max_hr")["in_force"] is None  # suggested too, and not touched
    assert set(offers(api)) == {"ride.max_hr"}
    # Pressed twice (or in another tab): it is no longer made.
    assert post(api, "thresholds/accept", {"offers": "open", "accept": [ref(ftp)]}, 409) == {
        "code": "suggestion_gone"}


@pytest.mark.django_db
def test_what_he_saw_is_what_he_accepts(api: ApiClient, owner: Athlete) -> None:
    """A suggestion that is another by now (a workout came in between) is not accepted under its old name."""
    thresholds.type_in(owner, EARLY, {"ride.ftp": 250.0})
    hard_rides(owner)
    ftp = offers(api)["ride.ftp"]
    store_and_process(owner, ridden(T0 + days(5), watts=330))
    before = stored_rows(owner)
    for sent in (ref(ftp), {**ref(ftp), "value": 700.0}, {**ref(ftp), "key": "run.max_hr"}):
        assert post(api, "thresholds/accept", {"offers": "open", "accept": [sent]}, 409) == {
            "code": "suggestion_gone"}
        assert post(api, "thresholds/dismiss", {"offers": "open", "dismiss": sent}, 409) == {
            "code": "suggestion_gone"}
    assert stored_rows(owner) == before
    assert not Dismissal.objects.of(owner).exists()


@pytest.mark.django_db
def test_a_threshold_heart_rate_is_accepted_with_the_max_it_needs(api: ApiClient, owner: Athlete) -> None:
    thresholds.type_in(owner, EARLY, {"ride.max_hr": 155.0})
    hard_rides(owner)
    found = offers(api)
    thr, top = found["ride.threshold_hr"], found["ride.max_hr"]
    assert thr["value"] > 155.0
    assert "accept_with_max_hr" in thr["warnings"]
    assert (thr["needs"], thr["fits"]) == (ref(top), True)
    before = stored_rows(owner)
    assert post(api, "thresholds/accept", {"offers": "open", "accept": [ref(thr)]}, 409) == {
        "code": "threshold_not_under_max"}
    assert stored_rows(owner) == before
    page = post(api, "thresholds/accept", {"offers": "open", "accept": [ref(thr), thr["needs"]]})
    assert key_of(page, "ride.threshold_hr")["in_force"]["value"] == thr["value"]
    assert key_of(page, "ride.max_hr")["in_force"]["value"] == top["value"]


@pytest.mark.django_db
def test_there_is_no_way_to_accept_a_list(api: ApiClient, owner: Athlete) -> None:
    hard_rides(owner)
    found = [ref(o) for o in offers(api).values()]
    assert len(found) == 2  # the FTP and the max heart rate: they don't belong together
    assert post(api, "thresholds/accept", {"offers": "open", "accept": found}, 409) == {
        "code": "one_at_a_time"}
    assert post(api, "thresholds/accept", {"offers": "open", "accept": [*found, found[0]]}, 422)[
        "code"] == "invalid_request"
    assert post(api, "thresholds/accept", {"offers": "open", "accept": [found[0]] * 2}, 409) == {
        "code": "one_at_a_time"}
    assert stored_rows(owner) == []


@pytest.mark.django_db
def test_not_now_is_for_90_days(api: ApiClient, owner: Athlete, clock_at: Clock) -> None:
    thresholds.type_in(owner, EARLY, {"ride.ftp": 250.0})
    hard_rides(owner)
    answer = api.call("post", "thresholds/dismiss",
                      {"offers": "open", "dismiss": ref(offers(api)["ride.ftp"])})
    assert (answer.status_code, answer.content) == (204, b"")
    assert Dismissal.objects.of(owner).get().at == NOW
    assert "ride.ftp" not in offers(api)
    assert queued() == []  # no load changes
    # The same rides, still in the 90-day window of a Monday 89 days on? No: a new pair of them.
    store_and_process(owner, ridden(NOW + days(80)), ridden(NOW + days(81)))
    clock_at(NOW + days(89))
    assert "ride.ftp" not in offers(api)
    clock_at(NOW + days(91))
    assert "ride.ftp" in offers(api)


@pytest.mark.django_db
def test_the_steps_of_the_past_one_by_one(api: ApiClient, owner: Athlete) -> None:
    """Two seasons: a first value in the first, a rise in the second. Each is accepted or not by itself."""
    hard_rides(owner, T0 - days(420), watts=240, bpm=170)
    hard_rides(owner, T0 - days(210), watts=300, bpm=182)
    items = body(api.get("thresholds/offers", offers="steps"))["items"]
    assert items == sorted(items, key=lambda o: o["made_at"])
    low, high = [o for o in items if o["key"] == "ride.ftp"]
    assert (low["step_before"], low["in_force"], low["back_dated"]) == (None, None, True)
    # The step before it is what it is compared with; nothing is in force: he accepted nothing yet.
    assert (high["step_before"], high["in_force"]) == (low["value"], None)
    assert all("first_max_hr" in o["warnings"] for o in items if o["key"] == "ride.max_hr")

    page = post(api, "thresholds/accept", {"offers": "steps", "accept": [ref(low)]})
    assert [e["value"] for e in key_of(page, "ride.ftp")["entries"]] == [low["value"]]
    again = [o for o in body(api.get("thresholds/offers", offers="steps"))["items"]
             if o["key"] == "ride.ftp"]
    assert [(o["value"], o["in_force"]) for o in again] == [(high["value"], low["value"])]
    # "Not now" on a step: at its own Monday, so it is left out of the past.
    assert api.call("post", "thresholds/dismiss",
                    {"offers": "steps", "dismiss": ref(high)}).status_code == 204
    assert Dismissal.objects.of(owner).get().at == datetime.fromisoformat(high["made_at"])
    assert ref(high) not in [ref(o) for o in
                             body(api.get("thresholds/offers", offers="steps"))["items"]]


@pytest.mark.django_db
def test_another_athletes_workouts_make_no_suggestion(api: ApiClient, owner: Athlete,
                                                      other_athlete: Athlete) -> None:
    hard_rides(other_athlete)
    assert (offers(api), offers(api, "steps")) == ({}, {})
    theirs = thresholds.open_suggestions(other_athlete, NOW)[0]
    sent = {"key": theirs.key, "made_at": theirs.made_at.isoformat(), "value": theirs.value}
    assert post(api, "thresholds/accept", {"offers": "open", "accept": [sent]}, 409) == {
        "code": "suggestion_gone"}


def test_the_contracts_words_are_the_engines() -> None:
    """Every warning and basis a suggestion can carry has a word in the contract."""
    never = {estimates.WARN_NO_HARD_EFFORT, estimates.WARN_NOT_ESTABLISHED, estimates.WARN_SWIM_RESTS}
    engines = {value for module in (estimates, resting) for name, value in vars(module).items()
               if name.startswith("WARN_")} - never
    assert {w.value for w in ThresholdWarning} == engines | {suggestions.WARN_WITH_MAX,
                                                             thresholds_read.WARN_FIRST_MAX}
    bases = {value for module in (estimates, resting) for name, value in vars(module).items()
             if name.startswith("BASIS_")}
    assert {b.value for b in ThresholdBasis} == bases - {estimates.BASIS_CSS_FIT}  # never above low
    assert {c.value for c in ThresholdConfidence} == set(CONFIDENCES)
    assert [f.value for f in RestingFiles] == [f.value for f in watch_values.FilesRead]
    assert set(thresholds.LIMITS) == set(ALL_KEYS)


# --- two changes, busy, queries, logs ----------------------------------------------------------------------


def fresh_loads(owner: Athlete) -> dict[datetime, tuple[str, float]]:
    """What every load is when it is worked out from nothing with the thresholds as they are."""
    recompute.recompute_stale(owner.pk, everything=True)
    run_jobs()
    return points(owner)


@pytest.mark.django_db
def test_two_changes_in_a_row_end_right(api: ApiClient, owner: Athlete) -> None:
    store_and_process(owner, *(ride(T0 + days(n)) for n in range(5)), run(T0 + days(5)))
    type_in(api, {"ride.ftp": 250.0}, "2026-03-04")
    type_in(api, {"ride.ftp": 230.0, "run.critical_speed": 3.4}, None)
    assert LoadRecomputeMark.objects.of(owner).get().since == thresholds.FROM_THE_START
    assert run_jobs() >= 2
    assert not LoadRecomputeMark.objects.of(owner).exists()
    found = points(owner)
    assert found == fresh_loads(owner)
    assert found[T0][1] > found[T0 + days(4)][1]  # 230 W before the 4th, 250 W from it on


@pytest.mark.django_db
def test_a_change_during_a_recompute_ends_right(owner: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """The recompute works in parts and lets go of the lock between them. Planted after the second part: a
    change from before where it has come to, and one from after it."""
    monkeypatch.setattr(recompute, "LOAD_BATCH", 2)
    store_and_process(owner, *(ride(T0 + days(n)) for n in range(6)), ride(T0 + days(6)))
    thresholds.type_in(owner, EARLY, {"ride.ftp": 250.0})
    real = recompute._recompute_part
    marks: list[datetime | None] = []

    def part(athlete_id: int) -> recompute.LoadRecompute | None:
        done = real(athlete_id)
        mark = LoadRecomputeMark.objects.of(owner).first()
        marks.append(None if mark is None else mark.since)
        if len(marks) == 2:
            thresholds.type_in(owner, T0 + days(1), {"ride.ftp": 220.0})
        if len(marks) == 3:
            thresholds.type_in(owner, T0 + days(5), {"ride.ftp": 280.0})
        return done

    monkeypatch.setattr(recompute, "_recompute_part", part)
    run_jobs()
    monkeypatch.undo()
    assert marks[:3] == [T0 + days(2), T0 + days(4), T0 + days(3)]  # 0-1, 2-3, then again from day 1
    assert not LoadRecomputeMark.objects.of(owner).exists()
    found = points(owner)
    assert len({value for _, value in found.values()}) == 3  # 250, 220 and 280 W
    assert found == fresh_loads(owner)


class Killed(BaseException):
    """The worker is gone in the middle of its job."""


def cut_off_after(monkeypatch: pytest.MonkeyPatch, parts: int, owner: Athlete) -> None:
    """The load job, cut off after so many parts, and never taken up again (its row is lost)."""
    real, done = recompute._recompute_part, []

    def part(athlete_id: int) -> recompute.LoadRecompute | None:
        if len(done) == parts:
            raise Killed
        done.append(1)
        return real(athlete_id)

    with monkeypatch.context() as patch, connection.cursor() as cursor:
        patch.setattr(recompute, "_recompute_part", part)
        cursor.execute("DELETE FROM procrastinate_jobs WHERE task_name = %s", [RECOMPUTE_LOAD_TASK])
        with pytest.raises(Killed):
            recompute.recompute_marked_load(owner.pk)


@pytest.mark.django_db
@pytest.mark.parametrize("by", ["update", "a change from today on"])
def test_a_recompute_that_was_cut_off_is_finished(api: ApiClient, owner: Athlete, by: str,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recompute, "LOAD_BATCH", 2)
    store_and_process(owner, *(ride(T0 + days(n)) for n in range(6)))
    type_in(api, {"ride.ftp": 250.0}, None)
    cut_off_after(monkeypatch, 1, owner)
    assert sorted(m for m, _ in points(owner).values()) == ["fallback"] * 4 + ["power"] * 2
    if by == "update":
        recompute.recompute_stale(owner.pk)  # what every update runs
    else:
        type_in(api, {"swim.css": 1.2}, "2026-03-18")  # no workout from that day on
    run_jobs()
    assert not LoadRecomputeMark.objects.of(owner).exists()
    assert {m for m, _ in points(owner).values()} == {"power"}


@pytest.mark.django_db
def test_a_load_lost_with_its_streams_is_read_again_though_the_job_never_ends(
        api: ApiClient, owner: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recompute, "LOAD_BATCH", 2)
    store_and_process(owner, *(ride(T0 + days(n)) for n in range(6)))
    type_in(api, {"ride.ftp": 250.0}, None)
    first = Activity.objects.of(owner).earliest("start_time")
    files.absolute(first.streams_path).write_bytes(b"")
    cut_off_after(monkeypatch, 1, owner)
    assert not ActivityLoad.objects.of(owner).filter(activity=first).exists()
    LoadRecomputeMark.objects.of(owner).delete()  # so only the job saved with the part can do it
    run_jobs()
    assert ActivityLoad.objects.of(owner).filter(activity=first).get().picked_method == "power"


@pytest.mark.django_db
def test_workouts_that_start_at_one_instant_stay_together(owner: Athlete,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recompute, "LOAD_BATCH", 1)
    store_and_process(owner, ride(T0), run(T0), ride(T0 + days(1)))
    assert Activity.objects.of(owner).count() == 3
    LoadRecomputeMark.objects.create(athlete=owner, since=EARLY)
    assert recompute._recompute_part(owner.pk) == recompute.LoadRecompute(done=2)
    assert LoadRecomputeMark.objects.of(owner).get().since == T0 + days(1)
    assert recompute.recompute_marked_load(owner.pk) == recompute.LoadRecompute(done=1)
    assert not LoadRecomputeMark.objects.of(owner).exists()


@pytest.mark.django_db(transaction=True)
def test_a_change_waits_a_few_seconds_for_the_lock_then_says_busy(
        api: ApiClient, owner: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    thresholds.type_in(owner, EARLY, {"ride.ftp": 250.0})
    entry = ThresholdEntry.objects.of(owner).get()
    any_ref = {"key": "ride.ftp", "made_at": "2026-03-08T23:00:00Z", "value": 280.0}
    monkeypatch.setattr(processing, "EDIT_LOCK_WAIT_S", 0.2)
    holder = holding_the_lock(owner)
    try:
        for method, path, sent in (
                ("post", "entries", {"since": None, "values": [{"key": "ride.ftp", "value": 200.0}]}),
                ("post", "accept", {"offers": "open", "accept": [any_ref]}),
                ("post", "dismiss", {"offers": "open", "dismiss": any_ref}),
                ("post", "remove", {"id": entry.pk, "value": 250.0})):
            started = time.monotonic()
            assert body(api.call(method, f"thresholds/{path}", sent), 409) == {"code": "busy"}
            assert 0.2 <= time.monotonic() - started < 3.0
    finally:
        holder.rollback()
        holder.close()
    assert [e.value for e in history.entries_of(owner)] == [250.0]


@pytest.mark.django_db
def test_the_queries_of_the_page(api: ApiClient, owner: Athlete) -> None:
    """The same number whatever there is: the sign-in's, the home zone and the entries; for a list of
    suggestions the curves, the history, the dismissals, the workouts they rest on, whether every file was
    looked at for the resting heart rate (asked for the answer, and where the list is made) and what the watch
    wrote."""
    thresholds.type_in(owner, EARLY, {"ride.ftp": 250.0})
    hard_rides(owner)

    def count(path: str, **params: Any) -> int:
        with CaptureQueriesContext(connection) as context:
            body(api.get(path, **params))
        return len(context.captured_queries)

    before = (count("thresholds"), count("thresholds/offers", offers="open"),
              count("thresholds/offers", offers="steps"))
    thresholds.type_in(owner, T0, {"run.max_hr": 190.0, "ride.ftp": 255.0, "swim.css": 1.1})
    store_and_process(owner, *(ride(T0 - days(n * 30), hard_watts=250 + n) for n in range(1, 6)))
    after = (count("thresholds"), count("thresholds/offers", offers="open"),
             count("thresholds/offers", offers="steps"))
    assert before == after == (3, 11, 11)


@pytest.mark.django_db
def test_no_value_and_no_day_reaches_a_log(api: ApiClient, owner: Athlete,
                                           caplog: pytest.LogCaptureFixture) -> None:
    hard_rides(owner)
    caplog.clear()
    caplog.set_level(logging.DEBUG)
    page = type_in(api, {"ride.ftp": 243.25, "ride.max_hr": 197.0}, "2026-02-11")
    type_in(api, {"ride.ftp": 9243.25}, "2026-02-11", 422)
    type_in(api, {"ride.threshold_hr": 198.0}, "2026-02-12", 422)
    found = offers(api)["ride.ftp"]
    offers(api, "steps")
    post(api, "thresholds/dismiss", {"offers": "open", "dismiss": ref(found)}, 204)
    post(api, "thresholds/accept", {"offers": "open", "accept": [ref(found)]}, 409)
    entry = key_of(page, "ride.max_hr")["entries"][0]
    remove(api, {**entry, "value": 244.25}, 409)
    remove(api, entry)
    run_jobs()
    written = "\n".join(r.getMessage() for r in caplog.records
                        if r.name != "django.db.backends")  # the SQL, at DEBUG only: never in the app's logs
    markers = ("243.25", "244.25", "197.0", "198.0", "2026-02-1", "2026-03-0",
               str(found["value"])[:6], "ride.ftp", "max_hr")
    assert [m for m in markers if m in written] == []
    assert "load recomputed for 7 activities" in written
    assert date(2026, 2, 11) == date.fromisoformat(
        key_of(body(api.get("thresholds")), "ride.ftp")["entries"][0]["since"])
