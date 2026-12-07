"""The API's contract and its code: ``web/openapi.json`` is the API, every answer it declares is JSON or a
204, every operation signs in the one way, every float it takes is finite, and the API's code reads through
the readers and the one clock only."""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from api_probe_urls import probe as probe_api
from ninja import NinjaAPI, Schema
from pydantic import BaseModel

import trailden_web.api as api_package
from trailden_web.api import PREFIX, api
from trailden_web.api.core import SignedIn
from trailden_web.api.schemas import Finite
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


def test_every_answer_the_contract_declares_is_json_or_a_204() -> None:
    """The fetch wrapper (ui/src/api/client.ts) reads every answer as JSON, except a 204, which has no body
    (review of 7.0, S2). Any other kind of answer must be thought about there first."""
    schema = json.loads(CONTRACT.read_text())
    seen = 0
    for path, entry in schema["paths"].items():
        for method, operation in entry.items():
            for status, answer in operation["responses"].items():
                seen += 1
                if status == "204":
                    assert "content" not in answer, (path, method)
                else:
                    assert set(answer.get("content", {})) == {"application/json"}, (path, method, status)
    assert seen > 0


# --- the operations themselves ----------------------------------------------------------------------------


def operations_of(which: NinjaAPI) -> list[Any]:
    """The API's operations as Ninja holds them (its mounted routers: ``_get_bound_routers``, what it builds
    its URLs and schema from). Ninja's own name, so the count is held to the schema's: a Ninja that changed it
    fails here, never silently checks nothing."""
    found = [operation for bound in which._get_bound_routers() for view in bound.path_operations.values()
             for operation in view.operations]
    in_schema = sum(len(entry) for entry in which.get_openapi_schema(path_prefix="/x/")["paths"].values())
    assert len(found) == in_schema > 0
    return found


@pytest.mark.parametrize("which", [api, probe_api], ids=["the-api", "the-probe-api"])
def test_every_operation_signs_in_the_one_way(which: NinjaAPI) -> None:
    """Every operation runs ``SignedIn`` (the athlete, and the CSRF token on an unsafe call), the API's own:
    ``auth=None`` on an operation or a router would turn both off (review of 7.0, M2)."""
    for operation in operations_of(which):
        assert len(operation.auth_callbacks) == 1, operation.operation_id
        assert operation.auth_callbacks[0] is which.auth[0], operation.operation_id
        assert isinstance(which.auth[0], SignedIn)


def _api_sources() -> list[tuple[Path, ast.Module]]:
    root = Path(api_package.__file__).parent
    return [(p, ast.parse(p.read_text())) for p in sorted(root.rglob("*.py"))]


def test_no_router_or_operation_in_the_api_passes_auth() -> None:
    """The sign-in is set once, by ``make_api`` (``auth=SignedIn()``). Any other ``auth=`` in ``api/`` (a
    router's, an operation's, ``add_router``'s) is refused, whatever its value: it would replace that one."""
    found, allowed = [], []
    for path, tree in _api_sources():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg != "auth":
                    continue
                value = keyword.value
                if (path.name == "core.py" and isinstance(node.func, ast.Name)
                        and node.func.id == "TraildenAPI" and isinstance(value, ast.Call)
                        and isinstance(value.func, ast.Name) and value.func.id == "SignedIn"
                        and not value.args and not value.keywords):
                    allowed.append(f"{path.name}:{node.lineno}")
                else:
                    found.append(f"{path.name}:{node.lineno} auth={ast.unparse(value)}")
    assert len(allowed) == 1  # make_api's own: the check would see nothing if it didn't find this
    assert found == []


# --- floats -----------------------------------------------------------------------------------------------


def _schema_nodes(node: object) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _schema_nodes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _schema_nodes(value)


def floats_of(model: type[BaseModel]) -> list[bool]:
    """For every float a model (and what it nests) takes: whether it is finite only. Read from pydantic's core
    schema, the rules it validates with: the OpenAPI schema says "number" either way."""
    schema = model.__pydantic_core_schema__
    assert isinstance(schema, dict), model
    return [node.get("allow_inf_nan") is False for node in _schema_nodes(schema)
            if node.get("type") == "float"]


def test_no_input_takes_a_bare_float() -> None:
    """Every float an endpoint takes, in a body, a query or a path, is ``schemas.Finite`` (review of 7.0, S4).
    Answers may hold plain floats: the renderer refuses NaN and infinity there (a 500)."""
    bare = [operation.operation_id for operation in operations_of(api) for model in operation.models
            if not all(floats_of(model))]
    assert bare == []


class _Bare(Schema):
    x: float


class _Fine(Schema):
    x: Finite
    xs: list[Finite]
    maybe: Finite | None = None
    by_key: dict[str, Finite] = {}  # noqa: RUF012


class _NestsBare(Schema):
    inner: _Bare


@pytest.mark.parametrize(("model", "expected"), [
    (_Bare, [False]), (_Fine, [True, True, True, True]), (_NestsBare, [False]),
])
def test_the_float_check_tells_finite_from_bare(model: type[BaseModel], expected: list[bool]) -> None:
    assert floats_of(model) == expected


def test_the_float_check_sees_the_floats_of_an_operation() -> None:
    """The probe API takes a ``Finite`` in a body and in a query: the check finds both, through Ninja's
    parameter models (a query's Annotated type must keep its rule)."""
    found = {operation.operation_id: [ok for model in operation.models for ok in floats_of(model)]
             for operation in operations_of(probe_api)}
    assert found["probe_measure"] == [True]
    assert found["probe_finite"] == [True]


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
