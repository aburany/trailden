"""The pages. The login check (access.py) has already run for every one except /healthz."""

from __future__ import annotations

import logging

from django.db import Error as DatabaseError
from django.db import connection
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from trailden_web.access import athlete_of
from trailden_web.report import build_report, page_rows, problems
from trailden_web.status import collect_status

LOGGER = logging.getLogger("trailden_web.health")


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
    return render(request, "status.html", {
        "rows": page_rows(current),
        "report": build_report(current),
        "all_ok": not problems(current),
    })
