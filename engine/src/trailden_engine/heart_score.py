"""The heart health score: eight parts, 0 to 100 points each, and their plain average.

The recipe is the American Heart Association's "Life's Essential 8" for adults (Lloyd-Jones and others, 2022),
as the US health department prints it, and as the supplement of a 2024 paper does (BMC Cardiovascular
Disorders, 10.1186/s12872-024-04115-3). The limits of the 16 food questions are those of the R package
``essential8``. Pure functions: no clock, no database.

- **No total without all eight parts** (``total``): an average of three would be another number.
- **The points follow the value as shown.** ``minutes_a_week``, ``minutes_asleep``, ``bmi`` and
  ``hba1c_shown`` round to what the page writes, and the points are taken from that. Halves round up, here and
  in the total: Python's own ``round`` makes 72.5 a 72.
- **What he typed is never rounded before it is compared.** Cholesterol in mmol/l is turned into mg/dl (times
  38.67) and compared with the limits in mg/dl. HbA1c in mmol/mol has limits of its own: turned into percent,
  47 would read 6.5.

It is no diagnosis, and it says nothing of what to do.
"""

from __future__ import annotations

from bisect import bisect_right
from calendar import monthrange
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from trailden_engine.days import week_start


class Part(StrEnum):
    """In the order the page shows them."""

    ACTIVITY = "activity"
    SLEEP = "sleep"
    WEIGHT = "weight"
    BLOOD_PRESSURE = "blood_pressure"
    CHOLESTEROL = "cholesterol"
    BLOOD_SUGAR = "blood_sugar"
    SMOKING = "smoking"
    FOOD = "food"


class Smoking(StrEnum):
    NEVER = "never"
    STOPPED = "stopped"
    VAPES = "vapes"  # or another product with nicotine that isn't smoked, and no cigarettes
    SMOKES = "smokes"


class CholesterolUnit(StrEnum):
    MMOL_L = "mmol_l"
    MG_DL = "mg_dl"


class SugarUnit(StrEnum):
    PERCENT = "percent"
    MMOL_MOL = "mmol_mol"


LESS = 20  # treated blood pressure, treated cholesterol, smoke at home
WEEKS = 12  # "a typical week" is the mean of so many full weeks
WEEKS_NEEDED = 8
NIGHT_DAYS = 84
NIGHTS_NEEDED = 20
WEIGHT_DAYS = 90
COUNTS_MONTHS = 24  # a typed value
ASK_AGAIN_MONTHS = 12
QUESTIONS = 16
MG_DL_IN_ONE_MMOL_L = Decimal("38.67")


def half_up(value: float | Decimal, digits: int = 0) -> Decimal:
    """A float by the digits it is written with (0.1 is 0.1), so a half is a half."""
    exact = value if isinstance(value, Decimal) else Decimal(repr(value))
    return exact.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)


def _band(value: float | Decimal, limits: Sequence[int | Decimal], points: Sequence[int]) -> int:
    """``points[0]`` below the first limit, ``points[1]`` from it on, and so on."""
    return points[bisect_right(limits, value)]


def _less(points: int, yes: bool) -> int:
    return max(0, points - LESS) if yes else points


# --- activity, sleep, weight -------------------------------------------------------------------------------


def full_weeks(day: date) -> list[date]:
    """The Mondays of the last ``WEEKS`` weeks that were over before ``day`` began, oldest first."""
    this = week_start(day)
    return [this - timedelta(weeks=back) for back in range(WEEKS, 0, -1)]


def minutes_a_week(seconds: Sequence[int]) -> int | None:
    """The mean of the weeks that are known, one number each. None: too few of them."""
    if len(seconds) < WEEKS_NEEDED:
        return None
    return int(half_up(Decimal(sum(seconds)) / (60 * len(seconds))))


def activity_points(minutes: int) -> int:
    return _band(minutes, (1, 30, 60, 90, 120, 150), (0, 20, 40, 60, 80, 90, 100))


def minutes_asleep(seconds: Sequence[int]) -> int | None:
    """The mean night. None: too few nights."""
    if len(seconds) < NIGHTS_NEEDED:
        return None
    return int(half_up(Decimal(sum(seconds)) / (60 * len(seconds))))


