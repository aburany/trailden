"""The ops scripts: shellcheck over all of them, and the secret handling end to end.

What needs root, systemd and the NAS mounts (the bootstrap steps) can only run on the NAS; there every
step prints one line, and a failure names the step.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from functools import partial
from pathlib import Path, PurePosixPath
from typing import IO

import pytest

OPS = Path(__file__).resolve().parents[1]
ROOT = OPS.parent
SCRIPTS = sorted(OPS.glob("*.sh"))


def shellcheck() -> str:
    found = Path(sys.executable).with_name("shellcheck")
    return str(found) if found.exists() else (shutil.which("shellcheck") or "shellcheck")


def test_shellcheck_is_clean() -> None:
    result = subprocess.run([shellcheck(), "-x", *map(str, SCRIPTS)], cwd=ROOT,  # noqa: S603
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_scripts_are_executable() -> None:
    for script in SCRIPTS:
        if script.name != "lib.sh":
            assert script.stat().st_mode & stat.S_IXUSR, script.name


def bash(snippet: str, *args: str, conf: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "-c", f"source {OPS / 'lib.sh'}; {snippet}", "_", *args],  # noqa: S603, S607
                          env={**os.environ, "TRAINING_CONF_DIR": str(conf)},
                          capture_output=True, text=True, check=False)


@pytest.mark.parametrize("value", [
    "abcdefgh", "A1b2C3d4E5f6", "0f9e8d7c-6b5a-4321-8765-0123456789ab", "eyJhbGci.eyJzdWIi.c2ln",
    "with+slash/and=equals", "dots.under_score~tilde:colon", "x" * 4096,
])
def test_usable_secrets(value: str, tmp_path: Path) -> None:
    assert bash('valid_secret "$1"', value, conf=tmp_path).returncode == 0


@pytest.mark.parametrize("value", [
    "", "short", "two words", "tab\there12", "line\nbreak12", "single'quote", 'double"quote',
    "back\\slash", "dollar$sign", "back`tick12", "ékezetes123", "x" * 4097,
])
def test_refused_secrets(value: str, tmp_path: Path) -> None:
    assert bash('valid_secret "$1"', value, conf=tmp_path).returncode == 1


def test_write_secret_replaces_only_its_own_line(tmp_path: Path) -> None:
    (tmp_path / "secrets.env").write_text("OTHER='keep'\nGARMIN_API_KEY='old'\n")
    assert bash('write_secret GARMIN_API_KEY "$1"', "new/value=+~", conf=tmp_path).returncode == 0
    secrets = tmp_path / "secrets.env"
    assert secrets.read_text() == "OTHER='keep'\nGARMIN_API_KEY='new/value=+~'\n"
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".secrets.*"))


def set_secret(stdin: str, conf: Path, systemctl: Path | None = None,
               **more: str) -> subprocess.CompletedProcess[str]:
    """``systemctl``: a stand-in. Without one the script calls none (never this machine's)."""
    stand_in = {} if systemctl is None else {"TRAINING_SYSTEMCTL": str(systemctl)}
    return subprocess.run([str(OPS / "set-secret.sh"), "garmin"], input=stdin,  # noqa: S603
                          env={**os.environ, "TRAINING_CONF_DIR": str(conf),
                               "TRAINING_LOCK_DIR": str(conf / "locks"), **stand_in, **more},
                          capture_output=True, text=True, check=False)


def test_set_secret_saves_without_showing_it(tmp_path: Path) -> None:
    result = set_secret("  KEYMARKER-0123456789 \n", tmp_path)
    assert result.returncode == 0, result.stdout
    assert "KEYMARKER" not in result.stdout + result.stderr
    assert (tmp_path / "secrets.env").read_text() == "GARMIN_API_KEY='KEYMARKER-0123456789'\n"
    assert "saved (20 characters)" in result.stdout


def test_set_secret_refuses_without_showing_it(tmp_path: Path) -> None:
    result = set_secret("KEYMARKER 0123456789'\n", tmp_path)
    assert result.returncode == 1
    assert "KEYMARKER" not in result.stdout + result.stderr
    assert not (tmp_path / "secrets.env").exists()


@pytest.mark.parametrize(("active", "restarts", "asked", "code", "said"), [
    (0, 0, ["is-active --quiet trailden-worker.service", "restart trailden-worker.service"], 0,
     "started again with the new key"),
    (3, 0, ["is-active --quiet trailden-worker.service"], 0, "The worker is not running"),
    (0, 1, ["is-active --quiet trailden-worker.service", "restart trailden-worker.service"], 1,
     "the key is saved, but the worker did not start again"),
])
def test_a_new_garmin_key_starts_the_worker_again(tmp_path: Path, active: int, restarts: int,
                                                  asked: list[str], code: int, said: str) -> None:
    """The worker reads the key when it starts: a new one must not wait for the next update. The key is never
    in what systemctl is given."""
    stand_in = tmp_path / "systemctl"
    stand_in.write_text(f'#!/bin/bash\necho "$*" >> "{tmp_path}/asked"\n'
                        f'[[ $1 == is-active ]] && exit {active}\nexit {restarts}\n')
    stand_in.chmod(0o755)
    result = set_secret("KEYMARKER-0123456789\n", tmp_path, stand_in)
    assert result.returncode == code
    assert said in result.stdout + result.stderr
    assert "KEYMARKER" not in result.stdout + result.stderr
    assert (tmp_path / "asked").read_text().splitlines() == asked
    assert "KEYMARKER-0123456789" in (tmp_path / "secrets.env").read_text()


def lock_in(folder: Path) -> IO[str]:
    """The lock of a setup or an update that runs."""
    folder.mkdir(mode=0o700, exist_ok=True)
    held = (folder / "trailden-bootstrap.lock").open("w")
    fcntl.flock(held, fcntl.LOCK_EX)
    return held


def test_a_new_key_is_refused_while_an_update_runs(tmp_path: Path) -> None:
    """Review C10: it started the worker on the new code before its migrations were through. Refused before
    the key is asked for."""
    with lock_in(tmp_path / "locks"):
        result = set_secret("KEYMARKER-0123456789\n", tmp_path)
        assert result.returncode == 75
        assert result.stdout == ("Garmin key: an update or a setup is running, nothing saved. Try again when "
                                 "it is done, in a few minutes\n")
        assert "paste it" not in result.stderr
        assert not (tmp_path / "secrets.env").exists()
    assert set_secret("KEYMARKER-0123456789\n", tmp_path).returncode == 0


def test_an_update_that_begins_while_the_key_is_typed_is_waited_for(tmp_path: Path) -> None:
    process = subprocess.Popen([str(OPS / "set-secret.sh"), "garmin"], stdin=subprocess.PIPE,  # noqa: S603
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               env={**os.environ, "TRAINING_CONF_DIR": str(tmp_path),
                                    "TRAINING_LOCK_DIR": str(tmp_path / "locks")})
    assert process.stdin is not None
    lock = tmp_path / "locks" / "trailden-bootstrap.lock"
    end = time.monotonic() + 10
    while not lock.exists() and time.monotonic() < end:
        time.sleep(0.02)
    time.sleep(0.3)  # it has given its lock back, and waits for the key
    held = lock_in(tmp_path / "locks")
    process.stdin.write("KEYMARKER-0123456789\n")
    process.stdin.flush()
    time.sleep(0.5)
    assert process.poll() is None
    assert not (tmp_path / "secrets.env").exists()
    held.close()
    said, _ = process.communicate(timeout=10)
    assert process.returncode == 0, said
    assert "KEYMARKER-0123456789" in (tmp_path / "secrets.env").read_text()


def test_set_secret_can_be_skipped(tmp_path: Path) -> None:
    result = set_secret("\n", tmp_path)
    assert result.returncode == 3
    assert not (tmp_path / "secrets.env").exists()


def set_withings(stdin: str, tmp_path: Path, stopped: str = "none", broken: str = "none"
                 ) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """The script with a stand-in systemctl: what it answers, and what it asked of systemctl."""
    said = tmp_path / "systemctl.log"
    stand_in = tmp_path / "systemctl"
    stand_in.write_text(f"""#!/bin/bash
echo "$*" >>'{said}'
[[ "$1 $*" != "is-active "*"{stopped}" && "$1 $*" != "restart "*"{broken}" ]]
""")
    stand_in.chmod(0o700)
    result = subprocess.run([str(OPS / "set-secret.sh"), "withings"], input=stdin,  # noqa: S603
                            env={**os.environ, "TRAINING_CONF_DIR": str(tmp_path / "conf"),
                                 "TRAINING_LOCK_DIR": str(tmp_path / "locks"),
                                 "TRAINING_SYSTEMCTL": str(stand_in)},
                            capture_output=True, text=True, check=False)
    return result, said.read_text().splitlines() if said.exists() else []


def test_set_withings_saves_both_without_showing_them(tmp_path: Path) -> None:
    (tmp_path / "conf").mkdir()
    (tmp_path / "conf/secrets.env").write_text("OTHER='keep'\n")
    result, asked = set_withings("  IDMARKER-0123456789 \nSECRETMARKER-0123456789\n", tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "MARKER" not in result.stdout + result.stderr
    secrets = tmp_path / "conf/secrets.env"
    assert secrets.read_text() == ("OTHER='keep'\nWITHINGS_CLIENT_ID='IDMARKER-0123456789'\n"
                                   "WITHINGS_CLIENT_SECRET='SECRETMARKER-0123456789'\n")
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    assert asked == ["is-active --quiet trailden-web", "restart trailden-web",
                     "is-active --quiet trailden-worker", "restart trailden-worker"]
    assert "trailden-web restarted" in result.stdout


@pytest.mark.parametrize(("stdin", "code", "said"), [
    ("\n", 3, "client id: skipped"),
    ("IDMARKER-0123456789\n\n", 3, "client secret: skipped"),
    ("IDMARKER-0123456789\nSECRETMARKER with spaces\n", 1, "nothing saved"),
    ("IDMARKER-0123456789\nIDMARKER-0123456789\n", 1, "same as the client id"),
])
def test_set_withings_saves_both_or_nothing(stdin: str, code: int, said: str, tmp_path: Path) -> None:
    result, asked = set_withings(stdin, tmp_path)
    assert result.returncode == code
    assert said in result.stdout
    assert "MARKER" not in result.stdout + result.stderr
    assert not (tmp_path / "conf/secrets.env").exists()
    assert asked == []


def fails_at(call: int, tmp_path: Path) -> str:
    """A PATH on which the ``mv`` that puts the secrets file in place fails at its ``call``-th time."""
    folder = tmp_path / "stand-ins"
    folder.mkdir()
    (folder / "mv").write_text(f"""#!/bin/bash
echo x >>'{tmp_path}/mv.log'
[[ $(wc -l <'{tmp_path}/mv.log') -ne {call} ]] || exit 1
exec /usr/bin/mv "$@"
""")
    (folder / "mv").chmod(0o700)
    return f"{folder}:{os.environ['PATH']}"


def test_a_garmin_key_that_cant_be_written_is_said(tmp_path: Path) -> None:
    """Review A, C3: it ended with an exit code and no word."""
    result = set_secret("KEYMARKER-0123456789\n", tmp_path, PATH=fails_at(1, tmp_path))
    assert result.returncode == 1
    assert "Garmin key" in result.stdout
    assert "can't write" in result.stdout
    assert "nothing saved" in result.stdout
    assert "KEYMARKER" not in result.stdout + result.stderr


@pytest.mark.parametrize(("call", "said"), [
    (1, "nothing saved"),
    (2, "The new client id is saved, the secret beside it is still the old one. "
        "Run ops/set-secret.sh withings again"),
])
def test_half_written_withings_values_are_said(call: int, said: str, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """Review A, C4: a new id beside an old secret, and nothing told him so."""
    monkeypatch.setenv("PATH", fails_at(call, tmp_path))
    result, asked = set_withings("IDMARKER-0123456789\nSECRETMARKER-0123456789\n", tmp_path)
    assert result.returncode == 1
    assert said in result.stdout
    assert "MARKER" not in result.stdout + result.stderr
    assert asked == []


def test_withings_values_are_refused_while_an_update_runs(tmp_path: Path) -> None:
    both = "IDMARKER-0123456789\nSECRETMARKER-0123456789\n"
    with lock_in(tmp_path / "locks"):
        result, asked = set_withings(both, tmp_path)
        assert result.returncode == 75
        assert result.stdout == ("Withings: an update or a setup is running, nothing saved. Try again when "
                                 "it is done, in a few minutes\n")
        assert "paste it" not in result.stderr
        assert not (tmp_path / "conf/secrets.env").exists()
        assert asked == []
    assert set_withings(both, tmp_path)[0].returncode == 0


def test_set_withings_restarts_only_what_runs(tmp_path: Path) -> None:
    both = "IDMARKER-0123456789\nSECRETMARKER-0123456789\n"
    result, asked = set_withings(both, tmp_path, stopped="trailden-worker")
    assert result.returncode == 0
    assert "restart trailden-worker" not in asked
    result, _ = set_withings(both, tmp_path, broken="trailden-web")
    assert result.returncode == 1
    assert "trailden-web didn't restart" in result.stdout


@pytest.mark.skipif(os.geteuid() == 0, reason="checks the refusal for non-root users")
@pytest.mark.parametrize(("script", "argument"), [
    ("bootstrap.sh", "--preflight"), ("garmin-check.sh", "--preflight"), ("manage.sh", "--preflight"),
    ("set-config.sh", "access"), ("set-secret.sh", "tunnel"), ("set-secret.sh", "garmin"),
    ("set-secret.sh", "withings"),
    ("bootstrap.sh", "--non-interactive"), ("backup.sh", "--before-update"),
    ("restore.sh", "trailden-x.dump"),
    ("restore-test.sh", "--fresh"), ("update.sh", "--check"), ("update.sh", "--from-request"),
    ("inventory.sh", "1"),
])
def test_root_only_scripts_refuse_other_users(script: str, argument: str, tmp_path: Path) -> None:
    # Run by a relative path from another folder: the scripts must still find lib.sh. (TRAINING_CONF_DIR is
    # what lets the tests skip the root check, so it must not be set here.)
    env = {key: value for key, value in os.environ.items() if key != "TRAINING_CONF_DIR"}
    result = subprocess.run([f"ops/{script}", argument], cwd=ROOT, capture_output=True, env=env,  # noqa: S603
                            text=True, check=False)
    assert result.returncode == 2
    assert "as root" in result.stdout


# --- the helpers of the web setup steps --------------------------------------------------------------

def run_bash(snippet: str, conf: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "-c", snippet], cwd=ROOT, capture_output=True, text=True, check=False,  # noqa: S603, S607
                          env={**os.environ, "TRAINING_CONF_DIR": str(conf), **env})


def lib(snippet: str, conf: Path) -> subprocess.CompletedProcess[str]:
    return run_bash(f"source {OPS / 'lib.sh'}; {snippet}", conf)


def stored_key(conf: Path, name: str = "TRAILDEN_SECRET_KEY") -> str:
    line = next(line for line in (conf / "secrets.env").read_text().splitlines()
                if line.startswith(f"{name}="))
    return line.removeprefix(f"{name}='").removesuffix("'")


def test_a_missing_secret_key_is_made_and_never_shown(tmp_path: Path) -> None:
    (tmp_path / "secrets.env").write_text("GARMIN_API_KEY='keep-me-0123'\n")
    result = lib("ensure_secret_key; echo \"status=$?\"", tmp_path)
    assert result.stdout == "status=10\n"
    assert result.stderr == ""
    key = stored_key(tmp_path)
    assert re.fullmatch(r"[A-Za-z0-9_-]{64}", key)
    assert key not in result.stdout + result.stderr
    assert (tmp_path / "secrets.env").read_text().startswith("GARMIN_API_KEY='keep-me-0123'\n")
    assert stat.S_IMODE((tmp_path / "secrets.env").stat().st_mode) == 0o600
    # It passes the same check as a typed secret.
    assert lib(f"valid_secret '{key}'", tmp_path).returncode == 0


def test_the_secret_key_is_made_when_there_is_no_secrets_file_at_all(tmp_path: Path) -> None:
    conf = tmp_path / "conf"
    assert lib("ensure_secret_key; echo $?", conf).stdout == "10\n"
    assert re.fullmatch(r"[A-Za-z0-9_-]{64}", stored_key(conf))
    assert stat.S_IMODE(conf.stat().st_mode) == 0o700


def test_an_existing_secret_key_is_kept_and_a_second_run_changes_nothing(tmp_path: Path) -> None:
    lib("ensure_secret_key", tmp_path)
    before = (tmp_path / "secrets.env").read_bytes()
    result = lib("ensure_secret_key; echo $?", tmp_path)
    assert result.stdout == "0\n"
    assert (tmp_path / "secrets.env").read_bytes() == before


def test_a_short_secret_key_is_refused_not_replaced(tmp_path: Path) -> None:
    text = "TRAILDEN_SECRET_KEY='too-short-0123'\nGARMIN_API_KEY='x1234567'\n"
    (tmp_path / "secrets.env").write_text(text)
    result = lib("ensure_secret_key; echo $?", tmp_path)
    assert result.stdout == "1\n"
    assert (tmp_path / "secrets.env").read_text() == text


def test_secret_length_prints_the_length_only(tmp_path: Path) -> None:
    (tmp_path / "secrets.env").write_text("OTHER='abc'\nTRAILDEN_SECRET_KEY='LENGTHMARKER0123'\n")
    result = lib("secret_length TRAILDEN_SECRET_KEY", tmp_path)
    assert result.stdout == "16\n"
    assert lib("secret_length NOT_THERE", tmp_path).returncode == 1


def test_app_env_is_created_with_the_default_hosts(tmp_path: Path) -> None:
    result = lib("ensure_app_env; echo $?", tmp_path)
    assert result.stdout == "10\n"
    app_env = tmp_path / "app.env"
    assert app_env.read_text() == "TRAILDEN_ALLOWED_HOSTS='trailden.wolfsden.zone,127.0.0.1,localhost'\n"
    assert stat.S_IMODE(app_env.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".app.env.*"))


def test_an_existing_app_env_is_never_rewritten(tmp_path: Path) -> None:
    app_env = tmp_path / "app.env"
    app_env.write_text("TRAILDEN_ALLOWED_HOSTS='mine.example.com'\nTRAILDEN_ACCESS_AUD='x'\n")
    app_env.chmod(0o644)
    result = lib("ensure_app_env; echo $?", tmp_path)
    assert result.stdout == "0\n"
    assert app_env.read_text() == "TRAILDEN_ALLOWED_HOSTS='mine.example.com'\nTRAILDEN_ACCESS_AUD='x'\n"
    assert stat.S_IMODE(app_env.stat().st_mode) == 0o600  # only the mode is put right


def test_the_default_hosts_match_the_apps_default(tmp_path: Path) -> None:
    from trailden_web.envconf import DEFAULT_HOSTS

    assert lib('echo "$DEFAULT_ALLOWED_HOSTS"', tmp_path).stdout == DEFAULT_HOSTS + "\n"


def git(folder: Path, *args: str) -> None:
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(folder), *args]
    subprocess.run(command, check=True, capture_output=True)  # noqa: S603


