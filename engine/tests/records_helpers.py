"""Shared by the records tests: made-up stage-A results as plain records, and small checks.

Stage B (records, streaks, totals) reads only stored stage-A results, so most of its tests build them by
hand here instead of from streams. Day 0 is Monday 5 January 2026.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta

import pytest

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.records import ActivityEfforts, Effort, EffortSettings, HistoryItem
from trailden_engine.version import ENGINE_VERSION

DAY0 = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
K1, K5, MILE = "distance:1k", "distance:5k", "distance:1mile"
POWER_5MIN = "duration:power:300"
GAS_5MIN = "duration:grade_adjusted_speed:300"


def made(
    start: datetime,
    family: str = "run",
    efforts: Mapping[str, float] | None = None,
    *,
    offset_min: int | None = None,
    indoor: bool = False,
    cut: str | None = None,
    gpx_altitude: bool = False,
    distance_m: float | None = 10_000.0,
    moving_s: int = 3600,
    climb_m: float | None = 100.0,
) -> ActivityEfforts:
    """A stage-A result written by hand: ``efforts`` maps an effort code to its value."""
    return ActivityEfforts(
        start=start, utc_offset_min=offset_min, family=family, indoor=indoor, cut=cut,
        gpx_altitude=gpx_altitude, distance_source="device", distance_m=distance_m, moving_s=moving_s,
        climb_m=climb_m, efforts=tuple(Effort(code, value, 0.0) for code, value in (efforts or {}).items()),
        engine_version=ENGINE_VERSION, settings_version=EffortSettings().version())


def on_day(index: int, *, hour: int = 8, minute: int = 0) -> datetime:
    """An instant on day ``index`` (day 0: Monday 5 January 2026), in UTC."""
    return DAY0.replace(hour=hour, minute=minute) + timedelta(days=index)


def item(ref: int, efforts: ActivityEfforts, points: float | None = None) -> HistoryItem:
    return HistoryItem(ref, efforts, points)


def stored(found: ActivityEfforts) -> ActivityEfforts:
    """The result as the storage part gets it back: through strict JSON text."""
    return ActivityEfforts.from_dict(json.loads(json.dumps(found.to_dict(), allow_nan=False)))


def refused(call: Callable[[], object], code: ErrorCode = ErrorCode.INVALID_INPUT) -> EngineError:
    """The call is refused with a fixed code at the records stage, and its text holds no value."""
    with pytest.raises(EngineError) as caught:
        call()
    error = caught.value
    assert error.code is code
    assert error.stage is Stage.RECORDS
    assert str(error) in (f"{code.value} (stage records)",
                          f"{code.value} (stage records); cause {error.cause_type}")
    assert error.report()["counts"] == {}
    return error
