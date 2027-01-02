"""The page "Sleep" and its card on Home (``api/sleep.py``, ``training/sleep_page.py``,
``training/sleep.py``): the numbers against the engine and the page Fitness, what is said about last night and
when the page may ask for it, and that no number of a night is anywhere but in an answer. Every value is made
up."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from io import StringIO
from typing import Any

import pytest
from api_helpers import ApiClient
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.test.utils import CaptureQueriesContext
from fake_withings import MARKERS, Answer
from pytest_django.fixtures import Settings
from training_helpers import plant_workouts
from withings_world import START, World, night, nights_of, seal_nights, withings_server, world

from trailden_connectors.sealing import CannotOpen
from trailden_connectors.withings import Night
from trailden_web.core.models import Athlete
from trailden_web.training import (
    fitness,
    home_cards,
    home_read,
    locks,
    sealing,
    sleep_page,
    withings_state,
)
from trailden_web.training.days import set_home_zone
from trailden_web.training.models import (
    Activity,
    FitnessRecomputeMark,
    HomeCard,
    HomeSnooze,
    MatNight,
    MetricSnapshot,
    WithingsLink,
)

__all__ = ["withings_server", "world"]
pytestmark = pytest.mark.django_db
LOGGER = logging.getLogger("trailden_web.training")
TODAY = date(2026, 12, 20)
DAY = timedelta(days=1)
HOUR = 3600


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, answer.content
    return json.loads(answer.content)


def bed(days_ago: int, *, asleep_h: float = 7, up: str = "05:30", hours: float = 8, number: int | None = None,
        **more: Any) -> Night:
    """A night that ended at ``up`` (UTC) so many days before today."""
    end = datetime.fromisoformat(f"{TODAY - days_ago * DAY}T{up}+00:00")
    return night(1000 + days_ago if number is None else number, end - timedelta(hours=hours), end,
                 asleep_s=round(asleep_h * HOUR), **more)


def connected(athlete: Athlete, at: datetime = START - 30 * DAY, **more: Any) -> None:
    ok = START - timedelta(hours=11)
    WithingsLink.objects.update_or_create(athlete=athlete, defaults={
        "mark": "made-up", "account": "a", "nights_account": "a", "connected_at": at, "nights_whole_at": ok,
        "nights_until": ok, "last_run_at": ok, "last_ok_at": ok, "asked_at": ok,
        "next_at": START + timedelta(hours=12), "result": "ok", **more})


@pytest.fixture(autouse=True)
def _the_clock(clock_at: Callable[[datetime], None]) -> None:
    clock_at(START)  # Sunday 20 December 2026, 9:00 in Budapest


# ------------------------------------------------------------------ the page


def test_nothing_yet(api: ApiClient) -> None:
    found = body(api.get("sleep"))
    assert found["now"] == {"situation": "not_connected", "running": False, "look": False, "failing": False}
    assert (found["last"], found["months"], found["unreadable"]) == (None, [], 0)
    assert found["today"] == "2026-12-20"
    assert (found["first"], len(found["asleep_s"]), len(found["load"])) == ("2025-12-21", 365, 365)
    assert set(found["asleep_s"]) == {None} == set(found["load"])
    assert body(api.get("sleep/month", month="2026-12")) == {"month": "2026-12", "days": []}


def test_last_night_against_what_is_usual(api: ApiClient, owner: Athlete) -> None:
    connected(owner)
    # 6, 6.5 ... 9 hours in the seven nights before, up at 6:25 ... 6:55.
    seal_nights(owner, *(bed(n, asleep_h=5.5 + n / 2, up=f"05:{20 + 5 * n}", heart_rate=50.0 + n)
                         for n in range(1, 8)))
    seal_nights(owner, bed(0, asleep_h=7.25, up="06:10", heart_rate=48.0, wake_ups=3, deep_s=4000,
                           hrv_start=41.3))
    seal_nights(owner, night(5, START - timedelta(hours=1.5), START - timedelta(hours=1), asleep_s=1500))
    found = body(api.get("sleep"))
    assert found["now"]["situation"] == "here"
    last = found["last"]
    assert last["day"]["day"] == "2026-12-20"
    of = last["day"]["night"]
    # Up from 7:10 to 7:30 only: the half hour after it is a part of the night.
    assert (of["start"], of["end"]) == ("2026-12-19T23:10:00+01:00", "2026-12-20T08:00:00+01:00")
    assert (of["parts"], of["asleep_s"], of["wake_ups"], of["heart_rate"], of["deep_s"]) == (
        2, round(7.25 * HOUR) + 1500, None, 48.0, None)
    usual = last["usual"]
    assert usual["asleep_s"] == {"low": 6.75 * HOUR, "middle": 7.5 * HOUR, "high": 8.25 * HOUR, "nights": 7}
    assert usual["heart_rate"] == {"low": 52.5, "middle": 54.0, "high": 55.5, "nights": 7}
    assert (usual["end"]["middle"], usual["start"]["middle"]) == (6 * 60 + 40, -80)
    assert usual["deep_s"] is None  # no night before has it


def test_a_year_of_nights_with_each_days_training_load(api: ApiClient, owner: Athlete) -> None:
    connected(owner)
    seal_nights(owner, *(bed(n, asleep_h=6 + n % 3) for n in range(0, 400) if n % 7))
    plant_workouts(owner, TODAY - 90 * DAY, [(n, "ride", 40.0 + n, 30_000.0, 3600, 200.0)
                                             for n in range(0, 91, 3)], now=START)
    with transaction.atomic():
        locks.lock_athlete(owner.pk)
        fitness.recompute_from(owner.pk, None)
    found = body(api.get("sleep"))
    first = date.fromisoformat(found["first"])
    shown = {first + n * DAY: value for n, value in enumerate(found["asleep_s"]) if value is not None}
    assert shown == {TODAY - n * DAY: (6 + n % 3) * HOUR for n in range(0, 365) if n % 7}
    chart = body(api.get("fitness", first=found["first"], last=found["today"], scope="all"))
    theirs = dict(zip(chart["days"], chart["load"], strict=True))
    ours = {(first + n * DAY).isoformat(): value
            for n, value in enumerate(found["load"]) if value is not None}
    assert ours == theirs
    assert sum(value > 0 for value in ours.values()) == 31
    assert found["months"][0] == {"month": "2026-12", "days": 17}
    assert sum(month["days"] for month in found["months"]) == sum(1 for n in range(400) if n % 7)


def test_a_month_with_its_naps(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, bed(0), bed(19), bed(20),
                night(1, *(datetime(2026, 12, 5, hour, tzinfo=UTC) for hour in (13, 14)), asleep_s=3000),
                # Awake again within the hour: one night, from November into December.
                night(2, datetime(2026, 11, 30, 21, tzinfo=UTC), datetime(2026, 11, 30, 23, 30, tzinfo=UTC)))
    found = body(api.get("sleep/month", month="2026-12"))
    assert [(one["day"], one["night"] is not None, len(one["naps"])) for one in found["days"]] == [
        ("2026-12-20", True, 0), ("2026-12-05", False, 1), ("2026-12-01", True, 0)]
    assert found["days"][1]["naps"][0] == {"start": "2026-12-05T14:00:00+01:00",
                                           "end": "2026-12-05T15:00:00+01:00", "asleep_s": 3000,
                                           "nap": True}
    assert [one["day"] for one in body(api.get("sleep/month", month="2026-11"))["days"]] == ["2026-11-30"]
    for month in ("2026-13", "2026-00", "0001-01"):
        assert body(api.get("sleep/month", month=month), 422)["code"] == "month_refused"
    for month in ("", "2026", "2026-1", "x"):
        assert api.get("sleep/month", month=month).status_code == 422


def test_the_other_half_of_a_broken_night_is_no_nap(api: ApiClient, owner: Athlete) -> None:
    """Up for 65 minutes: two sleeps, and the shorter one is over three hours."""
    hours = ((21, 0), (25, 0)), ((26, 5), (29, 30))
    seal_nights(owner, *(night(n, *(datetime(2026, 12, 14, tzinfo=UTC) + timedelta(hours=h, minutes=m)
                                    for h, m in one)) for n, one in enumerate(hours, 1)))
    [found] = body(api.get("sleep/month", month="2026-12"))["days"]
    assert found["night"]["end"] == "2026-12-15T02:00:00+01:00"
    assert [(one["start"], one["nap"]) for one in found["naps"]] == [("2026-12-15T03:05:00+01:00", False)]


def test_a_night_is_on_the_clock_of_where_he_slept(api: ApiClient, owner: Athlete) -> None:
    """A trip: 23:00 to 7:00 in New York is a night of that day there, on whatever day it is at home."""
    seal_nights(owner, night(1, datetime(2026, 12, 11, 4, tzinfo=UTC), datetime(2026, 12, 11, 12, tzinfo=UTC),
                             zone="America/New_York"),
                night(2, datetime(2026, 12, 15, 14, tzinfo=UTC), datetime(2026, 12, 15, 22, tzinfo=UTC),
                      zone="Asia/Tokyo"),
                night(3, datetime(2026, 12, 12, 22, tzinfo=UTC), datetime(2026, 12, 13, 6, tzinfo=UTC),
                      zone="No/Such_Zone"),
                night(4, datetime(2026, 12, 17, 22, tzinfo=UTC), datetime(2026, 12, 18, 6, tzinfo=UTC),
                      zone=None))

    def shown() -> list[str]:
        return [one["night"]["start"] for one in body(api.get("sleep/month", month="2026-12"))["days"]]

    assert shown() == ["2026-12-17T23:00:00+01:00", "2026-12-15T23:00:00+09:00", "2026-12-12T23:00:00+01:00",
                       "2026-12-10T23:00:00-05:00"]
    assert [one["day"] for one in body(api.get("sleep/month", month="2026-12"))["days"]] == [
        "2026-12-18", "2026-12-16", "2026-12-13", "2026-12-11"]
    set_home_zone(owner, "Europe/London")  # only the two without a zone of their own follow
    assert shown() == ["2026-12-17T22:00:00Z", "2026-12-15T23:00:00+09:00", "2026-12-12T22:00:00Z",
                       "2026-12-10T23:00:00-05:00"]


# ------------------------------------------------------------------ last night


@pytest.mark.parametrize(("hour", "last", "link", "situation", "look"), [
    (9, 0, {}, "here", False),
    (9, 1, {}, "waiting", True),
    (4, 1, {}, "waiting", True),
    (3, 1, {}, "none", False),  # he may still be up
    (11, 1, {}, "waiting", True),
    (12, 1, {}, "none", True),  # a long morning in bed: still asked for
    (20, 1, {}, "none", True),
    (21, 1, {}, "none", False),  # the evening's fetch comes
    (12, 31, {}, "none", False),
    (9, 30, {}, "waiting", True),
    (9, 31, {}, "none", False),  # the mat isn't in use
    (9, 1, {"mark": ""}, "not_connected", False),
    (9, 0, {"mark": ""}, "here", False),
    (9, 1, {"last_run_at": START - timedelta(minutes=20)}, "waiting", False),
    (9, 1, {"asked_at": START - timedelta(minutes=20)}, "waiting", False),
    (9, 1, {"hold_until": START + timedelta(hours=1)}, "waiting", False),
    (9, 1, {"nights_refused_at": START - DAY}, "refused", False),
    (9, 1, {"nights_failing_since": START - DAY, "nights_result": "http_error"}, "waiting", True),
    (9, 1, {"nights_refused_at": START - 40 * DAY}, "waiting", True),  # of the connection before
    (9, None, {}, "never", False),
    (9, None, {"nights_whole_at": None}, "first", False),
    (9, None, {"nights_whole_at": START - 40 * DAY}, "first", False),
])
def test_what_is_said_of_last_night(api: ApiClient, owner: Athlete, clock_at: Callable[[datetime], None],
                                    hour: int, last: int | None, link: dict[str, Any], situation: str,
                                    look: bool) -> None:
    clock_at(START + timedelta(hours=hour - 9))
    connected(owner, **link)
    if last is not None:
        seal_nights(owner, bed(last, up="01:00", hours=6))
    found = body(api.get("sleep"))["now"]
    assert (found["situation"], found["look"], found["running"]) == (situation, look, False)
    assert body(api.get("home"))["sleep"] == found  # Home says the same


def test_the_open_page_asks_and_last_night_comes(api: ApiClient, world: World, owner: Athlete) -> None:
    for n in range(1, 10):
        end = START - timedelta(hours=2) - n * DAY
        world.server.sleep(n, end - timedelta(hours=8), end)
    world.connect(owner)
    world.fetch(owner)
    assert body(api.call("post", "sleep/look", {})) == {
        "situation": "waiting", "running": False, "look": False, "failing": False}  # just fetched
    world.pass_time(minutes=30)
    world.server.asked.clear()
    assert body(api.get("sleep"))["now"]["look"] is True
    assert world.server.asked == []  # reading asks for nothing
    asked = body(api.call("post", "sleep/look", {}))
    assert (asked["situation"], asked["running"], asked["look"]) == ("waiting", True, False)
    assert body(api.get("withings"))["running"] is True
    end = START - timedelta(hours=2)
    world.server.sleep(50, end - timedelta(hours=8), end)
    world.fetch(owner)
    assert body(api.get("sleep"))["now"] == {"situation": "here", "running": False, "look": False,
                                             "failing": False}
    before = world.link(owner)
    assert body(api.call("post", "sleep/look", {}))["situation"] == "here"
    assert world.link(owner).asked_at == before.asked_at  # nothing left to ask for


def test_a_look_is_nobodys_but_his(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    connected(other_athlete)
    seal_nights(other_athlete, bed(0), bed(1))
    before = WithingsLink.objects.of(other_athlete).values().get()
    assert body(api.call("post", "sleep/look", {}))["situation"] == "not_connected"
    assert body(api.get("sleep"))["last"] is None
    assert body(api.get("sleep/month", month="2026-12"))["days"] == []
    assert WithingsLink.objects.of(other_athlete).values().get() == before


# ------------------------------------------------------------------ what was unusual

ORDINARY = {"heart_rate": 50.0, "breathing": 14.0}


def ordinary(nights: int, after: int = 1) -> list[Night]:
    """Nights of 6:40 to 7:20 asleep, one a day, the newest ``after`` days ago."""
    return [bed(after + n, asleep_h=6 + 2 / 3 + n % 9 / 12, **ORDINARY) for n in range(nights)]


def trained(owner: Athlete, *hard: int) -> None:
    """A ride of 30 to 40 points every third day for 80 days, and one of 150 each of ``hard`` days ago."""
    easy = [(n, "ride", 30.0 + n % 7, 30_000.0, 3600, 200.0) for n in range(0, 81, 3)]
    plant_workouts(owner, TODAY - 84 * DAY, [*easy, *((84 - n, "ride", 150.0, 90_000.0, 9000, 900.0)
                                                      for n in hard)], now=START)
    worked_out(owner)


def worked_out(owner: Athlete) -> None:
    with transaction.atomic():
        locks.lock_athlete(owner.pk)
        fitness.recompute_from(owner.pk, None)


def remark(api: ApiClient) -> Any:
    return body(api.get("sleep"))["last"]["remark"]


def test_an_unusual_night_names_what_and_the_hard_days_before_it(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, *ordinary(30), bed(0, asleep_h=5.5, heart_rate=56.2, breathing=14.3))
    wanted = {"nights": 28, "nights_needed": 20, "hard_days": 0,
              "far": [{"sign": "asleep_s", "by": -90 * 60}, {"sign": "heart_rate", "by": 6}]}
    assert remark(api) == wanted
    trained(owner, 1, 2)
    assert remark(api) == wanted | {"hard_days": 2}
    found = body(api.get("sleep"))
    assert found["last"]["usual"]["asleep_s"]["middle"] == 7 * HOUR  # the same middle one
    assert found["load"][-3:-1] == [150.0, 150.0]
    # One night's own view and the month say nothing of it.
    assert "remark" not in json.dumps(body(api.get("sleep/night", day="2026-12-20")))
    assert "remark" not in json.dumps(body(api.get("sleep/month", month="2026-12")))


def test_an_ordinary_night_has_no_word_of_the_training(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, *ordinary(30), bed(0, asleep_h=7, **ORDINARY))
    trained(owner, 1, 2)
    assert remark(api) == {"nights": 28, "nights_needed": 20, "far": [], "hard_days": 0}


def test_with_too_few_nights_it_says_how_many_there_are(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, bed(0, asleep_h=3))
    trained(owner, 1)
    assert remark(api) == {"nights": 0, "nights_needed": 20, "far": None, "hard_days": 0}
    seal_nights(owner, *ordinary(12))
    assert (remark(api)["nights"], remark(api)["far"]) == (12, None)


def test_an_older_night_is_compared_as_it_was_then(api: ApiClient, owner: Athlete) -> None:
    """The last night there is, 85 days ago: with the nights and the training before it."""
    seal_nights(owner, *ordinary(30, after=86), bed(85, asleep_h=5, **ORDINARY))
    home_cards.set_card(owner, "sleep", True, now=START)
    plant_workouts(owner, TODAY - 170 * DAY, [(n, "ride", 30.0 + n % 7, 30_000.0, 3600, 200.0)
                                              for n in range(0, 80, 3)], now=START)
    trained(owner, 86)
    found = remark(api)
    assert (found["far"], found["hard_days"]) == ([{"sign": "asleep_s", "by": -2 * HOUR}], 1)
    [card] = body(api.get("home"))["cards"]["cards"]
    assert card["sleep"]["remark"] == found


def test_hard_days_are_what_the_page_fitness_has(api: ApiClient, owner: Athlete) -> None:
    """Every sport together, without a workout marked "Not training"; no word while a number waits. On Home's
    card too."""
    def hard() -> int:
        found = remark(api)
        [card] = body(api.get("home"))["cards"]["cards"]
        assert card["sleep"]["remark"] == found
        assert len(found["far"]) == 1  # the night itself stays named
        return int(found["hard_days"])

    home_cards.set_card(owner, "sleep", True, now=START)
    seal_nights(owner, *ordinary(30), bed(0, asleep_h=5, **ORDINARY))
    trained(owner, 1)
    # Three ordinary workouts in a day are a hard day too.
    plant_workouts(owner, TODAY - 2 * DAY, [(0, sport, 32.0, 9000.0, 3000, 90.0)
                                            for sport in ("run", "swim", "ride")], now=START)
    worked_out(owner)
    assert hard() == 2
    [marked] = Activity.objects.of(owner).filter(start_time__date=TODAY - DAY)
    body(api.call("put", f"workouts/{marked.pk}/not-training", {"not_training": True}))
    assert FitnessRecomputeMark.objects.of(owner).exists()
    assert hard() == 0  # the numbers are being worked out
    worked_out(owner)
    FitnessRecomputeMark.objects.of(owner).delete()
    assert hard() == 1
    MetricSnapshot.objects.of(owner).filter(date=TODAY - 50 * DAY).update(model_version="of-an-older-engine")
    assert hard() == 0  # worked out by an older rule


def test_it_is_of_his_own_nights_and_his_own_training(api: ApiClient, owner: Athlete,
                                                      other_athlete: Athlete) -> None:
    seal_nights(owner, *ordinary(30), bed(0, asleep_h=5, **ORDINARY))
    trained(other_athlete, 1, 2)
    seal_nights(other_athlete, *(bed(n, number=5000 + n, asleep_h=5, **ORDINARY) for n in range(40)))
    assert remark(api) == {"nights": 28, "nights_needed": 20, "hard_days": 0,
                           "far": [{"sign": "asleep_s", "by": -2 * HOUR}]}


# ------------------------------------------------------------------ the card


def test_the_card_is_the_pages_last_night(api: ApiClient, owner: Athlete) -> None:
    connected(owner)
    seal_nights(owner, *(bed(n, asleep_h=6 + n % 4 / 2, heart_rate=50.0 + n % 5) for n in range(1, 120)))
    home = body(api.get("home"))["cards"]
    assert home["suggestion"] == {"key": "sleep", "show": True, "count": 41, "of_weeks": 6}
    assert {"key": "sleep", "shown": False} in home["choices"]
    assert body(api.call("put", "home/cards/sleep", {"shown": True})) == {"key": "sleep", "shown": True}
    home = body(api.get("home"))["cards"]
    [card] = home["cards"]
    assert (card["key"], card["sport"], card["weight"], home["suggestion"]) == ("sleep", None, None, None)
    assert card["sleep"] == body(api.get("sleep"))["last"]


def test_the_card_says_the_same_as_the_page_or_nothing(api: ApiClient, owner: Athlete,
                                                       clock_at: Callable[[datetime], None]) -> None:
    seal_nights(owner, *(bed(n, asleep_h=5 + n % 9 / 4) for n in range(0, 110, 2)))
    connected(owner)
    home_cards.set_card(owner, "sleep", True, now=START)
    clock_at(START + 90 * DAY)
    [card] = [one for one in body(api.get("home"))["cards"]["cards"] if one["key"] == "sleep"]
    page = body(api.get("sleep"))["last"]
    assert (card["sleep"], page["usual"]["asleep_s"]["nights"]) == (page, 28)
    clock_at(START + 91 * DAY)  # too old for Home
    assert body(api.get("home"))["cards"]["cards"] == []
    assert body(api.get("sleep"))["last"] == page


def test_when_the_nights_alone_fail_only_they_are_doubted(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, *(bed(n) for n in range(1, 20)))
    connected(owner, nights_failing_since=START - 2 * DAY, nights_result="http_error")
    found = body(api.get("home"))
    assert (found["withings_failing"], found["cards"]["suggestion"]) == (True, None)
    assert body(api.get("sleep"))["now"]["failing"] is True
    settings = body(api.get("withings"))
    assert (settings["result"], settings["nights_result"]) == ("ok", "http_error")
    # Of the connection before, or without one: nothing.
    connected(owner, at=START - DAY)
    assert body(api.get("withings"))["nights_result"] == ""


def test_nothing_is_suggested_that_may_be_untrue(api: ApiClient, owner: Athlete) -> None:
    nights = [bed(n) for n in range(1, 20)]
    seal_nights(owner, *nights)
    connected(owner)

    def suggested() -> Any:
        return body(api.get("home"))["cards"]["suggestion"]

    assert suggested()["key"] == "sleep"
    connected(owner, nights_refused_at=START - DAY)
    assert suggested() is None
    connected(owner, nights_refused_at=None, failing_since=START - 2 * DAY)
    assert suggested() is None
    connected(owner, failing_since=None)
    MatNight.objects.filter(source_id=1003).update(sealed=b"\x01")
    assert suggested() is None
    assert body(api.get("home"))["withings_failing"] is True


# ------------------------------------------------------------------ sealed, and in no log


def test_what_can_not_be_read_is_said_and_never_wrong(api: ApiClient, world: World, client: Client,
                                                      signed_in: dict[str, str], owner: Athlete,
                                                      settings: Settings) -> None:
    seal_nights(owner, *(bed(n) for n in range(5)))
    connected(owner)
    second = MatNight.objects.get(source_id=1001)
    MatNight.objects.filter(source_id=1000).update(sealed=second.sealed)
    found = body(api.get("sleep"))
    assert (found["unreadable"], found["last"]["day"]["day"]) == (1, "2026-12-19")
    assert body(api.get("withings"))["unreadable_nights"] == 1
    settings.TRAILDEN_ENCRYPTION_KEY = None
    found = body(api.get("sleep"))
    assert (found["unreadable"], found["last"], found["months"]) == (5, None, [])
    assert body(api.get("withings"))["unreadable_nights"] == 5
    assert body(api.get("home"))["withings_failing"] is True
    assert client.get("/status", headers=signed_in).status_code == 200


def test_every_row_is_as_long_as_the_next(owner: Athlete) -> None:
    seal_nights(owner, bed(0), bed(1, zone=None), bed(2, zone="A/" + "b" * 38, heart_rate=219.9,
    hrv_end=500.0),
                bed(3, hours=1, asleep_h=0.1))
    rows = list(MatNight.objects.all())
    assert len({len(row.sealed) for row in rows}) == 1
    assert nights_of(owner)[1002] == bed(2, zone="A/" + "b" * 38, heart_rate=219.9, hrv_end=500.0)
    assert (str(rows[0]), repr(bed(0))) == (f"MatNight {rows[0].pk}", "Night()")
    with_ = sealing.sealer()
    assert with_ is not None
    with pytest.raises(CannotOpen):  # sealed by us, in a layout of a later release
        sealing.open_night(with_, owner.pk, 1, with_.seal(("training_matnight", owner.pk, 1), b"\x02" * 121))


# Numbers nothing else could be: seconds, beats and milliseconds; and as the bytes that are sealed.
PLANTED = {"total_sleep_time": 23457, "hr_average": 57.3, "rmssd_end_avg": 187.6, "snoring": 7919}
ZONE = "Pacific/Chatham"


def planted_bytes() -> list[bytes]:
    return [ZONE.encode(), b"Chatham", *(round(value * 10).to_bytes(4, "big") for value in PLANTED.values())]


@pytest.fixture
def no_jobs_left(transactional_db: None) -> Iterator[None]:
    """A committed test: the job tables are not emptied after it."""
    yield
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs")


@pytest.mark.usefixtures("no_jobs_left")
@pytest.mark.django_db(transaction=True)
def test_no_number_of_a_night_is_in_a_dump_a_log_or_a_report(world: World, athlete: Athlete, client: Client,
                                                             caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for n in range(25):
        end = START - timedelta(hours=2) - n * DAY
        world.server.sleep(4_455_000 + n, end - timedelta(hours=8), end,
                           data=PLANTED if n else {**PLANTED, "total_sleep_time": 12417}, zone=ZONE)
    world.connect(athlete)
    assert world.fetch(athlete) == "ok"
    kept = nights_of(athlete)[4_455_001]
    assert (kept.measured.asleep_s, kept.measured.heart_rate, kept.zone) == (23457, 57.3, ZONE)
    where = connection.settings_dict
    dump = subprocess.run(["/usr/lib/postgresql/16/bin/pg_dump", "-h", str(where["HOST"]), "-U",
                           str(where["USER"]), "-d", str(where["NAME"]), "--data-only", "-t", "training_*"],
                          capture_output=True, check=True, env={**os.environ}).stdout
    assert b"4455000" in dump  # the row is in it
    for row in MatNight.objects.all():  # (short numbers turn up by chance in the text of random bytes)
        assert not [private for private in planted_bytes() if private in bytes(row.sealed)]
        assert bytes(row.sealed).hex().encode() in dump
        dump = dump.replace(bytes(row.sealed).hex().encode(), b"")
    for private in (ZONE, "23457", "57.3", "187.6", "7919"):
        assert private.encode() not in dump
    # A correction, a failure, a night that can't be opened, then the status page's report.
    world.server.correct_night(4_455_003, total_sleep_time=23458)
    world.pass_time(hours=12)
    world.fetch(athlete)
    world.server.always["nights"] = Answer(body=json.dumps(PLANTED).encode())
    MatNight.objects.filter(source_id=4_455_001).update(sealed=b"\x01")
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"
    assert withings_state.state_of(athlete, world.now).nights_result == "bad_response"
    # What was unusual is worked out as the page is read: 6 h 31 min asleep, and 3 h 27 min.
    said = sleep_page.read(athlete, now=world.now).remark
    assert said is not None
    assert said.unusual.far is not None
    assert [(one.sign.value, one.by) for one in said.unusual.far] == [("asleep_s", -11_040)]
    assert home_read.home(athlete, now=world.now).cards
    LOGGER.warning("made up: %r %r %s", said, said.unusual, said.unusual.far)
    assert "made up:" in caplog.text
    out = StringIO()
    call_command("status_report", stdout=out)
    for text in (caplog.text, out.getvalue()):
        for private in (*MARKERS, "23457", "23458", "12417", "11040", "asleep_s", "hard_days", "57.3",
                        "187.6", "7919", "4455", ZONE):
            assert private not in text


def test_a_refused_call_logs_no_month(api: ApiClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        body(api.get("sleep/month", month="2026-77"), 422)
    assert "2026-77" not in caplog.text


# ------------------------------------------------------------------ queries and time


def queries(api: ApiClient, path: str, **asked: str) -> list[str]:
    with CaptureQueriesContext(connection) as context:
        body(api.get(path, **asked))
    return [one["sql"] for one in context.captured_queries]


def test_five_years_of_nights_in_the_same_queries_and_well_under_a_second(api: ApiClient,
                                                                          owner: Athlete) -> None:
    connected(owner)
    seal_nights(owner, *(bed(n) for n in range(3)))
    home_cards.set_card(owner, "sleep", True, now=START)
    api.token()
    few = [len(queries(api, *asked)) for asked in (("sleep",), ("home",))]
    # The line about the night costs one query: the loads of the 90 days before it.
    assert [sum(" > 0" in sql and "training_metricsnapshot" in sql for sql in queries(api, *asked))
            for asked in (("sleep",), ("home",))] == [1, 1]
    seal_nights(owner, *(bed(n, asleep_h=5 + n % 9 / 2, heart_rate=50.0 + n % 7) for n in range(3, 1826)))
    assert [len(queries(api, *asked)) for asked in (("sleep",), ("home",))] == few
    assert body(api.get("sleep"))["last"]["remark"]["far"] is not None
    mine = [sql for sql in queries(api, "sleep") if "training_matnight" in sql]
    assert len(mine) == 1
    assert sum("training_" in sql for sql in queries(api, "sleep/month", month="2026-12")) == 3
    began = time.perf_counter()
    found = body(api.get("sleep"))
    assert time.perf_counter() - began < 1.5  # about 0.2 s on the development box
    assert sum(month["days"] for month in found["months"]) == 1826


def test_the_settings_say_how_many_there_are(api: ApiClient, world: World, owner: Athlete) -> None:
    for n in range(4):
        end = START - timedelta(hours=2) - n * DAY
        world.server.sleep(n + 1, end - timedelta(hours=8), end, model=16 if n == 3 else 32)
    world.connect(owner)
    world.fetch(owner)
    found = body(api.get("withings"))
    assert (found["nights"], found["unreadable_nights"], found["sleep_refused"]) == (3, 0, False)
    assert (found["counts"]["nights_new"], found["counts"]["nights_others"]) == (3, 1)
    after = body(api.call("post", "withings/disconnect", {"keep_weights": False}))
    assert after["nights"] == 0
    assert withings_state.state_of(owner, START).nights == 0


# ------------------------------------------------------------------ the migration


@pytest.mark.django_db(transaction=True)
def test_back_and_forward_again_the_nights_and_the_card_go_and_the_rest_stays() -> None:
    """Back to v0.7.2's schema: its rule on the cards takes the ones that are left."""
    who = Athlete.objects.create(email="back@example.invalid")
    connected(who)
    seal_nights(who, bed(0))
    for key in ("sleep", "weight"):
        home_cards.set_card(who, key, True, now=START)
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes("training")
    try:
        executor.migrate([("training", "0023_machine_night")])
        assert list(HomeCard.objects.values_list("key", flat=True)) == ["weight"]
        assert list(HomeSnooze.objects.values_list("key", flat=True)) == ["weight"]
        with pytest.raises(IntegrityError), transaction.atomic():
            HomeCard.objects.create(athlete=who, key="sleep")
    finally:
        MigrationExecutor(connection).migrate(latest)
    link = WithingsLink.objects.get()
    assert (link.mark, link.nights_until, link.nights_account) == ("made-up", None, None)
    assert not MatNight.objects.exists()
    home_cards.set_card(who, "sleep", True, now=START)
