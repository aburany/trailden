"""The API made once (step 7.0): sign-in, the CSRF token, JSON for every answer, strict JSON, the error shape,
the logs, and the two endpoints of this step (``me`` and the home zone)."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlencode

import pytest
from access_helpers import OWNER
from api_helpers import API, UNSAFE, ApiClient, History
from api_probe_urls import MARKER, PROBE
from api_probe_urls import probe as probe_api
from django.http import HttpResponse
from django.test import Client
from ninja import NinjaAPI
from pytest_django.fixtures import Settings

from trailden_web.api import PREFIX
from trailden_web.api import api as real_api
from trailden_web.api.core import operation_id_of
from trailden_web.core.models import Athlete
from trailden_web.training import days, locks, processing
from trailden_web.training.models import AthleteProfile, FitnessRecomputeMark

METHODS = ["get", "head", "post", "put", "patch", "delete", "options"]
FOREIGN = "https://evil.example"

# A sample value for every path parameter (by its name), so the walk calls an operation's real URL: the
# schema's path ("/workouts/{workout_id}") is no URL, and asked as it is, the catch-all answers (a JSON 404,
# or Django's own CSRF refusal), never the operation (review of 7.0, M2). A parameter with no value here fails
# the walk.
SAMPLE_PATH_VALUES = {
    "item_id": "4242",  # the probe API's items/{int:item_id} (api_probe_urls.py)
    "workout_id": "4242",  # workouts/{int:workout_id} (step 7b): no such workout, so a 404 from the operation
    "entry_id": "4242",  # health/entries/{int:entry_id}: no such value, so a 404
    "key": "swim",  # home/cards/{key}, home/suggestions/{key}/not-now
}
# A sample value for every **required query** parameter, by operation (a name can mean different things in
# two operations: a day, a year), so the walk reaches the operation's own answer, not only its 422 (review of
# 7c, C7): a reading operation without a path parameter then answers 200. A required one with no value here
# fails the walk. Made-up values.
SAMPLE_QUERY_VALUES = {
    "fitness_chart": {"first": "2026-03-01", "last": "2026-03-31"},
    "fitness_day": {"day": "2026-03-02"},
    "threshold_offers": {"offers": "steps"},
    "totals": {"period": "week"},
    "remove_weight": {"day": "2026-03-02"},  # nothing typed in for it: a 404 from the operation
    "sleep_month": {"month": "2026-03"},
    "sleep_night": {"day": "2026-03-02"},
    "probe_finite": {"value_m": "1.5"},  # the probe API's (api_probe_urls.py)
    "probe_day": {"on": "2026-03-02"},
}
_PARAMETER = re.compile(r"\{([^{}]+)\}")


@dataclass(frozen=True)
class Operation:
    path: str  # as the schema says it: "/api/v1/workouts/{workout_id}"
    method: str  # lower case
    operation_id: str
    url: str  # the path with a sample value for each path and required query parameter: what the walk asks


def fill(path: str, samples: dict[str, str]) -> str:
    """The schema's path with every ``{parameter}`` replaced by its sample value. Raises ``LookupError`` when
    one has none."""
    missing = [name for name in _PARAMETER.findall(path) if name not in samples]
    if missing:
        raise LookupError(f"no sample value for the path parameter(s) {missing} of {path}: add one to "
                          "SAMPLE_PATH_VALUES (web/tests/test_api.py)")
    return _PARAMETER.sub(lambda match: samples[match.group(1)], path)


def query_of(operation: dict[str, Any], samples: dict[str, dict[str, str]]) -> str:
    """The query string with a sample value for every required query parameter of ``operation`` (its schema
    entry), "" when it has none. Raises ``LookupError`` when one has no sample."""
    required = [p["name"] for p in operation.get("parameters", [])
                if p["in"] == "query" and p.get("required")]
    given = samples.get(operation["operationId"], {})
    missing = [name for name in required if name not in given]
    if missing:
        named = operation["operationId"]
        raise LookupError(f"no sample value for the query parameter(s) {missing} of {named}: add one to "
                          "SAMPLE_QUERY_VALUES (web/tests/test_api.py)")
    return "" if not required else "?" + urlencode({name: given[name] for name in required})


def operations_of(api: NinjaAPI, prefix: str) -> list[Operation]:
    """An API's own list of operations, from its schema, each with the URL the walk asks."""
    found = []
    for path, entry in api.get_openapi_schema(path_prefix=prefix)["paths"].items():
        try:
            url = fill(path, SAMPLE_PATH_VALUES)
            found.extend(Operation(path, method, operation["operationId"],
                                   url + query_of(operation, SAMPLE_QUERY_VALUES))
                         for method, operation in entry.items())
        except LookupError as error:
            pytest.fail(str(error))
    return found


