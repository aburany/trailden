"""``GET home``: the first page's one answer. Its numbers are the pages' own, **to the digit**: this week
and the usual one against the calendar's answers, fitness against ``GET fitness``, the records against
``GET records`` and ``records/check``, the streak against ``GET streaks``. Then what it leaves out, whose it
is, what it logs, and how much it asks the database. The season is planted, the swims go through the real
path. Every value is made up.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

import pytest
from api_helpers import API, ApiClient, history_plan, load_history
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from test_training_records_check import lengths_swim, old_swim, stored
from test_training_records_page import D0, NOW, season
from training_helpers import T0, days, plant_workouts
from withings_world import night, seal_nights

from trailden_web.api.core import UNKNOWN_VALUE
from trailden_web.api.schemas import Sport
from trailden_web.api.schemas_home import HomeCardKey, HomeMeasure
from trailden_web.core.models import Athlete
from trailden_web.training import fitness, home_cards, locks, processing, progress, records, weight
from trailden_web.training.codes import HOME_CARD_KEYS, RECORDS_FINE, RECORDS_LEFT_OUT, SyncResult
from trailden_web.training.models import (
    Activity,
    GarminSync,
    HomeCard,
    HomeSnooze,
    RecordsRecomputeMark,
    WithingsLink,
)

FRIDAY = 95  # the season's day 95 (D0 is a Monday): "today" of these tests
TODAY = D0 + timedelta(days=FRIDAY)


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, (answer.status_code, answer.content[:300])
    assert answer["Content-Type"] == "application/json; charset=utf-8"
    assert answer["Cache-Control"] == "no-store"
    return json.loads(answer.content)


def with_fitness(athlete: Athlete) -> None:
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        fitness.recompute_from(athlete.pk, None)


@pytest.fixture
def planted(owner: Athlete, clock_at: Callable[[datetime], None]) -> dict[int, tuple[int, str]]:
    """The season up to its day 95 (nothing on it: a Friday), and its fitness rows."""
    now = NOW - timedelta(days=99 - FRIDAY)
    found = plant_workouts(owner, D0, [w for w in season() if w[0] <= FRIDAY], now=now)
    with_fitness(owner)
    clock_at(now)
    return found


def calendar_weeks(api: ApiClient) -> dict[str, dict[str, Any]]:
    """Every week the calendar's pages show around the last months, by its Monday."""
    weeks: dict[str, dict[str, Any]] = {}
    month: str | None = None
    for _ in range(4):
        found = body(api.get("calendar", **({} if month is None else {"month": month})))
        weeks.update({week["start"]: week for week in found["weeks"]})
        month = found["prev"]
    return weeks


@pytest.mark.django_db
def test_this_week_is_the_calendars_week(api: ApiClient, planted: dict[int, tuple[int, str]]) -> None:
    week = body(api.get("home"))["week"]
    theirs = calendar_weeks(api)[week["start"]]
    assert {name: week[name] for name in theirs["totals"]} == theirs["totals"]
    assert week["workouts"] == 3
    assert week["load_points"] > 0
    by_sport: dict[str, float] = {}
    for workout in (w for day in theirs["days"] for w in day["workouts"]):
        by_sport[workout["sport"]] = by_sport.get(workout["sport"], 0.0) + (workout["distance_m"] or 0.0)
    assert {s["sport"]: s["distance_m"] for s in week["sports"]} == {
        sport: distance for sport, distance in by_sport.items() if distance}


