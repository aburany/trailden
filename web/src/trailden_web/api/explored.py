"""``GET explored``: the map's squares he was in in a year, or ever, for the heatmap page's "Explored".
Through ``explored_read.explored`` only.

It takes a year and a sport, as ``GET heatmap``: **never a place** (``api/heatmap.py`` says why). The answer
has every square with who was there first and last, so a tap on the map asks for nothing more. It is where
the athlete trains: ``no-store`` (the API's header), nothing logged, and a refused request answers codes
only."""

from __future__ import annotations

from typing import Annotated

from django.http import HttpRequest
from ninja import Field, Router

from trailden_web.api.core import as_known, athlete, log_unknown
from trailden_web.api.schemas import (
    HEATMAP_YEAR_MAX,
    HEATMAP_YEAR_MIN,
    Explored,
    ExploredSquares,
    ExploredVisit,
    Sport,
    responses,
)
from trailden_web.training import explored_read

router = Router(tags=["heatmap"])


@router.get("/explored", operation_id="explored", response=responses(Explored, 422))
def explored(request: HttpRequest,
             year: Annotated[int, Field(ge=HEATMAP_YEAR_MIN, le=HEATMAP_YEAR_MAX)] | None = None,
             sport: Sport | None = None) -> Explored:
    """The squares of the map the outdoor workouts of ``year`` (local days; None: every year) were in, of one
    ``sport`` or all, how many of them were new that year, and the largest block."""
    found = explored_read.explored(athlete(request), year=year, sport=None if sport is None else sport.value)
    sports = [known for family in found.sports if (known := as_known(Sport, family)) is not None]
    log_unknown("explored", "sport", len(found.sports) - len(sports))
    squares = found.squares
    return Explored(
        year=year, sport=sport,
        squares=ExploredSquares(column=squares.column, row=squares.row, workouts=squares.workouts,
                                in_year=squares.in_year, first=squares.first, newest=squares.newest),
        visits=[ExploredVisit(workout_id=one.activity_id, day=one.day) for one in found.visits],
        total=found.total, new=found.new, block=found.block, sports=sports,
        capped=len(squares) < found.total, pending=found.pending, missing=found.missing)
