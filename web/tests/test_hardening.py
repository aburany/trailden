"""The web side of the hardening: a key download that fails any way at all, tags of any length, the buttons
while something is running, the origin check and the cookie name, and the one-line release file."""

from __future__ import annotations

import http.client
import logging
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from access_helpers import AUD, OWNER, TEAM, FakeCloudflare, KeyPair, keys_reply, token_for
from django.test import Client
from pytest_django.fixtures import Settings
from status_helpers import plant_state, stamp

from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_web import access, statefiles
from trailden_web.access import (
    AccessConfig,
    AccessVerifier,
    KeyStore,
    LoginUnavailable,
)
from trailden_web.report import (
    Stamped,
    Status,
    UpdateResult,
    is_newer,
    release_key,
    safe_release,
    update_card,
)
from trailden_web.status import read_release

ORIGIN = "https://trailden.wolfsden.zone"


# --- (a) a key download that fails any way at all is a 503 ------------------------------------------------


class Strange(Exception):
    pass


FAILURES = [
    RuntimeError("MARKER-boom https://testteam.cloudflareaccess.com/cdn-cgi/access/certs"),
    http.client.IncompleteRead(b"half"),
    http.client.BadStatusLine("MARKER"),
    ValueError("MARKER"),
    KeyError("MARKER"),
    RecursionError("MARKER"),
    MemoryError(),
    TimeoutError("MARKER"),
    Strange("MARKER"),
    ConnectorError(ErrorCode.NETWORK, stage="access_keys"),
]


@pytest.mark.parametrize("failure", FAILURES, ids=lambda failure: type(failure).__name__)
def test_a_transport_that_fails_any_way_is_login_unavailable(failure: Exception, key_a: KeyPair) -> None:
    fake = FakeCloudflare(body=keys_reply(key_a), raises=failure)
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM, transport=fake))
    with pytest.raises(LoginUnavailable) as caught:
        verifier.verify(token_for(key_a))
    assert "MARKER" not in str(caught.value)  # the error's own words are not kept
    assert caught.value.__cause__ is None  # and are not chained either


@pytest.mark.django_db
@pytest.mark.parametrize("failure", FAILURES, ids=lambda failure: type(failure).__name__)
def test_the_page_answers_503_not_an_error_page_when_the_download_fails(
    client: Client, monkeypatch: pytest.MonkeyPatch, key_a: KeyPair, failure: Exception
) -> None:
    monkeypatch.setattr(access, "urllib_transport", FakeCloudflare(raises=failure))
    reply = client.get("/", headers={"Cf-Access-Jwt-Assertion": token_for(key_a)})
    assert (reply.status_code, reply.content) == (503, b"Login check unavailable\n")


@pytest.mark.parametrize("failure", FAILURES, ids=lambda failure: type(failure).__name__)
def test_a_failed_download_logs_what_kind_of_failure_it_was_and_never_its_words(
    failure: Exception, key_a: KeyPair, caplog: pytest.LogCaptureFixture
) -> None:
    """Review 3, B1: the log said only access_keys_unavailable, so a bug in reading the keys and a network
    failure looked the same for ever. One line per failed download now names the error's class (for the
    transport's own error: its code and its cause's class), as status.py does; never the error's text."""
    caplog.set_level(logging.DEBUG, logger="trailden_web.access")
    fake = FakeCloudflare(body=keys_reply(key_a), raises=failure)
    store = KeyStore(TEAM, transport=fake)
    with pytest.raises(LoginUnavailable):
        store.key_for(key_a.kid)
    lines = [record.getMessage() for record in caplog.records if record.name == "trailden_web.access"]
    if isinstance(failure, ConnectorError):
        expected = "access: the keys download failed (ConnectorError: network_error)"
    else:
        expected = f"access: the keys download failed ({type(failure).__name__})"
    assert lines == [expected]
    assert "MARKER" not in repr([vars(record) for record in caplog.records])


