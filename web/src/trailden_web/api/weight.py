"""The page "Weight": one weight a day, a smoothed line, how much it changed, and what he types in.

- ``GET weight``: every day that has a weight. The browser cuts out 3 months or a year itself.
- ``PUT weight/typed``: his weight of a day, added or put in the place of the one he typed in before.
- ``DELETE weight/typed?day=``: the one he typed in for the day; the scale's counts again.

A day and a weight are in a body or a query, never in the path: a refused call's path is logged. Refused, and
nothing stored: ``422`` ``value_out_of_range`` (20 to 400 kg) or ``day_refused`` (after today, before 1970);
``404``: nothing was typed in for the day.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from django.http import HttpRequest
from ninja import Field, Query, Router, Schema
from pydantic import ConfigDict

from trailden_web.api.core import NOT_FOUND, ApiError, athlete
from trailden_web.api.fitness import DAY_REFUSED
from trailden_web.api.schemas import Finite, responses
from trailden_web.core.models import Athlete
from trailden_web.training import weight
from trailden_web.training.weight import Refusal, WeightRefused

router = Router(tags=["weight"])

DAY_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"


class WeightChange(Schema):
    since: date  # the day it is compared with
    kilograms: float  # how much more (or less, below 0) the smoothed value is now


class Weight(Schema):
    """``days``, ``kilograms`` and ``smoothed`` go together, oldest first; a day without a weight is not
    there. ``smoothed``: the average of the weights of that day and the six days before it."""

    today: date  # in his home zone: the last day a weight may be typed in for
    days: list[date]
    kilograms: list[float]
    smoothed: list[float]
    line_starts: list[date]  # where a new line begins: more than two weeks without a weight before it
    typed: list[date]  # the days he typed in
    four_weeks: WeightChange | None  # up to the last weight; None: no weight around four weeks before it
    a_year: WeightChange | None
    unreadable: int  # so many of the scale's weights are stored but can't be read: Settings says what to do


class WeightIn(Schema):
    model_config = ConfigDict(extra="forbid")

    day: Annotated[str, Field(pattern=DAY_PATTERN)]
    kilograms: Annotated[Finite, Field(strict=True)]


@router.get("/weight", operation_id="weight", response=responses(Weight))
def weight_page(request: HttpRequest) -> Weight:
    return _page(athlete(request))


@router.put("/weight/typed", operation_id="type_weight", response=responses(Weight, 422))
def type_weight(request: HttpRequest, body: WeightIn) -> Weight:
    who = athlete(request)
    day = _day(body.day, "body")
    try:
        weight.type_in(who, day, body.kilograms)
    except WeightRefused as refused:
        field = "day" if refused.code is Refusal.DAY else "kilograms"
        raise ApiError(422, refused.code.value, loc=("body", field)) from None
    return _page(who)


@router.delete("/weight/typed", operation_id="remove_weight", response=responses(Weight, 404, 422))
def remove_weight(request: HttpRequest, day: Annotated[str, Query(pattern=DAY_PATTERN)]) -> Weight:
    who = athlete(request)
    if not weight.remove_typed(who, _day(day, "query")):
        raise ApiError(404, NOT_FOUND)
    return _page(who)


def _day(text: str, where: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ApiError(422, DAY_REFUSED, loc=(where, "day")) from None


def change_of(found: tuple[date, float] | None) -> WeightChange | None:
    return None if found is None else WeightChange(since=found[0], kilograms=round(found[1], 3))


def _page(who: Athlete) -> Weight:
    found = weight.read(who)
    return Weight(today=found.today, days=found.days, kilograms=found.kilograms,
                  smoothed=[round(value, 3) for value in found.smoothed], line_starts=found.line_starts,
                  typed=found.typed, four_weeks=change_of(found.four_weeks), a_year=change_of(found.a_year),
                  unreadable=found.unreadable)
