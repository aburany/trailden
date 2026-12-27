"""update.sh: checking for releases, the request file, updating, rolling back, the lock.

The made-up git world (origin, working copy, code clone, stand-in scripts in every release) is in
update_world.py.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
from ops_helpers import OPS, ROOT, SYSTEMD_RUN_UNITS, hold_lock_file, state_file, stop_holder, write_script
from update_world import (
    MIGRATIONS,
    RESULT_SHAPES,
    World,
    assert_result,
    build_world,
    git,
)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return build_world(tmp_path)


# --- the check --------------------------------------------------------------------------------------------


def test_a_check_finds_the_newest_release_by_version_order(world: World) -> None:
    reply = world.update("--check")
    assert reply.returncode == 0, reply.stdout + reply.stderr
    assert re.fullmatch(r"update check \(newest v0\.10\.0, running v0\.1\.0\):\s+ok\n", reply.stdout), (
        reply.stdout
    )
    assert (
        world.box.state / "update-available"
    ).read_text() == "v0.10.0\n"  # not v0.2.0, and none of the junk tags
    assert oct((world.box.state / "update-available").stat().st_mode & 0o777) == "0o644"
    check = state_file(world.box.state / "update-check")
    assert list(check) == ["time", "outcome", "step"]
    assert check["outcome"] == "ok"
    assert re.fullmatch(RESULT_SHAPES["time"], check["time"])
    assert not (world.box.state / "update-result").exists()  # a check is not an update
    assert world.head() == "v0.1.0"  # a check changes nothing in the checkout
    assert world.calls() == []


def test_a_check_that_cannot_fetch_keeps_the_last_answer(world: World) -> None:
    assert world.update("--check").returncode == 0
    shutil.rmtree(world.origin)
    reply = world.update("--check")
    assert reply.returncode == 1
    assert "couldn't fetch the tags" in reply.stdout
    assert (world.box.state / "update-available").read_text() == "v0.10.0\n"
    assert state_file(world.box.state / "update-check")["outcome"] == "fetch_failed"


def test_a_repository_with_no_release_tag_has_nothing_to_offer(tmp_path: Path) -> None:
    lone = build_world(tmp_path, more_tags=False)
    git(lone.code, "tag", "-d", "v0.1.0")
    git(lone.work, "push", "-q", "origin", ":refs/tags/v0.1.0")
    git(lone.work, "tag", "-d", "v0.1.0")
    git(lone.work, "tag", "release-1")
    git(lone.work, "push", "-q", "origin", "release-1")
    (lone.box.state / "update-available").write_text("v9.9.9\n")
    reply = lone.update("--check")
    assert reply.returncode == 1
    assert "has no release tag" in reply.stdout
    assert not (lone.box.state / "update-available").exists()
    assert state_file(lone.box.state / "update-check")["outcome"] == "no_tags"


def test_the_checkout_is_never_on_a_prompt_or_a_network_protocol(world: World) -> None:
    # Pointing the remote at the network must fail at once instead of reaching out.
    git(world.code, "remote", "set-url", "origin", "https://example.invalid/never.git")
    reply = world.update("--check")
    assert reply.returncode == 1
    assert state_file(world.box.state / "update-check")["outcome"] == "fetch_failed"


# --- the request file -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "request_text",
    [
        "",
        "\n",
        "update",
        "update v1",
        "update v0.10.0 ",
        "update  v0.10.0",
        " update v0.10.0",
        "UPDATE v0.10.0",
        "Check",
        "check ",
        "check\ncheck",
        "check\n\n",
        "check extra",
        "update v0.10.0\nupdate v0.2.0",
        "update v0.10.0-rc1",
        "update ../../etc/passwd",
        "update v0.10.0;id",
        "update v٣.0.0",
        "check\x00",
        "update $(id)",
        "x" * 65,
        "check" + " " * 200,
    ],
)
def test_a_request_that_is_not_one_of_the_two_shapes_does_nothing_and_is_deleted(
    world: World, request_text: str
) -> None:
    reply = world.update("--from-request", request=request_text)
    assert reply.returncode == 1, reply.stdout
    assert "wasn't one of the two known shapes" in reply.stdout
    assert not (world.box.app_state / "update-request").exists()
    assert_result(
        world.box.state / "update-result", outcome="bad_request", step="request", to="none", restored="no"
    )
    assert world.calls() == []
    assert world.head() == "v0.1.0"
    assert not (world.box.state / "update-available").exists()  # not even a check ran


def test_a_request_that_is_a_link_is_never_followed_but_is_removed(world: World, tmp_path: Path) -> None:
    target = tmp_path / "somewhere-else"
    target.write_text("check\n")
    (world.box.app_state / "update-request").symlink_to(target)
    reply = world.update("--from-request")
    assert reply.returncode == 1
    assert not (world.box.app_state / "update-request").exists(follow_symlinks=False)
    assert target.read_text() == "check\n"  # the link went, what it pointed at stayed
    assert_result(world.box.state / "update-result", outcome="bad_request")
    assert not (world.box.state / "update-available").exists()


def test_a_request_that_is_a_folder_is_removed_too(world: World) -> None:
    folder = world.box.app_state / "update-request"
    folder.mkdir()
    (folder / "inside").write_text("check\n")
    reply = world.update("--from-request")
    assert reply.returncode == 1
    assert not folder.exists()  # left in place it would start this service again and again
    assert_result(world.box.state / "update-result", outcome="bad_request")


def test_a_check_request_checks_and_the_request_is_gone_first(world: World) -> None:
    reply = world.update("--from-request", request="check\n")
    assert reply.returncode == 0, reply.stdout
    assert not (world.box.app_state / "update-request").exists()
    assert (world.box.state / "update-available").read_text() == "v0.10.0\n"
    assert not (world.box.state / "update-result").exists()


def test_a_request_with_no_newline_at_the_end_is_fine(world: World) -> None:
    assert world.update("--from-request", request="check").returncode == 0


# --- an update --------------------------------------------------------------------------------------------


def test_an_update_from_a_request_runs_the_new_releases_bootstrap(world: World) -> None:
    reply = world.update("--from-request", request="update v0.10.0\n")
    assert reply.returncode == 0, reply.stdout + reply.stderr
    assert reply.stdout.startswith("update to v0.10.0:")
    assert reply.stdout.rstrip().endswith("ok")
    assert world.head() == "v0.10.0"
    assert (world.box.app_state / "update-request").exists() is False
    values = assert_result(world.box.state / "update-result", outcome="updated", step="none", restored="no")
    assert (values["from"], values["to"]) == ("v0.1.0", "v0.10.0")
    backups = [name for name in os.listdir(world.box.backups) if name.endswith("-pre-update.dump")]
    assert len(backups) == 1
    # The old release took the dump, the new release's own script did the setup, and the request was gone
    # before
    # either ran.
    assert world.calls() == [
        "backup v0.1.0 --before-update request=gone",
        "bootstrap v0.10.0 --non-interactive request=gone",
    ]


def test_an_update_by_hand_may_pick_any_release_that_exists(world: World) -> None:
    reply = world.update("v0.2.0")
    assert reply.returncode == 0, reply.stdout
    assert world.head() == "v0.2.0"
    assert_result(world.box.state / "update-result", outcome="updated", **{"from": "v0.1.0", "to": "v0.2.0"})
    reply = world.update("v0.1.0")  # even back: by hand it is a decision
    assert reply.returncode == 0
    assert world.head() == "v0.1.0"


@pytest.mark.parametrize(
    "tag", ["v0.9.9", "v9.9.9", "v0.10.0-rc1", "v1.2", "release-1", "../v0.2.0", "v0.2.0 "]
)
def test_a_tag_that_does_not_exist_is_refused_by_hand(world: World, tag: str) -> None:
    reply = world.update(tag)
    assert reply.returncode in (1, 2)
    assert world.head() == "v0.1.0"
    assert world.calls() == []
    if reply.returncode == 1:
        assert_result(world.box.state / "update-result", outcome="refused", step="tag")


def test_the_update_you_are_on_is_not_done_again(world: World) -> None:
    reply = world.update("v0.1.0")
    assert reply.returncode == 0
    assert_result(world.box.state / "update-result", outcome="current", **{"from": "v0.1.0", "to": "v0.1.0"})
    assert world.calls() == []


@pytest.mark.parametrize("asked", ["update v0.2.0", "update v0.9.9", "update v9.9.9", "update v0.1.0"])
def test_a_request_may_only_ask_for_the_newest_release_root_finds(world: World, asked: str) -> None:
    # v0.2.0 exists but is not the newest; v0.9.9 and v9.9.9 do not exist; v0.1.0 is what runs now.
    reply = world.update("--from-request", request=asked + "\n")
    assert world.head() == "v0.1.0"
    assert not any(call.startswith("bootstrap") for call in world.calls())
    if asked.endswith("v0.1.0"):
        assert reply.returncode == 0  # nothing to do is not a failure
        assert_result(world.box.state / "update-result", outcome="current")
    else:
        assert reply.returncode == 1
        assert_result(world.box.state / "update-result", outcome="refused", step="tag", restored="no")


def test_a_request_can_never_go_back_to_an_older_release(world: World) -> None:
    assert world.update("v0.10.0").returncode == 0
    world.box.clear_calls()
    reply = world.update("--from-request", request="update v0.2.0\n")
    assert reply.returncode == 1
    assert world.head() == "v0.10.0"
    assert world.calls() == []
    assert_result(world.box.state / "update-result", outcome="refused", step="tag")


def test_a_dirty_checkout_is_refused_before_anything_is_done(world: World) -> None:
    (world.code / "VERSION").write_text("edited by hand\n")
    reply = world.update("v0.10.0")
    assert reply.returncode == 1
    assert_result(world.box.state / "update-result", outcome="refused", step="dirty")
    assert world.calls() == []
    assert world.head() == "v0.1.0"


def test_without_a_pre_update_dump_nothing_is_changed(world: World) -> None:
    world.box.switch("backup-fails")
    reply = world.update("v0.10.0")
    assert reply.returncode == 1
    assert_result(world.box.state / "update-result", outcome="refused", step="backup", restored="no")
    assert world.calls() == ["backup v0.1.0 --before-update request=gone"]
    assert world.head() == "v0.1.0"


# --- a failed update --------------------------------------------------------------------------------------

FAILS_AFTER_MIGRATING = 'echo "core 0003_new" >>"$FAKE_STATE/migrations"\nexit 1\n'
SCRIPTS = {"backup", "bootstrap", "restore"}
RESTART = "systemctl restart trailden-web.service trailden-worker.service"
HEALTH = "curl -fsS --noproxy * -m 3 http://127.0.0.1:8000/healthz"


def ran(world: World) -> list[str]:
    """The names of the release scripts that ran, in order."""
    return [call.split()[0] for call in world.calls() if call.split()[0] in SCRIPTS]


def test_a_failed_bootstrap_after_migrations_rolls_back_and_restores_the_database(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest=FAILS_AFTER_MIGRATING)
    reply = bad.update("--from-request", request="update v0.10.0\n")
    assert reply.returncode == 1
    assert "failed at 'bootstrap', rolled back to v0.1.0 (database restored)" in reply.stdout
    assert bad.head() == "v0.1.0"  # the old commit is back
    assert bad.migrations() == MIGRATIONS  # and so is the database: the new migration is gone again
    dump = next(name for name in os.listdir(bad.box.backups) if name.endswith("-pre-update.dump"))
    assert bad.calls() == [
        "backup v0.1.0 --before-update request=gone",
        "bootstrap v0.10.0 --non-interactive request=gone",
        f"restore v0.1.0 --yes --db-only {bad.box.backups / dump} request=gone",
        # the OLD release's setup puts the old code back in place ...
        "bootstrap v0.1.0 --non-interactive request=gone",
        # ... and then the services are restarted and asked, whatever the old bootstrap thought of them
        RESTART,
        HEALTH,
    ]
    assert_result(
        bad.box.state / "update-result",
        outcome="rolled_back",
        step="bootstrap",
        restored="yes",
        **{"from": "v0.1.0", "to": "v0.10.0"},
    )


def test_a_failed_bootstrap_that_changed_no_migration_leaves_the_database_alone(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest="exit 1\n")
    reply = bad.update("v0.10.0")
    assert reply.returncode == 1
    assert "(database not touched)" in reply.stdout
    assert bad.head() == "v0.1.0"
    assert ran(bad) == ["backup", "bootstrap", "bootstrap"]  # no restore: the data since the dump is kept
    # The services are restarted after the old setup even though nothing was restored: the new release may
    # have failed before its own services step, with the new code already in the virtualenv.
    assert bad.calls()[-2:] == [RESTART, HEALTH]
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="bootstrap", restored="no")


def test_when_the_migrations_cannot_be_compared_the_database_is_restored_to_be_safe(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest="exit 1\n")
    bad.box.switch("psql-fails")
    assert bad.update("v0.10.0").returncode == 1
    assert ran(bad) == ["backup", "bootstrap", "restore", "bootstrap"]
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="bootstrap", restored="yes")


def test_a_restore_that_fails_stops_the_rollback_where_it_is(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest=FAILS_AFTER_MIGRATING)
    bad.box.switch("restore-fails")
    reply = bad.update("v0.10.0")
    assert reply.returncode == 1
    assert "the rollback failed at 'restore'" in reply.stdout
    # The old release's bootstrap is NOT run on a database that wasn't restored: it would call it healthy.
    assert ran(bad) == ["backup", "bootstrap", "restore"]
    assert RESTART not in bad.calls()
    assert_result(bad.box.state / "update-result", outcome="rollback_failed", step="restore", restored="no")


def test_an_old_release_that_cannot_start_either_is_reported_as_a_failed_rollback(tmp_path: Path) -> None:
    bad = build_world(tmp_path, old='[[ -e "$FAKE_STATE/old-fails" ]] && exit 1\n', newest="exit 1\n")
    bad.box.switch("old-fails")
    reply = bad.update("v0.10.0")
    assert reply.returncode == 1
    assert "the rollback failed at 'rollback'" in reply.stdout
    assert RESTART not in bad.calls()
    assert_result(bad.box.state / "update-result", outcome="rollback_failed", step="rollback", restored="no")


def test_an_old_release_that_does_not_answer_after_the_rollback_is_a_failed_rollback(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest="exit 1\n")
    bad.box.switch("healthy", on=False)  # nothing ever answers /healthz
    reply = bad.update("v0.10.0")
    assert reply.returncode == 1
    assert "the rollback failed at 'rollback'" in reply.stdout
    assert bad.calls()[-2:] == [RESTART, HEALTH]
    assert_result(bad.box.state / "update-result", outcome="rollback_failed", step="rollback", restored="no")


def test_a_failed_restart_after_the_rollback_is_a_failed_rollback(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest="exit 1\n")
    bad.box.switch("start-fails")
    assert bad.update("v0.10.0").returncode == 1
    assert_result(bad.box.state / "update-result", outcome="rollback_failed", step="rollback")


def process_running(command: bytes) -> bool:
    return any(
        path.read_bytes().rstrip(b"\0") == command
        for path in Path("/proc").glob("[0-9]*/cmdline")
        if path.exists()
    )


def test_a_setup_that_hangs_is_stopped_and_rolled_back_instead_of_hanging_the_update(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest="sleep 31\n")
    started = time.monotonic()
    reply = bad.update("v0.10.0", TRAINING_BOOTSTRAP_TIMEOUT="1", TRAINING_KILL_AFTER="2")
    assert time.monotonic() - started < 20
    assert reply.returncode == 1
    assert bad.head() == "v0.1.0"
    # A setup that was cut off may have changed the database without anybody knowing how far it got (its
    # "migrate" runs outside the time limit's reach): the dump is always restored, whatever the list of
    # applied migrations says at that moment.
    assert ran(bad) == ["backup", "bootstrap", "restore", "bootstrap"]
    assert "(database restored)" in reply.stdout
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="bootstrap", restored="yes")
    # What the hung setup had started is gone too, not only the setup itself.
    assert not process_running(b"sleep\x0031")
    # No "migrate" unit was left this time: asking systemd to stop it fails ("not loaded"), and that is fine.
    assert STOP_MIGRATE in bad.calls()


# The release's setup, as far as it matters here: it runs "migrate" the way the real bootstrap.sh does
# (through the real ops/manage.sh, which hands the command to systemd-run) and waits for it.
RUNS_MIGRATE = (
    '"$(dirname "$TRAINING_REAL_LIB")/manage.sh" migrate --noinput </dev/null '
    '>>"$FAKE_STATE/bootstrap.log" 2>&1 || exit 1\n'
)
# "trailden-web migrate" with a long data migration: it is recorded as applied only at its very end.
SLOW_MIGRATE = """#!/bin/bash
echo "trailden-web $*" >>"$FAKE_STATE/calls"
if [[ $1 == migrate && -e $FAKE_STATE/migrate-takes ]]; then
    sleep "$(<"$FAKE_STATE/migrate-takes")"
    echo "core 0003_new" >>"$FAKE_STATE/migrations"
