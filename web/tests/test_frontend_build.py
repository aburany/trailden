"""The committed build of the pages (step 7.0 phase B): whole, in git, nothing stale, and served with the
exact headers. Fast and without Node. Whether the build is what the source makes needs Node: that is a release
gate (``npm run check:build`` in ``ui/``), not a test."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from django.test import Client
from pytest_django.fixtures import Settings

import trailden_web
from trailden_web import serving
from trailden_web.headers import APP_POLICY

FRONTEND = Path(trailden_web.__file__).resolve().parent / "frontend"
REPO = Path(__file__).resolve().parents[2]
IMMUTABLE = "private, max-age=31536000, immutable"


def tracked() -> set[str]:
    """The build's files git tracks (in its index: committed, or added for the next commit)."""
    reply = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", "--", str(FRONTEND.relative_to(REPO))],
                           capture_output=True, check=True)
    names = [name for name in reply.stdout.decode().split("\0") if name]
    return {str((REPO / name).relative_to(FRONTEND)) for name in names}


def on_disk() -> set[str]:
    return {str(path.relative_to(FRONTEND)) for path in FRONTEND.rglob("*") if path.is_file()}


def test_the_committed_build_is_whole() -> None:
    """The check that stops a release without its build (``migrate``) finds nothing to say."""
    assert serving.frontend_problems(FRONTEND) == []


def test_every_file_of_the_build_is_tracked_by_git() -> None:
    """The NAS installs what git carries: a file only on this machine would be missing there."""
    missing = sorted(set(serving.built_files(FRONTEND)) - tracked())
    assert missing == [], f"not in git: {missing} (git add web/src/trailden_web/frontend)"


def test_the_build_holds_nothing_else() -> None:
    """No stale hashed file of an earlier build, on disk or in git: Vite empties the folder before a build,
    and a file removed from it must leave git too."""
    expected = set(serving.built_files(FRONTEND))
    assert on_disk() == expected
    assert tracked() == expected


def test_the_list_page_loads_neither_the_map_nor_the_chart() -> None:
    """MapLibre and ECharts are in chunks of their own, loaded only by the page that draws (review, S9)."""
    manifest = json.loads((FRONTEND / serving.MANIFEST).read_text())
    entry = manifest["index.html"]
    static = {entry["file"], *(manifest[key]["file"] for key in entry.get("imports", []))}
    for name in static:
        code = (FRONTEND / name).read_text()
        assert "maplibre" not in code.lower(), name
        assert "zrender" not in code.lower(), name


@pytest.mark.django_db
def test_a_real_built_file_and_the_shell_have_the_exact_headers(settings: Settings,
                                                                signed_in: dict[str, str]) -> None:
    """Every file under assets/ (each chunk, style sheet and the map's worker): a name Vite hashed differently
    would silently get ``no-cache`` instead of the year."""
    settings.TRAILDEN_FRONTEND_ROOT = FRONTEND
    assets = [name for name in serving.built_files(FRONTEND) if name.startswith("assets/")]
    assert any(name.endswith(".mjs") for name in assets), "the map's worker is a file of its own"
    client = Client()
    for name in assets:
        response = client.get("/" + name, headers=signed_in)
        assert response.status_code == 200, name
        assert response["Cache-Control"] == IMMUTABLE, name
        assert response["Content-Security-Policy"] == APP_POLICY, name
        assert "Access-Control-Allow-Origin" not in response
    shell = client.get("/", headers=signed_in)
    assert shell.content == (FRONTEND / serving.SHELL).read_bytes()
    assert shell["Cache-Control"] == "no-cache"
    assert shell["Content-Security-Policy"] == APP_POLICY
