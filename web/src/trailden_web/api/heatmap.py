"""``GET heatmap`` (step 7c, phase C): the light lines of one year's outdoor workouts, for the heatmap page.

Through ``display_read.heatmap`` only, asked for the whole world: outdoor workouts, their overview (25 m)
lines, never a cut segment (a car drive or a lift) and never an indoor workout; one sport or all.

**No box** (review of 7c, S1): the call takes a year and a sport, never a place. A query string is a URL, and
anything between the browser and the app (a tunnel's edge, a proxy, a development server's request lines) may
log a whole URL. A query parameter the call doesn't name is ignored, as by every call of the API (a test holds
that a box sent anyway changes nothing). A box, if a page ever needs one, goes in a POST body, never a URL.

**A year at a time** (our choice, plan item 58): every answer is one calendar year of local days. Measured on
ten made-up years (web README, "The heatmap"): the whole history at once is megabytes, one year a few hundred
kilobytes in tens of milliseconds; a year is also what the page shows. A year is still capped at
``POINTS_MAX`` points (``capped``: its oldest lines left out), so one answer stays bounded whatever a year
holds. ``pending``, ``missing`` and ``outdated`` are of the year asked too (review of 7c, S4).

**Points are sent to 5 decimals** of a degree (about a metre; the line is simplified to 25 m): the stored
line has 6 (``trailden_engine.display.route.DECIMALS``, for the 3 m line of a workout's own page), which the
heatmap doesn't need (review of 7c, C6: about 10 % less to send). Rounded here, on the way out; the engine
and the stored line are unchanged.

**Positions.** This answer holds where the athlete trains: ``no-store`` (the API's header), nothing here logs
a position, and a refused request answers codes only, never a value sent.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from django.http import HttpRequest
from ninja import Field, Router

from trailden_web.api.core import as_known, athlete, log_unknown
from trailden_web.api.schemas import Heatmap, HeatmapLine, Sport, responses
from trailden_web.training import display_read

YEAR_MIN, YEAR_MAX = 1900, 9998  # as the calendar's (api/workouts.py)
# The most points one answer holds: about 5 MB of JSON (25 bytes a point, measured). A size limit, not a
# promise that a year fits: the engine keeps an overview line under 2 000 points, so 100 workouts at that most
# fill it; the public samples average 93 points a line at 25 m (engine README, "The route line"), so a year of
# 400 outdoor workouts like them is about 37 000; the busiest of ten made-up years holds 8 900 (web README,
# "The heatmap").
POINTS_MAX = 200_000
WORLD = (-90.0, -180.0, 90.0, 180.0)
DECIMALS = 5  # of a degree, sent: about 1.1 m of latitude, well under the line's 25 m

router = Router(tags=["heatmap"])


def _points(segment: display_read.HeatmapSegment) -> list[list[float]]:
    """A segment's points as GeoJSON wants them (``[longitude, latitude]``), to ``DECIMALS`` (``+ 0.0``: never
    a "-0.0")."""
    return [[round(lon, DECIMALS) + 0.0, round(lat, DECIMALS) + 0.0] for lon, lat in segment.coordinates()]


@router.get("/heatmap", operation_id="heatmap", response=responses(Heatmap, 422))
def heatmap(request: HttpRequest, year: Annotated[int, Field(ge=YEAR_MIN, le=YEAR_MAX)],
            sport: Sport | None = None) -> Heatmap:
    """The outdoor workouts of ``year`` (local days), one ``sport`` or all, anywhere in the world.
    ``pending``, ``missing`` and ``outdated`` are of that year (every sport)."""
    found = display_read.heatmap(athlete(request), WORLD, sport=None if sport is None else sport.value,
                                 first=date(year, 1, 1), last=date(year, 12, 31))
    # A line of a sport the contract no longer names (rows of an older engine) is left out, and logged.
    known = [(line, family) for line in found.lines
             if (family := as_known(Sport, line.family)) is not None]
    log_unknown("heatmap", "sport", len(found.lines) - len(known))
    # Capped from the newest back: the latest lines are kept when a year holds more than one answer does.
    kept: list[tuple[display_read.HeatmapLine, Sport]] = []
    points = 0
    for line, family in reversed(known):
        if points + line.points > POINTS_MAX:
            break
        kept.append((line, family))
        points += line.points
    kept.reverse()
    return Heatmap(
        year=year, sport=sport,
        lines=[HeatmapLine(workout_id=line.activity_id, sport=family,
                           segments=[_points(segment) for segment in line.segments])
               for line, family in kept],
        points=points, capped=len(kept) < len(known), pending=found.pending, missing=found.missing,
        outdated=found.outdated)