fi
"""
STOP_MIGRATE = "systemctl stop trailden-migrate.service"
MIGRATE_TAKES = "7.25"  # seconds: longer than the setup's time limit in these tests


def world_with_a_slow_migrate(tmp_path: Path) -> tuple[World, dict[str, str]]:
    """A release whose setup runs a migration that takes longer than the setup's time limit. systemd-run is
    the stand-in that really starts the command as a unit of its own (see ops_helpers.SYSTEMD_RUN_UNITS)."""
    bad = build_world(tmp_path, newest=RUNS_MIGRATE)
    write_script(bad.box.bin / "systemd-run", SYSTEMD_RUN_UNITS)
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    write_script(venv / "bin" / "trailden-web", SLOW_MIGRATE)
    (bad.box.fake / "migrate-takes").write_text(MIGRATE_TAKES)
    return bad, {"TRAINING_VENV": str(venv), "TRAINING_BOOTSTRAP_TIMEOUT": "2", "TRAINING_KILL_AFTER": "2"}


def end_the_migrate_unit(world: World) -> None:
    """Whatever a test left of the made-up unit is ended (its own session: main process and the sleep)."""
    record = world.box.fake / "unit-trailden-migrate.service.pid"
    if record.exists():
        subprocess.run(["pkill", "-KILL", "-s", record.read_text().strip()], check=False)


def test_a_setup_cut_off_by_its_time_limit_cannot_leave_migrate_running_into_the_old_release(
    tmp_path: Path,
) -> None:
    bad, settings = world_with_a_slow_migrate(tmp_path)
    started = time.monotonic()
    try:
        reply = bad.update("v0.10.0", **settings)
        assert reply.returncode == 1
        assert bad.head() == "v0.1.0"
        # The migration really was started as a unit of its own, under the fixed name ...
        [started_unit] = [call for call in bad.calls() if call.startswith("systemd-run")]
        assert "--unit=trailden-migrate " in started_unit
        # ... and it would have gone on after the setup was killed. Wait until it would have finished.
        time.sleep(max(0.0, float(MIGRATE_TAKES) + 3 - (time.monotonic() - started)))
        assert bad.migrations() == MIGRATIONS  # the old release never ends up on the new release's tables
        assert not process_running(b"sleep\x00" + MIGRATE_TAKES.encode())
        calls = bad.calls()
        restore = next(index for index, call in enumerate(calls) if call.startswith("restore "))
        assert calls.index(STOP_MIGRATE) < restore  # stopped first, then the database is put back
        assert "(database restored)" in reply.stdout
        assert_result(
            bad.box.state / "update-result", outcome="rolled_back", step="bootstrap", restored="yes"
        )
    finally:
        end_the_migrate_unit(bad)


def test_a_migrate_unit_that_cannot_be_stopped_does_not_stop_the_rollback_and_is_noted(
    tmp_path: Path,
) -> None:
    bad, settings = world_with_a_slow_migrate(tmp_path)
    bad.box.switch("migrate-cannot-be-stopped")
    # Longer than the rollback can need on a busy machine: one that ended by itself needs no stop, no note.
    (bad.box.fake / "migrate-takes").write_text("60.25")
    try:
        reply = bad.update("v0.10.0", **settings)
        assert reply.returncode == 1
        # The database is put back all the same (the real restore ends every session of the database first).
        assert ran(bad) == ["backup", "bootstrap", "restore", "bootstrap"]
        assert "could not make sure" in (bad.box.root / "update.log").read_text()
    finally:
        end_the_migrate_unit(bad)


def test_a_setup_that_fails_by_itself_is_not_taken_for_one_that_was_cut_off(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest="exit 1\n")
    assert bad.update("v0.10.0").returncode == 1
    assert STOP_MIGRATE not in bad.calls()
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="bootstrap", restored="no")


def test_the_unit_migrate_runs_in_has_one_name_in_every_script() -> None:
    reply = subprocess.run(
        ["bash", "-c", f"source {OPS / 'lib.sh'}; echo $MIGRATE_UNIT"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert reply.stdout == "trailden-migrate\n"
    assert '--unit="$MIGRATE_UNIT"' in (OPS / "manage.sh").read_text()
    assert 'systemctl stop "$MIGRATE_UNIT.service"' in (OPS / "update.sh").read_text()


def test_every_bound_of_the_update_fits_inside_the_units_timeout() -> None:
    text = (OPS / "update.sh").read_text()
    bound = {
        name: int(re.search(rf"readonly {name}=\$\{{TRAINING_{name}:-(\d+)\}}", text).group(1))  # type: ignore[union-attr]
        for name in (
            "FETCH_TIMEOUT",
            "BOOTSTRAP_TIMEOUT",
            "DATABASE_TIMEOUT",
            "KILL_AFTER",
            "UNIT_STOP_TIMEOUT",
            "OUTPUT_WAIT",
        )
    }
    # fetch, a dump, a bootstrap, then (rollback) a restore and a bootstrap, each allowed to be killed late
    # and to leave something behind that keeps its output open; and after each of the two bootstraps, if
    # it was cut off, the stop of the migrate unit
    longest = (
        bound["FETCH_TIMEOUT"]
        + 2 * bound["DATABASE_TIMEOUT"]
        + 2 * bound["BOOTSTRAP_TIMEOUT"]
        + 5 * bound["KILL_AFTER"]
        + 4 * bound["OUTPUT_WAIT"]
        + 2 * (bound["UNIT_STOP_TIMEOUT"] + 60)
    )
    unit = (OPS / "systemd" / "trailden-update.service").read_text()
    timeout = int(re.search(r"^TimeoutStartSec=(\d+)$", unit, re.MULTILINE).group(1))  # type: ignore[union-attr]
    assert timeout > longest + 600  # and ten minutes for the checkout, the health checks and the rest


def test_a_checkout_that_fails_is_rolled_back_too(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest="")
    git(bad.work, "checkout", "-q", "v0.10.0")
    (bad.work / "NEWFILE").write_text("new in the release\n")
    git(bad.work, "add", "-A")
    git(bad.work, "commit", "-q", "-m", "newfile")
    git(bad.work, "tag", "-f", "v0.11.0")
    git(bad.work, "push", "-q", "origin", "v0.11.0")
    # A plain checkout refuses to overwrite an untracked file that is in the way.
    (bad.code / "NEWFILE").write_text("an untracked file in the way\n")
    reply = bad.update("v0.11.0")
    assert reply.returncode == 1
    assert "failed at 'checkout'" in reply.stdout
    assert bad.head() == "v0.1.0"
    assert ran(bad) == ["backup", "bootstrap"]  # only the old release's setup
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="checkout", restored="no")


def test_nothing_a_script_says_reaches_the_screen_or_the_result_files(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest="exit 1\n")
    reply = bad.update("v0.10.0")
    shown = reply.stdout + reply.stderr + (bad.box.state / "update-result").read_text()
    shown += "".join(path.read_text() for path in bad.box.state.iterdir())
    assert "MARKER" not in shown
    assert "MARKER-bootstrap-output" in (bad.box.root / "update.log").read_text()  # the detail is in the log
    assert oct((bad.box.root / "update.log").stat().st_mode & 0o777) == "0o600"
    for line in reply.stdout.splitlines():  # the only words printed: fixed ones, and release tags
        assert not re.search(r"MARKER|/home|/tmp", line), line


# --- the lock ---------------------------------------------------------------------------------------------


def hold_lock(world: World) -> subprocess.Popen[bytes]:
    return hold_lock_file(world.box.locks / "trailden-update.lock")


def test_a_second_update_while_one_runs_is_not_started(world: World) -> None:
    holder = hold_lock(world)
    try:
        reply = world.update("v0.10.0")
        assert reply.returncode == 75
        assert "another update or check is running" in reply.stdout
        assert world.calls() == []
        assert world.head() == "v0.1.0"
        assert not (world.box.state / "update-result").exists()
        check = world.update("--check")
        assert check.returncode == 75
        assert not (world.box.state / "update-available").exists()
    finally:
        stop_holder(holder)


def test_a_request_that_finds_the_lock_taken_is_still_deleted_and_says_busy(world: World) -> None:
    holder = hold_lock(world)
    try:
        reply = world.update("--from-request", request="update v0.10.0\n")
        assert reply.returncode == 75
        assert not (
            world.box.app_state / "update-request"
        ).exists()  # first, before the lock: no loop of restarts
        assert_result(world.box.state / "update-result", outcome="busy", step="lock", to="v0.10.0")
        assert world.calls() == []
    finally:
        stop_holder(holder)


def test_a_busy_request_does_not_overwrite_the_result_of_a_running_update(world: World) -> None:
    (world.box.state / "update-result").write_text(
        "time=2026-12-05T01:00:00Z\nfrom=v0.1.0\nto=v0.10.0\noutcome=running\nstep=none\nrestored=no\n"
    )
    holder = hold_lock(world)
    try:
        assert world.update("--from-request", request="check\n").returncode == 75
        assert state_file(world.box.state / "update-result")["outcome"] == "running"
        assert not (world.box.app_state / "update-request").exists()
    finally:
        stop_holder(holder)


# --- an update that was cut off ---------------------------------------------------------------------------
# A reboot of the container, "systemctl stop", the unit's own time limit or a kill for memory ends update.sh
# where it is: no rollback, and the result file goes on saying "running". The next run that gets the update
# lock knows nobody is running any more.

RUNNING = "time=2026-12-05T01:00:00Z\nfrom=v0.1.0\nto=v0.10.0\noutcome=running\nstep=none\nrestored=no\n"
CUT_OFF = "the last update, v0.1.0 to v0.10.0, was cut off before it ended"


@pytest.mark.parametrize(
    ("arguments", "request_text"), [(["--check"], None), (["--from-request"], "check\n")]
)
def test_a_result_left_at_running_is_recorded_as_a_problem_by_the_next_run_that_gets_the_lock(
    world: World, arguments: list[str], request_text: str | None
) -> None:
    result = world.box.state / "update-result"
    result.write_text(RUNNING)
    reply = world.update(*arguments, request=request_text)
    assert reply.returncode == 0, reply.stdout  # the check itself went fine
    assert CUT_OFF in reply.stdout
    assert 'See "If an update was cut off" in ops/README.md' in reply.stdout
    # The one outcome the status report counts as a problem, with the words the web app knows. "none": no
    # step of a rollback failed; there was no rollback.
    values = assert_result(result, outcome="rollback_failed", step="none", restored="no")
    assert (values["from"], values["to"]) == ("v0.1.0", "v0.10.0")  # which update it was is kept
    assert values["time"] != "2026-12-05T01:00:00Z"  # the time it was found
    assert "was cut off" in (world.box.root / "update.log").read_text()
    # It is said once: the next check has nothing to add, and leaves the record alone.
    again = world.update("--check")
    assert CUT_OFF not in again.stdout
    assert state_file(result) == values


def test_a_running_result_is_left_alone_while_somebody_holds_the_lock(world: World) -> None:
    result = world.box.state / "update-result"
    result.write_text(RUNNING)
    holder = hold_lock(world)
    try:
        assert world.update("--check").returncode == 75
        assert world.update("v0.10.0").returncode == 75
    finally:
        stop_holder(holder)
    assert result.read_text() == RUNNING


def test_an_update_by_hand_after_one_that_was_cut_off_says_so_and_then_runs(world: World) -> None:
    (world.box.state / "update-result").write_text(RUNNING)
    reply = world.update("v0.10.0")
    assert reply.returncode == 0, reply.stdout
    assert CUT_OFF in reply.stdout
    assert world.head() == "v0.10.0"
    assert_result(world.box.state / "update-result", outcome="updated")  # a run by hand replaces the record


def test_what_the_cut_off_result_says_about_releases_is_only_kept_if_it_is_a_release(world: World) -> None:
    result = world.box.state / "update-result"
    result.write_text("from=../../etc\nto=$(id)\noutcome=running\n")
    reply = world.update("--check")
    assert reply.returncode == 0
    assert "the last update, unknown to none, was cut off" in reply.stdout
    assert_result(result, outcome="rollback_failed", step="none", **{"from": "unknown", "to": "none"})


@pytest.mark.parametrize("outcome", ["updated", "rolled_back", "refused", "busy", "current"])
def test_a_result_that_does_not_say_running_is_never_taken_for_a_cut_off_update(
    world: World, outcome: str
) -> None:
    result = world.box.state / "update-result"
    text = RUNNING.replace("outcome=running", f"outcome={outcome}")
    result.write_text(text)
    reply = world.update("--check")
    assert reply.returncode == 0
    assert "cut off" not in reply.stdout
    assert result.read_text() == text


# --- the record of an update that failed is not wiped by a request that changes nothing ------------------
# update-result is one file. "rollback_failed" in it is the one update outcome the status report counts as
# a problem, and the app user decides what is in the request file: a junk line, a press that meets the lock,
# or "update" with a release that will be refused must not make that record go away.

SWITCHED = '[[ -e "$FAKE_STATE/{name}-fails" ]] && exit 1\n'


def world_after_a_failed_rollback(tmp_path: Path) -> World:
    world = build_world(tmp_path, old=SWITCHED.format(name="old"), newest=SWITCHED.format(name="new"))
    world.box.switch("old-fails")
    world.box.switch("new-fails")
    assert world.update("v0.10.0").returncode == 1
    world.box.switch("old-fails", on=False)
    world.box.switch("new-fails", on=False)
    assert_result(world.box.state / "update-result", outcome="rollback_failed", step="rollback")
    world.box.clear_calls()
    return world


def world_after_a_rollback(tmp_path: Path) -> World:
    world = build_world(tmp_path, newest=SWITCHED.format(name="new"))
    world.box.switch("new-fails")
    assert world.update("v0.10.0").returncode == 1
    world.box.switch("new-fails", on=False)
    assert_result(world.box.state / "update-result", outcome="rolled_back", step="bootstrap")
    world.box.clear_calls()
    return world


FAILED_BEFORE = {"rollback_failed": world_after_a_failed_rollback, "rolled_back": world_after_a_rollback}


@pytest.mark.parametrize("before", ["rollback_failed", "rolled_back"])
def test_a_request_that_is_not_understood_does_not_wipe_the_record_of_a_failed_update(
    tmp_path: Path, before: str
) -> None:
    world = FAILED_BEFORE[before](tmp_path)
    record = (world.box.state / "update-result").read_text()
    reply = world.update("--from-request", request="anything at all\n")
    assert reply.returncode == 1
    assert "wasn't one of the two known shapes" in reply.stdout  # the answer is still given (the journal)
    assert (world.box.state / "update-result").read_text() == record
    assert not (world.box.app_state / "update-request").exists()
    assert "not recorded" in (world.box.root / "update.log").read_text()


@pytest.mark.parametrize("before", ["rollback_failed", "rolled_back"])
def test_a_request_that_meets_the_lock_does_not_wipe_the_record_of_a_failed_update(
    tmp_path: Path, before: str
) -> None:
    world = FAILED_BEFORE[before](tmp_path)
    record = (world.box.state / "update-result").read_text()
    holder = hold_lock(world)
    try:
        for request in ("check\n", "update v0.10.0\n"):
            assert world.update("--from-request", request=request).returncode == 75
            assert (world.box.state / "update-result").read_text() == record
    finally:
        stop_holder(holder)


@pytest.mark.parametrize(
    "request_text", ["update v9.9.9\n", "update v0.2.0\n", "update v0.1.0\n", "update v0.0.1\n"]
)
def test_an_update_request_that_ends_without_changing_anything_does_not_wipe_a_failed_rollback(
    tmp_path: Path, request_text: str
) -> None:
    # The same hole by another road: "update" with a release that does not exist, is not the newest, or is
    # the one running. Such a request used to write "running" at once and "refused" (or "current") after.
    world = world_after_a_failed_rollback(tmp_path)
    record = (world.box.state / "update-result").read_text()
    world.update("--from-request", request=request_text)
    assert (world.box.state / "update-result").read_text() == record
    assert world.calls() == []
    assert world.head() == "v0.1.0"


def test_a_request_refused_for_its_lock_or_its_dump_does_not_wipe_a_failed_rollback(tmp_path: Path) -> None:
    # (Since Akos' decision of 7 Dec an update request is refused as a whole while the record says
    # rollback_failed, before its lock and its dump: see the tests below. Both refusals keep the record.)
    world = world_after_a_failed_rollback(tmp_path)
    record = (world.box.state / "update-result").read_text()
    # A bootstrap runs by hand: the request is refused for the failed rollback before it even looks at that
    # lock.
    holder = hold_lock_file(world.box.locks / "trailden-bootstrap.lock")
    try:
        reply = world.update("--from-request", request="update v0.10.0\n")
        assert reply.returncode == 1
        assert REFUSED_AFTER_A_FAILED_ROLLBACK in reply.stdout
    finally:
        stop_holder(holder)
    assert (world.box.state / "update-result").read_text() == record
    # The lock folder can't be used at all.
    plain = tmp_path / "a-file"
    plain.write_text("x")
    reply = world.update("--from-request", request="check\n", TRAINING_LOCK_DIR=str(plain))
    assert reply.returncode == 1
    assert (world.box.state / "update-result").read_text() == record
    # The newest release, asked for properly, and a dump that would fail: it is never even taken.
    world.box.switch("backup-fails")
    reply = world.update("--from-request", request="update v0.10.0\n")
    assert reply.returncode == 1
    assert REFUSED_AFTER_A_FAILED_ROLLBACK in reply.stdout
    assert (world.box.state / "update-result").read_text() == record
    assert world.head() == "v0.1.0"


# What update.sh says when the page asks for an update on top of a failed rollback (Akos' decision, 7 Dec).
REFUSED_AFTER_A_FAILED_ROLLBACK = "refused: the last update failed and was not rolled back cleanly"


def test_an_update_request_does_not_start_on_top_of_a_failed_rollback_and_the_record_stays(
    tmp_path: Path,
) -> None:
    """After a rollback that failed the database may be half-migrated, or empty (cut off during the restore).
    An update on top would take its pre-update dump of that state and, if it worked, write "updated" over the
    only sign that something went wrong. So a request for an update is refused: no dump, no checkout, nothing
    else. (Before, this was the test that such an update ran and replaced the record.)"""
    world = build_world(
        tmp_path,
        old=SWITCHED.format(name="old"),
        newest=SWITCHED.format(name="new")
        + 'cp "$TRAINING_RESULT_DIR/update-result" "$FAKE_STATE/result-seen-by-the-new-setup"\n',
    )
    world.box.switch("old-fails")
    world.box.switch("new-fails")
    assert world.update("v0.10.0").returncode == 1
    world.box.switch("old-fails", on=False)
    world.box.switch("new-fails", on=False)
    assert_result(world.box.state / "update-result", outcome="rollback_failed")
    record = (world.box.state / "update-result").read_text()
    dumps = sorted(p.name for p in world.box.backups.iterdir())
    world.box.clear_calls()
    reply = world.update("--from-request", request="update v0.10.0\n")
    assert reply.returncode == 1, reply.stdout
    assert reply.stdout == (
        f"{'update to v0.10.0:':<30} FAILED: {REFUSED_AFTER_A_FAILED_ROLLBACK}. Nothing was changed. "
        "Repair it by hand first: see \"If an update fails\" in ops/README.md\n"
    )
    assert world.calls() == []  # no dump, no setup of any release
    assert sorted(p.name for p in world.box.backups.iterdir()) == dumps
    assert world.head() == "v0.1.0"
    assert not (world.box.fake / "result-seen-by-the-new-setup").exists()
    assert (world.box.state / "update-result").read_text() == record
    log = (world.box.root / "update.log").read_text()
    assert "update request for v0.10.0 refused: the record says rollback_failed" in log
    # A check still runs, and leaves the record alone.
    check = world.update("--from-request", request="check\n")
    assert check.returncode == 0, check.stdout
    assert state_file(world.box.state / "update-check")["outcome"] == "ok"
    assert (world.box.state / "update-result").read_text() == record
    # A run by hand works as before, and its result replaces the record: that is how root clears it.
    by_hand = world.update("v0.10.0")
    assert by_hand.returncode == 0, by_hand.stdout
    assert_result(world.box.state / "update-result", outcome="updated", to="v0.10.0")
    assert world.head() == "v0.10.0"


def test_an_update_request_after_a_cut_off_update_is_refused_too(tmp_path: Path) -> None:
    # A cut-off update is recorded as rollback_failed with the step "none" (update.sh, note_cut_off): the same
    # rule.
    world = build_world(tmp_path)
    (world.box.state / "update-result").write_text(RUNNING)
    reply = world.update("--from-request", request="update v0.10.0\n")
    assert reply.returncode == 1
    assert CUT_OFF in reply.stdout
    assert REFUSED_AFTER_A_FAILED_ROLLBACK in reply.stdout
    assert world.calls() == []
    assert world.head() == "v0.1.0"
    assert_result(world.box.state / "update-result", outcome="rollback_failed", step="none", to="v0.10.0")


def test_an_update_request_after_a_plain_rollback_still_runs(tmp_path: Path) -> None:
    # rolled_back is not a problem: the old release runs and the database is as it was. The button works.
    world = build_world(tmp_path, newest=SWITCHED.format(name="new") + "true\n")
    world.box.switch("new-fails")
    assert world.update("v0.10.0").returncode == 1
    world.box.switch("new-fails", on=False)
    assert_result(world.box.state / "update-result", outcome="rolled_back", step="bootstrap")
    reply = world.update("--from-request", request="update v0.10.0\n")
    assert reply.returncode == 0, reply.stdout
    assert world.head() == "v0.10.0"
    assert_result(world.box.state / "update-result", outcome="updated", to="v0.10.0")


def test_a_run_by_hand_replaces_the_record_of_a_failed_rollback_so_root_can_clear_it(tmp_path: Path) -> None:
    world = world_after_a_failed_rollback(tmp_path)
    reply = world.update("v0.1.0")  # the release the code is on
    assert reply.returncode == 0
    assert "v0.1.0 is already running" in reply.stdout
    assert_result(world.box.state / "update-result", outcome="current", to="v0.1.0")


def test_an_update_request_that_is_refused_does_replace_a_plain_rollback(tmp_path: Path) -> None:
    # "rolled_back" is not a problem: the old release runs. A press of "Update" that is then refused (the
    # dump failed, say) is an answer the page must show, or the button seems to do nothing.
    world = world_after_a_rollback(tmp_path)
    world.box.switch("backup-fails")
    assert world.update("--from-request", request="update v0.10.0\n").returncode == 1
    assert_result(world.box.state / "update-result", outcome="refused", step="backup", to="v0.10.0")


def test_a_request_right_after_a_cut_off_update_cannot_wipe_what_was_just_recorded(tmp_path: Path) -> None:
    # The update was cut off after the checkout: the code is on the new release, half set up. The page may
    # still offer "Update to v0.10.0"; root's answer used to be "already running" (and before fix 7 of ops-1,
    # the problem was gone). Now the request is refused before anything else (Akos' decision, 7 Dec).
    world = build_world(tmp_path)
    git(world.code, "fetch", "-q", "--tags", "origin")
    git(world.code, "checkout", "-q", "v0.10.0")
    (world.box.state / "update-result").write_text(RUNNING)
    reply = world.update("--from-request", request="update v0.10.0\n")
    assert CUT_OFF in reply.stdout
    assert REFUSED_AFTER_A_FAILED_ROLLBACK in reply.stdout
    assert_result(world.box.state / "update-result", outcome="rollback_failed", step="none", to="v0.10.0")


# --- an update and a bootstrap run by hand ------------------------------------------------------------------

# What the real bootstrap.sh does first: it takes the bootstrap lock (the real take_lock), waiting for it.
TAKES_THE_BOOTSTRAP_LOCK = (
    'source "$TRAINING_REAL_LIB"\n'
    'take_lock bootstrap "$LOCK_WAIT" || exit 75\n'
    'echo "$version" >>"$FAKE_STATE/bootstrap-held-the-lock"\n'
)


def test_an_update_does_not_start_while_a_bootstrap_runs_and_changes_nothing(tmp_path: Path) -> None:
    # A bootstrap run by hand works in the same checkout, virtualenv and units. Before, the update checked the
    # new release out under it, the new release's bootstrap then waited for the lock until it was killed, the
    # update was rolled back, and the old release's bootstrap waited again: a failed rollback with nothing
    # wrong.
    world = build_world(tmp_path, old=TAKES_THE_BOOTSTRAP_LOCK, newest=TAKES_THE_BOOTSTRAP_LOCK)
    holder = hold_lock_file(world.box.locks / "trailden-bootstrap.lock")
    try:
        reply = world.update("--from-request", request="update v0.10.0\n")
        assert reply.returncode == 75, reply.stdout
        assert reply.stdout == "update: a bootstrap (ops/bootstrap.sh) is running, nothing done\n"
        assert world.calls() == []  # no dump, no setup, no rollback
        assert world.head() == "v0.1.0"  # and the checkout was not touched
        assert_result(
            world.box.state / "update-result", outcome="busy", step="lock", to="v0.10.0", restored="no"
        )
        assert not (world.box.app_state / "update-request").exists()
        by_hand = world.update("v0.10.0")
        assert by_hand.returncode == 75
        assert world.calls() == []
        assert world.head() == "v0.1.0"
        # A check changes nothing in the checkout: it does not need that lock.
        assert world.update("--check").returncode == 0
    finally:
        stop_holder(holder)


def test_the_bootstraps_an_update_starts_are_handed_the_bootstrap_lock_and_never_wait_for_it(
    tmp_path: Path,
) -> None:
    world = build_world(tmp_path, old=TAKES_THE_BOOTSTRAP_LOCK, newest=TAKES_THE_BOOTSTRAP_LOCK)
    reply = world.update("v0.10.0")
    assert reply.returncode == 0, reply.stdout
    assert (world.box.fake / "bootstrap-held-the-lock").read_text() == "v0.10.0\n"
    assert_result(world.box.state / "update-result", outcome="updated")
    # While it ran, the update itself held the lock: a bootstrap by hand would have waited.
    assert (world.box.locks / "trailden-bootstrap.lock").exists()


def test_the_old_releases_bootstrap_in_a_rollback_is_handed_the_lock_too(tmp_path: Path) -> None:
    bad = build_world(tmp_path, old=TAKES_THE_BOOTSTRAP_LOCK, newest=TAKES_THE_BOOTSTRAP_LOCK + "exit 1\n")
    assert bad.update("v0.10.0").returncode == 1
    assert (bad.box.fake / "bootstrap-held-the-lock").read_text().split() == ["v0.10.0", "v0.1.0"]
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="bootstrap")


def test_an_update_that_cannot_use_the_bootstrap_lock_is_refused_not_busy(tmp_path: Path) -> None:
    world = build_world(tmp_path)
    (world.box.locks / "trailden-bootstrap.lock").mkdir()  # it can't be opened as a lock file
    reply = world.update("--from-request", request="update v0.10.0\n")
    assert reply.returncode == 1
    assert "can't use the lock folder" in reply.stdout
    assert world.calls() == []
    assert_result(world.box.state / "update-result", outcome="refused", step="lock", to="v0.10.0")


# --- where it is allowed to run ---------------------------------------------------------------------------


def test_it_refuses_to_run_from_a_checkout_that_is_not_the_deployed_one(world: World) -> None:
    env = {key: value for key, value in world.env().items() if key != "TRAINING_CODE_DIR"}
    reply = subprocess.run(
        [str(OPS / "update.sh"), "--check"],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert reply.returncode == 2
    assert "this checkout isn't /opt/training/app" in reply.stdout


def test_it_refuses_a_code_folder_that_is_the_checkout_it_runs_from(world: World, tmp_path: Path) -> None:
    before = git(ROOT, "rev-parse", "HEAD")
    link = tmp_path / "link-to-the-real-repository"
    link.symlink_to(ROOT)
    for folder in (ROOT, link):
        reply = subprocess.run(
            [str(OPS / "update.sh"), "--check"],
            env=world.env(TRAINING_CODE_DIR=str(folder)),
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert reply.returncode == 2
        assert "TRAINING_CODE_DIR is the checkout this script runs from" in reply.stdout
    assert git(ROOT, "rev-parse", "HEAD") == before


def test_a_request_is_deleted_even_when_the_checkout_is_refused(world: World, tmp_path: Path) -> None:
    reply = world.update("--from-request", request="check\n", TRAINING_CODE_DIR=str(tmp_path / "nowhere"))
    assert reply.returncode == 2
    # Left behind, it would start the service again and again.
    assert not (world.box.app_state / "update-request").exists()


def test_a_folder_that_is_not_a_checkout_is_refused(world: World, tmp_path: Path) -> None:
    reply = world.update("--check", TRAINING_CODE_DIR=str(tmp_path / "nowhere"))
    assert reply.returncode == 2
    assert "isn't a git checkout" in reply.stdout


@pytest.mark.parametrize(
    "arguments", [[], ["--nope"], ["v1.2"], ["--check", "--check"], ["vx.y.z"], ["v1.2.3", "v1.2.4"]]
)
def test_the_usage_is_printed_for_anything_else(world: World, arguments: list[str]) -> None:
    reply = world.update(*arguments)
    assert reply.returncode == 2
    assert reply.stdout.startswith("Usage: ops/update.sh")


def test_replacing_the_script_while_it_runs_cannot_make_it_run_anything_else(tmp_path: Path) -> None:
    # The new release's setup appends a command to the very file that is running update.sh. Nothing may follow
    # main.
    bad = build_world(tmp_path)
    reply = bad.update("v0.10.0", FAKE_SELF=str(bad.copy / "ops" / "update.sh"))
    assert reply.returncode == 0, reply.stdout
    assert "MARKER-garbage-ran" in (bad.copy / "ops" / "update.sh").read_text()  # the file really was changed
    assert not (bad.box.fake / "garbage").exists()  # and none of it ran


def test_every_function_is_defined_before_main_runs_and_main_is_last() -> None:
    lines = [
        line
        for line in (OPS / "update.sh").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert lines[-1] == 'if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; exit $?; fi'


# --- the dump a rollback restores is the one this update took ---------------------------------------------


def test_the_rollback_restores_exactly_the_dump_backup_sh_reported_never_a_newer_file_in_the_folder(
    tmp_path: Path,
) -> None:
    bad = build_world(tmp_path, newest=FAILS_AFTER_MIGRATING)
    planted = bad.box.backups / "trailden-29991231T235959Z-pre-update.dump"
    planted.write_bytes(b"planted by someone who can write the folder: newer than every real dump")
    assert bad.update("v0.10.0").returncode == 1
    asked = (bad.box.fake / "restore-args").read_text().split()
    made = [p for p in bad.box.backups.iterdir() if p != planted]
    assert len(made) == 1
    assert asked == ["--yes", "--db-only", str(made[0])]
    assert planted.exists()  # and it is left alone


@pytest.mark.parametrize("how", ["backup-silent", "backup-name-bad"])
def test_an_update_whose_dump_cannot_be_named_does_not_start(tmp_path: Path, how: str) -> None:
    world = build_world(tmp_path)
    world.box.switch(how)
    reply = world.update("v0.10.0")
    assert reply.returncode == 1
    assert_result(world.box.state / "update-result", outcome="refused", step="backup", restored="no")
    assert world.head() == "v0.1.0"  # nothing was checked out
    assert ran(world) == ["backup"]


# --- an optional step does not decide an update -----------------------------------------------------------

ONLY_THE_TUNNEL = 'echo tunnel_package >"$TRAINING_BOOTSTRAP_WARNING_FILE"\nexit 3\n'


def test_a_bootstrap_that_only_failed_its_optional_steps_is_a_warning_not_a_rollback(tmp_path: Path) -> None:
    world = build_world(tmp_path, newest=ONLY_THE_TUNNEL)
    reply = world.update("--from-request", request="update v0.10.0\n")
    assert reply.returncode == 0, reply.stdout
    assert "a warning at 'tunnel_package'" in reply.stdout
    assert world.head() == "v0.10.0"  # the new release stays
    assert ran(world) == ["backup", "bootstrap"]  # no restore, no old bootstrap
    assert RESTART not in world.calls()
    assert_result(
        world.box.state / "update-result",
        outcome="updated_with_warning",
        step="tunnel_package",
        restored="no",
        **{"from": "v0.1.0", "to": "v0.10.0"},
    )


def test_a_recompute_that_could_not_be_queued_is_a_warning_not_a_rollback(tmp_path: Path) -> None:
    only_the_recompute = 'echo recompute >"$TRAINING_BOOTSTRAP_WARNING_FILE"\nexit 3\n'
    world = build_world(tmp_path, newest=only_the_recompute)
    reply = world.update("--from-request", request="update v0.10.0\n")
    assert reply.returncode == 0, reply.stdout
    assert "a warning at 'recompute'" in reply.stdout
    assert world.head() == "v0.10.0"  # the new release stays: the numbers wait, the app runs
    assert ran(world) == ["backup", "bootstrap"]  # no restore, no old bootstrap
    assert_result(world.box.state / "update-result", outcome="updated_with_warning", step="recompute",
                  restored="no")


def test_a_bootstrap_that_says_nothing_about_which_optional_step_gets_a_plain_word(tmp_path: Path) -> None:
    odd = "echo 'not a step; rm -rf /' >\"$TRAINING_BOOTSTRAP_WARNING_FILE\"\nexit 3\n"
    world = build_world(tmp_path, newest=odd)
    assert world.update("v0.10.0").returncode == 0
    assert_result(world.box.state / "update-result", outcome="updated_with_warning", step="bootstrap")


def test_any_other_failure_of_the_bootstrap_still_rolls_back(tmp_path: Path) -> None:
    for code in ("1", "2", "4", "75", "127"):
        (tmp_path / code).mkdir()
        world = build_world(tmp_path / code, newest=f"exit {code}\n")
        assert world.update("v0.10.0").returncode == 1, code
        assert world.head() == "v0.1.0", code
        assert_result(world.box.state / "update-result", outcome="rolled_back", step="bootstrap")


def test_the_old_releases_optional_failure_does_not_fail_the_rollback(tmp_path: Path) -> None:
    bad = build_world(tmp_path, old="[[ -e $FAKE_STATE/old-warns ]] && exit 3\n", newest="exit 1\n")
    bad.box.switch("old-warns")
    assert bad.update("v0.10.0").returncode == 1
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="bootstrap")
    assert bad.calls()[-2:] == [RESTART, HEALTH]


def test_the_web_app_reads_the_warning_outcome_in_words(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from trailden_web import statefiles
    from trailden_web.report import UpdateResult

    world = build_world(tmp_path, newest=ONLY_THE_TUNNEL)
    assert world.update("v0.10.0").returncode == 0
    got = statefiles.read_update_result(world.box.state / "update-result", now=datetime.now(UTC))
    assert isinstance(got, UpdateResult)
    assert (got.outcome, got.step) == ("updated_with_warning", "tunnel_package")


# --- a log that can't be written to never stops anything --------------------------------------------------


def test_a_full_log_does_not_stop_an_update_or_its_rollback(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest=FAILS_AFTER_MIGRATING)
    reply = bad.update("--from-request", request="update v0.10.0\n", TRAINING_UPDATE_LOG="/dev/full")
    assert reply.returncode == 1
    assert "rolled back to v0.1.0 (database restored)" in reply.stdout
    assert bad.head() == "v0.1.0"
    assert bad.migrations() == MIGRATIONS
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="bootstrap", restored="yes")


# The disk fills up DURING the update: the log could be written at the start (so it was chosen), and from some
# point on every write to it fails. The real restore.sh and bootstrap.sh run under "set -e" and print lines:
# if their output went straight into that file, the first line would end them, in the middle of the rollback.
THE_DISK_FILLS_UP = 'ln -sfn /dev/full "$TRAINING_UPDATE_LOG"\n'
PRINTS_LIKE_THE_REAL_ONE = 'set -e\necho "Setup:"\nset +e\n'


@pytest.mark.parametrize("which", ["restore", "bootstrap"])
def test_a_log_that_fills_up_during_the_update_cannot_end_a_script_of_the_rollback(
    tmp_path: Path, which: str
) -> None:
    old = PRINTS_LIKE_THE_REAL_ONE if which == "bootstrap" else ""
    bad = build_world(tmp_path, old=old, newest=THE_DISK_FILLS_UP + FAILS_AFTER_MIGRATING)
    if which == "restore":
        bad.box.switch("restore-prints")
    reply = bad.update("v0.10.0")
    assert reply.returncode == 1
    assert ran(bad) == ["backup", "bootstrap", "restore", "bootstrap"]  # the rollback ran to its end
    assert "rolled back to v0.1.0 (database restored)" in reply.stdout, reply.stdout
    assert bad.migrations() == MIGRATIONS
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="bootstrap", restored="yes")


def test_what_a_step_prints_still_reaches_the_log_and_its_exit_code_is_its_own(tmp_path: Path) -> None:
    script = f"""source {OPS / 'update.sh'}
