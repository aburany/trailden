"""The server's pages, and the shell of the built ones. The login check (access.py) has already run for
every one except /healthz."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, tzinfo
from pathlib import Path

from django.conf import settings
from django.db import Error as DatabaseError
from django.db import connection
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseNotAllowed,
    HttpResponseRedirect,
)
from django.shortcuts import render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.views.csrf import csrf_failure as django_csrf_failure
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from trailden_web import serving, statefiles, testsite
from trailden_web.access import athlete_of
from trailden_web.api.core import CSRF_FAILED, NOT_FOUND, error_response
from trailden_web.headers import use_app_policy
from trailden_web.report import (
    UPDATE_RUNNING_MAX_MINUTES,
    UpdateResult,
    build_report,
    is_newer,
    page_rows,
    problems,
    release_key,
    update_card,
)
from trailden_web.status import collect_status, read_release
from trailden_web.training import days

LOGGER = logging.getLogger("trailden_web.health")
REQUESTED = {"check", "update"}  # the two words the status page takes back from its own redirect


def _plain(text: str, status: int) -> HttpResponse:
    response = HttpResponse(text, status=status, content_type="text/plain; charset=utf-8")
    response["Cache-Control"] = "no-store"
    return response


@require_GET
def healthz(request: HttpRequest) -> HttpResponse:
    """200 "ok" when the database answers, else 503 "not ok". Nothing else is ever in the body."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            answer = cursor.fetchone()
    except DatabaseError:
        LOGGER.error("health check: database did not answer")  # the error text is left out on purpose
        return _plain("not ok", 503)
    return _plain("ok", 200) if answer == (1,) else _plain("not ok", 503)


def csrf_failure(request: HttpRequest, reason: str = "") -> HttpResponse:
    """Django's CSRF refusal (``CSRF_FAILURE_VIEW``). Under ``/api/`` it is the API's JSON 403, like every API
    error (an unsafe call to a path no route has, which Django's check refuses before the API is reached);
    elsewhere it is Django's own page."""
    if request.path_info == "/api" or request.path_info.startswith("/api/"):
        return error_response(403, CSRF_FAILED)
    return django_csrf_failure(request, reason=reason)


# The first part of a path the pages' own routes may never use (web/README.md, "The built pages"): the server
# answers those. A path under one of them that no route matched is a 404, never the shell: a script that asks
# for a chunk an update removed must get an error, not a page.
RESERVED = ("status", "healthz", "api", "assets", "withings")


def _not_found(api: bool) -> HttpResponse:
    if api:
        return error_response(404, NOT_FOUND)
    return _plain("Not found.", 404)


