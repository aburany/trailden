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
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import pytest
from access_helpers import OWNER, FakeCloudflare, KeyPair, keys_reply, make_key, token_for
from api_helpers import ApiClient, History, Workout, history_plan, load_history
from django.db import connection

from trailden_web import access, clock, status
from trailden_web.core.models import Athlete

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


@pytest.fixture
def restart_postgres(private_postgres: Path) -> Callable[[], None]:
    """Starts the throwaway server again, as a power cut would: every connection is cut. For a test that
    commits (``transaction=True``)."""
    def restart() -> None:
        with connection.cursor() as cursor:
            cursor.execute("SHOW data_directory")
            data = Path(cursor.fetchone()[0])
        assert data.parent.name.startswith("tdpgdata")  # ours, never another one
        connection.close()
        _run([str(_postgres_bin() / "pg_ctl"), "-D", str(data), "-m", "immediate", "-w", "-t", "60",
              "-l", str(private_postgres / "pg.log"), "restart"], "pg_ctl restart")

    return restart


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


@pytest.fixture(autouse=True)
def _the_build_reads_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    """The status code asks whether the built pages are whole (problem "build_incomplete"). The test settings
    point at no build (``web_test_settings``: the serving tests plant their own), so by default the reading
    says "whole", and a status test isn't about the build unless it says so. Tests of the reading itself put
    the real ``status.read_build`` back (imported at the top of their module, before this runs)."""
    monkeypatch.setattr(status, "read_build", lambda: True)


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


# --- the API (step 7.0) ------------------------------------------------------------------------------------


@pytest.fixture
def owner(db: None) -> Athlete:
    """The athlete of the signed-in address (``signed_in``): the one an API test must store its rows for. An
    athlete of another address would see none of them, and an API test could pass on no data (review, M6)."""
    athlete, _ = Athlete.objects.get_or_create(email=OWNER)
    return athlete


@pytest.fixture
def api(signed_in: dict[str, str], owner: Athlete) -> ApiClient:
    """The API as the signed-in owner, the CSRF token on every unsafe call (``api_helpers.ApiClient``)."""
    return ApiClient(signed_in)


@pytest.fixture(scope="session")
def made_up_plan() -> tuple[Workout, ...]:
    """The made-up history, made once per test session (``api_helpers.history_plan``)."""
    return history_plan()


@pytest.fixture
def history(owner: Athlete, made_up_plan: tuple[Workout, ...]) -> History:
    """The made-up history stored for the owner, inside the test's own transaction. Written straight into the
    tables (a few milliseconds): committed rows shared by the whole session would be wiped by the tests that
    flush the database, and would show up in tests that expect empty tables."""
    return load_history(owner, made_up_plan)


@pytest.fixture
def clock_at(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """Set the app's clock (``trailden_web.clock.now``) to a moment of the test's choosing."""

    def set_to(moment: datetime) -> None:
        if moment.tzinfo is None:
            raise ValueError("an aware moment")
        monkeypatch.setattr(clock, "now", lambda: moment)

    return set_to
