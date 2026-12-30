"""Shared by the tests that run the maintenance scripts (backup, restore, restore test, update).

A ``Sandbox`` is a set of temporary folders plus stand-ins on the PATH for the programs that need root or a
real system (``runuser``, ``setpriv``, ``systemctl``, ``systemd-run``, ``curl``). The scripts are the real
ones: only where they call a program that can't run here is a stand-in used, and every stand-in records its
calls in ``$FAKE_STATE/calls``.

``PrivateCluster`` is a throwaway PostgreSQL 16 with a superuser called ``postgres`` and a plain role
``training`` that owns the ``training`` database, filled by the app's own ``migrate``. It listens on a unix
socket in a short path and on no network port.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

OPS = Path(__file__).resolve().parents[1]
ROOT = OPS.parent
PG_BIN = Path("/usr/lib/postgresql/16/bin")

# Neither of these needs a real user: the command just runs as whoever runs the test. What they do stand in
# for is the database login: a PostgreSQL client started as the postgres user connects as the role
# "postgres" (the superuser), one started as the app user connects as the role "training" (peer login on the
# real machine), so PGUSER says which.
RUNUSER = """#!/bin/bash
echo "runuser $*" >>"$FAKE_STATE/calls-runuser"
while [[ $1 != -- ]]; do shift; done
shift
export PGUSER=postgres
exec "$@"
"""
# setpriv: only the switch to the app user needs root, so those three options are dropped. Every other option
# (no new privileges, the signal a helper gets when the script that started it dies) is left to the real
# setpriv, so the tests see what the NAS would.
SETPRIV = """#!/bin/bash
options=()
while [[ $1 != -- ]]; do
    case $1 in --reuid=* | --regid=* | --clear-groups) ;; *) options+=("$1") ;; esac
    shift
done
export PGUSER=training
exec /usr/bin/setpriv "${options[@]}" "$@"
"""
# Records every call. Files in $FAKE_STATE are the switches:
#   active-<unit>   the unit runs (start and restart make it so, stop removes it)
#   stop-fails      "stop" fails        start-fails   "start" fails
#   unit-<unit>.pid a transient unit that SYSTEMD_RUN_UNITS started, and its main process
# What it copies from systemctl(1) for a transient unit: "stop" ends the unit's processes and comes back only
# when they are gone (without --no-block systemctl waits for the job); it "will fail if the unit does not
# exist", and a transient unit exists only while it runs; "show -p ActiveState --value" says active while it
# runs and inactive when there is no such unit (the web app's status code notes the same: checked on the dev
# machine).
SYSTEMCTL = r"""#!/bin/bash
echo "systemctl $*" >>"$FAKE_STATE/calls"
transient() { [[ $1 == trailden-migrate.service || $1 == run-* ]]; }
running() { [[ -s $FAKE_STATE/unit-$1.pid ]] && kill -0 "$(<"$FAKE_STATE/unit-$1.pid")" 2>/dev/null; }
status=0
case "$1" in
    is-active) [[ -e $FAKE_STATE/active-${@: -1} ]]; exit $? ;;
    is-enabled) exit 0 ;;
    stop)
        [[ -e $FAKE_STATE/stop-fails ]] && exit 1
        for unit in "${@:2}"; do
            rm -f "$FAKE_STATE/active-$unit"
            if running "$unit"; then
                [[ -e $FAKE_STATE/migrate-cannot-be-stopped ]] && exit 1
                pid=$(<"$FAKE_STATE/unit-$unit.pid")
                kill -TERM -- "-$pid" 2>/dev/null  # the whole unit: its main process and what that started
                while kill -0 "$pid" 2>/dev/null; do sleep 0.05; done
                rm -f "$FAKE_STATE/unit-$unit.pid"
            elif transient "$unit"; then
                echo "Failed to stop $unit: Unit $unit not loaded." >&2
                status=5
            fi
        done ;;
    start | restart)
        [[ -e $FAKE_STATE/start-fails ]] && exit 1
        for unit in "${@:2}"; do touch "$FAKE_STATE/active-$unit"; done ;;
    show)
        if [[ " $* " == *" -p ActiveState --value "* ]]; then
            if running "${@: -1}"; then echo active; else echo inactive; fi
        else
            printf 'ActiveState=failed\nSubState=failed\nResult=exit-code\nExecMainStatus=1\n'
        fi ;;
