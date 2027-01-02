"""The page "Health": the heart health score, Fitness next to it, and what he types in for the score.

- ``GET health``: both numbers, the eight parts now and a year ago, and every value he typed in.
- ``POST health/entries``: one value, of one kind, for the day it was measured. An older one stays.
- ``DELETE health/entries/{entry_id}``: one of his own.

Refused, and nothing stored: ``422`` with the code of ``health_values.Refusal`` and the field; ``409``
``no_storage_key``: the server has no encryption key, and these values are only ever stored encrypted;
``404``: he has no such value.

The values are in the body, never in the path or the query: a refused call's path is logged. The points and
the values as shown are worked out on the server; the page writes them down and works out nothing.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated

from django.http import HttpRequest
from ninja import Field, Router, Schema
from pydantic import ConfigDict, StrictBool, StrictInt, model_validator

from trailden_connectors.sealing import NoKey
from trailden_engine import heart_score as score
from trailden_engine.heart_score import CholesterolUnit, Part, Smoking, SugarUnit
from trailden_web import clock
from trailden_web.api.core import NOT_FOUND, ApiError, athlete
from trailden_web.api.fitness import DAY_REFUSED
from trailden_web.api.schemas import Finite, responses
from trailden_web.api.weight import DAY_PATTERN
from trailden_web.core.models import Athlete
from trailden_web.training import health, health_page, health_values
from trailden_web.training.codes import HealthKind
from trailden_web.training.health_page import TypedState, WeightState
from trailden_web.training.health_values import Value, ValueRefused

router = Router(tags=["health"])

NO_STORAGE_KEY = "no_storage_key"
Typed = Annotated[Finite, Field(strict=True)]


# --- what is typed in --------------------------------------------------------------------------------------


class _In(Schema):
    model_config = ConfigDict(extra="forbid")


class HeightIn(_In):
    centimetres: Typed  # 100 to 250, one decimal


class BloodPressureIn(_In):
    upper: StrictInt  # 60 to 300 mmHg
    lower: StrictInt  # 30 to 200, and under the upper one
    treated: StrictBool  # he takes medicine for it


class CholesterolIn(_In):
    """The total and the HDL, or the non-HDL alone."""

    unit: CholesterolUnit
    total: Typed | None = None
    hdl: Typed | None = None
    non_hdl: Typed | None = None
    treated: StrictBool


class BloodSugarIn(_In):
    unit: SugarUnit
    value: Typed  # HbA1c; in mmol/mol a whole number
    diabetes: StrictBool


class SmokingIn(_In):
    smoking: Smoking
    stopped_year: StrictInt | None = None  # both, when he stopped; neither otherwise
    stopped_month: StrictInt | None = None
    smoke_at_home: StrictBool


class FoodIn(_In):
    answers: Annotated[list[StrictBool], Field(max_length=score.QUESTIONS)]  # of the 16 questions, in order


class HealthEntryIn(_In):
    """Exactly one of the six."""

    day: Annotated[str, Field(pattern=DAY_PATTERN)]  # when it was measured
    height: HeightIn | None = None
    blood_pressure: BloodPressureIn | None = None
    cholesterol: CholesterolIn | None = None
    blood_sugar: BloodSugarIn | None = None
    smoking: SmokingIn | None = None
    food: FoodIn | None = None

    @model_validator(mode="after")
    def _one(self) -> HealthEntryIn:
        if sum(getattr(self, kind.value) is not None for kind in HealthKind) != 1:
            raise ValueError("exactly one kind")
        return self


# --- what is shown -----------------------------------------------------------------------------------------


class HealthHeight(Schema):
    centimetres: float


class HealthBloodPressure(Schema):
    upper: int
    lower: int
    treated: bool


class HealthCholesterol(Schema):
    unit: CholesterolUnit
    total: float | None
    hdl: float | None
    non_hdl: float  # as typed, or the total less the HDL
    treated: bool


class HealthBloodSugar(Schema):
    unit: SugarUnit
    value: float  # as typed
    shown: float  # to one decimal in percent: the points are those of this number
    diabetes: bool


class HealthSmoking(Schema):
    smoking: Smoking
    stopped_year: int | None
    stopped_month: int | None
    smoke_at_home: bool


class HealthFood(Schema):
    answers: list[bool]


class HealthEntry(Schema):
    """One value he typed in. Of the six only the one of its ``kind`` is there; none: it can't be read."""

    id: int
    kind: HealthKind
    day: date
    readable: bool
    height: HealthHeight | None = None
    blood_pressure: HealthBloodPressure | None = None
    cholesterol: HealthCholesterol | None = None
    blood_sugar: HealthBloodSugar | None = None
    smoking: HealthSmoking | None = None
    food: HealthFood | None = None


class HealthActivity(Schema):
    points: int | None
    minutes: int | None  # a week, over the weeks that are known; None: fewer than 8 of the 12 are
    weeks: int  # that are known
    first: date  # the Monday of the first of the 12 weeks
    last: date  # the Sunday of the last
    unknown: list[date]  # the Mondays of the weeks the app knows nothing about
    waiting: list[date]  # of the weeks with a workout that is still being worked out


class HealthSleep(Schema):
    points: int | None
    minutes: int | None  # asleep, the mean night; None: fewer than 20 nights in the last 84 days
    nights: int
    unreadable: int  # so many stored nights can't be read


class HealthWeight(Schema):
    state: WeightState
    points: int | None
    bmi: float | None  # to one decimal
    kilograms: float | None  # the smoothed weight of ``day``
    day: date | None
    height: int | None  # the entry (its id) the BMI is worked out with
    unreadable: int  # so many stored weights can't be read


class HealthTyped(Schema):
    part: Part
    state: TypedState
    points: int | None
    entry: int | None  # the id of the value that counts, or no longer counts


