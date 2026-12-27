"""Strava's activity types, mapped to the app's sport families.

From Strava's **public** list of sport types (the API reference's ``SportType``, recalled: ``Run``,
``TrailRun``, ``WeightTraining`` ...), never from anyone's data. ``activities.csv`` writes a type as words
(``Weight Training``, ``E-Bike Ride``, ``Stair-Stepper``): a type is looked up with its case, spaces, hyphens
and other non-letters taken away, so ``Weight Training`` finds ``WeightTraining``. A few words Strava's pages
are recalled to use that don't spell the type's name are listed as aliases. A type that is in neither list is
``unknown``: counted, never printed (it is a word from the export).

The families are the engine's (``trailden_engine.load.codes.FAMILIES``: a test holds them to it); the
mapping follows the engine's own rule for FIT sports (``trailden_engine.sports``): strength is weights, yoga
and pilates; cardio classes and HIIT are heart-rate work, so "other".
"""

from __future__ import annotations

_BY_FAMILY: dict[str, tuple[str, ...]] = {
    "run": ("Run", "TrailRun", "VirtualRun"),
    "ride": ("Ride", "MountainBikeRide", "GravelRide", "EBikeRide", "EMountainBikeRide", "VirtualRide",
             "Velomobile", "Handcycle"),
    "swim": ("Swim",),
    "walk_hike": ("Walk", "Hike", "Snowshoe"),
    "ski": ("AlpineSki", "BackcountrySki", "NordicSki", "Snowboard", "RollerSki"),
    "row": ("Rowing", "VirtualRow", "Kayaking", "Canoeing", "StandUpPaddling"),
    "strength": ("WeightTraining", "Yoga", "Pilates"),
    "other": ("Workout", "Crossfit", "Elliptical", "StairStepper", "HighIntensityIntervalTraining",
              "RockClimbing", "IceSkate", "InlineSkate", "Kitesurf", "Windsurf", "Surfing", "Sail",
              "Skateboard", "Soccer", "Golf", "Tennis", "Pickleball", "Racquetball", "Squash", "Badminton",
              "TableTennis", "Wheelchair"),
}
# Words recalled from Strava's pages that are not the type's name with the spaces taken out.
_ALIASES: dict[str, str] = {
    "rockclimb": "RockClimbing",
    "canoe": "Canoeing",
    "hiit": "HighIntensityIntervalTraining",
    "footballsoccer": "Soccer",
}


def _key(text: str) -> str:
    return "".join(char for char in text.casefold() if "a" <= char <= "z")


TYPE_FAMILY: dict[str, str] = {_key(name): family for family, names in _BY_FAMILY.items() for name in names}
TYPE_FAMILY.update({alias: TYPE_FAMILY[_key(name)] for alias, name in _ALIASES.items()})


# The types done in an app's world or on a machine: a workout without a file of one of these is indoors.
INDOOR_TYPES = frozenset(_key(name) for name in ("VirtualRide", "VirtualRun", "VirtualRow"))


def family_of(activity_type: str) -> str | None:
    """The family of a type as ``activities.csv`` writes it; None when the type is not Strava's (or empty)."""
    if not activity_type.isascii() or len(activity_type) > 64:
        return None
    return TYPE_FAMILY.get(_key(activity_type))


# A motor does part of the work: training, but nothing to compare (``training.progress``).
E_BIKE_TYPES = frozenset(_key(name) for name in ("EBikeRide", "EMountainBikeRide"))


def is_e_bike(activity_type: str) -> bool:
    """Whether a type Strava has is a ride on an electric bike. False for any other text."""
    return family_of(activity_type) is not None and _key(activity_type) in E_BIKE_TYPES


def is_indoor(activity_type: str) -> bool:
    """Whether a type Strava has is done indoors (a virtual ride, run or row). False for any other text."""
    return family_of(activity_type) is not None and _key(activity_type) in INDOOR_TYPES