def test_release_tag(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "commit", "-q", "--allow-empty", "-m", "one")
    assert lib(f"release_tag '{repo}'", tmp_path).stdout == "unknown\n"
    git(repo, "tag", "v1.2.3")
    assert lib(f"release_tag '{repo}'", tmp_path).stdout == "v1.2.3\n"
    git(repo, "commit", "-q", "--allow-empty", "-m", "two")
    assert lib(f"release_tag '{repo}'", tmp_path).stdout == "unknown\n"  # not exactly on a tag any more
    assert lib(f"release_tag '{tmp_path / 'not-a-repo'}'", tmp_path).stdout == "unknown\n"


def test_write_text_if_changed(tmp_path: Path) -> None:
    target = tmp_path / "release"
    snippet = "write_text_if_changed '{t}' {m} '{x}'; echo $CHANGED"
    first = lib(snippet.format(t=target, m=644, x="v1.0.0"), tmp_path)
    assert first.stdout == "1\n"
    assert target.read_text() == "v1.0.0\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert lib(snippet.format(t=target, m=644, x="v1.0.0"), tmp_path).stdout == "0\n"
    assert lib(snippet.format(t=target, m=644, x="v1.0.1"), tmp_path).stdout == "1\n"
    assert target.read_text() == "v1.0.1\n"
    assert lib(snippet.format(t=target, m=600, x="v1.0.1"), tmp_path).stdout == "1\n"  # the mode changed
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert not [p for p in tmp_path.iterdir() if p.name.startswith("release.")]


