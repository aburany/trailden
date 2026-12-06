"""The made-up athlete's year: which workout on which day, built as files with ``testing.synth``.

For development and tests only (the command that uses it refuses the production settings). Every number here
is made up. The plan is a weekly pattern, and the seed varies the details (lengths, paces, heart rates,
watts, start times), so the same seed always gives the same files:

| Day | Workout | File |
|---|---|---|
| Monday | rest | - |
| Tuesday | run: intervals | FIT |
| Wednesday | indoor ride with power | FIT, no GPS |
| Thursday | run: hills in odd weeks (GPX), easy in even weeks (FIT) | |
| Friday | pool swim in even weeks, rest in odd weeks | FIT, no GPS |
| Saturday | long ride: with power in even weeks (FIT), without in odd weeks (TCX, some gzipped) | |
| Sunday | hike every fourth week (GPX, gzipped), else a long run (FIT) | |

Two blocks, placed as a share of the span so that a short span has them too: an **easy block** (30 % to 45 %
of the days: everything short and easy) and a **hard block** (60 % to 80 %: harder intervals, longer climbs).
"""

from __future__ import annotations

import gzip
import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit, to_gpx, to_tcx

EASY_BLOCK = (0.30, 0.45)
HARD_BLOCK = (0.60, 0.80)
# The thresholds the made-up athlete types in on the first day (typed in, never suggestions).
FIRST_THRESHOLDS: dict[str, float] = {
    "ride.ftp": 250.0, "ride.max_hr": 188.0, "ride.threshold_hr": 165.0,
    "run.critical_speed": 3.6, "run.max_hr": 192.0, "run.threshold_hr": 172.0,
    "swim.css": 1.15, "athlete.resting_hr": 50.0,
}
# After the hard block the rider types in a higher FTP.
FTP_AFTER_HARD_BLOCK = 262.0
DEFAULT_START = date(2025, 12, 1)  # a Monday
DEFAULT_DAYS = 365
DEFAULT_SEED = 1
# Somewhere made up, far from anyone (a GPX file needs positions).
ORIGIN = (46.2, 14.1)


@dataclass(frozen=True)
class PlannedWorkout:
    day: int  # days from the start
    family: str  # the engine's sport family the file should give
    fmt: str  # "fit", "gpx" or "tcx"
    gzipped: bool
    scenario: Scenario

    def file_bytes(self) -> bytes:
        maker = {"fit": to_fit, "gpx": to_gpx, "tcx": to_tcx}[self.fmt]
        data = maker(self.scenario)
        return gzip.compress(data, mtime=0) if self.gzipped else data


def block_of(day: int, days: int) -> str:
    share = day / days
    if EASY_BLOCK[0] <= share < EASY_BLOCK[1]:
        return "easy"
    if HARD_BLOCK[0] <= share < HARD_BLOCK[1]:
        return "hard"
    return "normal"


def ftp_change_day(days: int) -> int | None:
    """The first day after the hard block (None: the span ends with it). The higher FTP is in force from its
    midnight on."""
    return next((day for day in range(days) if day / days >= HARD_BLOCK[1]), None)


def plan(seed: int = DEFAULT_SEED, start: date = DEFAULT_START,
         days: int = DEFAULT_DAYS) -> list[PlannedWorkout]:
    """The workouts of ``days`` days from ``start``, in order. Pure: the same arguments, the same plan."""
    rng = random.Random(seed)  # noqa: S311 (made-up workouts, not a secret)
    out: list[PlannedWorkout] = []
    for day in range(days):
        when = start + timedelta(days=day)
        week, weekday = day // 7, when.weekday()
        block = block_of(day, days)
        # Draw the same number of values every day, so a change to one day's rule leaves the others alone.
        jitter = [rng.uniform(-1.0, 1.0) for _ in range(6)]
        workout = _day(when, week, weekday, block, jitter, seed)
        if workout is not None:
            family, fmt, gzipped, scenario = workout
            out.append(PlannedWorkout(day, family, fmt, gzipped, scenario))
    return out


def _start(when: date, hour: int, jitter: float) -> datetime:
    return datetime.combine(when, time(hour, 0), tzinfo=UTC) + timedelta(minutes=round(20 * jitter))


def _seconds(minutes: float, jitter: float) -> int:
    """About ``minutes`` long: up to 10 % shorter or longer."""
    return max(60, round(minutes * 60 * (1 + 0.1 * jitter)))


