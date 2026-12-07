"""The headers every answer gets: two content security policies, and the rest of the browser's rules.

One middleware (``SecurityHeadersMiddleware``), listed right after the login check and the origin check
(``settings_common.MIDDLEWARE``), so it also sees the built files WhiteNoise serves further down.

- **The app policy** (``APP_POLICY``) on the pages' shell (a view marks its answer with ``use_app_policy``)
  and on every built file under ``/assets/``: scripts, styles, fonts and workers from this site only, and the
  map tiles from OpenFreeMap (``TILE_HOST``), the one outside host. The built files need it too: a worker
  started from a file runs under the policy of that file's own answer, not the page's.
- **The strict default** (``STRICT_POLICY``) on everything else (the status page, the server pages, JSON,
  Django's error pages): no script at all, inline style allowed (``status.html`` has a ``<style>``).
- ``Permissions-Policy``: every powerful feature off (the map needs no location).
- ``Cross-Origin-Resource-Policy: same-origin``: no other site may embed an answer.
- ``Cache-Control: no-store`` where an answer set none. A built file always has its own (``serving.py``):
  never overwritten here.

Django's ``SecurityMiddleware`` adds ``X-Content-Type-Options``, ``Referrer-Policy`` and
``Cross-Origin-Opener-Policy``; ``XFrameOptionsMiddleware`` adds ``X-Frame-Options`` (not to the built files,
which WhiteNoise answers before it: ``frame-ancestors 'none'`` covers them).
"""

from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest, HttpResponseBase

# The one outside host the app may talk to: OpenFreeMap's tiles, styles, glyphs and sprites (design review,
# "Front-end fit"; recalled, confirmed by the browser check of phase B on the real network).
TILE_HOST = "https://tiles.openfreemap.org"

ASSETS_PREFIX = "/assets/"

STRICT_POLICY = ("default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; "
                 "frame-ancestors 'none'")
APP_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
              f"font-src 'self'; connect-src 'self' {TILE_HOST}; worker-src 'self'; manifest-src 'self'; "
              "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")

# Every feature off. Only names browsers know: an unknown one is a console warning in Chrome. The browser
# check (ui/scripts/browser-check.mjs, 7 Dec) found "bluetooth" and "web-share" unknown to Chromium on Linux:
# left out (nothing here asks for either, and no other site is embedded).
PERMISSIONS_POLICY = ", ".join(f"{feature}=()" for feature in (
    "accelerometer", "autoplay", "camera", "display-capture", "encrypted-media", "fullscreen", "geolocation",
    "gyroscope", "hid", "idle-detection", "magnetometer", "microphone", "midi", "payment",
    "picture-in-picture", "publickey-credentials-get", "screen-wake-lock", "serial", "usb",
    "xr-spatial-tracking"))

_APP_POLICY_MARK = "trailden_app_policy"


def use_app_policy(response: HttpResponseBase) -> HttpResponseBase:
    """Mark an answer that loads the pages' scripts (the shell): it gets the app policy."""
    setattr(response, _APP_POLICY_MARK, True)
    return response


def wants_app_policy(request: HttpRequest, response: HttpResponseBase) -> bool:
    return request.path_info.startswith(ASSETS_PREFIX) or getattr(response, _APP_POLICY_MARK, False) is True


class SecurityHeadersMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        response = self.get_response(request)
        app = wants_app_policy(request, response)
        response["Content-Security-Policy"] = APP_POLICY if app else STRICT_POLICY
        response["Permissions-Policy"] = PERMISSIONS_POLICY
        response["Cross-Origin-Resource-Policy"] = "same-origin"
        if "Cache-Control" not in response:
            response["Cache-Control"] = "no-store"
        return response
