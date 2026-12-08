"""The login check on real requests: header, cookie, configuration, dev login, database."""

from __future__ import annotations

import threading
import time

import pytest
from access_helpers import OWNER, FakeCloudflare, KeyPair, claims, keys_reply, token_for
from django.db import OperationalError
from django.template.loader import render_to_string
from django.test import Client
from pytest_django.fixtures import Settings

from trailden_web import access
from trailden_web.core.models import Athlete


@pytest.fixture
def cloud(monkeypatch: pytest.MonkeyPatch, key_a: KeyPair) -> FakeCloudflare:
    fake = FakeCloudflare(body=keys_reply(key_a))
    monkeypatch.setattr(access, "urllib_transport", fake)
    return fake


@pytest.mark.django_db
def test_a_valid_token_shows_the_home_page(client: Client, cloud: FakeCloudflare, key_a: KeyPair) -> None:
    response = client.get("/", headers={"Cf-Access-Jwt-Assertion": token_for(key_a)})
    assert response.status_code == 200
    text = response.content.decode()
    assert "Trailden" in text
    assert f"Signed in as {OWNER}." in text
    assert "no-store" in response["Cache-Control"]
    assert Athlete.objects.get().email == OWNER


@pytest.mark.django_db
def test_the_same_person_is_one_athlete_whatever_the_case(client: Client, cloud: FakeCloudflare,
                                                          key_a: KeyPair) -> None:
    for email in (OWNER, "OWNER@Example.Invalid"):
        token = token_for(key_a, claims(email=email))
        assert client.get("/", headers={"Cf-Access-Jwt-Assertion": token}).status_code == 200
    assert Athlete.objects.count() == 1


def test_the_home_page_escapes_the_email() -> None:
    page = render_to_string("home.html", {"email": "<script>alert(1)</script>@example.invalid"})
    assert "<script>" not in page
    assert "&lt;script&gt;" in page


def test_no_token_is_403_with_a_bare_page(client: Client, cloud: FakeCloudflare) -> None:
    response = client.get("/")
    assert response.status_code == 403
    assert response.content == b"Forbidden\n"
    assert response["Content-Type"].startswith("text/plain")
    assert response["Cache-Control"] == "no-store"
    assert cloud.calls == []  # no token, so no reason to ask Cloudflare for keys


def test_the_cookie_is_never_used(client: Client, cloud: FakeCloudflare, key_a: KeyPair) -> None:
    token = token_for(key_a)
    client.cookies["CF_Authorization"] = token
    assert client.get("/").status_code == 403
    assert cloud.calls == []


