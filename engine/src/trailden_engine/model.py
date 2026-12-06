"""The engine's data model.

Times are UTC seconds since the Unix epoch, as floats in ``RawTrack`` and whole seconds on the 1 Hz grid.
Missing values are NaN. Positions are in degrees, distances in metres, speeds in m/s.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]
BoolArray = npt.NDArray[np.bool_]

# Every channel the readers may fill. A reader leaves a channel out when the file has none of it.
CHANNELS: tuple[str, ...] = (
    "lat",
    "lon",
    "altitude",
    "distance",
    "speed",
    "heart_rate",
    "cadence",
    "power",
    "temperature",
)


class SourceFormat(StrEnum):
    FIT = "fit"
    GPX = "gpx"
    TCX = "tcx"


class PauseSource(StrEnum):
    """Where the pauses came from. Only a device's timer events are real pauses."""

    TIMER_EVENTS = "timer_events"  # FIT timer start/stop events
    SEGMENTS = "segments"  # GPX track segments / TCX tracks, plus long gaps inside them
    NONE = "none"  # nothing says the timer ever stopped


@dataclass(frozen=True)
class FileIdentity:
    """What identifies the file. ``serial_number`` is private: it is never put into a report."""

    sha256: str
    format: SourceFormat
    was_gzipped: bool
    fit_type: str | None = None
    manufacturer: str | None = None
    product: str | None = None
    serial_number: int | None = None
    time_created: datetime | None = None


@dataclass(frozen=True)
class DeviceTotals:
    """The totals the file itself states, kept next to ours for cross-checks. None = not in the file."""

    elapsed_s: float | None = None
    timer_s: float | None = None
    distance_m: float | None = None
    ascent_m: float | None = None
    descent_m: float | None = None
    avg_heart_rate: float | None = None
    max_heart_rate: float | None = None
    avg_power: float | None = None
    calories: float | None = None


@dataclass(frozen=True)
class RawTrack:
    """The samples as recorded: irregular in time, sorted, one per timestamp."""

    t: FloatArray
    channels: dict[str, FloatArray]
    active: tuple[tuple[float, float], ...]  # intervals [start, end) when the timer ran
    pause_source: PauseSource
    dropped: dict[str, int] = field(default_factory=dict)  # samples left out, by reason
    derived: tuple[str, ...] = ()  # channels the engine computed because the file had none


@dataclass(frozen=True)
class Streams1Hz:
    """Second-by-second data. Index i is ``start_epoch + i``. Paused seconds are inactive and NaN."""

    start_epoch: int
    active: BoolArray
    channels: dict[str, FloatArray]

    def __len__(self) -> int:
        return int(self.active.shape[0])


@dataclass(frozen=True)
class Summary:
    """Totals computed by the engine from the samples."""

    start_time: datetime
    elapsed_s: float
    timer_s: float
    distance_m: float | None
    distance_source: str  # "device", "gps" or "none"
    ascent_m: float | None
    descent_m: float | None
    avg_speed_mps: float | None
    avg_heart_rate: float | None
    max_heart_rate: float | None
    avg_power: float | None
    max_power: float | None
    avg_cadence: float | None
    has_gps: bool
    sample_count: int


@dataclass(frozen=True)
class Activity:
    """One workout file, read and cleaned."""

    identity: FileIdentity
    sport: str | None
    sub_sport: str | None
    sport_family: str
    indoor: bool
    track: RawTrack
    streams: Streams1Hz
    summary: Summary
    device_totals: DeviceTotals
    engine_version: str
    # The offset from UTC the device recorded, in minutes (east is positive): what says which local day the
    # workout belongs to (``days.py``). None when the file has none: GPX and TCX never do, and many FIT files
    # don't. A hint at where the athlete was: never in a report meant for pasting.
    utc_offset_min: int | None = None
