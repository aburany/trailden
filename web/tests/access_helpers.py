"""Helpers for the login-check tests: made-up RSA keys, tokens and a fake for Cloudflare's keys reply."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_connectors.http import Response
from trailden_web.access import KEYS_URL

TEAM = "testteam.cloudflareaccess.com"
AUD = "f" * 64
ISSUER = f"https://{TEAM}"
OWNER = "owner@example.invalid"


@dataclass(frozen=True)
class KeyPair:
    kid: str
    private: rsa.RSAPrivateKey

    @property
    def jwk(self) -> dict[str, Any]:
        public = self.private.public_key()
        jwk = json.loads(RSAAlgorithm.to_jwk(public))
        return {**jwk, "kid": self.kid, "use": "sig", "alg": "RS256"}

    @property
    def public_pem(self) -> bytes:
        return self.private.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def make_key(kid: str, bits: int = 2048) -> KeyPair:
    return KeyPair(kid=kid, private=rsa.generate_private_key(public_exponent=65537, key_size=bits))


def keys_reply(*pairs: KeyPair) -> bytes:
    """What Cloudflare answers: the keys, and the same keys as certificates (which we ignore)."""
    cert = {"kid": "ignored", "cert": "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"}
    document = {"keys": [pair.jwk for pair in pairs], "public_cert": cert, "public_certs": [cert]}
    return json.dumps(document).encode()


def claims(**overrides: Any) -> dict[str, Any]:
    """A valid claim set for a person. A value of None removes the claim."""
    now = int(time.time())
    base: dict[str, Any] = {
        "type": "app", "aud": [AUD], "iss": ISSUER, "sub": "0123456789abcdef", "email": OWNER,
        "iat": now - 5, "exp": now + 600,
    }
    base.update(overrides)
    return {name: value for name, value in base.items() if value is not None}


def token_for(pair: KeyPair, payload: Mapping[str, Any] | None = None, *, kid: str | None = None) -> str:
    return jwt.encode(dict(payload if payload is not None else claims()), pair.private, algorithm="RS256",
                      headers={"kid": kid or pair.kid})


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def hand_built_token(header: Mapping[str, Any], payload: Mapping[str, Any], *,
                     key: bytes | None = None) -> str:
    """A token put together by hand, to try algorithms the library refuses to sign with."""
    head = _b64(json.dumps(header).encode())
    body = _b64(json.dumps(dict(payload)).encode())
    signing_input = f"{head}.{body}".encode()
    algorithm = header.get("alg")
    signature = b""
    if algorithm == "HS256":
        assert key is not None
        signature = hmac.new(key, signing_input, hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(signature)}"


@dataclass
class FakeCloudflare:
    """Stands in for the transport: records each call and answers with the next prepared reply."""

    body: bytes = b""
    status: int = 200
    fail: bool = False
    # Whatever should be raised instead of an answer (an error nobody planned for).
    raises: BaseException | None = None
    calls: list[str] = field(default_factory=list)

    def __call__(self, method: str, url: str, headers: Mapping[str, str], *, stage: str, max_bytes: int,
                 timeout: float) -> Response:
        assert method == "GET"
        assert url == KEYS_URL.format(team=TEAM)
        assert timeout <= 10
        self.calls.append(url)
        if self.raises is not None:
            raise self.raises
        if self.fail:
            raise ConnectorError(ErrorCode.NETWORK, stage=stage)
        return Response(status=self.status, body=self.body if self.status == 200 else b"")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now
