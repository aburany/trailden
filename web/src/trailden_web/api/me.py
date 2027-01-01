"""``GET me`` and ``PUT me/home-zone``: who is signed in, and the one setting so far.

``me`` is what a page asks first (design review, S4): the email, the home zone and the server's today in it,
the first and the last workout's day (the empty state and the default range of every page), the day of the
last one with a line on the heatmap (the year that page opens on), counts, the release, and the CSRF token
(the cookie is HttpOnly, so a script can't read it there). Setting the home zone is the first unsafe call: it
goes through ``days.set_home_zone``, which marks what a zone change moves. It waits a few seconds at most for
the athlete's lock (a long recompute may hold it): ``409 busy``.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest
from django.middleware.csrf import get_token
from ninja import Router

from trailden_web import clock
from trailden_web.api.core import ApiError, athlete
from trailden_web.api.schemas import Counts, HomeZone, HomeZoneIn, Me, responses
from trailden_web.report import UNKNOWN
from trailden_web.status import read_release
from trailden_web.training import activities_read, days, display_read, locks, processing
from trailden_web.training.zones import ZoneRefused

ZONE_REFUSED = "zone_refused"
BUSY = "busy"  # as the workout's edit (``api.workout``)

router = Router(tags=["me"])


@router.get("/me", operation_id="me", response=responses(Me))
def me(request: HttpRequest) -> Me:
    who = athlete(request)
    home = days.home_zone_of(who)
    found = activities_read.overview(who)
    release = read_release(settings.TRAILDEN_RELEASE_FILE)
    return Me(
        email=who.email, home_zone=home.key, today=clock.today_in(home), first_workout_day=found.first_day,
        last_workout_day=found.last_day, last_line_day=display_read.last_line_day(who),
        counts=Counts(workouts=found.workouts, files_waiting=found.files_waiting,
                      files_failed=found.files_failed),
        release=None if release == UNKNOWN else release,
        # get_token also has Django's CSRF middleware set the cookie on this answer.
        csrf_token=get_token(request))


@router.put("/me/home-zone", operation_id="set_home_zone", response=responses(HomeZone, 409, 422))
def set_home_zone(request: HttpRequest, body: HomeZoneIn) -> HomeZone:
    try:
        zone = days.set_home_zone(athlete(request), body.home_zone, wait_s=processing.EDIT_LOCK_WAIT_S)
    except locks.AthleteBusy:
        raise ApiError(409, BUSY) from None
    except ZoneRefused:
        raise ApiError(422, ZONE_REFUSED, loc=("body", "home_zone")) from None
    return HomeZone(home_zone=zone.key, today=clock.today_in(zone))
