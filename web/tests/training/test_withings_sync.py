"""Signing in to Withings and fetching his weights, over a real connection to a made-up server."""

from __future__ import annotations

import dataclasses
import json
import logging
import time
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from django.db import connection, connections
from fake_withings import CLIENT_ID, MARKERS, PERSON, RETURN, Answer
from withings_world import START, World, opened, stored

from trailden_connectors import withings, withings_login
from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_connectors.withings import WithingsClient
from trailden_web.core.models import Athlete
from trailden_web.training import locks, weight, withings_state, withings_sync
from trailden_web.training.models import BodyMeasurement, ScaleWeight, WithingsLink
from trailden_web.training.withings_state import Ending, LinkRefused, Refusal, Told

pytestmark = pytest.mark.django_db

MORNING = START - timedelta(hours=1)


def waiting_jobs() -> list[str]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT task_name FROM procrastinate_jobs WHERE status = 'todo' ORDER BY id")
        return [row[0] for row in cursor.fetchall()]


# ------------------------------------------------------------------ the sign-in


def test_the_first_connect_brings_the_whole_history(world: World, athlete: Athlete) -> None:
    world.server.weigh(1, MORNING - timedelta(days=2000), 80.25)
    world.server.weigh(2, MORNING, 71.4)
    assert world.connect(athlete) is Ending.CONNECTED
    assert waiting_jobs() == [withings_state.FETCH_TASK]
    assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 80.25, 2: 71.4}
    row = ScaleWeight.objects.of(athlete).get(source_id=2)
    assert (row.measured_at, opened(row)) == (MORNING, Decimal("71.400"))
    assert not BodyMeasurement.objects.of(athlete).exists()
    assert world.server.lists() == [{"action": "getmeas", "meastypes": "1", "category": "1", "startdate": "1",
                                     "enddate": str(int((START + timedelta(days=1)).timestamp()))}]
    link = world.link(athlete)
    assert (link.result, link.next_at, link.whole_at) == ("ok", START + timedelta(hours=12), START)
    assert withings_state.known_counts(link.counts) == {
        "new": 2, "changed": 0, "removed": 0, "doubtful": 0, "others": 0, "odd": 0, "empty": 0,
        "not_believed": 0, **dict.fromkeys((
            "nights_new", "nights_changed", "nights_removed", "nights_others", "nights_odd", "nights_empty",
            "nights_unfinished", "nights_not_believed"), 0)}


def test_the_address_is_ours_and_only_a_hash_of_the_word_is_stored(world: World,
                                                                    athlete: Athlete) -> None:
    asked = parse_qs(urlsplit(withings_state.begin(athlete, world.now)).query)
    assert (asked["redirect_uri"], asked["client_id"]) == ([RETURN], [CLIENT_ID])
    assert asked["scope"] == ["user.metrics,user.activity"]
    assert len(asked["state"][0]) >= 40
    link = world.link(athlete)
    state = withings_state.state_of(athlete, world.now)
    assert asked["state"][0] not in json.dumps(dataclasses.asdict(state))
    assert link.state_hash == withings_state._hash(asked["state"][0])
    assert world.server.asked == []


def _word(athlete: Athlete, world: World) -> str:
    return withings_state.begin(athlete, world.now).partition("state=")[2]


def test_a_forged_late_or_used_answer_never_reaches_withings(world: World, athlete: Athlete,
                                                             other_athlete: Athlete) -> None:
    code = world.server.new_code()
    assert withings_state.finish(athlete, {"state": "x" * 43, "code": code}, world.now) is Ending.LATE
    word = _word(athlete, world)
    for forged in ({"code": code}, {"state": "", "code": code}, {"state": "x" * 43, "code": code},
                   {"state": word + "x", "code": code}, {"state": "é" * 40, "code": code},
                   {"state": "x" * 100_000, "code": code}):
        assert withings_state.finish(athlete, forged, world.now) is Ending.LATE
    assert withings_state.finish(other_athlete, {"state": word, "code": code}, world.now) is Ending.LATE
    assert world.server.asked == []
    # The forged ones didn't spoil the real one; the real one works once.
    assert withings_state.finish(athlete, {"state": word, "code": code}, world.now) is Ending.CONNECTED
    calls = len(world.server.asked)
    assert withings_state.finish(athlete, {"state": word, "code": code}, world.now) is Ending.LATE
    late = _word(athlete, world)
    world.pass_time(minutes=10, seconds=1)
    assert withings_state.finish(athlete, {"state": late, "code": code}, world.now) is Ending.LATE
    assert len(world.server.asked) == calls


def test_a_second_press_makes_the_first_word_worthless(world: World, athlete: Athlete) -> None:
    first, second = _word(athlete, world), _word(athlete, world)
    code = world.server.new_code()
    assert withings_state.finish(athlete, {"state": first, "code": code}, world.now) is Ending.LATE
    assert withings_state.finish(athlete, {"state": second, "code": code}, world.now) is Ending.CONNECTED