@pytest.mark.parametrize(
    ("fake", "words"),
    [
        (FakeCloudflare(status=404), "status 404"),
        (FakeCloudflare(body=b"not json"), "JSONDecodeError"),
        (FakeCloudflare(body=b'{"keys": []}'), "no usable key"),
        (FakeCloudflare(raises=ConnectorError(ErrorCode.NETWORK, stage="access_keys",
                                              cause=TimeoutError("MARKER"))),
         "ConnectorError: network_error, cause TimeoutError"),
    ],
)
def test_the_other_ways_a_download_fails_are_logged_by_kind(
    fake: FakeCloudflare, words: str, key_a: KeyPair, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="trailden_web.access")
    with pytest.raises(LoginUnavailable):
        KeyStore(TEAM, transport=fake).key_for(key_a.kid)
    lines = [record.getMessage() for record in caplog.records if record.name == "trailden_web.access"]
    assert lines == [f"access: the keys download failed ({words})"]
    assert "MARKER" not in repr([vars(record) for record in caplog.records])


def test_a_reply_that_breaks_the_reading_of_the_keys_is_login_unavailable(
    monkeypatch: pytest.MonkeyPatch, key_a: KeyPair
) -> None:
    def broken(document: object) -> None:
        raise OverflowError("MARKER")

    monkeypatch.setattr(access, "_public_keys", broken)
    fake = FakeCloudflare(body=keys_reply(key_a))
    store = KeyStore(TEAM, transport=fake)
    with pytest.raises(LoginUnavailable):
        store.key_for(key_a.kid)


def test_a_test_that_reaches_for_the_real_network_is_still_a_failure_not_a_503(
    key_a: KeyPair,
) -> None:
    # The suite's own guard raises something the broad catch does not swallow (a BaseException).
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM))  # the real transport, which conftest.py has replaced
    with pytest.raises(BaseException) as caught:  # noqa: PT011 (the point is its type)
        verifier.verify(token_for(key_a))
    assert not isinstance(caught.value, Exception)
    assert type(caught.value).__name__ == "RealNetworkAttempt"


def test_the_transport_turns_a_cut_short_reply_into_a_connector_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.request

    from trailden_connectors.http import urllib_transport

    class Cut:
        def __enter__(self) -> Cut:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read1(self, size: int) -> bytes:
            raise http.client.IncompleteRead(b"x")

    class Opener:
        def open(self, request: object, timeout: float) -> Cut:
            return Cut()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *args, **kwargs: Opener())
    with pytest.raises(ConnectorError):
        urllib_transport("GET", "https://example.invalid/x", {}, stage="s", max_bytes=10)


# --- (b) a tag is at most nine digits a number ------------------------------------------------------------

HUGE = "v" + "9" * 5000 + ".0.0"
LONG_ENOUGH_TO_BREAK_INT = "v" + "9" * 4400 + ".1.1"


@pytest.mark.parametrize("tag", [HUGE, LONG_ENOUGH_TO_BREAK_INT, "v1." + "0" * 10 + ".1", "v1234567890.0.0"])
def test_a_tag_with_a_number_of_more_than_nine_digits_is_no_release(tag: str) -> None:
    assert release_key(tag) is None
    assert safe_release(tag) == "unknown"
    assert not is_newer(tag, "v0.1.0")
    assert not statefiles.valid_request(f"update {tag}")


def test_nine_digits_are_still_a_release() -> None:
    assert release_key("v999999999.999999999.999999999") == (999999999, 999999999, 999999999)
    assert statefiles.valid_request("update v999999999.0.1")


