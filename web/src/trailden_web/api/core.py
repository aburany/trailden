"""The API, made once: how every endpoint signs in, answers errors and writes JSON.

``make_api(namespace, routers)`` builds a ``NinjaAPI`` with the app's rules; ``trailden_web.api`` makes the
one the URLs mount at ``api/v1/``. Ninja's defaults are wrong for this app in six ways (design review, M1), so
nothing here is left to them:

- **No docs page and no schema route** (``docs_url=None``, ``openapi_url=None``). The contract is the file
  ``web/openapi.json``; a test holds it equal to ``api.get_openapi_schema()``.
- **One way in** (``SignedIn``): the athlete the login check (``access.AccessMiddleware``) set on the request.
  An endpoint never takes an athlete id from the client. An unsafe call (not GET, HEAD, OPTIONS or TRACE) also
  needs Django's CSRF token in ``X-CSRFToken``, as the status page's forms do; the origin check
  (``origin.TrustedOriginMiddleware``) has already run. Ninja itself switches Django's CSRF check off for its
  routes, so without this an API call would need the Origin only.
- **Strict JSON** both ways: an answer with NaN or infinity in it is a 500 (and so a failing test), never a
  body the browser can't parse; a request body must be ``application/json`` and may not hold NaN or infinity.
- **Every error is JSON of one shape**: ``{"code": "<fixed code>"}``, plus ``"detail"`` for a 422 (a list of
  ``{"loc": [...], "type": "<pydantic's code>"}``, never a sentence and never the value sent). Codes, not
  sentences: nothing typed by the client and no exception text ever comes back.
- **Logs**: an unexpected exception is logged as its class name, the operation's id and its method and route
  pattern (placeholders, never the values in the path), never its text.
- An unknown path under ``api/`` answers a JSON 404 (``views.app_shell`` for paths no route matches,
  ``json_errors`` for ``api/v1/`` itself), and a wrong method a JSON 405.
"""

from __future__ import annotations

import functools
import json
import logging
from collections.abc import Callable, Iterable, Sequence
from typing import Any, cast

from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBase
from django.urls import URLPattern, URLResolver
from ninja import NinjaAPI, Router
from ninja.errors import AuthenticationError, HttpError, ValidationError
from ninja.parser import Parser
from ninja.renderers import JSONRenderer
from ninja.utils import check_csrf

from trailden_web.core.models import Athlete

LOGGER = logging.getLogger("trailden_web.api")

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
JSON_TYPE = "application/json"

# The fixed codes of the errors every endpoint can give. An endpoint adds its own (``ApiError``).
NOT_FOUND = "not_found"
METHOD_NOT_ALLOWED = "method_not_allowed"
FORBIDDEN = "forbidden"
CSRF_FAILED = "csrf_failed"
INVALID_REQUEST = "invalid_request"
BAD_REQUEST = "bad_request"
INTERNAL_ERROR = "internal_error"
_HTTP_CODES = {400: BAD_REQUEST, 401: FORBIDDEN, 403: FORBIDDEN, 404: NOT_FOUND, 405: METHOD_NOT_ALLOWED}


class ApiError(Exception):
    """An answer other than 2xx, with a fixed code. A 422 should say which field (``loc``)."""

    def __init__(self, status: int, code: str, *, loc: Sequence[str | int] = ()) -> None:
        self.status = status
        self.code = code
        self.loc = tuple(loc)
        super().__init__(code)


def error_body(code: str, detail: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"code": code} if detail is None else {"code": code, "detail": detail}


def error_response(status: int, code: str) -> HttpResponse:
    """A JSON error answered outside Ninja (an unknown path, a wrong method): the API's shape and type."""
    return HttpResponse(json.dumps(error_body(code), allow_nan=False), status=status,
                        content_type=f"{JSON_TYPE}; charset=utf-8")


# --- sign-in ---------------------------------------------------------------------------------------------


