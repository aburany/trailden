"""Garmin's activity types (the ``typeKey`` of ``activityType`` in Garmin's list), mapped to the families.

From Garmin Connect's **public** list of activity types, **as recalled** (``running``, ``trail_running``,
``road_biking``, ``lap_swimming``, ``strength_training`` ...; the winter and water sports with their
``_ws`` and ``_v2`` endings), never from anyone's data. A type that is not in the list is ``unknown``:
counted by the dry run, never printed (it is a word from the export), and a workout of it is not made from
the list.

The families are the engine's (``trailden_engine.load.codes.FAMILIES``: a test holds them to it), on the
engine's own rule for FIT sports (``trailden_engine.sports``) and Strava's (``strava_types``): strength is
weights, yoga and pilates; cardio classes, HIIT, climbing and the ball and board sports are "other"; a
snowshoe walk is walking.

``INDOOR_TYPES``: the types done indoors or in an app's world (the engine's indoor sub-sports,
``sports._INDOOR_SUB``, by Garmin's names): a workout without a file of one of them is marked indoors, as
Strava's virtual types are.
"""

from __future__ import annotations

_BY_FAMILY: dict[str, tuple[str, ...]] = {
    "run": ("running", "trail_running", "treadmill_running", "indoor_running", "track_running",
            "street_running", "obstacle_run", "ultra_run", "virtual_run"),
    "ride": ("cycling", "road_biking", "mountain_biking", "gravel_cycling", "cyclocross", "downhill_biking",
             "indoor_cycling", "recumbent_cycling", "track_cycling", "bmx", "virtual_ride", "e_bike_fitness",
             "e_bike_mountain", "hand_cycling", "indoor_hand_cycling"),
    "swim": ("swimming", "lap_swimming", "open_water_swimming"),
    "walk_hike": ("walking", "casual_walking", "speed_walking", "indoor_walking", "hiking", "snowshoeing_ws",
                  "snowshoeing"),
    "ski": ("resort_skiing_snowboarding_ws", "resort_skiing", "resort_snowboarding",
            "backcountry_skiing_snowboarding_ws", "backcountry_skiing", "backcountry_snowboarding",
            "cross_country_skiing_ws", "cross_country_skiing", "skate_skiing_ws", "skate_skiing"),
    "row": ("rowing", "rowing_v2", "indoor_rowing", "kayaking", "kayaking_v2", "paddling", "paddling_v2",
            "stand_up_paddleboarding", "stand_up_paddleboarding_v2", "whitewater_rafting_kayaking"),
    "strength": ("strength_training", "yoga", "pilates"),
    "multisport": ("multi_sport", "triathlon", "duathlon"),
    "other": ("other", "fitness_equipment", "elliptical", "indoor_cardio", "stair_climbing", "floor_climbing",
              "hiit", "rock_climbing", "bouldering", "indoor_climbing", "mountaineering", "inline_skating",
              "skating_ws", "surfing", "surfing_v2", "kiteboarding", "kiteboarding_v2", "windsurfing",
              "windsurfing_v2", "sailing", "sailing_v2", "boating", "boating_v2", "golf", "tennis",
              "tennis_v2", "pickleball", "padel", "squash", "racquetball", "badminton", "table_tennis",
              "soccer", "breathwork", "meditation"),
}

TYPE_FAMILY: dict[str, str] = {name: family for family, names in _BY_FAMILY.items() for name in names}

INDOOR_TYPES = frozenset({
    "treadmill_running", "indoor_running", "virtual_run", "indoor_cycling", "virtual_ride",
    "indoor_hand_cycling", "lap_swimming", "indoor_walking", "indoor_rowing", "elliptical", "stair_climbing",
    "indoor_cardio", "indoor_climbing",
})

_MAX_TYPE = 64


def family_of(type_key: str) -> str | None:
    """The family of a type key as Garmin's list writes it; None when the type is not Garmin's (or empty)."""
    if not type_key.isascii() or len(type_key) > _MAX_TYPE:
        return None
    return TYPE_FAMILY.get(type_key.strip().lower())


def is_indoor(type_key: str) -> bool:
    """Whether a type Garmin has is done indoors. False for any other text."""
    return family_of(type_key) is not None and type_key.strip().lower() in INDOOR_TYPES
