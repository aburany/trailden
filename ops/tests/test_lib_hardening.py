"""The helpers in lib.sh and the bootstrap steps that keep root away from what the app user can write.

Nothing here needs PostgreSQL or a git world: each test sources the real file and calls a real function.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import time
from pathlib import Path

import pytest
from ops_helpers import OPS, Sandbox, hold_lock_file, stop_holder, write_script

LIB = OPS / "lib.sh"
BOOTSTRAP = OPS / "bootstrap.sh"


@pytest.fixture
def box(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


def bash(box: Sandbox, script: str, source: Path = LIB, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", f"source {source}; {script}"],
        env=box.env(TRAINING_LOG=str(box.root / "bootstrap.log"), **env),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


# --- the folder root writes the status page's files into --------------------------------------------------


def test_the_result_folder_is_made_for_root_alone_to_write(box: Sandbox, tmp_path: Path) -> None:
    folder = tmp_path / "made" / "here"
    folder.parent.mkdir()
    reply = bash(box, "ensure_result_dir && echo ok", TRAINING_RESULT_DIR=str(folder))
    assert reply.stdout == "ok\n"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o755
    assert folder.stat().st_uid == os.getuid()


def test_a_result_folder_that_is_a_link_is_refused_and_nothing_is_written_through_it(
    box: Sandbox, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link = tmp_path / "state-link"
    link.symlink_to(elsewhere)
    reply = bash(box, 'write_state "$RESULT_DIR/x" a=b; echo status=$?', TRAINING_RESULT_DIR=str(link))
    assert reply.stdout == "status=1\n"
    assert list(elsewhere.iterdir()) == []


def test_a_result_folder_somebody_else_owns_is_refused(box: Sandbox, tmp_path: Path) -> None:
    folder = tmp_path / "somebody-elses"
    folder.mkdir()
    # What a folder owned by another user looks like to the check (a real chown needs root).
    write_script(
        box.bin / "stat",
        '#!/bin/bash\nif [[ "$*" == *"%u %a"* ]]; then echo "4242 755"; exit 0; fi\n'
        'exec /usr/bin/stat "$@"\n',
    )
    reply = bash(box, "ensure_result_dir; echo status=$?", TRAINING_RESULT_DIR=str(folder))
    assert reply.stdout == "status=1\n"


def test_a_folder_that_others_can_write_is_not_a_place_for_root_to_keep_things(
    box: Sandbox, tmp_path: Path
) -> None:
    folder = tmp_path / "shared"
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    reply = bash(
        box,
        f"own_folder '{folder}'; echo before=$?; chmod 777 '{folder}'; own_folder '{folder}'; echo after=$?",
    )
    assert reply.stdout.split() == ["before=0", "after=1"]


def test_a_result_folder_that_is_there_and_not_right_is_refused_as_it_is_never_repaired(
    box: Sandbox, tmp_path: Path
) -> None:
    # A folder others could write may hold what they put there (a link, here). Making its mode right and then
    # using it would trust all of that.
    folder = tmp_path / "open-to-all"
    folder.mkdir()
    folder.chmod(0o777)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("not root's to touch\n")
    (folder / "update-result").symlink_to(elsewhere)
    reply = bash(
        box,
        'ensure_result_dir; echo "folder=$?"; write_state "$RESULT_DIR/update-result" a=b; echo "write=$?"',
        TRAINING_RESULT_DIR=str(folder),
    )
    assert reply.stdout.split() == ["folder=1", "write=1"]
    assert stat.S_IMODE(folder.stat().st_mode) == 0o777  # looked at, not changed
    assert (folder / "update-result").is_symlink()
    assert elsewhere.read_text() == "not root's to touch\n"


def test_a_result_folder_that_is_right_is_used_as_it_is(box: Sandbox, tmp_path: Path) -> None:
    folder = tmp_path / "roots-own"
    folder.mkdir()
    folder.chmod(0o750)  # not what bootstrap makes (755), but root's own and closed to writers
    reply = bash(box, "ensure_result_dir; echo status=$?", TRAINING_RESULT_DIR=str(folder))
    assert reply.stdout == "status=0\n"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o750


def test_only_the_result_folder_itself_is_ever_made_never_the_folders_above_it(
    box: Sandbox, tmp_path: Path
) -> None:
    folder = tmp_path / "no" / "such" / "parent"
    reply = bash(box, "ensure_result_dir; echo status=$?", TRAINING_RESULT_DIR=str(folder))
    assert reply.stdout == "status=1\n"
    assert not (tmp_path / "no").exists()


def test_a_state_file_is_written_whole_and_replaces_what_was_there(box: Sandbox) -> None:
    reply = bash(box, 'write_state "$RESULT_DIR/thing" "time=now" "outcome=ok"; echo status=$?')
    assert reply.stdout == "status=0\n"
    target = box.state / "thing"
    assert target.read_text() == "time=now\noutcome=ok\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    # A name that is a folder is an error, never "moved into the folder".
    (box.state / "taken").mkdir()
    reply = bash(box, 'write_state "$RESULT_DIR/taken" "a=b"; echo status=$?')
    assert reply.stdout == "status=1\n"
    assert list((box.state / "taken").iterdir()) == []


# --- the bootstrap step that makes it, and clears out what older releases left in the app's folder --------


def test_the_state_step_makes_the_folder_and_removes_the_old_files_by_name(box: Sandbox) -> None:
    old = [
        "release",
        "update-available",
        "update-check",
        "update-result",
        "backup-result",
        "restore-test-result",
    ]
    for name in old:
        (box.app_state / name).write_text("left by an older release\n")
    (box.app_state / "update-request").write_text("check\n")  # the app's own file: never touched here
    (box.app_state / "garmin-token-cache").write_text("the app's own\n")
    reply = bash(box, "step_state", BOOTSTRAP)
    assert reply.returncode == 0, reply.stdout + reply.stderr
    assert "state folder" in reply.stdout
    assert sorted(p.name for p in box.app_state.iterdir()) == ["garmin-token-cache", "update-request"]
    assert box.state.is_dir()


def test_the_state_step_never_follows_a_link_or_enters_a_folder(box: Sandbox, tmp_path: Path) -> None:
    secret = tmp_path / "somebody-elses-file"
    secret.write_text("must survive\n")
    (box.app_state / "release").symlink_to(secret)
    (box.app_state / "update-result").mkdir()
    (box.app_state / "update-result" / "inside").write_text("a folder in the way\n")
    reply = bash(box, "step_state", BOOTSTRAP)
    assert reply.returncode == 0, reply.stdout + reply.stderr
    assert secret.read_text() == "must survive\n"
    assert not (box.app_state / "release").exists(follow_symlinks=False)
    assert (box.app_state / "update-result" / "inside").exists()  # a folder is left where it is


def test_the_state_step_fails_loudly_when_the_folder_cannot_be_trusted(box: Sandbox, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link = tmp_path / "link"
    link.symlink_to(elsewhere)
    reply = bash(box, "step_state", BOOTSTRAP, TRAINING_RESULT_DIR=str(link))
    assert reply.returncode == 1
    assert "state folder:" in reply.stdout
    assert "FAILED" in reply.stdout


def test_the_state_step_comes_before_the_release_step_writes_into_it() -> None:
    steps = re.search(r"^\s*for step in ([a-z_ ]+); do$", BOOTSTRAP.read_text(), re.MULTILINE)
    assert steps is not None
    names = steps.group(1).split()
    assert names.index("state") < names.index("release")


# --- locks ------------------------------------------------------------------------------------------------


def test_take_lock_tells_busy_from_unusable(box: Sandbox, tmp_path: Path) -> None:
    holder = hold_lock_file(box.locks / "trailden-db.lock")
    try:
        assert bash(box, "take_lock db 0; echo $?").stdout == "75\n"
        assert bash(box, "take_lock db 1; echo $?").stdout == "75\n"
    finally:
        stop_holder(holder)
    assert bash(box, "take_lock db 0; echo $?").stdout == "0\n"
    # The lock folder is a file, or a link: that is "can't use it" (1), never "somebody else has it" (75).
    plain = tmp_path / "a-file"
    plain.write_text("x")
    assert bash(box, "take_lock db 0; echo $?", TRAINING_LOCK_DIR=str(plain)).stdout == "1\n"
    link = tmp_path / "a-link"
    link.symlink_to(box.locks)
    assert bash(box, "take_lock db 0; echo $?", TRAINING_LOCK_DIR=str(link)).stdout == "1\n"
    # A lock file that is a folder cannot be opened.
    (box.locks / "trailden-odd.lock").mkdir()
    assert bash(box, "take_lock odd 0; echo $?").stdout == "1\n"


def test_the_lock_folder_is_created_when_it_is_missing_and_closed_to_everybody_else(
    box: Sandbox, tmp_path: Path
) -> None:
    folder = tmp_path / "run" / "trailden"
    folder.parent.mkdir()
    assert bash(box, "take_lock db 0; echo $?", TRAINING_LOCK_DIR=str(folder)).stdout == "0\n"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_a_lock_folder_that_is_there_and_not_right_is_refused_as_it_is_never_repaired(
    box: Sandbox, tmp_path: Path
) -> None:
    # The same for the locks: in a folder others could write, the lock file may be a link they planted, and
    # opening the lock would make, empty and chmod whatever it points at.
    folder = tmp_path / "open-to-all"
    folder.mkdir()
    folder.chmod(0o777)
    victim = tmp_path / "victim"
    victim.write_text("not root's to touch\n")
    victim.chmod(0o644)
    (folder / "trailden-db.lock").symlink_to(victim)
    reply = bash(box, "take_lock db 0; echo status=$?", TRAINING_LOCK_DIR=str(folder))
    assert reply.stdout == "status=1\n"  # can't be used: a failure, never "busy"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o777
    assert victim.read_text() == "not root's to touch\n"
    assert stat.S_IMODE(victim.stat().st_mode) == 0o644
    # The scripts say so in words.
    backup = box.run("backup.sh", TRAINING_LOCK_DIR=str(folder))
    assert backup.returncode == 1
    assert "can't use the lock folder" in backup.stdout


def test_a_lock_folder_that_is_right_is_used_as_it_is_and_two_scripts_can_make_it_at_once(
    box: Sandbox, tmp_path: Path
) -> None:
    folder = tmp_path / "roots-own"
    folder.mkdir()
    folder.chmod(0o755)  # others may look, nobody else may write: fine as it is (the lock files are 600)
    assert bash(box, "take_lock db 0; echo $?", TRAINING_LOCK_DIR=str(folder)).stdout == "0\n"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o755
    # After a boot /run is empty, and the timers may start two scripts in the same moment: both must get
    # the folder, whoever makes it.
    fresh = tmp_path / "fresh"
    script = f"source {LIB}; take_lock job$1 0; echo $?"
    jobs = [
        subprocess.Popen(
            ["bash", "-c", script, "_", str(number)],
            env=box.env(TRAINING_LOCK_DIR=str(fresh)),
            stdout=subprocess.PIPE,
            text=True,
        )
        for number in range(8)
    ]
    assert [job.communicate(timeout=30)[0] for job in jobs] == ["0\n"] * 8
    assert stat.S_IMODE(fresh.stat().st_mode) == 0o700


def test_a_lock_a_parent_holds_is_held_by_the_children_it_started(box: Sandbox) -> None:
    script = f"""take_lock update 0 || exit 3