class SignedIn:
    """Ninja's auth for every endpoint: the athlete ``AccessMiddleware`` set, and the CSRF token on an unsafe
    call. Ninja puts what this returns into ``request.auth`` (``athlete(request)`` reads it)."""

    def __call__(self, request: HttpRequest) -> Athlete | None:
        found = getattr(request, "athlete", None)
        if not isinstance(found, Athlete):
            return None  # never reached behind the login check; Ninja answers it as a 403 (below)
        # Django's own check: its Origin rule against CSRF_TRUSTED_ORIGINS, then the token from the
        # X-CSRFToken header against the cookie. Its refusal is an HTML page: only "refused" is kept.
        if request.method not in SAFE_METHODS and check_csrf(request) is not None:
            raise ApiError(403, CSRF_FAILED)
        return found


def athlete(request: HttpRequest) -> Athlete:
    """The signed-in athlete of an endpoint's request (``SignedIn`` put it there)."""
    found = getattr(request, "auth", None)
    if not isinstance(found, Athlete):
        raise RuntimeError("an endpoint without the sign-in")
    return found


# --- JSON in and out -------------------------------------------------------------------------------------


def _refuse_constant(name: str) -> float:
    raise ValueError("NaN and infinity are not JSON")


class StrictJSONRenderer(JSONRenderer):
    """Python's ``json.dumps`` writes NaN and Infinity, which no browser parses: refuse them here, so a NaN in
    a result is an error in a test, not a blank chart."""

    json_dumps_params = {"allow_nan": False}  # noqa: RUF012 (Ninja reads it; it is never changed)


class StrictJSONParser(Parser):
    """A body must say it is JSON (a form or ``text/plain`` with JSON in it is refused: 400) and may not hold
    NaN or infinity."""

    def parse_body(self, request: HttpRequest) -> dict[str, Any]:
        if request.content_type != JSON_TYPE:
            raise ValueError("not JSON")
        return cast(dict[str, Any], json.loads(request.body, parse_constant=_refuse_constant))


# --- errors ----------------------------------------------------------------------------------------------


_OPERATION = "trailden_operation_id"


