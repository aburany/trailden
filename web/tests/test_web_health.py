"""/healthz: the one request that needs no login."""

from __future__ import annotations

import pytest
from access_helpers import FakeCloudflare, KeyPair, keys_reply, token_for
from django.db import OperationalError
from django.test import Client
from pytest_django.fixtures import Settings

from trailden_web import access, views
from trailden_web.core.models import Athlete


@pytest.mark.django_db
def test_healthz_says_ok_and_nothing_else(client: Client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.content == b"ok"
    assert response["Content-Type"].startswith("text/plain")
    assert response["Cache-Control"] == "no-store"
    assert Athlete.objects.count() == 0  # no login, no athlete


@pytest.mark.django_db
def test_healthz_needs_no_login_even_when_the_login_is_not_configured(
        client: Client, settings: Settings) -> None:
    settings.TRAILDEN_ACCESS_TEAM_DOMAIN = None
    assert client.get("/healthz").content == b"ok"


@pytest.mark.django_db
def test_healthz_with_a_query_string_is_still_healthz(client: Client) -> None:
    assert client.get("/healthz?x=1").content == b"ok"


def test_healthz_is_503_when_the_database_does_not_answer(client: Client,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def cursor(self) -> None:
            raise OperationalError("secret details that must not be shown")

    monkeypatch.setattr(views, "connection", Broken())
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.content == b"not ok"


@pytest.mark.parametrize("method", ["head", "post", "put", "patch", "delete", "options"])
def test_only_get_is_open(client: Client, method: str) -> None:
    assert getattr(client, method)("/healthz").status_code == 403


@pytest.mark.parametrize(
    "path", ["/healthz/", "/Healthz", "/HEALTHZ", "//healthz", "/healthz/x", "/health", "/healthz.txt"])
def test_only_that_exact_path_is_open(client: Client, path: str) -> None:
    assert client.get(path).status_code == 403


@pytest.mark.django_db
def test_other_methods_with_a_login_get_405_from_the_view(client: Client, monkeypatch: pytest.MonkeyPatch,
                                                          key_a: KeyPair) -> None:
    monkeypatch.setattr(access, "urllib_transport", FakeCloudflare(body=keys_reply(key_a)))
    response = client.post("/healthz", headers={"Cf-Access-Jwt-Assertion": token_for(key_a),
                                                "Origin": "https://trailden.wolfsden.zone"})
    assert response.status_code == 405
