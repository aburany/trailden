"""The two sides of the web/ops boundary, with the real code on both: the status page's buttons, and
ops/update.sh.

Nothing here is a stand-in for the thing under test. The scripts write the state files, the web app's strict
readers parse them, the page's view writes the request, and update.sh --from-request reads and acts on
exactly the file the view wrote. (Only what the scripts call out to, such as the release's own bootstrap, is
made up: see update_world.py.)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from django.http import HttpResponse
from django.test import RequestFactory
from ops_helpers import ROOT, state_file
from pytest_django.fixtures import Settings
from update_world import World, build_world

from trailden_web import statefiles, views
from trailden_web.report import Problem, Stamped, Status, UpdateResult, problems, update_card

NOW = datetime.now(UTC)


def point_settings_at(world: World, settings: Settings) -> None:
    state = world.box.state
    settings.TRAILDEN_UPDATE_REQUEST_FILE = world.box.app_state / "update-request"
    settings.TRAILDEN_UPDATE_AVAILABLE_FILE = state / "update-available"
    settings.TRAILDEN_UPDATE_CHECK_FILE = state / "update-check"
    settings.TRAILDEN_UPDATE_RESULT_FILE = state / "update-result"
    settings.TRAILDEN_RELEASE_FILE = world.box.root / "release"
    (world.box.root / "release").write_text("v0.1.0\n")


def press(view: object, path: str, **data: str) -> HttpResponse:
    request = RequestFactory().post(path, data)
    return view(request)  # type: ignore[operator, no-any-return]


def card_of(world: World) -> object:
    now = datetime.now(UTC)
    check = statefiles.read_update_check(world.box.state / "update-check", now=now)
    available = statefiles.read_update_available(world.box.state / "update-available")
    return update_card(
        Status(
            version="0.1.2",
            release=(world.box.root / "release").read_text().strip(),
            now=now,
            database_ok=True,
            login_configured=True,
            update_newest=statefiles.newest_release(available, check),
            update_check=check,
            update_result=statefiles.read_update_result(world.box.state / "update-result", now=now),
            update_request_waiting=statefiles.request_waiting(world.box.app_state / "update-request"),
        )
    )


def test_check_then_update_through_the_buttons(tmp_path: Path, settings: Settings) -> None:
    world = build_world(tmp_path)
    point_settings_at(world, settings)

    # The daily check (root) writes what the page reads.
    assert world.update("--check").returncode == 0
    available = statefiles.read_update_available(world.box.state / "update-available")
    check = statefiles.read_update_check(world.box.state / "update-check", now=datetime.now(UTC))
    assert available == "v0.10.0"
    assert isinstance(check, Stamped)
    assert check.outcome == "ok"

    # "Check for updates": the view writes the request, root reads that very file, checks, and deletes it.
    reply = press(views.update_check, "/status/check-update")
    assert (reply.status_code, reply["Location"]) == (303, "/status?requested=check")
    assert (world.box.app_state / "update-request").read_bytes() == b"check\n"
    assert world.update("--from-request").returncode == 0
    assert not (world.box.app_state / "update-request").exists()

    # "Update to v0.10.0": the view believes only what root's check found, and root believes only what it
    # finds itself.
    card = card_of(world)
    assert card.update_to == "v0.10.0"  # type: ignore[attr-defined]
    reply = press(views.update_run, "/status/update", tag="v0.10.0")
    assert (reply.status_code, reply["Location"]) == (303, "/status?requested=update")
    assert (world.box.app_state / "update-request").read_bytes() == b"update v0.10.0\n"
    run = world.update("--from-request")
    assert run.returncode == 0, run.stdout
    assert not (world.box.app_state / "update-request").exists()
    assert world.head() == "v0.10.0"

    # What root wrote about it, read by the web app's own strict reader.
    (world.box.root / "release").write_text("v0.10.0\n")  # (bootstrap writes this on the NAS)
    got = statefiles.read_update_result(world.box.state / "update-result", now=datetime.now(UTC))
    assert isinstance(got, UpdateResult)
    assert (got.outcome, got.from_tag, got.to_tag, got.step, got.restored) == (
        "updated",
        "v0.1.0",
        "v0.10.0",
        "none",
        False,
    )
    after = card_of(world)
    assert re.fullmatch(
        r"Updated from v0\.1\.0 to v0\.10\.0 \((just now|[0-9]+ minutes ago)\)\.", after.last_update
    )  # type: ignore[attr-defined]
    assert after.update_to is None  # type: ignore[attr-defined]  # nothing newer is left to offer

    # The page now refuses the old offer, and root would too.
    assert press(views.update_run, "/status/update", tag="v0.10.0").status_code == 409


def test_a_failed_update_is_told_by_the_page_in_words(tmp_path: Path, settings: Settings) -> None:
    world = build_world(tmp_path, newest="echo 'core 0003_new' >>\"$FAKE_STATE/migrations\"\nexit 1\n")
    point_settings_at(world, settings)
    assert world.update("--check").returncode == 0
    assert press(views.update_run, "/status/update", tag="v0.10.0").status_code == 303
    assert world.update("--from-request").returncode == 1
    got = statefiles.read_update_result(world.box.state / "update-result", now=datetime.now(UTC))
    assert isinstance(got, UpdateResult)
    assert (got.outcome, got.step, got.restored) == ("rolled_back", "bootstrap", True)
    words = card_of(world).last_update  # type: ignore[attr-defined]
    assert "failed while setting the new release up" in words
    assert "Rolled back to v0.1.0; the database was restored from the backup" in words


def problems_of(world: World) -> tuple[Problem, ...]:
    """The problems the status report would list, from what root wrote (read by the app's own readers)."""
    now = datetime.now(UTC)
    return problems(
        Status(
            version="0.1.2",
            release="v0.1.0",
            now=now,
            database_ok=True,
            login_configured=True,
            update_result=statefiles.read_update_result(world.box.state / "update-result", now=now),
        )
    )


def test_an_update_that_was_cut_off_shows_as_a_problem_after_the_next_check(
    tmp_path: Path, settings: Settings
) -> None:
    world = build_world(tmp_path)
    point_settings_at(world, settings)
    # An update was killed half-way (a reboot): its result still says "running", from yesterday.
    (world.box.state / "update-result").write_text(
        "time=2026-12-05T01:00:00Z\nfrom=v0.1.0\nto=v0.10.0\noutcome=running\nstep=none\nrestored=no\n"
    )
    assert Problem.UPDATE_ROLLBACK_FAILED not in problems_of(world)  # nothing tells anybody
    assert world.update("--check").returncode == 0  # the daily check is the next run that gets the lock
    got = statefiles.read_update_result(world.box.state / "update-result", now=datetime.now(UTC))
    assert isinstance(got, UpdateResult)  # every word is one the web app knows
    assert (got.outcome, got.from_tag, got.to_tag, got.step, got.restored) == (
        "rollback_failed",
        "v0.1.0",
        "v0.10.0",
        "none",
        False,
    )
    assert Problem.UPDATE_ROLLBACK_FAILED in problems_of(world)
    card = card_of(world)
    assert card.good is False  # type: ignore[attr-defined]
    assert "see \"If an update fails\" in ops/README.md" in card.last_update  # type: ignore[attr-defined]


def test_a_hand_made_request_for_a_release_root_has_not_found_is_refused_by_root(
    tmp_path: Path, settings: Settings
) -> None:
    # Even a request the page itself would never write (the app user can write anything into that file).
    world = build_world(tmp_path)
    point_settings_at(world, settings)
    run = world.update("--from-request", request="update v0.2.0\n")
    assert run.returncode == 1
    assert state_file(world.box.state / "update-result")["outcome"] == "refused"
    assert world.head() == "v0.1.0"


def test_the_web_apps_file_names_are_the_ones_the_scripts_write() -> None:
    """Every test overrides both sides, so a mistyped file name would only show on the NAS, as "never". Here
    neither side is overridden: the defaults of the settings are compared with the paths in lib.sh."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("TRAINING_", "TRAILDEN_"))}
    names = {
        "UPDATE_REQUEST_FILE": "TRAILDEN_UPDATE_REQUEST_FILE",
        "UPDATE_AVAILABLE_FILE": "TRAILDEN_UPDATE_AVAILABLE_FILE",
        "UPDATE_CHECK_FILE": "TRAILDEN_UPDATE_CHECK_FILE",
        "UPDATE_RESULT_FILE": "TRAILDEN_UPDATE_RESULT_FILE",
        "BACKUP_RESULT_FILE": "TRAILDEN_BACKUP_RESULT_FILE",
        "RESTORE_TEST_FILE": "TRAILDEN_RESTORE_TEST_FILE",
        "BACKUP_DIR": "TRAILDEN_BACKUP_DIR",
        "RELEASE_FILE": "TRAILDEN_RELEASE_FILE",
    }
    shell = "source ops/lib.sh; " + "; ".join(f'echo "{name}=${name}"' for name in names)
    lib = subprocess.run(["bash", "-c", shell], cwd=ROOT, env=env, capture_output=True, text=True, check=True)
    from_lib = dict(line.split("=", 1) for line in lib.stdout.splitlines())
    code = (
        "import json; from trailden_web import settings_common as s; "
        f"print(json.dumps({{name: str(getattr(s, name)) for name in {list(names.values())!r}}}))"
    )
    web = subprocess.run(
        [sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True, check=True
    )
    from_web = json.loads(web.stdout)
    assert {names[name]: value for name, value in from_lib.items()} == from_web
    assert (
        from_lib["UPDATE_REQUEST_FILE"] == "/var/lib/training/update-request"
    )  # and it is what the path unit watches
