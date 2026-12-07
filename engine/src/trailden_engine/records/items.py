"""What stage B is given: one item per activity, and the one place its day, week, month and year are found.

A ``HistoryItem`` is the stored stage-A result of an activity (``ActivityEfforts``), the caller's own whole
number for it (``ref``: the web app's row id) and, for the totals, its picked load points. The points are
**not** part of the stage-A result: they change when a threshold changes, and the efforts don't.

The day is the one of ``trailden_engine.days.local_day`` (the offset the watch recorded, else the home zone at
that instant). The week is ``trailden_engine.days.week_start``, the one the threshold suggestions use too: it
starts on the Monday on or before that day. No second day or week rule is written here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, tzinfo

from trailden_engine.days import local_day, week_start
from trailden_engine.errors import Stage
from trailden_engine.load.serial import expect, is_number, is_whole
from trailden_engine.records.efforts import ActivityEfforts


@dataclass(frozen=True)
class HistoryItem:
    """One activity, as stage B sees it."""

    ref: int  # the caller's own whole number for the activity; unique in a history
    efforts: ActivityEfforts
    points: float | None = None  # the picked load points (step 5a); None: not worked out yet

    def __post_init__(self) -> None:
        expect(is_whole(self.ref) and isinstance(self.efforts, ActivityEfforts)
               and (self.points is None or (is_number(self.points) and self.points >= 0)), Stage.RECORDS)


@dataclass(frozen=True)
class Dated:
    """An item with its local day, in the order of time."""

    day: date
    epoch: float  # the start instant, in seconds
    item: HistoryItem

    @property
    def ref(self) -> int:
        return self.item.ref


def week_of(day: date) -> date:
    """The Monday that starts the week of ``day`` (``days.week_start``)."""
    return week_start(day)


def month_of(day: date) -> date:
    return day.replace(day=1)


def year_of(day: date) -> date:
    return day.replace(month=1, day=1)


def dated(items: Sequence[HistoryItem], home: tzinfo) -> list[Dated]:
    """Every item with its local day, sorted by start instant (two that start together: by ``ref``), so the
    order the items are given in never matters. Refuses a history that holds the same ``ref`` twice."""
    expect(isinstance(items, (list, tuple)) and all(isinstance(i, HistoryItem) for i in items)
           and isinstance(home, tzinfo), Stage.RECORDS)
    expect(len({i.ref for i in items}) == len(items), Stage.RECORDS)
    found = [Dated(local_day(i.efforts.start, i.efforts.utc_offset_min, home),
                   i.efforts.start.astimezone(UTC).timestamp(), i) for i in items]
    found.sort(key=lambda d: (d.epoch, d.ref))
    return found


__all__ = ["Dated", "HistoryItem", "dated", "month_of", "week_of", "year_of"]