bash -c 'source {LIB}; take_lock update 0; echo child=$?'
env -u TRAINING_LOCK_FD_UPDATE bash -c 'source {LIB}; take_lock update 0; echo stranger=$?'
"""
    assert bash(box, script).stdout.split() == ["child=0", "stranger=75"]


def test_a_variable_that_names_some_other_file_is_not_a_lock(box: Sandbox, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.write_text("")
    script = f"""exec 9>'{other}'
TRAINING_LOCK_FD_UPDATE=9 take_lock update 0; echo status=$?
"""
    assert bash(box, script).stdout == "status=0\n"  # it took the real lock itself, and did not trust fd 9
    # The same, with the real lock held elsewhere: an unrelated descriptor does not make the lock ours.
    holder = hold_lock_file(box.locks / "trailden-update.lock")
    try:
        assert bash(box, script).stdout == "status=75\n"
    finally:
        stop_holder(holder)


def test_lock_failure_words(box: Sandbox) -> None:
    busy = bash(box, 'lock_failure 75 "update: another update or check"; echo status=$?')
    assert busy.stdout == "update: another update or check is running, nothing done\nstatus=75\n"
    unusable = bash(box, "lock_failure 1 x; echo status=$?")
    assert "can't use the lock folder" in unusable.stdout
    assert unusable.stdout.endswith("status=1\n")


def test_the_scripts_that_take_locks_say_unusable_is_not_busy(box: Sandbox, tmp_path: Path) -> None:
    broken = tmp_path / "a-file"
    broken.write_text("x")
    for script, arguments in (
        ("backup.sh", []),
        ("restore-test.sh", []),
        ("restore.sh", ["--yes", "trailden-20261205T033112Z.dump"]),
    ):
        if script == "restore.sh":
            (box.backups / arguments[1]).write_bytes(b"x")
            record = box.state / "backups"
            record.write_text(
                f"{arguments[1]} 1 {hashlib.sha256(b'x').hexdigest()} nightly 2026-12-05T03:31:12Z\n"
            )
        reply = box.run(script, *arguments, TRAINING_LOCK_DIR=str(broken))
        if script == "restore.sh":
            assert reply.returncode == 1, (
                script,
                reply.stdout,
            )  # the file isn't a dump: refused before any lock
        else:
            assert reply.returncode == 1, (script, reply.stdout)
            assert "can't use the lock folder" in reply.stdout, script


# --- the unpacked folders an earlier import or inventory left --------------------------------------------


def test_name_leftovers_names_the_stamped_folders_with_the_scripts_name_and_deletes_nothing(
    box: Sandbox, tmp_path: Path
) -> None:
    unpacked = tmp_path / "unpacked"
    stamped = [unpacked / "20990101T000001Z", unpacked / "20990101T000000Z"]
    for folder in stamped:
        folder.mkdir(parents=True)
        (folder / "activities.csv").write_text("an export")
    (unpacked / ".partial-abc").mkdir()
    (unpacked / "notes").mkdir()
    (unpacked / "20990101T000002Z").write_text("a file, not a folder")
    (unpacked / "20990101T000003Z.inventory.txt").write_text("a report")
    keep = {"TRAINING_UNPACKED_DIR": str(unpacked)}
    before = sorted(path.name for path in unpacked.iterdir())
    for name in ("import", "inventory"):
        reply = bash(box, f"name_leftovers {name}; echo status=$?", **keep)
        assert reply.stdout.splitlines() == [
            f"{name}: unpacked folders left from an earlier run (it was stopped or killed, its ssh session "
            "dropped, or it had --keep): 2. They hold your exports.",
            f"Delete them when no import or inventory is running: rm -r {stamped[1]} {stamped[0]}",  # by name
            "status=0",
        ], reply.stdout
    assert sorted(path.name for path in unpacked.iterdir()) == before
    assert all((folder / "activities.csv").is_file() for folder in stamped)


def test_name_leftovers_says_nothing_when_none_are_left_or_the_folder_is_not_there(
    box: Sandbox, tmp_path: Path
) -> None:
    unpacked = tmp_path / "unpacked"
    keep = {"TRAINING_UNPACKED_DIR": str(unpacked)}
    assert bash(box, "name_leftovers inventory; echo status=$?", **keep).stdout == "status=0\n"  # no folder
    unpacked.mkdir()
    (unpacked / ".partial-abc").mkdir()
    (unpacked / "20990101T000003Z.inventory.json").write_text("{}")
    assert bash(box, "name_leftovers inventory; echo status=$?", **keep).stdout == "status=0\n"


# --- reading what the app user can write, as root ---------------------------------------------------------


def read(box: Sandbox, path: Path, limit: int = 64, **env: str) -> subprocess.CompletedProcess[str]:
    return bash(box, f"out=$(read_bounded '{path}' {limit}); echo status=$?; printf '%s' \"$out\"", **env)


def test_a_plain_small_text_file_is_read_exactly(box: Sandbox, tmp_path: Path) -> None:
    path = tmp_path / "request"
    path.write_bytes(b"update v1.2.3\n")
    assert read(box, path).stdout == "status=0\nupdate v1.2.3\nx"


@pytest.mark.parametrize(
    "content",
    [b"x" * 65, b"a\x00b", "café".encode(), b"\xff\xfe"],
)
def test_a_file_that_is_too_big_has_a_nul_or_is_not_text_is_refused(
    box: Sandbox, tmp_path: Path, content: bytes
) -> None:
    path = tmp_path / "request"
    path.write_bytes(content)
    assert read(box, path).stdout == "status=1\n"


def test_a_link_a_folder_a_missing_file_and_a_pipe_are_refused_without_waiting(
    box: Sandbox, tmp_path: Path
) -> None:
    real = tmp_path / "real"
    real.write_text("check\n")
    link = tmp_path / "link"
    link.symlink_to(real)
    folder = tmp_path / "folder"
    folder.mkdir()
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    started = time.monotonic()
    for path in (link, folder, tmp_path / "missing", pipe, Path("/dev/zero"), Path("/dev/null")):
        assert read(box, path).stdout == "status=1\n", path
    assert time.monotonic() - started < 10  # the pipe had no writer: opening it did not block


def test_a_read_that_hangs_is_cut_off_by_the_time_limit(box: Sandbox, tmp_path: Path) -> None:
    write_script(box.bin / "python3", "#!/bin/bash\nsleep 30\n")
    path = tmp_path / "request"
    path.write_text("check\n")
    started = time.monotonic()
    assert (
        read(box, path, TRAINING_READ_TIMEOUT="1").stdout == "status=124\n"
    )  # timeout's own "ran out of time"
    assert time.monotonic() - started < 10


def test_the_hash_of_a_dump_is_the_size_and_sha256_of_the_plain_file_and_nothing_else(
    box: Sandbox, tmp_path: Path
) -> None:
    path = tmp_path / "dump"
    path.write_bytes(b"made up " * 1000)
    digest = hashlib.sha256(b"made up " * 1000).hexdigest()
    assert bash(box, f"backup_fingerprint '{path}'").stdout == f"8000 {digest}\n"
    link = tmp_path / "link"
    link.symlink_to(path)
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    started = time.monotonic()
    for odd in (link, pipe, tmp_path / "missing", tmp_path):
        reply = bash(box, f"backup_fingerprint '{odd}'; echo status=$?")
        assert reply.stdout == "status=1\n", odd
    assert time.monotonic() - started < 10


def test_a_stream_is_passed_on_unchanged_and_root_notes_its_size_and_sha256(
    box: Sandbox, tmp_path: Path
) -> None:
    # backup.sh puts this between pg_dump and the app user's file: the hash is of the bytes as they went by.
    data = bytes(range(256)) * 9000  # more than one block, every byte value
    source = tmp_path / "in"
    source.write_bytes(data)
    note = tmp_path / "note"
    note.write_text("")
    copy = tmp_path / "out"
    reply = bash(box, f"backup_hash_stream '{note}' <'{source}' >'{copy}'; echo status=$?")
    assert reply.stdout == "status=0\n", reply.stderr
    assert copy.read_bytes() == data
    assert note.read_text() == f"{len(data)} {hashlib.sha256(data).hexdigest()}\n"
    # Nothing to read: an empty stream has a size and a hash too.
    reply = bash(box, f"backup_hash_stream '{note}' </dev/null >/dev/null; echo status=$?")
    assert (reply.stdout, note.read_text()) == ("status=0\n", f"0 {hashlib.sha256(b'').hexdigest()}\n")


def test_a_stream_whose_reader_went_away_is_a_failure_and_no_hash_is_noted(
    box: Sandbox, tmp_path: Path
) -> None:
    note = tmp_path / "note"
    note.write_text("")
    reply = bash(
        box,
        f"set -o pipefail; head -c 5000000 /dev/zero | backup_hash_stream '{note}' | head -c 10 >/dev/null;"
        " echo status=${PIPESTATUS[1]}",
    )
    assert reply.stdout == "status=1\n", reply.stdout + reply.stderr
    assert note.read_text() == ""
    assert "Traceback" not in reply.stderr


def test_hashing_is_bounded_in_time(box: Sandbox, tmp_path: Path) -> None:
    write_script(box.bin / "python3", "#!/bin/bash\nsleep 30\n")
    path = tmp_path / "dump"
    path.write_bytes(b"x")
    started = time.monotonic()
    reply = bash(box, f"backup_fingerprint '{path}'; echo status=$?", TRAINING_HASH_TIMEOUT="1")
    assert reply.stdout == "status=124\n" or reply.stdout == "status=137\n"
    assert time.monotonic() - started < 15


# --- the log ----------------------------------------------------------------------------------------------


def test_a_log_that_cannot_be_written_is_replaced_by_nothing(box: Sandbox, tmp_path: Path) -> None:
    assert bash(box, "choose_log /dev/full").stdout == "/dev/null"
    assert bash(box, f"choose_log '{tmp_path}/no/such/folder/log'").stdout == "/dev/null"
    good = tmp_path / "log"
    assert bash(box, f"choose_log '{good}'").stdout == str(good)
    assert stat.S_IMODE(good.stat().st_mode) == 0o600
    assert "log opened" in good.read_text()


# --- optional steps ---------------------------------------------------------------------------------------


def run_steps(box: Sandbox, failing: list[str], **env: str) -> subprocess.CompletedProcess[str]:
    """run_setup_steps with every step a stand-in that only says its name; the named ones fail."""
    names = [
        *("packages", "uv", "user", "state", "python", "database", "updates", "secret_key"),
        *("encryption_key", "app_config", "release", "migrate", "services", "timers", "health", "recompute"),
        *("tunnel_package", "tunnel"),
        "secrets",
    ]
    definitions = "; ".join(
        f"step_{name}() {{ echo ran:{name}; return {1 if name in failing else 0}; }}" for name in names
    )
    return bash(box, f"{definitions}; run_setup_steps && echo status=0 || echo status=$?", BOOTSTRAP, **env)


def test_when_every_step_works_the_setup_is_a_success(box: Sandbox) -> None:
    reply = run_steps(box, [])
    assert reply.stdout.endswith("ran:secrets\nstatus=0\n")


def test_a_core_step_that_fails_stops_the_setup_there(box: Sandbox) -> None:
    reply = run_steps(box, ["migrate"])
    assert reply.stdout.endswith(
        "bootstrap: stopped at 'migrate'. Paste these lines to Claude (and, if asked, the end of "
        f"{box.root / 'bootstrap.log'}).\nstatus=1\n"
    )
    assert "ran:services" not in reply.stdout


def test_a_failure_of_only_the_optional_steps_goes_on_to_the_end_and_says_3(box: Sandbox) -> None:
    warned = box.root / "warned"
    for failing in (["tunnel"], ["tunnel_package"], ["tunnel_package", "tunnel"], ["recompute"],
                    ["recompute", "tunnel"]):
        warned.unlink(missing_ok=True)
        reply = run_steps(box, failing, TRAINING_BOOTSTRAP_WARNING_FILE=str(warned))
        assert reply.stdout.endswith("ran:secrets\nstatus=3\n"), failing  # the last step still ran
        assert warned.read_text().split() == failing
        for name in failing:
            assert f"optional step '{name}' failed" in reply.stdout


def test_a_core_failure_wins_over_an_optional_one(box: Sandbox) -> None:
    reply = run_steps(box, ["tunnel_package", "secrets"])
    assert reply.stdout.endswith("status=1\n")


def test_the_optional_steps_are_exactly_the_recompute_and_the_tunnel_ones() -> None:
    text = BOOTSTRAP.read_text()
    assert "readonly OPTIONAL_STEPS=(recompute tunnel_package tunnel)" in text


# --- the recompute step -------------------------------------------------------------------------------------


def test_the_recompute_step_only_queues_jobs_through_manage_sh(box: Sandbox) -> None:
    # It saves a job per athlete for the worker and comes back: the work itself is the worker's. Like every
    # command but migrate, it runs as a unit with a name systemd makes up.
    reply = bash(box, "step_recompute && echo status=0 || echo status=$?", BOOTSTRAP)
    assert reply.stdout.endswith("status=0\n"), reply.stdout + reply.stderr
    assert re.match(r"recompute \(queued for the worker\):\s+ok\n", reply.stdout), reply.stdout
    runs = [call for call in box.calls() if call.startswith("systemd-run")]
    assert len(runs) == 1
    assert runs[0].endswith("/bin/trailden-web recompute --defer")
    assert "--unit" not in runs[0]


def test_a_recompute_that_cant_be_queued_fails_the_step_and_says_what_to_run(box: Sandbox) -> None:
    box.switch("migrate-fails")  # the stand-in for systemd-run then fails every command it is given
    reply = bash(box, "step_recompute && echo status=0 || echo status=$?", BOOTSTRAP)
    assert reply.stdout.endswith("status=1\n"), reply.stdout + reply.stderr
    assert "recompute:" in reply.stdout
    assert "FAILED: couldn't queue it" in reply.stdout
    assert "ops/manage.sh recompute --defer" in reply.stdout


def test_a_recompute_that_hangs_is_given_up_as_a_failed_optional_step(box: Sandbox) -> None:
    # Without its own limit, a hang would run into the bootstrap's time limit, and update.sh rolls back (and
    # restores the dump) after a bootstrap that was cut off. The step gives up first and fails: a warning.
    box.switch("recompute-hangs")  # the stand-in sleeps 30 s
    started = time.monotonic()
    reply = bash(box, "step_recompute && echo status=0 || echo status=$?", BOOTSTRAP,
                 TRAINING_RECOMPUTE_TIMEOUT="1")
    assert time.monotonic() - started < 15, "the step waited for the hanging command"
    assert reply.stdout.endswith("status=1\n"), reply.stdout + reply.stderr
    assert "FAILED: couldn't queue it" in reply.stdout


def test_only_one_bootstrap_runs_at_a_time(box: Sandbox) -> None:
    text = BOOTSTRAP.read_text()
    main = text[text.index("\nmain() {") :]
    assert main.index("--preflight") < main.index("take_lock bootstrap") < main.index("run_setup_steps")
    holder = hold_lock_file(box.locks / "trailden-bootstrap.lock")
    try:
        reply = bash(
            box,
            'take_lock bootstrap 0 || { lock_failure $? "bootstrap: another bootstrap"; exit $?; }',
            BOOTSTRAP,
        )
        assert reply.returncode == 75
        assert reply.stdout == "bootstrap: another bootstrap is running, nothing done\n"
    finally:
        stop_holder(holder)


def holds_lock(pid: int, lock: Path) -> bool:
    """Whether this process has the lock, only looked up: taking it for a moment, as ``flock -n`` does, makes
    the script under test say that an update is running."""
    for fd in Path(f"/proc/{pid}/fd").iterdir():
        if fd.resolve() == lock.resolve():
            return "FLOCK" in Path(f"/proc/{pid}/fdinfo/{fd.name}").read_text()
    return False


def test_the_bootstrap_lock_is_given_back_before_the_setup_waits_for_a_person(box: Sandbox) -> None:
    # The Garmin key prompt is the last step and may stay open for hours: nothing after it needs the lock.
    lock = box.locks / "trailden-bootstrap.lock"
    script = (
        f"source {BOOTSTRAP}; take_lock bootstrap 0 || exit 9; echo LOCKED; read -r _; "
        'step_secrets; echo "step=$?"'
    )
    job = subprocess.Popen(
        ["bash", "-c", script],
        env=box.env(TRAINING_LOG=str(box.root / "bootstrap.log")),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert job.stdout is not None
        assert job.stdin is not None
        assert job.stdout.readline() == "LOCKED\n"
        assert holds_lock(job.pid, lock)
        job.stdin.write("go on\n")  # not before the line above has looked
        job.stdin.flush()
        assert job.stdout.readline().startswith("Last step: the Garmin key.")  # it now waits for the key
        free = False
        for _ in range(50):
            if not holds_lock(job.pid, lock):
                free = True
                break
            time.sleep(0.1)
        assert free, "the lock is still held while the script waits at the prompt"
        job.stdin.write("\n")  # Enter alone: skipped on purpose
        job.stdin.close()
        rest = job.stdout.read()
        assert rest.endswith("step=0\n"), rest
        assert job.wait(timeout=20) == 0
    finally:
        if job.poll() is None:
            job.kill()
            job.wait()


def test_a_lock_that_was_handed_down_is_not_given_back_by_the_script_that_got_it(box: Sandbox) -> None:
    lock = box.locks / "trailden-bootstrap.lock"
    script = f"""take_lock bootstrap 0 || exit 3
