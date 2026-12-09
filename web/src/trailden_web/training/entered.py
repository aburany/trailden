"""Workouts without a file (importer part 2): a row of a source's own list that has no file, because it was
entered by hand (126 of the 890 rows of Ákos' Strava export, dry run of 9 Dec).

**The model** (Ákos, 8 Dec): such a row comes in as a **simple workout**: an ``Activity`` with ``has_file``
False and its source's entry (``SourceRecord``, with ``activity`` set) holding its identity, the source's name
and the source's rating. It counts in the calendar, the list, the totals, the streaks and the fitness model;
it has no map, no charts and no records (no best efforts, curves or route).

- **Identity**: one workout per entry of the source's list, keyed by the source's id through ``SourceRecord``
  (unique per connection and id). A second import of the same list finds the entry and adds nothing. It never
  joins a workout from a file: an entry has a file or a workout without one, never both (the database says
  so), and the merge of the same workout from two sources is part 3.
- **What it takes from the row**: its type (the family, and the source's word for it as the list's sport),
  its start (UTC), its elapsed and moving time, its distance and its climbing, each as it reads cleanly (a
  value that doesn't is left empty, never guessed: the importer counts it), and the rating. Its name is the
  source's name (``SourceRecord.name``), never the athlete's own edit (``ActivityEdit.name``).
- **The local day**: no offset is recorded (``utc_offset_min`` None), so the athlete's home zone decides it,
  as for a GPX or TCX file.
- **Its training seconds** (``processing.counted_seconds``): its moving time, else its elapsed time. They are
  what its load, its list entry, the totals and the streaks count.
- **Its load** (``processing.derive_entered``): from his own rating (``ActivityEdit.rpe``) when he gave one,
  else the source's (``perceived_exertion``), by the strength method (session-RPE: minutes x rating);
  without a rating, from the time alone (minutes x the sport's points per hour). The engine's
  ``load_from_duration``.

Nothing here logs or raises a value: a refusal is ``ValueError`` with a fixed text.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.utils import timezone

from trailden_engine.load.codes import FAMILIES
from trailden_engine.version import ENGINE_VERSION
from trailden_web.training import processing
from trailden_web.training.models import Activity, SourceConnection, SourceRecord

# The distance a workout without a file stores when its list gives one ("none" without): the list's.
DISTANCE_SOURCE = "entered"
RATING_MAX = 10.0  # CR-10


def _value(value: float | None) -> bool:
    return value is None or (not isinstance(value, bool) and isinstance(value, (int, float))
                             and math.isfinite(value) and value >= 0)


@dataclass(frozen=True)
class EnteredWorkout:
    """What a source's list says of a workout without a file, as it reads cleanly (None: no value that reads).
    Refuses (``ValueError``) a start without a time zone, a family that is not the engine's, a negative or
    non-finite number, a rating outside 0 to 10, and a row with no positive time at all."""

    start: datetime  # UTC
    family: str  # the engine's sport family
    sport: str | None  # the source's word for the type (one it knows), shown as the list's sport
    indoor: bool  # a virtual type (an app's world, a treadmill)
    elapsed_s: float | None
    moving_s: float | None
    distance_m: float | None
    climb_m: float | None
    rating: float | None  # the source's rating of the session (CR-10)

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.start.utcoffset() is None:
            raise ValueError("a start with a time zone")
        if self.family not in FAMILIES:
            raise ValueError("an engine's sport family")
        numbers = (self.elapsed_s, self.moving_s, self.distance_m, self.climb_m)
        if not all(_value(value) for value in numbers):
            raise ValueError("numbers are finite and not negative")
        if not any(value is not None and value > 0 for value in (self.elapsed_s, self.moving_s)):
            raise ValueError("a workout has a time")
        if self.rating is not None and (not _value(self.rating) or not 0 < self.rating <= RATING_MAX):
            raise ValueError("a rating is over 0 and at most 10")


def activity_values(workout: EnteredWorkout) -> dict[str, Any]:
    """The columns of the ``Activity`` row of a workout without a file."""
    return {
        "start_time": workout.start, "utc_offset_min": None, "sport": workout.sport, "sub_sport": None,
        "family": workout.family, "indoor": workout.indoor, "has_file": False,
        "elapsed_s": workout.elapsed_s, "timer_s": workout.moving_s, "distance_m": workout.distance_m,
        "distance_source": DISTANCE_SOURCE if workout.distance_m is not None else "none",
        "ascent_m": workout.climb_m, "descent_m": None, "avg_speed_mps": None, "avg_heart_rate": None,
        "max_heart_rate": None, "avg_power": None, "max_power": None, "avg_cadence": None, "has_gps": False,
        "sample_count": 0, "streams_path": "", "engine_version": ENGINE_VERSION,
    }


def create(connection: SourceConnection, source_id: str, name: str, workout: EnteredWorkout, *,
           record: SourceRecord | None = None) -> Activity:
    """Store one workout without a file: its ``Activity``, its source's entry (with the source's name and
    rating) and its rows (``processing.derive_entered``: the stage-A row and the load; the fitness rows are
    marked from its day). ``record``: the connection's entry with this id when there is one with neither a
    file nor a workout (its workout was deleted): it is given the new one. The caller holds the athlete's
    lock, in a transaction, and has checked that the connection has no other entry with this id."""
    now = timezone.now()
    activity = Activity.objects.create(athlete_id=connection.athlete_id, created_at=now, updated_at=now,
                                       **activity_values(workout))
    if record is None:
        SourceRecord.objects.create(athlete_id=connection.athlete_id, connection=connection,
                                    source_id=source_id, activity=activity, name=name,
                                    perceived_exertion=workout.rating, created_at=now, updated_at=now)
    else:
        if record.raw_file_id is not None or record.activity_id is not None or record.source_id != source_id:
            raise ValueError("an entry with neither a file nor a workout, of this id")
        record.activity = activity
        record.name = name
        record.perceived_exertion = workout.rating
        record.updated_at = now
        record.save(update_fields=["activity", "name", "perceived_exertion", "updated_at"])
    processing.derive_entered(activity, None)
    return activity
