"""The line about a night: what was unusual in it, for him, and how many hard days there were before it.

Pure functions, no clock. No score, no good or bad, and no word of what one does to the other.

**Three signs** (``Sign``): how long he slept, his average heart rate and his average breathing rate. One that
the night lacks is left out. Not among them: the stages (the mat's weakest guess), the heart rate variability
(it goes with the heart rate) and the clock times.

**Compared with** the nights that make "usual" (``sleep.last_before``): the last 28 before it that have the
number, none older than 90 days. At least ``AT_LEAST`` of them, or nothing is said of the sign. The same
nights on purpose: the middle value is then the one the page shows, so the line and the number beside it name
the same difference. On made-up nights, time asleep and heart rate are each named on 8 to 10 nights in 100 (11
when the nights hang together strongly), breathing on about 7, and on 3 to 5 when it comes in whole numbers.
More nights to compare with would not do better: with 90, a sign is named on 13 in 100 as soon as his level
drifts over the months.

**Unusual** is a number that is

- beyond the edge that 5 in 100 of his nights pass, on either side: together about 1 night in 10. The edge is
  the value at place ``0.05 x (n + 1)`` of the ``n`` nights in order, between two of them by proportion.
  Counted so, a **new** night passes it about 5 times in 100: it is as likely to take any one of the ``n + 1``
  places among the others. The common way, place ``1 + 0.05 x (n - 1)``, describes the nights that are there:
  with 28 of them a new one would pass it 8 times in 100. (With fewer than 19 nights there is no such place.)
- and far enough from the middle value to matter: 30 minutes, 3 beats or 1 breath a minute (``ENOUGH``).

**It never contradicts the usual range on the page.** That range is the middle half of the same nights, and
an edge of 5 in 100 is never inside it, whatever the number of nights. Only rounding could make the two look
the same (54.4 beats, usually up to 53.6: the page shows 54 and 54), so a number that is inside the range
**as shown** is not unusual either.

**A hard day** (``hard_days``): one of the two days before the day he woke up on, whose training load is among
the top quarter of his training days of the 90 days before that day, those two included. Fewer than
``TRAINING_DAYS`` such days: nothing is called hard. Of days with the same load none is above the other: who
always does the same has no hard day.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from math import floor
from statistics import quantiles

from trailden_engine.sleep import Sleep, last_before

AT_LEAST = 20  # nights to compare with
SIDES = 20  # the edge: 1 in so many of his nights lies beyond it, on each side
TRAINING_DAYS = 10
TRAINING_WITHIN_DAYS = 90
DAYS_BEFORE = 2


class Sign(StrEnum):
    """Named as in ``sleep.NUMBERS``."""

    ASLEEP = "asleep_s"
    HEART_RATE = "heart_rate"
    BREATHING = "breathing"


SIGNS: Mapping[Sign, Callable[[Sleep], float | None]] = {
    Sign.ASLEEP: lambda s: s.measured.asleep_s,
    Sign.HEART_RATE: lambda s: s.measured.heart_rate,
    Sign.BREATHING: lambda s: s.measured.breathing,
}
ENOUGH: Mapping[Sign, float] = {Sign.ASLEEP: 1800, Sign.HEART_RATE: 3, Sign.BREATHING: 1}
# The pages show whole minutes, beats and breaths (``sleepText.ts``: "length" and "count").
SHOWN_IN: Mapping[Sign, int] = {Sign.ASLEEP: 60, Sign.HEART_RATE: 1, Sign.BREATHING: 1}


@dataclass(frozen=True, repr=False)
class Far:
    """A sign that was unusual. ``by``: how far from the middle value, as the page shows both: whole minutes
    (in seconds), whole beats or breaths a minute. Below 0: less."""

    sign: Sign
    by: int


@dataclass(frozen=True, repr=False)
class Unusual:
    nights: int  # there are to compare with
    far: tuple[Far, ...] | None  # None: too few nights; empty: nothing was unusual


def unusual(nights: Sequence[Sleep], night: Sleep) -> Unusual | None:
    """Of ``night``. ``nights``: one a day, oldest first; later ones, and itself, may be among them. None: it
    has none of the three signs."""
    days = [(one.day, one) for one in nights]
    compared = {sign: (value, last_before(days, number, night.day))
                for sign, number in SIGNS.items() if (value := number(night)) is not None}
    if not compared:
        return None
    most = max(len(before) for _, before in compared.values())
    if most < AT_LEAST:
        return Unusual(most, None)
    found = ((sign, _far(sign, value, before)) for sign, (value, before) in compared.items()
             if len(before) >= AT_LEAST)
    return Unusual(most, tuple(Far(sign, by) for sign, by in found if by))


def _far(sign: Sign, value: float, before: Sequence[float]) -> int:
    """How far from the middle value, as shown; 0: not unusual."""
    places = quantiles(before, n=SIDES, method="exclusive")  # at p x (n + 1)
    if places[0] <= value <= places[-1]:
        return 0
    low, middle, high = quantiles(before, n=4, method="inclusive")
    if round(abs(value - middle), 6) < ENOUGH[sign]:
        return 0
    now, least, usual, most = (_shown(sign, one) for one in (value, low, middle, high))
    return 0 if least <= now <= most else (now - usual) * SHOWN_IN[sign]


def _shown(sign: Sign, value: float) -> int:
    """As the page rounds what the server sends with one decimal: a half goes up."""
    return floor(round(round(value, 1) / SHOWN_IN[sign], 6) + 0.5)


def hard_days(loads: Mapping[date, float], day: date) -> int:
    """How many of the ``DAYS_BEFORE`` days before ``day`` were hard. ``loads``: the load of each day, every
    sport together; a day without training may be missing or 0, and other days may be among them."""
    since = day - timedelta(days=TRAINING_WITHIN_DAYS)
    trained = [load for when, load in loads.items() if since <= when < day and load > 0]
    if len(trained) < TRAINING_DAYS:
        return 0
    of_those = (loads.get(day - timedelta(days=n), 0.0) for n in range(1, DAYS_BEFORE + 1))
    return sum(load > 0 and 4 * sum(one >= load for one in trained) <= len(trained) for load in of_those)