def operations() -> list[Operation]:
    """The real API's operations."""
    return operations_of(real_api, PREFIX)


# The walk runs over the real API and over the probe API (api_probe_urls.py): the probe's paths have a
# parameter ("items/{int:item_id}") and two operations on one path, so the walk's filling is always tested.
WALKS = [
    pytest.param("real", id="the-api"),
    pytest.param("probe", id="the-probe-api", marks=pytest.mark.urls("api_probe_urls")),
]


def walk(which: str) -> list[Operation]:
    return operations() if which == "real" else operations_of(probe_api, PROBE)


def reached(response: HttpResponse, operation: Operation) -> bool:
    """Whether this answer came from the operation itself (its sign-in included), not from the catch-all or a
    refusal before the API: the operation puts its id on the request first thing
    (``core._names_the_operation``). A status code can't tell: the catch-all says ``not_found`` too, and so
    will ``GET /workouts/{id}`` for an id that isn't there."""
    return operation_id_of(response.wsgi_request) == operation.operation_id  # type: ignore[attr-defined]


def is_json(response: HttpResponse) -> Any:
    assert response["Content-Type"] == "application/json; charset=utf-8", response["Content-Type"]
    return json.loads(response.content)


def test_the_walk_finds_the_operations_of_the_api() -> None:
    found = {(op.path, op.method) for op in operations()}
    assert found == {(API + "me", "get"), (API + "me/home-zone", "put"), (API + "workouts", "get"),
                     (API + "calendar", "get"), (API + "freshness", "get"),
                     (API + "workouts/{workout_id}", "get"), (API + "workouts/{workout_id}/route", "get"),
                     (API + "workouts/{workout_id}/chart", "get"),
                     (API + "workouts/{workout_id}/edit", "put"),
                     (API + "workouts/{workout_id}/records-choice", "put"),
                     (API + "workouts/{workout_id}/not-training", "put"),
                     (API + "fitness", "get"), (API + "fitness/day", "get"), (API + "records", "get"),
                     (API + "records/new", "get"), (API + "records/check", "get"),
                     (API + "records/milestones", "get"), (API + "streaks", "get"),
                     (API + "totals", "get"),
                     (API + "heatmap", "get"), (API + "heatmap/detail", "post"),
                     (API + "explored", "get"),
                     (API + "thresholds", "get"), (API + "thresholds/offers", "get"), (API + "home", "get"),
                     (API + "home/cards/{key}", "put"), (API + "home/suggestions/{key}/not-now", "post"),
                     (API + "thresholds/entries", "post"),
                     (API + "thresholds/remove", "post"),
                     (API + "thresholds/accept", "post"), (API + "thresholds/dismiss", "post"),
                     (API + "garmin-sync", "get"), (API + "garmin-sync", "put"),
                     (API + "garmin-sync/run", "post"),
                     (API + "progress", "get"), (API + "weight", "get"), (API + "weight/typed", "put"),
                     (API + "weight/typed", "delete"), (API + "withings", "get"),
                     (API + "withings/connect", "post"), (API + "withings/run", "post"),
                     (API + "withings/disconnect", "post"),
                     (API + "sleep", "get"), (API + "sleep/month", "get"), (API + "sleep/night", "get"),
                     (API + "sleep/look", "post"), (API + "health", "get"),
                     (API + "health/entries", "post"), (API + "health/entries/{entry_id}", "delete")}


