"""The Withings part of the Settings page, the address he comes back to, the worker's jobs, and that nothing
private is said anywhere on the way. Over a real connection to a made-up server."""

from __future__ import annotations

import json
import logging
import re
from datetime import timedelta
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from api_helpers import ApiClient
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from fake_withings import MARKERS, Answer
from pytest_django.fixtures import Settings
from status_helpers import assert_shapes, parse_report
from withings_world import START, World

from trailden_connectors.errors import ErrorCode
from trailden_connectors.withings import WithingsClient, WithingsError
from trailden_web.core.models import Athlete
from trailden_web.training import jobs, withings_state, withings_sync
from trailden_web.training.models import ScaleWeight, WithingsLink

PRIVATE = (*MARKERS, "71.4", "71400", "71,4")
CONTEXT = SimpleNamespace(should_abort=lambda: False)


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, answer.content
    return json.loads(answer.content)


def post(api: ApiClient, path: str, sent: Any = None, status: int = 200) -> Any:
    return body(api.call("post", f"withings/{path}", {} if sent is None else sent), status)


def come_back(client: Client, signed_in: dict[str, str], **query: str) -> str:
    answer = client.get("/withings/return", query, headers=signed_in)
    assert (answer.status_code, answer.content) == (303, b"")
    assert "no-store" in answer["Cache-Control"]
    return str(answer["Location"])


def connect(api: ApiClient, world: World, client: Client, signed_in: dict[str, str]) -> str:
    state = parse_qs(urlsplit(post(api, "connect")["url"]).query)["state"][0]
    return come_back(client, signed_in, state=state, code=world.server.new_code())


def look() -> None:
    jobs.withings_look(CONTEXT, 0)  # type: ignore[arg-type]


def test_the_whole_way(api: ApiClient, world: World, client: Client, signed_in: dict[str, str]) -> None:
    before = body(api.get("withings"))
    assert (before["has_key"], before["connected"], before["result"]) == (True, False, "")
    world.server.weigh(1, START - timedelta(hours=1), 71.4)
    assert connect(api, world, client, signed_in) == "/settings?withings=connected"
    assert body(api.get("withings"))["running"] is True
    look()
    found = body(api.get("withings"))
    assert (found["connected"], found["running"], found["result"], found["scale_weights"]) == (
        True, False, "ok", 1)
    assert found["last_run_at"] == "2026-12-20T09:00:00+01:00"  # on the clock of his home zone
    assert found["counts"]["new"] == 1
    assert body(api.get("weight"))["kilograms"] == [71.4]
    world.pass_time(minutes=5)
    assert post(api, "run")["running"] is True
    assert post(api, "run", status=409) == {"code": "too_soon"}
    after = post(api, "disconnect", {"keep_weights": False})
    assert (after["connected"], after["scale_weights"], after["at_withings"]) == (False, 0, "told")
    assert post(api, "disconnect", {"keep_weights": True})["at_withings"] == "nothing"
    assert post(api, "run", status=409) == {"code": "not_connected"}


def test_the_return_address_answers_with_a_fixed_word_only(
        api: ApiClient, world: World, client: Client, signed_in: dict[str, str]) -> None:
    for query in ({}, {"state": "x", "code": "CODEMARKER"}, {"error": "access_denied"},
                  {"state": "<script>", "code": "//evil.invalid"}):
        assert come_back(client, signed_in, **query) == "/settings?withings=late"
    assert client.post("/withings/return", headers=signed_in).status_code in (403, 405)
    assert client.get("/withings/other", headers=signed_in).status_code == 404
    assert client.get("/withings/return", {"state": "x"}).status_code == 403  # not signed in
    assert world.server.asked == []


