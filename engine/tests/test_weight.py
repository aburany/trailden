"""The smoothed weight: worked out by hand here, never with the code's own functions."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from trailden_engine import weight

D = date(2026, 3, 1)


def days(*offsets: int) -> list[date]:
    return [D + timedelta(days=offset) for offset in offsets]


def test_a_smoothed_value_is_the_average_of_its_day_and_the_six_before() -> None:
    found = weight.smoothed(days(0, 1, 6, 7, 8, 20), [70, 72, 74, 80, 60, 65])
    assert found == [70, 71, 72, pytest.approx((72 + 74 + 80) / 3), pytest.approx((74 + 80 + 60) / 3), 65]


def test_the_line_breaks_after_more_than_two_weeks_without_a_weight() -> None:
    assert weight.line_starts(days(0, 14, 29, 30)) == days(0, 29)
    assert weight.line_starts([]) == []


def test_the_change_is_against_the_nearest_day_and_none_when_there_is_none_near() -> None:
    known = days(0, 2, 4, 5, 30)
    smooth = [70.0, 71.0, 72.0, 73.0, 75.0]
    assert weight.change(known, smooth, weight.FOUR_WEEKS) == (days(2)[0], 4.0)
    both_two_off = days(0, 4, 30)
    assert weight.change(both_two_off, [70.0, 72.0, 75.0], weight.FOUR_WEEKS) == (days(0)[0], 5.0)
    assert weight.change(days(6, 30), [70.0, 75.0], weight.FOUR_WEEKS) is None  # 4 days off
    assert weight.change(known, smooth, weight.A_YEAR) is None
    assert weight.change(days(0, 379), [70.0, 68.5], weight.A_YEAR) == (days(0)[0], -1.5)
    assert weight.change(days(0, 380), [70.0, 68.5], weight.A_YEAR) is None
    assert weight.change([], [], weight.A_YEAR) is None
    assert weight.change(days(3), [70.0], weight.FOUR_WEEKS) is None


def test_days_out_of_order_or_twice_are_a_programming_error() -> None:
    for wrong in (days(1, 0), days(1, 1)):
        with pytest.raises(ValueError, match="one weight a day"):
            weight.smoothed(wrong, [70, 71])
    with pytest.raises(ValueError, match="a weight for each day"):
        weight.smoothed(days(1), [])
