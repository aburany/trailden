"""One activity, made ready for the load code: cleaned heart rate, speed, grade-adjusted speed.

This is done once per activity and shared by the curves and by the points, so the 1 Hz arrays are cleaned
and smoothed only once.

**Training time.** ``active`` here is the timer's active seconds *minus* any stretch that was cut: for an
implausible speed (a watch left running in a car) or, on a run, walk or hike, for an implausible climb (a
lift). A cut second is treated everywhere like a paused one: it is in no method's duration and in no curve.

**A pool swim with lengths** (``trailden_engine.pool``): its streams' distance and speed were made from the
lengths the watch counted, each length's metres over its own seconds and a rest at 0. That speed is a real
swim speed, as a device's own is, and says so: ``speed_source`` is ``lengths``.

**Indoors nothing is cut.** An indoor activity has no GPS, so a speed stream that reads faster than the sport
(a wrong wheel size, rollers) says nothing about where the athlete was: the time stays training time, and
the speed stream is simply not used (``speed_dropped``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.codes import CleaningRule, hr_group
from trailden_engine.load.grade import (
    LIFT_FAMILIES,
    SOURCE_ALTITUDE,
    checked_speed,
    distance_from_steps,
    grade_adjusted_speed,
    lift_seconds,
    top_speed_for,
)
from trailden_engine.load.heart_rate import HeartRateReport, clean_heart_rate
from trailden_engine.load.serial import (
    expect,
    guard,
    is_aware,
    is_bool_array,
    is_count_dict,
    is_float_array,
    is_number,
    is_whole,
)
from trailden_engine.model import Activity, BoolArray, FloatArray, SourceFormat
from trailden_engine.pool import is_laid

POWER_MIN_W = 0.0
POWER_MAX_W = 3000.0
# ``PreparedActivity.speed_source``: the file's own speed stream, a pool swim's counted lengths, a speed made
# from the distance, or none.
SPEED_DEVICE = "device"
SPEED_LENGTHS = "lengths"
SPEED_DISTANCE = "distance"
SPEED_NONE = "none"


@dataclass(frozen=True)
class PreparedActivity:
    """The cleaned 1 Hz streams of one activity. Arrays are NaN on seconds the timer was stopped."""

    start: datetime  # aware, UTC
    family: str
    hr_group: str
    indoor: bool
    start_epoch: int
    seconds_active: int  # training seconds: timer running, and not cut
    active: BoolArray  # the training seconds
    power: FloatArray | None
    hr: FloatArray | None
    hr_report: HeartRateReport | None
    speed: FloatArray | None  # m/s
    speed_source: str  # "device", "lengths" (a pool swim's counted lengths), "distance" or "none"
    gas: FloatArray | None  # grade-adjusted speed, runs only
    grade_source: str | None  # runs only: "altitude", "flat_indoor" or "flat_no_altitude"
    altitude_from_gpx: bool
    counts: dict[str, int] = field(default_factory=dict)  # seconds removed or flagged, by CleaningRule value
    seconds_cut: int = 0  # timer seconds cut out of the training time (a stretch too fast for the sport)
    steps: FloatArray | None = None  # metres moved in each training second, from the file's distance
    jump_metres: float = 0.0  # metres in distance steps dropped as too fast (in a pool: lengths in one jump)
    seconds_cut_climb: int = 0  # timer seconds cut out of the training time (a stretch on a lift)
    speed_dropped: bool = False  # indoors: the speed stream read faster than the sport and is not used
    # The offset from UTC the watch recorded, in minutes (``Activity.utc_offset_min``; None: the file has
    # none). Only the day rule reads it (``trailden_engine.days``): it says which week a workout is in.
    utc_offset_min: int | None = None

    def __post_init__(self) -> None:
        n = int(self.active.shape[0]) if is_bool_array(self.active) else -1
        streams = (self.power, self.hr, self.speed, self.gas, self.steps)
        expect(
            n >= 0 and is_aware(self.start) and isinstance(self.family, str)
            and isinstance(self.hr_group, str) and isinstance(self.indoor, bool)
            and is_whole(self.start_epoch) and is_whole(self.seconds_active) and self.seconds_active >= 0
            and all(x is None or is_float_array(x, n) for x in streams)
            and (self.hr_report is None or isinstance(self.hr_report, HeartRateReport))
            and isinstance(self.speed_source, str)
            and (self.grade_source is None or isinstance(self.grade_source, str))
            and isinstance(self.altitude_from_gpx, bool) and is_count_dict(self.counts)
            and is_whole(self.seconds_cut) and self.seconds_cut >= 0
            and is_whole(self.seconds_cut_climb) and self.seconds_cut_climb >= 0
            and isinstance(self.speed_dropped, bool)
            and is_number(self.jump_metres) and self.jump_metres >= 0
            and (self.utc_offset_min is None or is_whole(self.utc_offset_min)),
            Stage.PREPARE)

    @property
    def cadence_lock(self) -> bool:
        return self.hr_report is not None and self.hr_report.cadence_lock_suspected

    @property
    def implausible_speed(self) -> bool:
        """A stretch of this activity was cut out because its speed was not this sport's."""
        return self.seconds_cut > 0

    @property
    def implausible_climb(self) -> bool:
        """A stretch of this activity was cut out because it climbed faster than anyone does on foot."""
        return self.seconds_cut_climb > 0


