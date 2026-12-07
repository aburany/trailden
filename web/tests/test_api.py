"""The API made once (step 7.0): sign-in, the CSRF token, JSON for every answer, strict JSON, the error shape,
the logs, and the two endpoints of this step (``me`` and the home zone)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import pytest
from access_helpers import OWNER
from api_helpers import API, UNSAFE, ApiClient, History
from api_probe_urls import MARKER, PROBE
from django.http import HttpResponse
from django.test import Client
from pytest_django.fixtures import Settings

from trailden_web.api import PREFIX
from trailden_web.api import api as real_api
from trailden_web.core.models import Athlete
from trailden_web.training import days
from trailden_web.training.models import AthleteProfile, FitnessRecomputeMark

METHODS = ["get", "head", "post", "put", "patch", "delete", "options"]
FOREIGN = "https://evil.example"


def operations() -> list[tuple[str, str, str]]:
    """The API's own list of operations: (path, method, operation id), from its schema."""
    found = []
    for path, entry in real_api.get_openapi_schema(path_prefix=PREFIX)["paths"].items():
        for method, operation in entry.items():
            found.append((path, method, operation["operationId"]))
    return found


def is_json(response: HttpResponse) -> Any:
    assert response["Content-Type"] == "application/json; charset=utf-8", response["Content-Type"]
    return json.loads(response.content)


def test_the_walk_finds_the_operations_of_this_step() -> None:
    assert {(p, m) for p, m, _ in operations()} == {(API + "me", "get"), (API + "me/home-zone", "put")}


def test_every_operation_has_an_explicit_id() -> None:
    """The ids are the front end's method names (the default would be <module>_<function>, renamed by moving a
    function)."""
    found = operations()
    assert all(op_id and "trailden" not in op_id for _, _, op_id in found)
    assert len({op_id for _, _, op_id in found}) == len(found)


# --- the door: sign-in, the origin and the CSRF token -------------------------------------------------------


@pytest.mark.parametrize("method", METHODS)
def test_no_login_is_403_on_every_operation(client: Client, method: str) -> None:
    """The login check answers first, in plain text, as on every other route."""
    for path, _, _ in operations():
        response = getattr(client, method)(path)
        assert response.status_code == 403, (method, path)
        assert response["Content-Type"].startswith("text/plain")
        assert response.content == (b"" if method == "head" else b"Forbidden\n")


@pytest.mark.django_db
def test_an_unsafe_call_without_an_origin_or_from_another_site_is_403(api: ApiClient) -> None:
    """The origin check answers before the API (plain text, like the status page's buttons)."""
    for path, method, _ in operations():
        if method not in UNSAFE:
            continue
        no_origin = {k: v for k, v in api.headers.items() if k != "Origin"}
        api.client.cookies.clear()
        for headers in (no_origin, {**api.headers, "Origin": FOREIGN}):
            response = getattr(api.client, method)(path, "{}", content_type="application/json", headers={
                **headers, "X-CSRFToken": api.token()})
            assert response.status_code == 403, (path, headers.get("Origin"))
            assert response.content == b"Forbidden\n"


@pytest.mark.django_db
def test_an_unsafe_call_without_the_csrf_token_is_403_and_with_it_gets_through(api: ApiClient) -> None:
    for path, method, _ in operations():
        if method not in UNSAFE:
            continue
        refused = api.call(method, path, {}, token=False)
        assert refused.status_code == 403, path
        assert is_json(refused) == {"code": "csrf_failed"}
        wrong = api.call(method, path, {}, token=False, headers={"X-CSRFToken": "x" * 32})
        assert (wrong.status_code, is_json(wrong)) == (403, {"code": "csrf_failed"})
        # The positive control: the same call with the token passes the door (an empty body is a 422).
        passed = api.call(method, path, {})
        assert passed.status_code == 422, path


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
@pytest.mark.parametrize("method", METHODS)
def test_every_signed_in_answer_is_json_with_no_store(api: ApiClient, method: str) -> None:
    """Every operation's path, with every method: the right one, and the wrong ones (405)."""
    for path, _, _ in operations():
        response = api.call(method, path, {})
        if method == "head":  # a HEAD answer has no body
            assert response.status_code == 405
            assert response["Content-Type"].startswith("application/json")
        else:
            assert isinstance(is_json(response), dict), (method, path)
        assert response["Cache-Control"] == "no-store", (method, path)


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
    """GET and PATCH on one path: the log names the operation that ran, its method and the route with its
    placeholder, never the id in the real path."""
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
        "last_workout_day": None, "counts": {"workouts": 0, "files_waiting": 0, "files_failed": 0},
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