@pytest.mark.parametrize("tag", [HUGE, LONG_ENOUGH_TO_BREAK_INT])
def test_state_files_with_an_endless_tag_are_unknown_not_an_error(tmp_path: Path, tag: str) -> None:
    result = tmp_path / "update-result"
    result.write_text(f"time={stamp()}\nfrom={tag}\nto=none\noutcome=updated\nstep=none\nrestored=no\n")
    assert statefiles.read_update_result(result, now=datetime.now(UTC)) == "unknown"
    available = tmp_path / "update-available"
    available.write_text(tag + "\n")
    assert statefiles.read_update_available(available) == "unknown"
    release = tmp_path / "release"
    release.write_text(tag + "\n")
    assert read_release(release) == "unknown"


@pytest.fixture
def state(tmp_path: Path, settings: Settings) -> Path:
    settings.TRAILDEN_DATA_DIR = tmp_path
    settings.TRAILDEN_RELEASE_FILE = tmp_path / "release"
    (tmp_path / "release").write_text("v0.1.0\n")
    return plant_state(tmp_path, settings)


def announce(state: Path, tag: str = "v0.2.0") -> None:
    (state / "update-available").write_text(tag + "\n")
    (state / "update-check").write_text(f"time={stamp()}\noutcome=ok\nstep=none\n")


@pytest.mark.django_db
@pytest.mark.parametrize("tag", [HUGE, LONG_ENOUGH_TO_BREAK_INT, "v1." + "0" * 10 + ".1"])
def test_posting_an_endless_tag_gets_409_not_500(signed_in: dict[str, str], state: Path, tag: str) -> None:
    announce(state)
    client = Client(raise_request_exception=True)
    reply = client.post("/status/update", {"tag": tag}, headers=signed_in)
    assert reply.status_code == 409
    assert not (state / "update-request").exists()


@pytest.mark.django_db
def test_an_endless_tag_in_the_found_file_does_not_break_the_page(
    signed_in: dict[str, str], state: Path
) -> None:
    announce(state, HUGE)
    page = Client().get("/status", headers=signed_in)
    assert page.status_code == 200
    assert "Update to" not in page.content.decode()


# --- (c) the buttons while something is going on ----------------------------------------------------------


def result_file(state: Path, outcome: str, minutes_ago: int) -> None:
    then = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (state / "update-result").write_text(
        f"time={then}\nfrom=v0.1.0\nto=v0.2.0\noutcome={outcome}\nstep=none\nrestored=no\n"
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "data"), [("/status/check-update", {}), ("/status/update", {"tag": "v0.2.0"})]
)
def test_the_buttons_refuse_while_a_request_is_waiting(
    signed_in: dict[str, str], state: Path, path: str, data: dict[str, str]
) -> None:
    announce(state)
    (state / "update-request").write_text("check\n")
    reply = Client().post(path, data, headers=signed_in)
    assert reply.status_code == 409
    assert (state / "update-request").read_text() == "check\n"  # the waiting request is not replaced


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "data"), [("/status/check-update", {}), ("/status/update", {"tag": "v0.2.0"})]
)
def test_the_buttons_refuse_while_the_last_result_says_running(
    signed_in: dict[str, str], state: Path, path: str, data: dict[str, str]
) -> None:
    announce(state)
    result_file(state, "running", 5)
    assert Client().post(path, data, headers=signed_in).status_code == 409
    assert not (state / "update-request").exists()
    # A "running" that is older than the card's two hours is a crashed update: the buttons come back.
    result_file(state, "running", 121)
    assert Client().post(path, data, headers=signed_in).status_code == 303
    assert (state / "update-request").exists()


@pytest.mark.django_db
def test_a_finished_result_does_not_block_the_buttons(signed_in: dict[str, str], state: Path) -> None:
    announce(state)
    for outcome in ("updated", "updated_with_warning", "rolled_back", "refused", "busy"):
        result_file(state, outcome, 1)
        reply = Client().post("/status/check-update", headers=signed_in)
        assert reply.status_code == 303, outcome
        (state / "update-request").unlink()