def test_the_walk_fills_every_path_parameter_and_fails_without_a_sample() -> None:
    assert fill(API + "workouts/{workout_id}/laps/{lap}", {"workout_id": "7", "lap": "2"}) == (
        API + "workouts/7/laps/2")
    assert fill(API + "me", {}) == API + "me"
    with pytest.raises(LookupError, match=r"\['workout_id'\]"):
        fill(API + "workouts/{workout_id}", {"lap": "2"})
    probe = {(op.method, op.url) for op in operations_of(probe_api, PROBE)}
    assert {("get", PROBE + "items/4242"), ("patch", PROBE + "items/4242")} <= probe


def test_the_walk_fills_every_required_query_parameter_and_fails_without_a_sample() -> None:
    operation = {"operationId": "x", "parameters": [
        {"in": "query", "name": "year", "required": True},
        {"in": "query", "name": "sport", "required": False},
        {"in": "path", "name": "id", "required": True}]}
    assert query_of(operation, {"x": {"year": "2026", "sport": "run"}}) == "?year=2026"  # required ones only
    assert query_of({"operationId": "y"}, {}) == ""
    with pytest.raises(LookupError, match=r"\['year'\]"):
        query_of(operation, {"x": {"sport": "run"}})
    real = {op.operation_id: op.url for op in operations()}
    assert real["heatmap"] == API + "heatmap"  # the year is optional (heatmap round 2: none is every year)
    assert real["fitness_chart"] == API + "fitness?first=2026-03-01&last=2026-03-31"
    probe = {op.operation_id: op.url for op in operations_of(probe_api, PROBE)}
    assert probe["probe_day"] == PROBE + "day?on=2026-03-02"


@pytest.mark.django_db
def test_the_walk_reaches_the_200_of_every_reading_operation(api: ApiClient) -> None:
    """With its samples, every GET without a path parameter answers 200 from the operation itself (the
    7c review's C7: fitness, fitness/day, totals and the heatmap were reached as a 422 only). One with a path
    parameter asks for a workout that isn't there: the operation's own 404."""
    for op in operations():
        if op.method != "get":
            continue
        response = api.call("get", op.url, {})
        assert reached(response, op), op.operation_id
        wanted = 404 if "{" in op.path else 200
        assert response.status_code == wanted, (op.operation_id, response.status_code)


def test_every_operation_has_an_explicit_id() -> None:
    """The ids are the front end's method names (the default would be <module>_<function>, renamed by moving a
    function)."""
    found = operations()
    assert all(op.operation_id and "trailden" not in op.operation_id for op in found)
    assert len({op.operation_id for op in found}) == len(found)


# --- the door: sign-in, the origin and the CSRF token -------------------------------------------------------


@pytest.mark.parametrize("which", WALKS)
@pytest.mark.parametrize("method", METHODS)
def test_no_login_is_403_on_every_operation(client: Client, method: str, which: str) -> None:
    """The login check answers first, in plain text, as on every other route."""
    for op in walk(which):
        response = getattr(client, method)(op.url)
        assert response.status_code == 403, (method, op.url)
        assert response["Content-Type"].startswith("text/plain")
        assert response.content == (b"" if method == "head" else b"Forbidden\n")


@pytest.mark.django_db
@pytest.mark.parametrize("which", WALKS)
def test_an_unsafe_call_without_an_origin_or_from_another_site_is_403(api: ApiClient, which: str) -> None:
    """The origin check answers before the API (plain text, like the status page's buttons)."""
    for op in walk(which):
        if op.method not in UNSAFE:
            continue
        no_origin = {k: v for k, v in api.headers.items() if k != "Origin"}
        api.client.cookies.clear()
        for headers in (no_origin, {**api.headers, "Origin": FOREIGN}):
            response = getattr(api.client, op.method)(op.url, "{}", content_type="application/json", headers={
                **headers, "X-CSRFToken": api.token()})
            assert response.status_code == 403, (op.url, headers.get("Origin"))
            assert response.content == b"Forbidden\n"
            assert not reached(response, op)


