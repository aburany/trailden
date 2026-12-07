"""Shared by the tests of the usual level and by the script that makes the numbers for the pictures: made-up
seasons of constant daily loads. Day 0 is Monday 5 January 2026 (``fitness_helpers``).

The same seasons are written out again, on their own, in the scratch script that worked out
``usual_known_answers.json`` (it imports nothing from the engine)."""

from __future__ import annotations

from datetime import UTC

from fitness_helpers import day, rec

from trailden_engine.fitness import FitnessRun, FitnessSettings, LoadRecord, daily_load, run_model

DAYS = 420
FAMILY_ORDER = ("ride", "run", "swim", "strength")

WHAT: dict[str, str] = {
    "steady_run_ride": "a run of 50 and a ride of 50 every day",
    "run_alone": "a run of 60 every day, nothing else",
    "taper": "run 50 + ride 50; days 300 to 313 both at half (25 + 25); then as before",
    "build_block": "run 50 + ride 50; days 300 to 327 both at 70; then as before",
    "sport_started": "a ride of 80 every day; from day 260 a run of 30 every day as well",
    "return_after_break": "run 50 + ride 50; days 260 to 301 nothing at all; then as before",
    "changed_mix": "run 50 + ride 50; from day 260 a run of 80 every day and no ride",
    "with_strength": "run 50 + ride 50 + strength 20 every day",
    "under_floor": "a ride of 16 every day; from day 260 a run of 40 every day as well",
    "steady_long": "a run of 50 and a ride of 50 every day, for 1500 days",
}


def _base(days: int = DAYS) -> dict[str, list[float]]:
    return {"run": [50.0] * days, "ride": [50.0] * days}


def season(name: str) -> dict[str, list[float]]:
    """The daily load of every family of one made-up season, by family."""
    if name == "steady_run_ride":
        return _base()
    if name == "run_alone":
        return {"run": [60.0] * DAYS}
    if name in ("taper", "build_block", "return_after_break"):
        loads = _base()
        first, last, points = {"taper": (300, 313, 25.0), "build_block": (300, 327, 70.0),
                               "return_after_break": (260, 301, 0.0)}[name]
        for d in range(first, last + 1):
            loads["run"][d] = loads["ride"][d] = points
        return loads
    if name == "sport_started":
        return {"ride": [80.0] * DAYS, "run": [0.0] * 260 + [30.0] * (DAYS - 260)}
    if name == "changed_mix":
        return {"run": [50.0] * 260 + [80.0] * (DAYS - 260), "ride": [50.0] * 260 + [0.0] * (DAYS - 260)}
    if name == "with_strength":
        return {**_base(), "strength": [20.0] * DAYS}
    if name == "under_floor":
        return {"ride": [16.0] * DAYS, "run": [0.0] * 260 + [40.0] * (DAYS - 260)}
    if name == "steady_long":
        return _base(1500)
    raise KeyError(name)


def records_of(loads: dict[str, list[float]]) -> list[LoadRecord]:
    """One workout per family and day that has load (a day of 0 has no workout)."""
    return [rec(d, family, points, hour=6 + FAMILY_ORDER.index(family))
            for family, series in loads.items() for d, points in enumerate(series) if points > 0]


def run_of(name: str, settings: FitnessSettings | None = None) -> FitnessRun:
    """The engine's own run of a season: UTC as the home zone, from day 0 to the season's last day."""
    loads = season(name)
    days = len(next(iter(loads.values())))
    return run_model(daily_load(records_of(loads), UTC, day(days - 1)), settings)
