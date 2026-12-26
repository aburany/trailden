"""Garmin Connect's Personal API: your own account, read only.

Endpoints and the key-for-token exchange follow Garmin's own example client
(github.com/garmin/connect-personal-api-python, Apache-2.0, read at commit 958ef58 on 4 Dec 2026).
We don't use that package: its errors carry the address and Garmin's reply, it can be pointed at
another server by an environment variable, and its newest release is younger than our two-week rule.

- The key is exchanged for a bearer token (a JWT, about 24 hours). The token is cached in a file
  readable by the app user only, and renewed when less than an hour is left.
- A data request refused with 401 gets one retry with a fresh token.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import math
import os
import time
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from trailden_connectors.errors import ConnectorError, ErrorCode, status_error
from trailden_connectors.http import DEFAULT_TIMEOUT_S, Response, Transport, urllib_transport

BASE_URL = "https://personal.connectapi.garmin.com"
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"  # noqa: S105 (a path)
SEARCH_PATH = "/activitylist-service/activities/search/activities"
DOWNLOAD_PATH = "/download-service/files/activity/{activity_id}"

MAX_TOKEN_BYTES = 64 * 1024
MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024  # the engine's own input limit
REFRESH_WINDOW_S = 60 * 60


class GarminClient:
    def __init__(self, api_key: str, *, token_cache: Path | None = None,
                 transport: Transport = urllib_transport, clock: Callable[[], float] = time.time,
                 timeout: float = DEFAULT_TIMEOUT_S) -> None:
        key = api_key.strip()
        if not key or any(c.isspace() for c in key):
            raise ConnectorError(ErrorCode.NO_KEY, stage="token")
        self._key = key
        self._fingerprint = hashlib.sha256(f"{BASE_URL}\0{key}".encode()).hexdigest()
        self._cache = token_cache
        self._transport = transport
        self._clock = clock
        self._timeout = timeout
        self._token: str | None = None

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"  # never the key or the token

    # --- token -----------------------------------------------------------------------------------

    def token(self, *, force: bool = False) -> str:
        if not force:
            if self._token is not None and self._fresh(self._token):
                return self._token
            cached = self._read_cache()
            if cached is not None and self._fresh(cached):
                self._token = cached
                return cached
        reply = self._send("POST", TOKEN_PATH, {"Accept": "*/*", "Authorization": f"ApiKey {self._key}"},
                           stage="token", max_bytes=MAX_TOKEN_BYTES)
        if reply.status != 200:
            raise status_error(reply.status, stage="token", retry_after=reply.retry_after)
        try:
            token = reply.body.decode("ascii").strip()
        except UnicodeDecodeError:
            raise ConnectorError(ErrorCode.BAD_TOKEN, stage="token") from None
        expires_at = _jwt_expiry(token)
        if expires_at is None or expires_at <= self._clock():
            raise ConnectorError(ErrorCode.BAD_TOKEN, stage="token")
        self._token = token
        self._write_cache(token, expires_at)
        return token

    def _fresh(self, token: str) -> bool:
        expires_at = _jwt_expiry(token)
        return expires_at is not None and expires_at - self._clock() > REFRESH_WINDOW_S

    def _read_cache(self) -> str | None:
        if self._cache is None:
            return None
        try:
            stored = json.loads(self._cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(stored, dict) or stored.get("fingerprint") != self._fingerprint:
            return None
        token = stored.get("token")
        return token if isinstance(token, str) else None

    def _write_cache(self, token: str, expires_at: float) -> None:
        if self._cache is None:
            return
        temporary = self._cache.with_name(self._cache.name + ".tmp")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump({"fingerprint": self._fingerprint, "token": token, "expires_at": expires_at},
                          handle)
            os.replace(temporary, self._cache)
        except OSError:
            # A cache we can't write only costs a token request next time.
            with contextlib.suppress(OSError):
                temporary.unlink()

    # --- data ------------------------------------------------------------------------------------

    def search_activities(self, *, start: int = 0, limit: int = 20, start_date: date | None = None,
                          end_date: date | None = None) -> list[dict[str, Any]]:
        params: dict[str, str | int] = {"start": start, "limit": limit}
        if start_date is not None:
            params["startDate"] = start_date.isoformat()
        if end_date is not None:
            params["endDate"] = end_date.isoformat()
        body = self._get(f"{SEARCH_PATH}?{urlencode(params)}", accept="application/json",
                         stage="list", max_bytes=MAX_JSON_BYTES)
        if body is None:
            return []
        try:
            data = json.loads(body)  # an empty body is no list either: only 204 says "nothing"
        except (ValueError, RecursionError):
            raise ConnectorError(ErrorCode.BAD_RESPONSE, stage="list") from None
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise ConnectorError(ErrorCode.BAD_RESPONSE, stage="list")
        return data

    def download_activity(self, activity_id: int) -> bytes:
        """The original activity file, as Garmin sends it (a ZIP)."""
        if type(activity_id) is not int or activity_id <= 0:
            raise ConnectorError(ErrorCode.BAD_RESPONSE, stage="download")
        body = self._get(DOWNLOAD_PATH.format(activity_id=activity_id),
                         accept="application/zip, application/x-zip-compressed, application/octet-stream",
                         stage="download", max_bytes=MAX_DOWNLOAD_BYTES)
        if not body:
            raise ConnectorError(ErrorCode.DOWNLOAD_NOT_A_FILE, stage="download")
        return body

    def _get(self, path: str, *, accept: str, stage: str, max_bytes: int) -> bytes | None:
        """The answer's body (None: Garmin said 204, "no content")."""
        for attempt in (1, 2):
            headers = {"Accept": accept, "Authorization": f"Bearer {self.token(force=attempt == 2)}"}
            reply = self._send("GET", path, headers, stage=stage, max_bytes=max_bytes)
            if reply.status == 200:
                return reply.body
            if reply.status == 204:
                return None
            if reply.status != 401 or attempt == 2:
                raise status_error(reply.status, stage=stage, retry_after=reply.retry_after)
        raise AssertionError("unreachable")

    def _send(self, method: str, path: str, headers: Mapping[str, str], *, stage: str,
              max_bytes: int) -> Response:
        try:
            return self._transport(method, BASE_URL + path, headers, stage=stage, max_bytes=max_bytes,
                                   timeout=self._timeout)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001 (deliberate, see below)
            # Nothing else may leave: a raw error can quote the address or a header.
            raise ConnectorError(ErrorCode.NETWORK, stage=stage, cause=exc) from None


def _jwt_expiry(token: str) -> float | None:
    """The ``exp`` claim of a JWT, without checking its signature (it's only used to time renewals)."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        expiry = float(payload["exp"])
    except (binascii.Error, ValueError, KeyError, TypeError):
        return None
    return expiry if math.isfinite(expiry) else None
