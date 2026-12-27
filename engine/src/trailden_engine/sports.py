"""Sport families: one name per kind of training, whatever the file calls it."""

from __future__ import annotations

# FIT sport names (Garmin profile), plus the words GPX and TCX files use.
_FAMILY = {
    "running": "run", "run": "run", "trail_running": "run", "9": "run",
    "cycling": "ride", "biking": "ride", "ride": "ride", "e_biking": "ride", "1": "ride",
    "swimming": "swim", "swim": "swim",
    "walking": "walk_hike", "hiking": "walk_hike", "walk": "walk_hike", "hike": "walk_hike",
    "cross_country_skiing": "ski", "alpine_skiing": "ski", "snowboarding": "ski", "backcountry_skiing": "ski",
    "rowing": "row", "paddling": "row", "kayaking": "row", "stand_up_paddleboarding": "row",
    "multisport": "multisport", "transition": "multisport",
}
# Strength is measured by a rating, never by heart rate. Cardio classes and HIIT are heart-rate work, so they
# are not here: they fall to "other" (heart rate) unless their sport says more.
_STRENGTH_SUB = {"strength_training", "yoga", "pilates"}
_INDOOR_SUB = {
    "treadmill", "indoor_cycling", "spin", "virtual_activity", "indoor_running", "lap_swimming",
    "indoor_rowing", "indoor_walking", "indoor_skiing", "elliptical", "stair_climbing",
}


def family(sport: str | None, sub_sport: str | None) -> str:
    if sub_sport in _STRENGTH_SUB:
        return "strength"
    if sport is None:
        return "other"
    return _FAMILY.get(sport, "other")


# An electric bike: the motor does part of the work, so its speed uphill says nothing about the rider. FIT
# words (Garmin profile); a ride the file calls plain cycling can't be told.
_E_BIKE_SUB = {"e_bike_fitness", "e_bike_mountain", "e_bike_enduro"}
# ``ebikeride`` and ``emountainbikeride`` are how Strava names it in a GPX or TCX file.
_E_BIKE = {"e_biking", "ebikeride", "emountainbikeride"}


def is_e_bike(sport: str | None, sub_sport: str | None) -> bool:
    return sport in _E_BIKE or sub_sport in _E_BIKE_SUB


def is_indoor(sub_sport: str | None, has_gps: bool) -> bool:
    return sub_sport in _INDOOR_SUB or not has_gps