class HealthSide(Schema):
    """The eight parts as they were on ``day``."""

    day: date
    total: int | None  # 0 to 100; None: not all eight parts are there
    parts_there: int
    activity: HealthActivity
    sleep: HealthSleep
    weight: HealthWeight
    typed: list[HealthTyped]  # the other five, in the page's order


class HealthFitness(Schema):
    """The number of the page Fitness, every sport together."""

    today: float | None
    four_weeks_ago: float | None
    building_up: bool  # under 126 days of history are behind it
    pending: bool  # something will still change it: the worker has work, or an update's numbers wait
    outdated: bool


class Health(Schema):
    today: date  # in his home zone: the last day a value may be typed in for
    can_store: bool  # False: the server has no encryption key, so nothing can be typed in
    now: HealthSide
    year_ago: HealthSide  # the same sum with what was known 365 days before
    entries: list[HealthEntry]  # everything he typed in, by day
    fitness: HealthFitness


@router.get("/health", operation_id="health", response=responses(Health))
def health_(request: HttpRequest) -> Health:
    return _page(athlete(request))


@router.post("/health/entries", operation_id="type_health", response=responses(Health, 409, 422))
def type_health(request: HttpRequest, body: HealthEntryIn) -> Health:
    who = athlete(request)
    try:
        day = date.fromisoformat(body.day)
    except ValueError:
        raise ApiError(422, DAY_REFUSED, loc=("body", "day")) from None
    try:
        health.type_in(who, day, _value(body, day))
    except ValueRefused as refused:
        raise ApiError(422, refused.code.value, loc=("body", refused.field)) from None
    except NoKey:
        raise ApiError(409, NO_STORAGE_KEY) from None
    return _page(who)


@router.delete("/health/entries/{int:entry_id}", operation_id="remove_health",
               response=responses(Health, 404))
def remove_health(request: HttpRequest, entry_id: int) -> Health:
    who = athlete(request)
    if not health.remove(who, entry_id):
        raise ApiError(404, NOT_FOUND)
    return _page(who)


def _value(body: HealthEntryIn, day: date) -> Value:
    if (one := body.height) is not None:
        return health_values.height(one.centimetres)
    if (two := body.blood_pressure) is not None:
        return health_values.blood_pressure(two.upper, two.lower, two.treated)
    if (three := body.cholesterol) is not None:
        return health_values.cholesterol(three.unit, three.total, three.hdl, three.non_hdl, three.treated)
    if (four := body.blood_sugar) is not None:
        return health_values.blood_sugar(four.unit, four.value, four.diabetes)
    if (five := body.smoking) is not None:
        return health_values.smoking(five.smoking, five.stopped_year, five.stopped_month, five.smoke_at_home,
                                     day)
    assert body.food is not None  # the shape holds exactly one
    return health_values.food(body.food.answers)


def _page(who: Athlete) -> Health:
    found = health_page.read(who, now=clock.now())
    return Health(today=found.today, can_store=found.can_store, now=_side(found.now),
                  year_ago=_side(found.year_ago), entries=[_entry(one) for one in found.entries],
                  fitness=HealthFitness(
                      today=found.fitness.today, four_weeks_ago=found.fitness.four_weeks_ago,
                      building_up=found.fitness.building_up, pending=found.fitness.pending,
                      outdated=found.fitness.outdated))


def _side(side: health_page.Side) -> HealthSide:
    activity, sleep, weight = side.activity, side.sleep, side.weight
    return HealthSide(
        day=side.day, total=side.total, parts_there=side.parts_there,
        activity=HealthActivity(points=activity.points, minutes=activity.minutes, weeks=activity.weeks,
                                first=activity.first, last=activity.last, unknown=activity.unknown,
                                waiting=activity.waiting),
        sleep=HealthSleep(points=sleep.points, minutes=sleep.minutes, nights=sleep.nights,
                          unreadable=sleep.unreadable),
        weight=HealthWeight(state=weight.state, points=weight.points, bmi=_float(weight.bmi),
                            kilograms=weight.kilograms, day=weight.day,
                            height=None if weight.height is None else weight.height.id,
                            unreadable=weight.unreadable),
        typed=[HealthTyped(part=part, state=one.state, points=one.points,
                           entry=None if one.entry is None else one.entry.id)
               for part, one in side.typed.items()])


def _entry(one: health.Entry) -> HealthEntry:
    out = HealthEntry(id=one.id, kind=one.kind, day=one.day, readable=one.value is not None)
    match one.value:
        case health_values.Height() as value:
            out.height = HealthHeight(centimetres=float(value.centimetres))
        case health_values.BloodPressure() as value:
            out.blood_pressure = HealthBloodPressure(upper=value.upper, lower=value.lower,
                                                     treated=value.treated)
        case health_values.Cholesterol() as value:
            out.cholesterol = HealthCholesterol(unit=value.unit, total=_float(value.total),
                                                hdl=_float(value.hdl), non_hdl=float(value.non_hdl),
                                                treated=value.treated)
        case health_values.BloodSugar() as value:
            out.blood_sugar = HealthBloodSugar(
                unit=value.unit, value=float(value.value), diabetes=value.diabetes,
                shown=float(score.hba1c_shown(value.value, value.unit)))
        case health_values.SmokingAnswer() as value:
            stopped = value.stopped
            out.smoking = HealthSmoking(
                smoking=value.smoking, stopped_year=None if stopped is None else stopped.year,
                stopped_month=None if stopped is None else stopped.month, smoke_at_home=value.smoke_at_home)
        case health_values.Food() as value:
            out.food = HealthFood(answers=list(value.answers))
    return out


def _float(value: Decimal | None) -> float | None:
    return None if value is None else float(value)
