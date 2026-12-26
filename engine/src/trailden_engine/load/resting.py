"""The resting heart rate his watch writes into its files, and what one Monday makes of it.

A Garmin watch puts a resting heart rate into every workout file (FIT ``user_profile.resting_heart_rate``;
the reader's bounds: ``readers.fit.RESTING_HR_MIN``). It says nothing about the workout: it is the watch's own
number of that day, from the nights before, or a number typed into the watch once. So it is never taken as it
is. A Monday's proposal, all our choice (tried on made-up histories with a known truth: README, "Resting heart
rate"):

- **One value a day** (his local day): the median of that day's files, whatever their number.
- **The proposal is the median of the days with a value in the last ``WINDOW_DAYS`` days**, in whole beats,
  from ``MIN_DAYS`` such days on. One odd file, or a week ill, doesn't move a median. A window without enough
  days (a long break) proposes nothing.
- **It has to be ``CHANGE_BPM`` away from the value in force, up or down.** (Every other value is only ever
  suggested upwards: a season of easy training says nothing about a threshold, but a resting heart rate is
  measured on easy days too.)
- **A watch that hardly ever changes its number** (under ``MOVING_VALUES`` different ones in the last
  ``LOOK_BACK_DAYS`` days) may never have measured it. Next to a watch that does, it doesn't count. Alone, its
  number is proposed as a **first** value only, with a warning, never against a value he set, and not when it
  is the app's own guess again: accepting that would only call a guess known.
- **Two watches** that were both worn (``WORN_DAYS`` days each in the window) and disagree by ``CHANGE_BPM``:
  a warning, and against a value in force each of them must be ``CHANGE_BPM`` away on the same side. So
  wearing two watches in turn proposes no change back and forth, and a new watch that reads differently does
  once the old one is out of the window.

Which watch a file came from is only compared, never kept in a result; ``repr`` shows no value.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from statistics import median
from typing import Any

from trailden_engine.days import local_day
from trailden_engine.errors import Stage
from trailden_engine.load.codes import Confidence
from trailden_engine.load.serial import (
    expect,
    finite,
    guard_from_dict,
    is_aware,
    is_number,
    is_whole,
    req_float,
    req_str,
)

BASIS_RESTING_HR = "median_watch_resting_hr"
WARN_FEW_DAYS = "few_days"  # fewer than SURE_DAYS days behind it
WARN_HARDLY_CHANGES = "watch_hardly_changes"  # it may be a setting of the watch, not a measurement
WARN_WATCHES_DIFFER = "watches_differ"  # two watches worn in that time don't agree

WINDOW_DAYS = 42
MIN_DAYS = 5
SURE_DAYS = 14  # from here on, and without a warning, the confidence is high
CHANGE_BPM = 5.0
LOOK_BACK_DAYS = 365
MOVING_VALUES = 3
WORN_DAYS = 3


@dataclass(frozen=True, repr=False)
class WatchReading:
    """The resting heart rate one workout file holds. ``watch`` tells the devices apart ("" when the file
    names none): it is compared and nothing else."""

    start: datetime
    bpm: float
    utc_offset_min: int | None = None  # as the workout's: which local day it is
    watch: str = ""

    def __post_init__(self) -> None:
        expect(is_aware(self.start) and is_number(self.bpm) and self.bpm > 0 and isinstance(self.watch, str)
               and (self.utc_offset_min is None or is_whole(self.utc_offset_min)), Stage.THRESHOLDS)

    def __repr__(self) -> str:
        return "WatchReading()"


@dataclass(frozen=True, repr=False)
class DayValue:
    """One day behind a proposal, with that day's value."""

    day: date
    bpm: float

    def __post_init__(self) -> None:
        expect(type(self.day) is date and is_number(self.bpm) and self.bpm > 0, Stage.THRESHOLDS)

    def __repr__(self) -> str:
        return "DayValue()"

    def to_dict(self) -> dict[str, Any]:
        return {"day": self.day.isoformat(), "bpm": finite(self.bpm)}

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> DayValue:
        return DayValue(date.fromisoformat(req_str(data["day"])), req_float(data["bpm"]))


