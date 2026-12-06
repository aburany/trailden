"""as_app (lib.sh): what a helper that root starts as the app user gets, and what it must never get.

The helpers run with the app's own user id, so the app could look at them (/proc/<pid>/fd,
/proc/<pid>/environ) and signal them. They must not carry root's lock descriptors or any other open file of
root's, root's environment or root's terminal. The user switch itself needs root: ``setpriv`` is a stand-in
here (it runs the command as whoever runs the test), everything around it is the real thing.
"""

from __future__ import annotations

import os
import pty
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest
from ops_helpers import OPS, Sandbox, write_script
from update_world import build_world

LIB = OPS / "lib.sh"

# Prints one line for every descriptor the helper has open: "<number> <what it points at>". The folder listing
# itself uses a descriptor for a moment; it is closed again when the line is printed ("gone").
LIST_FDS = (
    "import os\n"
    "for name in sorted(os.listdir('/proc/self/fd'), key=int):\n"
    "    try:\n"
    "        print(name, os.readlink('/proc/self/fd/' + name))\n"
    "    except OSError:\n"
    "        print(name, 'gone')\n"
)

# A stand-in for setpriv that writes down what it was started with: one line per open descriptor, in a file
# next to the stand-in (it is told nothing through the environment). Then it runs the command, like the usual
# stand-in.
RECORDING_SETPRIV = r"""#!/bin/bash
listing=$(for entry in /proc/$$/fd/*; do
    printf '%s %s\n' "${entry##*/}" "$(readlink "$entry" 2>/dev/null || echo gone)"
done)
printf '%s\n---\n' "$listing" >>"$(dirname "$0")/../fake/as-app-fds"
while [[ $1 != -- ]]; do shift; done
shift
export PGUSER=training
exec "$@"
"""