esac
exit "$status"
"""
SYSTEMD_RUN = """#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
[[ -e $FAKE_STATE/migrate-fails ]] && exit 1
# A command that never comes back (a database that waits on a lock): the client waits with it (--wait).
[[ -e $FAKE_STATE/recompute-hangs && " $* " == *" recompute "* ]] && sleep 30
exit 0
"""
# A stand-in for systemd-run that really runs the command, the way systemd-run(1) says a transient service
# with --pipe and --wait is run (a test puts it in the sandbox's bin folder in place of the one above):
#   "It will run in a clean and detached execution environment, with the service manager as its parent
#     process": the command gets a session of its own and is nobody's child here, so whatever ends this
#     stand-in (a time limit that kills the script and everything in its process group) does not end it;
#   --unit=NAME: "Use this unit name instead of an automatically generated one";
#   --setenv=NAME=VALUE: the only variables the command gets (plus PATH, and FAKE_STATE for the stand-ins);
#   --pipe: the command's input, output and error output are this stand-in's own;
#   --wait: "Synchronously wait for the transient service to terminate"; "the return value will be propagated
#     from the service". When the unit ends without an exit code of its own (it was stopped) this says 1: the
#     real program gives a failure code then, and nothing here reads which.
# The unit's main process is in $FAKE_STATE/unit-<name>.service.pid: the stand-in for systemctl stops it by
# that.
SYSTEMD_RUN_UNITS = r"""#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
unit="" variables=()
while [[ $1 == --* ]]; do
    case $1 in
        --unit=*) unit=${1#--unit=} ;;
        --setenv=*) variables+=("${1#--setenv=}") ;;
    esac
    shift
done
[[ -n $unit ]] || unit=run-u$$
record=$FAKE_STATE/unit-$unit.service
rm -f "$record.exit" "$record.pid"
setsid --fork bash -c '
    record=$1
    shift
    echo $$ >"$record.pid"
    "$@"
    echo $? >"$record.exit"
    rm -f "$record.pid"
' _ "$record" env -i PATH="$PATH" FAKE_STATE="$FAKE_STATE" "${variables[@]}" "$@"
until [[ -e $record.pid || -e $record.exit ]]; do sleep 0.02; done
while [[ ! -e $record.exit ]]; do
    if [[ ! -s $record.pid ]] || ! kill -0 "$(<"$record.pid")" 2>/dev/null; then
        [[ -e $record.exit ]] || exit 1
    fi
    sleep 0.05
