"""``ops/manage.sh withings_check``: Withings' demo account, asked before anything of his. What it prints is
pasted into a chat, so it is held to counts and fixed words. No test here may touch a database."""

from __future__ import annotations

import logging
from datetime import timedelta
from io import StringIO
from typing import Any

import pytest
from django.core.management import CommandError, call_command
from fake_withings import MARKERS, Answer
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
        'OK. Next: in the app, Settings, "Connect Withings".']
    assert failed == ""
    dated = [form for form in world.server.lists() if "startdate" in form]
    assert (len(dated), len(world.server.lists())) == (3, 6)


def test_a_list_without_dates_that_goes_back_less_far_is_said(world: World, checked: Any) -> None:
    weigh(world)
    world.server.undated_from = START - timedelta(days=250)
    assert "asked without dates: 3 entries fewer, 0 more (the app always asks with dates)" in checked()[0]


@pytest.mark.parametrize(("planned", "wanted", "hint", "lines"), [
    ({"nonce": Answer(number=503)}, "FAILED at the first signed call: key_rejected (Withings' number: 503, "
     "HTTP status: 200)", "ops/set-secret.sh withings", 1),
    ({"token": Answer(number=293)}, "FAILED at the demo account's login: token_rejected (Withings' number: "
     "293, HTTP status: 200)", "Paste these lines", 1),
    ({"list": Answer(number=2554)}, "FAILED at the list: http_error (Withings' number: 2554, HTTP status: "
     "200)", "Paste these lines", 3),
    ({"list": Answer()}, "FAILED at the list: bad_response (Withings' number: none, HTTP status: none)",
     "Paste these lines", 3),
    ({"nonce": Answer(status=500)}, "FAILED at the first signed call: service_unavailable (Withings' number: "
     "none, HTTP status: 500)", "Try again later", 1),
    ({"nonce": Answer(cut=True)}, "FAILED at the first signed call: network_error (Withings' number: none, "
     "HTTP status: none)", "can't be reached", 1),
])
def test_a_failure_says_where_and_what_to_do(world: World, checked: Any, planned: dict[str, Answer],
                                             wanted: str, hint: str, lines: int) -> None:
    world.server.always = planned
    said, failed = checked()
    assert (failed.splitlines()[0], hint in failed, len(said)) == (wanted, True, lines)


def test_a_list_of_nothing_proves_nothing(checked: Any) -> None:
    assert checked()[1].startswith("NOT PROVEN: the login works")


def test_without_the_secrets_nothing_is_asked(world: World, checked: Any,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(withings_state, "make_client", lambda _: WithingsClient("", ""))
    assert "Put them in with: ops/set-secret.sh withings" in checked()[1]
    assert world.server.asked == []