def app_shell(request: HttpRequest, rest: str = "") -> HttpResponseBase:
    """``/`` and every other path no route matched: the pages' shell (``index.html`` of the build), which runs
    the React app; the app reads the path and shows its page. ``Cache-Control: no-cache`` (asked again at each
    load, so a new release is seen) and the app policy (``headers.py``).

    While there is no build (before phase B of step 7, or in development before the first build) this is a
    plain server page that says so, with the sign-in and a link to the status page."""
    first = rest.split("/", 1)[0]
    if first in RESERVED:
        return _not_found(api=first == "api")
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    shell = serving.read_shell()
    if shell is None:
        response = render(request, "home.html", {"email": athlete_of(request).email,
                                                 "test_site": testsite.is_test_site()})
        add_never_cache_headers(response)
        return response
    response = HttpResponse(testsite.marked(shell), content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    return use_app_policy(response)


def _home_zone(request: HttpRequest) -> tzinfo:
    """The home zone of the one who looks; UTC when the database can't say (the page is made for that day)."""
    try:
        return days.home_zone_of(athlete_of(request))
    except DatabaseError:
        return UTC


@never_cache
@require_GET
def status(request: HttpRequest) -> HttpResponse:
    """The status page: what runs, what is waiting, and a report to paste into the chat."""
    current = collect_status()
    asked = request.GET.get("requested", "")
    return render(request, "status.html", {
        "rows": page_rows(current, _home_zone(request)),
        "report": build_report(current),
        "all_ok": not problems(current),
        "card": update_card(current),
        "test_site": testsite.is_test_site(),
        "requested": asked if asked in REQUESTED else "",  # only one of the two words is ever shown
    })


def _busy() -> bool:
    """Whether a request is already waiting for the NAS, an update is running, or the page sent a request less
    than ``TRAILDEN_UPDATE_PRESS_GAP_SECONDS`` ago. A result that says "running" counts for two hours, like on
    the status page: after that it is a crashed update, and the buttons come back.

    The gap is needed because root deletes a request first thing (ops/update.sh), so "a request is waiting" is
    over a moment after each press; without it nothing would space the presses, and trailden-update.path stops
    watching when the service is started too often (review 3, A1). It is counted from the page's own record
    (``statefiles.sent_record``), because root writes nothing for some answers."""
    request = Path(settings.TRAILDEN_UPDATE_REQUEST_FILE)
    if statefiles.request_waiting(request):
        return True
    if statefiles.request_sent_within(request, settings.TRAILDEN_UPDATE_PRESS_GAP_SECONDS, now=time.time()):
        return True
    result = statefiles.read_update_result(Path(settings.TRAILDEN_UPDATE_RESULT_FILE), now=datetime.now(UTC))
    return (isinstance(result, UpdateResult) and result.outcome == "running"
            and result.minutes_ago <= UPDATE_RUNNING_MAX_MINUTES)


def _rollback_failed() -> bool:
    """Whether update-result says rollback_failed (also the record of an update that was cut off)."""
    result = statefiles.read_update_result(Path(settings.TRAILDEN_UPDATE_RESULT_FILE), now=datetime.now(UTC))
    return isinstance(result, UpdateResult) and result.outcome == "rollback_failed"


def _busy_reply() -> HttpResponse:
    return _plain("A request is already waiting, an update is running, or a button was pressed a moment ago. "
                  "Reload the page in a few seconds.", 409)


def _queue(text: str, word: str) -> HttpResponse:
    """Leave the request for the NAS (ops/update.sh does the rest) and go back to the status page."""
    request = Path(settings.TRAILDEN_UPDATE_REQUEST_FILE)
    try:
        statefiles.write_update_request(request, text)
    except FileExistsError:
        # Another press got its request in after this one's check (review 3, A5): that one is kept.
        return _busy_reply()
    except (OSError, ValueError) as error:
        LOGGER.error("update request: could not be saved (%s)", type(error).__name__)  # the class only
        return _plain("The request could not be saved.", 503)
    try:
        statefiles.note_request_sent(request)
    except OSError as error:
        # The request is out and root will take it; only the gap before the next press is lost this once.
        LOGGER.warning("update request: the time of the press could not be noted (%s)", type(error).__name__)
    return HttpResponseRedirect(f"{reverse('status')}?requested={word}", status=303)


@never_cache
@require_POST
def update_check(request: HttpRequest) -> HttpResponse:
    """The "Check for updates" button."""
    if _busy():
        return _busy_reply()
    return _queue("check", "check")


@never_cache
@require_POST
def update_run(request: HttpRequest) -> HttpResponse:
    """The "Update to vN.N.N" button. The version in the form is believed only if it is the one this page
    read itself from ``update-available`` (the newest release the last check noted) and it is newer than
    the one running."""
    if _busy():
        return _busy_reply()
    if _rollback_failed():
        # ops/update.sh refuses an update request then, and writes nothing: say so here instead of
        # "Requested".
        return _plain("The last update needs fixing on the NAS first (see \"If an update fails\" in "
                      "ops/README.md). Reload the page.", 409)
    tag = request.POST.get("tag", "")
    found = statefiles.read_update_available(settings.TRAILDEN_UPDATE_AVAILABLE_FILE)
    running = read_release(settings.TRAILDEN_RELEASE_FILE)
    if release_key(tag) is None or tag != found or not is_newer(tag, running):
        return _plain("That is not the newest release this page found. Reload the page.", 409)
    return _queue(f"update {tag}", "update")