done
exit "$(<"$record.exit")"
"""
CURL = """#!/bin/bash
echo "curl $*" >>"$FAKE_STATE/calls"
if [[ -e $FAKE_STATE/healthy ]]; then echo ok; else exit 22; fi
"""
STAND_INS = {
    "runuser": RUNUSER,
    "setpriv": SETPRIV,
    "systemctl": SYSTEMCTL,
    "systemd-run": SYSTEMD_RUN,
    "curl": CURL,
}


def write_script(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(0o755)
    return path


@dataclass
class Sandbox:
    """Temporary folders and stand-ins. ``env()`` is the environment to run an ops script with."""

    root: Path
    extra_path: list[str] = field(default_factory=list)
    extra_env: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("bin", "fake", "conf", "state", "app-state", "backups", "locks", "units"):
            (self.root / name).mkdir(exist_ok=True)
        # The two folders root keeps things in are what bootstrap and the scripts make them: the scripts look
        # at them first and refuse one that others could write (a plain mkdir here would be 775).
        self.state.chmod(0o755)
        self.locks.chmod(0o700)
        for name, text in STAND_INS.items():
            write_script(self.bin / name, text)
        (self.conf / "secrets.env").write_text("TRAILDEN_SECRET_KEY='x'\n")  # manage.sh wants the file

    @property
    def bin(self) -> Path:
        return self.root / "bin"

    @property
    def fake(self) -> Path:
        return self.root / "fake"

    @property
    def conf(self) -> Path:
        return self.root / "conf"

    @property
    def state(self) -> Path:
        """The folder root writes the status page's files into (the real one is root's own)."""
        return self.root / "state"

    @property
    def app_state(self) -> Path:
        """The app user's own folder: only update-request is in it."""
        return self.root / "app-state"

    @property
    def backups(self) -> Path:
        return self.root / "backups"

    @property
    def locks(self) -> Path:
        return self.root / "locks"

    @property
    def log(self) -> Path:
        return self.root / "backup.log"

    def env(self, **extra: str) -> dict[str, str]:
        path = ":".join([str(self.bin), *self.extra_path, os.environ["PATH"]])
        env = {key: value for key, value in os.environ.items() if not key.startswith("TRAINING_")}
        env.update(
            {
                "TRAINING_CONF_DIR": str(self.conf),
                "TRAINING_STATE_DIR": str(self.app_state),
                "TRAINING_RESULT_DIR": str(self.state),
                "TRAINING_BACKUP_DIR": str(self.backups),
                "TRAINING_LOCK_DIR": str(self.locks),
                "TRAINING_LOCK_WAIT": "1",
                "TRAINING_BACKUP_LOG": str(self.log),
                "TRAINING_HEALTH_WAIT": "1",
                "TRAINING_UNIT_DIR": str(self.root / "units"),
                "TRAINING_RELEASE_FILE": str(self.root / "release"),
                # A helper started as the app user gets a clean environment. These two are for the stand-ins
                # and the private PostgreSQL of the tests: where the stand-ins keep their switches, and where
                # the test's database listens. On the NAS the variable is never set.
                "TRAINING_AS_APP_KEEP": "FAKE_STATE PGHOST",
                "FAKE_STATE": str(self.fake),
                "PATH": path,
                **self.extra_env,
                **extra,
            }
        )
        return env

    def run(
        self, script: str, *args: str, stdin: str = "", cwd: Path = ROOT, **extra: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(OPS / script), *args],
            input=stdin,
            env=self.env(**extra),
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )

    def switch(self, name: str, on: bool = True) -> None:
        path = self.fake / name
        if on:
            path.touch()
        else:
            path.unlink(missing_ok=True)

    def calls(self) -> list[str]:
        path = self.fake / "calls"
        return path.read_text().splitlines() if path.exists() else []

    def clear_calls(self) -> None:
        (self.fake / "calls").unlink(missing_ok=True)


def state_file(path: Path) -> dict[str, str]:
    """A key=value state file as a dict (fails on a line that isn't one)."""
    found: dict[str, str] = {}
    for line in path.read_text().splitlines():
        key, separator, value = line.partition("=")
        assert separator, line
        assert key not in found, line
        found[key] = value
    return found


