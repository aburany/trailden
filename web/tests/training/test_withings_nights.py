"""Fetching the nights over a real connection from a made-up Withings: what is asked for, both readings of
"up to 7 days", corrections, deletions, failures, and what v0.7.2 leaves behind. Every value is made up."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

import pytest
from fake_withings import FIRST_WEEK, LAST_WEEK, MARKERS, NO_LIMIT, REFUSES, Answer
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


@pytest.mark.parametrize("rule", RULES)
def test_the_whole_history_comes_once_whatever_seven_days_means(world: World, athlete: Athlete,
                                                                rule: str) -> None:
    world.server.week_rule = rule
    there = [n for n in range(0, 420) if n % 6 and not 100 < n < 200]  # gaps, and three months without
    fill(world, *there)
    assert world.connect(athlete) is Ending.CONNECTED
    assert world.fetch(athlete) == "ok"
    runs = 1
    while world.link(athlete).nights_whole_at is None:  # week by week: the rest comes ten minutes later
        assert world.link(athlete).next_at == world.now + timedelta(minutes=10)
        world.pass_time(minutes=10)
        assert world.fetch(athlete) == "ok"
        runs += 1
    assert held(athlete) == there
    link = world.link(athlete)
    assert (link.nights_whole_at, link.nights_until, link.nights_back_to) == (world.now, world.now, None)
    assert runs == (1 if rule == NO_LIMIT else 2)
    # 60 weeks, one with the days where the two parts meet, and the half year without a night after them.
    assert len(windows(world)) == (1 if rule == NO_LIMIT else 1 + 60 + 1 + 26)
    first = nights_of(athlete)[1001]
    assert (first.start, first.end, first.zone) == (WAKES - DAY - timedelta(hours=8), WAKES - DAY,
                                                    "Europe/Budapest")
    assert (first.measured.asleep_s, first.measured.heart_rate, first.measured.hrv_end) == (25920, 51, 55)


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
    world.fetch(athlete)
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
    world.fetch(athlete)
    for n in range(20):
        del world.server.beds[1000 + n]
    for _ in range(3):
        world.pass_time(hours=12)
        assert world.fetch(athlete) == "nights_not_believed"
    assert len(held(athlete)) == 30
    assert counts(world, athlete)["nights_not_believed"] == 20
    assert world.link(athlete).changes_until == world.now  # the weights' part went well, and is remembered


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
    assert len(world.server.night_lists()) == 6  # everything, then five weeks one by one
    world.server.asked.clear()
    world.pass_time(hours=12)
    world.fetch(athlete)
    assert len(world.server.night_lists()) <= 11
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
    (Answer(number=601), "rate_limited"), (Answer(number=522), "service_unavailable"),
    (Answer(number=9999), "http_error"), (Answer(status=500), "service_unavailable"),
    (Answer(body=b"BODYMARKER"), "bad_response"), (Answer(cut=True), "network_error"),
    (Answer(status=429, retry_after="7200"), "rate_limited"),
])
def test_a_failure_of_the_nights_is_said_and_the_weights_are_remembered(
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


def test_a_run_that_is_cut_off_keeps_what_it_had_and_goes_on(world: World, athlete: Athlete) -> None:
    """Killed in the middle of the weeks: on record as failed, and the next one brings the rest."""
    world.server.week_rule = REFUSES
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


def test_a_stop_is_no_failure(world: World, athlete: Athlete) -> None:
    world.server.week_rule = REFUSES
    fill(world, *range(100))
    world.connect(athlete)
    assert world.fetch(athlete, stop=lambda: len(world.server.night_lists()) > 5) == "stopped"
    assert (world.link(athlete).failing_since, 0 < len(held(athlete)) < 100) == (None, True)
    world.pass_time(minutes=10)
    assert world.fetch(athlete) == "ok"
    assert len(held(athlete)) == 100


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
    ("2026-12-20T07:30", "2026-12-20T20:00"),  # half an hour before 9: that slot is passed over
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