@pytest.mark.django_db
@pytest.mark.parametrize("which", WALKS)
def test_an_unsafe_call_without_the_csrf_token_is_403_and_with_it_gets_through(api: ApiClient,
                                                                               which: str) -> None:
    """The refusal comes from the operation's own sign-in (``SignedIn``), never from Django's check on the
    catch-all: an operation that turned its sign-in off would get through here."""
    for op in walk(which):
        if op.method not in UNSAFE:
            continue
        refused = api.call(op.method, op.url, {}, token=False)
        assert (refused.status_code, is_json(refused)) == (403, {"code": "csrf_failed"}), op.url
        assert reached(refused, op), op.operation_id
        wrong = api.call(op.method, op.url, {}, token=False, headers={"X-CSRFToken": "x" * 32})
        assert (wrong.status_code, is_json(wrong)) == (403, {"code": "csrf_failed"})
        assert reached(wrong, op)
        # The positive control: the same call with the token passes the door.
        passed = api.call(op.method, op.url, {})
        assert reached(passed, op), op.operation_id
        assert passed.status_code != 403, (op.url, passed.content)


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/api", "/api/", API + "nope", "/api/v2/me"])
def test_an_unsafe_call_to_an_unknown_api_path_without_the_token_is_a_json_403(api: ApiClient,
                                                                               path: str) -> None:
    """Django's own CSRF check refuses it before any route: its page is the API's JSON here too."""
    refused = api.call("post", path, {}, token=False)
    assert (refused.status_code, is_json(refused)) == (403, {"code": "csrf_failed"})
    assert refused["Cache-Control"] == "no-store"
    found = api.call("post", path, {})  # with the token: no such path
    assert (found.status_code, is_json(found)) == (404, {"code": "not_found"})


@pytest.mark.django_db
def test_elsewhere_a_csrf_refusal_is_still_djangos_page(signed_in: dict[str, str]) -> None:
    refused = Client(enforce_csrf_checks=True).post("/status/check-update", headers=signed_in)
    assert refused.status_code == 403
    assert refused["Content-Type"].startswith("text/html")


@pytest.mark.django_db
def test_without_the_cookie_the_token_alone_is_refused(api: ApiClient) -> None:
    token = api.token()
    api.client.cookies.clear()
    response = api.call("put", "me/home-zone", {"home_zone": "Europe/Vienna"}, token=False,
                        headers={"X-CSRFToken": token})
    assert (response.status_code, is_json(response)) == (403, {"code": "csrf_failed"})


@pytest.mark.django_db
@pytest.mark.parametrize("which", WALKS)
@pytest.mark.parametrize("method", METHODS)
def test_every_signed_in_answer_is_json_with_no_store(api: ApiClient, method: str, which: str) -> None:
    """Every operation's path, with every method: the right one reaches the operation (never the catch-all),
    and a wrong one is the API's JSON 405."""
    found = walk(which)
    for path in dict.fromkeys(op.path for op in found):
        here = {op.method: op for op in found if op.path == path}
        # The method's own URL (its query samples); a method the path hasn't: any of the path's URLs.
        url = here[method].url if method in here else next(iter(here.values())).url
        response = api.call(method, url, {})
        if method in here:
            assert reached(response, here[method]), (method, url, response.status_code, response.content)
        else:
            assert response.status_code == 405, (method, url)
            assert not any(reached(response, op) for op in here.values())
            assert sorted(response["Allow"].lower().split(", ")) == sorted(here), (method, url)
        if method == "head":  # a HEAD answer has no body
            assert response["Content-Type"].startswith("application/json")
        else:
            body = is_json(response)
            assert isinstance(body, dict), (method, url)
            if method not in here:
                assert body == {"code": "method_not_allowed"}
        assert response["Cache-Control"] == "no-store", (method, url)


@pytest.mark.django_db
def test_a_wrong_method_is_a_json_405_that_says_what_is_allowed(api: ApiClient) -> None:
    response = api.call("post", "me", {})
    assert response.status_code == 405
    assert is_json(response) == {"code": "method_not_allowed"}
    assert response["Allow"] == "GET"


