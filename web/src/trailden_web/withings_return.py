"""The address Withings sends his browser back to after he said yes (or no): ``/withings/return``.

It is behind the login like every page, so only he gets here. What the address carries is used at once
(``withings_state.finish``: the word he was sent with works once, and the code lives 30 seconds), and he is
sent on to the Settings page with one fixed word in its address. So the code is in no page, in no history
entry he can go back to, and in no address another site is told. For the same reason nothing that goes wrong
here ends as an error page: that would leave the code in the address bar.
"""

from __future__ import annotations

import logging

from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from trailden_web import clock
from trailden_web.access import athlete_of
from trailden_web.training import withings_state

LOGGER = logging.getLogger("trailden_web.training")


@never_cache
@require_GET
def withings_return(request: HttpRequest) -> HttpResponse:
    answer = {name: request.GET.get(name, "") for name in ("state", "code")}
    who = athlete_of(request)
    try:
        ending = withings_state.finish(who, answer, clock.now())
    except Exception as exc:  # noqa: BLE001 (the database, mostly: only its class name may be logged)
        LOGGER.error("withings sign-in failed: %s", type(exc).__name__)
        ending = withings_state.Ending.FAILED
    response = HttpResponseRedirect(f"/settings?withings={ending.value}")
    response.status_code = 303
    return response