def test_install_if_changed(tmp_path: Path) -> None:
    source = tmp_path / "unit"
    target = tmp_path / "installed"
    source.write_text("a\n")
    snippet = "install_if_changed '{s}' '{t}' 644; echo $CHANGED"
    assert lib(snippet.format(s=source, t=target), tmp_path).stdout == "1\n"
    assert lib(snippet.format(s=source, t=target), tmp_path).stdout == "0\n"
    source.write_text("b\n")
    assert lib(snippet.format(s=source, t=target), tmp_path).stdout == "1\n"
    assert target.read_text() == "b\n"
    target.chmod(0o600)
    assert lib(snippet.format(s=source, t=target), tmp_path).stdout == "1\n"  # only the mode was off
    assert stat.S_IMODE(target.stat().st_mode) == 0o644


# --- the steps themselves (the ones that need no root, systemd or database) ---------------------------

def step(name: str, tmp_path: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return run_bash(f"source {OPS / 'bootstrap.sh'}; {name}", tmp_path, TRAINING_LOG=str(tmp_path / "log"),
                    TRAINING_RELEASE_FILE=str(tmp_path / "release"), TRAINING_RESULT_DIR=str(tmp_path), **env)


def test_the_secret_key_step_prints_one_line_and_never_the_key(tmp_path: Path) -> None:
    first = step("step_secret_key", tmp_path)
    assert re.fullmatch(r"secret key \(new\):\s+ok\n", first.stdout), first.stdout
    key = stored_key(tmp_path)
    second = step("step_secret_key", tmp_path)
    assert re.fullmatch(r"secret key:\s+ok\n", second.stdout), second.stdout
    assert stored_key(tmp_path) == key
    for output in (first, second):
        assert key not in output.stdout + output.stderr
    assert key not in (tmp_path / "log").read_text()


def test_the_secret_key_step_fails_by_name_on_a_short_key(tmp_path: Path) -> None:
    (tmp_path / "secrets.env").write_text("TRAILDEN_SECRET_KEY='short-key-0123'\n")
    result = step("step_secret_key", tmp_path)
    assert result.returncode == 1
    assert re.match(r"secret key:\s+FAILED: TRAILDEN_SECRET_KEY in .* is shorter than 32", result.stdout)
    assert "short-key-0123" not in result.stdout + result.stderr


def test_the_encryption_key_step_makes_a_key_of_its_own_once_and_never_shows_it(tmp_path: Path) -> None:
    (tmp_path / "deployed").write_text("a-commit\n")
    run = partial(step, tmp_path=tmp_path, TRAINING_DEPLOYED_FILE=str(tmp_path / "deployed"))
    run("step_secret_key")
    first = run("step_encryption_key")
    assert re.fullmatch(r"encryption key \(new\):\s+ok\n", first.stdout), first.stdout
    key = stored_key(tmp_path, "TRAILDEN_ENCRYPTION_KEY")
    assert re.fullmatch(r"[A-Za-z0-9_-]{64}", key)
    assert key != stored_key(tmp_path)
    assert not (tmp_path / "deployed").exists()  # so the services step starts the app again, with the key
    (tmp_path / "deployed").write_text("a-commit\n")
    before = (tmp_path / "secrets.env").read_bytes()
    second = run("step_encryption_key")
    assert re.fullmatch(r"encryption key:\s+ok\n", second.stdout), second.stdout
    assert ((tmp_path / "secrets.env").read_bytes(), (tmp_path / "deployed").exists()) == (before, True)
    assert key not in "".join((first.stdout, first.stderr, second.stdout, second.stderr,
                               (tmp_path / "log").read_text()))


def test_the_encryption_key_step_refuses_a_short_key_and_does_not_replace_it(tmp_path: Path) -> None:
    text = "TRAILDEN_ENCRYPTION_KEY='short-key-0123'\n"
    (tmp_path / "secrets.env").write_text(text)
    result = step("step_encryption_key", tmp_path)
    assert result.returncode == 1
    assert re.match(r"encryption key:\s+FAILED: TRAILDEN_ENCRYPTION_KEY in .* is shorter than 32",
                    result.stdout)
    assert "short-key-0123" not in result.stdout + result.stderr
    assert (tmp_path / "secrets.env").read_text() == text


def test_the_guides_check_of_his_copy_of_the_key(tmp_path: Path) -> None:
    """ops/README.md, "Keep a copy of the key": the command as it stands there, on a made-up file."""
    found = re.findall(r"^ +(read -rs copy;.*)$", (OPS / "README.md").read_text(), re.MULTILINE)
    assert len(found) == 1
    secrets = tmp_path / "secrets.env"
    command = found[0].replace("/etc/training/secrets.env", str(secrets))
    line = f"TRAILDEN_ENCRYPTION_KEY='{'made-up-' * 8}'"

    def says(pasted: str) -> str:
        done = subprocess.run(["bash", "-c", command], input=pasted + "\n", capture_output=True,  # noqa: S603, S607
                              text=True, check=False)
        assert "made-up" not in done.stdout + done.stderr
        return done.stdout.strip()
    secrets.write_text(f"TRAILDEN_SECRET_KEY='another'\n{line}\n")
    assert says(line) == "the copy is right"
    for wrong in ("", line[:-2], line + "x", "*", "TRAILDEN_SECRET_KEY='another'"):
        assert says(wrong) == "the copy is NOT right", wrong
    secrets.write_text("TRAILDEN_SECRET_KEY='another'\n")  # no key there at all
    assert says("") == "the copy is NOT right"


def test_the_app_config_step(tmp_path: Path) -> None:
    assert re.fullmatch(r"app config \(new\):\s+ok\n", step("step_app_config", tmp_path).stdout)
    assert re.fullmatch(r"app config:\s+ok\n", step("step_app_config", tmp_path).stdout)


def test_the_release_step_writes_the_tag_or_unknown(tmp_path: Path) -> None:
    result = step("step_release", tmp_path)  # /opt/training/app is not here: no tag to find
    assert re.fullmatch(r"release unknown:\s+ok\n", result.stdout), result.stdout
    assert (tmp_path / "release").read_text() == "unknown\n"
    assert stat.S_IMODE((tmp_path / "release").stat().st_mode) == 0o644


def test_sourcing_bootstrap_does_not_run_it(tmp_path: Path) -> None:
    result = run_bash(f"source {OPS / 'bootstrap.sh'}; echo sourced", tmp_path)
    assert result.stdout == "sourced\n"


def test_the_steps_run_in_this_order_and_the_garmin_key_stays_last() -> None:
    text = (OPS / "bootstrap.sh").read_text()
    match = re.search(r"^\s*for step in ([a-z_ ]+); do$", text, re.MULTILINE)
    assert match is not None
    steps = match.group(1).split()
    assert steps == ["packages", "uv", "user", "state", "python", "database", "updates", "secret_key",
                     "encryption_key", "app_config", "release", "migrate", "services", "timers", "health",
                     "recompute", "tunnel_package", "tunnel", "secrets"]
    for name in steps:
        assert re.search(rf"^step_{name}\(\) \{{$", text, re.MULTILINE), name
    assert steps.index("database") < steps.index("secret_key") < steps.index("migrate")
    assert steps.index("encryption_key") < steps.index("migrate")  # which encrypts with it
    assert steps.index("migrate") < steps.index("services") < steps.index("timers") < steps.index("health")
    # The recompute's jobs go to a migrated database and a worker that runs.
    assert steps.index("health") < steps.index("recompute")
    # The tunnel comes after the app answers, and the package before the service that runs it.
    assert (steps.index("health") < steps.index("tunnel_package") < steps.index("tunnel")
            < steps.index("secrets"))
    assert steps[-1] == "secrets"  # the Garmin key prompt stays last


def test_bootstrap_still_has_its_preflight() -> None:
    text = (OPS / "bootstrap.sh").read_text()
    assert '[[ ${1:-} == --preflight ]] && exit 0' in text


# --- manage.sh -----------------------------------------------------------------------------------------

def test_manage_runs_the_app_as_the_app_user_with_the_settings_files() -> None:
    text = (OPS / "manage.sh").read_text()
    for part in ("require_root", "exec systemd-run --quiet --pipe --wait --collect",
                 '--uid="$APP_UID" --gid="$APP_UID"', '--working-directory="$APP_HOME"',
                 '--setenv=HOME="$APP_HOME"', "--setenv=DJANGO_SETTINGS_MODULE=trailden_web.settings",
                 '--property=EnvironmentFile="$SECRETS"', '--property=EnvironmentFile=-"$APP_ENV"',
                 "--property=NoNewPrivileges=yes", '"$VENV/bin/trailden-web" "${typed[@]}"'):
        assert part in text.replace("\\\n    ", " "), part
    # No secret is read, shown or put on a command line here: the settings go through systemd only.
    assert "cat " not in text
    assert "GARMIN" not in text
    assert "TRAILDEN_SECRET_KEY" not in text
    constants = lib('echo "$APP_ENV $SECRETS $VENV $APP_HOME $APP_UID"', Path("/nonexistent")).stdout.split()
    assert constants == ["/nonexistent/app.env", "/nonexistent/secrets.env", "/opt/training/venv",
                         "/var/lib/training", "568"]


def test_migrate_runs_as_a_unit_with_a_name_of_its_own_and_no_other_command_does(tmp_path: Path) -> None:
    # update.sh has to find "migrate" again to stop it when a setup was cut off by its time limit: the time
    # limit ends the script and systemd-run, never the unit they started.
    from ops_helpers import Sandbox

    box = Sandbox(tmp_path)
    assert box.run("manage.sh", "migrate", "--noinput").returncode == 0
    assert box.run("manage.sh", "status-report").returncode == 0
    migrate, report = (call for call in box.calls() if call.startswith("systemd-run"))
    assert "--unit=trailden-migrate " in migrate
    assert migrate.endswith("/bin/trailden-web migrate --noinput")
    assert "--unit" not in report
    assert report.endswith("/bin/trailden-web status-report")


def test_a_dollar_typed_to_manage_reaches_the_command_as_it_was_typed(tmp_path: Path) -> None:
    # systemd puts a value of the unit's environment (the app's secrets) where a command line says $NAME or
    # ${NAME}; a doubled dollar is one plain dollar to it.
    from ops_helpers import Sandbox

    box = Sandbox(tmp_path)
    assert box.run("manage.sh", "some_command", "$NAME", "a${NAME}b", "50$", "plain").returncode == 0
    (call,) = (call for call in box.calls() if call.startswith("systemd-run"))
    assert call.endswith("/bin/trailden-web some_command $$NAME a$${NAME}b 50$$ plain")


def test_the_import_of_both_runs_as_a_unit_with_a_fixed_name_and_no_limit_of_time_or_memory(
        tmp_path: Path) -> None:
    # Importer part 4b: a second import of both can't start while one runs (systemd refuses a name in use),
    # and import.sh can ask whether one still runs. The unit has no time or memory limit: the real import
    # and its wait for the worker run as long as they need.
    from ops_helpers import Sandbox

    box = Sandbox(tmp_path)
    assert box.run("manage.sh", "import_both", "--dry-run").returncode == 0
    assert box.run("manage.sh", "merge_audit").returncode == 0
    both, audit = (call for call in box.calls() if call.startswith("systemd-run"))
    assert "--unit=trailden-import-both " in both
    assert "--unit" not in audit
    assert audit.endswith("/bin/trailden-web merge_audit")
    text = (OPS / "manage.sh").read_text()
    for limit in ("RuntimeMaxSec", "MemoryMax", "MemoryHigh", "TimeoutSec", "TasksMax"):
        assert f"property={limit}" not in text, limit
    assert lib('echo "$IMPORT_BOTH_UNIT"', Path("/nonexistent")).stdout.split() == ["trailden-import-both"]


# --- the systemd units ---------------------------------------------------------------------------------

UNITS = OPS / "systemd"


def parse_unit(path: Path) -> dict[str, dict[str, list[str]]]:
    """A systemd unit as {section: {key: [values in order]}}. Fails on a line it does not understand."""
    sections: dict[str, dict[str, list[str]]] = {}
    current: dict[str, list[str]] | None = None
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        assert not line.endswith("\\"), f"line continuation in {path.name}"
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1], {})
            continue
        key, separator, value = line.partition("=")
        assert separator, f"{path.name}: {line}"
        assert current is not None, f"{path.name}: {line}"
        current.setdefault(key, []).append(value)
    return sections