@pytest.mark.django_db
@pytest.mark.parametrize("path", [
    "/api", "/api/", "/api/v1", API, API + "docs", API + "openapi.json", API + "no/such/thing", "/api/v2/me",
    "/api/v1/me/",
])
def test_an_unknown_api_path_is_a_json_404_and_there_is_no_docs_or_schema_route(api: ApiClient,
                                                                               path: str) -> None:
    response = api.client.get(path, headers=api.headers)
    assert response.status_code == 404, path
    assert is_json(response) == {"code": "not_found"}
    assert response["Cache-Control"] == "no-store"


# --- strict JSON, the error shape, the logs ---------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
@pytest.mark.parametrize("route", ["nan", "infinity"])
def test_nan_or_infinity_in_a_result_is_a_500_not_a_body_the_browser_cant_read(
        api: ApiClient, route: str, caplog: pytest.LogCaptureFixture) -> None:
    response = api.client.get(PROBE + route, headers=api.headers)
    assert response.status_code == 500
    assert is_json(response) == {"code": "internal_error"}  # it parses: the browser sees an error, not junk
    assert f"api: probe_{route} (GET api/probe/{route}) failed (ValueError)" in [
        r.getMessage() for r in caplog.records]


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
def test_an_exception_is_logged_by_its_class_and_operation_only(
        api: ApiClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    response = api.client.get(PROBE + "boom", headers=api.headers)
    assert (response.status_code, is_json(response)) == (500, {"code": "internal_error"})
    logged = [r.getMessage() for r in caplog.records]
    assert "api: probe_boom (GET api/probe/boom) failed (RuntimeError)" in logged
    everything = "\n".join(logged) + "".join(str(r.exc_info) + str(r.args) for r in caplog.records)
    assert "MARKER" not in everything
    assert "MARKER" not in response.content.decode()


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
def test_two_operations_on_one_path_each_log_their_own_name_and_the_route_pattern(
        api: ApiClient, caplog: pytest.LogCaptureFixture) -> None:
    """GET and PATCH on one path: our log line names the operation that ran, its method and the route with its
    placeholder, never the id in the real path. This reads our own logger only: Django's request logger still
    writes the real path of every 4xx and 5xx ("Internal Server Error: /api/probe/items/4242"), which is why
    no personal value may be in a path (web/README.md, "The API's rules")."""
    caplog.set_level(logging.DEBUG)
    for method, op_id, kind in (("get", "probe_item_get", "RuntimeError"),
                                ("patch", "probe_item_patch", "LookupError")):
        response = api.call(method, PROBE + "items/4242", {})
        assert (response.status_code, is_json(response)) == (500, {"code": "internal_error"})
        line = f"api: {op_id} ({method.upper()} api/probe/items/<int:item_id>) failed ({kind})"
        assert line in [r.getMessage() for r in caplog.records]
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name == "trailden_web.api")
    assert "4242" not in ours
    assert "MARKER" not in ours


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
def test_a_422_says_where_and_which_rule_never_the_value(api: ApiClient) -> None:
    sent = {"count": MARKER, "day": "2026-02-30"}
    response = api.call("post", PROBE + "echo", sent)
    assert response.status_code == 422
    assert is_json(response) == {"code": "invalid_request", "detail": [
        {"loc": ["body", "count"], "type": "int_parsing"},
        {"loc": ["body", "day"], "type": "date_from_datetime_parsing"},
    ]}
    query = api.client.get(PROBE + "day", {"on": "MARKER-1999-99-99"}, headers=api.headers)
    assert is_json(query) == {"code": "invalid_request", "detail": [
        {"loc": ["query", "on"], "type": "date_from_datetime_parsing"}]}
    for answer in (response, query):
        assert "MARKER" not in answer.content.decode()
        assert "2026-02-30" not in answer.content.decode()
    passed = api.call("post", PROBE + "echo", {"count": 3, "day": "2026-03-02"})
    assert (passed.status_code, is_json(passed)) == (200, {"count": 3})


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
@pytest.mark.parametrize(("raw", "content_type"), [
    ('{"count": 1, "day": "2026-03-02"}', "text/plain"),  # JSON in a body that doesn't say so
    ("count=1&day=2026-03-02", "application/x-www-form-urlencoded"),
    ('{"count": NaN, "day": "2026-03-02"}', "application/json"),
    ('{"count": Infinity, "day": "2026-03-02"}', "application/json"),
    ("{not json", "application/json"),
])
def test_a_body_must_be_strict_json(api: ApiClient, raw: str, content_type: str) -> None:
    response = api.call("post", PROBE + "echo", raw=raw, content_type=content_type)
    assert (response.status_code, is_json(response)) == (400, {"code": "bad_request"})