class PrivateCluster:
    """A throwaway PostgreSQL 16, started and stopped by hand (use it from a module-scoped fixture)."""

    def __init__(self) -> None:
        if not (PG_BIN / "initdb").is_file():
            pytest.fail("PostgreSQL 16 server programs not found: the ops tests need them")
        self.data_root = Path(tempfile.mkdtemp(prefix="tdpgdata"))
        # A short path: a unix socket's path may be 107 bytes at most.
        runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"  # noqa: S108 (a private folder is made in it)
        self.socket = Path(tempfile.mkdtemp(prefix="tdpg", dir=runtime))
        self.data = self.data_root / "db"
        self.started = False

    @property
    def sandbox_env(self) -> dict[str, str]:
        """What a script needs to reach this server as the superuser (the stand-in for runuser keeps it)."""
        return {"PGHOST": str(self.socket), "PGUSER": "postgres"}

    def tool(
        self, name: str, *args: str, db: str = "postgres", check: bool = True, stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        command = [str(PG_BIN / name), *args]
        if name in {"psql"}:
            command += ["-d", db]
        return subprocess.run(
            command,
            input=stdin,
            env={
                **os.environ,
                "PGHOST": str(self.socket),
                "PGUSER": "postgres",
            },
            capture_output=True,
            text=True,
            check=check,
        )

    def sql(self, db: str, statement: str) -> str:
        """Run one statement as the superuser; the rows come back as plain lines."""
        return self.tool("psql", "-XqtA", "-c", statement, db=db).stdout.strip()

    def start(self) -> None:
        def run(command: list[str]) -> None:
            reply = subprocess.run(command, capture_output=True, text=True, check=False)
            if reply.returncode != 0:
                pytest.fail(f"{command[0]} failed:\n{reply.stdout[-1500:]}\n{reply.stderr[-1500:]}")

        run(
            [
                str(PG_BIN / "initdb"),
                "-D",
                str(self.data),
                "-U",
                "postgres",
                "--auth=trust",
                "-E",
                "UTF8",
                "--locale=C.UTF-8",
            ]
        )
        options = f"-k {self.socket} -c listen_addresses='' -c fsync=off -c synchronous_commit=off"
        run(
            [
                str(PG_BIN / "pg_ctl"),
                "-D",
                str(self.data),
                "-o",
                options,
                "-l",
                str(self.socket / "pg.log"),
                "-w",
                "-t",
                "60",
                "start",
            ]
        )
        self.started = True
        # The same shape bootstrap makes: a plain role, and a database it owns.
        self.sql("postgres", "CREATE ROLE training LOGIN")
        self.tool(
            "createdb", "-E", "UTF8", "--locale=C.UTF-8", "-T", "template0", "-O", "training", "training"
        )
        self.migrate()
        # A copy of the migrated, empty database: each test starts from it.
        self.sql("postgres", "CREATE DATABASE training_template TEMPLATE training OWNER training")

    def migrate(self, *what: str, **secrets: str) -> str:
        """The app's real ``migrate`` with the production settings, on ``training``. What it printed."""
        env = {key: value for key, value in os.environ.items() if not key.startswith(("TRAILDEN_", "PG"))}
        env.update(
            {
                "DJANGO_SETTINGS_MODULE": "trailden_web.settings",
                "TRAILDEN_SECRET_KEY": "k" * 40,
                "TRAILDEN_DB_HOST": str(self.socket),
                "TRAILDEN_DB_USER": "training",
                **secrets,
            }
        )
        migrate = subprocess.run(
            [sys.executable, "-m", "trailden_web.manage", "migrate", "--noinput", *what],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if migrate.returncode != 0:
            pytest.fail(f"migrate failed:\n{migrate.stdout[-1500:]}\n{migrate.stderr[-1500:]}")
        return migrate.stdout + migrate.stderr

    def fresh_live_database(self) -> None:
        """An empty, migrated ``training`` database, owned by the plain role."""
        self.tool("dropdb", "--if-exists", "--force", "training")
        self.tool("dropdb", "--if-exists", "--force", "trailden_restore_test")
        self.tool("createdb", "-T", "training_template", "-O", "training", "training")

    def stop(self) -> None:
        try:
            if self.started or (self.data / "postmaster.pid").exists():
                subprocess.run(
                    [str(PG_BIN / "pg_ctl"), "-D", str(self.data), "-m", "immediate", "-w", "stop"],
                    capture_output=True,
                    check=False,
                )
        finally:
            shutil.rmtree(self.data_root, ignore_errors=True)
            shutil.rmtree(self.socket, ignore_errors=True)


def hold_lock_file(lock: Path) -> subprocess.Popen[bytes]:
    """Hold the flock on ``lock`` from another process until ``stop_holder``. Returns once it is held."""
    holder = subprocess.Popen(["flock", str(lock), "sleep", "60"], start_new_session=True)
    for _ in range(200):
        if subprocess.run(["flock", "-n", str(lock), "true"], check=False).returncode != 0:
            return holder
        time.sleep(0.05)
    stop_holder(holder)
    pytest.fail("the lock holder did not start")


def stop_holder(holder: subprocess.Popen[bytes]) -> None:
    """Kill the holder and what it started (the ``sleep`` would stay behind if only ``flock`` were killed)."""
    os.killpg(holder.pid, signal.SIGKILL)
    holder.wait()