@dataclass(frozen=True)
class RestingCandidate:
    """What one window says about the resting heart rate."""

    value: float
    confidence: Confidence
    warnings: tuple[str, ...]
    days: tuple[DayValue, ...] = field(repr=False)  # oldest first
    by_watch: tuple[float, ...] = field(repr=False)  # the median of each watch worn in the window

    def rank(self) -> tuple[int, int]:
        """How well supported it is: surer first, then fewer warnings (as ``estimates.Candidate``)."""
        return self.confidence.rank, -len(self.warnings)

    def replaces(self, in_force: float) -> bool:
        """Whether it is a change that matters against a value he set (the module text)."""
        if WARN_HARDLY_CHANGES in self.warnings:
            return False
        said = (self.value, *self.by_watch)
        return all(v >= in_force + CHANGE_BPM for v in said) or all(v <= in_force - CHANGE_BPM for v in said)


class RestingDays:
    """His readings by local day, in which a window is a slice."""

    def __init__(self, readings: Sequence[WatchReading], home: tzinfo) -> None:
        expect(isinstance(readings, (list, tuple)) and all(isinstance(r, WatchReading) for r in readings),
               Stage.THRESHOLDS)
        by_day: dict[date, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        for reading in readings:
            by_day[local_day(reading.start, reading.utc_offset_min, home)][reading.watch].append(reading.bpm)
        self.days: list[date] = sorted(by_day)
        self._values: list[dict[str, float]] = [
            {watch: float(median(found)) for watch, found in by_day[day].items()} for day in self.days]

    def _between(self, first: date, end: date) -> list[tuple[date, dict[str, float]]]:
        lo, hi = bisect_left(self.days, first), bisect_left(self.days, end)
        return list(zip(self.days[lo:hi], self._values[lo:hi], strict=True))

    def candidate(self, monday: date, assumed: float) -> RestingCandidate | None:
        """The proposal of the Monday ``monday`` (the days before it), or None. ``assumed`` is the app's guess
        until a value is set."""
        window = self._between(monday - timedelta(days=WINDOW_DAYS), monday)
        if len(window) < MIN_DAYS:
            return None
        seen: dict[str, set[float]] = defaultdict(set)
        for _, values in self._between(monday - timedelta(days=LOOK_BACK_DAYS), monday):
            for watch, bpm in values.items():
                seen[watch].add(bpm)
        moving = {watch for _, values in window for watch in values if len(seen[watch]) >= MOVING_VALUES}
        if moving:
            window = [(day, kept) for day, values in window
                      if (kept := {w: bpm for w, bpm in values.items() if w in moving})]
            if len(window) < MIN_DAYS:
                return None
        days = tuple(DayValue(day, float(median(values.values()))) for day, values in window)
        value = _whole(median(d.bpm for d in days))
        if not moving and value == assumed:
            return None
        worn: dict[str, list[float]] = defaultdict(list)
        for _, values in window:
            for watch, bpm in values.items():
                worn[watch].append(bpm)
        by_watch = tuple(sorted(_whole(median(v)) for v in worn.values() if len(v) >= WORN_DAYS))
        found = ((WARN_HARDLY_CHANGES, not moving), (WARN_FEW_DAYS, len(days) < SURE_DAYS),
                 (WARN_WATCHES_DIFFER, bool(by_watch) and by_watch[-1] - by_watch[0] >= CHANGE_BPM))
        warnings = tuple(code for code, applies in found if applies)
        return RestingCandidate(value, Confidence.MEDIUM if warnings else Confidence.HIGH, warnings, days,
                                by_watch)


def _whole(value: float) -> float:
    """Whole beats, a half upwards."""
    return float(math.floor(value + 0.5))


__all__ = [
    "BASIS_RESTING_HR", "CHANGE_BPM", "WARN_FEW_DAYS", "WARN_HARDLY_CHANGES", "WARN_WATCHES_DIFFER",
    "DayValue", "RestingCandidate", "RestingDays", "WatchReading",
]
