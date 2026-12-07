"""The API's contract and its code: ``web/openapi.json`` is the API, and the API's code reads through the
readers and the one clock only."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import trailden_web.api as api_package
from trailden_web.api import PREFIX, api
from trailden_web.core.management.commands.openapi_schema import schema_text

CONTRACT = Path(__file__).resolve().parents[1] / "openapi.json"
REGENERATE = ("DJANGO_SETTINGS_MODULE=trailden_web.settings_dev .venv/bin/trailden-web openapi_schema "
              "> web/openapi.json")


def test_the_committed_contract_is_the_api() -> None:
    """The front end's types are made from the file (ui/): it must be the API, not last month's."""
    committed = json.loads(CONTRACT.read_text())
    assert committed == json.loads(json.dumps(api.get_openapi_schema(path_prefix=PREFIX))), (
        f"web/openapi.json is not the API any more. Write it again: {REGENERATE}")
    assert CONTRACT.read_text() == schema_text()  # byte for byte, as the command writes it


def test_the_contract_promises_the_error_shape_on_every_operation() -> None:
    schema = json.loads(CONTRACT.read_text())
    for path, entry in schema["paths"].items():
        for method, operation in entry.items():
            for status in ("403", "500"):
                assert operation["responses"][status]["content"]["application/json"]["schema"] == {
                    "$ref": "#/components/schemas/Error"}, (path, method, status)
    assert schema["components"]["schemas"]["Error"]["required"] == ["code"]


def _api_sources() -> list[tuple[Path, ast.Module]]:
    root = Path(api_package.__file__).parent
    return [(p, ast.parse(p.read_text())) for p in sorted(root.rglob("*.py"))]


def test_the_api_calls_readers_never_the_orm() -> None:
    """Endpoints read through ``training/*_read.py`` and ``days.py``: the rules of which sport, which day and
    which numbers live there, once (review, M5a)."""
    found = []
    for path, tree in _api_sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("objects", "_default_manager"):
                found.append(f"{path.name}:{node.lineno} .{node.attr}")
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            if node.module == "trailden_web.core.models" and {a.name for a in node.names} == {"Athlete"}:
                continue  # the sign-in's type only
            if node.module.endswith(".models") or node.module.startswith("django.db"):
                found.append(f"{path.name}:{node.lineno} from {node.module}")
    assert len(_api_sources()) >= 4
    assert found == []


def test_the_api_reads_the_one_clock() -> None:
    """``clock.now()`` only, so a test can set the time every endpoint sees (review, S8)."""
    found = []
    for path, tree in _api_sources():
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("now", "today", "utcnow", "localtime")
                    and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "clock")):
                found.append(f"{path.name}:{node.lineno}")
            clocks = ("trailden_web.clock", "django.utils.timezone", "time")
            if isinstance(node, ast.ImportFrom) and node.module in clocks:
                found.append(f"{path.name}:{node.lineno} imports from {node.module} (use clock.now())")
            if isinstance(node, ast.Import) and any(a.name in ("time", "django.utils.timezone")
                                                    for a in node.names):
                found.append(f"{path.name}:{node.lineno} imports a clock (use clock.now())")
    assert found == []
