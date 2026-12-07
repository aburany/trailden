"""``GET freshness``: whether what the pages show of the athlete is up to date (design review, S3; step 7a).

One answer for the athlete (``training/freshness_read.py``): pending (files or a recompute wait for the
worker), stalled (pending, but no job of this athlete waits or runs, or the worker is silent), outdated
(another engine version). Not settled is per number, in the rows. The pages poll it while something is pending
and ask for their data again when it clears.
"""

from __future__ import annotations

from django.http import HttpRequest
from ninja import Router

from trailden_web import clock
from trailden_web.api.core import athlete
from trailden_web.api.schemas import Freshness, StalledReason, responses
from trailden_web.training import freshness_read

router = Router(tags=["freshness"])


@router.get("/freshness", operation_id="freshness", response=responses(Freshness))
def freshness(request: HttpRequest) -> Freshness:
    found = freshness_read.freshness(athlete(request), now=clock.now())
    return Freshness(pending=found.pending, stalled=found.stalled,
                     why=[StalledReason(code) for code in found.why], outdated=found.outdated)
