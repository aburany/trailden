"""The committed build of the pages (step 7.0 phase B): whole, in git, nothing stale, and served with the
exact headers. And the pages' own gates, which need Node (review of 7.0, M1): the types check, vitest passes
(the API's types are the contract's, the client's server paths are the server's), and the committed build is
what the source builds, byte for byte. Without those here, a page step that didn't rebuild would ship the old
pages with every Python gate green."""

from __future__ import annotations

import json
import os
import shutil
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
UI = REPO / "ui"
IMMUTABLE = "private, max-age=31536000, immutable"
# The scripts of ui/package.json this test runs, in this order (each a few seconds).
UI_GATES = ("typecheck", "test", "check:build")


def npm_for(ui: Path) -> str:
    """The npm to run ``ui``'s scripts with. Fails, never skips, when the packages aren't installed: pytest
    runs on the dev box, where they must be (the NAS never runs the tests)."""
    if not (ui / "node_modules" / ".bin" / "vite").is_file():
        pytest.fail(f"{ui}/node_modules is missing (no node_modules/.bin/vite): run `npm ci` in ui/ first. "
                    "The pages' gates (typecheck, vitest, the build check) are part of the tests.")
    npm = shutil.which("npm")
    if npm is None:
        pytest.fail("npm is not on the PATH: the pages' gates (ui/) need Node and npm.")
    return npm


def test_the_pages_gates_pass() -> None:
    """``npm run typecheck``, ``npm test`` and ``npm run check:build`` in ``ui/``, as a person would run them
    (``ui/package.json`` holds the commands). The build check builds into a temporary folder: the committed
    build is never touched."""
    npm = npm_for(UI)
    # npm's update check would ask the registry: nothing here goes to the network.
    env = {**os.environ, "npm_config_update_notifier": "false", "NO_UPDATE_NOTIFIER": "1"}
    for script in UI_GATES:
        reply = subprocess.run([npm, "run", "--silent", script], cwd=UI, env=env, capture_output=True,
                               text=True, check=False, timeout=600)
        output = f"{reply.stdout[-3000:]}\n{reply.stderr[-3000:]}"
        assert reply.returncode == 0, f"npm run {script} failed in ui/ (see ui/README.md):\n{output}"


def test_without_the_packages_the_gates_fail_never_skip(tmp_path: Path) -> None:
    with pytest.raises(pytest.fail.Exception, match=r"run `npm ci` in ui/"):
        npm_for(tmp_path)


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


# What tells the libraries apart in the built code. "zrender" (the marker until step 7c) is in no built file:
# ECharts' code is minified past its name, so that check could never fail. The attribute ECharts puts on a
# chart's element is a string, kept by the minifier.
ECHARTS_MARK = "_echarts_instance_"
MAPLIBRE_MARK = "maplibre"


def manifest_of() -> dict[str, dict[str, object]]:
    return dict(json.loads((FRONTEND / serving.MANIFEST).read_text()))


def static_closure(manifest: dict[str, dict[str, object]], key: str) -> set[str]:
    """The files a manifest entry loads with it: its own and every one it imports, and theirs (not the dynamic
    imports: those load only when the page asks)."""
    found: set[str] = set()
    todo = [key]
    while todo:
        entry = manifest[todo.pop()]
        if entry["file"] in found:
            continue
        found.add(str(entry["file"]))
        todo.extend(str(name) for name in entry.get("imports", []))  # type: ignore[attr-defined]
    return found


def holding(mark: str) -> set[str]:
    return {path.name for path in (FRONTEND / "assets").iterdir()
            if path.suffix in (".js", ".mjs") and mark in path.read_text().lower()}


def test_the_list_page_loads_neither_the_map_nor_the_chart() -> None:
    """MapLibre and ECharts are in chunks of their own, loaded only by the page that draws (review, S9): not
    by the entry (every page) or any page (the list, the calendar, a workout's, the form chart, the records,
    the heatmap), nor by anything they import: the workout page and the heatmap load their map, the workout
    page and the form chart their charts, each as a chunk of its own when it draws. Read on the build, with a
    positive control: each mark is in the chunk that must hold it."""
    manifest = manifest_of()
    echarts, maplibre = holding(ECHARTS_MARK), holding(MAPLIBRE_MARK)
    assert len(echarts) == 1, echarts  # the positive control: found, and in one chunk
    assert maplibre, "MapLibre is in no built file"
    for key in ("index.html", "src/pages/Workouts.tsx", "src/pages/Calendar.tsx", "src/pages/Fitness.tsx",
                "src/pages/Workout.tsx", "src/pages/Records.tsx", "src/pages/Heatmap.tsx"):
        loaded = {Path(name).name for name in static_closure(manifest, key)}
        assert not loaded & echarts, (key, loaded & echarts)
        assert not loaded & maplibre, (key, loaded & maplibre)


def test_maplibre_is_one_chunk_the_two_maps_share() -> None:
    """Step 7c: the workout page's map and the heatmap both import ``map/setup.ts``; MapLibre is one chunk of
    its own that both load (its worker is a file of its own, which no page imports)."""
    manifest = manifest_of()
    (maplibre,) = {name for name in holding(MAPLIBRE_MARK) if name.endswith(".js")}
    for key in ("src/map/RouteMap.tsx", "src/map/HeatmapMap.tsx"):
        assert maplibre in {Path(name).name for name in static_closure(manifest, key)}, key


def test_echarts_is_one_chunk_the_two_charts_share() -> None:
    """Step 7c: the workout page's charts and the form chart both import ``chart/setup.ts``; Vite puts it and
    ECharts in one chunk of its own, which both load (the second chart page would otherwise carry a copy)."""
    manifest = manifest_of()
    (echarts,) = holding(ECHARTS_MARK)
    for key in ("src/chart/WorkoutCharts.tsx", "src/chart/FitnessChart.tsx"):
        assert echarts in {Path(name).name for name in static_closure(manifest, key)}, key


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