def sleep_points(minutes: int) -> int:
    return _band(minutes, (240, 300, 360, 420, 540, 600), (0, 20, 40, 70, 100, 90, 40))


def bmi(kilograms: float, height_cm: Decimal) -> Decimal:
    """To one decimal, as it is shown."""
    return half_up(Decimal(repr(kilograms)) * 10_000 / (height_cm * height_cm), 1)


def bmi_points(shown: Decimal) -> int:
    return _band(shown, (25, 30, 35, 40), (100, 70, 30, 15, 0))


# --- what he types -----------------------------------------------------------------------------------------


def blood_pressure_points(upper: int, lower: int, treated: bool) -> int:
    """The worse of the two numbers decides."""
    return _less(min(_band(upper, (120, 130, 140, 160), (100, 75, 50, 25, 0)),
                     _band(lower, (80, 90, 100), (100, 50, 25, 0))), treated)


def cholesterol_points(non_hdl: Decimal, unit: CholesterolUnit, treated: bool) -> int:
    """``non_hdl``: in ``unit``, as typed, or the total less the HDL as both were typed."""
    mg_dl = non_hdl * MG_DL_IN_ONE_MMOL_L if unit is CholesterolUnit.MMOL_L else non_hdl
    return _less(_band(mg_dl, (130, 160, 190, 220), (100, 60, 40, 20, 0)), treated)


def hba1c_shown(value: Decimal, unit: SugarUnit) -> Decimal:
    """Percent to one decimal; mmol/mol are whole."""
    return half_up(value, 1 if unit is SugarUnit.PERCENT else 0)


_SUGAR_LIMITS: Mapping[SugarUnit, tuple[Decimal, ...]] = {
    SugarUnit.PERCENT: tuple(Decimal(text) for text in ("5.7", "6.5", "7", "8", "9", "10")),
    SugarUnit.MMOL_MOL: tuple(Decimal(text) for text in ("39", "48", "53", "64", "75", "86")),
}


def blood_sugar_points(value: Decimal, unit: SugarUnit, diabetes: bool) -> int:
    """HbA1c. With diabetes the lowest band is "under 7 %", however low the value."""
    found = _band(hba1c_shown(value, unit), _SUGAR_LIMITS[unit], (100, 60, 40, 30, 20, 10, 0))
    return min(found, 40) if diabetes else found


def smoking_points(smoking: Smoking, smoke_at_home: bool, stopped: date | None, day: date) -> int:
    """``stopped``: any day of the month he stopped in. The time since is counted in whole months up to the
    month of ``day``, so the twelfth month after it is a year."""
    if smoking is Smoking.STOPPED:
        if stopped is None:
            raise ValueError("when he stopped is missing")
        months = (day.year - stopped.year) * 12 + day.month - stopped.month
        points = _band(months, (12, 60), (25, 50, 75))
    else:
        points = {Smoking.NEVER: 100, Smoking.VAPES: 25, Smoking.SMOKES: 0}[smoking]
    return _less(points, smoke_at_home)


def food_points(answers: Sequence[bool]) -> int:
    """True: that question earned its point."""
    if len(answers) != QUESTIONS:
        raise ValueError(f"{QUESTIONS} answers")
    return _band(sum(answers), (4, 8, 12, 15), (0, 25, 50, 80, 100))


# --- how long a typed value counts, and the total ----------------------------------------------------------


def months_after(day: date, months: int) -> date:
    """The same day so many months later; the month's last day when it has no such day."""
    at = day.year * 12 + day.month - 1 + months
    year, month = at // 12, at % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def counts(measured: date, day: date) -> bool:
    """Whether a value measured then counts on ``day``."""
    return measured <= day < months_after(measured, COUNTS_MONTHS)


def ask_again(measured: date, day: date) -> bool:
    return day >= months_after(measured, ASK_AGAIN_MONTHS)


def total(points: Mapping[Part, int | None]) -> int | None:
    """None unless every part has its points."""
    there = [found for part in Part if (found := points.get(part)) is not None]
    return int(half_up(Decimal(sum(there)) / len(Part))) if len(there) == len(Part) else None
