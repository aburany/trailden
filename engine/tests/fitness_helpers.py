"""Shared by the fitness tests: made-up load records. Day 0 is Monday 5 January 2026."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta

from trailden_engine.fitness import LoadRecord

DAY0 = date(2026, 1, 5)


def day(index: int) -> date:
    return DAY0 + timedelta(days=index)


def rec(index: int, family: str, points: float, *, hour: int = 8, minute: int = 0,
        offset_min: int | None = None, ref: int | None = None) -> LoadRecord:
    """A workout that starts on day ``index`` at ``hour``:``minute`` UTC. With UTC as the home zone and no
    offset its local day is day ``index``."""
    start = datetime(2026, 1, 5, hour, minute, tzinfo=UTC) + timedelta(days=index)
    return LoadRecord(start, offset_min, family, points, ref)


def ten_years(seed: int = 7, families: tuple[str, ...] = ("ride", "run", "swim", "walk_hike", "strength"),
              days: int = 3650) -> list[LoadRecord]:
    """A workout of every family on every day for ten years, each of 0 to 150 points (made-up numbers)."""
    rng = random.Random(seed)  # noqa: S311 (made-up test data, not a secret)
    return [rec(d, family, round(rng.uniform(0.0, 150.0), 1), hour=6 + i, ref=d * 10 + i)
            for d in range(days) for i, family in enumerate(families)]