def unit_names() -> list[str]:
    return sorted(path.name for path in UNITS.glob("*.service"))


def test_the_units_exist() -> None:
    # The three long-running ones, and the four oneshots the update path and the timers start (see
    # test_maintenance_units.py for those).
    assert unit_names() == [
        "trailden-backup.service", "trailden-restore-test.service", "trailden-tunnel.service",
        "trailden-update-check.service", "trailden-update.service", "trailden-web.service",
        "trailden-worker.service"]
    text = (OPS / "bootstrap.sh").read_text()
    # The tunnel is not in UNITS: without a token there is no tunnel, and that must not stop the app's steps.
    assert "readonly UNITS=(trailden-web.service trailden-worker.service)" in text


@pytest.mark.parametrize("name", ["trailden-web.service", "trailden-worker.service"])
def test_unit_runs_as_the_app_user_with_its_settings_files(name: str) -> None:
    unit = parse_unit(UNITS / name)
    service = unit["Service"]
    assert service["User"] == ["training"]
    assert service["Group"] == ["training"]
    assert service["WorkingDirectory"] == ["/opt/training/app"]  # root's checkout, not the app's home
    assert service["EnvironmentFile"] == ["/etc/training/secrets.env", "-/etc/training/app.env"]
    assert service["Restart"] == ["always"]
    assert unit["Install"]["WantedBy"] == ["multi-user.target"]
    assert service["ExecStart"][0].startswith("/opt/training/venv/bin/")
    assert service["Environment"] == [
        "DJANGO_SETTINGS_MODULE=trailden_web.settings", "HOME=/var/lib/training", "PYTHONDONTWRITEBYTECODE=1"]
    assert "postgresql.service" in unit["Unit"]["After"][0]


