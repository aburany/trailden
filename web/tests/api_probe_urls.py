"""A URL configuration for the API tests: the app's own, plus a probe API made by the same factory, with the
routes the real API doesn't have yet (one that fails, one that returns NaN, one that takes a body). Nothing
here is part of the app. Made-up values only."""

from __future__ import annotations

from datetime import date

from django.http import HttpRequest
from django.urls import path
from ninja import Router, Schema

from trailden_web import urls
from trailden_web.api.core import make_api, url_patterns

PROBE = "/api/probe/"
MARKER = "MARKER-SECRET-VALUE 47.4979 19.0402 Lisbon"

router = Router()


class Body(Schema):
    count: int
    day: date


@router.get("/nan", operation_id="probe_nan")
def nan(request: HttpRequest) -> dict[str, list[float]]:
    return {"values": [1.0, float("nan")]}


@router.get("/infinity", operation_id="probe_infinity")
def infinity(request: HttpRequest) -> dict[str, float]:
    return {"value": float("inf")}


@router.get("/boom", operation_id="probe_boom")
def boom(request: HttpRequest) -> dict[str, str]:
    raise RuntimeError(MARKER)


@router.get("/day", operation_id="probe_day")
def day(request: HttpRequest, on: date) -> dict[str, str]:
    return {"on": on.isoformat()}


@router.post("/echo", operation_id="probe_echo")
def echo(request: HttpRequest, body: Body) -> dict[str, int]:
    return {"count": body.count}


@router.get("/items/{int:item_id}", operation_id="probe_item_get")
def item_get(request: HttpRequest, item_id: int) -> dict[str, int]:
    raise RuntimeError(MARKER)


@router.patch("/items/{int:item_id}", operation_id="probe_item_patch")
def item_patch(request: HttpRequest, item_id: int) -> dict[str, int]:
    raise LookupError(MARKER)


probe = make_api("api-probe", [("", router)], title="probe")

urlpatterns = [path("api/probe/", url_patterns(probe)), *urls.urlpatterns]
