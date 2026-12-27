"""The engine's data model.

Times are UTC seconds since the Unix epoch, as floats in ``RawTrack`` and whole seconds on the 1 Hz grid.
Missing values are NaN. Positions are in degrees, distances in metres, speeds in m/s.

``Activity``, ``RawTrack`` and ``Streams1Hz`` print as counts (``repr``): their arrays hold positions, and a
log line, an f-string or a failed test that names one must not show a place. What they print: the family,
the length of the grid, the number of samples and timer intervals, the names of the channels and how many
samples were dropped, never a value, a time, an offset or anything that identifies the device. A pool swim's
lengths (``PoolSwim``, ``PoolLength``) print the same way: how many, never a time.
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


def _count(values: object) -> int:
    """How many values an array or a sequence holds; -1 when it is neither (a broken caller). Never raises:
    a ``repr`` must not fail."""
    try:
        shape = getattr(values, "shape", None)
        if isinstance(shape, tuple):
            return int(shape[0]) if len(shape) >= 1 else -1
        return len(values)  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001 (any object a broken caller put there)
        return -1


def _channel_names(channels: object) -> tuple[str, ...]:
    """The names of the channels that are among ``CHANNELS`` (fixed names), with ``other`` for any other key:
    a key a broken caller made up is never printed."""
    if not isinstance(channels, dict):
        return ()
    known = sorted(name for name in channels if isinstance(name, str) and name in CHANNELS)
    other = len(channels) - len(known)
    return (*known, *(("other",) if other else ()))


def _names(values: object) -> tuple[str, ...]:
    """``_channel_names`` for a sequence of names (a track's derived channels)."""
    if not isinstance(values, (tuple, list)):
        return ()
    return _channel_names(dict.fromkeys(name if isinstance(name, str) else "?" for name in values))


def _total(counts: object) -> int:
    """The sum of a dict of whole numbers (a track's dropped samples); -1 when it is not one. Never raises."""
    if not isinstance(counts, dict):
        return -1
    values = list(counts.values())
    if not all(isinstance(value, int) and not isinstance(value, bool) for value in values):
        return -1
    return int(sum(values))


def _family(value: object) -> str:
    from trailden_engine.load.codes import FAMILIES  # here: the load package imports this module

    return value if isinstance(value, str) and value in FAMILIES else "?"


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


@dataclass(frozen=True, repr=False)
class RawTrack:
    """The samples as recorded: irregular in time, sorted, one per timestamp. Prints as counts (the module's
    text)."""

    t: FloatArray
    channels: dict[str, FloatArray]
    active: tuple[tuple[float, float], ...]  # intervals [start, end) when the timer ran
    pause_source: PauseSource
    dropped: dict[str, int] = field(default_factory=dict)  # samples left out, by reason
    derived: tuple[str, ...] = ()  # channels the engine computed because the file had none

    def __repr__(self) -> str:  # never a value or a time: the positions are among them
        source = self.pause_source.value if isinstance(self.pause_source, PauseSource) else "?"
        return (f"RawTrack(samples={_count(self.t)}, intervals={_count(self.active)}, "
                f"pause_source={source!r}, "
                f"channels={_channel_names(self.channels)!r}, derived={_names(self.derived)!r}, "
                f"dropped={_total(self.dropped)})")


# The words of a pool length's unit (the FIT profile's ``display_measure``). It only says how the watch shows
# the pool: the length itself is always in metres (25 yd is 22.86).
POOL_UNITS: tuple[str, ...] = ("metric", "statute", "nautical")
# What a length can be called (``PoolLength.stroke``): the FIT profile's words. ``freestyle`` is front crawl
# to a watch; ``drill`` is a length swum with the watch's drill mode on.
CRAWL = "freestyle"
SWIM_STROKES: tuple[str, ...] = (CRAWL, "backstroke", "breaststroke", "butterfly", "drill", "mixed", "im",
                                 "im_by_round", "rimo")


@dataclass(frozen=True, repr=False)
class PoolLength:
    """One ``length`` message of a pool swim: a length swum (``active``) or a rest at the wall (idle).

    The times are the file's own, each None when the file has none: ``start`` is the length's ``start_time``
    (epoch seconds, whole seconds in a real file), ``elapsed_s`` its ``total_elapsed_time`` and ``timer_s``
    its ``total_timer_time`` (milliseconds in a real file). The message's own ``timestamp`` is not kept: a
    watch writes it some seconds after the length ended (``pool.py``). ``stroke`` is the watch's own guess
    from the arms (FIT only; a ``SWIM_STROKES`` word); None: the file names none. Prints no time."""

    active: bool
    start: float | None = None
    elapsed_s: float | None = None
    timer_s: float | None = None
    stroke: str | None = None

    def __repr__(self) -> str:
        return f"PoolLength(active={self.active is True})"


@dataclass(frozen=True, repr=False)
class PoolSwim:
    """What a pool watch counted: the pool's length in metres and every length in file order. Only made for a
    swim whose file names a pool length and has an active length at least (``pipeline``); the maths is in
    ``pool.py``. Prints as counts."""

    pool_m: float  # metres, whatever the unit
    unit: str | None  # a ``POOL_UNITS`` word; None: the file names none
    lengths: tuple[PoolLength, ...]

    def __repr__(self) -> str:
        lengths = self.lengths if isinstance(self.lengths, tuple) else ()
        active = sum(1 for length in lengths if getattr(length, "active", None) is True)
        return f"PoolSwim(lengths={_count(self.lengths)}, active={active})"


@dataclass(frozen=True, repr=False)
class Streams1Hz:
    """Second-by-second data. Index i is ``start_epoch + i``. Paused seconds are inactive and NaN. Prints as
    counts (the module's text).

    ``pool``: a pool swim's lengths as the watch counted them (None: not a pool swim with lengths). They are
    kept with the streams because every derived number is worked out from the streams alone, also later (an
    edit, a recompute), and the best efforts of a pool swim are whole lengths, which the grid can't give."""

    start_epoch: int
    active: BoolArray
    channels: dict[str, FloatArray]
    pool: PoolSwim | None = None

    def __len__(self) -> int:
        return int(self.active.shape[0])

    def __repr__(self) -> str:  # never the values: the positions are among them
        pool = "" if self.pool is None else f", pool_lengths={_count(getattr(self.pool, 'lengths', None))}"
        return f"Streams1Hz(seconds={_count(self.active)}, channels={_channel_names(self.channels)!r}{pool})"


@dataclass(frozen=True)
class Summary:
    """Totals computed by the engine from the samples."""

    start_time: datetime
    elapsed_s: float
    timer_s: float
    distance_m: float | None
    distance_source: str  # "device", "gps", "lengths" (a pool swim's counted lengths) or "none"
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


@dataclass(frozen=True, repr=False)
class Activity:
    """One workout file, read and cleaned. Prints as counts (the module's text)."""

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
    # The resting heart rate the watch wrote into the file, in beats per minute (``readers.fit``): the watch's
    # number of that day, not measured in this workout. None: GPX, TCX, and a FIT file without one. Health
    # data: never in a log line or a report.
    watch_resting_hr: int | None = None
    # What measured the heart rate, as the file says it (``readers.fit.hr_sensor``): ``strap`` or ``wrist``.
    # None: GPX, TCX, and a FIT file that doesn't say.
    hr_sensor: str | None = None
    # Which power meter or trainer was connected (``readers.fit.power_meter``): an opaque word. None: none, or
    # the file doesn't name it.
    power_meter: str | None = None

    def __repr__(self) -> str:  # never a value, a time, an offset or the device: the positions are among them
        streams, track = self.streams, self.track
        return (f"Activity(family={_family(self.sport_family)!r}, "
                f"seconds={_count(getattr(streams, 'active', None))}, "
                f"samples={_count(getattr(track, 't', None))}, "
                f"channels={_channel_names(getattr(streams, 'channels', None))!r})")
