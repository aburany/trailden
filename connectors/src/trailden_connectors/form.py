"""One HTTPS call that posts a form and reads a short answer, for Withings (``http`` has the calls without a
body). The same rules as there, and the ones a login needs:

- https only, to the address the caller names: no redirect is followed, and no proxy setting of the machine is
  used (an environment variable can't send the form elsewhere).
- An answer is read up to a size limit; one that stops before its announced length is a failure, never a
  short answer.
- **The whole call has a deadline**, whatever it waits for (the name, the connection, headers that trickle
  in). Python's own ``timeout`` counts per step.
- A failure is a ``ConnectorError``: fixed words and the status number. The form (which holds the login), the
  address and the answer are in no error text.
"""

from __future__ import annotations

import http.client
import ssl
import threading
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import urlencode

from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_connectors.http import USER_AGENT, _NoRedirects, _read_whole, retry_after_seconds


@dataclass(frozen=True)
class FormReply:
    status: int
    body: bytes = field(repr=False)  # empty for a refused request: an error's body is never read
    retry_after: int | None = None  # seconds the server asks us to wait


class FormTransport(Protocol):
    def __call__(self, url: str, form: Mapping[str, str], headers: Mapping[str, str], *, stage: str,
                 max_bytes: int, timeout: float, whole: float) -> FormReply: ...


def post_form(url: str, form: Mapping[str, str], headers: Mapping[str, str], *, stage: str, max_bytes: int,
              timeout: float, whole: float, context: ssl.SSLContext | None = None) -> FormReply:
    """``timeout``: per step; ``whole``: for all of it. ``context`` is for tests (their own certificate).

    The call runs in a helper thread. When that is cut off, it is left to end by itself, and what it brings
    then is thrown away (as for the login's keys: ``trailden_web.access``)."""
    if not url.startswith("https://"):
        raise ConnectorError(ErrorCode.NETWORK, stage=stage)
    outcome: list[FormReply | BaseException] = []

    def call() -> None:
        try:
            outcome.append(_post(url, form, headers, stage, max_bytes, timeout, context))
        except BaseException as error:  # noqa: BLE001 (handed to the caller, which decides)
            outcome.append(error)

    thread = threading.Thread(target=call, name="trailden-form", daemon=True)
    thread.start()
    thread.join(whole)
    if not outcome:
        raise ConnectorError(ErrorCode.NETWORK, stage=stage, cause=TimeoutError())
    if isinstance(outcome[0], BaseException):
        raise outcome[0]
    return outcome[0]


def _post(url: str, form: Mapping[str, str], headers: Mapping[str, str], stage: str, max_bytes: int,
          timeout: float, context: ssl.SSLContext | None) -> FormReply:
    opener = urllib.request.build_opener(
        _NoRedirects(), urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context or ssl.create_default_context()))
    request = urllib.request.Request(url, data=urlencode(form).encode("ascii"), method="POST",  # noqa: S310 (https only, checked above)
                                     headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                              "Content-Type": "application/x-www-form-urlencoded", **headers})
    try:
        with opener.open(request, timeout=timeout) as reply:
            body = _read_whole(reply, max_bytes, timeout)
            status = int(reply.status)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        wait = retry_after_seconds(exc.headers.get("Retry-After"), datetime.now(UTC))
        exc.close()
        return FormReply(status, b"", wait)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise ConnectorError(ErrorCode.NETWORK, stage=stage, cause=exc) from None
    if len(body) > max_bytes:
        raise ConnectorError(ErrorCode.RESPONSE_TOO_LARGE, stage=stage, status=status)
    return FormReply(status, body)
