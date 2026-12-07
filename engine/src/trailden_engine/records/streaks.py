"""Stage B: streaks. Days in a row with a workout, and weeks in a row with at least one.

Worked out from stored stage-A results alone. Days are local days (``trailden_engine.days``), weeks start on
Monday in the home zone; both are dates, never spans of 24 hours, so a clock change can't break a streak.

- **A workout day** (our choice; the number is a guess and a setting): a day whose activities add up to at
  least ``min_day_seconds`` of moving time (10 minutes), all sports together. So a 3-minute walk doesn't
  keep a streak alive, and a warm-up and a short strength session on one day do. 0 means any activity.
- **A workout week:** a week (Monday to Sunday) with at least one workout day.
- **Current** (our choice): the streak that reaches today or yesterday (this week or last week). A streak
  whose last workout was yesterday is not broken yet: today is not over. ``today_counts`` /
  ``this_week_counts`` say whether today (this week) is already in it. After a day (a week) with nothing,
  the current streak is empty.
- **Today** is the day in the home zone at ``now``, or the latest activity's own day when that is later
  (on a trip east a workout can be on a day that has not begun at home).
- **Longest:** the longest of all; of two equally long ones, the earlier.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from trailden_engine.days import local_day
from trailden_engine.errors import Stage
from trailden_engine.fitness.daily import is_day
from trailden_engine.load.serial import (
    expect,
    guard,
    guard_from_dict,
    is_aware,
    is_whole,
    req_bool,
    req_int,
    req_str,
)
from trailden_engine.records.efforts import versioned
from trailden_engine.records.items import HistoryItem, dated, week_of
from trailden_engine.version import ENGINE_VERSION

DAY = timedelta(days=1)
WEEK = timedelta(days=7)
SETTINGS_NAME = "streaks"


@dataclass(frozen=True)
class StreakSettings:
    min_day_seconds: int = 600  # moving time that makes a day a workout day (a guess); 0: any activity

    def __post_init__(self) -> None:
        expect(is_whole(self.min_day_seconds) and 0 <= self.min_day_seconds <= 86400, Stage.RECORDS)

    def to_dict(self) -> dict[str, Any]:
        return {"min_day_seconds": int(self.min_day_seconds)}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> StreakSettings:
        return StreakSettings(min_day_seconds=req_int(data["min_day_seconds"]))

    def version(self) -> str:
        return versioned({"model": SETTINGS_NAME, **self.to_dict()})


@dataclass(frozen=True)
class Streak:
    """Days (or weeks) in a row. An empty streak has length 0 and no days.

    ``first_day`` and ``last_day`` are the first and the last day of it: of a streak of weeks, the Monday of
    its first week and the Sunday of its last."""

    length: int
    first_day: date | None
    last_day: date | None

    def __post_init__(self) -> None:
        expect(is_whole(self.length) and self.length >= 0, Stage.RECORDS)
        if self.length == 0:
            expect(self.first_day is None and self.last_day is None, Stage.RECORDS)
        else:
            expect(is_day(self.first_day) and is_day(self.last_day), Stage.RECORDS)

    def to_dict(self) -> dict[str, Any]:
        return {"length": int(self.length),
                "first_day": None if self.first_day is None else self.first_day.isoformat(),
                "last_day": None if self.last_day is None else self.last_day.isoformat()}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> Streak:
        first, last = data["first_day"], data["last_day"]
        return Streak(req_int(data["length"]),
                      None if first is None else date.fromisoformat(req_str(first)),
                      None if last is None else date.fromisoformat(req_str(last)))


NO_STREAK = Streak(0, None, None)


@dataclass(frozen=True)
class Streaks:
    today: date  # the day the streaks were worked out for (the module text)
    days_current: Streak
    days_longest: Streak
    weeks_current: Streak
    weeks_longest: Streak
    today_counts: bool  # today is a workout day already
    this_week_counts: bool  # this week has a workout day already
    engine_version: str
    settings_version: str

    def __post_init__(self) -> None:
        expect(is_day(self.today)
               and all(isinstance(s, Streak) for s in (self.days_current, self.days_longest,
                                                       self.weeks_current, self.weeks_longest))
               and isinstance(self.today_counts, bool) and isinstance(self.this_week_counts, bool)
               and isinstance(self.engine_version, str) and isinstance(self.settings_version, str),
               Stage.RECORDS)

    def to_dict(self) -> dict[str, Any]:
        return {
            "today": self.today.isoformat(),
            "days_current": self.days_current.to_dict(), "days_longest": self.days_longest.to_dict(),
            "weeks_current": self.weeks_current.to_dict(), "weeks_longest": self.weeks_longest.to_dict(),
            "today_counts": bool(self.today_counts), "this_week_counts": bool(self.this_week_counts),
            "engine_version": self.engine_version, "settings_version": self.settings_version,
        }

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> Streaks:
        return Streaks(
            today=date.fromisoformat(req_str(data["today"])),
            days_current=Streak.from_dict(data["days_current"]),
            days_longest=Streak.from_dict(data["days_longest"]),
            weeks_current=Streak.from_dict(data["weeks_current"]),
            weeks_longest=Streak.from_dict(data["weeks_longest"]),
            today_counts=req_bool(data["today_counts"]),
            this_week_counts=req_bool(data["this_week_counts"]),
            engine_version=req_str(data["engine_version"]),
            settings_version=req_str(data["settings_version"]))


def _runs(marks: Sequence[date], step: timedelta) -> list[tuple[date, date]]:
    """(first, last) of each unbroken run of ``marks`` (sorted, no repeats) that are ``step`` apart."""
    runs: list[tuple[date, date]] = []
    for mark in marks:
        if runs and mark - runs[-1][1] == step:
            runs[-1] = (runs[-1][0], mark)
        else:
            runs.append((mark, mark))
    return runs


def _pick(runs: Sequence[tuple[date, date]], step: timedelta, now_mark: date) -> tuple[Streak, Streak]:
    """(current, longest) of the runs. ``now_mark`` is today (or this week's Monday)."""
    tail = step - DAY  # a week streak ends on the Sunday of its last week

    def streak(run: tuple[date, date]) -> Streak:
        return Streak((run[1] - run[0]) // step + 1, run[0], run[1] + tail)

    current = longest = NO_STREAK
    for run in runs:
        found = streak(run)
        if found.length > longest.length:  # of two equally long ones the earlier stays
            longest = found
    if runs and runs[-1][1] >= now_mark - step:
        current = streak(runs[-1])
    return current, longest


@guard(Stage.RECORDS)
def streaks_of(items: Sequence[HistoryItem], home: tzinfo, now: datetime,
               settings: StreakSettings | None = None) -> Streaks:
    """The current and the longest streak of days and of weeks (the module text).

    ``home`` is the athlete's home time zone (no default); ``now`` an aware instant: "today" is its day
    there, or the latest activity's own day when that is later."""
    expect(is_aware(now) and (settings is None or isinstance(settings, StreakSettings)), Stage.RECORDS)
    s = settings or StreakSettings()
    history = dated(items, home)
    seconds: dict[date, int] = {}
    for entry in history:
        seconds[entry.day] = seconds.get(entry.day, 0) + int(entry.item.efforts.moving_s)
    today = max([local_day(now, None, home), *seconds])
    days = sorted(day for day, total in seconds.items() if total >= s.min_day_seconds)
    weeks = sorted({week_of(day) for day in days})
    this_week = week_of(today)
    days_current, days_longest = _pick(_runs(days, DAY), DAY, today)
    weeks_current, weeks_longest = _pick(_runs(weeks, WEEK), WEEK, this_week)
    return Streaks(
        today=today, days_current=days_current, days_longest=days_longest,
        weeks_current=weeks_current, weeks_longest=weeks_longest,
        today_counts=bool(days) and days[-1] == today,
        this_week_counts=bool(weeks) and weeks[-1] == this_week,
        engine_version=ENGINE_VERSION, settings_version=s.version())


__all__ = ["NO_STREAK", "Streak", "StreakSettings", "Streaks", "streaks_of"]
