"""The built pages (step 7.0): the files under /assets/ behind the login, the shell, the headers and the
system check that stops ``migrate`` on a broken build. Every build here is planted by the test
(``api_helpers``)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from api_helpers import SCRIPT, SHELL_HTML, STYLE, WORKER, ApiClient, plant_build
from django.core.checks import Error, Warning
from django.test import Client
from pytest_django.fixtures import Settings

from trailden_web import serving
from trailden_web.headers import APP_POLICY, PERMISSIONS_POLICY, STRICT_POLICY

TESTS = Path(__file__).resolve().parent
IMMUTABLE = "private, max-age=31536000, immutable"


@pytest.fixture
def build(tmp_path: Path, settings: Settings) -> Path:
    """A whole build, and the setting pointed at it (before the first request builds the middleware)."""
    root = plant_build(tmp_path / "frontend")
    settings.TRAILDEN_FRONTEND_ROOT = root
    return root


# --- the files under /assets/ ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_built_file_needs_the_login(build: Path, client: Client, signed_in: dict[str, str]) -> None:
    assert client.get("/" + SCRIPT).status_code == 403
    response = Client().get("/" + SCRIPT, headers=signed_in)
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == (build / SCRIPT).read_bytes()  # type: ignore[attr-defined]


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "media_type"), [
    (SCRIPT, 'text/javascript; charset="utf-8"'), (STYLE, 'text/css; charset="utf-8"'),
    (WORKER, 'text/javascript; charset="utf-8"')])  # WhiteNoise quotes the charset (valid HTTP)
def test_a_hashed_file_is_cached_for_a_year_privately_with_the_app_policy(
        build: Path, signed_in: dict[str, str], name: str, media_type: str) -> None:
    response = Client().get("/" + name, headers=signed_in)
    assert response.status_code == 200
    assert response["Cache-Control"] == IMMUTABLE  # never no-store: the header middleware leaves it
    assert response["Content-Type"] == media_type
    assert response["Content-Security-Policy"] == APP_POLICY  # a worker runs under its own file's policy
    assert "Access-Control-Allow-Origin" not in response
    assert response["X-Content-Type-Options"] == "nosniff"  # Django's SecurityMiddleware sees it too
    assert response["Cross-Origin-Resource-Policy"] == "same-origin"
    assert response["Permissions-Policy"] == PERMISSIONS_POLICY


@pytest.mark.django_db
def test_a_conditional_request_is_a_304_with_the_same_cache_header(build: Path,
                                                                   signed_in: dict[str, str]) -> None:
    client = Client()
    first = client.get("/" + SCRIPT, headers=signed_in)
    again = client.get("/" + SCRIPT, headers={**signed_in, "If-None-Match": first["ETag"]})
    assert again.status_code == 304
    assert again["Cache-Control"] == IMMUTABLE
    assert again["Content-Security-Policy"] == APP_POLICY


@pytest.mark.django_db
def test_a_file_without_a_hash_is_asked_for_again_each_time(build: Path, signed_in: dict[str, str]) -> None:
    (build / "assets" / "plain.txt").write_text("made up\n")
    response = Client().get("/assets/plain.txt", headers=signed_in)
    assert response.status_code == 200
    assert response["Cache-Control"] == "private, no-cache"


@pytest.mark.django_db
@pytest.mark.parametrize("path", [
    "/assets/index-Zz9_Zz9z.js", "/assets/", "/assets", "/assets/../index.html",
    "/assets/.vite/manifest.json"])
def test_a_missing_file_under_assets_is_a_404_never_the_shell(build: Path, signed_in: dict[str, str],
                                                              path: str) -> None:
    """A tab open across an update asks for chunks the new build doesn't have: it must get an error (the
    page reloads, S5), not the shell with a 200."""
    response = Client().get(path, headers=signed_in)
    assert response.status_code == 404, path
    assert b"<div id=\"root\">" not in response.content
    assert "immutable" not in response.get("Cache-Control", "")


@pytest.mark.django_db
def test_the_shell_and_the_manifest_are_never_served_as_files(build: Path, signed_in: dict[str, str]) -> None:
    manifest = Client().get("/.vite/manifest.json", headers=signed_in)
    assert b"isEntry" not in manifest.content  # the path is a client route: it gets the shell, not the file
    shell = Client().get("/index.html", headers=signed_in)
    assert shell["Cache-Control"] == "no-cache"  # from the view, never WhiteNoise's immutable answer


# --- the shell -------------------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/", "/workouts", "/workouts/12/map", "/fitness?scope=all", "/statusx"])
def test_every_other_get_is_the_shell(build: Path, signed_in: dict[str, str], path: str) -> None:
    response = Client().get(path, headers=signed_in)
    assert response.status_code == 200
    assert response.content.decode() == SHELL_HTML
    assert response["Content-Type"] == "text/html; charset=utf-8"
    assert response["Cache-Control"] == "no-cache"
    assert response["Content-Security-Policy"] == APP_POLICY
    assert response["X-Frame-Options"] == "DENY"


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/status/", "/status/x", "/healthz/", "/healthz/x"])
def test_a_reserved_path_no_route_has_is_a_404(build: Path, signed_in: dict[str, str], path: str) -> None:
    response = Client().get(path, headers=signed_in)
    assert response.status_code == 404
    assert response["Content-Security-Policy"] == STRICT_POLICY


@pytest.mark.django_db
def test_the_shell_answers_get_only(build: Path, signed_in: dict[str, str]) -> None:
    assert Client().post("/workouts", headers=signed_in).status_code == 405


@pytest.mark.django_db
def test_without_a_build_the_shell_is_a_server_page_that_says_so(client: Client,
                                                                 signed_in: dict[str, str]) -> None:
    for path in ("/", "/workouts/12"):
        response = client.get(path, headers=signed_in)
        assert response.status_code == 200
        page = response.content.decode()
        assert "The pages aren't built yet" in page
        assert '<a href="/status">Status</a>' in page
        assert "no-store" in response["Cache-Control"]
        assert response["Content-Security-Policy"] == STRICT_POLICY  # a server page: no script


# --- the headers everywhere else ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_exact_cache_header_of_a_json_answer_and_of_the_status_page(api: ApiClient) -> None:
    answer = api.get("me")
    assert answer["Cache-Control"] == "no-store"
    assert answer["Content-Security-Policy"] == STRICT_POLICY
    status = api.client.get("/status", headers=api.headers)
    assert "no-store" in status["Cache-Control"]
    assert status["Content-Security-Policy"] == STRICT_POLICY  # its inline <style> is allowed, scripts not
    for response in (answer, status):
        assert response["Permissions-Policy"] == PERMISSIONS_POLICY
        assert response["Cross-Origin-Resource-Policy"] == "same-origin"


def test_the_policies_say_what_the_review_proposed() -> None:
    assert "script-src" not in STRICT_POLICY
    assert "default-src 'none'" in STRICT_POLICY
    assert "unsafe-inline" not in APP_POLICY
    assert "unsafe-eval" not in APP_POLICY
    assert "connect-src 'self' https://tiles.openfreemap.org;" in APP_POLICY
    for policy in (STRICT_POLICY, APP_POLICY):
        assert "frame-ancestors 'none'" in policy
        assert "base-uri 'none'" in policy


def test_the_middleware_order() -> None:
    """The login check first (also pinned in test_web_routes), the origin check second (test_hardening); then
    our headers and Django's, so they see WhiteNoise's answers, which come before everything else."""
    from django.conf import settings

    assert settings.MIDDLEWARE[:5] == [
        "trailden_web.access.AccessMiddleware",
        "trailden_web.origin.TrustedOriginMiddleware",
        "trailden_web.headers.SecurityHeadersMiddleware",
        "django.middleware.security.SecurityMiddleware",
        "trailden_web.serving.AssetsMiddleware",
    ]
    from django.conf import settings as conf

    assert "django.contrib.staticfiles" not in conf.INSTALLED_APPS  # WhiteNoise works without it


@pytest.mark.django_db
def test_in_development_a_new_build_shows_without_a_restart(tmp_path: Path, settings: Settings,
                                                             signed_in: dict[str, str]) -> None:
    settings.DEBUG = True
    settings.TRAILDEN_FRONTEND_ROOT = tmp_path / "frontend"
    client = Client()
    assert client.get("/" + SCRIPT, headers=signed_in).status_code == 404
    plant_build(tmp_path / "frontend")
    response = client.get("/" + SCRIPT, headers=signed_in)
    assert response.status_code == 200
    assert response["Cache-Control"] == IMMUTABLE


# --- the system check --------------------------------------------------------------------------------------


def test_a_whole_build_has_no_problem(tmp_path: Path) -> None:
    assert serving.frontend_problems(plant_build(tmp_path / "f")) == []


def test_no_build_at_all_is_a_problem(tmp_path: Path) -> None:
    """A release without its build must not install (a build is committed from step 7.0 phase B on)."""
    assert serving.frontend_problems(tmp_path / "frontend") == ["there is no build (frontend/ is missing)"]
    (tmp_path / "file").write_text("not a folder")
    assert serving.frontend_problems(tmp_path / "file") == ["there is no build (file/ is missing)"]


@pytest.mark.parametrize(("case", "expected"), [
    ("no shell", "the shell (index.html) is missing"),
    ("no manifest", "the manifest (.vite/manifest.json) is missing"),
    ("a named file is missing", f"{WORKER} is missing"),
    ("the shell names a missing file", "assets/extra-Ab3_Cd9z.js is missing"),
    ("a file outside assets", "favicon.svg is outside assets/: only /assets/ is served"),
    ("a broken manifest", "the manifest can't be read (JSONDecodeError)"),
    ("not a Vite manifest", "the manifest can't be read (ValueError)"),
    ("an import the manifest lacks", "the manifest can't be read (ValueError)"),
])
def test_an_incomplete_build_is_a_problem(tmp_path: Path, case: str, expected: str) -> None:
    root = tmp_path / "f"
    if case == "no shell":
        plant_build(root, shell=None)
    elif case == "no manifest":
        plant_build(root)
        (root / ".vite" / "manifest.json").unlink()
    elif case == "a named file is missing":
        plant_build(root, files=(SCRIPT, STYLE))
    elif case == "the shell names a missing file":
        extra = '<script src="/assets/extra-Ab3_Cd9z.js"></script></head>'
        plant_build(root, shell=SHELL_HTML.replace("</head>", extra))
    elif case == "a file outside assets":
        plant_build(root, shell=SHELL_HTML.replace("</head>", '<link rel="icon" href="/favicon.svg"></head>'))
    elif case == "a broken manifest":
        plant_build(root)
        (root / ".vite" / "manifest.json").write_text("{not json")
    elif case == "not a Vite manifest":
        plant_build(root, manifest={"index.html": {"src": "index.html"}})
    else:
        plant_build(root, manifest={"index.html": {"file": SCRIPT, "imports": ["_missing.js"]}})
    assert expected in serving.frontend_problems(root)


def test_the_check_is_an_error_in_production_and_a_warning_in_development(tmp_path: Path,
                                                                          settings: Settings) -> None:
    settings.TRAILDEN_FRONTEND_ROOT = plant_build(tmp_path / "f", files=(SCRIPT, STYLE))
    settings.DEBUG = False
    found = serving.check_frontend()
    assert [type(m) for m in found] == [Error]
    assert found[0].id == "trailden_web.E001"
    assert WORKER in found[0].msg
    settings.DEBUG = True
    assert [(type(m), m.id) for m in serving.check_frontend()] == [(Warning, "trailden_web.W001")]


def test_the_check_is_registered() -> None:
    from django.core.checks import registry

    assert serving.check_frontend in registry.registry.get_checks()


def _command(build: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    """``trailden-web <args>`` under the production settings, the built pages read from ``build`` (a settings
    module of the tests: production has no variable for it), in a fresh Python."""
    code = (f"import sys; sys.path.insert(0, {str(TESTS)!r}); "
            # Never the real systemctl (status-report asks it; migrate and check don't, this makes sure).
            "import django; django.setup(); "
            "import trailden_web.status as status; status.SYSTEMCTL = '/nonexistent/systemctl'; "
            f"from trailden_web.manage import main; main(['trailden-web', *{list(args)!r}])")
    full = {"PATH": os.environ["PATH"], "TRAILDEN_SECRET_KEY": "k" * 40,
            "DJANGO_SETTINGS_MODULE": "production_with_frontend", "TEST_FRONTEND_ROOT": str(build), **env}
    return subprocess.run([sys.executable, "-I", "-c", code], env=full, capture_output=True, text=True,
                          check=False, timeout=120)


def _migrate(build: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _command(build, env, "migrate", "--noinput")


def test_migrate_refuses_a_broken_build_before_it_touches_the_database(tmp_path: Path) -> None:
    """The setup of a release runs ``trailden-web migrate`` (ops/bootstrap.sh); a failed step is rolled back
    (ops/update.sh). The database here doesn't exist: the check stops migrate before it would connect."""
    broken_builds = (plant_build(tmp_path / "a", files=(SCRIPT, STYLE)),
                     plant_build(tmp_path / "b", shell=None))
    for broken in (*broken_builds, tmp_path / "none"):
        reply = _migrate(broken, {"TRAILDEN_DB_HOST": str(tmp_path / "no-database-here")})
        assert reply.returncode != 0
        assert "trailden_web.E001" in reply.stderr
        assert "SystemCheckError" in reply.stderr
        assert "connection" not in reply.stderr.lower()  # it never got as far as the database