FINITE_ONLY = {"code": "invalid_request", "detail": [{"loc": ["body", "value_m"], "type": "finite_number"}]}


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
@pytest.mark.parametrize("raw", [
    '{"value_m": 1e999}',  # a number to the JSON parser, infinity to Python
    '{"value_m": -1e999}',
    '{"value_m": "nan"}', '{"value_m": "inf"}', '{"value_m": "-inf"}', '{"value_m": "Infinity"}',
    '{"value_m": "1e999"}',  # a string pydantic would read as a float
])
def test_a_float_in_a_body_is_finite_or_a_422(api: ApiClient, raw: str) -> None:
    """Review of 7.0, S4: the strict parser refuses the tokens NaN and Infinity (400), but not these."""
    response = api.call("post", PROBE + "measure", raw=raw)
    assert (response.status_code, is_json(response)) == (422, FINITE_ONLY), raw


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
@pytest.mark.parametrize("value", ["nan", "NaN", "inf", "-inf", "Infinity", "1e999", "-1e999"])
def test_a_float_in_a_query_is_finite_or_a_422(api: ApiClient, value: str) -> None:
    """A query is never parsed as JSON: only the schema stands between "nan" and a stored NaN."""
    response = api.client.get(PROBE + "finite", {"value_m": value}, headers=api.headers)
    assert (response.status_code, is_json(response)) == (422, {
        "code": "invalid_request", "detail": [{"loc": ["query", "value_m"], "type": "finite_number"}]}), value


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
def test_a_finite_float_passes_in_a_body_and_in_a_query(api: ApiClient) -> None:
    body = api.call("post", PROBE + "measure", raw='{"value_m": 12.5e3}')
    assert (body.status_code, is_json(body)) == (200, {"value_m": 12500.0})
    query = api.client.get(PROBE + "finite", {"value_m": "-0.25"}, headers=api.headers)
    assert (query.status_code, is_json(query)) == (200, {"value_m": -0.25})


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
def test_a_422_never_says_a_key_the_client_chose(api: ApiClient) -> None:
    """A dict's keys and an unexpected field's name are the client's text: pydantic puts them into ``loc``;
    only the input's own field names stay (review of 7.0, "loc")."""
    keyed = api.call("post", PROBE + "measure", {"value_m": 1.0, "counts": {"MARKER-key 47.49": "x"}})
    assert (keyed.status_code, is_json(keyed)) == (422, {
        "code": "invalid_request", "detail": [{"loc": ["body", "counts"], "type": "int_parsing"}]})
    extra = api.call("post", PROBE + "measure", {"value_m": 1.0, "MARKER-extra-field": 1})
    assert (extra.status_code, is_json(extra)) == (422, {
        "code": "invalid_request", "detail": [{"loc": ["body"], "type": "extra_forbidden"}]})
    for answer in (keyed, extra):
        assert "MARKER" not in answer.content.decode()
    ok = api.call("post", PROBE + "measure", {"value_m": 1.0, "counts": {"MARKER-key": 3}})
    assert (ok.status_code, is_json(ok)) == (200, {"value_m": 1.0})


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
def test_a_body_over_the_size_limit_is_a_413_not_a_500(api: ApiClient, settings: Settings,
                                                         caplog: pytest.LogCaptureFixture) -> None:
    """Django refuses to read a body over ``DATA_UPLOAD_MAX_MEMORY_SIZE`` (2.5 MB; small here): the client's
    doing, so a fixed code, and no error in the log."""
    api.token()  # asked before the limit shrinks
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 1_000
    caplog.set_level(logging.DEBUG)
    big = json.dumps({"count": 1, "day": "2026-03-02", "note": "x" * 2_000})
    for method, url in (("post", PROBE + "echo"), ("put", API + "me/home-zone")):
        response = api.call(method, url, raw=big)
        assert (response.status_code, is_json(response)) == (413, {"code": "too_large"}), url
        assert response["Cache-Control"] == "no-store"
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == []
    small = api.call("post", PROBE + "echo", {"count": 1, "day": "2026-03-02"})
    assert small.status_code == 200


