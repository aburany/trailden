"""The two buttons of the "Updates" box: behind the login, POST only, with Django's CSRF check, and nothing
but one exact line is ever written. Also what the box says."""

from __future__ import annotations

import logging
import os
import re
import stat
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.test import Client
from pytest_django.fixtures import Settings
from status_helpers import plant_state, stamp

CSRF_FIELD = re.compile(r'name="csrfmiddlewaretoken" value="([^"]+)"')


@pytest.fixture
def state(tmp_path: Path, settings: Settings) -> Path:
    """A healthy status page: running v0.1.0, with the state files in a folder of the test's own."""
    settings.TRAILDEN_DATA_DIR = tmp_path
    settings.TRAILDEN_RELEASE_FILE = tmp_path / "release"
    (tmp_path / "release").write_text("v0.1.0\n")
    return plant_state(tmp_path, settings)


def announce(state: Path, tag: str = "v0.2.0") -> None:
    (state / "update-available").write_text(tag + "\n")
    (state / "update-check").write_text(f"time={stamp()}\noutcome=ok\nstep=none\n")


def write_result(
    state: Path, outcome: str, *, minutes_ago: int = 5, step: str = "none", restored: str = "no"
) -> None:
    then = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (state / "update-result").write_text(
        f"time={then}\nfrom=v0.1.0\nto=v0.2.0\noutcome={outcome}\nstep={step}\nrestored={restored}\n"
    )


def token_of(client: Client, headers: dict[str, str]) -> str:
    match = CSRF_FIELD.search(client.get("/status", headers=headers).content.decode())
    assert match is not None, "the page has no form with a CSRF token"
    return match.group(1)


def post(client: Client, path: str, headers: dict[str, str], **data: str) -> object:
    return client.post(path, {"csrfmiddlewaretoken": token_of(client, headers), **data}, headers=headers)


# --- the door -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/status/check-update", "/status/update"])
def test_the_buttons_need_the_login(client: Client, state: Path, path: str) -> None:
    for method in ("get", "post"):
        assert getattr(client, method)(path).status_code == 403
    assert not (state / "update-request").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/status/check-update", "/status/update"])
def test_only_post_is_allowed(client: Client, signed_in: dict[str, str], state: Path, path: str) -> None:
    for method in ("get", "put", "delete", "patch"):
        assert getattr(client, method)(path, headers=signed_in).status_code == 405
    assert not (state / "update-request").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "data"), [("/status/check-update", {}), ("/status/update", {"tag": "v0.2.0"})]
)
def test_the_csrf_check_is_on(
    signed_in: dict[str, str], state: Path, path: str, data: dict[str, str]
) -> None:
    announce(state)
    strict = Client(enforce_csrf_checks=True)  # Django's test client skips the check unless it is asked to
    assert strict.post(path, data, headers=signed_in).status_code == 403  # no token at all
    token_of(strict, signed_in)  # the page sets the cookie and shows the token
    assert strict.post(path, {**data, "csrfmiddlewaretoken": "x" * 64}, headers=signed_in).status_code == 403
    other = Client(enforce_csrf_checks=True)
    stolen = token_of(strict, signed_in)
    assert other.post(path, {**data, "csrfmiddlewaretoken": stolen}, headers=signed_in).status_code == 403
    assert not (state / "update-request").exists()


@pytest.mark.django_db
def test_a_browser_behind_cloudflare_sends_its_https_origin_and_only_that_one_passes(
    signed_in: dict[str, str], state: Path
) -> None:
    # The app sees plain http (Cloudflare ends TLS) while the browser's Origin header says https and the real
    # host: only CSRF_TRUSTED_ORIGINS lets that through. A request from another site is refused.
    strict = Client(enforce_csrf_checks=True)
    token = token_of(strict, signed_in)
    host = {"Host": "trailden.wolfsden.zone"}
    ours = {**signed_in, **host, "Origin": "https://trailden.wolfsden.zone"}
    foreign = {**signed_in, **host, "Origin": "https://evil.example"}
    assert (
        strict.post("/status/check-update", {"csrfmiddlewaretoken": token}, headers=foreign).status_code
        == 403
    )
    assert not (state / "update-request").exists()
    assert (
        strict.post("/status/check-update", {"csrfmiddlewaretoken": token}, headers=ours).status_code == 303
    )
    assert (state / "update-request").read_bytes() == b"check\n"


