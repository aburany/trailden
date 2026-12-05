"""The smallest HTTPS client we need, on the standard library.

- Redirects are never followed. Python's own redirect handling would send the Authorization header on
  to whatever host the redirect names.
- Replies are read up to a size limit, never more.
- Failures become ``ConnectorError``: the status number only, never the address, the headers or the
  body. Exceptions are raised ``from None``, so a printed traceback doesn't show the original error
  (which quotes the address) either.
"""

from __future__ import annotations

import http.client
import ssl
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from trailden_connectors.errors import ConnectorError, ErrorCode

DEFAULT_TIMEOUT_S = 30.0
USER_AGENT = "training-app/0.1 (personal, read-only)"


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes  # empty for refused requests: an error body is never read


class Transport(Protocol):
    def __call__(self, method: str, url: str, headers: Mapping[str, str], *, stage: str,
                 max_bytes: int, timeout: float) -> Response: ...


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: urllib.request.Request, fp: object, code: int, msg: str,
                         headers: object, newurl: str) -> None:
        return None  # urllib then raises HTTPError with the 3xx status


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
            body: bytes = reply.read(max_bytes + 1)
            status = int(reply.status)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        exc.close()
        return Response(status=status, body=b"")
    except (OSError, ValueError, http.client.HTTPException) as exc:
        # URLError, timeouts, TLS, connection resets, and a reply that is cut short or isn't HTTP
        raise ConnectorError(ErrorCode.NETWORK, stage=stage, cause=exc) from None
    if len(body) > max_bytes:
        raise ConnectorError(ErrorCode.RESPONSE_TOO_LARGE, stage=stage, status=status)
    return Response(status=status, body=body)
