"""``GET heatmap`` (step 7c, phase C): the light lines of one year's outdoor workouts, for the heatmap page.

Through ``display_read.heatmap`` (and its ``checked_box``) only: outdoor workouts, their overview (25 m)
lines, never a cut segment (a car drive or a lift) and never an indoor workout; one sport or all; within a
box, or the whole world when none is given (the page gives none: no position ever goes into an address).

**A year at a time** (our choice, plan item 58): every answer is one calendar year of local days. Measured on
ten made-up years (web README, "The heatmap"): the whole history at once is megabytes, one year a few hundred
kilobytes in tens of milliseconds; a year is also what the page shows. A year is still capped at
``POINTS_MAX`` points (``capped``: its oldest lines left out), so one answer stays bounded whatever a year
holds.

**Positions.** This answer holds where the athlete trains: ``no-store`` (the API's header), nothing here logs,
and a refused request answers codes only, never a value sent (a test sends a box and finds none of its numbers
in the answer or a log).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from django.http import HttpRequest
from ninja import Field, Router

from trailden_web.api.core import ApiError, athlete
from trailden_web.api.schemas import Finite, Heatmap, HeatmapLine, Sport, responses
from trailden_web.training import display_read

# A box that isn't one: not all four sides, or south above north, or west above east.
BOX_REFUSED = "box_refused"
YEAR_MIN, YEAR_MAX = 1900, 9998  # as the calendar's (api/workouts.py)
# How far west or east a box may reach: a map that wraps shows longitudes past ±180 (a turn and a half).
LON_MAX = 540.0
# The most points one answer holds: about 5 MB of JSON (25 bytes a point, measured). A size limit, not a
# promise that a year fits: the engine keeps an overview line under 2 000 points, so 100 workouts at that most
# fill it; the public samples average 93 points a line at 25 m (engine README, "The route line"), so a year of
# 400 outdoor workouts like them is about 37 000; the busiest of ten made-up years holds 8 900 (web README,
# "The heatmap").
POINTS_MAX = 200_000
WORLD = (-90.0, -180.0, 90.0, 180.0)

Latitude = Annotated[Finite, Field(ge=-90.0, le=90.0)]
Longitude = Annotated[Finite, Field(ge=-LON_MAX, le=LON_MAX)]

router = Router(tags=["heatmap"])


@router.get("/heatmap", operation_id="heatmap", response=responses(Heatmap, 422))
def heatmap(request: HttpRequest, year: Annotated[int, Field(ge=YEAR_MIN, le=YEAR_MAX)],
            sport: Sport | None = None, south: Latitude | None = None, west: Longitude | None = None,
            north: Latitude | None = None, east: Longitude | None = None) -> Heatmap:
    """The outdoor workouts of ``year`` (local days), one ``sport`` or all, whose line meets the box
    (``south``, ``west``, ``north``, ``east`` in degrees, all four or none: none is the whole world). A box
    that isn't one: ``422 box_refused``."""
    sides = {"south": south, "west": west, "north": north, "east": east}
    given = [name for name, value in sides.items() if value is not None]
    if given and len(given) < len(sides):
        raise ApiError(422, BOX_REFUSED, loc=("query", next(n for n, v in sides.items() if v is None)))
    box = WORLD if not given else (south, west, north, east)
    try:
        asked = display_read.checked_box(box)  # type: ignore[arg-type]
    except ValueError:
        raise ApiError(422, BOX_REFUSED, loc=("query", "south")) from None
    found = display_read.heatmap(athlete(request), asked, sport=None if sport is None else sport.value,
                                 first=date(year, 1, 1), last=date(year, 12, 31))
    # Capped from the newest back: the latest lines are kept when a year holds more than one answer does.
    kept: list[display_read.HeatmapLine] = []
    points = 0
    for line in reversed(found.lines):
        if points + line.points > POINTS_MAX:
            break
        kept.append(line)
        points += line.points
    kept.reverse()
    return Heatmap(
        year=year, sport=sport,
        lines=[HeatmapLine(workout_id=line.activity_id, sport=Sport(line.family),
                           segments=[segment.coordinates() for segment in line.segments]) for line in kept],
        points=points, capped=len(kept) < len(found.lines), pending=found.pending, missing=found.missing,
        outdated=found.outdated)
