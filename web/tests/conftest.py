"""Shared fixtures for the web tests.

``private_postgres`` starts a PostgreSQL 16 of its own in a temporary folder, only when a test needs
the database, and removes it again at the end of the session. It listens on a unix socket in a short
path (the socket path limit is 107 bytes) and on no network port.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from access_helpers import FakeCloudflare, KeyPair, keys_reply, make_key, token_for

from trailden_web import access, status

PG_USER = "trailden"
TRUSTED_ORIGIN = "https://trailden.wolfsden.zone"  # the one origin web_test_settings.py trusts


class RealNetworkAttempt(BaseException):
    """Raised when a test reaches for the real network."""

PG_BIN_CANDIDATES = (Path("/usr/lib/postgresql/16/bin"),)


def _postgres_bin() -> Path:
    candidates = list(PG_BIN_CANDIDATES)
    try:
        reply = subprocess.run(["pg_config", "--bindir"], capture_output=True, text=True, check=True)
        candidates.insert(0, Path(reply.stdout.strip()))
    except (OSError, subprocess.CalledProcessError):
        pass  # no pg_config on the path: the fixed folder is tried
    for folder in candidates:
        if (folder / "initdb").is_file() and (folder / "pg_ctl").is_file():
            return folder
    pytest.fail("PostgreSQL server programs (initdb, pg_ctl) not found: the web tests need PostgreSQL 16")


def _run(command: list[str], what: str) -> None:
    reply = subprocess.run(command, capture_output=True, text=True, check=False)
    if reply.returncode != 0:
        # The server is a throwaway with made-up data, so its own words are safe to show.
        pytest.fail(f"{what} failed:\n{reply.stdout[-1500:]}\n{reply.stderr[-1500:]}")


@pytest.fixture(scope="session")
def private_postgres() -> Iterator[Path]:
    """The folder holding the socket of a throwaway PostgreSQL. Stopped and deleted at the end."""
    bindir = _postgres_bin()
    data_root = Path(tempfile.mkdtemp(prefix="tdpgdata"))
    # A short path: a unix socket's path may be 107 bytes at most.
    socket_root = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"  # noqa: S108 (a private folder is made in it)
    socket_dir = Path(tempfile.mkdtemp(prefix="tdpg", dir=socket_root))
    data = data_root / "db"
    try:
        _run([str(bindir / "initdb"), "-D", str(data), "-U", PG_USER, "--auth=trust", "-E", "UTF8",
              "--locale=C.UTF-8"], "initdb")
        options = f"-k {socket_dir} -c listen_addresses='' -c fsync=off -c synchronous_commit=off"
        _run([str(bindir / "pg_ctl"), "-D", str(data), "-o", options, "-l", str(socket_dir / "pg.log"),
              "-w", "-t", "60", "start"], "pg_ctl start")
        yield socket_dir
    finally:
        if (data / "postmaster.pid").exists():
            subprocess.run([str(bindir / "pg_ctl"), "-D", str(data), "-m", "immediate", "-w", "stop"],
                           capture_output=True, check=False)
        shutil.rmtree(data_root, ignore_errors=True)
        shutil.rmtree(socket_dir, ignore_errors=True)


@pytest.fixture(scope="session")
def django_db_modify_db_settings(django_db_modify_db_settings_parallel_suffix: None,
                                 private_postgres: Path) -> None:
    """Point Django at the throwaway server. Changes the settings in place, before any connection."""
    from django.conf import settings

    database = settings.DATABASES["default"]
    database.update(HOST=str(private_postgres), PORT="", USER=PG_USER)


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """The login check never reaches Cloudflare in a test, and starts every test with no cached keys."""

    def refuse(*args: object, **kwargs: object) -> None:
        # A BaseException on purpose: the login check turns every ordinary exception of a key download into
        # a 503, which would hide this one.
        raise RealNetworkAttempt("a test tried to fetch Cloudflare's keys for real")

    monkeypatch.setattr(access, "urllib_transport", refuse)
    access.clear_verifiers()


@pytest.fixture(autouse=True)
def _no_real_systemctl(monkeypatch: pytest.MonkeyPatch) -> None:
    """The status code asks systemd about the tunnel. A test must not depend on the machine it runs on (the
    answer would differ), so by default there is no systemctl: the tunnel reads "unknown". Tests of the
    reading itself point ``SYSTEMCTL`` at a script of their own."""
    monkeypatch.setattr(status, "SYSTEMCTL", "/nonexistent/systemctl")


@pytest.fixture(scope="session")
def key_a() -> KeyPair:
    return make_key("key-a")


@pytest.fixture(scope="session")
def key_b() -> KeyPair:
    return make_key("key-b")


@pytest.fixture
def signed_in(monkeypatch: pytest.MonkeyPatch, key_a: KeyPair) -> dict[str, str]:
    """The headers of a signed-in owner. Cloudflare's keys come from a fake: nothing goes out."""
    monkeypatch.setattr(access, "urllib_transport", FakeCloudflare(body=keys_reply(key_a)))
    # A browser sends its Origin with every POST; the origin check (origin.py) wants the real site's.
    return {"Cf-Access-Jwt-Assertion": token_for(key_a), "Origin": TRUSTED_ORIGIN}
