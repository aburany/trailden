"""A refusal never shows or logs the token or the email."""

from __future__ import annotations

import logging

import pytest
from access_helpers import FakeCloudflare, KeyPair, claims, keys_reply, make_key, token_for
from django.test import Client

from trailden_web import access

MARKER_EMAIL = "leak-marker-person@example.invalid"


@pytest.fixture
def cloud(monkeypatch: pytest.MonkeyPatch, key_a: KeyPair) -> FakeCloudflare:
    fake = FakeCloudflare(body=keys_reply(key_a))
    monkeypatch.setattr(access, "urllib_transport", fake)
    return fake


def everything_logged(caplog: pytest.LogCaptureFixture) -> str:
    parts: list[str] = []
    for record in caplog.records:
        parts += [record.getMessage(), str(record.msg), str(record.args), record.exc_text or "",
                  str(record.exc_info), repr(vars(record))]
    return "\n".join(parts)


def tokens(key_a: KeyPair) -> dict[str, str]:
    return {
        # Signed by a key Cloudflare never published, claiming the real key's id.
        "bad signature": token_for(make_key("x"), claims(email=MARKER_EMAIL), kid=key_a.kid),
        # Properly signed, but the person is not on the list.
        "email not allowed": token_for(key_a, claims(email=MARKER_EMAIL)),
        "expired": token_for(key_a, claims(email=MARKER_EMAIL, exp=1)),
        "wrong audience": token_for(key_a, claims(email=MARKER_EMAIL, aud=["other"])),
    }


@pytest.mark.parametrize("case", ["bad signature", "email not allowed", "expired", "wrong audience"])
def test_a_refusal_shows_and_logs_neither_token_nor_email(
        client: Client, cloud: FakeCloudflare, key_a: KeyPair, caplog: pytest.LogCaptureFixture,
        case: str) -> None:
    caplog.set_level(logging.DEBUG)
    token = tokens(key_a)[case]
    response = client.get("/", headers={"Cf-Access-Jwt-Assertion": token})
    assert response.status_code == 403

    shown = response.content.decode() + str(dict(response.headers))
    logged = everything_logged(caplog)
    assert any(r.name == "trailden_web.access" for r in caplog.records)  # the refusal was logged
    for secret in (MARKER_EMAIL, "leak-marker", *token.split(".")):
        assert secret not in shown
        assert secret not in logged


def test_a_refusal_is_logged_as_a_reason_code_only(client: Client, cloud: FakeCloudflare, key_a: KeyPair,
                                                   caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="trailden_web.access")
    client.get("/", headers={"Cf-Access-Jwt-Assertion": tokens(key_a)["wrong audience"]})
    messages = [r.getMessage() for r in caplog.records if r.name == "trailden_web.access"]
    assert messages == ["access refused: access_wrong_audience"]


def test_unavailable_checks_leak_nothing_either(client: Client, cloud: FakeCloudflare, key_a: KeyPair,
                                                caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    cloud.fail = True
    token = token_for(key_a, claims(email=MARKER_EMAIL))
    response = client.get("/", headers={"Cf-Access-Jwt-Assertion": token})
    assert response.status_code == 503
    for secret in (MARKER_EMAIL, *token.split(".")):
        assert secret not in response.content.decode()
        assert secret not in everything_logged(caplog)
    assert "access refused: access_keys_unavailable" in everything_logged(caplog)


# --- before the login, only the reason code reaches the log (review 3, A6) --------------------------------


def all_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return list(caplog.records)


@pytest.mark.parametrize("path", ["/MARKER-path-chosen-by-anybody", "/api/v1/MARKER-x", "/status?MARKER=1"])
def test_a_refusal_before_the_login_logs_the_reason_code_and_not_the_path(
        client: Client, cloud: FakeCloudflare, caplog: pytest.LogCaptureFixture, path: str) -> None:
    caplog.set_level(logging.DEBUG)
    assert client.get(path).status_code == 403
    assert [r.getMessage() for r in all_records(caplog)] == ["access refused: access_missing_token"]
    assert "MARKER" not in everything_logged(caplog)


def test_a_503_before_the_login_logs_the_reason_and_the_kind_of_failure_and_not_the_path(
        client: Client, cloud: FakeCloudflare, key_a: KeyPair, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    cloud.fail = True
    response = client.get("/MARKER-path", headers={"Cf-Access-Jwt-Assertion": token_for(key_a)})
    assert response.status_code == 503
    assert [r.getMessage() for r in all_records(caplog)] == [
        "access: the keys download failed (ConnectorError: network_error)",
        "access refused: access_keys_unavailable"]
    assert "MARKER" not in everything_logged(caplog)


def test_a_bad_host_on_the_health_check_is_answered_before_djangos_check_without_a_traceback(
        client: Client, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    response = client.get("/healthz", headers={"Host": "MARKER-host.example"})
    assert (response.status_code, response.content) == (400, b"Bad Request\n")
    assert response["Content-Type"].startswith("text/plain")
    assert response["Cache-Control"] == "no-store"
    assert [r.getMessage() for r in all_records(caplog)] == ["access refused: access_bad_host"]
    assert all(r.exc_info is None for r in all_records(caplog))
    assert "MARKER" not in everything_logged(caplog)


@pytest.mark.django_db
def test_after_the_login_a_bad_host_is_still_refused_and_logged_without_its_text_or_a_traceback(
        client: Client, cloud: FakeCloudflare, key_a: KeyPair, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    headers = {"Cf-Access-Jwt-Assertion": token_for(key_a), "Host": "MARKER-h.example"}
    response = client.get("/", headers=headers)
    assert response.status_code == 400
    found = [r for r in all_records(caplog) if r.name == "django.security.DisallowedHost"]
    assert [(r.levelname, r.getMessage(), r.exc_info) for r in found] == [
        ("ERROR", "Invalid HTTP_HOST header (the value is not logged)", None)]
    assert "MARKER" not in everything_logged(caplog)


@pytest.mark.django_db
def test_after_the_login_django_still_logs_the_path_of_a_404(
        client: Client, cloud: FakeCloudflare, key_a: KeyPair, caplog: pytest.LogCaptureFixture) -> None:
    """Unchanged on purpose: after the login the paths are the owner's own (web/README.md, "The API")."""
    caplog.set_level(logging.DEBUG)
    client.get("/api/v1/no-such-thing", headers={"Cf-Access-Jwt-Assertion": token_for(key_a)})
    assert "Not Found: /api/v1/no-such-thing" in [r.getMessage() for r in all_records(caplog)]
