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