@pytest.mark.django_db
def test_the_usual_week_is_the_middle_of_the_calendars_weeks(api: ApiClient,
                                                            planted: dict[int, tuple[int, str]]) -> None:
    """Worked out again from the calendar's own answers: each of the 8 weeks before, Monday to Friday."""
    week = body(api.get("home"))["week"]
    weeks = calendar_weeks(api)
    monday = date.fromisoformat(week["start"])
    past = []
    for n in range(1, 9):
        cells = weeks[(monday - timedelta(weeks=n)).isoformat()]["days"][:5]
        past.append([w for cell in cells for w in cell["workouts"]])
    assert week["weeks"] == 8
    assert week["through"] == TODAY.isoformat()
    assert week["usual"] == {
        "workouts": median(len(listed) for listed in past),
        "moving_s": median(sum(w["moving_s"] for w in listed) for listed in past),
        "load_points": median(sum(w["load_points"] for w in listed) for listed in past), "pending": 0}
    run, = (s for s in week["sports"] if s["sport"] == "run")
    assert run["usual_distance_m"] == median(
        sum(w["distance_m"] for w in listed if w["sport"] == "run") for listed in past)
    assert run["usual_distance_m"] > 0


@pytest.mark.django_db
def test_fitness_is_the_fitness_pages_answer(api: ApiClient, planted: dict[int, tuple[int, str]]) -> None:
    found = body(api.get("home"))["fitness"]
    first = TODAY - timedelta(days=41)
    assert found == body(api.get("fitness", first=first.isoformat(), last=TODAY.isoformat(), scope="all"))
    assert found["days"][-1] == TODAY.isoformat()
    assert len(found["days"]) == 42
    assert found["fitness"][-1] is not None


@pytest.mark.django_db
def test_the_latest_are_the_lists_and_the_streak_the_records_pages(
        api: ApiClient, planted: dict[int, tuple[int, str]]) -> None:
    found = body(api.get("home"))
    assert found["latest"] == body(api.get("workouts", limit=5))["items"]
    streaks = body(api.get("streaks"))
    assert (found["streak_weeks"], found["this_week_counts"]) == (
        streaks["weeks_current"], streaks["this_week_counts"])
    assert found["streak_weeks"]["length"] == 14
    counting = {d["day"] for d in found["days"] if d["counts"]}
    back = date.fromisoformat(streaks["days_current"]["last_day"])
    for n in range(streaks["days_current"]["length"]):  # the streak of days is these squares
        assert (back - timedelta(days=n)).isoformat() in counting
    assert (back - timedelta(days=streaks["days_current"]["length"])).isoformat() not in counting


@pytest.mark.django_db
def test_the_records_are_the_records_pages(api: ApiClient, planted: dict[int, tuple[int, str]]) -> None:
    found = body(api.get("home"))
    page = {(s["sport"], e["effort"]): e["entries"] for s in body(api.get("records"))["sports"]
            for e in s["efforts"]}
    since = TODAY - timedelta(days=found["records_days"] - 1)
    expected = {key for key, entries in page.items() if date.fromisoformat(entries[0]["day"]) >= since}
    holds = Counter(page[key][0]["workout_id"] for key in expected)
    assert expected
    assert found["records_more"] == 0
    assert {r["workout"]["id"]: r["others"] + 1 for r in found["records"]} == holds
    for row in found["records"]:
        r = row["best"]
        first, second = page[(r["sport"], r["effort"])][:2]
        assert row["workout"] == body(api.get(f"workouts/{first['workout_id']}"))["workout"]
        assert {name: r[name] for name in ("value", "unit", "race_clock_s", "day")} == {
            name: first[name] for name in ("value", "unit", "race_clock_s", "day")}
        # In this season every record beat the one before, which is now the second of the page's list.
        assert (r["before_value"], r["before_day"]) == (second["value"], second["day"])
        assert (r["compared_value"], r["compared_before"]) == (r["value"], r["before_value"])


def doubted(check: dict[str, Any]) -> set[int]:
    """The workouts the records page has a reason for, of the records they hold."""
    return {s["workout_id"] for s in check["suspects"] if any(r["reasons"] for r in s["records"])}