UPDATE_LOG={tmp_path}/log
status=0; run_bounded 20 bash -c 'echo to-output; echo to-errors >&2; exit 7' || status=$?
echo "plain=$status"
status=0; run_bounded 1 bash -c 'echo started; sleep 30' || status=$?
echo "time-limit=$status"
status=0; run_bounded 1 bash -c 'trap "" TERM; echo deaf; sleep 30' || status=$?
echo "killed=$status"
status=0; run_bounded 20 bash -c 'for i in $(seq 30000); do echo "line $i"; done' || status=$?
echo "many=$status"
UPDATE_LOG=/dev/full
status=0; run_bounded 20 bash -c 'set -e; echo one; echo two; exit 3' || status=$?
echo "full=$status"
"""
    reply = subprocess.run(
        ["bash", "-c", script],
        env={**os.environ, "TRAINING_CONF_DIR": str(tmp_path), "TRAINING_KILL_AFTER": "1"},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    # 124 and 137 are what "timeout" says; update.sh tells a step that was cut off by exactly these.
    assert reply.stdout.split() == ["plain=7", "time-limit=124", "killed=137", "many=0", "full=3"], reply
    lines = (tmp_path / "log").read_text().splitlines()
    assert lines[:4] == ["to-output", "to-errors", "started", "deaf"]
    # The shell's own note about the step it had to kill is in the log too (it used to go to the screen).
    assert re.search(r"Killed +timeout --kill-after", lines[4]), lines[4]
    assert lines[5:] == [f"line {number}" for number in range(1, 30001)]
    assert reply.stderr == ""


def test_a_process_a_step_left_behind_does_not_hold_up_the_update_or_keep_its_lock(tmp_path: Path) -> None:
    # The setup starts something that goes on after it (a session of its own, so the time limit's kill
    # misses it) and that still has the setup's output open. The update must not wait for it, and when
    # update.sh has ended its lock must be free (whatever collects the output must not sit on it).
    leaves_one_behind = (
        "setsid --fork bash -c '"
        'for fd in /proc/self/fd/*; do fd=${fd##*/}; ((fd > 2)) && eval "exec $fd>&-"; done; '
        "exec sleep 47'\n"
    )
    world = build_world(tmp_path, newest=leaves_one_behind)
    started = time.monotonic()
    try:
        job = subprocess.Popen(
            [str(world.copy / "ops" / "update.sh"), "v0.10.0"],
            env=world.env(),
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        assert job.wait(timeout=40) == 0
        assert time.monotonic() - started < 20
        assert process_running(b"sleep\x0047")  # it is still there ...
        lock = world.box.locks / "trailden-update.lock"
        free = subprocess.run(["flock", "-n", str(lock), "true"], check=False)
        assert free.returncode == 0  # ... and the lock is free
        assert_result(world.box.state / "update-result", outcome="updated")
    finally:
        subprocess.run(["pkill", "-KILL", "-f", "^sleep 47$"], check=False)


# A step runs in a process group of its own ("timeout" makes one), so what a terminal sends to update.sh's
# group (Ctrl-C, Ctrl-\\, the hang-up of a dropped ssh) never reached restore.sh or bootstrap.sh: they ran to
# their end. Whatever collects their output sits in update.sh's group. If one of those signals ended it, the
# step's next printed line would end the step (a broken pipe), half-way through a setup or a restore.
PRINTS_AFTER_A_WHILE = (
    "sleep 2\n"
    "set -e\n"
    'echo "a line printed after the signal"\n'
    'echo done >"$FAKE_STATE/the-step-ran-to-its-end"\n'
)


def start_in_a_terminals_group(world: World, *args: str) -> subprocess.Popen[bytes]:
    """update.sh as the leader of a process group of its own, the way a shell starts it at a terminal."""
    return subprocess.Popen(
        [str(world.copy / "ops" / "update.sh"), *args],
        env=world.env(),
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def wait_for_call(world: World, start: str) -> None:
    for _ in range(300):
        if any(call.startswith(start) for call in world.calls()):
            return
        time.sleep(0.05)
    pytest.fail(f"{start} never ran")


@pytest.mark.parametrize("name", ["SIGINT", "SIGHUP", "SIGQUIT"])
def test_a_signal_from_the_terminal_does_not_end_the_step_that_is_running(tmp_path: Path, name: str) -> None:
    world = build_world(tmp_path, newest=PRINTS_AFTER_A_WHILE)
    job = start_in_a_terminals_group(world, "v0.10.0")
    try:
        wait_for_call(world, "bootstrap v0.10.0")
        os.killpg(job.pid, getattr(signal, name))  # update.sh's group: the step is not in it
        marker = world.box.fake / "the-step-ran-to-its-end"
        for _ in range(200):
            if marker.exists():
                break
            time.sleep(0.05)
        assert marker.exists(), "the setup was ended by its own next line of output"
        job.wait(timeout=30)
        if name == "SIGINT":
            # bash goes on after Ctrl-C when the command it waited for did not die of it: the update
            # ends well.
            assert job.returncode == 0
            assert_result(world.box.state / "update-result", outcome="updated")
    finally:
        if job.poll() is None:
            os.killpg(job.pid, signal.SIGKILL)
            job.wait()


def test_ctrl_c_during_the_restore_of_a_rollback_does_not_cut_the_restore_short(tmp_path: Path) -> None:
    bad = build_world(tmp_path, newest=FAILS_AFTER_MIGRATING)
    bad.box.switch("restore-prints")
    (bad.box.fake / "restore-takes").write_text("2")
    job = start_in_a_terminals_group(bad, "v0.10.0")
    try:
        wait_for_call(bad, "restore v0.1.0")
        os.killpg(job.pid, signal.SIGINT)
        assert job.wait(timeout=60) == 1
        assert ran(bad) == ["backup", "bootstrap", "restore", "bootstrap"]
        assert bad.migrations() == MIGRATIONS
        assert_result(
            bad.box.state / "update-result", outcome="rolled_back", step="bootstrap", restored="yes"
        )
    finally:
        if job.poll() is None:
            os.killpg(job.pid, signal.SIGKILL)
            job.wait()


def test_a_log_in_a_folder_that_is_not_there_does_not_stop_a_good_update_either(tmp_path: Path) -> None:
    world = build_world(tmp_path)
    reply = world.update("v0.10.0", TRAINING_UPDATE_LOG=str(tmp_path / "no" / "such" / "folder" / "log"))
    assert reply.returncode == 0, reply.stdout
    assert_result(world.box.state / "update-result", outcome="updated")


def test_the_log_function_never_fails_whatever_the_log_is(tmp_path: Path) -> None:
    script = (
        f"set -e; source {OPS / 'update.sh'}; UPDATE_LOG=/dev/full; log one; "
        f"UPDATE_LOG={tmp_path}/no/such/folder/log; log two; echo still-running"
    )
    reply = subprocess.run(
        ["bash", "-c", script],
        env={**os.environ, "TRAINING_CONF_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert reply.stdout == "still-running\n"


def test_rollback_does_not_end_the_script_early_whatever_fails_inside_it(tmp_path: Path) -> None:
    # Called the way run_update calls it, under set -e, with every command that could fail made to fail.
    script = f"""set -e