@pytest.mark.parametrize("name", ["trailden-web.service", "trailden-worker.service"])
def test_unit_is_hardened(name: str) -> None:
    service = parse_unit(UNITS / name)["Service"]
    expected = {
        "NoNewPrivileges": "yes", "ProtectSystem": "strict", "ProtectHome": "yes", "PrivateTmp": "yes",
        "PrivateDevices": "yes", "LockPersonality": "yes", "MemoryDenyWriteExecute": "yes",
        "RestrictSUIDSGID": "yes",
        "RestrictRealtime": "yes", "SystemCallArchitectures": "native",
        "RestrictAddressFamilies": "AF_UNIX AF_INET AF_INET6", "UMask": "0027",
        "ReadWritePaths": "/srv/training/data /var/lib/training",
        "ProtectKernelTunables": "yes", "ProtectKernelModules": "yes", "ProtectControlGroups": "yes",
        "RestrictNamespaces": "yes", "SystemCallFilter": "@system-service",
    }
    for key, value in expected.items():
        assert service[key] == [value], key
    # The folder root keeps the status page's files in is only read by the app: never writable for it.
    assert "/var/lib/trailden-state" not in service["ReadWritePaths"][0]


@pytest.mark.parametrize("name", ["trailden-web.service", "trailden-worker.service"])
def test_unit_holds_no_secret(name: str) -> None:
    text = (UNITS / name).read_text()
    # A key made by secrets.token_urlsafe is 40 or more of these characters in a row.
    assert not re.search(r"[A-Za-z0-9_-]{40,}", text), "a long random-looking value"
    for line in text.splitlines():
        if line.startswith("Environment="):
            assert not re.search(r"SECRET|KEY|TOKEN|PASSWORD|PASS=", line, re.IGNORECASE), line


