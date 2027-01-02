"""What he can type in on the page "Health": the shapes, what is refused, and how each is laid out before it
is sealed. No database and no clock.

Each value is kept as typed, in the unit he typed it in. Of one kind, every value is as long as the next, so
the length of a sealed one says nothing. **The order of a layout is what is stored**: another order, or a new
number, needs a layout number of its own.

``repr`` of any of them shows no value.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from trailden_engine.heart_score import QUESTIONS, CholesterolUnit, Smoking, SugarUnit
from trailden_web.training.codes import HealthKind

CENT = Decimal("0.01")
FIRST_YEAR = 1900


class Refusal(StrEnum):
    OUT_OF_RANGE = "value_out_of_range"
    NOT_WHOLE = "value_not_whole"
    LOWER_NOT_UNDER_UPPER = "lower_not_under_upper"
    HDL_NOT_UNDER_TOTAL = "hdl_not_under_total"
    TOTAL_AND_HDL_OR_NEITHER = "total_and_hdl_or_non_hdl"
    STOPPED = "stopped_refused"  # a month missing, after the day, or given for who didn't stop
    ANSWERS = "answers_refused"  # not one yes or no for each question
    DAY = "day_refused"  # after today, or too long ago


class ValueRefused(Exception):
    """Nothing was stored. ``code`` and ``field`` only: never the value."""

    def __init__(self, code: Refusal, field: str) -> None:
        self.code = code
        self.field = field
        super().__init__(code.value)


@dataclass(frozen=True, repr=False)
class Height:
    centimetres: Decimal  # one decimal


@dataclass(frozen=True, repr=False)
class BloodPressure:
    upper: int
    lower: int
    treated: bool


@dataclass(frozen=True, repr=False)
class Cholesterol:
    """The total and the HDL, or the non-HDL as the lab gives it."""

    unit: CholesterolUnit
    total: Decimal | None
    hdl: Decimal | None
    given_non_hdl: Decimal | None
    treated: bool

    @property
    def non_hdl(self) -> Decimal:
        if self.given_non_hdl is not None:
            return self.given_non_hdl
        assert self.total is not None
        assert self.hdl is not None
        return self.total - self.hdl


@dataclass(frozen=True, repr=False)
class BloodSugar:
    unit: SugarUnit
    value: Decimal
    diabetes: bool


@dataclass(frozen=True, repr=False)
class SmokingAnswer:
    smoking: Smoking
    stopped: date | None  # the first of the month he stopped in
    smoke_at_home: bool


@dataclass(frozen=True, repr=False)
class Food:
    answers: tuple[bool, ...]  # in the order of the questions; True earns the point


Value = Height | BloodPressure | Cholesterol | BloodSugar | SmokingAnswer | Food
KIND_OF: dict[type[Value], HealthKind] = {
    Height: HealthKind.HEIGHT, BloodPressure: HealthKind.BLOOD_PRESSURE, Cholesterol: HealthKind.CHOLESTEROL,
    BloodSugar: HealthKind.BLOOD_SUGAR, SmokingAnswer: HealthKind.SMOKING, Food: HealthKind.FOOD}


# --- from what was typed -----------------------------------------------------------------------------------


def _number(value: float, low: int | Decimal, high: int | Decimal, field: str, step: Decimal = CENT
            ) -> Decimal:
    """To the hundredth (``step``), within what a person can have; not a number is refused too."""
    if not float(low) <= value <= float(high):
        raise ValueRefused(Refusal.OUT_OF_RANGE, field)
    return Decimal(repr(value)).quantize(step)


def height(centimetres: float) -> Height:
    return Height(_number(centimetres, 100, 250, "centimetres", Decimal("0.1")))


def blood_pressure(upper: int, lower: int, treated: bool) -> BloodPressure:
    for name, value, low, high in (("upper", upper, 60, 300), ("lower", lower, 30, 200)):
        if not low <= value <= high:
            raise ValueRefused(Refusal.OUT_OF_RANGE, name)
    if lower >= upper:
        raise ValueRefused(Refusal.LOWER_NOT_UNDER_UPPER, "lower")
    return BloodPressure(upper, lower, treated)


_MMOL = {"total": (Decimal(1), Decimal(30)), "hdl": (Decimal("0.1"), Decimal(10)),
         "non_hdl": (Decimal("0.3"), Decimal(30))}
_MG = {"total": (Decimal(40), Decimal(1200)), "hdl": (Decimal(4), Decimal(400)),
       "non_hdl": (Decimal(12), Decimal(1200))}


def cholesterol(unit: CholesterolUnit, total: float | None, hdl: float | None, non_hdl: float | None,
                treated: bool) -> Cholesterol:
    given = {"total": total, "hdl": hdl, "non_hdl": non_hdl}
    if {name for name, value in given.items() if value is not None} not in ({"total", "hdl"}, {"non_hdl"}):
        raise ValueRefused(Refusal.TOTAL_AND_HDL_OR_NEITHER, "total")
    range_ = _MMOL if unit is CholesterolUnit.MMOL_L else _MG
    kept = {name: None if value is None else _number(value, *range_[name], name)
            for name, value in given.items()}
    found = Cholesterol(unit, kept["total"], kept["hdl"], kept["non_hdl"], treated)
    if found.non_hdl <= 0:
        raise ValueRefused(Refusal.HDL_NOT_UNDER_TOTAL, "hdl")
    return found


def blood_sugar(unit: SugarUnit, value: float, diabetes: bool) -> BloodSugar:
    """The two ranges don't meet, so a value typed in the other unit is refused and never stored."""
    if unit is SugarUnit.PERCENT:
        return BloodSugar(unit, _number(value, 3, 18, "value"), diabetes)
    found = _number(value, 19, 200, "value")
    if found != int(found):
        raise ValueRefused(Refusal.NOT_WHOLE, "value")
    return BloodSugar(unit, found, diabetes)


