"""Production and development settings, each loaded in a fresh Python with a controlled environment."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

from trailden_web import envconf

SHOW = """
import importlib, json, sys
m = importlib.import_module(sys.argv[1])
names = ["DEBUG", "ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "CSRF_COOKIE_SECURE", "SESSION_COOKIE_SECURE",
         "SECURE_SSL_REDIRECT", "SECURE_PROXY_SSL_HEADER", "TRAILDEN_ACCESS_TEAM_DOMAIN",
         "TRAILDEN_ACCESS_AUD", "TRAILDEN_ALLOWED_EMAILS", "TRAILDEN_DEV_LOGIN_EMAIL", "TRAILDEN_TEST_SITE",
         "MIDDLEWARE", "TRAILDEN_UPDATE_PRESS_GAP_SECONDS"]
out = {n: getattr(m, n, "<undefined>") for n in names}
out["DATABASE"] = {k: v for k, v in m.DATABASES["default"].items() if k != "OPTIONS"}
out["DATA_DIR"] = str(m.TRAILDEN_DATA_DIR)
out["FILES"] = {n: str(getattr(m, n)) for n in dir(m)
                if n.startswith("TRAILDEN_") and n.endswith(("_FILE", "_DIR", "_MANIFEST"))}
out["COOKIE"] = getattr(m, "CSRF_COOKIE_NAME", None)
print(json.dumps(out))
"""

GOOD_KEY = "k" * 40


def load(module: str, **env: str) -> subprocess.CompletedProcess[str]:
    full = {"PATH": os.environ["PATH"], **env}
    command = [sys.executable, "-I", "-c", SHOW, module]
    return subprocess.run(command, env=full, capture_output=True, text=True, check=False)


def values(module: str, **env: str) -> dict[str, object]:
    reply = load(module, **env)
    assert reply.returncode == 0, reply.stderr
    return json.loads(reply.stdout)  # type: ignore[no-any-return]


# --- production -------------------------------------------------------------------------------------

def test_production_defaults() -> None:
    got = values("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY)
    assert got["DEBUG"] is False
    assert got["ALLOWED_HOSTS"] == ["trailden.wolfsden.zone", "127.0.0.1", "localhost"]
    assert got["CSRF_TRUSTED_ORIGINS"] == ["https://trailden.wolfsden.zone"]
    assert got["CSRF_COOKIE_SECURE"] is True
    assert got["SESSION_COOKIE_SECURE"] is True
    # Cloudflare ends TLS: no redirect, and no trust in a forwarded "https" claim.
    assert got["SECURE_SSL_REDIRECT"] == "<undefined>" or got["SECURE_SSL_REDIRECT"] is False
    assert got["SECURE_PROXY_SSL_HEADER"] in ("<undefined>", None)
    assert got["DATABASE"]["NAME"] == "training"
    assert got["DATABASE"]["USER"] == "training"
    assert got["DATABASE"]["HOST"] == "/var/run/postgresql"
    assert got["DATABASE"]["PORT"] == ""
    assert got["DATA_DIR"] == "/srv/training/data"
    assert got["TRAILDEN_ACCESS_TEAM_DOMAIN"] is None
    assert got["TRAILDEN_ACCESS_AUD"] is None
    assert got["TRAILDEN_ALLOWED_EMAILS"] == []
    assert got["MIDDLEWARE"][0] == "trailden_web.access.AccessMiddleware"


def test_the_state_files_are_where_the_scripts_leave_them() -> None:
    files = values("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY)["FILES"]
    assert files == {
        "TRAILDEN_BACKUP_DIR": "/srv/training/data/backups",
        "TRAILDEN_BACKUP_MANIFEST": "/var/lib/trailden-state/backups",
        "TRAILDEN_BACKUP_RESULT_FILE": "/var/lib/trailden-state/backup-result",
        "TRAILDEN_DATA_DIR": "/srv/training/data",
        "TRAILDEN_RELEASE_FILE": "/var/lib/trailden-state/release",
        "TRAILDEN_RESTORE_TEST_FILE": "/var/lib/trailden-state/restore-test-result",
        "TRAILDEN_RESULT_DIR": "/var/lib/trailden-state",
        "TRAILDEN_STATE_DIR": "/var/lib/training",
        "TRAILDEN_UPDATE_AVAILABLE_FILE": "/var/lib/trailden-state/update-available",
        "TRAILDEN_UPDATE_CHECK_FILE": "/var/lib/trailden-state/update-check",
        "TRAILDEN_UPDATE_REQUEST_FILE": "/var/lib/training/update-request",
        "TRAILDEN_UPDATE_RESULT_FILE": "/var/lib/trailden-state/update-result",
    }


def test_the_state_files_can_be_moved_by_the_environment() -> None:
    files = values(
        "trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY, TRAILDEN_RESULT_DIR="/x/results",
        TRAILDEN_STATE_DIR="/x/app",
    )["FILES"]
    assert files["TRAILDEN_UPDATE_RESULT_FILE"] == "/x/results/update-result"
    assert files["TRAILDEN_RELEASE_FILE"] == "/x/results/release"
    assert files["TRAILDEN_BACKUP_MANIFEST"] == "/x/results/backups"
    assert files["TRAILDEN_UPDATE_REQUEST_FILE"] == "/x/app/update-request"


def test_the_csrf_cookie_name_is_host_bound_in_production_only() -> None:
    assert values("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY)["COOKIE"] == "__Host-csrftoken"
    assert values("trailden_web.settings_dev")["COOKIE"] is None


def test_the_update_buttons_wait_fifteen_seconds_after_a_press_in_production_and_development() -> None:
    """The test settings switch the gap off (web_test_settings.py): the real number is pinned here."""
    production = values("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY)
    assert production["TRAILDEN_UPDATE_PRESS_GAP_SECONDS"] == 15
    assert values("trailden_web.settings_dev")["TRAILDEN_UPDATE_PRESS_GAP_SECONDS"] == 15


def test_production_reads_its_environment() -> None:
    got = values(
        "trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY,
        TRAILDEN_ALLOWED_HOSTS="App.Example.com, localhost",
        TRAILDEN_ACCESS_TEAM_DOMAIN="MyTeam.cloudflareaccess.com", TRAILDEN_ACCESS_AUD="a" * 64,
        TRAILDEN_ALLOWED_EMAILS="One@Example.invalid, two@example.invalid,one@example.invalid",
        TRAILDEN_DB_NAME="n", TRAILDEN_DB_USER="u", TRAILDEN_DB_HOST="/run/pg", TRAILDEN_DB_PORT="5433",
        TRAILDEN_DATA_DIR="/data")
    assert got["ALLOWED_HOSTS"] == ["app.example.com", "localhost"]
    assert got["CSRF_TRUSTED_ORIGINS"] == ["https://app.example.com"]
    assert got["TRAILDEN_ACCESS_TEAM_DOMAIN"] == "myteam.cloudflareaccess.com"
    assert got["TRAILDEN_ACCESS_AUD"] == "a" * 64
    assert got["TRAILDEN_ALLOWED_EMAILS"] == ["one@example.invalid", "two@example.invalid"]
    assert (got["DATABASE"]["NAME"], got["DATABASE"]["USER"], got["DATABASE"]["HOST"],
            got["DATABASE"]["PORT"]) == ("n", "u", "/run/pg", "5433")
    assert got["DATA_DIR"] == "/data"


def test_production_has_no_dev_login_setting() -> None:
    got = values("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY)
    assert got["TRAILDEN_DEV_LOGIN_EMAIL"] == "<undefined>"


@pytest.mark.parametrize("env", [
    {},
    {"TRAILDEN_SECRET_KEY": ""},
    {"TRAILDEN_SECRET_KEY": "   "},
    {"TRAILDEN_SECRET_KEY": "too-short"},
    {"TRAILDEN_SECRET_KEY": envconf.THROWAWAY_SECRET_KEY},
])
def test_production_refuses_to_start_without_a_proper_secret_key(env: dict[str, str]) -> None:
    reply = load("trailden_web.settings", **env)
    assert reply.returncode != 0
    assert "ImproperlyConfigured" in reply.stderr
    assert "TRAILDEN_SECRET_KEY" in reply.stderr


@pytest.mark.parametrize(("value", "found"), [
    (GOOD_KEY, True), ("", False), ("   ", False), ("too-short", False), ("é" * 40, False),
    (envconf.THROWAWAY_ENCRYPTION_KEY, False), (None, False),
])
def test_production_starts_without_an_encryption_key_and_takes_no_bad_one(value: str | None,
                                                                          found: bool) -> None:
    env = {} if value is None else {"TRAILDEN_ENCRYPTION_KEY": value}
    got = envconf.encryption_key(env)
    assert got == (value if found else None)
    assert load("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY, **env).returncode == 0


@pytest.mark.parametrize("value", ["dev@example.invalid", "", "x"])
def test_production_refuses_the_dev_login_even_empty(value: str) -> None:
    reply = load("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY, TRAILDEN_DEV_LOGIN_EMAIL=value)
    assert reply.returncode != 0
    assert "TRAILDEN_DEV_LOGIN_EMAIL must not be set in production" in reply.stderr


@pytest.mark.parametrize(("name", "value"), [
    ("TRAILDEN_ALLOWED_HOSTS", "*"),
    ("TRAILDEN_ALLOWED_HOSTS", ".example.com"),
    ("TRAILDEN_ALLOWED_HOSTS", "https://example.com"),
    ("TRAILDEN_ALLOWED_HOSTS", " , "),
    ("TRAILDEN_ACCESS_TEAM_DOMAIN", "myteam.example.com"),
    ("TRAILDEN_ACCESS_TEAM_DOMAIN", "https://myteam.cloudflareaccess.com"),
    ("TRAILDEN_ACCESS_AUD", "has space and more"),
    ("TRAILDEN_ALLOWED_EMAILS", "not-an-email"),
])
def test_a_wrong_value_stops_the_app_at_start(name: str, value: str) -> None:
    reply = load("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY, **{name: value})
    assert reply.returncode != 0
    assert "ImproperlyConfigured" in reply.stderr


def test_the_console_script_runs_django_check_with_production_settings() -> None:
    code = "from trailden_web.manage import main; main(['trailden-web', 'check'])"
    env = {"PATH": os.environ["PATH"], "TRAILDEN_SECRET_KEY": GOOD_KEY}
    reply = subprocess.run([sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True,
                           check=False)
    assert reply.returncode == 0, reply.stderr
    assert "no issues" in reply.stdout


# --- development ------------------------------------------------------------------------------------

def test_dev_settings_start_with_an_empty_environment() -> None:
    got = values("trailden_web.settings_dev")
    assert got["DEBUG"] is True
    assert got["ALLOWED_HOSTS"] == ["localhost", "127.0.0.1"]
    # The development server's own origins (8000, and 8102 as web/README.md runs it) and Vite's dev server
    # (5173), so the origin check (origin.py) lets their unsafe requests through (step 7.0, review M4).
    assert got["CSRF_TRUSTED_ORIGINS"] == [
        "http://localhost:8000", "http://127.0.0.1:8000", "http://localhost:8102", "http://127.0.0.1:8102",
        "http://localhost:5173", "http://127.0.0.1:5173"]
    assert got["TRAILDEN_DEV_LOGIN_EMAIL"] is None
    assert got["MIDDLEWARE"][0] == "trailden_web.access.AccessMiddleware"


# A stand-in for /etc/training (the NAS's config folder): the dev settings ask the system whether that path is
# there, and this shim answers from a folder of the test's own. /etc/training itself is never made.
STAND_IN = """
import importlib, os.path, sys
real = os.path.lexists
os.path.lexists = lambda path: real(sys.argv[2]) if os.fspath(path) == "/etc/training" else real(path)
importlib.import_module(sys.argv[1])
print("loaded")
"""


def load_with_stand_in(module: str, stand_in: Path, **env: str) -> subprocess.CompletedProcess[str]:
    full = {"PATH": os.environ["PATH"], **env}
    command = [sys.executable, "-I", "-c", STAND_IN, module, str(stand_in)]
    return subprocess.run(command, env=full, capture_output=True, text=True, check=False)


def test_dev_settings_refuse_to_load_on_the_nas(tmp_path: Path) -> None:
    """Review 3, N1: a stray DJANGO_SETTINGS_MODULE=trailden_web.settings_dev in an env file of the NAS, with
    the dev login's variable, would open the app to everybody Cloudflare lets through. The NAS has
    /etc/training."""
    nas = tmp_path / "etc-training"
    nas.mkdir()
    reply = load_with_stand_in("trailden_web.settings_dev", nas,
                               TRAILDEN_DEV_LOGIN_EMAIL="dev@example.invalid")
    assert reply.returncode != 0
    assert "ImproperlyConfigured" in reply.stderr
    assert "/etc/training" in reply.stderr
    assert "loaded" not in reply.stdout


def test_dev_settings_load_where_there_is_no_nas_folder(tmp_path: Path) -> None:
    reply = load_with_stand_in("trailden_web.settings_dev", tmp_path / "not-there")
    assert reply.returncode == 0, reply.stderr
    assert reply.stdout == "loaded\n"


def test_a_link_where_the_nas_folder_would_be_counts_as_the_nas(tmp_path: Path) -> None:
    link = tmp_path / "etc-training"
    link.symlink_to(tmp_path / "gone")  # a dangling link: still not a developer's machine
    assert load_with_stand_in("trailden_web.settings_dev", link).returncode != 0


def test_production_settings_do_not_mind_the_nas_folder(tmp_path: Path) -> None:
    nas = tmp_path / "etc-training"
    nas.mkdir()
    reply = load_with_stand_in("trailden_web.settings", nas, TRAILDEN_SECRET_KEY=GOOD_KEY)
    assert reply.returncode == 0, reply.stderr


def test_dev_settings_take_their_origins_from_one_variable() -> None:
    got = values("trailden_web.settings_dev", TRAILDEN_DEV_ORIGINS="http://localhost:3000, http://[::1]:5173")
    assert got["CSRF_TRUSTED_ORIGINS"] == ["http://localhost:3000", "http://[::1]:5173"]


@pytest.mark.parametrize("value", ["localhost:5173", "http://localhost:5173/", "http://localhost:5173/api",
                                   "http://LOCALHOST:5173", "*", " , "])
def test_dev_settings_refuse_an_origin_of_the_wrong_shape(value: str) -> None:
    reply = load("trailden_web.settings_dev", TRAILDEN_DEV_ORIGINS=value)
    assert reply.returncode != 0
    assert "TRAILDEN_DEV_ORIGINS" in reply.stderr


def test_production_has_no_dev_origins() -> None:
    got = values("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY, TRAILDEN_DEV_ORIGINS="http://x:1")
    assert got["CSRF_TRUSTED_ORIGINS"] == ["https://trailden.wolfsden.zone"]


def test_dev_settings_take_the_dev_login_and_ignore_other_hosts() -> None:
    got = values("trailden_web.settings_dev", TRAILDEN_DEV_LOGIN_EMAIL="Dev@Example.invalid",
                 TRAILDEN_ALLOWED_HOSTS="evil.example.com")
    assert got["TRAILDEN_DEV_LOGIN_EMAIL"] == "dev@example.invalid"
    assert got["ALLOWED_HOSTS"] == ["localhost", "127.0.0.1"]


def test_dev_settings_refuse_a_dev_login_that_is_not_an_email() -> None:
    reply = load("trailden_web.settings_dev", TRAILDEN_DEV_LOGIN_EMAIL="nope")
    assert reply.returncode != 0
    assert "ImproperlyConfigured" in reply.stderr


# --- the parsing, in this process -------------------------------------------------------------------

@pytest.mark.parametrize("raw", [
    "myteam.example.com", "myteam.cloudflareaccess.com.evil.com", "evilcloudflareaccess.com",
    ".cloudflareaccess.com", "my team.cloudflareaccess.com", "myteam.cloudflareaccess.com/x",
    "myteam.cloudflareaccess.com:443", "user@myteam.cloudflareaccess.com", "a.b.cloudflareaccess.com",
    "-x.cloudflareaccess.com", "myteam.cloudflareaccess.com\n.evil.com",
])
def test_team_domain_shapes_that_are_refused(raw: str) -> None:
    with pytest.raises(ImproperlyConfigured):
        envconf.parse_team_domain(raw)


@pytest.mark.parametrize(("raw", "expected"), [
    ("myteam.cloudflareaccess.com", "myteam.cloudflareaccess.com"),
    ("  My-Team.CloudflareAccess.com ", "my-team.cloudflareaccess.com"),
    ("", None),
    ("  ", None),
])
def test_team_domain_shapes_that_are_accepted(raw: str, expected: str | None) -> None:
    assert envconf.parse_team_domain(raw) == expected


@pytest.mark.parametrize("raw", [None, 5, "", "no-at", "a@b", "a b@example.invalid",
                                 "\u212aim@example.invalid", "a@example.invalid\n", " a@example.invalid",
                                 "x" * 250 + "@example.invalid"])
def test_emails_that_are_refused(raw: object) -> None:
    assert envconf.normalize_email(raw) is None


def test_email_is_lower_cased() -> None:
    assert envconf.normalize_email("Akos.Test+x@Example.INVALID") == "akos.test+x@example.invalid"


def test_emails_in_the_environment_are_trimmed() -> None:
    assert envconf.parse_emails("  A@Example.invalid , b@example.invalid ,, ") == ("a@example.invalid",
                                                                                 "b@example.invalid")


@pytest.mark.parametrize(("parse", "raw"), [
    (envconf.parse_team_domain, "\u212aey.cloudflareaccess.com"),  # the Kelvin sign lower-cases to "k"
    (envconf.parse_team_domain, "\u00a0myteam.cloudflareaccess.com"),  # strip() trims a no-break space
    (envconf.parse_team_domain, "\u00a0"),  # not "not set": it is not plain
    (envconf.parse_audience, "\u00a0abcdefgh12"),
    (envconf.parse_audience, "abcdefgh\u00e912"),
    (envconf.parse_emails, "a@example.invalid,\u00a0b@example.invalid"),
    (envconf.parse_emails, "\u212aim@example.invalid"),
])
def test_the_login_settings_are_plain_ascii(parse: Callable[[str], object], raw: str) -> None:
    # ops/set-config.sh writes these values and only knows ASCII: the app refuses anything else, so a value
    # that script would refuse can never be one the app accepts.
    with pytest.raises(ImproperlyConfigured, match="plain ASCII"):
        parse(raw)
