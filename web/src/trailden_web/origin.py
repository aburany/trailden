"""A second check for every request that changes something: where the browser says it came from.

Django's own CSRF check (``CsrfViewMiddleware``) is the first one. This one is stricter and simpler, and
runs right after the login check: a request that is not GET, HEAD, OPTIONS or TRACE must carry an
``Origin`` header that is exactly one of ``CSRF_TRUSTED_ORIGINS``, as the browser wrote it (scheme, host
and port, no path). No header, ``null`` (sandboxed pages, redirects across sites), a different site, or
the right host over plain ``http`` are all refused. Every browser sends ``Origin`` with a POST, so nothing
legitimate is lost. With no trusted origin set, every such request is refused (failing closed).

The refusal says nothing about why; the log gets a fixed reason code, never the header.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseBase

LOGGER = logging.getLogger("trailden_web.origin")

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
REASON = "origin_not_trusted"


class TrustedOriginMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("Origin")
            if origin is None or origin not in settings.CSRF_TRUSTED_ORIGINS:
                LOGGER.warning("request refused: %s", REASON)
                response = HttpResponse("Forbidden\n", status=403, content_type="text/plain; charset=utf-8")
                response["Cache-Control"] = "no-store"
                response["X-Content-Type-Options"] = "nosniff"
                return response
        return self.get_response(request)