@pytest.mark.parametrize(("planned", "ending"), [
    ({"nonce": Answer(number=503)}, Ending.KEY_REJECTED),
    ({"token": Answer(number=503)}, Ending.CODE_REJECTED),
    ({"token": Answer(number=601)}, Ending.UNREACHABLE), ({"token": Answer(status=500)}, Ending.UNREACHABLE),
    ({"token": Answer(cut=True)}, Ending.UNREACHABLE), ({"token": Answer()}, Ending.FAILED),
])
def test_a_sign_in_that_fails_stores_nothing(world: World, athlete: Athlete, planned: dict[str, Answer],
                                             ending: Ending) -> None:
    world.server.always = planned
    assert world.connect(athlete) is ending
    assert (world.link(athlete).mark, world.login_files(), waiting_jobs()) == ("", [], [])


def test_he_says_no_or_leaves_the_permission_out(world: World, athlete: Athlete) -> None:
    answer = {"state": _word(athlete, world), "error": "access_denied"}
    assert withings_state.finish(athlete, answer, world.now) is Ending.DECLINED
    assert world.server.asked == []
    world.server.scope = "user.activity"
    assert world.connect(athlete) is Ending.NO_WEIGHT
    assert world.login_files() == []
    world.server.scope = "user.metrics"  # sleep left out: weight works
    world.server.weigh(1, MORNING, 71.4)
    assert (world.connect(athlete), world.fetch(athlete)) == (Ending.CONNECTED, "ok")
    world.pass_time(hours=12)  # and through a renewal
    assert (world.fetch(athlete), stored(athlete)) == ("ok", {1: 71.4})


def test_a_code_that_came_too_late(world: World, athlete: Athlete) -> None:
    word, code = _word(athlete, world), world.server.new_code()
    world.pass_time(seconds=31)
    assert withings_state.finish(athlete, {"state": word, "code": code}, world.now) is Ending.CODE_REJECTED


def test_a_login_that_cannot_be_written_leaves_the_old_connection(world: World, athlete: Athlete,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    world.connect(athlete)
    before = world.link(athlete).mark

    def full(*_: object) -> None:
        raise OSError("no space")

    with monkeypatch.context() as patched:
        patched.setattr(withings_login.os, "fsync", full)
        assert world.connect(athlete) is Ending.NOT_SAVED
    assert world.link(athlete).mark == before
    assert world.fetch(athlete) == "ok"


def test_another_withings_account_is_refused_while_weights_of_the_first_are_stored(
        world: World, athlete: Athlete) -> None:
    world.server.weigh(1, MORNING, 71.4)
    world.connect(athlete)
    world.fetch(athlete)
    before = world.link(athlete).mark
    world.server.person = 5
    assert world.connect(athlete) is Ending.OTHER_ACCOUNT
    assert world.link(athlete).mark == before
    withings_state.disconnect(athlete, keep_weights=False)
    assert world.connect(athlete) is Ending.CONNECTED


def test_without_the_two_secrets_or_an_address_nothing_starts(
        world: World, athlete: Athlete, settings: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings.CSRF_TRUSTED_ORIGINS = ["http://localhost:8000"]
    with pytest.raises(LinkRefused) as refused:
        withings_state.begin(athlete, world.now)
    assert refused.value.code is Refusal.NO_ADDRESS
    monkeypatch.setenv(withings_state.CLIENT_SECRET, " ")
    with pytest.raises(LinkRefused) as refused:
        withings_state.begin(athlete, world.now)
    assert refused.value.code is Refusal.NO_KEY
    assert not WithingsLink.objects.of(athlete).exists()


# ------------------------------------------------------------------ what a fetch brings


def connected(world: World, athlete: Athlete) -> None:
    world.server.weigh(1, MORNING, 71.4)
    world.connect(athlete)
    assert world.fetch(athlete) == "ok"
    world.server.asked.clear()


def test_later_only_changes_and_the_last_60_days_are_read(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    world.pass_time(hours=11)
    assert world.fetch(athlete) is None  # not due
    assert world.server.asked == []
    world.pass_time(hours=1)
    world.server.weigh(2, world.now - timedelta(minutes=5), 71.1)
    assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 71.4, 2: 71.1}
    changes, recent = world.server.lists()
    assert int(changes["lastupdate"]) == int((START - timedelta(days=1)).timestamp())
    assert int(recent["startdate"]) == int((world.now - timedelta(days=60)).timestamp())
    assert set(changes) & {"startdate", "enddate"} == set()


def counted(world: World, athlete: Athlete, name: str) -> int:
    return withings_state.known_counts(world.link(athlete).counts).get(name, 0)


def test_a_correction_arrives_and_a_deletion_when_two_lists_say_so(world: World, athlete: Athlete) -> None:
    world.server.weigh(3, MORNING - timedelta(days=400), 75.0)
    world.server.weigh(2, MORNING - timedelta(days=3), 71.0)
    connected(world, athlete)
    world.pass_time(hours=12)
    world.server.correct(1, kilograms=70.9)
    world.server.correct(3, kilograms=74.0)  # old: the list of changes has it
    del world.server.groups[2]
    assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 70.9, 2: 71.0, 3: 74.0}  # one list is not enough
    world.pass_time(minutes=6)
    withings_state.ask(athlete, world.now)
    assert world.fetch(athlete) == "ok"
    assert stored(athlete).keys() == {1, 2, 3}  # nor is one right after it
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 70.9, 3: 74.0}
    assert counted(world, athlete, "removed") == 1


