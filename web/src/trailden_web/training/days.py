"""Which local day a workout belongs to, for the web app. Steps 5b, 5c and 7 call this; nothing else
decides.

The rule is the engine's (``trailden_engine.days.local_day``): the offset the watch recorded when there is
one, else the athlete's home time zone at that instant (so a GPX file follows summer and winter time). Only
the offset is stored on the activity, never a local date: the day of a file without an offset follows the
home zone, also when the zone is changed later.

- ``days_of(athlete, activities)``: the day of each activity, the home zone looked up once (a year at a time).
- ``day_of(activity, home)``: one activity, with a zone looked up already.
- ``home_zone_of(athlete)`` / ``set_home_zone(athlete, name)``: read and change the home zone.

Neither the offset nor the home zone goes into a log line or an error text: both say where the athlete was.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import date, tzinfo
from zoneinfo import ZoneInfo

from django.utils import timezone

from trailden_engine.days import local_day
from trailden_web.core.models import Athlete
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


def set_home_zone(athlete: Athlete, name: str) -> ZoneInfo:
    """Change the athlete's home zone. Raises ``ZoneRefused`` (nothing stored) for a name that is not a zone.

    Nothing else is rewritten: the day of a workout is worked out when it is asked for."""
    zone = checked_zone(name)
    AthleteProfile.objects.of(athlete).update_or_create(
        athlete=athlete, defaults={"home_time_zone": zone.key, "updated_at": timezone.now()})
    return zone


def day_of(activity: Activity, home: tzinfo) -> date:
    """The day ``activity`` belongs to. ``home`` is its athlete's ``home_zone_of``."""
    return local_day(activity.start_time, activity.utc_offset_min, home)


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
