"""``GET freshness``: whether what the pages show of the athlete is up to date (design review, S3; step 7a).

One answer for the athlete (``training/freshness_read.py``): pending (files or a recompute wait for the
worker), stalled (pending, but no job of this athlete waits or runs, or the worker is silent), outdated
(another engine version). Not settled is per number, in the rows. The pages poll it while something is
pending and ask for their data again when it clears. ``changed`` (``training/changes_read.py``) is a word
that differs once anything he sees has changed: an open page asks once a minute, and asks for its data again
when it differs.
"""

from __future__ import annotations

from django.http import HttpRequest
from ninja import Router

from trailden_web import clock
from trailden_web.api.core import athlete
from trailden_web.api.schemas import Freshness, StalledReason, responses
from trailden_web.training import changes_read, days, freshness_read

router = Router(tags=["freshness"])


@router.get("/freshness", operation_id="freshness", response=responses(Freshness))
def freshness(request: HttpRequest) -> Freshness:
    who = athlete(request)
    found = freshness_read.freshness(who, now=clock.now())
    today = clock.today_in(days.home_zone_of(who))
    return Freshness(pending=found.pending, stalled=found.stalled,
                     why=[StalledReason(code) for code in found.why], outdated=found.outdated,
                     changed=changes_read.changed(who, today=today, outdated=found.outdated))