def test_a_failure_of_ours_leaves_no_error_page_with_the_code_in_its_address(
        api: ApiClient, world: World, client: Client, signed_in: dict[str, str], owner: Athlete,
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    def gone(_: int) -> None:
        raise OperationalError("CODEMARKER is in the statement")

    monkeypatch.setattr(withings_state, "_queue", gone)
    with caplog.at_level(logging.DEBUG):
        assert connect(api, world, client, signed_in) == "/settings?withings=failed"
    assert "withings sign-in failed: OperationalError" in caplog.text
    assert not [private for private in PRIVATE if private in caplog.text]
    assert (WithingsLink.objects.of(owner).get().mark, world.login_files()) == ("", [])


def test_withings_is_told_of_a_disconnect_after_everything_is_done_here(
        api: ApiClient, world: World, client: Client, signed_in: dict[str, str],
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    connect(api, world, client, signed_in)
    depth = len(connection.savepoint_ids)  # the test's own transaction
    seen: list[int] = []

    def refused(self: WithingsClient, user_id: str) -> None:
        seen.append(len(connection.savepoint_ids))
        raise WithingsError(ErrorCode.NETWORK, stage="revoke")

    monkeypatch.setattr(WithingsClient, "revoke", refused)
    with caplog.at_level(logging.DEBUG):
        after = post(api, "disconnect", {"keep_weights": True})
    assert (after["connected"], after["at_withings"], seen) == (False, "not_told", [depth])
    assert "could not be told" in caplog.text


def test_the_look_deletes_a_login_without_a_connection(
        api: ApiClient, world: World, client: Client, signed_in: dict[str, str], owner: Athlete,
        monkeypatch: pytest.MonkeyPatch) -> None:
    connect(api, world, client, signed_in)
    look()
    assert len(world.login_files()) == 1
    WithingsLink.objects.of(owner).delete()
    look()
    assert world.login_files() == []

    def broken() -> None:
        raise OSError("a disk")

    connect(api, world, client, signed_in)
    monkeypatch.setattr(withings_state, "forget_strays", broken)
    with pytest.raises(jobs.JobFailed):
        look()
    assert body(api.get("withings"))["result"] == "ok"  # it doesn't hold up the fetches


@pytest.mark.parametrize("sent", [{}, {"keep_weights": "no"}, {"keep_weights": 0}, {"keep_weights": None},
                                  {"keep_weights": False, "more": 1}])
def test_a_disconnect_that_does_not_say_what_happens_to_the_weights_is_refused(
        api: ApiClient, world: World, sent: Any) -> None:
    assert post(api, "disconnect", sent, 422)["code"] == "invalid_request"


def test_without_the_secrets_the_page_says_so(api: ApiClient, world: World,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(withings_state.CLIENT_SECRET)
    assert body(api.get("withings"))["has_key"] is False
    assert post(api, "connect", status=409) == {"code": "no_key"}


def test_the_worker_fetches_who_is_due_and_a_failure_of_ours_is_a_failed_job(
        api: ApiClient, world: World, client: Client, signed_in: dict[str, str], owner: Athlete,
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    look()
    assert world.server.asked == []  # not connected: nothing at all is asked
    connect(api, world, client, signed_in)
    world.server.always["list"] = Answer(number=601)
    look()  # Withings' refusal is a result, not a failed job
    assert body(api.get("withings"))["result"] == "rate_limited"
    WithingsLink.objects.of(owner).update(hold_until=None, next_at=world.now)

    def broken(*_: object) -> None:
        raise RuntimeError("71.4 kg")

    monkeypatch.setattr(withings_sync, "_fetch", broken)
    with caplog.at_level(logging.DEBUG), pytest.raises(jobs.JobFailed) as failed:
        look()
    assert (str(failed.value), failed.value.__context__) == ("internal_error", None)
    assert "71.4" not in caplog.text
    assert body(api.get("withings"))["result"] == "internal_error"


def test_nothing_private_is_said_anywhere(api: ApiClient, world: World, client: Client,
                                          signed_in: dict[str, str], owner: Athlete, settings: Settings,
                                          tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    said: list[str] = []

    def everything() -> None:
        out = StringIO()
        call_command("status_report", stdout=out)
        assert_shapes(parse_report(out.getvalue()))
        said.extend([out.getvalue(), client.get("/status", headers=signed_in).content.decode(),
                     json.dumps(body(api.get("withings")))])

    world.server.weigh(1, START - timedelta(hours=1), 71.4)
    world.server.weigh(2, START - timedelta(hours=2), 71.4, origin=1)
    with caplog.at_level(logging.DEBUG):
        for answer in (Answer(), Answer(status=500), Answer(cut=True), Answer(number=503)):
            world.server.always = {"token": answer}
            said.append(connect(api, world, client, signed_in))
        world.server.always = {}
        connect(api, world, client, signed_in)
        look()
        everything()
        for answer in (Answer(), Answer(number=401), Answer(number=601), Answer(cut=True)):
            world.server.always = {"list": answer}
            world.pass_time(hours=25)
            look()
            everything()
        world.server.always = {"token": Answer(number=503)}
        world.pass_time(hours=25)
        look()
        everything()
        for answer in (Answer(), Answer(status=500), None):
            world.server.always = {} if answer is None else {"nonce": answer}
            said.append(json.dumps(post(api, "disconnect", {"keep_weights": True})))
            connect(api, world, client, signed_in)
        world.server.always = {"token": Answer(number=503)}
        world.pass_time(hours=25)
        WithingsLink.objects.of(owner).update(failing_since=world.now - timedelta(days=2))
        look()
        everything()
    said.append("\n".join(f"{r.getMessage()} {r.exc_text} {r.args}" for r in caplog.records))
    for text in said:
        assert not [private for private in PRIVATE if private in text]
    # What he may paste holds no number of Withings' either: neither its status numbers nor a count.
    pasted = [one for one in said if one.startswith("Trailden")]
    pasted += [r.getMessage() for r in caplog.records if r.name.startswith("trailden") and "withings" in
               r.getMessage()]
    assert not [text for text in pasted if re.search(r"\b(503|601|401|500)\b|new|status_", text)]
    report = parse_report(next(text for text in reversed(said) if text.startswith("Trailden")))
    assert report["withings"].endswith(" min ago (token_rejected)")
    assert "withings_last_fetch" not in report
    assert "withings_failing" in report["problems"]
    assert ScaleWeight.objects.of(owner).count() == 1
    assert "withings sign-in FAILED: " in caplog.text


def test_the_settings_part_asks_the_database_a_fixed_number_of_times(
        api: ApiClient, world: World, client: Client, signed_in: dict[str, str]) -> None:
    connect(api, world, client, signed_in)
    with CaptureQueriesContext(connection) as queries:
        body(api.get("withings"))
    assert sum("training_" in one["sql"] for one in queries.captured_queries) == 5