# --- the check button ---------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_check_button_leaves_exactly_one_line_and_goes_back(
    signed_in: dict[str, str], state: Path
) -> None:
    strict = Client(enforce_csrf_checks=True)
    reply = post(strict, "/status/check-update", signed_in)
    assert reply.status_code == 303  # type: ignore[attr-defined]
    assert reply["Location"] == "/status?requested=check"  # type: ignore[index]
    request = state / "update-request"
    assert request.read_bytes() == b"check\n"
    assert stat.S_IMODE(request.stat().st_mode) == 0o640
    assert not [p for p in state.iterdir() if p.name.startswith(".")]  # no temporary file left


# --- the update button --------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_update_button_asks_for_the_release_the_page_found(
    signed_in: dict[str, str], state: Path
) -> None:
    announce(state, "v0.2.0")
    strict = Client(enforce_csrf_checks=True)
    reply = post(strict, "/status/update", signed_in, tag="v0.2.0")
    assert reply.status_code == 303  # type: ignore[attr-defined]
    assert reply["Location"] == "/status?requested=update"  # type: ignore[index]
    assert (state / "update-request").read_bytes() == b"update v0.2.0\n"
    assert stat.S_IMODE((state / "update-request").stat().st_mode) == 0o640


@pytest.mark.django_db
@pytest.mark.parametrize(
    "tag",
    [
        "v0.3.0",  # not the one the check found
        "v0.1.0",  # the one running
        "v9.9.9",
        "",
        "v0.2",
        "V0.2.0",
        "v0.2.0 ",
        " v0.2.0",
        "v0.2.0\nupdate v9.9.9",
        "../v0.2.0",
        "check",
        "update v0.2.0",
        "v0.2.0-rc1",
        "v٢.0.0",
    ],
)
def test_a_version_the_page_did_not_find_itself_is_never_believed(
    signed_in: dict[str, str], state: Path, tag: str
) -> None:
    announce(state, "v0.2.0")
    reply = post(Client(enforce_csrf_checks=True), "/status/update", signed_in, tag=tag)
    assert reply.status_code == 409  # type: ignore[attr-defined]
    assert not (state / "update-request").exists()


@pytest.mark.django_db
def test_without_the_tag_field_nothing_is_written(signed_in: dict[str, str], state: Path) -> None:
    announce(state)
    assert post(Client(enforce_csrf_checks=True), "/status/update", signed_in).status_code == 409  # type: ignore[attr-defined]
    assert not (state / "update-request").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("found", [None, "garbage\n", "v0.2.0", "v0.2.0\nv0.3.0\n"])
def test_without_a_readable_find_there_is_nothing_to_update_to(
    signed_in: dict[str, str], state: Path, found: str | None
) -> None:
    if found is not None:
        (state / "update-available").write_text(found)
    reply = post(Client(enforce_csrf_checks=True), "/status/update", signed_in, tag="v0.2.0")
    assert reply.status_code == 409  # type: ignore[attr-defined]
    assert not (state / "update-request").exists()


@pytest.mark.django_db
def test_an_older_or_equal_release_is_never_offered_or_accepted(
    signed_in: dict[str, str], state: Path
) -> None:
    announce(state, "v0.1.0")  # the check found only the one that runs
    page = Client().get("/status", headers=signed_in).content.decode()
    assert "Update to" not in page
    assert (
        post(Client(enforce_csrf_checks=True), "/status/update", signed_in, tag="v0.1.0").status_code == 409
    )  # type: ignore[attr-defined]
    announce(state, "v0.0.9")
    assert (
        post(Client(enforce_csrf_checks=True), "/status/update", signed_in, tag="v0.0.9").status_code == 409
    )  # type: ignore[attr-defined]
    assert not (state / "update-request").exists()