@pytest.mark.django_db
@pytest.mark.urls("api_probe_urls")
def test_the_probe_api_keeps_the_same_door(client: Client, api: ApiClient) -> None:
    """The factory's door is the real API's: no token, no unsafe call."""
    refused = api.call("post", PROBE + "echo", {"count": 1, "day": "2026-03-02"}, token=False)
    assert (refused.status_code, is_json(refused)) == (403, {"code": "csrf_failed"})
    assert client.get(PROBE + "nan").status_code == 403


# --- GET me ------------------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_me_without_workouts(api: ApiClient, owner: Athlete,
                             clock_at: Callable[[datetime], None]) -> None:
    clock_at(datetime(2026, 3, 31, 22, 30, tzinfo=UTC))  # already 1 April in Budapest
    body = is_json(api.get("me"))
    token = body.pop("csrf_token")
    assert isinstance(token, str)
    assert len(token) == 64
    assert body == {
        "email": OWNER, "home_zone": "Europe/Budapest", "today": "2026-04-01", "first_workout_day": None,
        "last_workout_day": None, "last_line_day": None,
        "counts": {"workouts": 0, "files_waiting": 0, "files_failed": 0},
        "release": None,
    }


@pytest.mark.django_db
def test_me_with_the_made_up_history(api: ApiClient, history: History, settings: Settings,
                                     tmp_path: Any, clock_at: Callable[[datetime], None]) -> None:
    (tmp_path / "release").write_text("v1.2.3\n")
    settings.TRAILDEN_RELEASE_FILE = tmp_path / "release"
    clock_at(datetime(2026, 4, 2, 9, 0, tzinfo=UTC))
    body = is_json(api.get("me"))
    assert body["counts"] == {"workouts": len(history.workouts), "files_waiting": 1, "files_failed": 1}
    assert body["counts"]["workouts"] > 0  # the history is there: a test of it can't pass on nothing
    assert (body["first_workout_day"], body["last_workout_day"]) == ("2026-02-27", "2026-04-01")
    assert body["first_workout_day"] == history.first_day.isoformat()
    assert body["release"] == "v1.2.3"
    assert body["today"] == "2026-04-02"


@pytest.mark.django_db
def test_me_sets_the_csrf_cookie_it_gives_the_token_of(api: ApiClient, settings: Settings) -> None:
    response = api.get("me")
    cookie = response.cookies[settings.CSRF_COOKIE_NAME]
    assert cookie["httponly"] is True
    assert cookie["secure"] is True
    assert len(is_json(response)["csrf_token"]) == 64


@pytest.mark.django_db
def test_me_never_shows_another_athletes_rows(api: ApiClient, history: History) -> None:
    other = Athlete.objects.create(email="someone-else@example.invalid")
    from api_helpers import history_plan, load_history

    load_history(other, history_plan()[:2])
    assert is_json(api.get("me"))["counts"]["workouts"] == len(history.workouts)


# --- PUT me/home-zone --------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_setting_the_home_zone(api: ApiClient, owner: Athlete, clock_at: Callable[[datetime], None]) -> None:
    clock_at(datetime(2026, 3, 2, 3, 0, tzinfo=UTC))  # still 1 March in New York
    response = api.put("me/home-zone", {"home_zone": "America/New_York"})
    assert response.status_code == 200
    assert is_json(response) == {"home_zone": "America/New_York", "today": "2026-03-01"}
    assert days.home_zone_of(owner).key == "America/New_York"
    assert is_json(api.get("me"))["home_zone"] == "America/New_York"