source {OPS / 'update.sh'}
UPDATE_LOG=/dev/full
FROM_REV=0000000000000000000000000000000000000000
in_code() {{ return 1; }}
write_result() {{ return 1; }}
rollback checkout || true
echo reached
"""
    reply = subprocess.run(
        ["bash", "-c", script],
        env={**os.environ, "TRAINING_CONF_DIR": str(tmp_path), "TRAINING_RESULT_DIR": str(tmp_path / "r")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert "reached" in reply.stdout
    assert "failed" in reply.stdout  # and it said so


# --- locks ------------------------------------------------------------------------------------------------


def test_an_update_that_cannot_use_its_lock_folder_says_so_and_is_not_called_busy(tmp_path: Path) -> None:
    world = build_world(tmp_path)
    broken = tmp_path / "not-a-folder"
    broken.write_text("a file where root's lock folder should be")
    hand = world.update("--check", TRAINING_LOCK_DIR=str(broken))
    assert hand.returncode == 1  # not 75: that means "busy", which is normal and means nothing is wrong
    assert "can't use the lock folder" in hand.stdout
    assert world.calls() == []
    request = world.update("--from-request", request="check\n", TRAINING_LOCK_DIR=str(broken))
    assert request.returncode == 1
    assert_result(world.box.state / "update-result", outcome="refused", step="lock", to="none")
    assert not (world.box.app_state / "update-request").exists()


def test_the_lock_folder_is_made_for_root_alone(world: World) -> None:
    folder = world.box.locks / "made-by-the-script"
    assert world.update("--check", TRAINING_LOCK_DIR=str(folder)).returncode == 0
    assert oct(folder.stat().st_mode & 0o777) == "0o700"


def test_the_restore_called_by_a_rollback_is_handed_the_update_lock_and_does_not_wait_for_it(
    tmp_path: Path,
) -> None:
    bad = build_world(tmp_path, newest=FAILS_AFTER_MIGRATING)
    bad.box.switch("restore-takes-the-lock")
    assert bad.update("v0.10.0").returncode == 1
    assert (bad.box.fake / "restore-held-the-lock").exists()
    assert_result(bad.box.state / "update-result", outcome="rolled_back", step="bootstrap", restored="yes")


def test_a_restore_that_is_not_handed_the_lock_waits_for_it_and_gives_up(world: World) -> None:
    holder = hold_lock_file(world.box.locks / "trailden-update.lock")
    try:
        script = f"source {OPS / 'lib.sh'}; take_lock update 1; echo status=$?"
        reply = subprocess.run(
            ["bash", "-c", script], env=world.env(), capture_output=True, text=True, check=False
        )
        assert reply.stdout == "status=75\n"
    finally:
        stop_holder(holder)


# --- the request: a pipe or a hang cannot stop root -------------------------------------------------------


def test_a_request_that_is_a_pipe_is_removed_without_waiting_for_anyone(world: World) -> None:
    pipe = world.box.app_state / "update-request"
    os.mkfifo(pipe)
    started = time.monotonic()
    reply = world.update("--from-request", TRAINING_READ_TIMEOUT="2")
    assert time.monotonic() - started < 15
    assert reply.returncode == 1
    assert not pipe.exists(follow_symlinks=False)
    assert_result(world.box.state / "update-result", outcome="bad_request", step="request")
    assert world.calls() == []


def test_a_request_read_that_hangs_is_given_up_on_after_the_time_limit(world: World, tmp_path: Path) -> None:
    # Whatever could make the read hang (a swap for a pipe between the check and the read, a slow disk): the
    # time limit ends it, and the request is dropped as unreadable.
    write_hang = world.box.bin / "python3"
    write_hang.write_text("#!/bin/bash\nsleep 30\n")
    write_hang.chmod(0o755)
    (world.box.app_state / "update-request").write_text("check\n")
    started = time.monotonic()
    reply = world.update("--from-request", TRAINING_READ_TIMEOUT="1")
    assert time.monotonic() - started < 15
    assert reply.returncode == 1
    assert not (world.box.app_state / "update-request").exists()
    assert_result(world.box.state / "update-result", outcome="bad_request", step="request")


@pytest.mark.parametrize(
    "content",
    [b"check\n" + b"x" * 100, b"check\x00\n", "checké\n".encode(), b"check\n\n", b"update v1.2.3\r\n"],
)
def test_a_request_that_is_too_big_has_a_nul_or_is_not_ascii_is_dropped(world: World, content: bytes) -> None:
    reply = world.update("--from-request", request=content)
    assert reply.returncode == 1
    assert_result(world.box.state / "update-result", outcome="bad_request", step="request")


def test_a_request_with_a_five_thousand_digit_release_is_not_a_request(world: World) -> None:
    reply = world.update("--from-request", request="update v" + "9" * 5000 + ".0.0\n")
    assert reply.returncode == 1
    assert_result(world.box.state / "update-result", outcome="bad_request", step="request")


def test_nothing_is_ever_written_into_the_app_users_folder_by_root(world: World) -> None:
    assert world.update("--check").returncode == 0
    assert world.update("v0.10.0").returncode == 0
    assert list(world.box.app_state.iterdir()) == []  # only the app user writes there (the request)


# --- a release tag that was moved -------------------------------------------------------------------------


def move_tag(world: World, tag: str) -> None:
    """Make the tag on GitHub (the made-up origin) point somewhere else, the way a forced push would."""
    git(world.work, "checkout", "-q", "main")
    (world.work / "MOVED").write_text("a different commit\n")
    git(world.work, "add", "-A")
    git(world.work, "commit", "-q", "-m", "moved")
    git(world.work, "tag", "-f", tag)
    git(world.work, "push", "-q", "-f", "origin", tag)


def test_a_check_that_meets_a_moved_tag_says_so_and_never_forces_it(world: World) -> None:
    assert world.update("--check").returncode == 0
    before = git(world.code, "rev-parse", "v0.2.0")
    move_tag(world, "v0.2.0")
    reply = world.update("--check")
    assert reply.returncode == 1
    assert "a release tag was moved on GitHub" in reply.stdout
    assert 'If a release tag was moved' in reply.stdout
    check = state_file(world.box.state / "update-check")
    assert (check["outcome"], check["step"]) == ("fetch_failed", "tag_moved")
    assert git(world.code, "rev-parse", "v0.2.0") == before  # the local tag was NOT overwritten
    assert (world.box.state / "update-available").read_text() == "v0.10.0\n"  # the last answer is kept


def test_a_plain_fetch_failure_is_not_called_a_moved_tag(world: World) -> None:
    git(world.code, "remote", "set-url", "origin", str(world.box.root / "nowhere.git"))
    assert world.update("--check").returncode == 1
    check = state_file(world.box.state / "update-check")
    assert (check["outcome"], check["step"]) == ("fetch_failed", "fetch")


def test_an_update_that_meets_a_moved_tag_is_refused_with_that_step(world: World) -> None:
    assert world.update("--check").returncode == 0  # the code folder knows v0.2.0 now
    move_tag(world, "v0.2.0")
    reply = world.update("v0.10.0")
    assert reply.returncode == 1
    assert_result(world.box.state / "update-result", outcome="refused", step="tag_moved", restored="no")
    assert world.head() == "v0.1.0"
    assert world.calls() == []  # no dump, no setup: nothing was started


def test_the_web_app_says_a_moved_tag_in_words(world: World) -> None:
    from datetime import UTC, datetime

    from trailden_web import statefiles
    from trailden_web.report import Stamped, Status, update_card

    assert world.update("--check").returncode == 0
    move_tag(world, "v0.2.0")
    assert world.update("--check").returncode == 1
    now = datetime.now(UTC)
    check = statefiles.read_update_check(world.box.state / "update-check", now=now)
    assert isinstance(check, Stamped)
    assert (check.outcome, check.step) == ("fetch_failed", "tag_moved")
    card = update_card(Status(version="0.1.2", release="v0.1.0", now=now, database_ok=True,
                              login_configured=True, update_check=check))
    assert "a release tag was moved on GitHub" in card.last_check


def test_bootstrap_makes_git_use_the_deploy_key_without_ever_asking_a_question(world: World) -> None:
    reply = subprocess.run(
        ["bash", "-c", f"source {OPS / 'bootstrap.sh'}; step_updates"],
        env=world.env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert reply.returncode == 0, reply.stdout + reply.stderr
    command = git(world.code, "config", "core.sshCommand").split()
    assert "BatchMode=yes" in command
    assert command[command.index("-o") + 1] == "IdentitiesOnly=yes"
    assert "StrictHostKeyChecking=yes" in command