@pytest.mark.django_db
def test_the_records_a_page_would_check_are_marked_and_counted(api: ApiClient, owner: Athlete,
                                                              clock_at: Callable[[datetime], None]) -> None:
    lengths, fast, long_ = stored(owner, lengths_swim(T0), old_swim(T0 + days(1), 1.6, 300),
                                  old_swim(T0 + days(2), 1.0, 1500))
    clock_at(T0 + days(3))

    def held() -> tuple[dict[str, Any], dict[int, bool]]:
        found = body(api.get("home"))
        return found, {r["workout"]["id"]: r["to_check"] for r in found["records"]}

    found, marked = held()
    check = body(api.get("records/check"))
    assert found["records_to_check"] == len(check["suspects"]) == 3
    assert True in marked.values()
    assert marked == {pk: pk in doubted(check) for pk in marked}
    # "It's fine" and "Leave out" follow the records page: off the count at once, and once the records are
    # worked out a left-out swim holds none.
    processing.set_records_choice(owner.pk, fast.pk, RECORDS_LEFT_OUT)
    processing.set_records_choice(owner.pk, long_.pk, RECORDS_FINE)
    found, _ = held()
    assert found["records_to_check"] == len(body(api.get("records/check"))["suspects"]) == 1
    assert found["pending"] is True
    with transaction.atomic():
        locks.lock_athlete(owner.pk)
        records.recompute(owner.pk)
    found, marked = held()
    assert fast.pk not in marked
    assert lengths.pk in marked
    assert marked == {pk: pk in doubted(body(api.get("records/check"))) for pk in marked}


@pytest.mark.django_db
def test_an_empty_app_and_what_is_still_worked_out(api: ApiClient, owner: Athlete,
                                                   clock_at: Callable[[datetime], None]) -> None:
    clock_at(datetime.fromisoformat("2026-03-12T12:00:00+00:00"))
    found = body(api.get("home"))
    assert (found["latest"], found["records"], found["week"]["usual"]) == ([], [], None)
    assert found["pending"] is False
    assert found["fitness"]["days"] == []
    assert found["streak_weeks"]["length"] == 0
    load_history(owner, history_plan()[:-1])  # a pending run on Tuesday, a file waiting
    found = body(api.get("home"))
    assert (found["week"]["workouts"], found["week"]["pending"], found["pending"]) == (1, 1, True)
    assert found["latest"][0]["pending"] is True
    assert found["latest"][0]["moving_s"] is None


@pytest.mark.django_db
def test_never_another_athletes(api: ApiClient, other_athlete: Athlete,
                                clock_at: Callable[[datetime], None]) -> None:
    plant_workouts(other_athlete, D0, [w for w in season() if w[0] <= FRIDAY], now=NOW)
    with_fitness(other_athlete)
    clock_at(NOW - timedelta(days=99 - FRIDAY))
    found = body(api.get("home"))
    assert (found["latest"], found["records"]) == ([], [])
    assert (found["week"]["workouts"], found["week"]["weeks"]) == (0, 0)
    assert found["fitness"]["days"] == []
    assert found["streak_weeks"]["length"] == 0
    assert not any(d["workouts"] for d in found["days"])