bash -c 'source {LIB}; take_lock bootstrap 0 || exit 4; release_lock bootstrap
    flock -n "{lock}" true; echo free=$?'
flock -n "{lock}" true; echo "still held by the parent: $?"
release_lock bootstrap
flock -n "{lock}" true; echo "given back: $?"
"""
    assert bash(box, script).stdout.splitlines() == ["free=1", "still held by the parent: 1", "given back: 0"]


# --- the packages step only asks apt when something is missing --------------------------------------------


def fake_dpkg(box: Sandbox, missing: list[str]) -> None:
    write_script(
        box.bin / "dpkg-query",
        "#!/bin/bash\nfor missing in "
        + " ".join(missing or ["-"])
        + '; do [[ ${@: -1} == $missing ]] && { echo "unknown ok not-installed"; exit 0; }; done\n'
        'echo "install ok installed"\n',
    )
    write_script(
        box.bin / "apt-get",
        '#!/bin/bash\necho "apt-get $*" >>"$FAKE_STATE/calls"\n'
        "[[ -e $FAKE_STATE/apt-fails ]] && exit 100\nexit 0\n",
    )


def test_an_update_does_not_touch_apt_when_every_package_is_there(box: Sandbox) -> None:
    fake_dpkg(box, [])
    reply = bash(box, "step_packages", BOOTSTRAP)
    assert reply.returncode == 0, reply.stdout
    assert reply.stdout.split() == ["packages:", "ok"]
    assert box.calls() == []


def test_a_missing_package_is_installed_alone_after_an_apt_update(box: Sandbox) -> None:
    fake_dpkg(box, ["git"])
    reply = bash(box, "step_packages", BOOTSTRAP)
    assert reply.returncode == 0, reply.stdout
    calls = box.calls()
    assert calls[0] == "apt-get update -q"
    assert calls[1].startswith("apt-get install -y -q --no-install-recommends")
    assert calls[1].endswith(" git")
    assert "python3" not in calls[1]


def test_a_mirror_that_is_down_only_matters_when_a_package_is_missing(box: Sandbox) -> None:
    box.switch("apt-fails")
    fake_dpkg(box, [])
    assert bash(box, "step_packages", BOOTSTRAP).returncode == 0
    fake_dpkg(box, ["curl"])
    reply = bash(box, "step_packages", BOOTSTRAP)
    assert reply.returncode == 1
    assert "apt-get failed" in reply.stdout


# --- the preflight probes leave nothing behind ------------------------------------------------------------


def test_the_probes_leave_nothing_behind_and_a_stale_probe_does_not_matter(
    box: Sandbox, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / ".probe").mkdir()  # what an older run, killed half-way, left
    (data / ".probe").joinpath("junk").write_text("x")
    script = f"""probe_writable '{data}' && echo writable=0 || echo writable=1