def pass_days(world: World, athlete: Athlete, days: float) -> list[str | None]:
    """The worker's five-minute look, for so long. How each fetch ended."""
    ended = []
    for _ in range(int(days * 24 * 12)):
        world.pass_time(minutes=5)
        if athlete.pk in withings_sync.due(world.now):
            ended.append(world.fetch(athlete))
    return ended


@pytest.mark.parametrize("left", [[], [{"value": 18000, "type": 6, "unit": -3}]])
def test_a_deleted_weight_goes_also_when_its_emptied_group_stays_listed(world: World, athlete: Athlete,
                                                                        left: list[Any]) -> None:
    """Withings: when a measure is deleted, "the corresponding measure group is updated"."""
    for number in range(1, 8):
        world.server.weigh(number, MORNING - timedelta(days=number), 70 + number / 10)
    connected(world, athlete)
    world.server.correct(3, more={"measures": left})
    world.server.correct(4, more={"measures": [{"value": "?", "type": 1, "unit": -3}]})
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"
    assert 3 in stored(athlete)  # one list alone is not believed
    assert pass_days(world, athlete, 1) == ["ok", "ok"]
    assert sorted(stored(athlete), key=str) == [1, 2, 4, 5, 6, 7]
    counts = world.link(athlete).counts
    assert (counts["empty"], counts["odd"]) == (1, 1)


def test_a_household_clean_up_of_the_last_weeks_is_believed_in_two_fetches(world: World,
                                                                           athlete: Athlete) -> None:
    """Three of the five of the last 60 days are most of those, and few of all 400."""
    for number in range(395):
        world.server.weigh(100 + number, MORNING - timedelta(days=61 + 3 * number), 70.0)
    for number in range(1, 6):
        world.server.weigh(number, MORNING - timedelta(days=5 * number), 70.0 if number % 2 == 0 else 55.0)
    connected(world, athlete)
    for number in (1, 3, 5):
        del world.server.groups[number]
    assert pass_days(world, athlete, 1) == ["ok", "ok"]
    assert len(stored(athlete)) == 397
    assert not {1, 3, 5} & set(stored(athlete))
    # And the two of the last 60 days that are left: that list is then empty.
    for number in (2, 4):
        del world.server.groups[number]
    assert pass_days(world, athlete, 1) == ["ok", "ok"]
    assert len(stored(athlete)) == 395


def test_everything_is_asked_for_by_its_dates(world: World, athlete: Athlete) -> None:
    """What Withings sends without any date is not written down. Here: two years."""
    world.server.undated_from = START - timedelta(days=730)
    for number in range(100):
        world.server.weigh(number + 1, MORNING - timedelta(days=10 * number), 70.0)
    connected(world, athlete)
    assert set(pass_days(world, athlete, 9)) == {"ok"}
    assert len(stored(athlete)) == 100
    assert all("startdate" in asked or "lastupdate" in asked for asked in world.server.lists())


def test_one_that_is_back_in_the_next_list_was_never_gone(world: World, athlete: Athlete) -> None:
    world.server.weigh(2, MORNING - timedelta(days=3), 71.0)
    connected(world, athlete)
    left_out = world.server.groups.pop(2)
    for there in (False, True, False):
        world.server.groups.pop(2, None)
        if there:
            world.server.groups[2] = left_out
        world.pass_time(hours=12)
        assert world.fetch(athlete) == "ok"
        assert stored(athlete).keys() == {1, 2}


def test_an_old_deleted_one_goes_after_the_weekly_reading_of_everything(world: World,
                                                                        athlete: Athlete) -> None:
    world.server.weigh(3, MORNING - timedelta(days=400), 75.0)
    connected(world, athlete)
    del world.server.groups[3]
    world.pass_time(hours=12)
    world.fetch(athlete)
    assert stored(athlete) == {1: 71.4, 3: 75.0}
    world.pass_time(days=7)
    assert world.fetch(athlete) == "ok"
    world.pass_time(hours=12)  # and the second list comes with the next fetch, not a week later
    assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 71.4}
    world.server.asked.clear()
    world.pass_time(hours=12)
    world.fetch(athlete)
    assert "startdate" in world.server.lists()[-1]  # and the short list is enough again


def test_two_scales_and_a_household(world: World, athlete: Athlete) -> None:
    world.server.weigh(2, MORNING, 71.3, device="DEVICEMARKER-2")  # the same minute on another scale
    world.server.weigh(3, MORNING, 55.0, origin=1)  # may be someone else's
    world.server.weigh(4, MORNING, 90.0, origin=4)
    world.server.weigh(5, MORNING, 900.0)
    connected(world, athlete)
    assert stored(athlete) == {1: 71.4, 2: 71.3}
    counts = withings_state.known_counts(world.link(athlete).counts)
    assert (counts["doubtful"], counts["others"], counts["odd"]) == (1, 1, 1)
    # He says in Withings' app: this one was mine, that one was not.
    world.pass_time(hours=12)
    world.server.correct(3, origin=7)
    world.server.correct(2, origin=1)
    world.fetch(athlete)
    assert stored(athlete) == {1: 71.4, 3: 55.0}


