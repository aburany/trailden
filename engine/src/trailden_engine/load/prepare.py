"""One activity, made ready for the load code: cleaned heart rate, speed, grade-adjusted speed.

This is done once per activity and shared by the curves and by the points, so the 1 Hz arrays are cleaned
and smoothed only once.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.codes import CleaningRule, hr_group
from trailden_engine.load.grade import SOURCE_ALTITUDE, grade_adjusted_speed, speed_stream
from trailden_engine.load.heart_rate import HeartRateReport, clean_heart_rate
from trailden_engine.load.serial import guard
from trailden_engine.model import Activity, BoolArray, FloatArray, SourceFormat

POWER_MIN_W = 0.0
POWER_MAX_W = 3000.0


@dataclass(frozen=True)
class PreparedActivity:
    """The cleaned 1 Hz streams of one activity. Arrays are NaN on seconds the timer was stopped."""

    start: datetime  # aware, UTC
    family: str
    hr_group: str
    indoor: bool
    start_epoch: int
    seconds_active: int
    active: BoolArray
    power: FloatArray | None
    hr: FloatArray | None
    hr_report: HeartRateReport | None
    speed: FloatArray | None  # m/s
    speed_source: str  # "device", "distance" or "none"
    gas: FloatArray | None  # grade-adjusted speed, runs only
    grade_source: str | None  # runs only: "altitude", "flat_indoor" or "flat_no_altitude"
    altitude_from_gpx: bool
    counts: dict[str, int] = field(default_factory=dict)  # seconds removed or flagged, by CleaningRule value

    @property
    def cadence_lock(self) -> bool:
        return self.hr_report is not None and self.hr_report.cadence_lock_suspected


@guard(Stage.PREPARE)
def prepare_activity(activity: Activity) -> PreparedActivity:
    """Clean one activity's streams. Never changes the activity."""
    streams = activity.streams
    channels = streams.channels
    active = streams.active
    counts: dict[str, int] = {}
    nan = np.nan

    power: FloatArray | None = None
    raw_power = channels.get("power")
    if raw_power is not None and np.isfinite(raw_power[active]).any():
        power = np.where(active, raw_power, nan)
        impossible = np.isfinite(power) & ((power < POWER_MIN_W) | (power > POWER_MAX_W))
        impossible |= np.isinf(power)
        if impossible.any():
            power = np.where(impossible, nan, power)
            counts[CleaningRule.POWER_IMPOSSIBLE.value] = int(impossible.sum())

    hr: FloatArray | None = None
    report: HeartRateReport | None = None
    raw_hr = channels.get("heart_rate")
    if raw_hr is not None and np.isfinite(raw_hr[active]).any():
        hr, report = clean_heart_rate(raw_hr, active, channels.get("cadence"), activity.sport_family)
        counts.update(report.counts)

    speed, speed_source = speed_stream(channels.get("speed"), channels.get("distance"), active)

    gas: FloatArray | None = None
    grade_source: str | None = None
    altitude = channels.get("altitude")
    gpx = (activity.identity.format is SourceFormat.GPX and altitude is not None
           and bool(np.isfinite(altitude[active]).any()))
    if activity.sport_family == "run" and speed is not None:
        result = grade_adjusted_speed(
            speed, channels.get("distance"), altitude, active, indoor=activity.indoor)
        gas, grade_source = result.gas, result.source
        for rule, count in ((CleaningRule.GRADE_CLAMPED, result.clamped_seconds),
                            (CleaningRule.GRADE_UNKNOWN, result.unknown_seconds)):
            if count:
                counts[rule.value] = int(count)

    return PreparedActivity(
        start=activity.summary.start_time.astimezone(UTC),
        family=activity.sport_family,
        hr_group=hr_group(activity.sport_family),
        indoor=bool(activity.indoor),
        start_epoch=int(streams.start_epoch),
        seconds_active=int(active.sum()),
        active=active,
        power=power,
        hr=hr,
        hr_report=report,
        speed=speed,
        speed_source=speed_source,
        gas=gas,
        grade_source=grade_source,
        altitude_from_gpx=bool(gpx and grade_source == SOURCE_ALTITUDE),
        counts=dict(sorted(counts.items())),
    )