def _day(when: date, week: int, weekday: int, block: str, j: list[float],
         seed: int) -> tuple[str, str, bool, Scenario] | None:
    serial = 3_100_000_000 + seed
    if weekday == 0:
        return None
    if weekday == 1:  # intervals
        if block == "easy":
            parts: tuple[Leg | Pause, ...] = (Leg(_seconds(35, j[0]), 2.9 + 0.05 * j[1], 138, cadence=82),)
        else:
            reps, speed, hr = (6, 4.25, 177) if block == "hard" else (4, 4.0, 172)
            work = Leg(240, speed + 0.05 * j[1], hr, cadence=88)
            rest = Leg(120, 2.6, 145, cadence=78)
            parts = (Leg(_seconds(12, j[0]), 2.9, 140, cadence=82), *((work, rest) * reps),
                     Leg(600, 2.8, 140, cadence=80))
        return "run", "fit", False, Scenario(parts, "running", start=_start(when, 6, j[2]), origin=ORIGIN,
                                            serial_number=serial)
    if weekday == 2:  # indoor ride with power
        if block == "easy":
            parts = (Leg(_seconds(40, j[0]), 0.0, 125, power=round(160 + 10 * j[1]), cadence=88),)
        elif block == "hard":
            parts = (Leg(900, 0.0, 130, power=180, cadence=88),
                     Leg(1200, 0.0, 163, power=round(268 + 6 * j[1])),
                     Leg(300, 0.0, 135, power=170), Leg(1200, 0.0, 165, power=round(265 + 6 * j[1])),
                     Leg(600, 0.0, 128, power=160))
        else:
            parts = (Leg(_seconds(30, j[0]), 0.0, 128, power=round(185 + 8 * j[1]), cadence=88),
                     *((Leg(480, 0.0, 158, power=255), Leg(240, 0.0, 132, power=170)) * 3))
        return "ride", "fit", False, Scenario(parts, "cycling", "indoor_cycling",
                                             start=_start(when, 18, j[2]), origin=None,
                                             start_altitude_m=None, serial_number=serial)
    if weekday == 3:  # hills (odd weeks) or an easy run
        if week % 2 == 1 and block != "easy":
            climb = 60.0 if block == "hard" else 40.0
            reps = 8 if block == "hard" else 5
            up = Leg(150, 3.0 + 0.05 * j[1], 170, cadence=86, climb_m=climb)
            down = Leg(150, 3.2, 140, cadence=84, climb_m=-climb)
            parts = (Leg(600, 2.9, 140, cadence=82), *((up, down) * reps), Leg(600, 2.9, 138, cadence=82))
            return "run", "gpx", False, Scenario(parts, "running", start=_start(when, 6, j[2]), origin=ORIGIN)
        parts = (Leg(_seconds(45, j[0]), 3.0 + 0.05 * j[1], 142, cadence=82),)
        return "run", "fit", False, Scenario(parts, "running", start=_start(when, 6, j[2]), origin=ORIGIN,
                                            serial_number=serial)
    if weekday == 4:  # a pool swim in even weeks
        if week % 2 == 1:
            return None
        lengths = 6 if block == "easy" else 12
        swim = Leg(80, 1.25 + 0.02 * j[1])  # 100 m
        rest = Leg(20, 0.0)
        parts = (Leg(240, 1.0), *((swim, rest) * lengths), Leg(240, 1.0))
        return "swim", "fit", False, Scenario(parts, "swimming", "lap_swimming", start=_start(when, 7, j[2]),
                                             origin=None, start_altitude_m=None, serial_number=serial)
    if weekday == 5:  # a long ride
        hours = 1.25 if block == "easy" else 2.5
        if week % 2 == 0:
            parts = (Leg(_seconds(hours * 60, j[0]), 8.0 + 0.2 * j[1], 132, power=round(190 + 8 * j[3]),
                         cadence=86, climb_m=300.0),
                     Pause(300), Leg(1800, 8.5, 134, power=195, climb_m=-300.0))
            return "ride", "fit", False, Scenario(parts, "cycling", "road", start=_start(when, 8, j[2]),
                                                 origin=ORIGIN, serial_number=serial)
        parts = (Leg(_seconds(hours * 60, j[0]), 8.0 + 0.2 * j[1], 134, cadence=85, climb_m=250.0),
                 Leg(1800, 8.6, 130, climb_m=-250.0))
        return "ride", "tcx", j[4] > 0, Scenario(parts, "cycling", start=_start(when, 8, j[2]), origin=ORIGIN)
    # Sunday: a hike every fourth week, else a long run
    if week % 4 == 0:
        hours = 2.0 if block == "easy" else 3.0
        half = _seconds(hours * 30, j[0])
        parts = (Leg(half, 1.1, 118, cadence=55, climb_m=450.0), Pause(600),
                 Leg(half, 1.3, 108, cadence=58, climb_m=-450.0))
        return "walk_hike", "gpx", True, Scenario(parts, "hiking", start=_start(when, 9, j[2]), origin=ORIGIN)
    minutes = 50 if block == "easy" else 85
    parts = (Leg(_seconds(minutes, j[0]), 3.05 + 0.05 * j[1], 146, cadence=83, climb_m=80.0),
             Leg(600, 3.1, 144, cadence=83, climb_m=-80.0))
    return "run", "fit", False, Scenario(parts, "running", start=_start(when, 9, j[2]), origin=ORIGIN,
                                        serial_number=serial)
