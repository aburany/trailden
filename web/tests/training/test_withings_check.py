"""``ops/manage.sh withings_check``: Withings' demo account, asked before anything of his. What it prints is
held to counts and fixed words; only the line with FAILED in it may go into a chat, and it holds nothing
of Withings'. No test here may touch a database."""

from __future__ import annotations

import logging
from datetime import timedelta
from io import StringIO
from typing import Any

import pytest
from django.core.management import CommandError, call_command
from fake_withings import FIRST_WEEK, LAST_WEEK, MARKERS, NO_LIMIT, REFUSES, Answer
from withings_world import START, World

from trailden_connectors.withings import WithingsClient
from trailden_web.training import withings_state
from trailden_web.training.management.commands import withings_check

PRIVATE = (*MARKERS, "71.4", "71400", "2026", "nonce")


@pytest.fixture
def checked(world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> Any:
    """Runs the command. What it printed, and what it failed with."""
    monkeypatch.setattr(withings_check, "post_form", world.server.transport)

    def run() -> tuple[list[str], str]:
        out, failed = StringIO(), ""
        with caplog.at_level(logging.DEBUG):
            try:
                call_command("withings_check", stdout=out)
            except CommandError as error:
                failed = str(error)
        text = out.getvalue()
        assert not [private for private in PRIVATE if private in text + failed + caplog.text]
        assert (world.login_files(), world.server.revoked) == ([], [])
        return text.splitlines(), failed

    return run


def weigh(world: World) -> None:
    origins = {1: 0, 2: 0, 3: 1, 4: 4, 5: 2}
    for number, origin in origins.items():
        world.server.weigh(number, START - timedelta(days=100 * number), 71.4, origin=origin)
    world.server.weigh(6, START - timedelta(days=1), 71.4, more={"measures": [], "category": 1594257200})
    world.server.weigh(7, START - timedelta(days=2), 71.4, more={"measures": []})
    world.server.page_size = 3


def test_a_good_check_says_what_we_need_to_know(world: World, checked: Any) -> None:
    weigh(world)
    said, failed = checked()
    assert said == [
        "Withings check, with Withings' own demo account: none of your data. Nothing is stored.",
        "client id and secret: accepted", "demo account: login given",
        "the list, everything by its dates: 3 answers, 7 entries, 3 read as a weight",
        "left out: doubtful 1, others 2, empty 1, odd 0",
        "entries by origin (attrib): 0: 4, 1: 1, 2: 1, 4: 1", "entries by category: 1: 6, other: 1",
        "entries without a field the app reads: none",
        "asked without dates: the same entries (the app always asks with dates)",
        "the list of nights, by when they changed: 0 of a mat, 0 of another device, 0 that can't be read, "
        "0 without sleep", "days with more than one: 0", "one question for all years: every night",
        'OK. Next: in the app, Settings, "Connect Withings".',
        "(To an AI, say only that it ended with OK. Withings doesn't allow the lines above to be given "
        "to one.)"]
    assert failed == ""
    dated = [form for form in world.server.lists() if "startdate" in form]
    assert (len(dated), len(world.server.lists())) == (3, 6)


def test_a_list_without_dates_that_goes_back_less_far_is_said(world: World, checked: Any) -> None:
    weigh(world)
    world.server.undated_from = START - timedelta(days=250)
    assert "asked without dates: 3 entries fewer, 0 more (the app always asks with dates)" in checked()[0]


@pytest.mark.parametrize(("planned", "wanted", "hint", "numbers", "lines"), [
    ({"nonce": Answer(number=503)}, "FAILED at the first signed call: key_rejected",
     "ops/set-secret.sh withings", (503, 200), 1),
    ({"token": Answer(number=293)}, "FAILED at the demo account's login: token_rejected", "You may paste",
     (293, 200), 1),
    ({"list": Answer(number=2554)}, "FAILED at the list: http_error", "You may paste", (2554, 200), 3),
    ({"list": Answer()}, "FAILED at the list: bad_response", "You may paste", ("none", "none"), 3),
    ({"nonce": Answer(status=500)}, "FAILED at the first signed call: service_unavailable", "Try again later",
     ("none", 500), 1),
    ({"nonce": Answer(cut=True)}, "FAILED at the first signed call: network_error", "can't be reached",
     ("none", "none"), 1),
])
def test_a_failure_says_where_and_what_to_do(world: World, checked: Any, planned: dict[str, Answer],
                                             wanted: str, hint: str, numbers: tuple[object, object],
                                             lines: int) -> None:
    world.server.always = planned
    said, failed = checked()
    first, *hints, last = failed.splitlines()
    assert (first, hint in " ".join(hints), len(said)) == (wanted, True, lines)
    # Withings' own numbers: on a line of their own, which says that it is not for a chat.
    assert last == f"For you only: Withings' number {numbers[0]}, HTTP status {numbers[1]}."


@pytest.mark.parametrize(("rule", "said_of_it"), [
    (NO_LIMIT, "every night"), (REFUSES, "refused (the app asks week by week then)"),
    (FIRST_WEEK, "40 nights fewer (the app asks week by week then)"),
    (LAST_WEEK, "32 nights fewer (the app asks week by week then)")])
def test_the_nights_and_what_seven_days_means(world: World, checked: Any, rule: str, said_of_it: str) -> None:
    weigh(world)
    world.server.week_rule = rule
    for n in range(40):
        end = START - timedelta(days=n, hours=2)
        world.server.sleep(n + 1, end - timedelta(hours=8), end)
    noon = START - timedelta(days=3, hours=-5)
    world.server.sleep(90, noon, noon + timedelta(minutes=40))
    world.server.sleep(91, noon, noon + timedelta(hours=1), model=16)
    world.server.beds[40].data["total_sleep_time"] = 0
    said, failed = checked()
    assert failed == ""
    assert said[9:12] == [
        "the list of nights, by when they changed: 40 of a mat, 1 of another device, 0 that can't be read, "
        "1 without sleep", "days with more than one: 1", f"one question for all years: {said_of_it}"]


def test_nights_that_fail_are_one_line(world: World, checked: Any) -> None:
    weigh(world)
    world.server.always = {"nights": Answer(number=9999)}
    assert checked()[1].splitlines()[0] == "FAILED at the list of nights: http_error"


def test_a_list_of_nothing_proves_nothing(checked: Any) -> None:
    assert checked()[1].splitlines()[0] == "FAILED at the list: no weight could be read"


def test_the_one_line_to_paste_is_named_and_no_other(world: World, checked: Any) -> None:
    world.server.always = {"list": Answer(number=2554)}
    said, failed = checked()
    assert "Paste these" not in failed + "".join(said)
    assert "the line with FAILED in it to Claude, and no other line" in failed


def test_without_the_secrets_nothing_is_asked(world: World, checked: Any,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(withings_state, "make_client", lambda _: WithingsClient("", ""))
    assert "Put them in with: ops/set-secret.sh withings" in checked()[1]
    assert world.server.asked == []