# --- (d) the origin check ---------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "origin",
    [
        None,
        "null",
        "http://trailden.wolfsden.zone",
        "https://trailden.wolfsden.zone/",
        "https://trailden.wolfsden.zone:8443",
        "https://TRAILDEN.wolfsden.zone",
        "https://evil.example",
        "https://trailden.wolfsden.zone.evil.example",
        "",
        " https://trailden.wolfsden.zone",
    ],
)
def test_a_post_without_exactly_a_trusted_origin_is_refused_before_anything_else(
    signed_in: dict[str, str], state: Path, origin: str | None
) -> None:
    announce(state)
    headers = {key: value for key, value in signed_in.items() if key != "Origin"}
    if origin is not None:
        headers["Origin"] = origin
    reply = Client().post(
        "/status/check-update", headers=headers
    )  # (Django's CSRF check is off in this client)
    assert (reply.status_code, reply.content) == (403, b"Forbidden\n")
    assert not (state / "update-request").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_every_unsafe_method_needs_the_origin(signed_in: dict[str, str], state: Path, method: str) -> None:
    headers = {key: value for key, value in signed_in.items() if key != "Origin"}
    assert getattr(Client(), method)("/status/check-update", headers=headers).status_code == 403
    # with it, the view itself answers (405: only POST is allowed there)
    assert getattr(Client(), method)("/status/check-update", headers=signed_in).status_code == 405


@pytest.mark.django_db
def test_a_post_that_is_not_logged_in_is_still_refused_by_the_login_check_first(state: Path) -> None:
    assert Client().post("/status/check-update", headers={"Origin": ORIGIN}).status_code == 403
    assert Client().post("/status/check-update").status_code == 403  # (the login check answers: same words)


@pytest.mark.django_db
def test_reading_needs_no_origin(signed_in: dict[str, str], state: Path) -> None:
    headers = {key: value for key, value in signed_in.items() if key != "Origin"}
    assert Client().get("/status", headers=headers).status_code == 200
    assert Client().head("/status", headers=headers).status_code != 403  # (the view only answers GET: 405)
    assert Client().options("/status", headers=headers).status_code != 403


@pytest.mark.django_db
def test_nothing_is_trusted_when_no_origin_is_set(
    signed_in: dict[str, str], state: Path, settings: Settings
) -> None:
    settings.CSRF_TRUSTED_ORIGINS = []
    assert Client().post("/status/check-update", headers=signed_in).status_code == 403


@pytest.mark.django_db
def test_the_real_browser_case_still_passes_both_checks(signed_in: dict[str, str], state: Path) -> None:
    """The app sees plain http (Cloudflare ends TLS) while the browser's Origin says https and the real host:
    the origin check and Django's own CSRF check (with its token) both let it through."""
    strict = Client(enforce_csrf_checks=True)
    page = strict.get("/status", headers=signed_in).content.decode()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
    assert token is not None
    headers = {**signed_in, "Host": "trailden.wolfsden.zone", "Origin": ORIGIN}
    reply = strict.post("/status/check-update", {"csrfmiddlewaretoken": token.group(1)}, headers=headers)
    assert reply.status_code == 303
    assert (state / "update-request").read_bytes() == b"check\n"
    # Right origin, no token: Django's check still says no.
    (state / "update-request").unlink()
    assert strict.post("/status/check-update", headers=headers).status_code == 403


def test_the_middleware_sits_right_after_the_login_check() -> None:
    from django.conf import settings

    assert settings.MIDDLEWARE[:2] == [
        "trailden_web.access.AccessMiddleware",
        "trailden_web.origin.TrustedOriginMiddleware",
    ]


