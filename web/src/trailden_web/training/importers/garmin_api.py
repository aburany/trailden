"""One entry of the workout list Garmin's Personal API gives, by key, for the sync (``training.garmin_sync``).

An entry has some 70 fields, with the owner's name, picture addresses and places among them. Only the ones
below are read; nothing else is kept, counted or shown. Nothing is trusted: a value that isn't of the expected
kind is no value.

**The keys and units** are known from Garmin's own web app, not from a document: ``startTimeGMT``
("2026-12-04 06:30:00", UTC), ``duration``, ``elapsedDuration`` and ``movingDuration`` in seconds,
``distance`` in metres, ``manualActivity`` for a workout entered by hand. (The export's list writes the same
workouts in milliseconds and centimetres: ``garmin_list``.) So the units are not taken on faith: the sync
compares the list with the files it has (``agrees``), and makes no workout from the list's numbers before
enough of them agree.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.importers import garmin_types, strava_csv
from trailden_web.training.importers.garmin import (
    DISTANCE_SHARE,
    DISTANCE_TOLERANCE_M,
    PLAUSIBLE_FROM,
    PLAUSIBLE_TO,
    TIME_SHARE,
    TIME_TOLERANCE_S,
)
from trailden_web.training.importers.garmin_list import MAX_ID
from trailden_web.training.names import checked_source_name

_START_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f")


@dataclass(frozen=True)
class Listed:
    """One workout as the list says it. ``workout``: its numbers as a workout without a file (None: they don't
    make one)."""

    number: int
    start: datetime | None  # UTC
    name: str  # by the rule of ``names``: "" when there is none, or the rule refuses it
    by_hand: bool
    elapsed_s: float | None
    distance_m: float | None
    workout: EnteredWorkout | None

    @property
    def source_id(self) -> str:
        return str(self.number)


def _start(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 32:
        return None
    for shape in _START_FORMATS:
        try:
            moment = datetime.strptime(value, shape).replace(tzinfo=UTC)
        except ValueError:
            continue
        return moment if PLAUSIBLE_FROM <= moment.timestamp() < PLAUSIBLE_TO else None
    return None


def _number(value: object, largest: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) and 0 <= number <= largest else None


def read(entry: dict[str, Any]) -> Listed | None:
    """The entry (None: it has no usable id, so nothing can be asked for it)."""
    number = entry.get("activityId")
    if type(number) is not int or not 1 <= number < min(MAX_ID, 2**63):
        return None
    start = _start(entry.get("startTimeGMT"))
    title = entry.get("activityName")
    name = checked_source_name(title).stored if isinstance(title, str) else ""
    kind = entry.get("activityType")
    type_key = kind.get("typeKey") if isinstance(kind, dict) else None
    elapsed = _number(entry.get("elapsedDuration"), strava_csv.MAX_SECONDS)
    distance = _number(entry.get("distance"), strava_csv.MAX_METRES)
    workout: EnteredWorkout | None = None
    family = garmin_types.family_of(type_key) if isinstance(type_key, str) else None
    if start is not None and family is not None and isinstance(type_key, str):
        # As the export's import: the timer time only when there is no elapsed time.
        whole = elapsed or _number(entry.get("duration"), strava_csv.MAX_SECONDS)
        moving = _number(entry.get("movingDuration"), strava_csv.MAX_SECONDS)
        if whole or moving:
            workout = EnteredWorkout(start=start, family=family, sport=type_key.strip().lower(),
                                     indoor=garmin_types.is_indoor(type_key), elapsed_s=whole,
                                     moving_s=moving, distance_m=distance, climb_m=None, rating=None)
    return Listed(number, start, name, entry.get("manualActivity") is True, elapsed, distance, workout)


def agrees(listed: Listed, elapsed_s: float | None, distance_m: float | None) -> bool | None:
    """Whether the list's elapsed time and distance are the file's, in seconds and metres (the tolerances of
    the export's unit checks). None: one of them is missing or zero, which says nothing."""
    if not listed.elapsed_s or not listed.distance_m or not elapsed_s or not distance_m:
        return None
    return (abs(listed.elapsed_s - elapsed_s) <= max(TIME_TOLERANCE_S, TIME_SHARE * elapsed_s)
            and abs(listed.distance_m - distance_m) <= max(DISTANCE_TOLERANCE_M, DISTANCE_SHARE * distance_m))
