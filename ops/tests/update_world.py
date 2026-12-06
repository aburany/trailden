"""A made-up git world for the update tests: a bare "origin", the working copy the releases are made in, and
the "code" clone that stands for /opt/training/app, with a copy of this repository's ops/ as the place
update.sh runs from.

Each release tag holds its own stand-in ``ops/bootstrap.sh``, ``ops/backup.sh`` and ``ops/restore.sh``, so
the calls the tests read back say which release's script really ran. ``psql`` is a stand-in that prints a
made-up list of applied migrations. Git cannot leave the folder: only the file protocol is allowed, there is
no global config, and nothing may prompt.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ops_helpers import OPS, ROOT, Sandbox, state_file, write_script

TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
RESULT_SHAPES = {
    "time": r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z",
    "from": r"unknown|v[0-9]+\.[0-9]+\.[0-9]+",
    "to": r"none|v[0-9]+\.[0-9]+\.[0-9]+",
    "outcome": (
        r"running|updated|updated_with_warning|rolled_back|rollback_failed|refused|bad_request|busy|current"
    ),
    "step": (r"none|request|lock|fetch|tag_moved|tag|dirty|backup|checkout|bootstrap|restore|rollback"
             r"|recompute|tunnel_package|tunnel"),
    "restored": r"yes|no",
}
GIT_ENV = {
    "GIT_ALLOW_PROTOCOL": "file",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}

# What each release's stand-in scripts do. $FAKE_STATE/calls records every call with the release that made it,
# and
# whether the request file was already gone when it ran.
PREAMBLE = """#!/bin/bash
version=$(cat "$(dirname "$0")/../VERSION")
request=gone
[[ -e $TRAINING_STATE_DIR/update-request ]] && request=present
echo "{name} $version $* request=$request" >>"$FAKE_STATE/calls"
"""
BOOTSTRAP = (
    PREAMBLE.format(name="bootstrap")
    + """echo MARKER-bootstrap-output
echo MARKER-bootstrap-error >&2
echo "bootstrap: stopped at 'MARKER-step'" >&2
if [[ -n ${FAKE_SELF:-} ]]; then echo 'echo MARKER-garbage-ran >>"$FAKE_STATE/garbage"' >>"$FAKE_SELF"; fi
"""
)
# The real backup.sh tells update.sh which file it made through TRAINING_BACKUP_NAME_FILE (a file of root's
# own).
BACKUP = (
    PREAMBLE.format(name="backup")
    + """[[ -e $FAKE_STATE/backup-fails ]] && exit 1
cp "$FAKE_STATE/migrations" "$FAKE_STATE/migrations.snapshot"
name=trailden-$(date -u +%Y%m%dT%H%M%SZ)-pre-update.dump
: >"$TRAINING_BACKUP_DIR/$name"
[[ -e $FAKE_STATE/backup-silent ]] || echo "$name" >"$TRAINING_BACKUP_NAME_FILE"
[[ -e $FAKE_STATE/backup-name-bad ]] && echo "../../etc/passwd" >"$TRAINING_BACKUP_NAME_FILE"
exit 0
"""
)
# The restore stand-in also writes down the file it was asked to restore, and (when asked) takes the update
# lock the way the real restore.sh does: the lock update.sh holds is handed down, so this must not wait.
RESTORE = (
    PREAMBLE.format(name="restore")
    + """echo "$*" >"$FAKE_STATE/restore-args"
[[ -e $FAKE_STATE/restore-takes ]] && sleep "$(<"$FAKE_STATE/restore-takes")"
if [[ -e $FAKE_STATE/restore-prints ]]; then  # the real restore.sh: "set -e", and it prints lines
    set -e
    echo "restore: a line the real script prints"
    set +e
fi
if [[ -e $FAKE_STATE/restore-takes-the-lock ]]; then
    source "$TRAINING_REAL_LIB"
    take_lock update 1 || { echo "restore: could not take the update lock" >&2; exit 1; }
    echo held >"$FAKE_STATE/restore-held-the-lock"
