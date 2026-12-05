"""The pages. The login check (access.py) has already run for every one except /healthz."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.db import Error as DatabaseError
from django.db import connection
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from trailden_web import statefiles
from trailden_web.access import athlete_of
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


@never_cache
@require_GET
def home(request: HttpRequest) -> HttpResponse:
    return render(request, "home.html", {"email": athlete_of(request).email})


@never_cache
@require_GET
def status(request: HttpRequest) -> HttpResponse:
    """The status page: what runs, what is waiting, and a report to paste into the chat."""
    current = collect_status()
    asked = request.GET.get("requested", "")
    return render(request, "status.html", {
        "rows": page_rows(current),
        "report": build_report(current),
        "all_ok": not problems(current),
        "card": update_card(current),
        "requested": asked if asked in REQUESTED else "",  # only one of the two words is ever shown
    })


def _busy() -> bool:
    """Whether a request is already waiting for the NAS, or an update is running. A result that says
    "running" counts for two hours, like on the status page: after that it is a crashed update, and the
    buttons come back."""
    if statefiles.request_waiting(Path(settings.TRAILDEN_UPDATE_REQUEST_FILE)):
        return True
    result = statefiles.read_update_result(Path(settings.TRAILDEN_UPDATE_RESULT_FILE), now=datetime.now(UTC))
    return (isinstance(result, UpdateResult) and result.outcome == "running"
            and result.minutes_ago <= UPDATE_RUNNING_MAX_MINUTES)


def _busy_reply() -> HttpResponse:
    return _plain("A request is already waiting, or an update is running. Reload the page.", 409)


def _queue(text: str, word: str) -> HttpResponse:
    """Leave the request for the NAS (ops/update.sh does the rest) and go back to the status page."""
    try:
        statefiles.write_update_request(settings.TRAILDEN_UPDATE_REQUEST_FILE, text)
    except (OSError, ValueError) as error:
        LOGGER.error("update request: could not be saved (%s)", type(error).__name__)  # the class only
        return _plain("The request could not be saved.", 503)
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
    tag = request.POST.get("tag", "")
    found = statefiles.read_update_available(settings.TRAILDEN_UPDATE_AVAILABLE_FILE)
    running = read_release(settings.TRAILDEN_RELEASE_FILE)
    if release_key(tag) is None or tag != found or not is_newer(tag, running):
        return _plain("That is not the newest release this page found. Reload the page.", 409)
    return _queue(f"update {tag}", "update")