@pytest.mark.django_db
def test_the_origin_is_never_logged(
    signed_in: dict[str, str], state: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    Client().post("/status/check-update", headers={**signed_in, "Origin": "https://MARKER-origin.example"})
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "origin_not_trusted" in logged
    assert "MARKER-origin" not in logged


def test_the_csrf_cookie_is_host_bound_in_production_and_plain_in_development() -> None:
    import json
    import subprocess
    import sys

    def cookie(module: str) -> dict[str, object]:
        program = (
            "import importlib, json, sys; m = importlib.import_module(sys.argv[1]); "
            "print(json.dumps({k: getattr(m, k, None) for k in ('CSRF_COOKIE_NAME', 'CSRF_COOKIE_SECURE')}))"
        )
        reply = subprocess.run(
            [sys.executable, "-I", "-c", program, module],
            env={"PATH": os.environ["PATH"], "TRAILDEN_SECRET_KEY": "k" * 40},
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(reply.stdout)  # type: ignore[no-any-return]

    assert cookie("trailden_web.settings") == {
        "CSRF_COOKIE_NAME": "__Host-csrftoken",
        "CSRF_COOKIE_SECURE": True,
    }
    # A "__Host-" cookie must be Secure, which the plain-http development server is not.
    assert cookie("trailden_web.settings_dev") == {"CSRF_COOKIE_NAME": None, "CSRF_COOKIE_SECURE": False}


# --- (e) the release file is read like every other state file ---------------------------------------------


def test_the_release_file_is_read_as_a_plain_small_ascii_file_and_nothing_else(tmp_path: Path) -> None:
    good = tmp_path / "release"
    good.write_text("v1.2.3\n")
    assert read_release(good) == "v1.2.3"
    assert read_release(tmp_path / "missing") == "unknown"
    assert read_release(tmp_path) == "unknown"  # a folder
    link = tmp_path / "link"
    link.symlink_to(good)
    assert read_release(link) == "unknown"  # a link is not followed
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    assert read_release(pipe) == "unknown"  # and nobody waits for a writer
    big = tmp_path / "big"
    big.write_text("v1.2.3\n" + "x" * 100)
    assert read_release(big) == "unknown"
    other = tmp_path / "other"
    other.write_bytes("v1.2.3é\n".encode())
    assert read_release(other) == "unknown"


# --- the words the new outcomes are told in ---------------------------------------------------------------


def test_the_card_tells_an_update_that_only_lost_an_optional_step() -> None:
    now = datetime.now(UTC)
    result = UpdateResult(3, "updated_with_warning", "v0.1.0", "v0.2.0", "tunnel", False)
    card = update_card(
        Status(
            version="0.1.2",
            release="v0.2.0",
            now=now,
            database_ok=True,
            login_configured=True,
            update_result=result,
        )
    )
    assert card.last_update == (
        "Updated from v0.1.0 to v0.2.0 (3 minutes ago), but an optional step did not work: "
        "starting the tunnel. "
        "The app and the worker run."
    )
    assert card.good  # not a failure: nothing to be alarmed by on the page


@pytest.mark.parametrize(
    ("step", "words"),
    [("tunnel_package", "installing the tunnel program"), ("tunnel", "starting the tunnel"),
     ("recompute", "queuing the recompute of stored workouts")],
)
def test_the_optional_steps_have_words(step: str, words: str) -> None:
    result = UpdateResult(1, "updated_with_warning", "v0.1.0", "v0.2.0", step, False)
    card = update_card(
        Status(
            version="0.1.2",
            release="v0.2.0",
            now=datetime.now(UTC),
            database_ok=True,
            login_configured=True,
            update_result=result,
        )
    )
    assert words in card.last_update


def test_a_moved_tag_is_told_in_words_for_the_check_and_for_the_update() -> None:
    now = datetime.now(UTC)
    check = Stamped(7, "fetch_failed", "tag_moved")
    refused = UpdateResult(3, "refused", "v0.1.0", "v0.2.0", "tag_moved", False)
    card = update_card(
        Status(
            version="0.1.2",
            release="v0.1.0",
            now=now,
            database_ok=True,
            login_configured=True,
            update_check=check,
            update_result=refused,
        )
    )
    assert "a release tag was moved on GitHub" in card.last_check
    assert "a release tag was moved on GitHub" in card.last_update
    plain = update_card(
        Status(
            version="0.1.2",
            release="v0.1.0",
            now=now,
            database_ok=True,
            login_configured=True,
            update_check=Stamped(7, "fetch_failed", "fetch"),
        )
    )
    assert "could not be reached" in plain.last_check


def test_the_new_files_have_exactly_these_shapes(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    when = stamp()
    check = tmp_path / "check"
    check.write_text(f"time={when}\noutcome=fetch_failed\nstep=tag_moved\n")
    assert statefiles.read_update_check(check, now=now) == Stamped(0, "fetch_failed", "tag_moved")
    check.write_text(f"time={when}\noutcome=fetch_failed\nstep=format-the-disk\n")
    assert statefiles.read_update_check(check, now=now) == "unknown"
    check.write_text(f"time={when}\noutcome=ok\n")  # the old shape (no step) is not read any more
    assert statefiles.read_update_check(check, now=now) == "unknown"
    backup = tmp_path / "backup"
    backup.write_text(f"time={when}\noutcome=ok\nkind=nightly\nsize_mb=1\nkept=2\nunlisted_files=3\n")
    assert statefiles.read_backup_result(backup, now=now) == Stamped(0, "ok", "none", 3)
    backup.write_text(f"time={when}\noutcome=ok\nkind=nightly\nsize_mb=1\nkept=2\nunlisted_files=x\n")
    assert statefiles.read_backup_result(backup, now=now) == "unknown"
    test = tmp_path / "test"
    test.write_text(
        f"time={when}\noutcome=no_space\ntables=0\nmismatched=0\nmismatched_tables=none\nmigrations=unknown\n"
        "unlisted_files=0\n"
    )
    assert statefiles.read_restore_test_result(test, now=now) == Stamped(0, "no_space")
    result = tmp_path / "result"
    for outcome, step in (("updated_with_warning", "tunnel_package"), ("refused", "tag_moved")):
        result.write_text(
            f"time={when}\nfrom=v0.1.0\nto=v0.2.0\noutcome={outcome}\nstep={step}\nrestored=no\n"
        )
        got = statefiles.read_update_result(result, now=now)
        assert isinstance(got, UpdateResult)
        assert (got.outcome, got.step) == (outcome, step)


def test_a_failed_restore_test_for_lack_of_space_is_a_problem_on_the_report() -> None:
    from trailden_web.report import Problem, problems

    status = Status(
        version="0.1.2",
        release="v0.1.0",
        now=datetime.now(UTC),
        database_ok=True,
        login_configured=True,
        last_restore_test=Stamped(5, "no_space"),
    )
    assert Problem.RESTORE_TEST_FAILED in problems(status)


def test_every_word_the_scripts_write_has_words_on_the_page() -> None:
    """A word that ops/ can write and the page has no sentence for would be an error page: try them all."""
    from trailden_web.report import (
        CHECK_OUTCOMES,
        CHECK_STEPS,
        RESTORE_TEST_OUTCOMES,
        UPDATE_OUTCOMES,
        UPDATE_STEPS,
        build_report,
    )

    now = datetime.now(UTC)
    base = {"version": "0.1.2", "release": "v0.1.0", "now": now, "database_ok": True,
            "login_configured": True}
    for outcome in UPDATE_OUTCOMES:
        for step in UPDATE_STEPS:
            result = UpdateResult(5, outcome, "v0.1.0", "v0.2.0", step, False)
            card = update_card(Status(**base, update_result=result))  # type: ignore[arg-type]
            assert card.last_update
            build_report(Status(**base, update_result=result))  # type: ignore[arg-type]
    for outcome in CHECK_OUTCOMES:
        for step in CHECK_STEPS:
            check = Stamped(5, outcome, step)
            assert update_card(Status(**base, update_check=check)).last_check  # type: ignore[arg-type]
    for outcome in RESTORE_TEST_OUTCOMES:
        report = build_report(Status(**base, last_restore_test=Stamped(60, outcome)))  # type: ignore[arg-type]
        assert f"({outcome})" in report
