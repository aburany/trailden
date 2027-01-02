"""The heart health score (``heart_score``): every band on both sides of every edge, through the rounding the
page shows, and the total. Every value is made up."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from trailden_engine import heart_score as score
from trailden_engine.heart_score import CholesterolUnit, Part, Smoking, SugarUnit

MMOL, MG = CholesterolUnit.MMOL_L, CholesterolUnit.MG_DL
PERCENT, MMOL_MOL = SugarUnit.PERCENT, SugarUnit.MMOL_MOL
DAY = date(2026, 12, 20)  # a Sunday


def weeks(minutes: float, count: int = 12) -> list[int]:
    return [round(minutes * 60)] * count


@pytest.mark.parametrize(("minutes", "shown", "points"), [
    (0, 0, 0), (0.4, 0, 0), (0.5, 1, 20), (1, 1, 20), (29.4, 29, 20), (29.5, 30, 40), (30, 30, 40),
    (59.4, 59, 40), (59.5, 60, 60), (89.4, 89, 60), (89.5, 90, 80), (119.4, 119, 80), (119.5, 120, 90),
    (149.4, 149, 90), (149.5, 150, 100), (150, 150, 100), (3000, 3000, 100),
])
def test_activity(minutes: float, shown: int, points: int) -> None:
    found = score.minutes_a_week(weeks(minutes))
    assert found == shown
    assert score.activity_points(found) == points


def test_activity_is_the_mean_of_the_weeks_that_are_known() -> None:
    assert score.minutes_a_week([0, 0, 0, 0, 0, 0, 0]) is None  # seven weeks: too few, not 0
    assert score.minutes_a_week([0] * 8) == 0
    assert score.minutes_a_week([0] * 6 + [36_000] * 6) == 300
    assert score.minutes_a_week([0] * 7 + [57_600]) == 120


@pytest.mark.parametrize(("seconds", "shown", "points"), [
    (4 * 3600 - 31, 239, 0), (4 * 3600 - 30, 240, 20), (5 * 3600 - 31, 299, 20), (5 * 3600 - 30, 300, 40),
    (6 * 3600 - 31, 359, 40), (6 * 3600 - 30, 360, 70), (7 * 3600 - 31, 419, 70), (7 * 3600 - 30, 420, 100),
    (7 * 3600, 420, 100), (9 * 3600 - 31, 539, 100), (9 * 3600 - 30, 540, 90), (9 * 3600, 540, 90),
    (10 * 3600 - 31, 599, 90), (10 * 3600 - 30, 600, 40), (12 * 3600, 720, 40), (0, 0, 0),
])
def test_sleep(seconds: int, shown: int, points: int) -> None:
    found = score.minutes_asleep([seconds] * 20)
    assert found == shown
    assert score.sleep_points(found) == points


def test_sleep_needs_twenty_nights() -> None:
    assert score.minutes_asleep([25_200] * 19) is None
    assert score.minutes_asleep([25_200] * 19 + [27_600]) == 422


@pytest.mark.parametrize(("kilograms", "shown", "points"), [
    # 2 m: the BMI is a quarter of the weight.
    (99.79, "24.9", 100), (99.8, "25.0", 70), (100, "25.0", 70), (119.79, "29.9", 70), (119.8, "30.0", 30),
    (139.79, "34.9", 30), (139.8, "35.0", 15), (159.79, "39.9", 15), (159.8, "40.0", 0), (60, "15.0", 100),
])
def test_bmi(kilograms: float, shown: str, points: int) -> None:
    found = score.bmi(kilograms, Decimal(200))
    assert str(found) == shown
    assert score.bmi_points(found) == points


def test_bmi_of_a_height_with_half_a_centimetre() -> None:
    assert score.bmi(70.0, Decimal("175.5")) == Decimal("22.7")


@pytest.mark.parametrize(("upper", "lower", "points"), [
    (119, 79, 100), (120, 79, 75), (129, 79, 75), (130, 79, 50), (139, 79, 50), (140, 79, 25), (159, 79, 25),
    (160, 79, 0), (119, 80, 50), (119, 89, 50), (119, 90, 25), (119, 99, 25), (119, 100, 0),
    (125, 85, 50), (145, 85, 25), (135, 95, 25), (161, 70, 0),  # the worse of the two
])
def test_blood_pressure(upper: int, lower: int, points: int) -> None:
    assert score.blood_pressure_points(upper, lower, treated=False) == points
    assert score.blood_pressure_points(upper, lower, treated=True) == max(0, points - 20)


@pytest.mark.parametrize(("value", "unit", "points"), [
    ("129.99", MG, 100), ("130", MG, 60), ("159.99", MG, 60), ("160", MG, 40), ("189.99", MG, 40),
    ("190", MG, 20), ("219.99", MG, 20), ("220", MG, 0),
    # 3.36 is 129.93 mg/dl, 4.14 is 160.09, 4.91 is 189.87 and 5.69 is 220.03.
    ("3.35", MMOL, 100), ("3.36", MMOL, 100), ("3.37", MMOL, 60), ("4.13", MMOL, 60), ("4.14", MMOL, 40),
    ("4.90", MMOL, 40), ("4.91", MMOL, 40), ("4.92", MMOL, 20), ("5.68", MMOL, 20), ("5.69", MMOL, 0),
])
def test_cholesterol(value: str, unit: CholesterolUnit, points: int) -> None:
    assert score.cholesterol_points(Decimal(value), unit, treated=False) == points
    assert score.cholesterol_points(Decimal(value), unit, treated=True) == max(0, points - 20)


@pytest.mark.parametrize(("value", "unit", "shown", "points", "with_diabetes"), [
    ("5.64", PERCENT, "5.6", 100, 40), ("5.65", PERCENT, "5.7", 60, 40), ("5.7", PERCENT, "5.7", 60, 40),
    ("6.4", PERCENT, "6.4", 60, 40), ("6.44", PERCENT, "6.4", 60, 40), ("6.45", PERCENT, "6.5", 40, 40),
    ("6.9", PERCENT, "6.9", 40, 40), ("7", PERCENT, "7.0", 30, 30), ("7.9", PERCENT, "7.9", 30, 30),
    ("8", PERCENT, "8.0", 20, 20), ("8.9", PERCENT, "8.9", 20, 20), ("9", PERCENT, "9.0", 10, 10),
    ("9.9", PERCENT, "9.9", 10, 10), ("10", PERCENT, "10.0", 0, 0),
    ("38", MMOL_MOL, "38", 100, 40), ("39", MMOL_MOL, "39", 60, 40), ("47", MMOL_MOL, "47", 60, 40),
    ("48", MMOL_MOL, "48", 40, 40), ("52", MMOL_MOL, "52", 40, 40), ("53", MMOL_MOL, "53", 30, 30),
    ("63", MMOL_MOL, "63", 30, 30), ("64", MMOL_MOL, "64", 20, 20), ("74", MMOL_MOL, "74", 20, 20),
    ("75", MMOL_MOL, "75", 10, 10), ("85", MMOL_MOL, "85", 10, 10), ("86", MMOL_MOL, "86", 0, 0),
])
def test_blood_sugar(value: str, unit: SugarUnit, shown: str, points: int, with_diabetes: int) -> None:
    found = score.hba1c_shown(Decimal(value), unit)
    assert str(found) == shown
    for given in (Decimal(value), found):  # the points are those of what is shown
        assert score.blood_sugar_points(given, unit, diabetes=False) == points
        assert score.blood_sugar_points(given, unit, diabetes=True) == with_diabetes


@pytest.mark.parametrize(("smoking", "stopped", "points"), [
    (Smoking.NEVER, None, 100), (Smoking.VAPES, None, 25), (Smoking.SMOKES, None, 0),
    (Smoking.STOPPED, date(2026, 12, 1), 25), (Smoking.STOPPED, date(2026, 1, 1), 25),
    (Smoking.STOPPED, date(2025, 12, 1), 50), (Smoking.STOPPED, date(2022, 1, 1), 50),
    (Smoking.STOPPED, date(2021, 12, 1), 75), (Smoking.STOPPED, date(1990, 1, 1), 75),
])
def test_smoking(smoking: Smoking, stopped: date | None, points: int) -> None:
    assert score.smoking_points(smoking, False, stopped, DAY) == points
    assert score.smoking_points(smoking, True, stopped, DAY) == max(0, points - 20)


def test_the_time_since_he_stopped_goes_on() -> None:
    """The same answer, a year before: the points of then."""
    stopped = date(2025, 6, 1)
    assert [score.smoking_points(Smoking.STOPPED, False, stopped, day) for day in (
        date(2025, 12, 20), date(2026, 5, 31), date(2026, 6, 1), date(2030, 6, 1))] == [25, 25, 50, 75]
    with pytest.raises(ValueError, match="when he stopped"):
        score.smoking_points(Smoking.STOPPED, False, None, DAY)


@pytest.mark.parametrize(("yes", "points"), [
    (0, 0), (3, 0), (4, 25), (7, 25), (8, 50), (11, 50), (12, 80), (14, 80), (15, 100), (16, 100)])
def test_food(yes: int, points: int) -> None:
    assert score.food_points([True] * yes + [False] * (16 - yes)) == points


def test_food_needs_every_answer() -> None:
    with pytest.raises(ValueError, match="16 answers"):
        score.food_points([True] * 15)


def test_no_total_without_all_eight() -> None:
    points: dict[Part, int | None] = dict.fromkeys(Part, 80)
    assert score.total(points) == 80
    for part in Part:
        assert score.total({**points, part: None}) is None
        assert score.total({key: value for key, value in points.items() if key is not part}) is None
        assert score.total({**points, part: 0}) == 70  # nought is a number, not a part that is missing
    assert score.total({}) is None


def test_the_total_rounds_halves_up() -> None:
    def of(*points: int) -> int | None:
        return score.total(dict(zip(Part, points, strict=True)))

    assert of(100, 100, 100, 100, 100, 80, 0, 0) == 73  # 72.5, which Python's round makes 72
    assert of(100, 100, 100, 100, 100, 75, 0, 0) == 72  # 71.875
    assert of(100, 100, 70, 50, 60, 60, 75, 50) == 71  # 70.625
    assert of(*[100] * 8) == 100
    assert of(*[0] * 8) == 0


def test_the_twelve_weeks_before_this_one() -> None:
    for today in (date(2026, 12, 14), DAY):  # Monday and Sunday of one week
        found = score.full_weeks(today)
        assert (found[0], found[-1], len(found)) == (date(2026, 9, 21), date(2026, 12, 7), 12)
    assert score.full_weeks(date(2026, 12, 21))[-1] == date(2026, 12, 14)


def test_how_long_a_typed_value_counts() -> None:
    measured = date(2024, 2, 29)
    assert score.months_after(measured, 12) == date(2025, 2, 28)
    assert score.months_after(measured, 24) == date(2026, 2, 28)
    assert score.months_after(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert score.months_after(date(2026, 12, 31), 12) == date(2027, 12, 31)
    assert [score.counts(measured, day) for day in (
        date(2024, 2, 28), measured, date(2026, 2, 27), date(2026, 2, 28))] == [False, True, True, False]
    assert [score.ask_again(measured, day) for day in (date(2025, 2, 27), date(2025, 2, 28))] == [False, True]