@pytest.mark.django_db
def test_migrate_runs_with_a_whole_build(tmp_path: Path, private_postgres: Path) -> None:
    from django.db import connection

    reply = _migrate(plant_build(tmp_path / "ok"), {
        "TRAILDEN_DB_HOST": str(private_postgres), "TRAILDEN_DB_USER": "trailden",
        "TRAILDEN_DB_NAME": connection.settings_dict["NAME"]})
    assert reply.returncode == 0, reply.stderr[-2000:]
    assert "No migrations to apply" in reply.stdout
    assert "trailden_web.E001" not in reply.stderr


def test_status_report_runs_on_a_broken_build_and_names_it_while_check_still_stops(tmp_path: Path) -> None:
    """A broken build reaches the NAS only after a failed rollback, an interrupted install or a hand change:
    exactly when the report is wanted (review of 7.0, S1). ``status-report`` runs without the system checks
    and says ``build_incomplete``, nothing more; ``check`` (like ``migrate``, above) still stops on it. No
    database here either."""
    broken = plant_build(tmp_path / "MARKER-broken", files=(SCRIPT, STYLE))
    env = {"TRAILDEN_DB_HOST": str(tmp_path / "no-database-here"), "TRAILDEN_DATA_DIR": str(tmp_path),
           "TRAILDEN_RELEASE_FILE": str(tmp_path / "release"), "TRAILDEN_STATE_DIR": str(tmp_path / "state"),
           "TRAILDEN_ENCRYPTION_KEY": "MARKER-a-made-up-key-of-forty-characters"}
    for build in (broken, tmp_path / "MARKER-none"):
        report = _command(build, env, "status-report")
        assert report.returncode == 0, report.stderr[-2000:]
        assert "SystemCheckError" not in report.stderr
        assert "problems: database_down, build_incomplete, login_not_configured, backup_never_ran\n" in (
            report.stdout)
        assert "status: not ok\n" in report.stdout
        everything = report.stdout + report.stderr
        assert "MARKER" not in everything  # no folder or file name, in the report or the log
        assert WORKER not in everything
        checked = _command(build, env, "check")
        assert checked.returncode != 0
        assert "trailden_web.E001" in checked.stderr
    whole = _command(plant_build(tmp_path / "ok"), env, "status-report")
    assert whole.returncode == 0, whole.stderr[-2000:]
    assert "problems: database_down, login_not_configured, backup_never_ran\n" in whole.stdout
    del env["TRAILDEN_ENCRYPTION_KEY"]
    without = _command(plant_build(tmp_path / "ok-too"), env, "status-report")
    assert "backup_never_ran, encryption_key_missing\n" in without.stdout


def test_the_manifest_this_check_reads_is_vites_shape() -> None:
    """Read from Vite's own type (``ManifestChunk``, ui/node_modules/vite) when this was written: file, css,
    assets, imports and dynamicImports are the fields the check reads."""
    manifest = json.loads(json.dumps({"index.html": {"file": SCRIPT, "css": [STYLE], "assets": [WORKER]}}))
    assert sorted(serving._manifest_files(manifest)) == sorted([SCRIPT, STYLE, WORKER])