@pytest.mark.django_db
def test_a_sport_no_longer_known_is_left_out_and_logged(api: ApiClient, planted: dict[int, tuple[int, str]],
                                                        caplog: pytest.LogCaptureFixture,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    from trailden_web.api import home as home_api

    whole = body(api.get("home"))
    runs = sum(r["best"]["sport"] == "run" for r in whole["records"]) + 1  # and the week's own row
    known = home_api.as_known
    monkeypatch.setattr(home_api, "as_known",
                        lambda kind, value: None if value == Sport.RUN else known(kind, value))
    with caplog.at_level(logging.WARNING):
        found = body(api.get("home"))
    bests = [row["best"] for row in found["records"]]
    assert "run" not in {r["sport"] for r in (*bests, *found["week"]["sports"])}
    lines = [r.getMessage() for r in caplog.records]
    assert lines == [f"api: home: {runs} stored sport value(s) no longer known, left out ({UNKNOWN_VALUE})"]


@pytest.mark.django_db
def test_nothing_of_it_reaches_a_log(api: ApiClient, planted: dict[int, tuple[int, str]],
                                     caplog: pytest.LogCaptureFixture,
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """Neither when it answers nor when it fails in the middle: no day, no id, no value, no name."""
    from trailden_web.training import records_read

    newest = max(planted)
    processing.save_edit(Activity.objects.get(pk=newest), name="Mornington-Zebra-88", sport_override="",
                         rpe=None)
    with caplog.at_level(logging.DEBUG):
        found = body(api.get("home"))
        monkeypatch.setattr(records_read, "streaks", lambda *_, **__: 1 / 0)
        failed = api.get("home")
    assert found["latest"][0]["name"] == "Mornington-Zebra-88"
    assert failed.status_code == 500
    assert json.loads(failed.content)["code"] == "internal_error"
    assert not json.loads(failed.content).get("detail")
    said = caplog.text + "".join(repr(r.args) for r in caplog.records)
    assert "ZeroDivisionError" in said
    values = [repr(r["best"]["value"]) for r in found["records"]] + [repr(found["week"]["load_points"])]
    for marker in ("Mornington", TODAY.isoformat(), found["latest"][0]["day"], f"/workouts/{newest}",
                   *(v for v in values if len(v) >= 6)):
        assert marker not in said, marker


@pytest.mark.django_db
def test_it_changes_with_the_day_and_takes_no_question(api: ApiClient, planted: dict[int, tuple[int, str]],
                                                       clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW + timedelta(days=30))
    found = body(api.get("home"))
    assert found["today"] == (NOW + timedelta(days=30)).date().isoformat()
    assert (found["week"]["workouts"], found["streak_weeks"]["length"], found["records"]) == (0, 0, [])
    assert found["fitness"]["days"][-1] == found["today"]  # the rest days up to today
    assert api.call("post", "home", {}).status_code == 405


@pytest.mark.django_db
def test_a_garmin_sync_that_fails_for_over_a_day_is_named(api: ApiClient, owner: Athlete,
                                                          other_athlete: Athlete,
                                                          clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)
    assert body(api.get("home"))["sync_failing"] is False  # never turned on
    since = NOW - timedelta(days=1, minutes=1)
    row = GarminSync.objects.create(athlete=other_athlete, enabled=True, result=SyncResult.KEY_REJECTED.value,
                                    failing_since=since)
    assert body(api.get("home"))["sync_failing"] is False  # another athlete's
    row.delete()
    row = GarminSync.objects.create(athlete=owner, enabled=True, result=SyncResult.KEY_REJECTED.value,
                                    failing_since=since)
    assert body(api.get("home"))["sync_failing"] is True
    clock_at(NOW - timedelta(minutes=2))
    assert body(api.get("home"))["sync_failing"] is False  # not a whole day yet
    clock_at(NOW)
    GarminSync.objects.filter(pk=row.pk).update(enabled=False)
    assert body(api.get("home"))["sync_failing"] is False  # turned off: nothing to look at


@pytest.mark.django_db
def test_withings_that_fails_for_over_a_day_is_named(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                                     clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)
    assert body(api.get("home"))["withings_failing"] is False  # never connected
    since = NOW - timedelta(days=1, minutes=1)
    row = WithingsLink.objects.create(athlete=other_athlete, mark="made-up", result="token_rejected",
                                      failing_since=since)
    assert body(api.get("home"))["withings_failing"] is False  # another athlete's
    row.delete()
    row = WithingsLink.objects.create(athlete=owner, mark="made-up", result="token_rejected",
                                      failing_since=since)
    found = body(api.get("home"))
    assert (found["withings_failing"], found["sync_failing"]) == (True, False)
    clock_at(NOW - timedelta(minutes=2))
    assert body(api.get("home"))["withings_failing"] is False  # not a whole day yet
    clock_at(NOW)
    WithingsLink.objects.filter(pk=row.pk).update(mark="")
    assert body(api.get("home"))["withings_failing"] is False  # disconnected: nothing to look at


@pytest.mark.django_db
def test_the_queries_of_the_whole_answer(api: ApiClient, owner: Athlete, planted: dict[int, tuple[int, str]],
                                         clock_at: Callable[[datetime], None],
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """The most there can be: rest days to continue, records with one before them, swims with two clocks, a
    records mark, a night."""
    stored(owner, old_swim(NOW - timedelta(days=20), 1.2, 600), lengths_swim(NOW - timedelta(days=10)))
    RecordsRecomputeMark.objects.get_or_create(athlete=owner)
    seal_nights(owner, night(1, NOW - timedelta(hours=10), NOW - timedelta(hours=2)))
    for key in ("run", "ride", "strength", "weight"):
        home_cards.set_card(owner, key, True, now=NOW)
    # As when every file has been read for the page Progress: its words are asked for too.
    monkeypatch.setattr(progress, "unread", lambda who: Activity.objects.of(who).filter(pk=0))
    api.token()
    with CaptureQueriesContext(connection) as context:
        found = body(api.get("home"))
    bests = [row["best"] for row in found["records"]]
    assert any(r["sport"] == "swim" and r["before_value"] is not None for r in bests)
    assert len(context.captured_queries) == QUERIES, len(context.captured_queries)


# One more pair when he left workouts out of the records (their days and the home zone). The cards ask seven:
# which he has, what he said, the newest workout of each sport, two years of workouts, his weights (two), the
# nights. With a night one more: the loads of the days before it, for the line on what was unusual.
QUERIES = 36


def test_the_endpoint_is_in_the_contract() -> None:
    contract = json.loads((Path(__file__).parents[2] / "openapi.json").read_text())
    assert contract["paths"][API + "home"]["get"]["operationId"] == "home"


# ------------------------------------------------------------------ the cards and the suggestion


def cards_in(api: ApiClient) -> dict[str, Any]:
    found: dict[str, Any] = body(api.get("home"))["cards"]
    return found


def said(api: ApiClient, method: str, path: str, sent: Any, status: int = 200) -> Any:
    return body(api.call(method, path, sent), status)


def test_the_contract_names_the_apps_cards_and_measures() -> None:
    assert tuple(HomeCardKey) == HOME_CARD_KEYS
    assert tuple(HomeMeasure) == (home_cards.DISTANCE, home_cards.MOVING_TIME)


@pytest.mark.django_db
def test_a_card_comes_with_its_numbers_and_goes_again(api: ApiClient,
                                                      planted: dict[int, tuple[int, str]]) -> None:
    found = cards_in(api)
    assert found["cards"] == []
    assert found["choices"] == [{"key": key, "shown": False} for key in ("ride", "run", "strength")]
    assert found["suggestion"] == {"key": "run", "show": True, "count": 6, "of_weeks": 6}
    for _ in range(2):  # safe to repeat
        assert said(api, "put", "home/cards/run", {"shown": True}) == {"key": "run", "shown": True}
    assert said(api, "post", "home/suggestions/run/not-now", None) == {"key": "run", "shown": True}
    found = cards_in(api)
    card, = found["cards"]
    assert (card["key"], card["weight"], card["sport"]["measure"]) == ("run", None, "distance")
    # The page Records' own weeks and years of the sport, and the list's newest, to the digit.
    weeks = {t["first_day"]: t for t in body(api.get("totals", period="week", scope="sport:run"))["totals"]}
    assert len(card["sport"]["weeks"]) == 12
    for week in card["sport"]["weeks"]:
        theirs = weeks[week["start"]]
        assert (week["workouts"], week["distance_m"], week["moving_s"]) == (
            theirs["workouts"], theirs["distance_m"], theirs["moving_s"])
    years = {t["first_day"]: t for t in body(api.get("totals", period="year", scope="sport:run"))["totals"]}
    this = card["sport"]["this_year"]
    assert this["distance_m"] == years[f"{this['year']}-01-01"]["distance_m"] > 0
    assert this["through"] == TODAY.isoformat()
    assert card["sport"]["latest"] == body(api.get("workouts", sport="run", limit=1))["items"][0]
    assert found["suggestion"]["key"] != "run"
    said(api, "put", "home/cards/run", {"shown": False})
    after = cards_in(api)
    assert after["cards"] == []
    assert after["suggestion"]["key"] != "run"  # hidden by hand: quiet


@pytest.mark.django_db
def test_the_weights_card_is_the_page_weights(api: ApiClient, owner: Athlete,
                                              clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)
    for n in range(0, 100, 7):
        weight.type_in(owner, NOW.date() - timedelta(days=n), 70 + n / 100)
    assert cards_in(api)["suggestion"] == {"key": "weight", "show": True, "count": 6, "of_weeks": 6}
    said(api, "put", "home/cards/weight", {"shown": True})
    card, = cards_in(api)["cards"]
    page = body(api.get("weight"))
    assert card["sport"] is None
    assert card["weight"]["four_weeks"] == page["four_weeks"]
    assert (card["weight"]["day"], card["weight"]["kilograms"]) == (page["days"][-1], page["kilograms"][-1])
    assert card["weight"]["twelve_weeks"]["since"] == (NOW.date() - timedelta(days=84)).isoformat()


@pytest.mark.django_db
def test_not_now_and_the_next_one(api: ApiClient, owner: Athlete, planted: dict[int, tuple[int, str]],
                                  clock_at: Callable[[datetime], None]) -> None:
    seen = []
    while (one := cards_in(api)["suggestion"]) is not None:
        seen.append(one["key"])
        for _ in range(2):
            assert said(api, "post", f"home/suggestions/{one['key']}/not-now", None) == {
                "key": one["key"], "shown": False}
    assert seen == ["run", "strength", "ride"]  # in 6, 6 and 5 of the weeks; the most workouts first
    assert HomeSnooze.objects.of(owner).count() == 3
    assert HomeCard.objects.of(owner).count() == 0


@pytest.mark.django_db
def test_what_the_two_calls_refuse(api: ApiClient, owner: Athlete) -> None:
    for key in ("other", "Swim", "weights", "%20", "swim%0A", "x" * 500):
        assert said(api, "put", f"home/cards/{key}", {"shown": True}, 404) == {"code": "not_found"}
        assert said(api, "post", f"home/suggestions/{key}/not-now", None, 404) == {"code": "not_found"}
    for sent in ({}, {"shown": "true"}, {"shown": 1}, {"shown": None}, {"shown": True, "key": "run"}, []):
        assert said(api, "put", "home/cards/swim", sent, 422)["code"] == "invalid_request"
    assert HomeCard.objects.of(owner).count() == HomeSnooze.objects.of(owner).count() == 0


@pytest.mark.django_db
def test_the_cards_are_his_alone_and_nothing_is_logged(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                                       planted: dict[int, tuple[int, str]],
                                                       caplog: pytest.LogCaptureFixture) -> None:
    home_cards.set_card(other_athlete, "ride", True, now=NOW)
    with caplog.at_level(logging.DEBUG, logger="trailden_web"):
        said(api, "put", "home/cards/run", {"shown": True})
        said(api, "post", "home/suggestions/ride/not-now", None)
        found = cards_in(api)
    assert [c["key"] for c in found["cards"]] == ["run"]
    assert list(HomeCard.objects.of(other_athlete).values_list("key", flat=True)) == ["ride"]
    assert set(HomeSnooze.objects.of(owner).values_list("key", flat=True)) == {"run", "ride"}
    text = caplog.text + "".join(repr(r.args) for r in caplog.records)
    sport = found["cards"][0]["sport"]
    for marker in (sport["latest"]["day"], str(sport["this_year"]["distance_m"]),
                   str(sport["weeks"][-1]["distance_m"]), "HomeCard"):
        assert marker not in text, marker

