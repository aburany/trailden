"""Every route is behind the login. The walk finds routes by itself, so a new one cannot slip through."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator

import pytest
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver
from pytest_django.fixtures import Settings

METHODS = ["get", "head", "post", "put", "patch", "delete", "options"]
SAMPLE = {"int": "1", "str": "x", "slug": "x", "uuid": str(uuid.UUID(int=1)), "path": "x/y"}
OPEN = ("get", "/healthz")


def _walk(patterns: list[URLPattern | URLResolver], prefix: str = "") -> Iterator[str]:
    for pattern in patterns:
        route = prefix + str(pattern.pattern)
        if isinstance(pattern, URLResolver):
            yield from _walk(pattern.url_patterns, route)
        else:
            yield route


def _path_of(route: str) -> str:
    """A concrete path for a route. Fails (never skips) for a route this walk can't turn into one."""
    def fill(match: re.Match[str]) -> str:
        converter = match.group(1) or "str"
        if converter not in SAMPLE:
            pytest.fail(f"the route walk has no sample for converter '{converter}' in {route!r}")
        return SAMPLE[converter]

    path = "/" + re.sub(r"<(?:(\w+):)?\w+>", fill, route)
    if re.search(r"[\^$()\[\]?*+\\|]", path):
        pytest.fail(f"the route walk can't build a path for the pattern {route!r}")
    return path


def all_paths() -> list[str]:
    return sorted({_path_of(route) for route in _walk(get_resolver().url_patterns)})


def test_the_walk_finds_the_known_routes() -> None:
    assert {"/", "/healthz", "/status"} <= set(all_paths())


@pytest.mark.parametrize("method", METHODS)
def test_every_route_refuses_a_request_without_a_token(client: Client, method: str) -> None:
    for path in [*all_paths(), "/no/such/page", "/static/x.css", "/admin/", "/api/"]:
        if (method, path) == OPEN:
            continue
        response = getattr(client, method)(path)
        assert response.status_code == 403, (method, path)


def test_every_route_says_503_while_the_login_is_not_configured(client: Client,
                                                                settings: Settings) -> None:
    settings.TRAILDEN_ACCESS_TEAM_DOMAIN = None
    for path in all_paths():
        if path == "/healthz":
            continue
        assert client.get(path).status_code == 503, path


def test_the_login_check_comes_first() -> None:
    from django.conf import settings

    assert settings.MIDDLEWARE[0] == "trailden_web.access.AccessMiddleware"