def test_many_pages_are_read_to_the_end(world: World, athlete: Athlete) -> None:
    for number in range(2, 60):
        world.server.weigh(number, MORNING - timedelta(days=number), 70 + number / 100)
    world.server.page_size = 7
    connected(world, athlete)
    assert stored(athlete).keys() == set(range(1, 60))


@pytest.mark.parametrize("left", [0, 1, 3])
def test_a_list_that_suddenly_lacks_most_is_not_believed(world: World, athlete: Athlete, left: int) -> None:
    for number in range(2, 10):
        world.server.weigh(number, MORNING - timedelta(days=number), 70.0)
    connected(world, athlete)
    kept = dict(world.server.groups)
    before = world.link(athlete)
    world.server.groups = {number: one for number, one in kept.items() if number <= left}
    for _ in range(3):  # however often it says so
        world.pass_time(hours=24)
        world.server.weigh(100, world.now, 70.5)  # what it has is stored
        if left == 0:
            del world.server.groups[100]
        assert world.fetch(athlete) == "list_not_believed"
        assert stored(athlete).keys() >= kept.keys()
        assert counted(world, athlete, "not_believed") == 9 - left
    link = world.link(athlete)
    assert (100 in stored(athlete)) == (left > 0)
    assert (link.changes_until, link.whole_at) == (before.changes_until, before.whole_at)
    assert withings_state.fails(world.link(athlete), world.now)  # and he is told
    world.server.groups = kept
    world.pass_time(hours=24)
    assert world.fetch(athlete) == "ok"
    assert stored(athlete).keys() >= kept.keys()
    assert not withings_state.fails(world.link(athlete), world.now)


def test_a_fetch_that_never_gets_to_its_run_counts_as_failing_a_day_after_its_hour(
        world: World, athlete: Athlete) -> None:
    """Review A, A1: the job fails before it can write how it went, so the row still says "ok"."""
    connected(world, athlete)
    link = world.link(athlete)
    assert link.result == "ok"
    assert link.next_at is not None
    due = link.next_at
    for after, told in ((timedelta(days=1), False), (timedelta(days=1, minutes=1), True)):
        assert withings_state.fails(world.link(athlete), due + after) is told
        assert withings_state.status(due + after).failing is told
    # Withings made us wait for days: not overdue until a day after that.
    held = due + timedelta(days=5)
    WithingsLink.objects.of(athlete).update(next_at=held, hold_until=held)
    assert not withings_state.fails(world.link(athlete), held)
    # A moment written by a wrong clock is no wait: the last fetch counts.
    WithingsLink.objects.of(athlete).update(next_at=due + timedelta(days=400), hold_until=None)
    assert withings_state.fails(world.link(athlete), due + timedelta(days=2))
    # Without a connection there is nothing to fetch.
    WithingsLink.objects.of(athlete).update(mark="")
    assert withings_state.status(due + timedelta(days=9)).connected == 0


def test_an_empty_answer_moves_no_mark_and_deletes_nothing(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    before = world.link(athlete)
    kept, world.server.groups = world.server.groups, {}
    for _ in range(3):
        world.pass_time(hours=12)
        assert world.fetch(athlete) == "ok"  # a single one may well have been deleted
    assert stored(athlete) == {1: 71.4}
    link = world.link(athlete)
    assert (link.changes_until, link.whole_at) == (before.changes_until, before.whole_at)
    world.server.groups = kept
    world.server.weigh(9, MORNING - timedelta(days=100), 73.0)
    world.server.groups[9].changed = START + timedelta(hours=1)  # while the answers were empty
    world.pass_time(hours=60)
    assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 71.4, 9: 73.0}


def test_an_odd_entry_stops_neither_the_others_nor_later_fetches(world: World, athlete: Athlete) -> None:
    world.server.weigh(2, MORNING - timedelta(days=3), 71.0)
    world.server.weigh(3, MORNING - timedelta(days=4), 71.0)
    connected(world, athlete)
    world.server.weigh(4, MORNING - timedelta(days=5), 71.2)
    world.server.correct(2, kilograms=5000.0)  # one we have, now unreadable: it stays as it was
    del world.server.groups[3]
    nameless = world.server.groups[1]
    nameless.number = "\ud800"  # type: ignore[assignment]
    for _ in range(3):
        world.pass_time(hours=12)
        assert world.fetch(athlete) == "ok"
        assert stored(athlete) == {1: 71.4, 2: 71.0, 3: 71.0, 4: 71.2}
        assert (counted(world, athlete, "odd"), counted(world, athlete, "removed")) == (2, 0)
    nameless.number = 1  # every entry has its id again: what is missing can be told
    for _ in range(3):
        world.pass_time(hours=12)
        assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 71.4, 2: 71.0, 4: 71.2}  # 3 is gone; 2 is listed, only unreadable


def test_nothing_of_a_list_that_breaks_off_is_taken_for_deleted(world: World, athlete: Athlete) -> None:
    for number in range(2, 9):
        world.server.weigh(number, MORNING - timedelta(days=number), 70.0)
    connected(world, athlete)
    world.pass_time(hours=12)
    world.server.page_size = 3
    world.server.plan["list"] = [None, None, None, None, Answer(cut=True)]  # in the list of the 60 days
    assert world.fetch(athlete) == "network_error"
    assert len(stored(athlete)) == 8