def _names_the_operation(run: Callable[..., Any]) -> Callable[..., Any]:
    """Ninja's "view" decorator (``api.add_decorator``): it wraps each operation's ``run``, a method of the
    operation, so it can put the operation's id on the request before anything else runs. Several operations
    can share a path (``GET`` and ``PATCH /workouts/{id}``), so the URL's name can't say which one ran."""
    operation_id = getattr(getattr(run, "__self__", None), "operation_id", None)

    @functools.wraps(run)
    def named(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
        setattr(request, _OPERATION, operation_id)
        return run(request, *args, **kwargs)

    return named


def _operation_of(request: HttpRequest) -> str:
    """For a log line: the operation's id, its method and its route pattern (``api/v1/workouts/<int:id>``:
    placeholders, never the values of a real path)."""
    operation_id = getattr(request, _OPERATION, None)
    route = getattr(getattr(request, "resolver_match", None), "route", None)
    return (f"{operation_id if isinstance(operation_id, str) else 'unknown'} "
            f"({request.method} {route if isinstance(route, str) else 'unknown'})")


def _detail(errors: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pydantic's errors cut down to where and which rule: ``msg`` and ``ctx`` are sentences and can quote
    what was sent; ``input`` is what was sent. Only fixed names and indexes stay in ``loc``: where it came
    from (``body``, ``query``), then the field. Ninja puts the endpoint's parameter name after ``body``; that
    is a Python name, not part of the contract, so it is left out (an endpoint takes one body schema)."""
    out = []
    for error in errors:
        loc = [part for part in error.get("loc", ()) if isinstance(part, (str, int))]
        if loc[:1] == ["body"]:
            loc = ["body", *loc[2:]]
        kind = error.get("type")
        out.append({"loc": loc, "type": kind if isinstance(kind, str) else "invalid"})
    return out


def _install_handlers(api: NinjaAPI) -> None:
    def on_api_error(request: HttpRequest, exc: ApiError) -> HttpResponse:
        detail = [{"loc": list(exc.loc), "type": exc.code}] if exc.status == 422 else None
        return api.create_response(request, error_body(exc.code, detail), status=exc.status)

    def on_validation(request: HttpRequest, exc: ValidationError) -> HttpResponse:
        return api.create_response(request, error_body(INVALID_REQUEST, _detail(exc.errors)), status=422)

    def on_not_found(request: HttpRequest, exc: Exception) -> HttpResponse:
        return api.create_response(request, error_body(NOT_FOUND), status=404)

    def on_http_error(request: HttpRequest, exc: HttpError) -> HttpResponse:
        # Ninja's own: a body it can't parse (400), no sign-in (401; the login check makes it a 403 here).
        status = 403 if isinstance(exc, AuthenticationError) else exc.status_code
        return api.create_response(request, error_body(_HTTP_CODES.get(status, BAD_REQUEST)), status=status)

    def on_exception(request: HttpRequest, exc: Exception) -> HttpResponse:
        # The class name and the operation only: an exception's text can quote a value, a day or a name.
        LOGGER.error("api: %s failed (%s)", _operation_of(request), type(exc).__name__)
        return api.create_response(request, error_body(INTERNAL_ERROR), status=500)

    # Ninja types a handler's exception as "an instance or a class"; it always passes an instance.
    handlers: list[tuple[type[Exception], Any]] = [
        (ApiError, on_api_error), (ValidationError, on_validation), (Http404, on_not_found),
        (HttpError, on_http_error), (Exception, on_exception)]
    for kind, handler in handlers:
        api.add_exception_handler(kind, handler)


class TraildenAPI(NinjaAPI):
    """A ``NinjaAPI`` that refuses an endpoint without an explicit ``operation_id`` (the front end's name for
    it; Ninja's default, ``<module>_<function>``, would change when a function moves)."""

    def get_operation_url_name(self, operation: Any, router: Router) -> str:
        operation_id = getattr(operation, "operation_id", None)
        if not isinstance(operation_id, str) or not operation_id:
            raise RuntimeError("every endpoint needs an explicit operation_id")
        return operation_id


def make_api(namespace: str, routers: Iterable[tuple[str, Router]], *, title: str = "Trailden",
             version: str = "1") -> TraildenAPI:
    api = TraildenAPI(title=title, version=version, urls_namespace=namespace, docs_url=None,
                      openapi_url=None, auth=SignedIn(), renderer=StrictJSONRenderer(),
                      parser=StrictJSONParser(), description=DESCRIPTION)
    _install_handlers(api)
    api.add_decorator(_names_the_operation, mode="view")
    for prefix, router in routers:
        api.add_router(prefix, router)
    return api


DESCRIPTION = (
    "Trailden's JSON API. Sign-in is Cloudflare Access (the app checks its token on every request); an "
    "unsafe call (not GET) also needs the CSRF token from GET /me in the X-CSRFToken header. Errors are "
    '{"code": "<fixed code>"}, plus "detail" (a list of {"loc", "type"}) for a 422. Units are in the names; '
    "times are UTC instants, with the server's local day and start next to them.")


# --- the URLs ----------------------------------------------------------------------------------------------

View = Callable[..., HttpResponseBase]


def json_errors(view: View) -> View:
    """Wraps each of the API's URL views: the two answers Ninja gives outside its own handlers become JSON
    too. ``api/v1/`` itself raises Django's 404 (Ninja's root view, which only names the docs page), and a
    method the path has no operation for is Ninja's plain-text 405."""

    @functools.wraps(view)  # keeps Ninja's csrf_exempt: the token is checked in SignedIn
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        try:
            response = view(request, *args, **kwargs)
        except Http404:
            return error_response(404, NOT_FOUND)
        if response.status_code == 405 and not response.get("Content-Type", "").startswith(JSON_TYPE):
            allowed = response.get("Allow")
            response = error_response(405, METHOD_NOT_ALLOWED)
            if allowed:
                response["Allow"] = allowed
        return response

    return wrapped


def url_patterns(api: NinjaAPI) -> tuple[list[URLPattern | URLResolver], str, str]:
    """``api.urls``, every view wrapped by ``json_errors``: what ``path("api/v1/", ...)`` mounts."""
    patterns, app_name, namespace = api.urls
    for pattern in patterns:
        if not isinstance(pattern, URLPattern):
            raise RuntimeError("the API has no nested URL resolvers")
        pattern.callback = json_errors(pattern.callback)
    return patterns, app_name, namespace
