"""What every reader produces, and small helpers the readers share."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from trailden_engine.model import CHANNELS, DeviceTotals, PauseSource, PoolLength

TimerEventKind = Literal["start", "stop"]


@dataclass
class SampleBuffer:
    """Collects samples in file order. A missing value is stored as NaN."""

    t: list[float] = field(default_factory=list)
    columns: dict[str, list[float]] = field(default_factory=lambda: {c: [] for c in CHANNELS})
    dropped: Counter[str] = field(default_factory=Counter)

    def add(self, t: float, values: dict[str, float | None]) -> None:
        self.t.append(t)
        lat, lon = values.get("lat"), values.get("lon")
        if lat is not None and lon is not None and not valid_position(lat, lon):
            self.dropped["invalid_position"] += 1
            values = {**values, "lat": None, "lon": None}
        for name in CHANNELS:
            value = values.get(name)
            self.columns[name].append(math.nan if value is None else value)

    def __len__(self) -> int:
        return len(self.t)


@dataclass
class ReaderOutput:
    samples: SampleBuffer
    pause_source: PauseSource
    # FIT: timer events in file order. GPX/TCX: None.
    timer_events: list[tuple[float, TimerEventKind]] | None = None
    # GPX/TCX: index ranges [first, last] of each track segment into ``samples``. FIT: None.
    segments: list[tuple[int, int]] | None = None
    sport: str | None = None
    sub_sport: str | None = None
    device_totals: DeviceTotals = field(default_factory=DeviceTotals)
    fit_type: str | None = None
    manufacturer: str | None = None
    product: str | None = None
    serial_number: int | None = None
    time_created: datetime | None = None
    # FIT only: the offset from UTC the device recorded, in minutes (``days.py``). None: the file has none.
    utc_offset_min: int | None = None
    # FIT only, a pool swim: its ``length`` messages in file order, and the pool length the session names, in
    # metres, with its unit (a ``model.POOL_UNITS`` word). Empty and None: the file has none.
    lengths: tuple[PoolLength, ...] = ()
    pool_length_m: float | None = None
    pool_unit: str | None = None
    # FIT only: how many ``session`` messages the file has (0: another format, or none).
    session_count: int = 0
    # FIT only: the resting heart rate the watch wrote into the file (``readers.fit.watch_resting_hr``).
    watch_resting_hr: int | None = None
    # FIT only: what measured the heart rate (``readers.fit.hr_sensor``).
    hr_sensor: str | None = None
    # FIT only: which power meter was connected, as an opaque word (``readers.fit.power_meter``).
    power_meter: str | None = None


def number(value: object) -> float | None:
    """A finite number as float, else None. Booleans, strings and lists are not numbers here."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def valid_position(lat: float, lon: float) -> bool:
    # (0, 0) is what several devices write before they have a fix; nobody trains there.
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and not (lat == 0.0 and lon == 0.0)


def epoch(moment: datetime) -> float:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def parse_iso_time(text: str | None) -> tuple[float | None, bool]:
    """Parse an ISO 8601 time. Returns (epoch seconds, was_naive). A time without a zone is taken as UTC."""
    if not text:
        return None, False
    text = text.strip()
    if len(text) > 40:
        return None, False
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None, False
    naive = moment.tzinfo is None
    return epoch(moment), naive