def test_the_web_unit_listens_on_this_machine_only() -> None:
    command = parse_unit(UNITS / "trailden-web.service")["Service"]["ExecStart"][0].split()
    assert command[0] == "/opt/training/venv/bin/gunicorn"
    assert "trailden_web.wsgi:application" in command
    assert command[command.index("--bind") + 1] == "127.0.0.1:8000"
    assert command.count("--bind") == 1
    text = (UNITS / "trailden-web.service").read_text()
    for wrong in ("0.0.0.0", "[::", "::1", "unix:", "-b "):  # noqa: S104 (looking for it, not binding to it)
        assert wrong not in text, wrong
    assert command[command.index("--workers") + 1] == "2"
    assert "--no-control-socket" in command  # the default socket would be written under HOME
    assert "--forwarded-allow-ips=" in command  # empty: no header can say "this request was https"
    assert not [part for part in command if part.startswith(("--access-log", "--log-file", "--error-log"))]


def test_the_worker_unit_runs_the_procrastinate_worker() -> None:
    command = parse_unit(UNITS / "trailden-worker.service")["Service"]["ExecStart"][0]
    assert command == "/opt/training/venv/bin/trailden-web procrastinate worker"


def test_unit_paths_agree_with_lib_sh(tmp_path: Path) -> None:
    result = run_bash(
        f"source {OPS / 'lib.sh'}; echo \"$VENV $APP_HOME $SECRETS $APP_ENV $WEB_PORT $SRV $CODE_DIR\"",
        Path("/etc/training"))
    venv, home, secrets, app_env, port, srv, code = result.stdout.split()
    service = parse_unit(UNITS / "trailden-web.service")["Service"]
    assert service["ExecStart"][0].startswith(venv + "/bin/gunicorn")
    assert service["WorkingDirectory"] == [code]
    assert f"HOME={home}" in service["Environment"]
    assert service["EnvironmentFile"] == [secrets, "-" + app_env]
    assert f"127.0.0.1:{port}" in service["ExecStart"][0]
    assert service["ReadWritePaths"] == [f"{srv}/data {home}"]


