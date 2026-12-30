"""Body weight over the days: a smoothed line, where the line breaks, and how much it changed.

Pure functions on one weight a day, oldest first (which one of a day counts is the app's rule).

- **Smoothed**: the plain average of the weights of that day and the six days before it. A day without a
  weight is left out, never guessed, so a smoothed value stands on one to seven weights.
- **A line breaks** where more than two weeks passed without a weight: nothing is known about them.
- **A change** compares the smoothed value of the last day with a weight with the one of the day nearest to
  four weeks (or twelve weeks, or a year) before it, at most 3 (or 7, or 14) days off. None there: no change
  is said.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from itertools import pairwise

SMOOTH_DAYS = 7
BREAK_AFTER_DAYS = 14
FOUR_WEEKS = (28, 3)  # days back, and how far off a day may be
TWELVE_WEEKS = (84, 7)
A_YEAR = (365, 14)


def _checked(days: Sequence[date]) -> None:
    if any(later <= earlier for earlier, later in pairwise(days)):
        raise ValueError("one weight a day, oldest first")


def smoothed(days: Sequence[date], kilograms: Sequence[float]) -> list[float]:
    """The smoothed value of each day that has a weight."""
    _checked(days)
    if len(days) != len(kilograms):
        raise ValueError("a weight for each day")
    out: list[float] = []
    first = 0
    for place, day in enumerate(days):
        while days[first] <= day - timedelta(days=SMOOTH_DAYS):
            first += 1
        window = kilograms[first:place + 1]
        out.append(sum(window) / len(window))
    return out


def line_starts(days: Sequence[date]) -> list[date]:
    """The days a new line begins on: the first, and each one after a long time without a weight."""
    _checked(days)
    return [day for place, day in enumerate(days)
            if place == 0 or (day - days[place - 1]).days > BREAK_AFTER_DAYS]


def change(days: Sequence[date], smooth: Sequence[float], over: tuple[int, int]) -> tuple[date, float] | None:
    """How much the smoothed value changed, and since which day: from about ``over`` days before the last
    weight to the last weight. None: no weight around then. Of two days equally near, the earlier."""
    _checked(days)
    if len(days) != len(smooth):
        raise ValueError("a smoothed value for each day")
    if not days:
        return None
    back, off = over
    wanted = days[-1] - timedelta(days=back)
    distance, place = min((abs((day - wanted).days), place) for place, day in enumerate(days))
    if distance > off:
        return None
    return days[place], smooth[-1] - smooth[place]