probe_writable '{data}' && echo again=0 || echo again=1
probe_read_only '{data}' && echo read_only=0 || echo read_only=1; cleanup_probes"""
    reply = bash(box, script, BOOTSTRAP)
    assert reply.stdout.split() == [
        "writable=0",
        "again=0",
        "read_only=1",
    ]  # the folder is writable: not read-only
    assert sorted(p.name for p in data.iterdir()) == [".probe"]  # only the stale one, untouched
    assert (data / ".probe" / "junk").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_a_folder_the_app_cannot_write_is_found_out_without_a_trace(box: Sandbox, tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    inbox.chmod(0o555)
    try:
        script = (
            f"probe_read_only '{inbox}' && echo read_only=0 || echo read_only=1; "
            f"probe_writable '{inbox}' && echo writable=0 || echo writable=1"
        )
        reply = bash(box, script, BOOTSTRAP)
        assert reply.stdout.split() == ["read_only=0", "writable=1"]
        assert list(inbox.iterdir()) == []
    finally:
        inbox.chmod(0o755)


def test_a_killed_preflight_still_cleans_up(box: Sandbox, tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    # The probe was made and the shell was ended before it could remove it: the trap does.
    script = f"""trap cleanup_probes EXIT
probe=$(as_app mktemp -d '{data}/.probe.XXXXXX'); PROBES+=("$probe"); echo made
exit 0"""
    reply = bash(box, script, BOOTSTRAP)
    assert reply.stdout == "made\n"
    assert list(data.iterdir()) == []


def test_the_preflights_cleanup_ends_with_the_script_and_never_makes_it_carry_on(
    box: Sandbox, tmp_path: Path
) -> None:
    text = BOOTSTRAP.read_text()
    preflight = text[text.index("\npreflight() {") :]
    preflight = preflight[: preflight.index("\n}\n")]
    # EXIT only: a trap on INT or TERM that does not exit would make the bootstrap ignore Ctrl-C and the TERM
    # that update.sh sends a hung bootstrap.
    assert re.findall(r"^\s*trap (\S+) ([A-Z ]+)$", preflight, re.MULTILINE) == [("cleanup_probes", "EXIT")]
    data = tmp_path / "data"
    data.mkdir()
    script = f"""trap cleanup_probes EXIT
probe=$(as_app mktemp -d '{data}/.probe.XXXXXX'); PROBES+=("$probe")
kill -TERM $$
sleep 1
echo carried-on"""
    reply = bash(box, script, BOOTSTRAP)
    assert reply.returncode == -15 or reply.returncode == 143
    assert "carried-on" not in reply.stdout
    assert list(data.iterdir()) == []  # the trap still ran on the way out
