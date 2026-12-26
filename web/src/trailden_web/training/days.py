"""Which local day a workout belongs to, for the web app. Steps 5b, 5c and 7 call this; nothing else
decides.

The rule is the engine's (``trailden_engine.days.local_day``): the offset the watch recorded when there is
one, else the athlete's home time zone at that instant (so a GPX file follows summer and winter time). Only
the offset is stored on the activity, never a local date: the day of a file without an offset follows the
home zone, also when the zone is changed later.

- ``days_of(athlete, activities)``: the day of each activity, the home zone looked up once (a year at a time).
- ``local_starts_of(athlete, activities)``: the local start of each activity, the home zone looked up once
  (its date is the day ``days_of`` gives; the pages show both).
- ``day_of(activity, home)`` / ``local_start_of(activity, home)``: one activity, its zone looked up already.
- ``home_zone_of(athlete)`` / ``set_home_zone(athlete, name)``: read and change the home zone (a change marks
  the fitness rows of the days it moves, and the records when a day moves).

Neither the offset nor the home zone goes into a log line or an error text: both say where the athlete was.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import date, datetime, tzinfo
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from trailden_engine.days import local_day, local_start
from trailden_engine.fitness import first_moved_day
from trailden_web.core.models import Athlete
from trailden_web.training import locks
from trailden_web.training.models import Activity, AthleteProfile
from trailden_web.training.zones import DEFAULT_HOME_ZONE, ZoneRefused, checked_zone

LOGGER = logging.getLogger("trailden_web.training")


def _athlete_id(athlete: Athlete | int) -> int:
    athlete_id = athlete.pk if isinstance(athlete, Athlete) else athlete
    if type(athlete_id) is not int:
        raise TypeError("an athlete, or the id of one")
    return athlete_id


def home_zone_of(athlete: Athlete | int) -> ZoneInfo:
    """The athlete's home zone: the one set, else ``Europe/Budapest``."""
    name = AthleteProfile.objects.of(athlete).values_list("home_time_zone", flat=True).first()
    if name is None:
        return checked_zone(DEFAULT_HOME_ZONE)
    try:
        return checked_zone(name)
    except ZoneRefused:
        # It loaded when it was saved; a later time-zone database could in theory drop a name. Never the name.
        LOGGER.warning("athlete %s: the home time zone no longer loads; the default is used",
                       _athlete_id(athlete))
        return checked_zone(DEFAULT_HOME_ZONE)


def set_home_zone(athlete: Athlete, name: str, *, wait_s: float | None = None) -> ZoneInfo:
    """Change the athlete's home zone. Raises ``ZoneRefused`` (nothing stored) for a name that is not a zone,
    and ``locks.AthleteBusy`` (nothing stored) when the athlete's lock isn't free within ``wait_s``.

    No workout is rewritten: the day of a workout is worked out when it is asked for. Only the stored fitness
    rows and records depend on it: the days of workouts without a recorded offset can move, so the fitness
    rows are marked stale from the first day that moves (the engine's ``first_moved_day``; none moves: nothing
    is marked), and the records when the day of a stored best-efforts row moves
    (``records.mark_if_days_move``: an entry stores its day and year); their jobs work them out again. The
    zone is changed and the rows marked under the athlete's lock."""
    # Here, not at the top: fitness and records read the home zone from here.
    from trailden_web.training import fitness, records

    zone = checked_zone(name)
    with transaction.atomic():
        locks.lock_athlete(_athlete_id(athlete), wait_s=wait_s)
        old = home_zone_of(athlete)
        AthleteProfile.objects.of(athlete).update_or_create(
            athlete=athlete, defaults={"home_time_zone": zone.key, "updated_at": timezone.now()})
        moved = first_moved_day(fitness.load_records(_athlete_id(athlete)), old, zone)
        if moved is not None:
            fitness.mark_from(_athlete_id(athlete), moved)
        records.mark_if_days_move(_athlete_id(athlete), old, zone)
    return zone


def day_of(activity: Activity, home: tzinfo) -> date:
    """The day ``activity`` belongs to. ``home`` is its athlete's ``home_zone_of``."""
    return local_day(activity.start_time, activity.utc_offset_min, home)


def local_start_of(activity: Activity, home: tzinfo) -> datetime:
    """The start of ``activity`` on the clock the athlete had: in the recorded offset, else in ``home`` (its
    athlete's ``home_zone_of``). Its date is ``day_of``."""
    return local_start(activity.start_time, activity.utc_offset_min, home)


def days_of(athlete: Athlete | int, activities: Iterable[Activity]) -> dict[int, date]:
    """The day of each activity (by id), with the home zone looked up once. Each must be the athlete's."""
    athlete_id = _athlete_id(athlete)
    home = home_zone_of(athlete_id)
    out: dict[int, date] = {}
    for activity in activities:
        if activity.athlete_id != athlete_id:
            raise ValueError("an activity of another athlete")
        out[activity.pk] = day_of(activity, home)
    return out


def local_starts_of(athlete: Athlete | int, activities: Iterable[Activity]) -> dict[int, datetime]:
    """The local start of each activity (by id), with the home zone looked up once. Each must be the
    athlete's. ``local_starts_of(...)[id].date() == days_of(...)[id]``."""
    athlete_id = _athlete_id(athlete)
    home = home_zone_of(athlete_id)
    out: dict[int, datetime] = {}
    for activity in activities:
        if activity.athlete_id != athlete_id:
            raise ValueError("an activity of another athlete")
        out[activity.pk] = local_start_of(activity, home)
    return out