def test_a_token_in_the_wrong_header_is_not_used(client: Client, cloud: FakeCloudflare,
                                                 key_a: KeyPair) -> None:
    token = token_for(key_a)
    assert client.get("/", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert client.get("/", headers={"X-Access-Token": token}).status_code == 403


def test_a_bad_token_is_403(client: Client, cloud: FakeCloudflare, key_a: KeyPair) -> None:
    token = token_for(key_a, claims(email="someone-else@example.invalid"))
    response = client.get("/", headers={"Cf-Access-Jwt-Assertion": token})
    assert response.status_code == 403
    assert response.content == b"Forbidden\n"


def test_keys_that_cannot_be_fetched_are_503(client: Client, cloud: FakeCloudflare, key_a: KeyPair) -> None:
    cloud.fail = True
    response = client.get("/", headers={"Cf-Access-Jwt-Assertion": token_for(key_a)})
    assert response.status_code == 503
    assert response.content == b"Login check unavailable\n"


@pytest.mark.parametrize(
    "name", ["TRAILDEN_ACCESS_TEAM_DOMAIN", "TRAILDEN_ACCESS_AUD", "TRAILDEN_ALLOWED_EMAILS"])
def test_not_configured_is_503_for_everything_but_the_health_check(
        client: Client, settings: Settings, key_a: KeyPair, name: str) -> None:
    setattr(settings, name, () if name == "TRAILDEN_ALLOWED_EMAILS" else None)
    for path in ("/", "/anything"):
        response = client.get(path, headers={"Cf-Access-Jwt-Assertion": token_for(key_a)})
        assert response.status_code == 503
        assert response.content == b"Login not configured yet\n"


@pytest.mark.django_db
def test_a_database_that_fails_is_503_not_a_pass(client: Client, cloud: FakeCloudflare, key_a: KeyPair,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise OperationalError("down")

    monkeypatch.setattr(Athlete.objects, "get_or_create", broken)
    response = client.get("/", headers={"Cf-Access-Jwt-Assertion": token_for(key_a)})
    assert response.status_code == 503
    assert response.content == b"Login check unavailable\n"


# --- the developer's login --------------------------------------------------------------------------

@pytest.mark.django_db
def test_dev_login_works_with_debug_and_the_setting(client: Client, settings: Settings) -> None:
    settings.DEBUG = True
    settings.TRAILDEN_DEV_LOGIN_EMAIL = "dev@example.invalid"
    response = client.get("/")  # no token, and the fake network would refuse any download
    assert response.status_code == 200
    assert "Signed in as dev@example.invalid." in response.content.decode()


@pytest.mark.django_db
def test_dev_login_does_not_need_the_cloudflare_settings(client: Client,
                                                         settings: Settings) -> None:
    settings.DEBUG = True
    settings.TRAILDEN_DEV_LOGIN_EMAIL = "dev@example.invalid"
    settings.TRAILDEN_ACCESS_TEAM_DOMAIN = None
    assert client.get("/").status_code == 200


def test_dev_login_is_off_without_debug(client: Client, settings: Settings) -> None:
    settings.DEBUG = False
    settings.TRAILDEN_DEV_LOGIN_EMAIL = "dev@example.invalid"
    assert client.get("/").status_code == 403


def test_dev_login_is_off_without_the_setting(client: Client, settings: Settings) -> None:
    settings.DEBUG = True
    assert not hasattr(settings, "TRAILDEN_DEV_LOGIN_EMAIL")  # only settings_dev defines it
    assert client.get("/").status_code == 403


@pytest.mark.parametrize("value", ["", None, "not an email"])
def test_dev_login_is_off_for_an_unusable_value(client: Client, settings: Settings,
                                                value: object) -> None:
    settings.DEBUG = True
    settings.TRAILDEN_DEV_LOGIN_EMAIL = value
    assert client.get("/").status_code == 403


def test_a_real_token_is_still_checked_when_dev_login_is_off(client: Client, cloud: FakeCloudflare,
                                                             key_a: KeyPair) -> None:
    token = token_for(key_a, claims(email="someone-else@example.invalid"))
    assert client.get("/", headers={"Cf-Access-Jwt-Assertion": token}).status_code == 403


# --- a keys download that never ends (review 3, A2) ---------------------------------------------------------


def test_a_keys_download_that_trickles_on_is_the_promised_503_not_gunicorns_500(
        client: Client, monkeypatch: pytest.MonkeyPatch, key_a: KeyPair) -> None:
    release = threading.Event()

    def trickling(method: str, url: str, headers: object, *, stage: str, max_bytes: int,
                  timeout: float) -> object:
        release.wait(5)  # in the real case: a piece every few seconds, each read well inside its own timeout
        return FakeCloudflare(body=keys_reply(key_a))(method, url, {}, stage=stage, max_bytes=max_bytes,
                                                      timeout=timeout)

    monkeypatch.setattr(access, "urllib_transport", trickling)
    monkeypatch.setattr(access, "KEYS_DEADLINE_S", 0.3, raising=False)
    started = time.monotonic()
    try:
        response = client.get("/", headers={"Cf-Access-Jwt-Assertion": token_for(key_a)})
    finally:
        release.set()
    assert time.monotonic() - started < 2.0
    assert (response.status_code, response.content) == (503, b"Login check unavailable\n")