fi
[[ -e $FAKE_STATE/restore-fails ]] && exit 1
cp "$FAKE_STATE/migrations.snapshot" "$FAKE_STATE/migrations"
"""
)
PSQL = """#!/bin/bash
[[ -e $FAKE_STATE/psql-fails ]] && exit 1
sort "$FAKE_STATE/migrations"
"""
MIGRATIONS = "core 0001_initial\ncore 0002_worker_heartbeat\n"
JUNK_TAGS = [
    "v1.2",
    "v1.2.3-rc1",
    "V9.9.9",
    "release-9",
    "v1.2.3.4",
    "v\u0663.0.0",
    "v9.9",
    "9.9.9",
    "vx.y.z",
    "v1.2.3-",
]


def git(folder: Path, *args: str) -> str:
    reply = subprocess.run(
        ["git", "-C", str(folder), *args],
        env={**os.environ, **GIT_ENV},
        capture_output=True,
        text=True,
        check=True,
    )
    return reply.stdout.strip()


@dataclass
class World:
    box: Sandbox
    origin: Path
    work: Path
    code: Path
    copy: Path  # a copy of this repository's ops/, which is where update.sh runs from

    def env(self, **extra: str) -> dict[str, str]:
        settings = {
            "TRAINING_CODE_DIR": str(self.code),
            "TRAINING_UPDATE_LOG": str(self.box.root / "update.log"),
            "TRAINING_FETCH_TIMEOUT": "20",
            "TRAINING_REAL_LIB": str(OPS / "lib.sh"),
            **GIT_ENV,
            **extra,
        }
        return self.box.env(**settings)

    def update(
        self, *args: str, request: str | bytes | None = None, **extra: str
    ) -> subprocess.CompletedProcess[str]:
        if request is not None:
            data = request.encode() if isinstance(request, str) else request
            (self.box.app_state / "update-request").write_bytes(data)
        return subprocess.run(
            [str(self.copy / "ops" / "update.sh"), *args],
            env=self.env(**extra),
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,  # a hang must fail the test, not hang it
        )

    def head(self) -> str:
        """The release tag the code folder is on (other tags on the same commit don't count)."""
        found = [tag for tag in git(self.code, "tag", "--points-at", "HEAD").split() if TAG.fullmatch(tag)]
        assert len(found) == 1, found
        return found[0]

    def release(self, tag: str, bootstrap_extra: str = "") -> None:
        """Make a release in the working copy and push it, with stand-in scripts of its own."""
        ops = self.work / "ops"
        ops.mkdir(exist_ok=True)
        (self.work / "VERSION").write_text(tag + "\n")
        write_script(ops / "bootstrap.sh", BOOTSTRAP + bootstrap_extra)
        write_script(ops / "backup.sh", BACKUP)
        write_script(ops / "restore.sh", RESTORE)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", tag)
        git(self.work, "tag", tag)
        git(self.work, "push", "-q", "origin", "main", tag)

    def migrations(self) -> str:
        return (self.box.fake / "migrations").read_text()

    def calls(self) -> list[str]:
        return self.box.calls()


def build_world(tmp_path: Path, *, old: str = "", newest: str = "", more_tags: bool = True) -> World:
    box = Sandbox(tmp_path)
    write_script(box.bin / "psql", PSQL)
    (box.fake / "migrations").write_text(MIGRATIONS)
    box.switch("healthy")  # the web app answers /healthz (a test that wants it silent switches this off)
    origin, work, code, copy = (tmp_path / name for name in ("origin.git", "work", "code", "app"))
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(work))
    git(work, "checkout", "-q", "-b", "main")
    world = World(box, origin, work, code, copy)
    world.release("v0.1.0", old)
    git(tmp_path, "clone", "-q", str(origin), str(code))
    git(code, "checkout", "-q", "v0.1.0")
    if more_tags:
        world.release("v0.2.0")
        world.release("v0.10.0", newest)
        for tag in JUNK_TAGS:
            git(work, "tag", tag)
        git(work, "push", "-q", "origin", "--tags")
    shutil.copytree(OPS, copy / "ops", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    return world


def assert_result(path: Path, **expected: str) -> dict[str, str]:
    values = state_file(path)
    assert list(values) == list(RESULT_SHAPES)
    for key, shape in RESULT_SHAPES.items():
        assert re.fullmatch(shape, values[key]), (key, values[key])
    for key, value in expected.items():
        assert values[key] == value, (key, values[key])
    return values


def result(world: World) -> dict[str, str]:
    return assert_result(world.box.state / "update-result")
