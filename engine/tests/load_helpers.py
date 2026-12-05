"""Shared by the load tests: made-up activities from arrays, and threshold sets from manual values."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import numpy as np

from trailden_engine.load import (
    ManualEntry,
    ManualThresholds,
    ThresholdSet,
    build_history,
    thresholds_at,
)
from trailden_engine.model import Activity, FloatArray
from trailden_engine.testing.arrays import START, active_of, blocks, make_activity

LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)

# The thresholds of the made-up athlete. Every known-answer test builds its activity from these numbers.
FTP = 250.0
CS = 3.0  # m/s, grade-adjusted
CSS = 1.0  # m/s
HR_THRESHOLD = 160.0
HR_MAX = 190.0
HR_REST = 50.0


def manual_set(values: Mapping[str, float] | None = None, *, with_hr: bool = True) -> ThresholdSet:
    """A threshold set from manual values only (the default athlete above, for every group)."""
    given: dict[str, float] = {"ride.ftp": FTP, "run.critical_speed": CS, "swim.css": CSS}
    if with_hr:
        given["athlete.resting_hr"] = HR_REST
        for group in ("run", "ride", "swim", "other"):
            given[f"{group}.threshold_hr"] = HR_THRESHOLD
            given[f"{group}.max_hr"] = HR_MAX
    given.update(values or {})
    manual = ManualThresholds(tuple(ManualEntry(key, value, LONG_AGO) for key, value in given.items()))
    return thresholds_at(build_history([], manual), START)


def steady(
    sport: str,
    seconds: int,
    *,
    power: float | None = None,
    hr: float | None = None,
    speed: float | None = None,
    cadence: float | None = None,
    altitude: float | None = None,
    sub_sport: str = "generic",
    has_gps: bool = True,
    start: datetime = START,
) -> Activity:
    """One constant-effort activity of ``seconds``, no pauses."""
    n = seconds

    def column(value: float | None) -> FloatArray | None:
        return None if value is None else np.full(n, float(value))

    return make_activity(
        sport=sport,
        sub_sport=sub_sport,
        seconds=n,
        start=start,
        power=column(power),
        heart_rate=column(hr),
        speed=column(speed),
        cadence=column(cadence),
        altitude=column(altitude),
        has_gps=has_gps,
    )


def day(index: float) -> datetime:
    """The start of the ride on day ``index`` of a made-up season. Day 0 is Monday 5 January 2026, 08:00 UTC;
    the weekly estimates are made on Mondays at 00:00 UTC, so "the Monday after day d" is day 7k - 1/3."""
    return START + timedelta(days=index)


def ride_day(
    index: float,
    *,
    hard_w: float | None = None,
    hard_hr: float | None = None,
    easy_w: float = 150.0,
    easy_hr: float = 120.0,
    with_hr: bool = False,
) -> Activity:
    """A 1-hour ride: 40 minutes easy, then 20 minutes at ``hard_w`` (or easy all the way), 5 minutes easy.

    Total 3900 s: 600 s easy, 1200 s hard (or easy), 2100 s easy."""
    parts = [(600, easy_w), (1200, hard_w if hard_w is not None else easy_w), (2100, easy_w)]
    hr_parts = [(600, easy_hr), (1200, hard_hr if hard_hr is not None else easy_hr), (2100, easy_hr)]
    return make_activity(
        sport="cycling",
        power=blocks(parts),
        heart_rate=blocks(hr_parts) if with_hr else None,
        active=active_of(parts),
        start=day(index),
    )
