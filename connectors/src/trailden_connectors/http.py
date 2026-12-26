"""The smallest HTTPS client we need, on the standard library.

- Redirects are never followed. Python's own redirect handling would send the Authorization header on
  to whatever host the redirect names.
- Replies are read up to a size limit, never more, and within a time limit as a whole: ``timeout`` alone is
  per read, and a server that sends a byte now and then would never reach it.
- A reply that stops before its announced length is a failure, never a short file.
- Failures become ``ConnectorError``: the status number only, never the address, the headers or the
  body. Exceptions are raised ``from None``, so a printed traceback doesn't show the original error
  (which quotes the address) either.
"""

from __future__ import annotations

import http.client
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Protocol

from trailden_connectors.errors import ConnectorError, ErrorCode

DEFAULT_TIMEOUT_S = 30.0
USER_AGENT = "training-app/0.1 (personal, read-only)"
WHOLE_REPLY_TIMEOUTS = 3  # the whole reply may take this many times ``timeout``
READ_SIZE = 256 * 1024
MAX_RETRY_AFTER_S = 7 * 24 * 3600


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes  # empty for refused requests: an error body is never read
    retry_after: int | None = None  # seconds the server asks us to wait (a refused request's Retry-After)


class Transport(Protocol):
    def __call__(self, method: str, url: str, headers: Mapping[str, str], *, stage: str,
                 max_bytes: int, timeout: float) -> Response: ...


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: urllib.request.Request, fp: object, code: int, msg: str,
                         headers: object, newurl: str) -> None:
        return None  # urllib then raises HTTPError with the 3xx status


def retry_after_seconds(value: str | None, now: datetime) -> int | None:
    """A Retry-After header as whole seconds from now (it holds seconds or a date), at most a week. None:
    there is none, or it is neither."""
    if value is None or len(value) > 64:
        return None
    text = value.strip()
    if text.isascii() and text.isdigit():
        return min(int(text), MAX_RETRY_AFTER_S)
    try:
        moment = parsedate_to_datetime(text)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        seconds = (moment - now).total_seconds()
    except (ValueError, TypeError, OverflowError, IndexError):
        return None
    return max(0, min(int(seconds), MAX_RETRY_AFTER_S))


def _read_whole(reply: http.client.HTTPResponse, max_bytes: int, timeout: float) -> bytes:
    """The body, at most one byte over ``max_bytes``. Raises ``TimeoutError`` when it takes too long as a
    whole, ``IncompleteRead`` when it ends before the length its header gave (``read(n)`` would hand back the
    short part as if it were everything)."""
    deadline = time.monotonic() + WHOLE_REPLY_TIMEOUTS * timeout
    parts: list[bytes] = []
    size = 0
    while size <= max_bytes:
        part = reply.read1(min(READ_SIZE, max_bytes + 1 - size))
        if not part:
            if reply.length:
                raise http.client.IncompleteRead(b"")
            break
        parts.append(part)
        size += len(part)
        if time.monotonic() > deadline:
            raise TimeoutError
    return b"".join(parts)


def urllib_transport(method: str, url: str, headers: Mapping[str, str], *, stage: str,
                     max_bytes: int, timeout: float = DEFAULT_TIMEOUT_S,
                     context: ssl.SSLContext | None = None) -> Response:
    """``context`` is for tests (a local server with its own certificate); normally the system's CAs."""
    if not url.startswith("https://"):
        raise ConnectorError(ErrorCode.NETWORK, stage=stage)
    opener = urllib.request.build_opener(
        _NoRedirects(), urllib.request.HTTPSHandler(context=context or ssl.create_default_context()))
    request = urllib.request.Request(url, method=method,  # noqa: S310 (https only, checked above)
                                     headers={"User-Agent": USER_AGENT, **headers})
    try:
        with opener.open(request, timeout=timeout) as reply:
            body = _read_whole(reply, max_bytes, timeout)
            status = int(reply.status)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        wait = retry_after_seconds(exc.headers.get("Retry-After"), datetime.now(UTC))
        exc.close()
        return Response(status=status, body=b"", retry_after=wait)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        # URLError, timeouts, TLS, connection resets, and a reply that is cut short or isn't HTTP
        raise ConnectorError(ErrorCode.NETWORK, stage=stage, cause=exc) from None
    if len(body) > max_bytes:
        raise ConnectorError(ErrorCode.RESPONSE_TOO_LARGE, stage=stage, status=status)
    return Response(status=status, body=body)
