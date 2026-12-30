"""Fetching the nights over a real connection from a made-up Withings: what is asked for, both readings of
"up to 7 days", corrections, deletions, failures, and what v0.7.2 leaves behind. Every value is made up."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise

import pytest
from fake_withings import FIRST_WEEK, INSIDE, LAST_WEEK, MARKERS, NO_LIMIT, REFUSES, TOO_LONG, Answer
from withings_world import START, World, night, nights_of, seal, seal_nights, stored, withings_server, world

from trailden_web.core.models import Athlete
from trailden_web.training import jobs, sleep, withings_nights, withings_state, withings_sync
from trailden_web.training.models import MatNight, ScaleWeight, WithingsLink
from trailden_web.training.withings_state import Ending

__all__ = ["withings_server", "world"]
pytestmark = pytest.mark.django_db
RULES = (NO_LIMIT, REFUSES, FIRST_WEEK, LAST_WEEK)
WAKES = datetime(2026, 12, 20, 5, 30, tzinfo=UTC)  # this morning, 6:30 at home
DAY = timedelta(days=1)
KNOWN = {"nights_new", "nights_changed", "nights_removed", "nights_others", "nights_odd", "nights_empty",
         "nights_unfinished", "nights_not_believed"}


def fill(world: World, *days_ago: int) -> None:
    """A night that ended so many days ago, numbered 1000 and that."""
    for n in days_ago:
        end = WAKES - n * DAY
        world.server.sleep(1000 + n, end - timedelta(hours=8), end)


def held(athlete: Athlete) -> list[int]:
    return [number - 1000 for number in nights_of(athlete)]


def counts(world: World, athlete: Athlete) -> dict[str, int]:
    return {name: value for name, value in withings_state.known_counts(world.link(athlete).counts).items()
            if name in KNOWN and value}


def windows(world: World) -> list[tuple[str, str]]:
    return [(form["startdateymd"], form["enddateymd"]) for form in world.server.night_lists()
            if "startdateymd" in form]


# ------------------------------------------------------------------ the history, whatever "7 days" means


def read_everything(world: World, athlete: Athlete) -> int:
    """Fetch until the whole history is there; how many fetches it took."""
    runs = 1
    assert world.fetch(athlete) == "ok"
    while world.link(athlete).nights_whole_at is None:  # week by week: the rest comes ten minutes later
        assert world.link(athlete).next_at == world.now + timedelta(minutes=10)
        world.pass_time(minutes=10)
        assert world.fetch(athlete) == "ok"
        runs += 1
    return runs


@pytest.mark.parametrize("rule", [*RULES, INSIDE])
def test_the_whole_history_comes_once_whatever_seven_days_means(world: World, athlete: Athlete,
                                                                rule: str) -> None:
    """Also what lies before most of a year without a night."""
    world.server.week_rule, world.server.changes_reach = rule, timedelta(days=20)
    there = [n for n in range(1, 700) if n % 6 and not 100 < n < 400]
    fill(world, *there)
    assert world.connect(athlete) is Ending.CONNECTED
    runs = read_everything(world, athlete)
    assert held(athlete) == there
    link = world.link(athlete)
    assert (link.nights_whole_at, link.nights_until, link.nights_back_to) == (world.now, world.now, None)
    assert runs == (1 if rule == NO_LIMIT else 14)
    if rule != NO_LIMIT:
        weeks = sorted({pair for pair in windows(world) if pair != ("2014-01-01", "2026-12-21")})
        assert weeks[0][0] < "2014-01-01"
        assert all((date.fromisoformat(last) - date.fromisoformat(first)).days == 6 for first, last in weeks)
        assert all(later[0] <= earlier[1] for earlier, later in pairwise(weeks))  # none lies between two
        assert len(windows(world)) < 850
    # Four weeks later it is read again, and past the oldest one half a year is enough.
    world.server.asked.clear()
    world.pass_time(days=28)
    assert world.fetch(athlete) == "ok"
    while world.link(athlete).nights_whole_at != world.now:
        world.pass_time(minutes=10)
        assert world.fetch(athlete) == "ok"
    assert held(athlete) == there
    assert len(windows(world)) < 200


def test_a_mat_not_used_for_months_is_found_the_first_time(world: World, athlete: Athlete) -> None:
    world.server.week_rule = REFUSES
    fill(world, *range(40, 400))
    world.connect(athlete)
    read_everything(world, athlete)
    assert len(held(athlete)) == 360


def test_what_is_asked_for_is_what_is_used(world: World, athlete: Athlete) -> None:
    fill(world, *range(20))
    world.connect(athlete)
    world.fetch(athlete)
    [asked] = world.server.night_lists()
    assert (asked["action"], asked["startdateymd"], asked["enddateymd"]) == (
        "getsummary", "2014-01-01", "2026-12-21")
    assert "sleep_score" not in asked["data_fields"]
    world.pass_time(hours=12)
    world.fetch(athlete)
    assert [set(form) - {"action", "data_fields"} for form in world.server.night_lists()[1:]] == [
        {"lastupdate"}, {"startdateymd", "enddateymd"}]
    assert world.server.night_lists()[1]["lastupdate"] == str(int((START - DAY).timestamp()))
    assert windows(world)[1:] == [("2026-10-21", "2026-12-21")]


def test_a_list_in_pages_is_read_to_its_end(world: World, athlete: Athlete) -> None:
    fill(world, *range(50))
    world.server.page_size = 20
    world.connect(athlete)
    assert world.fetch(athlete) == "ok"
    assert held(athlete) == list(range(50))
    assert [form.get("offset") for form in world.server.night_lists()] == [None, "20", "40"]


def test_only_the_mat_counts(world: World, athlete: Athlete) -> None:
    fill(world, *range(12))
    world.server.sleep(1, WAKES - 9 * DAY, WAKES - 9 * DAY + timedelta(hours=1), model=16, model_id=93)
    world.server.sleep(2, WAKES - 8 * DAY, WAKES - 8 * DAY + timedelta(hours=1), more={"startdate": 7})
    world.connect(athlete)
    assert world.fetch(athlete) == "ok"
    assert held(athlete) == list(range(12))
    assert counts(world, athlete) == {"nights_new": 12, "nights_others": 1, "nights_odd": 1}
    # The entry is a watch's all of a sudden: it goes.
    world.server.beds[1003].model = 16
    world.server.beds[1003].changed = world.server.now = world.now
    world.pass_time(hours=12)
    world.fetch(athlete)
    assert 3 not in held(athlete)


# ------------------------------------------------------------------ corrections and deletions


@pytest.mark.parametrize("rule", RULES)
def test_a_correction_and_a_new_night(world: World, athlete: Athlete, rule: str) -> None:
    world.server.week_rule = rule
    fill(world, *range(1, 30))
    world.connect(athlete)
    world.fetch(athlete)
    world.pass_time(hours=12)
    fill(world, 0)
    world.server.correct_night(1009, total_sleep_time=20_000)
    assert world.fetch(athlete) == "ok"
    assert (len(held(athlete)), nights_of(athlete)[1009].measured.asleep_s) == (30, 20_000)
    assert counts(world, athlete) == {"nights_new": 1, "nights_changed": 1}


@pytest.mark.parametrize("rule", RULES)
def test_a_deleted_night_goes_when_two_lists_lack_it(world: World, athlete: Athlete, rule: str) -> None:
    world.server.week_rule = rule
    fill(world, *range(30))
    world.connect(athlete)
    read_everything(world, athlete)
    del world.server.beds[1012]
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"
    assert 12 in held(athlete)
    assert MatNight.objects.get(source_id=1012).missing_since == world.now
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"
    assert 12 not in held(athlete)
    assert len(held(athlete)) == 29
    assert counts(world, athlete) == {"nights_removed": 1}


@pytest.mark.parametrize("rule", RULES)
def test_a_few_nights_stay_when_an_answer_holds_a_week_of_them(world: World, athlete: Athlete, rule: str
                                                               ) -> None:
    """Two missing would be believed at once: so the 60 days are asked for week by week first."""
    world.server.week_rule = rule
    fill(world, 1, 20, 40)
    world.connect(athlete)
    world.fetch(athlete)
    for _ in range(3):
        world.pass_time(hours=12)
        assert world.fetch(athlete) == "ok"
        assert held(athlete) == [1, 20, 40]
        assert not MatNight.objects.filter(missing_since__isnull=False).exists()


def test_a_night_that_loses_its_numbers_goes_as_a_deleted_one(world: World, athlete: Athlete) -> None:
    fill(world, *range(20))
    world.connect(athlete)
    world.fetch(athlete)
    world.server.beds[1004].data.clear()
    for _ in range(2):
        world.pass_time(hours=12)
        world.fetch(athlete)
    assert 4 not in held(athlete)


def test_an_old_night_that_is_deleted_goes_with_the_next_whole_list(world: World, athlete: Athlete) -> None:
    fill(world, *range(0, 200, 2))
    world.connect(athlete)
    world.fetch(athlete)
    del world.server.beds[1150]
    world.pass_time(days=27)
    fill(world, *range(-27, 0))
    world.fetch(athlete)
    assert 150 in held(athlete)
    world.pass_time(days=1)
    world.fetch(athlete)
    world.pass_time(hours=12)  # it waits for a second list: the whole one again
    world.fetch(athlete)
    assert 150 not in held(athlete)
    assert 148 in held(athlete)


@pytest.mark.parametrize("rule", [NO_LIMIT, REFUSES])
def test_a_list_that_lacks_most_of_them_is_not_believed(world: World, athlete: Athlete, rule: str) -> None:
    world.server.week_rule = rule
    fill(world, *range(30))
    world.server.weigh(1, WAKES, 71.4)
    world.connect(athlete)
    read_everything(world, athlete)
    for n in range(20):
        del world.server.beds[1000 + n]
    for _ in range(3):
        world.pass_time(hours=12)
        assert world.fetch(athlete) == "ok"  # the weights' part is
        assert withings_state.state_of(athlete, world.now).nights_result == "nights_not_believed"
    assert len(held(athlete)) == 30
    assert counts(world, athlete)["nights_not_believed"] == 20


def test_weights_that_are_not_believed_do_not_keep_the_nights_away(world: World, athlete: Athlete) -> None:
    for number in range(1, 6):
        world.server.weigh(number, WAKES - number * DAY, 71.4)
    fill(world, *range(1, 20))
    world.connect(athlete)
    world.fetch(athlete)
    world.server.groups = {5: world.server.groups[5]}
    fill(world, 0)
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "list_not_believed"
    assert (0 in held(athlete), len(stored(athlete))) == (True, 5)
    assert world.link(athlete).nights_until == world.now


def test_an_empty_list_removes_nothing(world: World, athlete: Athlete) -> None:
    fill(world, *range(20))
    world.connect(athlete)
    world.fetch(athlete)
    world.server.beds.clear()
    for _ in range(3):
        world.pass_time(hours=13)
        world.fetch(athlete)
    assert len(held(athlete)) == 20


# ------------------------------------------------------------------ no mat, no permission


@pytest.mark.parametrize("rule", [NO_LIMIT, REFUSES])
def test_a_scale_alone_costs_few_requests_and_a_mat_is_found_when_it_comes(world: World, athlete: Athlete,
                                                                           rule: str) -> None:
    world.server.week_rule = rule
    world.connect(athlete)
    assert world.fetch(athlete) == "ok"
    assert len(world.server.night_lists()) == 7  # everything, whether there is any, five weeks one by one
    world.server.asked.clear()
    world.pass_time(hours=12)
    world.fetch(athlete)
    assert len(world.server.night_lists()) <= 13
    fill(world, *range(3))
    world.pass_time(hours=12)
    world.fetch(athlete)
    assert held(athlete) == [0, 1, 2]


def test_sleep_he_left_out_is_no_failure_and_the_weights_come(world: World, athlete: Athlete) -> None:
    world.server.scope = "user.metrics"
    world.server.weigh(1, WAKES, 71.4)
    world.connect(athlete)
    assert world.fetch(athlete) == "ok"
    link = world.link(athlete)
    assert (link.nights_refused_at, link.failing_since, stored(athlete)) == (world.now, None, {1: 71.4})
    assert withings_state.state_of(athlete, world.now).sleep_refused
    world.pass_time(hours=12)
    world.server.asked.clear()
    assert world.fetch(athlete) == "ok"
    assert world.server.night_lists() == []  # not asked again for a week
    # He signs in again, with sleep this time.
    world.server.scope = "user.metrics,user.activity"
    fill(world, *range(10))
    assert world.connect(athlete) is Ending.CONNECTED
    assert world.fetch(athlete) == "ok"
    assert (len(held(athlete)), withings_state.state_of(athlete, world.now).sleep_refused) == (10, False)


def test_the_sleep_alone_refused_as_a_lost_login_is_refused_sleep(world: World, athlete: Athlete) -> None:
    world.server.always["nights"] = Answer(number=401)
    world.connect(athlete)
    assert world.fetch(athlete) == "ok"
    assert world.link(athlete).nights_refused_at == world.now


# ------------------------------------------------------------------ failures


@pytest.mark.parametrize(("answer", "code"), [
    (Answer(number=601), "rate_limited"), (Answer(status=429, retry_after="7200"), "rate_limited"),
])
def test_wait_is_said_to_the_whole_fetch_and_the_weights_are_remembered(
        world: World, athlete: Athlete, answer: Answer, code: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    world.server.weigh(1, WAKES, 71.4)
    fill(world, *range(10))
    world.connect(athlete)
    world.server.always["nights"] = answer
    assert world.fetch(athlete) == code
    link = world.link(athlete)
    assert (link.result, link.changes_until, link.nights_until, link.failing_since) == (
        code, world.now, None, world.now)
    assert link.next_at is not None
    assert link.next_at >= world.now + timedelta(hours=1)
    world.server.always.clear()
    world.pass_time(hours=3)
    assert world.fetch(athlete) == "ok"
    assert len(held(athlete)) == 10
    assert not any(marker in caplog.text for marker in (*MARKERS, "71.4", "25920", "2026-12"))


@pytest.mark.parametrize(("answer", "code"), [
    (Answer(number=9999), "http_error"), (Answer(body=b"BODYMARKER"), "bad_response"),
    (Answer(body=b'{"status":0,"body":{}}'), "bad_response"), (Answer(status=403), "forbidden"),
    (Answer(number=293), "http_error"), (Answer(number=522), "service_unavailable"),
    (Answer(status=500), "service_unavailable"), (Answer(cut=True), "network_error"),
])
def test_when_only_the_nights_fail_the_weights_come_at_their_times(
        world: World, athlete: Athlete, answer: Answer, code: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    fill(world, *range(1, 10))
    world.connect(athlete)
    world.server.always["nights"] = answer
    waits = []
    for n in range(12):
        world.server.weigh(n + 1, world.now, 71.4)
        assert world.fetch(athlete) == "ok"
        link = world.link(athlete)
        assert (len(stored(athlete)), link.last_ok_at, link.hold_until) == (n + 1, world.now, None)
        state = withings_state.state_of(athlete, world.now)
        assert (state.result, state.nights_result, state.sleep_refused) == ("ok", code, False)
        assert not withings_state.fails(link, world.now)
        assert withings_state.nights_fail(link, world.now) is (world.now - START >= DAY)
        reading = withings_state.status(world.now)
        assert (reading.result, reading.failing) == (code, world.now - START >= DAY)
        assert link.next_at is not None
        waits.append(round((link.next_at - world.now).total_seconds() / 60))
        world.now = world.server.now = link.next_at
    # As long as it has failed so far, and never past a slot: 21 and 9 at home, 12 hours after the start.
    assert waits == [10, 10, 20, 40, 80, 160, 320, 80, 720, 720, 720, 720]
    world.server.always.clear()
    assert world.fetch(athlete) == "ok"
    link = world.link(athlete)
    assert (len(held(athlete)), link.nights_result, link.nights_failing_since) == (9, None, None)
    assert not any(marker in caplog.text for marker in (*MARKERS, "71.4", "9999", "293"))


def test_a_question_withings_cannot_answer_is_asked_in_weeks(world: World, athlete: Athlete) -> None:
    """The whole history in one go takes it too long; every shorter question is answered."""
    world.server.week_rule = TOO_LONG
    fill(world, *range(100))
    world.connect(athlete)
    assert read_everything(world, athlete) > 1
    assert (len(held(athlete)), withings_state.state_of(athlete, world.now).nights_result) == (100, "")
    world.pass_time(hours=12)  # and the last 60 days, every time
    fill(world, -1)
    assert world.fetch(athlete) == "ok"
    assert -1 in held(athlete)
    assert withings_state.state_of(athlete, world.now).nights_result == ""


@pytest.mark.parametrize("answer", [Answer(number=9999), Answer(number=522), Answer(number=601)])
def test_a_long_history_goes_on_at_the_week_that_failed(world: World, athlete: Athlete, answer: Answer
                                                        ) -> None:
    world.server.week_rule, world.server.changes_reach = REFUSES, DAY
    fill(world, *range(100))
    world.connect(athlete)
    world.server.plan["nights"] = [None] * 6 + [answer]  # the long one, all changes, four weeks
    world.fetch(athlete)
    link = world.link(athlete)
    assert (link.nights_back_to, link.nights_until) == (date(2026, 12, 21) - 24 * DAY, world.now)
    assert 0 < len(held(athlete)) < 100
    assert link.next_at is not None
    world.now = world.server.now = link.next_at
    world.server.asked.clear()
    assert world.fetch(athlete) == "ok"
    assert windows(world)[0][1] == (date(2026, 12, 21) - 20 * DAY).isoformat()
    assert len(held(athlete)) == 100
    assert withings_state.state_of(athlete, world.now).nights_result == ""


def test_what_the_nights_lacked_is_not_said_next_to_a_failure_of_everything(world: World, athlete: Athlete
                                                                            ) -> None:
    fill(world, *range(1, 10))
    world.connect(athlete)
    world.server.always["nights"] = Answer(number=9999)
    world.fetch(athlete)
    assert withings_state.state_of(athlete, world.now).nights_result == "http_error"
    world.server.always["list"] = Answer(number=522)
    world.pass_time(hours=1)
    assert world.fetch(athlete) == "service_unavailable"
    assert withings_state.state_of(athlete, world.now).nights_result == ""


def test_the_open_page_asks_less_often_while_the_nights_fail(world: World, athlete: Athlete) -> None:
    fill(world, *range(1, 10))
    world.connect(athlete)
    world.server.always["nights"] = Answer(number=9999)
    world.fetch(athlete)
    for hours, may in ((1, False), (1.9, False), (0.2, True)):
        world.pass_time(hours=hours)
        assert withings_state.may_look(world.link(athlete), world.now) is may


@pytest.mark.parametrize("asks", [withings_state.look, withings_state.ask])
def test_asking_does_not_hide_that_nothing_is_fetched_any_more(
        world: World, athlete: Athlete, asks: Callable[[Athlete, datetime], None]) -> None:
    """The job fails before its fetch begins. He opens the page every few hours, or presses "Fetch now"."""
    fill(world, *range(1, 10))
    world.connect(athlete)
    read_everything(world, athlete)
    due = world.link(athlete).next_at
    assert due is not None
    assert due > world.now + timedelta(hours=1)
    asks(athlete, world.now + timedelta(hours=1))
    asked = world.link(athlete)
    assert asked.next_at == asked.asked_at == world.now + timedelta(hours=1)  # at once, not at the slot
    for hours in range(4, 26, 3):
        moment = world.now + timedelta(hours=hours)
        asks(athlete, moment)
        assert world.link(athlete).asked_at == moment
        assert withings_state.nights_fail(world.link(athlete), moment) is (hours > 25)
    later = world.now + timedelta(hours=26)
    asks(athlete, later)
    assert withings_state.nights_fail(world.link(athlete), later)


def test_the_first_nights_of_a_mat_bring_the_whole_history(world: World, athlete: Athlete) -> None:
    """Nothing was found for a while (its old nights are in no list of changes): then one night comes."""
    world.server.week_rule, world.server.changes_reach = REFUSES, DAY
    fill(world, *range(300, 320))
    world.connect(athlete)
    read_everything(world, athlete)
    assert held(athlete) == []
    world.pass_time(hours=12)
    end = world.now - timedelta(hours=1)
    world.server.sleep(1, end - timedelta(hours=8), end)
    world.fetch(athlete)
    while world.link(athlete).nights_whole_at is None:
        world.pass_time(minutes=10)
        assert world.fetch(athlete) == "ok"
    assert len(held(athlete)) == 21


def test_once_nights_have_come_a_refusal_is_a_failure_and_not_his_doing(world: World, athlete: Athlete
                                                                        ) -> None:
    fill(world, *range(1, 10))
    world.connect(athlete)
    world.fetch(athlete)
    for answer in (Answer(number=277), Answer(number=401), Answer(status=403)):
        world.server.always["nights"] = answer
        world.pass_time(hours=12)
        assert world.fetch(athlete) == "ok"
        state = withings_state.state_of(athlete, world.now)
        assert (state.sleep_refused, state.nights_result) in (
            (False, "forbidden"), (False, "token_rejected"))
    world.server.always.clear()
    fill(world, 0)
    world.pass_time(hours=12)
    world.fetch(athlete)
    assert 0 in held(athlete)


def test_fetch_now_asks_for_refused_nights_again(world: World, athlete: Athlete) -> None:
    fill(world, *range(10))
    world.server.always["nights"] = Answer(number=277)
    world.connect(athlete)
    world.fetch(athlete)
    assert withings_state.state_of(athlete, world.now).sleep_refused
    world.server.always.clear()
    world.pass_time(hours=1)
    withings_state.ask(athlete, world.now)
    assert world.fetch(athlete) == "ok"
    assert (len(held(athlete)), withings_state.state_of(athlete, world.now).sleep_refused) == (10, False)


def test_a_run_that_is_cut_off_keeps_what_it_had_and_goes_on(world: World, athlete: Athlete) -> None:
    """Killed in the middle of the weeks: on record as failed, and the next one brings the rest."""
    world.server.week_rule, world.server.changes_reach = REFUSES, DAY
    fill(world, *range(100))
    world.connect(athlete)
    real, asked = withings_nights.Fetch._list, [0]

    def dies(self: withings_nights.Fetch, *what: date) -> withings_nights.Listed:
        asked[0] += 1
        if asked[0] == 8:
            raise SystemExit
        return real(self, *what)  # type: ignore[arg-type]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(withings_nights.Fetch, "_list", dies)
        with pytest.raises(SystemExit):
            world.fetch(athlete)
    link = world.link(athlete)
    assert (link.result, link.next_at) == ("cut_off", world.now + timedelta(minutes=10))
    assert 0 < len(held(athlete)) < 100
    world.pass_time(minutes=10)
    assert world.fetch(athlete) == "ok"
    assert len(held(athlete)) == 100


def test_a_stop_ends_the_part_and_the_next_one_goes_on_where_it_was(world: World, athlete: Athlete) -> None:
    world.server.week_rule, world.server.changes_reach = REFUSES, DAY
    fill(world, *range(100))
    world.connect(athlete)
    assert world.fetch(athlete, stop=lambda: len(windows(world)) > 5) == "ok"
    link = world.link(athlete)
    back_to = link.nights_back_to
    assert back_to == date(2026, 12, 21) - 30 * DAY  # five weeks, each with a day of the next
    assert (link.failing_since, link.next_at) == (None, world.now + timedelta(minutes=10))
    assert 0 < len(held(athlete)) < 100
    world.server.asked.clear()
    world.pass_time(minutes=10)
    assert world.fetch(athlete) == "ok"
    assert windows(world)[0][1] == (back_to + 4 * DAY).isoformat()
    assert len(held(athlete)) == 100


def test_a_slow_withings_is_read_in_smaller_parts(world: World, athlete: Athlete,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    world.server.week_rule, world.server.changes_reach = REFUSES, DAY
    fill(world, *range(20))
    world.connect(athlete)
    monkeypatch.setattr(withings_sync, "PART_FOR_S", 0.0)  # every part is a week
    seen = []
    for _ in range(9):
        assert world.fetch(athlete) == "ok"
        seen.append(world.link(athlete).nights_back_to)
        world.pass_time(minutes=10)
    assert all(later < earlier for earlier, later in pairwise(filter(None, seen)))
    assert len(held(athlete)) == 20


def test_a_stop_before_the_nights_leaves_no_failure(world: World, athlete: Athlete) -> None:
    """Also in the first fetch after the update, which writes whose nights there are."""
    world.server.weigh(1, WAKES, 71.4)
    world.connect(athlete)
    WithingsLink.objects.of(athlete).update(nights_account=None)
    assert world.fetch(athlete, stop=lambda: world.server.count("list") > 0) == "stopped"
    link = world.link(athlete)
    assert (link.failing_since, link.outages, link.nights_account) == (None, 0, link.account)


def test_nothing_is_stored_for_a_connection_that_is_gone(world: World, athlete: Athlete) -> None:
    fill(world, *range(10))
    world.connect(athlete)

    def disconnects() -> bool:
        if world.server.count("nights") == 0 and world.server.count("list") > 0:
            withings_state.disconnect(athlete, keep_weights=False)
        return False

    assert world.fetch(athlete, stop=disconnects) is None
    assert not MatNight.objects.exists()


# ------------------------------------------------------------------ when


@pytest.mark.parametrize(("now", "following"), [
    ("2026-12-20T08:00", "2026-12-20T20:00"),  # 9:00 at home (UTC+1): 21:00
    ("2026-12-20T07:59", "2026-12-20T08:00"),  # a minute before 9: last night may come in it
    ("2026-12-20T06:59", "2026-12-20T08:00"),
    ("2026-12-20T23:30", "2026-12-21T08:00"),
    ("2026-03-28T20:30", "2026-03-29T07:00"),  # the clocks go on in that night: 9:00 is 7:00 UTC
    ("2026-10-24T19:30", "2026-10-25T08:00"),  # and back
])
def test_one_fetch_is_in_his_morning(now: str, following: str) -> None:
    from zoneinfo import ZoneInfo

    assert withings_sync.next_slot(datetime.fromisoformat(f"{now}+00:00"), ZoneInfo("Europe/Budapest")) \
        == datetime.fromisoformat(f"{following}+00:00")


# ------------------------------------------------------------------ keeping, deleting, and v0.7.2


def test_disconnecting_keeps_or_deletes_the_nights_with_the_weights(world: World, athlete: Athlete) -> None:
    fill(world, *range(10))
    world.connect(athlete)
    world.fetch(athlete)
    withings_state.disconnect(athlete, keep_weights=True)
    assert len(held(athlete)) == 10
    assert withings_state.state_of(athlete, world.now).nights == 10
    world.server.person += 1  # another account: not over the nights of the first
    assert world.connect(athlete) is Ending.OTHER_ACCOUNT
    withings_state.disconnect(athlete, keep_weights=False)
    assert held(athlete) == []
    assert world.connect(athlete) is Ending.CONNECTED


def older_release(athlete: Athlete, **values: object) -> None:
    """What v0.7.2 writes: the columns it knows."""
    WithingsLink.objects.of(athlete).update(**values)


def test_nights_v071_did_not_know_of_go_with_what_he_had_deleted(world: World, athlete: Athlete) -> None:
    fill(world, *range(10))
    world.connect(athlete)
    world.fetch(athlete)
    sleep.forget_strays()
    assert len(held(athlete)) == 10
    # v0.7.2 disconnects, and he chooses to delete everything.
    older_release(athlete, mark="", account="", connected_at=None, changes_until=None, whole_at=None)
    sleep.forget_strays()
    assert held(athlete) == []


def test_another_account_v071_connected_starts_without_the_first_ones_nights(world: World,
                                                                             athlete: Athlete) -> None:
    fill(world, *range(10))
    world.connect(athlete)
    world.fetch(athlete)
    world.pass_time(hours=1)
    older_release(athlete, account="b" * 64, connected_at=world.now, changes_until=None, whole_at=None,
                  next_at=world.now)
    world.server.beds.clear()
    world.server.sleep(1050, WAKES - 50 * DAY, WAKES - 50 * DAY + timedelta(hours=7))
    world.server.sleep(1060, WAKES - 60 * DAY, WAKES - 60 * DAY + timedelta(hours=7))
    assert world.fetch(athlete) == "ok"
    assert held(athlete) == [50, 60]


def test_connected_again_by_v071_everything_is_read_again(world: World, athlete: Athlete) -> None:
    """The marks are older than the connection: nights may have changed that no list since would bring."""
    fill(world, *range(200))
    world.connect(athlete)
    world.fetch(athlete)
    world.pass_time(days=2)
    older_release(athlete, connected_at=world.now, changes_until=None, whole_at=None, next_at=world.now)
    world.server.asked.clear()
    assert world.fetch(athlete) == "ok"
    assert windows(world) == [("2014-01-01", "2026-12-23")]


def test_nights_that_can_not_be_opened_are_fetched_again(world: World, athlete: Athlete) -> None:
    fill(world, *range(100))
    world.connect(athlete)
    world.fetch(athlete)
    MatNight.objects.filter(source_id=1090).update(sealed=b"\x01" + bytes(200))
    assert withings_state.state_of(athlete, world.now).unreadable_nights == 1
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"
    assert len(nights_of(athlete)) == 100
    assert counts(world, athlete) == {"nights_new": 1}


# ------------------------------------------------------------------ the open page asks


def test_what_the_open_page_asked_for_leaves_the_fetch_at_nine(world: World, athlete: Athlete) -> None:
    """He looks at 8:15, before Withings has the night: it comes at 9, not at 21."""
    fill(world, *range(1, 20))
    world.connect(athlete)
    world.fetch(athlete)
    world.pass_time(hours=23, minutes=15)
    withings_state.look(athlete, world.now)
    assert world.fetch(athlete) == "ok"
    assert world.link(athlete).next_at == START + DAY
    world.pass_time(minutes=45)
    fill(world, -1)
    assert world.fetch(athlete) == "ok"
    assert -1 in held(athlete)


def test_the_open_page_asks_at_most_every_half_hour(world: World, athlete: Athlete) -> None:
    fill(world, *range(1, 20))
    world.connect(athlete)
    world.fetch(athlete)

    def asks() -> bool:
        before = world.link(athlete).asked_at
        withings_state.look(athlete, world.now)
        return world.link(athlete).asked_at != before

    assert not asks()  # just fetched
    world.pass_time(minutes=29)
    assert not asks()
    world.pass_time(minutes=1)
    assert asks()
    fill(world, 0)
    assert world.fetch(athlete) == "ok"
    assert 0 in held(athlete)
    # A failure's wait is kept, whoever asks.
    world.server.always["list"] = Answer(status=500)
    world.pass_time(hours=12)
    world.fetch(athlete)
    world.pass_time(minutes=40)
    assert not asks()


def test_the_worker_tidies_and_fetches(world: World, athlete: Athlete) -> None:
    from types import SimpleNamespace

    fill(world, *range(10))
    world.connect(athlete)
    jobs.withings_look.func(SimpleNamespace(should_abort=lambda: False), 0)
    assert len(held(athlete)) == 10


def test_a_night_opens_only_as_his_own(world: World, athlete: Athlete, other_athlete: Athlete) -> None:
    seal_nights(athlete, night(1, WAKES - timedelta(hours=8), WAKES))
    seal(athlete, 5, WAKES, "71.4")
    row = MatNight.objects.get()
    MatNight.objects.create(athlete=other_athlete, source_id=1, ended_on=row.ended_on, sealed=row.sealed)
    MatNight.objects.create(athlete=athlete, source_id=2, ended_on=row.ended_on, sealed=row.sealed)
    # A weight's bytes are no night, and a night's no weight.
    MatNight.objects.create(athlete=athlete, source_id=5, ended_on=row.ended_on,
                            sealed=ScaleWeight.objects.get().sealed)
    assert sleep.of_the_mat(athlete.pk).unreadable == 2 == len(sleep.numbers(athlete.pk, date.min)) - 1
    assert sleep.of_the_mat(other_athlete.pk).unreadable == 1
