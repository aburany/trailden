"""``GET heatmap`` (step 7c, phase C): the light lines of one year's outdoor workouts, or of every year's,
for the heatmap page. ``POST heatmap/detail`` (heatmap round 2): the detailed lines of a zoomed-in map's box.

Through ``display_read.heatmap`` and ``display_read.heatmap_detail`` only: outdoor workouts, their overview
(25 m) or detail (3 m) lines, never a cut segment (a car drive or a lift) and never an indoor workout; one
sport or all.

**No box in a URL** (review of 7c, S1): the GET takes a year and a sport, never a place. A query string is a
URL, and anything between the browser and the app (a tunnel's edge, a proxy, a development server's request
lines) may log a whole URL. A query parameter a call doesn't name is ignored, as by every call of the API (a
test holds that a box sent anyway changes nothing). The detailed lines need the map's box: it goes in a POST
body (the CSRF token and the origin check, as every unsafe call), never a URL.

**A year at a time, or every year** (our choice, plan item 58; every year since heatmap round 2, the page's
"All years"): an answer is one calendar year of local days, or the whole history when no year is asked.
Measured on ten made-up years (web README, "The heatmap"): one year is a few hundred kilobytes in tens of
milliseconds, the whole history megabytes (3.5 MB, 1 MB gzipped, about 100 ms). Either is capped at
``POINTS_MAX`` points (``capped``: the oldest lines left out), so one answer stays bounded whatever the
history holds. ``pending``, ``missing`` and ``outdated`` are of the year asked (review of 7c, S4), of the
whole history without one.

**The detailed lines** (heatmap round 2): the page asks for its view's box from zoom 13 on (map/heatmap.ts),
and the answer is each workout's stored 3 m line clipped to that box grown by ``DETAIL_MARGIN`` on every side.
Bounded three ways: a box over ``DETAIL_SPAN_MAX`` each way is refused (``box_too_large``, codes only), at
most ``DETAIL_LINES_MAX`` lines are read and ``DETAIL_POINTS_MAX`` points answered, the newest first
(``capped``). No new stored line: the clip is ``display_read.clipped``, on the way out.

**Points are sent to 5 decimals** of a degree (about a metre; the light line is simplified to 25 m, the
detailed one to 3 m): the stored lines have 6 (``trailden_engine.display.route.DECIMALS``, for the 3 m line of
a workout's own page), which the heatmap doesn't need (review of 7c, C6: about 10 % less to send). Rounded
here, on the way out; the engine and the stored lines are unchanged.

**Positions.** Both answers hold where the athlete trains: ``no-store`` (the API's header), nothing here logs
a position, and a refused request answers codes only, never a value sent.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from django.http import HttpRequest
from ninja import Field, Router

from trailden_web.api.core import ApiError, as_known, athlete, log_unknown
from trailden_web.api.schemas import (
    HEATMAP_YEAR_MAX,
    HEATMAP_YEAR_MIN,
    Heatmap,
    HeatmapBox,
    HeatmapDetail,
    HeatmapDetailIn,
    HeatmapLine,
    Sport,
    responses,
)
from trailden_web.training import display_read

YEAR_MIN, YEAR_MAX = HEATMAP_YEAR_MIN, HEATMAP_YEAR_MAX  # as the calendar's (api/workouts.py)
# The most points one answer holds: about 5 MB of JSON (25 bytes a point, measured). A size limit, not a
# promise that a year fits: the engine keeps an overview line under 2 000 points, so 100 workouts at that most
# fill it; the public samples average 93 points a line at 25 m (engine README, "The route line"), so a year of
# 400 outdoor workouts like them is about 37 000; the busiest of ten made-up years holds 8 900 (web README,
# "The heatmap").
POINTS_MAX = 200_000
WORLD = (-90.0, -180.0, 90.0, 180.0)
DECIMALS = 5  # of a degree, sent: about 1.1 m of latitude, well under the line's 25 m

# The detailed lines (heatmap round 2: ``POST heatmap/detail``). The page asks from zoom 13 on, where its
# widest map (the frame's 1152 pixels) shows 0.099 of a degree of longitude; a box may be twice that each way
# (a larger screen, a tilted map's view is shrunk by the page first). The answer is clipped to the box grown
# by a quarter of its size on every side, so the lines don't end at the screen's edge while it pans. At most
# 1000 lines are read (the newest; about 0.3 s of parsing at the measured 0.25 ms a line) and 80,000 points
# answered (about 1.7 MB as the API writes it, 0.4 MB gzipped): web README, "The heatmap", for the numbers.
DETAIL_SPAN_MAX = 0.2  # degrees of latitude, and of longitude, the box asked may span
DETAIL_MARGIN = 0.25  # the box grows by this share of its size on every side
DETAIL_LINES_MAX = 1000
DETAIL_POINTS_MAX = 80_000
BOX_REFUSED = "box_refused"  # south above north, or west above east
BOX_TOO_LARGE = "box_too_large"  # more than DETAIL_SPAN_MAX each way

router = Router(tags=["heatmap"])


def days_of(year: int | None) -> tuple[date | None, date | None]:
    """The local days of ``year``, first and last; both None for every year."""
    return (None, None) if year is None else (date(year, 1, 1), date(year, 12, 31))


def _points(segment: display_read.HeatmapSegment) -> list[list[float]]:
    """A segment's points as GeoJSON wants them (``[longitude, latitude]``), to ``DECIMALS`` (``+ 0.0``: never
    a "-0.0")."""
    return [[round(lon, DECIMALS) + 0.0, round(lat, DECIMALS) + 0.0] for lon, lat in segment.coordinates()]


def _known(lines: tuple[display_read.HeatmapLine, ...],
           operation: str) -> list[tuple[display_read.HeatmapLine, Sport]]:
    """The lines with their sport as the contract names it: a line of a sport it no longer names (rows of an
    older engine) is left out, and logged by count."""
    known = [(line, family) for line in lines if (family := as_known(Sport, line.family)) is not None]
    log_unknown(operation, "sport", len(lines) - len(known))
    return known


@router.get("/heatmap", operation_id="heatmap", response=responses(Heatmap, 422))
def heatmap(request: HttpRequest, year: Annotated[int, Field(ge=YEAR_MIN, le=YEAR_MAX)] | None = None,
            sport: Sport | None = None) -> Heatmap:
    """The outdoor workouts of ``year`` (local days; None: every year), one ``sport`` or all, anywhere in the
    world. ``pending``, ``missing`` and ``outdated`` are of that year (every sport), of the whole history
    without one."""
    first, last = days_of(year)
    found = display_read.heatmap(athlete(request), WORLD, sport=None if sport is None else sport.value,
                                 first=first, last=last)
    known = _known(found.lines, "heatmap")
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


def _grown(body: HeatmapDetailIn) -> tuple[float, float, float, float]:
    """The box asked, checked (codes only: ``box_refused`` where south is above north or west above east,
    ``box_too_large`` past ``DETAIL_SPAN_MAX``, on the field at fault), then grown by ``DETAIL_MARGIN`` of its
    size on every side, its latitudes kept within -90 to 90."""
    south, west, north, east = body.south, body.west, body.north, body.east
    if south > north:
        raise ApiError(422, BOX_REFUSED, loc=("body", "north"))
    if west > east:
        raise ApiError(422, BOX_REFUSED, loc=("body", "east"))
    if north - south > DETAIL_SPAN_MAX:
        raise ApiError(422, BOX_TOO_LARGE, loc=("body", "north"))
    if east - west > DETAIL_SPAN_MAX:
        raise ApiError(422, BOX_TOO_LARGE, loc=("body", "east"))
    across, along = (north - south) * DETAIL_MARGIN, (east - west) * DETAIL_MARGIN
    return max(-90.0, south - across), west - along, min(90.0, north + across), east + along


@router.post("/heatmap/detail", operation_id="heatmap_detail", response=responses(HeatmapDetail, 422))
def heatmap_detail(request: HttpRequest, body: HeatmapDetailIn) -> HeatmapDetail:
    """The detailed (3 m) lines of the outdoor workouts of ``year`` (local days; None: every year), one
    ``sport`` or all, that pass through the box asked, clipped to it grown by a margin (``box`` in the
    answer), the newest first as far as the caps go (``capped``: some left out). The box comes in the body,
    never a URL; a box refused answers codes only."""
    grown = _grown(body)
    first, last = days_of(body.year)
    sport = None if body.sport is None else body.sport.value
    found = display_read.heatmap_detail(athlete(request), grown, sport=sport, first=first, last=last,
                                        max_lines=DETAIL_LINES_MAX, max_points=DETAIL_POINTS_MAX)
    known = _known(found.lines, "heatmap_detail")
    south, west, north, east = grown
    return HeatmapDetail(
        year=body.year, sport=body.sport, box=HeatmapBox(south=south, west=west, north=north, east=east),
        lines=[HeatmapLine(workout_id=line.activity_id, sport=family,
                           segments=[_points(segment) for segment in line.segments])
               for line, family in known],
        points=sum(line.points for line, _ in known), capped=found.capped)