@pytest.mark.django_db
def test_a_request_that_cannot_be_saved_says_so_without_a_path(
    signed_in: dict[str, str],
    state: Path,
    settings: Settings,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    strict = Client(enforce_csrf_checks=True)
    token = token_of(strict, signed_in)
    settings.TRAILDEN_UPDATE_REQUEST_FILE = (
        tmp_path / "MARKER-folder" / "update-request"
    )  # a folder that isn't there
    reply = strict.post("/status/check-update", {"csrfmiddlewaretoken": token}, headers=signed_in)
    assert reply.status_code == 503
    assert (
        reply.content == b"The request could not be saved.\n"
        or reply.content == b"The request could not be saved."
    )
    logged = "\n".join(f"{r.getMessage()} {r.exc_text} {r.args}" for r in caplog.records)
    assert "MARKER" not in reply.content.decode() + logged
    assert "FileNotFoundError" in logged  # the class of the error, never its text


# --- what the page says -----------------------------------------------------------------------------------


def page_of(client: Client, headers: dict[str, str]) -> str:
    return client.get("/status", headers=headers).content.decode()


@pytest.mark.django_db
def test_a_newer_release_shows_both_buttons_with_a_token_each(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    announce(state, "v0.2.0")
    page = page_of(client, signed_in)
    assert "<h2>Updates</h2>" in page
    assert re.search(r"<td>Running release</td><td>v0\.1\.0</td>", page)
    assert re.search(r"<td>Newest release found</td><td>v0\.2\.0 \(newer than the one running\)</td>", page)
    assert "Check for updates</button>" in page
    assert "Update to v0.2.0</button>" in page
    assert page.count('method="post"') == 2
    assert len(CSRF_FIELD.findall(page)) == 2
    assert '<input type="hidden" name="tag" value="v0.2.0">' in page
    assert "<script" not in page
    assert "update_available: v0.2.0" in page


@pytest.mark.django_db
def test_nothing_newer_shows_only_the_check_button(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    announce(state, "v0.1.0")
    page = page_of(client, signed_in)
    assert "Check for updates</button>" in page
    assert "Update to" not in page
    assert "v0.1.0 (nothing newer)" in page
    assert "update_available: none" in page


@pytest.mark.django_db
def test_before_any_check_the_page_says_it_does_not_know(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    page = page_of(client, signed_in)
    assert "not known yet: check for updates" in page
    assert re.search(r"<td>Last check</td><td>never</td>", page)
    assert re.search(r"<td>Last update</td><td class=\"\">none yet</td>", page)
    assert "update_available: unknown" in page
    assert "last_check_age: never" in page
    assert "last_update: never" in page


@pytest.mark.django_db
def test_a_waiting_request_hides_the_buttons_and_says_why(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    announce(state)
    (state / "update-request").write_text("check\n")
    page = page_of(client, signed_in)
    assert "A request is waiting for the NAS to pick it up" in page
    assert "<form" not in page


@pytest.mark.django_db
def test_a_running_update_hides_the_buttons_but_a_crashed_one_does_not(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    announce(state)
    write_result(state, "running", minutes_ago=5)
    page = page_of(client, signed_in)
    assert "An update is running" in page
    assert "<form" not in page
    assert "An update to v0.2.0 is running (started 5 minutes ago)." in page
    write_result(state, "running", minutes_ago=300)  # that was a crash: the buttons come back
    page = page_of(client, signed_in)
    assert "An update is running" not in page
    assert "<form" in page


@pytest.mark.django_db
def test_the_redirect_word_is_shown_only_when_it_is_one_of_the_two(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    for word in ("check", "update"):
        page = client.get("/status", {"requested": word}, headers=signed_in).content.decode()
        assert "Requested. The NAS picks it up within a minute" in page
    for word in ("<script>alert(1)</script>", "", "CHECK", "check%0a", "MARKER"):
        page = client.get("/status", {"requested": word}, headers=signed_in).content.decode()
        assert "Requested." not in page
        assert "MARKER" not in page
        assert "alert(1)" not in page


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("outcome", "step", "restored", "words"),
    [
        ("updated", "none", "no", "Updated from v0.1.0 to v0.2.0 (5 minutes ago)."),
        ("current", "none", "no", "v0.2.0 was already running"),
        ("refused", "backup", "no", "refused while taking the backup. Nothing was changed"),
        (
            "rolled_back",
            "bootstrap",
            "yes",
            "failed while setting the new release up. Rolled back to v0.1.0; "
            "the database was restored from the backup",
        ),
        ("rolled_back", "bootstrap", "no", "the database was left as it was"),
        ("bad_request", "request", "no", "A request was not understood and was ignored"),
        ("busy", "lock", "no", "found another update or check running"),
    ],
)
def test_the_last_update_is_told_in_plain_words(
    client: Client, signed_in: dict[str, str], state: Path, outcome: str, step: str, restored: str, words: str
) -> None:
    announce(state)
    write_result(state, outcome, step=step, restored=restored)
    page = page_of(client, signed_in)
    assert words in page
    assert f"last_update: {outcome}\n" in page
    assert "update_rollback_failed" not in page  # none of these is a fault of the app
    assert re.search(r'<td>Last update</td><td class="">', page)


@pytest.mark.django_db
def test_a_failed_rollback_is_marked_and_is_a_problem(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    announce(state)
    write_result(state, "rollback_failed", step="restore")
    page = page_of(client, signed_in)
    assert "putting v0.1.0 back failed too, while restoring the database" in page
    assert re.search(r'<td>Last update</td><td class="check">', page)
    assert "update_rollback_failed" in page
    assert "Something needs a look" in page


# --- the gap between two presses (review 3, A1 / B2) -------------------------------------------------------
#
# ops/update.sh deletes the request first thing, so "a request is waiting" was over a moment after each press,
# and nothing spaced the presses: 12 in 0.1 s (a6_button_pacing.py). The path unit stops watching when it is
# started too often (systemd.path(5)). web_test_settings.py switches the gap off for every other test; these
# use the real one (test_web_settings.py pins it in the production and development settings).

GAP = 15


@pytest.fixture
def paced(settings: Settings) -> int:
    settings.TRAILDEN_UPDATE_PRESS_GAP_SECONDS = GAP
    return GAP


def sent_ago(state: Path, seconds: float) -> None:
    """Make the page's record of its last request ``seconds`` old (the time of ``update-request-sent``)."""
    then = time.time() - seconds
    os.utime(state / "update-request-sent", (then, then))


@pytest.mark.django_db
def test_twelve_quick_presses_make_one_request_although_root_takes_each_at_once(
    signed_in: dict[str, str], state: Path, paced: int
) -> None:
    strict = Client(enforce_csrf_checks=True)
    token = token_of(strict, signed_in)
    accepted = 0
    for _ in range(12):
        reply = strict.post("/status/check-update", {"csrfmiddlewaretoken": token}, headers=signed_in)
        if reply.status_code == 303:
            accepted += 1
        else:
            assert reply.status_code == 409
        (state / "update-request").unlink(missing_ok=True)  # root takes the request first thing
    assert accepted == 1


def press(client: Client, path: str, token: str, headers: dict[str, str], **data: str) -> int:
    """A press with a token the page gave earlier (during the gap the page shows no form to take one from)."""
    return int(client.post(path, {"csrfmiddlewaretoken": token, **data}, headers=headers).status_code)


@pytest.mark.django_db
def test_the_gap_counts_for_both_buttons_and_ends_after_the_gap(
    signed_in: dict[str, str], state: Path, paced: int
) -> None:
    announce(state)
    strict = Client(enforce_csrf_checks=True)
    token = token_of(strict, signed_in)
    assert press(strict, "/status/check-update", token, signed_in) == 303
    (state / "update-request").unlink()  # root took it
    sent_ago(state, GAP - 2)
    assert press(strict, "/status/update", token, signed_in, tag="v0.2.0") == 409
    assert press(strict, "/status/check-update", token, signed_in) == 409
    assert not (state / "update-request").exists()
    sent_ago(state, GAP + 1)
    assert press(strict, "/status/update", token, signed_in, tag="v0.2.0") == 303
    assert (state / "update-request").read_bytes() == b"update v0.2.0\n"


@pytest.mark.django_db
def test_a_refused_press_does_not_start_the_gap_again(
    signed_in: dict[str, str], state: Path, paced: int
) -> None:
    strict = Client(enforce_csrf_checks=True)
    token = token_of(strict, signed_in)
    assert press(strict, "/status/check-update", token, signed_in) == 303
    (state / "update-request").unlink()
    sent_ago(state, GAP - 1)
    before = (state / "update-request-sent").stat().st_mtime_ns
    assert press(strict, "/status/check-update", token, signed_in) == 409
    assert (state / "update-request-sent").stat().st_mtime_ns == before  # counted from the press taken


@pytest.mark.django_db
def test_during_the_gap_the_page_shows_no_button_and_says_why(
    client: Client, signed_in: dict[str, str], state: Path, paced: int
) -> None:
    announce(state)
    assert post(Client(enforce_csrf_checks=True), "/status/check-update", signed_in).status_code == 303  # type: ignore[attr-defined]
    (state / "update-request").unlink()
    page = page_of(client, signed_in)
    assert "<form" not in page
    assert "A button was pressed a moment ago" in page
    sent_ago(state, GAP + 1)
    page = page_of(client, signed_in)
    assert "<form" in page
    assert "pressed a moment ago" not in page


@pytest.mark.django_db
def test_a_record_of_the_last_press_that_is_not_a_plain_file_does_not_block_the_buttons(
    signed_in: dict[str, str], state: Path, paced: int
) -> None:
    (state / "update-request-sent").mkdir()  # nothing the app writes, but it must never lock the buttons
    assert post(Client(enforce_csrf_checks=True), "/status/check-update", signed_in).status_code == 303  # type: ignore[attr-defined]
    assert (state / "update-request").read_bytes() == b"check\n"


@pytest.mark.django_db
def test_a_request_that_appears_between_the_check_and_the_write_is_kept_and_the_press_is_409(
    signed_in: dict[str, str], state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 3, A5: two presses at the same moment both passed the check, and the second replaced the first
    (an update request lost while its browser was told "Requested"). The write itself now refuses."""
    from trailden_web import views

    strict = Client(enforce_csrf_checks=True)
    token = token_of(strict, signed_in)
    monkeypatch.setattr(views, "_busy", lambda: False)  # the other press got in after this one's check
    (state / "update-request").write_text("update v0.2.0\n")
    reply = strict.post("/status/check-update", {"csrfmiddlewaretoken": token}, headers=signed_in)
    assert reply.status_code == 409
    assert (state / "update-request").read_bytes() == b"update v0.2.0\n"
    assert not (state / "update-request-sent").exists()  # a refused press is not a press


def waiting_since(state: Path, minutes: float) -> None:
    request = state / "update-request"
    request.write_text("check\n")
    then = time.time() - minutes * 60
    os.utime(request, (then, then))


@pytest.mark.django_db
def test_a_request_nobody_picks_up_for_five_minutes_is_a_problem(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    waiting_since(state, 4)
    page = page_of(client, signed_in)
    assert "update_request_stuck" not in page
    assert "A request is waiting for the NAS to pick it up" in page
    waiting_since(state, 6)
    page = page_of(client, signed_in)
    assert re.search(r"problems: [a-z_, ]*update_request_stuck", page)
    assert "The NAS has not picked it up" in page
    assert "Something needs a look" in page
    assert "<form" not in page


@pytest.mark.django_db
def test_a_request_that_waits_for_a_running_update_is_not_a_problem(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    write_result(state, "running", minutes_ago=30)  # the service runs one request at a time
    waiting_since(state, 20)
    page = page_of(client, signed_in)
    assert "update_request_stuck" not in page
    write_result(state, "running", minutes_ago=300)  # a crashed update: nothing runs, the request is stuck
    page = page_of(client, signed_in)
    assert "update_request_stuck" in page


@pytest.mark.django_db
def test_hostile_state_files_show_as_unknown_and_nothing_of_them_comes_out(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    for name in ("update-available", "update-check", "update-result", "backup-result", "restore-test-result"):
        (state / name).write_text("MARKER-text\n<script>alert(1)</script>\n")
    for index in range(3):
        (Path(state).parent / "backups" / f"MARKER-dump-{index}.dump").write_bytes(b"x")
    page = page_of(client, signed_in)
    assert "MARKER" not in page
    assert "alert(1)" not in page
    assert "update_available: unknown" in page
    assert "last_backup: unknown" in page
    assert "last_restore_test: unknown" in page
    assert "unknown (the file could not be read)" in page
    assert "backup_unreadable" in page


# --- while a failed rollback is on record (ops-2: update.sh refuses an update request then) ----------------


@pytest.mark.django_db
@pytest.mark.parametrize("step", ["restore", "rollback", "none"])  # "none": an update that was cut off
def test_while_a_failed_rollback_is_on_record_the_update_button_is_gone_and_check_stays(
    client: Client, signed_in: dict[str, str], state: Path, step: str
) -> None:
    announce(state, "v0.2.0")
    write_result(state, "rollback_failed", step=step)
    page = page_of(client, signed_in)
    assert "Update to" not in page
    assert "Check for updates</button>" in page
    assert ("The last update needs fixing on the NAS first (see &quot;If an update fails&quot; in "
            "ops/README.md).") in page
    assert page.count('method="post"') == 1


@pytest.mark.django_db
def test_while_a_failed_rollback_is_on_record_an_update_press_is_refused_and_a_check_is_taken(
    signed_in: dict[str, str], state: Path
) -> None:
    announce(state, "v0.2.0")
    strict = Client(enforce_csrf_checks=True)
    token = token_of(strict, signed_in)
    write_result(state, "rollback_failed", step="restore")
    reply = strict.post("/status/update", {"csrfmiddlewaretoken": token, "tag": "v0.2.0"}, headers=signed_in)
    assert reply.status_code == 409
    assert b"needs fixing on the NAS first" in reply.content
    assert not (state / "update-request").exists()
    reply = strict.post("/status/check-update", {"csrfmiddlewaretoken": token}, headers=signed_in)
    assert reply.status_code == 303
    assert (state / "update-request").read_bytes() == b"check\n"


@pytest.mark.django_db
def test_after_a_plain_rollback_the_update_button_stays(
    client: Client, signed_in: dict[str, str], state: Path
) -> None:
    announce(state, "v0.2.0")
    write_result(state, "rolled_back", step="bootstrap")
    page = page_of(client, signed_in)
    assert "Update to v0.2.0</button>" in page
    assert "needs fixing on the NAS first" not in page


@pytest.mark.django_db
def test_an_update_that_was_cut_off_is_told_as_such(client: Client, signed_in: dict[str, str],
                                                    state: Path) -> None:
    write_result(state, "rollback_failed", step="none")
    page = page_of(client, signed_in)
    assert ("The update to v0.2.0 was cut off before it ended (5 minutes ago), and nothing was rolled back. "
            "It may have stopped half way: see &quot;If an update fails&quot; in ops/README.md, part "
            "&quot;If an update was cut off&quot;.") in page
    assert "while  (" not in page
    assert "update_rollback_failed" in page