@pytest.fixture
def box(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


def bash(
    box: Sandbox, script: str, stdin: str | None = None, **env: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["bash", "-c", f"source {LIB}; {script}"],  # noqa: S607
        env=box.env(**env),
        input=stdin,
        stdin=subprocess.DEVNULL if stdin is None else None,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def open_files(listing: str) -> dict[int, str]:
    found: dict[int, str] = {}
    for line in listing.splitlines():
        number, _, target = line.partition(" ")
        found[int(number)] = target
    return found


# --- root's locks and open files stay with root ------------------------------------------------------------


def test_a_helper_started_as_the_app_user_has_none_of_roots_locks_or_other_open_files(
    box: Sandbox, tmp_path: Path
) -> None:
    other = tmp_path / "some-file-root-has-open"
    script = f"""take_lock db 0 || exit 3
take_lock update 0 || exit 3
exec 9>'{other}'
as_app python3 -I -c "$1"
echo "status=$?"
ls -l /proc/$$/fd | grep -c 'trailden-.*[.]lock'
"""
    reply = subprocess.run(  # noqa: S603
        ["bash", "-c", f"source {LIB}; {script}", "_", LIST_FDS],  # noqa: S607
        env=box.env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    lines = reply.stdout.splitlines()
    # Root's script itself still holds both locks.
    assert lines[-2:] == ["status=0", "2"], reply.stdout + reply.stderr
    helper = open_files("\n".join(lines[:-2]))
    assert "lock" not in " ".join(helper.values()), helper
    assert str(other) not in helper.values()
    # Nothing but its input, its output and its error output (the listing's own descriptor is gone again).
    extra = {number: target for number, target in helper.items() if number > 2 and target != "gone"}
    assert extra == {}


def test_a_lock_file_can_be_read_by_root_alone(box: Sandbox) -> None:
    # A helper's descriptor could be opened again through /proc/<pid>/fd by anybody with the helper's user id.
    # Opening it again checks the file's own mode: with 600 only root can.
    reply = bash(box, "umask 022; take_lock db 0; echo status=$?")
    assert reply.stdout == "status=0\n", reply.stderr
    assert stat.S_IMODE((box.locks / "trailden-db.lock").stat().st_mode) == 0o600


def test_a_lock_file_an_older_release_left_readable_is_closed_again(box: Sandbox) -> None:
    old = box.locks / "trailden-update.lock"
    old.write_text("")
    old.chmod(0o644)
    assert bash(box, "take_lock update 0; echo status=$?").stdout == "status=0\n"
    assert stat.S_IMODE(old.stat().st_mode) == 0o600


def recorded(box: Sandbox) -> list[str]:
    """What each call of the recording stand-in had open: one text block per call."""
    path = box.fake / "as-app-fds"
    assert path.exists(), "no helper was started as the app user"
    return [block for block in path.read_text().split("---\n") if block.strip()]


def test_no_helper_of_the_real_backup_script_carries_the_database_lock(box: Sandbox) -> None:
    # The real backup.sh, up to the point where pg_dump fails (there is no database here): it has taken the
    # database lock and started half a dozen helpers as the app user by then.
    write_script(box.bin / "setpriv", RECORDING_SETPRIV)
    reply = box.run("backup.sh")
    assert reply.returncode == 1, reply.stdout + reply.stderr
    assert "pg_dump didn't finish" in reply.stdout
    assert (box.locks / "trailden-db.lock").exists()  # the lock was taken
    calls = recorded(box)
    assert len(calls) >= 6, calls
    for call in calls:
        assert "trailden-" not in call, call
        assert ".lock" not in call, call


def test_no_helper_started_during_an_update_carries_the_update_lock(tmp_path: Path) -> None:
    world = build_world(tmp_path)
    write_script(world.box.bin / "setpriv", RECORDING_SETPRIV)
    reply = world.update("v0.10.0")
    assert reply.returncode == 0, reply.stdout + reply.stderr
    assert (world.box.locks / "trailden-update.lock").exists()
    calls = recorded(world.box)  # the reads of the list of applied migrations (psql as the app user)
    assert calls
    for call in calls:
        assert "trailden-" not in call, call
        assert ".lock" not in call, call


# --- root's environment, terminal and input stay with root -------------------------------------------------

# What the stand-in for setpriv adds by being a shell script (the real setpriv adds nothing), and the role
# name the stand-in sets in place of the peer login.
FROM_THE_STAND_IN = {"PWD", "SHLVL", "_", "OLDPWD", "PGUSER"}


def environment(listing: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in listing.splitlines() if "=" in line)


def test_a_helper_gets_a_clean_environment_with_a_path_and_its_own_home(box: Sandbox) -> None:
    script = "export ROOTS_OWN_VARIABLE=made-up-value; take_lock db 0 || exit 3; as_app env"
    # No keep-list: this is what a helper gets on the NAS.
    reply = bash(box, script, TRAINING_AS_APP_KEEP="")
    assert reply.returncode == 0, reply.stderr
    found = environment(reply.stdout)
    assert set(found) - FROM_THE_STAND_IN == {"PATH", "HOME"}, sorted(found)
    assert found["HOME"] == "/var/lib/training"
    assert found["PATH"] == box.env()["PATH"]  # the programs are found the way the script finds them
    assert "made-up-value" not in reply.stdout
    assert "TRAINING_" not in reply.stdout  # not even where the locks are, or which descriptor holds one


def test_a_call_adds_what_its_command_needs_and_the_tests_name_what_their_stand_ins_need(
    box: Sandbox,
) -> None:
    reply = bash(box, "as_app env ONLY_THIS_CALL=yes env", TRAINING_AS_APP_KEEP="")
    assert environment(reply.stdout)["ONLY_THIS_CALL"] == "yes"
    # as_app_pg is such a call: the PostgreSQL client gets the app's home.
    assert "as_app env HOME=" in LIB.read_text()
    keep = "FAKE_STATE NOT_SET_ANYWHERE not-a-name PATH"
    reply = bash(box, "export OTHER=made-up; as_app env", TRAINING_AS_APP_KEEP=keep)
    found = environment(reply.stdout)
    assert found["FAKE_STATE"] == str(box.fake)
    assert set(found) - FROM_THE_STAND_IN == {"PATH", "HOME", "FAKE_STATE"}


def test_a_helper_can_never_gain_privileges(box: Sandbox) -> None:
    # The stand-in drops only the user switch: --no-new-privs is done by the real setpriv.
    reply = bash(box, "as_app grep NoNewPrivs /proc/self/status")
    assert reply.stdout.split() == ["NoNewPrivs:", "1"], reply.stdout + reply.stderr
    # ... and only the helper gets it, not the script.
    assert bash(box, "grep NoNewPrivs /proc/self/status").stdout.split() == ["NoNewPrivs:", "0"]


def test_a_helper_runs_in_a_session_of_its_own(box: Sandbox) -> None:
    script = (
        'echo "script $(ps -o sid= -p $$)"; '
        "as_app python3 -I -c \"import os; print('helper', os.getsid(0), os.getpid())\""
    )
    reply = bash(box, script)
    script_line, helper_line = reply.stdout.splitlines()
    session, process = helper_line.split()[1:]
    assert session == process  # it leads a new session ...
    assert session != script_line.split()[1]  # ... which is not the script's


def on_a_terminal(box: Sandbox, script: str) -> str:
    """Run a script that has a controlling terminal (a pseudo terminal made here); what it printed."""
    pid, master = pty.fork()
    if pid == 0:  # pragma: no cover (the child)
        os.execve("/bin/bash", ["bash", "-c", f"source {LIB}; {script}"], box.env())  # noqa: S606
    output = b""
    while True:
        try:
            chunk = os.read(master, 4096)
        except OSError:
            break
        if not chunk:
            break
        output += chunk
    os.waitpid(pid, 0)
    os.close(master)
    return output.decode().replace("\r\n", "\n")


LOOK_FOR_THE_TERMINAL = (
    "import os\n"
    "try:\n"
    "    os.close(os.open('/dev/tty', os.O_RDWR))\n"
    "    print(who, 'can open the terminal')\n"
    "except OSError:\n"
    "    print(who, 'has no terminal')\n"
    "print(who, 'reads from', os.readlink('/proc/self/fd/0'))\n"
)


def test_a_helper_has_neither_roots_terminal_nor_roots_input(box: Sandbox, tmp_path: Path) -> None:
    program = tmp_path / "look.py"
    program.write_text(LOOK_FOR_THE_TERMINAL)
    script = (
        f"python3 -I -c \"who='script'; exec(open('{program}').read())\"; "
        f"as_app python3 -I -c \"who='helper'; exec(open('{program}').read())\""
    )
    lines = on_a_terminal(box, script).splitlines()
    assert lines[0] == "script can open the terminal", lines
    assert lines[1].startswith("script reads from /dev/pts/"), lines
    assert lines[2:] == ["helper has no terminal", "helper reads from /dev/null"], lines


def test_a_helper_reads_nothing_unless_the_call_says_so(box: Sandbox) -> None:
    assert bash(box, "as_app cat; echo status=$?", stdin="typed for root's script\n").stdout == "status=0\n"
    # The one helper that is fed through a pipe (the writer of the dump) asks for it by name.
    assert bash(box, "as_app_stdin cat", stdin="for the helper\n").stdout == "for the helper\n"
    assert "as_app_stdin " in (OPS / "backup.sh").read_text()


# --- a helper still ends with the script that started it ---------------------------------------------------
# A new session takes a helper out of the script's process group, so neither "timeout" (update.sh bounds every
# step with it and promises that what the step started is gone too) nor Ctrl-C would reach it any more. The
# helper is therefore told to die when the process that started it does (setpriv --pdeathsig).


def running(command: bytes) -> bool:
    return any(
        path.read_bytes().rstrip(b"\0") == command
        for path in Path("/proc").glob("[0-9]*/cmdline")
        if path.exists()
    )


def gone_soon(command: bytes) -> bool:
    for _ in range(50):
        if not running(command):
            return True
        time.sleep(0.1)
    return False


def test_a_helper_is_gone_when_a_time_limit_ends_the_script(box: Sandbox) -> None:
    script = f"source {LIB}; as_app sleep 301; echo CARRIED-ON"
    reply = subprocess.run(  # noqa: S603
        ["timeout", "--kill-after=5", "1", "bash", "-c", script],  # noqa: S607
        env=box.env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    try:
        assert reply.returncode == 124
        assert "CARRIED-ON" not in reply.stdout
        assert gone_soon(b"sleep\x00301")
    finally:
        subprocess.run(["pkill", "-u", str(os.getuid()), "-f", "^sleep 301$"], check=False)  # noqa: S603, S607


def test_ctrl_c_ends_the_script_and_the_helper(box: Sandbox) -> None:
    script = f"source {LIB}; as_app sleep 302; echo CARRIED-ON"
    job = subprocess.Popen(  # noqa: S603
        ["bash", "-c", script],  # noqa: S607
        env=box.env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,  # a foreground job of its own: the signal goes to this group only
    )
    try:
        for _ in range(100):
            if running(b"sleep\x00302"):
                break
            time.sleep(0.05)
        assert running(b"sleep\x00302")
        os.killpg(job.pid, signal.SIGINT)  # what the terminal does on Ctrl-C
        output, _ = job.communicate(timeout=20)
        assert job.returncode in (-signal.SIGINT, 130), job.returncode
        assert "CARRIED-ON" not in output
        assert gone_soon(b"sleep\x00302")
    finally:
        if job.poll() is None:
            os.killpg(job.pid, signal.SIGKILL)
        subprocess.run(["pkill", "-u", str(os.getuid()), "-f", "^sleep 302$"], check=False)  # noqa: S603, S607


def test_a_helper_that_was_killed_is_a_failure_with_its_signal_number(box: Sandbox) -> None:
    reply = bash(box, "as_app sh -c 'kill -9 $$'; echo status=$?")
    assert reply.stdout == "status=9\n"
    assert bash(box, "as_app sh -c 'exit 7'; echo status=$?").stdout == "status=7\n"
