"""Best efforts, records, streaks and totals.

Two stages (see the README, "Best efforts, records, streaks and totals"):

    efforts = efforts_of(activity, prepared=prepared, curves=curves)   # stage A: once per activity, stored

    items = [HistoryItem(ref, efforts, points) ...]     # stage B: the stored results, never a stream
    entries = records_of(items, home)                   # ranks at the time and now, each with its key
    streaks = streaks_of(items, home, now)              # days and weeks in a row: current and longest
    totals = totals_of(items, home)                     # per week, month and year; per sport and all

A new workout costs one stage-A run and one stage-B pass over the stored results. ``home`` is the athlete's
home time zone: it decides the day, week, month and year of a workout whose file recorded no offset.
"""

from trailden_engine.records.efforts import (
    DEFAULT_DISTANCES,
    DEFAULT_DURATION_CHANNELS,
    KIND_DISTANCE,
    KIND_DURATION,
    ActivityEfforts,
    Effort,
    EffortSettings,
    distance_code,
    duration_channel,
    duration_code,
    effort_kind,
    efforts_of,
    fastest_stretch,
)
from trailden_engine.records.history import (
    EFFORT_LONGEST_DISTANCE,
    EFFORT_LONGEST_TIME,
    EFFORT_MOST_CLIMB,
    PERIOD_ALL,
    RecordEntry,
    RecordSettings,
    ranked_efforts,
    record_key,
    records_of,
    year_period,
)
from trailden_engine.records.items import HistoryItem
from trailden_engine.records.streaks import NO_STREAK, Streak, Streaks, StreakSettings, streaks_of
from trailden_engine.records.totals import (
    PERIOD_MONTH,
    PERIOD_WEEK,
    PERIOD_YEAR,
    PeriodTotal,
    totals_of,
)

__all__ = [
    "DEFAULT_DISTANCES", "DEFAULT_DURATION_CHANNELS", "EFFORT_LONGEST_DISTANCE", "EFFORT_LONGEST_TIME",
    "EFFORT_MOST_CLIMB", "KIND_DISTANCE", "KIND_DURATION", "NO_STREAK", "PERIOD_ALL", "PERIOD_MONTH",
    "PERIOD_WEEK", "PERIOD_YEAR", "ActivityEfforts", "Effort", "EffortSettings", "HistoryItem",
    "PeriodTotal", "RecordEntry", "RecordSettings", "Streak", "StreakSettings", "Streaks", "distance_code",
    "duration_channel", "duration_code", "effort_kind", "efforts_of", "fastest_stretch", "ranked_efforts",
    "record_key", "records_of", "streaks_of", "totals_of", "year_period",
]
