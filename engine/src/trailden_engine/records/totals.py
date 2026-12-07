"""Stage B: totals per week, month and year, per sport family and all together.

Worked out from stored stage-A results alone. An activity counts in the week, the month and the year of its
**local day** (``trailden_engine.days``); a week starts on Monday in the home zone and is named by that
Monday, so the week around New Year is one week, not two halves.

Each total holds the count of activities, the distance, the moving time, the climbing and the load points
(the picked points of step 5a, handed in with each item). An activity without a distance or an altitude adds
0 to that sum; one without points adds 0 and is counted in ``without_points``, so a total that is too low
says so. Every sum is made with ``math.fsum``, which rounds the exact sum once: the order of the activities
can't change a number, and a year is the sum of its months to the last digit that matters.

Only periods and scopes with at least one activity get a total. Nothing here depends on a setting.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, tzinfo
from typing import Any

from trailden_engine.errors import Stage
from trailden_engine.fitness.daily import FAMILY_INDEX, is_day
from trailden_engine.fitness.model import SCOPE_ALL, SPORT_PREFIX, sport_scope
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_number,
    is_whole,
    req_float,
    req_int,
    req_str,
)
from trailden_engine.records.items import HistoryItem, dated, month_of, week_of, year_of
from trailden_engine.version import ENGINE_VERSION

PERIOD_WEEK = "week"
PERIOD_MONTH = "month"
PERIOD_YEAR = "year"
PERIODS: tuple[str, ...] = (PERIOD_WEEK, PERIOD_MONTH, PERIOD_YEAR)


def _is_scope(scope: object) -> bool:
    """``all`` or ``sport:<family>``: the scopes of the fitness model."""
    return scope == SCOPE_ALL or (isinstance(scope, str) and scope.startswith(SPORT_PREFIX)
                                  and scope[len(SPORT_PREFIX):] in FAMILY_INDEX)


@dataclass(frozen=True)
class PeriodTotal:
    """The totals of one week, month or year, for all sports (scope ``all``) or one (``sport:<family>``)."""

    period: str  # "week", "month" or "year"
    first_day: date  # the Monday of the week, the 1st of the month, 1 January of the year
    scope: str
    count: int  # activities
    distance_m: float
    moving_s: int
    climb_m: float
    points: float
    without_points: int  # activities whose load was not handed in: they add no points
    engine_version: str

    def __post_init__(self) -> None:
        expect(self.period in PERIODS and is_day(self.first_day) and _is_scope(self.scope)
               and is_whole(self.count) and self.count >= 0 and is_whole(self.moving_s) and self.moving_s >= 0
               and all(is_number(v) and v >= 0 for v in (self.distance_m, self.climb_m, self.points))
               and is_whole(self.without_points) and 0 <= self.without_points <= self.count
               and isinstance(self.engine_version, str), Stage.RECORDS)

    def to_dict(self) -> dict[str, Any]:
        return {
            "period": self.period, "first_day": self.first_day.isoformat(), "scope": self.scope,
            "count": int(self.count), "distance_m": finite(self.distance_m), "moving_s": int(self.moving_s),
            "climb_m": finite(self.climb_m), "points": finite(self.points),
            "without_points": int(self.without_points), "engine_version": self.engine_version,
        }

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> PeriodTotal:
        return PeriodTotal(
            period=req_str(data["period"]), first_day=date.fromisoformat(req_str(data["first_day"])),
            scope=req_str(data["scope"]), count=req_int(data["count"]),
            distance_m=req_float(data["distance_m"]), moving_s=req_int(data["moving_s"]),
            climb_m=req_float(data["climb_m"]), points=req_float(data["points"]),
            without_points=req_int(data["without_points"]), engine_version=req_str(data["engine_version"]))


@guard(Stage.RECORDS)
def totals_of(items: Sequence[HistoryItem], home: tzinfo) -> tuple[PeriodTotal, ...]:
    """The totals of every week, month and year that holds an activity, for ``all`` and for each family.

    ``home`` is the athlete's home time zone (no default). Sorted by period (weeks, months, years), first
    day and scope (``all`` first, then the families in their fixed order)."""
    groups: dict[tuple[int, date, int], list[HistoryItem]] = {}
    for entry in dated(items, home):
        family = FAMILY_INDEX[entry.item.efforts.family]
        for index, first in enumerate((week_of(entry.day), month_of(entry.day), year_of(entry.day))):
            groups.setdefault((index, first, -1), []).append(entry.item)
            groups.setdefault((index, first, family), []).append(entry.item)
    scopes = {index: sport_scope(family) for family, index in FAMILY_INDEX.items()}
    found: list[PeriodTotal] = []
    for (index, first, family), members in sorted(groups.items(), key=lambda pair: pair[0]):
        efforts = [m.efforts for m in members]
        found.append(PeriodTotal(
            period=PERIODS[index], first_day=first, scope=SCOPE_ALL if family < 0 else scopes[family],
            count=len(members),
            distance_m=math.fsum(e.distance_m for e in efforts if e.distance_m is not None),
            moving_s=sum(int(e.moving_s) for e in efforts),
            climb_m=math.fsum(e.climb_m for e in efforts if e.climb_m is not None),
            points=math.fsum(m.points for m in members if m.points is not None),
            without_points=sum(1 for m in members if m.points is None),
            engine_version=ENGINE_VERSION))
    return tuple(found)


__all__ = ["PERIODS", "PERIOD_MONTH", "PERIOD_WEEK", "PERIOD_YEAR", "PeriodTotal", "totals_of"]