@pytest.mark.django_db
def test_the_home_zone_doesnt_wait_behind_a_long_job(api: ApiClient, owner: Athlete,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """Final check, reviewer 4's C1: it waited for the athlete's lock for as long as it took."""
    waited: list[float | None] = []

    def busy(athlete_id: int, *, wait_s: float | None = None) -> None:
        waited.append(wait_s)
        raise locks.AthleteBusy

    monkeypatch.setattr(locks, "lock_athlete", busy)
    response = api.put("me/home-zone", {"home_zone": "America/New_York"})
    assert (response.status_code, is_json(response)) == (409, {"code": "busy"})
    assert waited == [processing.EDIT_LOCK_WAIT_S]
    assert days.home_zone_of(owner).key == "Europe/Budapest"


@pytest.mark.django_db
def test_setting_the_home_zone_marks_what_it_moves(api: ApiClient, history: History) -> None:
    """Through ``days.set_home_zone``: the indoor ride has no offset, so its day follows the zone."""
    FitnessRecomputeMark.objects.of(history.athlete).delete()
    assert api.put("me/home-zone", {"home_zone": "Pacific/Kiritimati"}).status_code == 200
    assert FitnessRecomputeMark.objects.of(history.athlete).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("zone", ["Mars/Olympus_Mons", "localtime", "Factory", "../etc/passwd", "", "x" * 65])
def test_an_unknown_zone_is_a_422_with_a_code(api: ApiClient, owner: Athlete, zone: str) -> None:
    response = api.put("me/home-zone", {"home_zone": zone})
    assert response.status_code == 422
    body = is_json(response)
    if len(zone) > 64:
        assert body == {"code": "invalid_request", "detail": [
            {"loc": ["body", "home_zone"], "type": "string_too_long"}]}
    else:
        assert body == {"code": "zone_refused",
                        "detail": [{"loc": ["body", "home_zone"], "type": "zone_refused"}]}
    assert not AthleteProfile.objects.of(owner).exists()


@pytest.mark.django_db
def test_the_home_zone_takes_a_json_object_only(api: ApiClient) -> None:
    missing = {"code": "invalid_request", "detail": [{"loc": ["body", "home_zone"], "type": "missing"}]}
    for body in (["Europe/Vienna"], "Europe/Vienna", {"zone": "Europe/Vienna"}):
        assert is_json(api.put("me/home-zone", body)) == missing, body
    assert is_json(api.call("put", "me/home-zone")) == {  # no body at all
        "code": "invalid_request", "detail": [{"loc": ["body"], "type": "missing"}]}
    wrong = api.put("me/home-zone", {"home_zone": 1})
    assert (wrong.status_code, is_json(wrong)) == (422, {
        "code": "invalid_request", "detail": [{"loc": ["body", "home_zone"], "type": "string_type"}]})


# --- privacy ----------------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_an_api_error_never_carries_a_value_a_date_or_a_name(
        api: ApiClient, history: History, caplog: pytest.LogCaptureFixture) -> None:
    """Values sent to the API come back in no error and reach no log: a zone, a date, a name."""
    caplog.set_level(logging.DEBUG)
    markers = ("Mars/MARKER_Olympus", "MARKER-2026-03-02", "MARKER Lisbon Name")
    answers = [api.put("me/home-zone", {"home_zone": marker}) for marker in markers]
    answers.append(api.put("me/home-zone", {"home_zone": 3, "name": markers[2], "day": date(2026, 3, 2)
                                            .isoformat()}))
    answers.append(api.call("put", "me/home-zone", raw=markers[1], content_type="application/json"))
    answers.append(api.call("put", "me/home-zone", {"home_zone": markers[0]}, token=False))
    for answer in answers:
        assert answer.status_code in (400, 403, 422)
        text = answer.content.decode()
        assert "MARKER" not in text
        assert "Lisbon" not in text
        assert "2026-03-02" not in text
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "MARKER" not in logged
    assert "Lisbon" not in logged
    # A home zone is a hint at where the athlete lives: not even a refused one is logged.
    assert "Olympus" not in logged
