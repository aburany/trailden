"""Daily load: the points of each local day, per sport family.

A workout counts on the **local day it starts** (``trailden_engine.days.local_day``: the offset its watch
recorded, else the athlete's home zone at that instant). Days without a workout count as 0. The series runs
from the first workout's day (or from ``since``) to ``until``, both included.

A day's points are added up with ``math.fsum``, which rounds the exact sum once: the order in which the
records are given can't change a number.

The offset a record carries is a hint at where the athlete was. It is read by the day rule and goes nowhere
else: not into a row, an explanation or an error.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo

import numpy as np
import numpy.typing as npt

from trailden_engine.days import local_day
from trailden_engine.errors import Stage
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.points import ActivityLoad
from trailden_engine.load.serial import expect, guard, is_aware, is_number, is_whole
from trailden_engine.model import FloatArray

IntArray = npt.NDArray[np.int64]

FAMILY_INDEX: dict[str, int] = {family: i for i, family in enumerate(FAMILIES)}


def is_day(value: object) -> bool:
    """A calendar day: a ``date`` that is not a ``datetime`` (an instant is not a day)."""
    return isinstance(value, date) and not isinstance(value, datetime)


@dataclass(frozen=True)
class LoadRecord:
    """What the fitness model needs of one workout: when it started, what its watch recorded as the offset
    from UTC (None: nothing), its sport family and its points.

    ``ref`` is the caller's own whole number for the workout (the web app's row id). The engine never reads
    it: it is handed back with the workout's contribution, so a page can link to it."""

    start: datetime  # aware
    utc_offset_min: int | None
    family: str  # one of load.codes.FAMILIES
    points: float  # the picked points of the workout: 0 or more
    ref: int | None = None

    def __post_init__(self) -> None:
        expect(is_aware(self.start) and (self.utc_offset_min is None or is_whole(self.utc_offset_min))
               and isinstance(self.family, str) and self.family in FAMILY_INDEX
               and is_number(self.points) and self.points >= 0
               and (self.ref is None or is_whole(self.ref)), Stage.FITNESS)

    @staticmethod
    @guard(Stage.FITNESS)
    def of(load: ActivityLoad, utc_offset_min: int | None, ref: int | None = None) -> LoadRecord:
        """From a workout's load (step 5a) and the offset stored with the workout."""
        expect(isinstance(load, ActivityLoad), Stage.FITNESS)
        return LoadRecord(load.start, utc_offset_min, load.family, float(load.picked_points), ref)


def _order(entry: tuple[date, LoadRecord]) -> tuple[date, float, int, float, int]:
    day, record = entry
    return (day, record.start.astimezone(UTC).timestamp(), FAMILY_INDEX[record.family], record.points,
            -1 if record.ref is None else record.ref)


@dataclass(frozen=True, eq=False)  # holds arrays: compare its numbers, not the object
class DailyLoad:
    """The points of every day from ``first_day`` on, per family (columns in the order of ``FAMILIES``)."""

    first_day: date
    points: FloatArray  # shape (days, families)
    counts: IntArray  # shape (days, families): how many workouts
    entries: tuple[tuple[date, LoadRecord], ...]  # the workouts counted, each with its day, in a fixed order
    records_before: int  # workouts left out: their day is before ``since``
    records_after: int  # workouts left out: their day is after ``until``

    def __post_init__(self) -> None:
        width = len(FAMILIES)
        expect(is_day(self.first_day) and isinstance(self.points, np.ndarray) and self.points.ndim == 2
               and self.points.shape[1] == width and isinstance(self.counts, np.ndarray)
               and self.counts.shape == self.points.shape and isinstance(self.entries, tuple)
               and is_whole(self.records_before) and is_whole(self.records_after), Stage.FITNESS)

    @property
    def days(self) -> int:
        return int(self.points.shape[0])

    @property
    def last_day(self) -> date:
        """The last day of the series (the day before ``first_day`` when the series is empty)."""
        return self.first_day + timedelta(days=self.days - 1)

    def day(self, index: int) -> date:
        return self.first_day + timedelta(days=index)

    def of_family(self, family: str) -> FloatArray:
        """The points of one family, day by day."""
        expect(isinstance(family, str) and family in FAMILY_INDEX, Stage.FITNESS)
        column: FloatArray = self.points[:, FAMILY_INDEX[family]]
        return column


@guard(Stage.FITNESS)
def daily_load(records: Sequence[LoadRecord], home: tzinfo, until: date, *,
               since: date | None = None) -> DailyLoad:
    """The points per local day and family.

    ``home`` is the athlete's home time zone (a named zone such as ``ZoneInfo("Europe/Budapest")``): it
    decides the day of a workout whose file recorded no offset. There is no default.

    The series starts on the first workout's day, or on ``since`` when it is given (a series that continues
    one that is stored: workouts before ``since`` are left out and counted in ``records_before``). It ends
    on ``until``. A workout whose day is after ``until`` is left out and counted in ``records_after``: on a
    trip east a workout's local day can be ahead of today at home, so pass the later of today and the last
    workout's day when nothing may be dropped."""
    expect(isinstance(records, (list, tuple)) and all(isinstance(r, LoadRecord) for r in records)
           and isinstance(home, tzinfo) and is_day(until) and (since is None or is_day(since)),
           Stage.FITNESS)
    dated = sorted(((local_day(r.start, r.utc_offset_min, home), r) for r in records), key=_order)
    if since is not None:
        first = since
    elif dated:
        first = dated[0][0]
    else:
        first = until + timedelta(days=1)  # no workout at all: an empty series
    days = max((until - first).days + 1, 0)
    width = len(FAMILIES)
    parts: dict[tuple[int, int], list[float]] = {}
    kept: list[tuple[date, LoadRecord]] = []
    before = after = 0
    for day, record in dated:
        if day < first:
            before += 1
        elif day > until:
            after += 1
        else:
            kept.append((day, record))
            parts.setdefault(((day - first).days, FAMILY_INDEX[record.family]), []).append(record.points)
    points: FloatArray = np.zeros((days, width), dtype=np.float64)
    counts: IntArray = np.zeros((days, width), dtype=np.int64)
    for (row, column), values in parts.items():
        points[row, column] = math.fsum(values)
        counts[row, column] = len(values)
    return DailyLoad(first, points, counts, tuple(kept), before, after)


@guard(Stage.FITNESS)
def first_moved_day(records: Sequence[LoadRecord], old_home: tzinfo, new_home: tzinfo) -> date | None:
    """The first day whose load changes when the home zone changes from ``old_home`` to ``new_home``: the
    earliest day, under either zone, of a workout whose day moves. None: no day moves.

    Only workouts without a (plausible) recorded offset can move: the others keep their watch's day."""
    expect(isinstance(records, (list, tuple)) and all(isinstance(r, LoadRecord) for r in records)
           and isinstance(old_home, tzinfo) and isinstance(new_home, tzinfo), Stage.FITNESS)
    first: date | None = None
    for record in records:
        was = local_day(record.start, record.utc_offset_min, old_home)
        now = local_day(record.start, record.utc_offset_min, new_home)
        if was != now and (first is None or min(was, now) < first):
            first = min(was, now)
    return first


__all__ = ["FAMILY_INDEX", "DailyLoad", "IntArray", "LoadRecord", "daily_load", "first_moved_day", "is_day"]
