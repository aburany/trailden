"""ops/inventory.sh: the inbox listing, the name checks, the sandbox it asks systemd for, and a real run of
the engine's inventory command through it (the program is real; systemd-run is a stand-in that runs it)."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
from ops_helpers import OPS, ROOT, Sandbox, hold_lock_file, stop_holder, write_script

from trailden_engine.testing import archives, cards

# systemd-run as a stand-in that runs the program after the options (every option is --name=value), so the
# real engine does the work, as the current user, without a sandbox: the options are only recorded.
SYSTEMD_RUN = """#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
[[ -e $FAKE_STATE/run-fails ]] && exit 3
while [[ $1 == --* ]]; do shift; done
exec "$@"
"""
MARKERS = ["Zorbald", "Quixley", "zorbald.quixley", "Pfeffernussville"]
# Review 1-4: A10/N4/N5 (review 2) and A14 (review 1). As the script writes them.
SANDBOX = (
    '--description="Trailden inventory of an export"', "--working-directory=/",
    "--property=InaccessiblePaths=-/run/postgresql", '--property=InaccessiblePaths=-"$APP_HOME"',
    '--property=InaccessiblePaths=-"$BACKUP_DIR"',
    '--property="RestrictAddressFamilies=~AF_UNIX AF_INET AF_INET6 AF_NETLINK AF_PACKET"',
    "--property=SystemCallFilter=@system-service", "--property=SystemCallArchitectures=native",
    "--property=ProtectKernelTunables=yes", "--property=ProtectKernelModules=yes",
    "--property=ProtectControlGroups=yes", "--property=RestrictNamespaces=yes",
    "--property=MemoryDenyWriteExecute=yes", "--property=RestrictSUIDSGID=yes",
    "--property=RestrictRealtime=yes",
    "--property=UMask=0027", "--property=MemorySwapMax=0", "--property=LimitCORE=0",
)


class Box:
    def __init__(self, root: Path) -> None:
        self.sandbox = Sandbox(root)
        self.inbox = root / "inbox"
        self.unpacked = root / "data" / "unpacked"
        self.inbox.mkdir()
        (root / "data").mkdir()
        write_script(self.sandbox.bin / "systemd-run", SYSTEMD_RUN)
        self.sandbox.extra_env.update({
            "TRAINING_INBOX_DIR": str(self.inbox),
            "TRAINING_UNPACKED_DIR": str(self.unpacked),
            "TRAINING_VENV": str(ROOT / ".venv"),
        })

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.sandbox.run("inventory.sh", *args)

    def calls(self) -> list[str]:
        return [line for line in self.sandbox.calls() if line.startswith("systemd-run")]

    def put(self, name: str, data: bytes = b"x" * 1500) -> Path:
        path = self.inbox / name
        path.write_bytes(data)
        return path


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


def test_the_script_is_there_and_is_root_only() -> None:
    text = (OPS / "inventory.sh").read_text()
    assert "require_root" in text
    for sandbox_line in ("--property=NoNewPrivileges=yes", "--property=ProtectSystem=strict",
                         '--property=ReadWritePaths="$UNPACKED_DIR"', '--property=ReadOnlyPaths="$INBOX_DIR"',
                         "--property=PrivateNetwork=yes", '--uid="$APP_UID" --gid="$APP_UID"',
                         '--property=MemoryMax="${memory_gb}G"', "--property=TasksMax=64", *SANDBOX):
        assert sandbox_line in text.replace("\\\n        ", " "), sandbox_line


# ------------------------------------------------------------------ the listing


def test_the_listing_has_a_part_without_names_and_a_part_with_a_warning(box: Box) -> None:
    box.put("export_Zorbald_Quixley.zip", b"z" * 2_600_000)
    box.put("small.ZIP", b"z" * 200)
    box.put("notes.Smith", b"x")
    (box.inbox / "folder_Pfeffernussville").mkdir()
    (box.inbox / "link.zip").symlink_to(box.inbox / "small.ZIP")
    result = box.run()
    assert result.returncode == 0, result.stderr
    safe, divider, names = result.stdout.partition("FILE NAMES BELOW")
    assert divider
    assert "FOR YOUR EYES ONLY, DO NOT PASTE" in divider + names
    for marker in MARKERS:
        assert marker not in safe
    lines = [" ".join(line.split()) for line in safe.splitlines() if line.strip().startswith("#")]
    # Sorted by name, and without a size: a card's would tell how long it was used.
    assert lines == ["#1 .zip", "#2 (other)", "#3 .zip"]
    assert "3 MB  export_Zorbald_Quixley.zip" in names
    assert "link.zip" not in names  # links and folders are not listed
    assert "folder_Pfeffernussville" not in names
    assert not box.calls()


def test_an_empty_inbox_says_so(box: Box) -> None:
    result = box.run()
    assert result.returncode == 0
    assert "inbox is empty" in result.stdout


def test_a_name_with_a_control_character_cannot_reach_the_terminal(box: Box) -> None:
    box.put("evil\x1b[31m.zip")
    names = box.run().stdout.partition("FILE NAMES BELOW")[2]
    assert "\x1b" not in names


# ------------------------------------------------------------------ what may be picked


@pytest.mark.parametrize("argument", [
    "../x.zip", "a/b.zip", "/etc/passwd", ".", "..", "", "--max-ratio", "-rf", "-x.zip",
    "missing.zip", "folder", "link.zip", "0", "5", "99999999999999999999", "name\nwith newline.zip",
    "Zorbald Quixley.zip",
])
def test_anything_but_a_plain_file_directly_in_the_inbox_is_refused(box: Box, argument: str) -> None:
    box.put("one.zip")
    (box.inbox / "folder").mkdir()
    (box.inbox / "link.zip").symlink_to(box.inbox / "one.zip")
    (box.inbox / "sub").mkdir()
    (box.inbox / "sub" / "deep.zip").write_bytes(b"x")
    result = box.run(argument)
    assert result.returncode == 2, (result.stdout, result.stderr)
    assert not box.calls()
    assert not box.unpacked.exists()
    assert "Zorbald" not in result.stdout + result.stderr  # a refusal never says what was typed


@pytest.mark.parametrize("flags", [
    ["--max-ratio"], ["--max-ratio", "abc"], ["--max-ratio", "0"], ["--max-ratio", "-5"],
    ["--max-ratio", "1000000000"], ["--max-total-gb", "1.5"], ["--unknown", "1"], ["--max-ratio", "5", "x"],
    ["--max-members", "5; rm -rf /"], ["--lenient-headers"],  # the flag is gone
    ["--memory-gb"], ["--memory-gb", "0"], ["--memory-gb", "1000"], ["--memory-gb", "abc"],
    ["--memory-gb", "-3"],
    ["--memory-gb", "2G"], ["--memory-gb", "3", "4"],
])
def test_a_limit_flag_must_be_a_whole_number(box: Box, flags: list[str]) -> None:
    box.put("one.zip")
    result = box.run("1", *flags)
    assert result.returncode == 2
    assert not box.calls()


def test_the_memory_flag_is_for_the_script_alone_and_defaults_to_three_gigabytes(box: Box) -> None:
    archives.build_strava_archive(box.inbox / "export.zip")
    assert box.run("1", "--max-ratio", "300").returncode == 0
    default = box.calls()[0]
    assert "--property=MemoryMax=3G" in default.split()
    assert "--property=TasksMax=64" in default.split()
    box.sandbox.clear_calls()
    shutil.rmtree(box.unpacked)  # the next run unpacks into a new folder anyway; keep the listing short
    assert box.run("1", "--memory-gb", "6", "--max-ratio", "300").returncode == 0
    call = box.calls()[0]
    assert "--property=MemoryMax=6G" in call.split()
    assert "--memory-gb" not in call.split("trailden-engine")[1]  # not passed on to the program
    assert call.endswith(" --max-ratio 300")


def test_no_selection_with_flags_only_is_a_usage_error(box: Box) -> None:
    box.put("one.zip")
    assert box.run("--max-ratio", "5").returncode == 2
    assert box.run("--help").returncode == 0


# ------------------------------------------------------------------ a real run


def make_archive(box: Box, name: str) -> None:
    archives.build_strava_archive(box.inbox / name)


def test_a_run_asks_for_the_sandbox_and_saves_the_report(box: Box) -> None:
    make_archive(box, "export_Zorbald_Quixley_zorbald.quixley.zip")
    box.put("a_first.zip", b"PK")  # so that the archive is #2 in the sorted list
    result = box.run("export_Zorbald_Quixley_zorbald.quixley.zip", "--max-ratio", "500")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr == ""
    call = box.calls()[0]
    for part in ("--uid=568", "--gid=568", "--unit=trailden-inventory", "--property=NoNewPrivileges=yes",
                 "--property=MemoryMax=3G", "--property=TasksMax=64",
                 "--property=ProtectSystem=strict", f"--property=ReadWritePaths={box.unpacked}",
                 f"--property=ReadOnlyPaths={box.inbox}", "--property=PrivateNetwork=yes",
                 "--property=PrivateTmp=yes", "--property=ProtectHome=yes", "--wait", "--pipe",
                 "--working-directory=/", "--property=InaccessiblePaths=-/run/postgresql",
                 "--property=InaccessiblePaths=-/var/lib/training",
                 f"--property=InaccessiblePaths=-{box.sandbox.backups}",
                 "--property=MemorySwapMax=0", "--property=LimitCORE=0", "--archive-from-stdin"):
        assert part in call.split(), part
    assert " --description=Trailden inventory of an export " in call  # fixed words: systemd logs this one
    # A deny list, not "none": systemd 255 refuses "none" for a unit started on the fly (NAS, 8 Dec).
    assert " --property=RestrictAddressFamilies=~AF_UNIX AF_INET AF_INET6 AF_NETLINK AF_PACKET " in call
    assert "RestrictAddressFamilies=none" not in call
    assert "export_Zorbald" not in call  # nor the ZIP's name, anywhere
    assert f"{box.inbox}/" not in call
    assert call.endswith(" --max-ratio 500")
    assert " --number 2 " in call
    runs = sorted(path for path in box.unpacked.iterdir() if re.fullmatch(r"\d{8}T\d{6}Z", path.name))
    assert len(runs) == 1
    stamp = runs[0]
    assert (stamp / "activities.csv").is_file()
    assert (box.unpacked / f"{stamp.name}.inventory.txt").read_text().startswith("TRAILDEN INVENTORY")
    assert json.loads((box.unpacked / f"{stamp.name}.inventory.json").read_text())["archive"]["number"] == 2
    assert "archive #2," in result.stdout
    assert f"{stamp}.inventory.txt" in result.stdout
    # The report and the lines around it never carry the archive's name or the person's values.
    for marker in [*MARKERS, "Gravelhawk", "mailzz"]:
        assert marker not in result.stdout, marker
    assert [path.name for path in box.unpacked.iterdir() if path.name.startswith(".")] == []


def test_a_card_as_windows_zips_it_is_described_without_a_marker(box: Box) -> None:
    """A ZIP of a folder "card" with everything on the ResMed card in it (ops/README.md)."""
    cards.build_card_archive(box.inbox / "card.zip", top="card/")
    result = box.run("1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "== ResMed card (the layout, no dates) ==" in result.stdout
    assert "BRP + PLD + SA2 + EVE + CSL: 5 folders" in result.stdout
    for marker in [*MARKERS, "Gravelhawk", "mailzz", "987650123", "20310715", "15-JUL"]:
        assert marker not in result.stdout, marker


def test_a_refusal_is_shown_in_fixed_words_and_leaves_nothing(box: Box) -> None:
    archives.HOSTILE["traversal"](box.inbox / "evil_Zorbald.zip")
    result = box.run("1")
    assert result.returncode == 2
    report = result.stdout.split("...\n", 1)[1].split("\n\n", 1)[0]  # what the program printed
    assert json.loads(report)["error"] == "path_traversal"
    assert "FAILED" in result.stdout
    assert "--max-total-gb" in result.stdout  # tells which flag raises a limit
    assert "Zorbald" not in result.stdout + result.stderr
    assert [path.name for path in box.unpacked.iterdir()] == []


# What systemd-run --wait returns when the unit did not end by itself (man 1 systemd-run, EXIT STATUS: "the
# return value will be propagated from the service"; for a unit that has no exit code of its own, systemd-run
# gives 1 when the unit failed because of the memory limit or RuntimeMaxSec, and 255 when its process was
# killed by a signal; measured with user units, systemd 255: review 1-4, systemd_probe.sh). Never 137. The
# program prints nothing when the kernel kills it; at the time limit it gets SIGTERM first and says
# "interrupted".
KILLED_AFTER_UNPACKING = """#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
while [[ $# -gt 0 ]]; do
    [[ $1 == --into ]] && mkdir -p "$2"
    shift
done
exit ${KILLED_STATUS:-1}
"""


@pytest.mark.parametrize("status", [1, 255])
def test_a_run_killed_after_unpacking_says_where_the_files_are_and_how_to_delete_them(
        box: Box, status: int) -> None:
    make_archive(box, "export_Zorbald.zip")
    write_script(box.sandbox.bin / "systemd-run", KILLED_AFTER_UNPACKING)
    result = box.sandbox.run("inventory.sh", "1", KILLED_STATUS=str(status))
    assert result.returncode == status
    [stamp] = [path for path in box.unpacked.iterdir() if re.fullmatch(r"\d{8}T\d{6}Z", path.name)]
    assert f"still in {stamp}: delete them when you are done: rm -r {stamp}" in result.stdout
    assert "--memory-gb 6" in result.stdout  # the way to give a run more memory
    # systemd-run never gives it. Without the folder: pytest numbers its own, such as .../pytest-1376/...
    assert "137" not in result.stdout.replace(str(stamp), "")
    assert "exit 1 with no lines from the program" in result.stdout
    assert "Exit 255: it was killed" in result.stdout
    assert "Zorbald" not in result.stdout + result.stderr


def test_a_refusal_before_anything_is_unpacked_has_no_files_to_delete(box: Box) -> None:
    archives.HOSTILE["traversal"](box.inbox / "evil.zip")
    result = box.run("1")
    assert result.returncode == 2
    assert "still in" not in result.stdout


def test_a_run_that_systemd_cannot_start_is_a_failure(box: Box) -> None:
    box.put("one.zip")
    box.sandbox.switch("run-fails")
    result = box.run("1")
    assert result.returncode == 3
    assert "FAILED" in result.stdout


def test_stale_partial_folders_are_cleaned_but_nothing_else(box: Box) -> None:
    make_archive(box, "export.zip")
    (box.unpacked / ".partial-abc123" / "tree").mkdir(parents=True)
    (box.unpacked / ".partial-abc123" / "tree" / "half.bin").write_bytes(b"x")
    keep = box.unpacked / "20260101T000000Z"
    keep.mkdir()
    (keep / "mine.txt").write_text("an earlier run")
    (box.unpacked / ".hidden-other").mkdir()
    assert box.run("1").returncode == 0
    names = sorted(path.name for path in box.unpacked.iterdir())
    assert ".partial-abc123" not in names
    assert ".hidden-other" in names
    assert "20260101T000000Z" in names
    assert (keep / "mine.txt").read_text() == "an earlier run"


def test_one_inventory_at_a_time(box: Box) -> None:
    make_archive(box, "export.zip")
    holder = hold_lock_file(box.sandbox.locks / "trailden-inventory.lock")
    try:
        result = box.run("1")
    finally:
        stop_holder(holder)
    assert result.returncode == 75
    assert not box.calls()
    box.sandbox.switch("active-trailden-inventory.service")  # a unit left running by a closed terminal
    result = box.run("1")
    assert result.returncode == 75
    assert not box.calls()


# The stand-in above runs the program with this script's standard input, as systemd-run --pipe does ("standard
# input, output, and error of the transient service are inherited from the systemd-run command itself", man 1
# systemd-run). Here it also keeps what the program read there.
RECORDS_STDIN = """#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
while [[ $1 == --* ]]; do shift; done
tee "$FAKE_STATE/stdin" | "$@"
"""


def test_the_engine_gets_the_path_on_standard_input_and_never_on_a_command_line(box: Box) -> None:
    """Review 1-4, A10/N5: systemd wrote the unit's command line, with the ZIP's name in it, to the
    journal."""
    make_archive(box, "export_Zorbald zorbald.quixley.zip")
    write_script(box.sandbox.bin / "systemd-run", RECORDS_STDIN)
    result = box.run("1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "archive #1," in result.stdout  # the right archive was described
    given = (box.sandbox.fake / "stdin").read_bytes()
    assert given == os.fsencode(box.inbox / "export_Zorbald zorbald.quixley.zip")  # exactly, no newline
    for marker in ("Zorbald", "quixley", f"{box.inbox}/"):  # the inbox folder itself is a sandbox line
        assert marker not in box.calls()[0], marker
        assert marker not in result.stdout + result.stderr, marker


# ------------------------------------------------------------------ a dropped ssh session (final check 3, S3)

# A stand-in for systemd-run whose unpacking is slow, as in test_import_script.py: the unit runs in a
# session of its own, so it goes on when systemd-run itself is ended by the hang-up. Only the script's own
# "systemctl stop" ends it (the sandbox's systemctl stops a unit by the pid noted here). It makes the folder
# it was given (--into) and touches "unpacking" in $FAKE_STATE once the unit is running.
SLOW_UNPACK_UNIT = r"""#!/bin/bash
# Without this, bash goes on when Ctrl-C comes just as one of the short sleeps below ends by itself.
trap 'trap - INT; kill -INT $$' INT
echo "systemd-run $*" >>"$FAKE_STATE/calls"
unit="" into="" previous=""
for word in "$@"; do
    [[ $word == --unit=* ]] && unit=${word#--unit=}
    [[ $previous == --into ]] && into=$word
    previous=$word
done
record=$FAKE_STATE/unit-$unit.service
setsid --fork bash -c \
    'echo $$ >"$1.pid"; mkdir -p "$2"; touch "$2/partly-unpacked" "$3/unpacking"; exec sleep 30' \
    _ "$record" "$into" "$FAKE_STATE"
until [[ -s $record.pid ]]; do sleep 0.02; done
while [[ -s $record.pid ]] && kill -0 "$(<"$record.pid")" 2>/dev/null; do sleep 0.05; done
exit 1
"""


def stop_the_run(box: Box, args: list[str], ready: Path, sig: signal.Signals, *,
                 terminal_gone: bool = False) -> tuple[int, str]:
    """inventory.sh ARGS until the file READY is there, then SIG to its whole process group, as the terminal
    sends it. With ``terminal_gone`` its output is a terminal (a pty) that is hung up before the signal: every
    print after that fails (EIO), as after a dropped ssh session. Returns the exit code and what it printed.
    (The same helper as test_import_script.py's, for this script.)"""
    command = [str(OPS / "inventory.sh"), *args]
    said = b""
    if terminal_gone:
        master, slave = os.openpty()
        process = subprocess.Popen(command, env=box.sandbox.env(), stdin=subprocess.DEVNULL, stdout=slave,  # noqa: S603
                                   stderr=slave, start_new_session=True)
        os.close(slave)
        os.set_blocking(master, False)
    else:
        process = subprocess.Popen(command, env=box.sandbox.env(), stdout=subprocess.PIPE,  # noqa: S603
                                   stderr=subprocess.PIPE, start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while not ready.exists():
            assert time.monotonic() < deadline, "the moment never came"
            assert process.poll() is None, said
            if terminal_gone:
                with contextlib.suppress(BlockingIOError):
                    said += os.read(master, 65536)  # keep the terminal's buffer from filling up
            time.sleep(0.05)
        if terminal_gone:
            os.close(master)  # the terminal goes away first
            os.killpg(process.pid, sig)
            process.wait(timeout=30)
        else:
            os.killpg(process.pid, sig)
            out, _ = process.communicate(timeout=30)
            said = out
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    return process.returncode, said.decode()


def stop_left_units(box: Box) -> None:
    """A unit of the slow stand-in that is still running (an old script would leave it): stopped, so that no
    test leaves one."""
    for record in box.sandbox.fake.glob("unit-*.pid"):
        with contextlib.suppress(ValueError, ProcessLookupError):
            os.killpg(int(record.read_text()), signal.SIGKILL)


def stamps(box: Box) -> list[Path]:
    if not box.unpacked.exists():
        return []
    return sorted(p for p in box.unpacked.iterdir() if re.fullmatch(r"\d{8}T\d{6}Z", p.name))


def hang_up_during_the_unpacking(box: Box, *, terminal_gone: bool = False) -> tuple[int, str]:
    box.put("one.zip")
    write_script(box.sandbox.bin / "systemd-run", SLOW_UNPACK_UNIT)
    try:
        return stop_the_run(box, ["1"], box.sandbox.fake / "unpacking", signal.SIGHUP,
                            terminal_gone=terminal_gone)
    finally:
        stop_left_units(box)


def test_a_hang_up_during_the_unpacking_stops_its_unit_and_ends_with_129(box: Box) -> None:
    """Final check 3, S3: a dropped ssh session (HUP) is a stop like Ctrl-C: the unit (it would go on) is
    stopped. The unpacked folder stays, as after Ctrl-C, and the script says so. Exit 129."""
    code, out = hang_up_during_the_unpacking(box)
    assert code == 129, out
    assert "systemctl stop trailden-inventory.service" in box.sandbox.calls()
    assert not list(box.sandbox.fake.glob("unit-*.pid"))  # the unit was stopped
    [stamp] = stamps(box)
    assert (stamp / "partly-unpacked").is_file()  # kept: inventory keeps its files on purpose
    assert "inventory: stopped." in out
    assert f"still in {stamp}: delete them when you are done: rm -r {stamp}" in out
    assert "FAILED" not in out  # no report of a failed run: it was stopped


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_ctrl_c_and_terminate_stop_the_unit_too(box: Box, sig: signal.Signals) -> None:
    """What a hang-up does after it (the unit is stopped) is what these two have always done."""
    box.put("one.zip")
    write_script(box.sandbox.bin / "systemd-run", SLOW_UNPACK_UNIT)
    try:
        code, out = stop_the_run(box, ["1"], box.sandbox.fake / "unpacking", sig)
    finally:
        stop_left_units(box)
    assert code != 0, out
    assert "systemctl stop trailden-inventory.service" in box.sandbox.calls()
    assert not list(box.sandbox.fake.glob("unit-*.pid"))
    [stamp] = stamps(box)
    assert f"rm -r {stamp}" in out


def test_a_hang_up_on_a_terminal_that_is_gone_still_stops_the_unit(box: Box) -> None:
    """After a dropped ssh session a print to the terminal fails (EIO). The stop must still stop the unit and
    must not turn into a failure of its own (exit 129, not 1)."""
    code, said = hang_up_during_the_unpacking(box, terminal_gone=True)
    assert code == 129, said
    assert "systemctl stop trailden-inventory.service" in box.sandbox.calls()
    assert not list(box.sandbox.fake.glob("unit-*.pid"))
    assert len(stamps(box)) == 1  # the folder stays


def test_a_second_hang_up_does_not_cut_the_stop_short(box: Box) -> None:
    """The handler ignores further signals: a run that is hung up twice still stops the unit and says where
    the files are."""
    box.put("one.zip")
    write_script(box.sandbox.bin / "systemd-run", SLOW_UNPACK_UNIT)
    # A systemctl that is slow to stop, so that the second signal arrives while the handler works.
    real = box.sandbox.bin / "systemctl"
    slow = box.sandbox.bin / "systemctl-real"
    real.rename(slow)
    write_script(real, "#!/bin/bash\n"
                       '[[ $1 == stop ]] && touch "$FAKE_STATE/stopping" && sleep 1\n'
                       f'exec {slow} "$@"\n')
    command = [str(OPS / "inventory.sh"), "1"]
    process = subprocess.Popen(command, env=box.sandbox.env(), stdout=subprocess.PIPE,  # noqa: S603
                               stderr=subprocess.PIPE, start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while not (box.sandbox.fake / "unpacking").exists():
            assert time.monotonic() < deadline
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGHUP)
        while not (box.sandbox.fake / "stopping").exists():
            assert time.monotonic() < deadline
            time.sleep(0.02)
        os.killpg(process.pid, signal.SIGHUP)
        os.killpg(process.pid, signal.SIGTERM)
        out, _ = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        stop_left_units(box)
    assert process.returncode == 129, out
    assert not list(box.sandbox.fake.glob("unit-*.pid"))
    [stamp] = stamps(box)
    assert f"rm -r {stamp}" in out.decode()


# ------------------------------------------------------------------ what an earlier run left is named

NAMED = ("inventory: unpacked folders left from an earlier run (it was stopped or killed, its ssh session "
         "dropped, or it had --keep): {count}. They hold your exports.")


def test_folders_an_earlier_run_left_are_named_at_the_next_run_and_kept(box: Box) -> None:
    """Holding the lock, with no inventory or import unit running, the next run names the stamped folders an
    earlier run left (how many, and one line that deletes them) before it unpacks, and deletes none."""
    make_archive(box, "export.zip")
    left = [box.unpacked / "20990101T000000Z", box.unpacked / "20990101T000001Z"]
    for folder in left:
        folder.mkdir(parents=True)
        (folder / "activities.csv").write_text("an earlier run's export")
    (box.unpacked / "notes").mkdir()  # not a stamp: never named, never touched
    result = box.run("1")
    assert result.returncode == 0, result.stdout
    out = result.stdout
    assert NAMED.format(count=2) in out
    assert f"Delete them when no import or inventory is running: rm -r {left[0]} {left[1]}" in out
    assert out.index("unpacked folders left") < out.index("Unpacking and describing")
    assert all((folder / "activities.csv").is_file() for folder in left)
    assert "notes" not in out.split("rm -r", 1)[1].split("Unpacking", 1)[0]
    assert "inventory:" in out.split("\n", 1)[0]
    # Not while an inventory unit still runs (exit 75 first), and not when none is left.
    box.sandbox.switch("active-trailden-inventory.service")
    busy = box.run("1")
    assert busy.returncode == 75
    assert "unpacked folders left" not in busy.stdout
    box.sandbox.switch("active-trailden-inventory.service", False)
    shutil.rmtree(box.unpacked)
    assert "unpacked folders left" not in box.run("1").stdout


def test_what_a_hung_up_inventory_left_is_named_by_the_next_inventory_and_the_next_import(box: Box) -> None:
    """Nobody may read the message after a hang-up: the next run of either script names the folder at its
    start (and never deletes it)."""
    code, out = hang_up_during_the_unpacking(box, terminal_gone=True)
    assert code == 129, out
    [stamp] = stamps(box)
    # A next inventory (its unpacking fails at once, so that nothing else changes).
    write_script(box.sandbox.bin / "systemd-run", SYSTEMD_RUN)
    box.sandbox.switch("run-fails")
    again = box.run("1")
    assert again.returncode == 3
    assert NAMED.format(count=1) in again.stdout
    assert f"rm -r {stamp}" in again.stdout
    assert stamp.is_dir()
    # A next import.
    box.sandbox.clear_calls()
    imported = box.sandbox.run("import.sh", "strava", "1", "--dry-run")
    assert imported.returncode != 0
    assert ("import: unpacked folders left from an earlier run (it was stopped or killed, its ssh session "
            "dropped, or it had --keep): 1. They hold your exports.") in imported.stdout
    assert f"Delete them when no import or inventory is running: rm -r {stamp}" in imported.stdout
    assert stamp.is_dir()