# ------------------------------------------------------------------ the login


def test_a_login_about_to_end_is_renewed_and_the_new_one_is_stored(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    before = world.login_files()[0].read_bytes()
    for _ in range(4):
        world.pass_time(hours=12)
        assert world.fetch(athlete) == "ok"
    assert world.server.count("token") == 4
    assert world.login_files()[0].read_bytes() != before


def test_a_login_refused_before_its_time_is_renewed_once(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    world.pass_time(hours=12)
    world.server.plan["list"] = [None, Answer(number=401)]
    assert world.fetch(athlete) == "token_rejected"  # renewed at the start of this run already
    world.pass_time(hours=1)
    assert world.fetch(athlete) == "ok"
    world.server.logins.clear()  # Withings forgot the access token
    world.pass_time(minutes=6)
    withings_state.ask(athlete, world.now)
    assert world.fetch(athlete) == "ok"


def test_a_worker_killed_right_after_a_renewal_still_has_a_login(world: World, athlete: Athlete,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """Killed after Withings gave the new login: before it was written (the old one still works), and after
    it was written, before it was used."""
    class Killed(BaseException):
        pass

    def kill(*_: object, **__: object) -> None:
        raise Killed

    connected(world, athlete)
    for owner, name in ((withings_login.LoginFile, "replace"), (WithingsClient, "weights")):
        world.pass_time(hours=12)
        with monkeypatch.context() as patched:
            patched.setattr(owner, name, kill)
            with pytest.raises(Killed):
                world.fetch(athlete)
        assert world.link(athlete).next_at == world.now + timedelta(minutes=10)
        world.pass_time(minutes=5)
        assert world.fetch(athlete) is None
        world.pass_time(minutes=5)
        assert world.fetch(athlete) == "ok"


def test_a_worker_killed_at_the_same_point_each_time_waits_longer_and_is_told(
        world: World, athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    class Killed(BaseException):
        pass

    def kill(*_: object, **__: object) -> None:
        raise Killed

    connected(world, athlete)
    good = world.link(athlete).last_ok_at
    world.pass_time(hours=12)
    began, waits = world.now, []
    with monkeypatch.context() as patched:
        patched.setattr(WithingsClient, "weights", kill)
        for _ in range(6):
            with pytest.raises(Killed):
                world.fetch(athlete)
            assert withings_state.status(world.now).result == "running"
            world.pass_time(minutes=5)  # no fetch takes that long
            state = withings_state.state_of(athlete, world.now)
            assert (state.running, state.result, state.last_ok_at) == (False, "cut_off", good)
            assert withings_state.status(world.now).result == "cut_off"
            hold = world.link(athlete).hold_until
            assert hold is not None
            waits.append((hold - world.now) / timedelta(minutes=1) + 5)
            assert world.fetch(athlete) is None
            world.now = hold
    assert waits == [10, 60, 120, 240, 360, 360]
    assert world.link(athlete).failing_since == began
    assert not withings_state.fails(world.link(athlete), began + timedelta(hours=23))
    assert withings_state.fails(world.link(athlete), began + timedelta(hours=24))
    assert withings_state.status(began + timedelta(hours=24)).failing
    world.server.now = world.now
    assert world.fetch(athlete) == "ok"
    link = world.link(athlete)
    assert (link.outages, link.refusals, link.failing_since, link.hold_until) == (0, 0, None, None)


def test_a_job_that_runs_twice_fetches_once(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    world.pass_time(hours=12)
    assert [world.fetch(athlete), world.fetch(athlete)] == ["ok", None]


def test_a_clock_that_was_wrong_once(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    right = world.now
    wrong = right + timedelta(days=900)
    WithingsLink.objects.of(athlete).update(
        next_at=wrong, hold_until=wrong, last_run_at=wrong, last_ok_at=wrong, started_at=wrong,
        asked_at=wrong, failing_since=wrong, changes_until=wrong, whole_at=wrong)
    ScaleWeight.objects.of(athlete).update(missing_since=wrong)
    state = withings_state.state_of(athlete, right)
    assert (state.running, state.last_run_at, state.last_ok_at) == (False, None, None)
    assert withings_state.status(right).last_run_at is None
    world.server.weigh(2, MORNING - timedelta(days=500), 74.0)
    assert withings_sync.due(right) == [athlete.pk]
    assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 71.4, 2: 74.0}  # the whole history again
    link = world.link(athlete)
    assert (link.last_run_at, link.changes_until, link.whole_at, link.failing_since) == (
        right, right, right, None)
    WithingsLink.objects.of(athlete).update(changes_until=wrong)
    world.server.weigh(3, MORNING - timedelta(days=700), 75.0)
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"
    assert 3 in stored(athlete)  # not "what changed since the year after next"


def test_a_server_that_is_too_slow_is_an_outage(world: World, athlete: Athlete,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    for number in range(2, 9):
        world.server.weigh(number, MORNING - timedelta(days=number), 70.0)
    world.server.page_size = 1
    world.connect(athlete)
    at = iter(range(0, 10_000, 60))  # a minute for each answer
    monkeypatch.setattr(withings_sync, "time", SimpleNamespace(monotonic=lambda: next(at)))
    assert world.fetch(athlete) == "network_error"
    assert 0 < len(stored(athlete)) < 8
    assert world.link(athlete).outages == 1


@pytest.mark.parametrize("slow", [Answer(hang=1.2), Answer(trickle=1.2)])
def test_a_call_ends_by_its_deadline_whatever_it_waits_for(world: World, slow: Answer) -> None:
    world.server.always["nonce"] = slow
    began = time.monotonic()
    with pytest.raises(ConnectorError) as failed:
        world.server.transport(withings.BASE_URL + withings.NONCE_PATH, {"action": "getnonce"}, {},
                               stage="nonce", max_bytes=100, timeout=5.0, whole=0.4)
    assert (failed.value.code, failed.value.cause_type) == (ErrorCode.NETWORK, "TimeoutError")
    assert time.monotonic() - began < 0.9


def test_a_page_with_few_or_no_entries_is_not_the_last(world: World, athlete: Athlete) -> None:
    world.server.weigh(2, MORNING - timedelta(days=2), 70.0)
    world.server.plan["list"] = [Answer(body=json.dumps(
        {"status": 0, "body": {"measuregrps": [], "more": True, "offset": 1}}).encode())]
    connected(world, athlete)
    assert stored(athlete) == {2: 70.0}  # the next page, from where the answer said


def test_a_new_login_that_cannot_be_written_is_never_used(world: World, athlete: Athlete,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    connected(world, athlete)

    def full(*_: object) -> None:
        raise OSError("no space")

    world.pass_time(hours=12)
    with monkeypatch.context() as patched:
        patched.setattr(withings_login.os, "replace", full)
        assert world.fetch(athlete) == "login_not_saved"
    assert world.server.count("list") == 0
    world.pass_time(hours=1)
    assert world.fetch(athlete) == "ok"


def test_a_disk_that_is_full_for_a_day_does_not_cost_the_login(world: World, athlete: Athlete,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    world.server.weigh(1, MORNING, 71.4)
    connected(world, athlete)
    asked = len(world.server.asked)

    def full(_: int) -> None:
        raise OSError(28, "no room")

    with monkeypatch.context() as patched:
        patched.setattr(withings_login.os, "fsync", full)
        assert set(pass_days(world, athlete, 1)) == {"login_not_saved"}
    assert len(world.server.asked) == asked  # a new login begins the end of the old one: none was asked for
    assert "ok" in pass_days(world, athlete, 0.5)


def test_a_lost_login_asks_nothing_and_he_connects_again(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    world.login_files()[0].unlink()
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "login_lost"
    assert world.server.asked == []
    assert world.connect(athlete) is Ending.CONNECTED
    assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 71.4}


def test_a_dead_refresh_token_waits_longer_each_time(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    world.server.refreshes.clear()
    waits = []
    world.pass_time(hours=12)
    for _ in range(7):
        assert world.fetch(athlete) == "token_rejected"
        hold = world.link(athlete).hold_until
        assert hold is not None
        waits.append((hold - world.now) / timedelta(hours=1))
        world.pass_time(hours=waits[-1])
    assert waits == [1, 2, 4, 8, 16, 24, 24]
    assert world.link(athlete).failing_since == START + timedelta(hours=12)
    assert withings_state.status(world.now).failing


# ------------------------------------------------------------------ refusals and cut-off answers


@pytest.mark.parametrize(("answer", "code", "hours"), [
    (Answer(status=429, retry_after="18000"), "rate_limited", 5), (Answer(status=429), "rate_limited", 1),
    (Answer(number=601), "rate_limited", 1), (Answer(number=277), "forbidden", 1),
    (Answer(number=2556), "http_error", 1), (Answer(number=503), "http_error", 1),
    (Answer(status=503), "service_unavailable", 1), (Answer(cut=True), "network_error", 1),
    (Answer(hang=2.5), "network_error", 1), (Answer(), "bad_response", 1),
    (Answer(status=302), "http_error", 1),
])
def test_a_failure_is_a_code_and_a_wait(world: World, athlete: Athlete, answer: Answer, code: str,
                                        hours: int, caplog: pytest.LogCaptureFixture) -> None:
    connected(world, athlete)
    world.pass_time(hours=12)
    world.server.always["list"] = answer
    with caplog.at_level(logging.DEBUG):
        assert world.fetch(athlete) == code
    link = world.link(athlete)
    assert (link.hold_until, link.last_ok_at) == (world.now + timedelta(hours=hours), START)
    assert withings_sync.due(world.now + timedelta(minutes=59)) == []
    assert stored(athlete) == {1: 71.4}
    text = caplog.text + repr(link.__dict__)
    assert not [marker for marker in (*MARKERS, "71.4", "71400") if marker in text]


def test_a_good_fetch_clears_the_wait(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    world.pass_time(hours=12)
    world.server.plan["list"] = [Answer(number=601)]
    world.fetch(athlete)
    world.pass_time(hours=1)
    assert world.fetch(athlete) == "ok"
    link = world.link(athlete)
    assert (link.refusals, link.hold_until, link.failing_since) == (0, None, None)


# ------------------------------------------------------------------ "Fetch now", and two at once


def _refusal(call: Callable[[], object]) -> Refusal:
    with pytest.raises(LinkRefused) as refused:
        call()
    return refused.value.code


def test_fetch_now(world: World, athlete: Athlete) -> None:
    def ask() -> None:
        withings_state.ask(athlete, world.now)

    assert _refusal(ask) is Refusal.NOT_CONNECTED
    connected(world, athlete)
    assert _refusal(ask) is Refusal.TOO_SOON  # the connect asked for one just now
    world.pass_time(minutes=5)
    ask()
    assert withings_state.state_of(athlete, world.now).running
    assert _refusal(ask) is Refusal.TOO_SOON
    assert waiting_jobs() == [withings_state.FETCH_TASK]  # the connect's own still waits: one is enough
    assert world.fetch(athlete) == "ok"
    assert not withings_state.state_of(athlete, world.now).running
    world.pass_time(minutes=5)
    WithingsLink.objects.of(athlete).update(started_at=world.now)
    assert _refusal(ask) is Refusal.RUNNING
    world.pass_time(minutes=5)
    world.server.always["list"] = Answer(number=601)
    ask()
    world.fetch(athlete)
    world.pass_time(minutes=6)
    assert _refusal(ask) is Refusal.WAITING
    WithingsLink.objects.of(athlete).update(result="key_rejected")
    ask()  # he may have put the secrets right


@pytest.mark.django_db(transaction=True)
def test_never_two_at_once(world: World) -> None:
    from threading import Thread

    athlete = Athlete.objects.create(email="one@example.invalid")
    world.server.weigh(1, MORNING, 71.4)
    world.connect(athlete)
    found: list[str | None] = []

    def other_worker() -> None:
        try:
            found.append(withings_sync.run(athlete.pk, lambda: False))
        finally:
            connections.close_all()

    with connection.cursor() as cursor:  # a committed test: the job tables are not emptied after it
        cursor.execute("DELETE FROM procrastinate_jobs")
    with locks.withings_lock(athlete.pk) as mine:
        assert mine
        thread = Thread(target=other_worker)
        thread.start()
        thread.join(10)
    assert found == [None]
    assert world.server.count("list") == 0
    assert world.fetch(athlete) == "ok"


def test_a_worker_told_to_stop_goes_on_later(world: World, athlete: Athlete) -> None:
    for number in range(1, 10):
        world.server.weigh(number, MORNING - timedelta(days=number), 70.0)
    world.server.page_size = 3
    world.connect(athlete)
    assert world.fetch(athlete, stop=lambda: len(stored(athlete)) >= 3) == "stopped"
    assert len(stored(athlete)) == 3
    link = world.link(athlete)
    assert (link.failing_since, link.hold_until, link.whole_at) == (None, None, None)
    world.pass_time(minutes=10)
    assert world.fetch(athlete) == "ok"
    assert len(stored(athlete)) == 9


# ------------------------------------------------------------------ disconnecting


def test_disconnect_forgets_the_login_and_asks_about_the_weights(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    weight.type_in(athlete, START.date() - timedelta(days=9), 72.0)
    withings_state.disconnect(athlete, keep_weights=True)
    assert (world.login_files(), stored(athlete)) == ([], {1: 71.4})
    state = withings_state.state_of(athlete, world.now)
    assert (state.connected, state.scale_weights, state.result) == (False, 1, "")
    assert withings_sync.due(world.now + timedelta(days=9)) == []
    world.connect(athlete)
    assert world.fetch(athlete) == "ok"
    assert stored(athlete) == {1: 71.4}  # again, and not twice
    withings_state.disconnect(athlete, keep_weights=False)
    assert BodyMeasurement.objects.of(athlete).get().source == "typed"
    assert world.link(athlete).account == ""


def test_a_disconnect_takes_the_permission_back_at_withings(world: World, athlete: Athlete,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    connected(world, athlete)
    before = len(world.server.asked)
    states: list[tuple[str, list[Path]]] = []
    real = WithingsClient.revoke

    def spied(self: WithingsClient, user_id: str) -> None:
        states.append((world.link(athlete).mark, world.login_files()))
        real(self, user_id)

    monkeypatch.setattr(WithingsClient, "revoke", spied)
    assert withings_state.disconnect(athlete, keep_weights=True) is Told.TOLD
    assert states == [("", [])]  # forgotten here before Withings is asked
    assert [kind for kind, _ in world.server.asked[before:]] == ["nonce", "token"]
    assert world.server.revoked == [str(PERSON)]
    assert withings_state.disconnect(athlete, keep_weights=True) is Told.NOTHING
    assert len(world.server.asked) == before + 2


@pytest.mark.parametrize("how", ["refused", "no answer", "too slow", "no key", "file lost"])
def test_a_disconnect_withings_cannot_be_told_of_is_done_all_the_same(
        world: World, athlete: Athlete, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    world.server.weigh(1, MORNING, 71.4)
    connected(world, athlete)
    before = len(world.server.asked)
    if how == "refused":
        world.server.always["token"] = Answer(number=503)
    elif how == "no answer":
        world.server.always["nonce"] = Answer(cut=True)
    elif how == "too slow":
        monkeypatch.setattr(withings, "REVOKE_WHOLE_S", 0.2)
        world.server.always["nonce"] = Answer(hang=1.0)
    elif how == "no key":
        monkeypatch.setattr(withings_state, "make_client", lambda: WithingsClient("", ""))
    else:
        world.login_files()[0].unlink()
    began = time.monotonic()
    assert withings_state.disconnect(athlete, keep_weights=False) is Told.NOT_TOLD
    assert time.monotonic() - began < 0.9
    assert (world.link(athlete).mark, world.login_files(), stored(athlete)) == ("", [], {})
    assert len(world.server.asked) - before == {"refused": 2, "no key": 0, "file lost": 0}.get(how, 1)


def test_connecting_again_takes_nothing_back(world: World, athlete: Athlete) -> None:
    """It would end the new login too."""
    connected(world, athlete)
    assert world.connect(athlete) is Ending.CONNECTED
    assert (world.server.revoked, world.fetch(athlete)) == ([], "ok")


def test_a_login_that_belongs_to_no_connection_is_deleted(world: World, athlete: Athlete,
                                                          other_athlete: Athlete) -> None:
    """A dump from before the sign-in was restored; the other's connection stays."""
    connected(world, athlete)
    connected(world, other_athlete)
    assert len(world.login_files()) == 2
    WithingsLink.objects.of(athlete).delete()
    withings_state.forget_strays()
    assert [path.name for path in world.login_files()] == [f"withings-login-{other_athlete.pk}.json"]
    withings_state.forget_strays()
    world.pass_time(hours=12)
    assert world.fetch(other_athlete) == "ok"
    WithingsLink.objects.of(other_athlete).update(mark="")
    withings_state.forget_strays()
    assert world.login_files() == []


def test_a_fetch_that_runs_while_he_disconnects_stores_nothing(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    world.pass_time(hours=12)
    world.server.weigh(2, world.now, 70.0)

    def disconnect_first() -> bool:
        if world.link(athlete).mark:
            withings_state.disconnect(athlete, keep_weights=False)
        return False

    assert world.fetch(athlete, stop=disconnect_first) is None
    assert stored(athlete) == {}
    assert world.login_files() == []  # nor did its renewal bring the login back
    assert world.link(athlete).next_at is None


def test_an_answer_on_its_way_while_he_disconnects_is_not_stored(world: World, athlete: Athlete) -> None:
    assert world.connect(athlete) is Ending.CONNECTED  # a fresh login: no renewal that would notice

    def disconnect_first() -> bool:
        if world.link(athlete).mark:
            withings_state.disconnect(athlete, keep_weights=False)
        return False

    assert world.fetch(athlete, stop=disconnect_first) is None
    assert len(world.server.lists()) == 1  # Withings did answer
    assert stored(athlete) == {}
    assert world.link(athlete).last_run_at is None


def test_what_he_typed_in_is_never_taken_for_deleted(world: World, athlete: Athlete) -> None:
    weight.type_in(athlete, START.date() - timedelta(days=1), 72.0)
    connected(world, athlete)  # the whole list, which can't have it
    assert BodyMeasurement.objects.of(athlete).filter(source="typed").count() == 1
    assert withings_state.known_counts(world.link(athlete).counts)["removed"] == 0


def test_a_login_file_that_cannot_be_deleted_undoes_the_disconnect(world: World, athlete: Athlete,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    connected(world, athlete)

    def refuse(*_: object) -> None:
        raise PermissionError

    monkeypatch.setattr(withings_login.LoginFile, "forget", refuse)
    assert _refusal(lambda: withings_state.disconnect(athlete, keep_weights=False)) is Refusal.FILE
    assert world.link(athlete).mark
    assert stored(athlete) == {1: 71.4}


def test_each_athlete_has_a_connection_of_their_own(world: World, athlete: Athlete,
                                                    other_athlete: Athlete) -> None:
    connected(world, athlete)
    world.server.person = 5
    assert world.connect(other_athlete) is Ending.CONNECTED
    assert world.fetch(other_athlete) == "ok"
    withings_state.disconnect(other_athlete, keep_weights=False)
    assert stored(athlete) == {1: 71.4}
    assert world.link(athlete).mark
    assert len(world.login_files()) == 1


def test_a_day_without_a_weight_is_a_day_without_one(world: World, athlete: Athlete) -> None:
    world.server.weigh(2, MORNING - timedelta(days=2), 71.0)
    connected(world, athlete)
    read = weight.read(athlete)
    assert [(START.date() - day).days for day in read.days] == [2, 0]


def test_nothing_private_is_stored_beside_the_weights(world: World, athlete: Athlete) -> None:
    connected(world, athlete)
    with connection.cursor() as cursor:
        cursor.execute("SELECT (SELECT json_agg(l) FROM training_withingslink l)::text || "
                       "(SELECT json_agg(b) FROM training_scaleweight b)::text || "
                       "coalesce((SELECT json_agg(j) FROM procrastinate_jobs j)::text, '')")
        row = cursor.fetchone()
    assert row is not None
    assert not [marker for marker in (*MARKERS, "71.4", "71400") if marker in row[0]]