def _inside(path: str, folder: str) -> bool:
    """Whether ``path`` is ``folder`` or somewhere below it."""
    inner, outer = PurePosixPath(path), PurePosixPath(folder)
    return inner == outer or outer in inner.parents


def _app_writable(service: dict[str, list[str]]) -> list[str]:
    """The folders the app user can write: the unit's own ReadWritePaths, and always its home and the data
    dataset (lib.sh's values, with no test override)."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("TRAINING_")}
    reply = subprocess.run(["bash", "-c", f"source {OPS / 'lib.sh'}; echo \"$APP_HOME $SRV/data\""],  # noqa: S603, S607
                           env=env, capture_output=True, text=True, check=True)
    listed = [path.lstrip("-+") for value in service.get("ReadWritePaths", []) for path in value.split()]
    return [*listed, *reply.stdout.split()]


@pytest.mark.parametrize("name", unit_names())
def test_no_unit_starts_in_a_folder_the_app_user_can_write(name: str) -> None:
    # gunicorn runs ./gunicorn.conf.py from its working directory and puts that folder first on Python's
    # module search path. In a folder the app user can write, a file left there once would run at every start,
    # also after an update or a rollback. So no unit may start in one, whatever it runs.
    service = parse_unit(UNITS / name)["Service"]
    [working] = service.get("WorkingDirectory", ["/"])  # systemd starts a system service in / by default
    working = working.removeprefix("-")
    assert working.startswith("/"), working  # "~" would be the user's home
    for folder in _app_writable(service):
        assert not _inside(working, folder), f"{name} starts in {working}, which is inside {folder}"


def test_nothing_at_or_below_the_web_apps_working_directory_is_writable_for_it() -> None:
    # The module search path starts at the working directory: no part of that tree may be the app's to
    # write.
    service = parse_unit(UNITS / "trailden-web.service")["Service"]
    [working] = service["WorkingDirectory"]
    for folder in _app_writable(service):
        assert not _inside(folder, working), f"{folder} is inside the working directory {working}"
    assert "--chdir" not in service["ExecStart"][0]  # gunicorn's own switch would move it again
    assert "--pythonpath" not in service["ExecStart"][0]
    # HOME stays the app's own folder: the Garmin token cache is kept there, by name.
    assert "HOME=/var/lib/training" in service["Environment"]


@pytest.mark.skipif(shutil.which("systemd-analyze") is None, reason="systemd-analyze is not installed")
def test_systemd_accepts_the_units() -> None:
    """systemd 255 knows every directive. The two complaints left are about a machine that isn't the NAS."""
    names = [*unit_names(), *sorted(path.name for path in [*UNITS.glob("*.path"), *UNITS.glob("*.timer")])]
    command = ["systemd-analyze", "verify", "--man=no", *(str(UNITS / name) for name in names)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    unexpected = [line for line in (result.stdout + result.stderr).splitlines()
                  if line.strip() and "is not executable: No such file or directory" not in line]
    assert unexpected == []


def _workspace_package_names() -> list[str]:
    import tomllib

    root = tomllib.loads((ROOT / "pyproject.toml").read_text())
    names = []
    for member in root["tool"]["uv"]["workspace"]["members"]:
        project = tomllib.loads((ROOT / member / "pyproject.toml").read_text())
        names.append(project["project"]["name"])
    return names


def test_bootstrap_reinstalls_every_own_package() -> None:
    # uv keeps an installed local package whose version is unchanged, even when its code changed
    # (checked on 5 Dec 2026). Without --reinstall-package an update would keep the old code.
    text = (OPS / "bootstrap.sh").read_text()
    sync = text[text.index("uv sync --locked"):]
    sync = sync[:sync.index(")")]
    names = _workspace_package_names()
    assert len(names) >= 3
    for name in names:
        assert f"--reinstall-package {name}" in sync, name