@guard(Stage.PREPARE)
def prepare_activity(activity: Activity) -> PreparedActivity:
    """Clean one activity's streams. Never changes the activity."""
    expect(isinstance(activity, Activity), Stage.PREPARE)
    streams = activity.streams
    channels = streams.channels
    timer = streams.active
    counts: dict[str, int] = {}
    nan = np.nan

    # Speed first: a stretch that is not this sport (a car) is cut out of the training time for everything.
    indoor = bool(activity.indoor)
    top_speed = top_speed_for(activity.sport_family)
    checked = checked_speed(channels.get("speed"), channels.get("distance"), timer, top_speed)
    cut = checked.cut
    seconds_cut = int(cut.sum())
    speed, steps, speed_source = checked.speed, checked.steps, checked.source
    if speed_source == SPEED_DEVICE and streams.pool is not None and is_laid(streams.pool):
        speed_source = SPEED_LENGTHS  # the pipeline made this stream from the lengths (``pool.spread``)
    speed_dropped = False
    if seconds_cut and indoor:
        # No GPS: the stream is wrong, not the place. The time stays; the speed is not used for anything.
        counts[CleaningRule.IMPLAUSIBLE_SPEED_INDOOR.value] = seconds_cut
        speed, steps, speed_source, speed_dropped, seconds_cut = None, None, "none", True, 0
    active: BoolArray = timer & ~cut if seconds_cut else timer
    if seconds_cut:
        counts[CleaningRule.IMPLAUSIBLE_SPEED_CUT.value] = seconds_cut
    if checked.glitch_seconds:
        counts[CleaningRule.SPEED_GLITCH.value] = int(checked.glitch_seconds)

    # Then the climb: on foot, a stretch that gains height faster than anyone can is a lift.
    altitude = channels.get("altitude")
    seconds_cut_climb = 0
    if activity.sport_family in LIFT_FAMILIES and not indoor:
        lift = lift_seconds(altitude, active)
        seconds_cut_climb = int(lift.sum())
        if seconds_cut_climb:
            counts[CleaningRule.IMPLAUSIBLE_CLIMB_CUT.value] = seconds_cut_climb
            active = active & ~lift
            speed = np.where(lift, nan, speed) if speed is not None else None
            steps = np.where(lift, nan, steps) if steps is not None else None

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

    gas: FloatArray | None = None
    grade_source: str | None = None
    gpx = (activity.identity.format is SourceFormat.GPX and altitude is not None
           and bool(np.isfinite(altitude[active]).any()))
    if activity.sport_family == "run" and speed is not None:
        # The grade window is measured along the cleaned distance: a stray GPS point adds no metres to it,
        # and neither does a lift.
        along = distance_from_steps(steps) if steps is not None else None
        result = grade_adjusted_speed(speed, along, altitude, active, indoor=indoor, top_speed=top_speed)
        gas, grade_source = result.gas, result.source
        for rule, count in ((CleaningRule.GRADE_CLAMPED, result.clamped_seconds),
                            (CleaningRule.GRADE_UNKNOWN, result.unknown_seconds),
                            (CleaningRule.ALTITUDE_BREAK, result.breaks),
                            (CleaningRule.GRADE_SPEED_CAPPED, result.capped_seconds)):
            if count:
                counts[rule.value] = int(count)

    return PreparedActivity(
        start=activity.summary.start_time.astimezone(UTC),
        family=activity.sport_family,
        hr_group=hr_group(activity.sport_family),
        indoor=indoor,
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
        seconds_cut=seconds_cut,
        steps=steps,
        jump_metres=float(checked.jump_metres),
        seconds_cut_climb=seconds_cut_climb,
        speed_dropped=speed_dropped,
        utc_offset_min=activity.utc_offset_min,
    )