def smoking(answer: Smoking, stopped_year: int | None, stopped_month: int | None, smoke_at_home: bool,
            day: date) -> SmokingAnswer:
    """``day``: the day of the answer. He can't have stopped in a month after it."""
    if answer is not Smoking.STOPPED:
        if stopped_year is not None or stopped_month is not None:
            raise ValueRefused(Refusal.STOPPED, "stopped_year")
        return SmokingAnswer(answer, None, smoke_at_home)
    if stopped_month is None or not 1 <= stopped_month <= 12:
        raise ValueRefused(Refusal.STOPPED, "stopped_month")
    if (stopped_year is None or stopped_year < FIRST_YEAR
            or (stopped_year, stopped_month) > (day.year, day.month)):
        raise ValueRefused(Refusal.STOPPED, "stopped_year")
    return SmokingAnswer(answer, date(stopped_year, stopped_month, 1), smoke_at_home)


def food(answers: list[bool]) -> Food:
    if len(answers) != QUESTIONS:
        raise ValueRefused(Refusal.ANSWERS, "answers")
    return Food(tuple(answers))


# --- as it is sealed ---------------------------------------------------------------------------------------

_LAYOUT = 1
_HEIGHT = struct.Struct(">BH")  # tenths of a centimetre
_PRESSURE = struct.Struct(">BHH?")
_CHOLESTEROL = struct.Struct(">BBiii?")  # the unit, then hundredths (-1: not given)
_SUGAR = struct.Struct(">BBi?")
_SMOKING = struct.Struct(">BBHB?")  # the answer, the year and the month (0: none)
_FOOD = struct.Struct(">BH")  # a bit a question, the first question the lowest
# What the numbers in the layouts mean: a new word goes to the end.
_CHOLESTEROL_UNITS = (CholesterolUnit.MMOL_L, CholesterolUnit.MG_DL)
_SUGAR_UNITS = (SugarUnit.PERCENT, SugarUnit.MMOL_MOL)
_SMOKING_ANSWERS = (Smoking.NEVER, Smoking.STOPPED, Smoking.VAPES, Smoking.SMOKES)


def _cents(value: Decimal | None) -> int:
    return -1 if value is None else int(value * 100)


def _from_cents(stored: int) -> Decimal | None:
    return None if stored < 0 else Decimal(stored).scaleb(-2)


def pack(value: Value) -> bytes:
    match value:
        case Height():
            return _HEIGHT.pack(_LAYOUT, int(value.centimetres * 10))
        case BloodPressure():
            return _PRESSURE.pack(_LAYOUT, value.upper, value.lower, value.treated)
        case Cholesterol():
            return _CHOLESTEROL.pack(_LAYOUT, _CHOLESTEROL_UNITS.index(value.unit), _cents(value.total),
                                     _cents(value.hdl), _cents(value.given_non_hdl), value.treated)
        case BloodSugar():
            return _SUGAR.pack(_LAYOUT, _SUGAR_UNITS.index(value.unit), _cents(value.value), value.diabetes)
        case SmokingAnswer():
            year, month = (0, 0) if value.stopped is None else (value.stopped.year, value.stopped.month)
            return _SMOKING.pack(_LAYOUT, _SMOKING_ANSWERS.index(value.smoking), year, month,
                                 value.smoke_at_home)
        case Food():
            return _FOOD.pack(_LAYOUT, sum(1 << n for n, yes in enumerate(value.answers) if yes))


def unpack(kind: HealthKind, plain: bytes) -> Value | None:
    """None: laid out by a later release, which this one can't read."""
    try:
        return _unpack(kind, plain) if plain[0] == _LAYOUT else None
    except (struct.error, IndexError, ValueError):
        return None


def _unpack(kind: HealthKind, plain: bytes) -> Value:
    match kind:
        case HealthKind.HEIGHT:
            return Height(Decimal(_HEIGHT.unpack(plain)[1]).scaleb(-1))
        case HealthKind.BLOOD_PRESSURE:
            return BloodPressure(*_PRESSURE.unpack(plain)[1:])
        case HealthKind.CHOLESTEROL:
            _, unit, total, hdl, non_hdl, treated = _CHOLESTEROL.unpack(plain)
            return Cholesterol(_CHOLESTEROL_UNITS[unit], _from_cents(total), _from_cents(hdl),
                               _from_cents(non_hdl), treated)
        case HealthKind.BLOOD_SUGAR:
            _, unit, cents, diabetes = _SUGAR.unpack(plain)
            return BloodSugar(_SUGAR_UNITS[unit], Decimal(cents).scaleb(-2), diabetes)
        case HealthKind.SMOKING:
            _, answer, year, month, at_home = _SMOKING.unpack(plain)
            return SmokingAnswer(_SMOKING_ANSWERS[answer], date(year, month, 1) if year else None, at_home)
        case HealthKind.FOOD:
            bits = _FOOD.unpack(plain)[1]
            return Food(tuple(bool(bits >> n & 1) for n in range(QUESTIONS)))
