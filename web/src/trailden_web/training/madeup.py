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
Two single workouts, placed the same way: the first long run from 20 % on ends with **a car drive** home
(the run is the first half of a loop, a car brings the athlete round the other half with the watch still
running: on the map it is a stretch of its own, not hidden under the run), and the first Wednesday from 50 %
on is **a virtual ride**: an indoor ride whose app writes positions in its own made-up world.

Where the routes go (``testing.synth``'s courses, drawn from a random generator of their own for each day, so
that the lengths, paces and starts above are what they were before the routes had shapes): loops and
out-and-backs from a made-up **home**, the hikes on the paths of four made-up **trailheads** in the hills
(day trips; ``madeup_trails``: each path is shared by several hikes), the trip's workouts at a made-up
**park** there (its loops as laps of the park), and the virtual ride as laps in its world. The places were
picked to be nobody's address (open country, high mountains, inside a large public park, open sea). The
indoor rides and the pool swims have no positions.

**Routes from a file, on request** (heatmap round 3; without it nothing here changes): ``plan(routes=...)``
with what ``read_routes`` read (a JSON list of routes, each a list of [longitude, latitude]: real roads, made
outside this repo). The runs and rides from home then go along a route of the file, at its own size and from
its own start: one about as long as the workout (within 15 %, or the eight nearest when fewer than eight are),
drawn from a generator of its own, each route once until all are used. A loop that is in the file many times
is so taken often, as a habit is. The workout lasts as long as its route takes at the planned speeds. A route
that doesn't come back to its start (within 100 m) is run out and back. The trip, the hikes, the virtual ride
and the indoor workouts stay as they are.

**Workouts entered by hand** (no file; importer part 2): every Monday, a rest day for the files, has one, as
a row of a source's list would give it (``plan_entered``, its own random generator, so the files above stay
what they were): a gym session with a rating in even weeks, a walk without a rating (a distance, some
climbing) in the weeks after them, and a circuit with a rating and no distance in the weeks before. Their day
comes from the home zone (no offset is recorded).

Where the athlete was (``days.day_of`` decides the day from it). At home, in Budapest (the default home
zone), the start times are as planned, and a file from the watch (FIT, but not the indoor rides: they come
from an app) records Budapest's offset. **A trip**: nine days from 10 % of the span on (so a short span has it
too), in New York. The same clock times are read there, the runs are at 23:15 (jet lag, so their local day is
the day before in UTC and in Budapest), and the watch's files record New York's offset. GPX, TCX and the
indoor rides record no offset anywhere, as in real life: their day comes from the home zone.

**Two motorboat trips** (``plan_boats``, a list and a random generator of their own, so everything above stays
what it was): files of his kind, sport "boating" with positions and no heart rate, which the app takes for a
long "Other" workout. They are on Fridays without a swim, away from the trip: the first from 40 % of the span
on, which the command marks "Not training"; the second from 90 % on, which he has not marked yet. A span of a
few weeks can have one or none.

**His nights with a breathing machine** (``plan_machine_nights``): the ones ``testing.cards`` plans for a year
with an AirSense, from a generator of their own. The command writes them as a card and imports that.

**His resting heart rate** (batch 5): the watch writes one into every file it makes (the same files that
carry an offset), from a generator of its own: about 56 at the start, down to 50 by the end of the hard block,
a beat or two off on any day, and now and then a bad night's ten too high. He types none in, so the load
counts with the app's guess until he accepts the suggestion that these make.
"""

from __future__ import annotations

import gzip
import json
import math
import random
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from trailden_connectors.withings import Night
from trailden_engine.geo import EARTH_RADIUS_M
from trailden_engine.sleep import Measured
from trailden_engine.testing import cards
from trailden_engine.testing.cards import MadeNight
from trailden_engine.testing.synth import (
    LOOP,
    OUT_AND_BACK,
    Course,
    Leg,
    Pause,
    Scenario,
    loop,
    out_and_back,
    pool_lengths,
    to_fit,
    to_gpx,
    to_tcx,
)
from trailden_web.training import madeup_trails

if TYPE_CHECKING:
    from trailden_web.training.entered import EnteredWorkout

EASY_BLOCK = (0.30, 0.45)
HARD_BLOCK = (0.60, 0.80)
# The thresholds the made-up athlete types in on the first day (typed in, never suggestions). No resting heart
# rate: that is the watch's to suggest.
FIRST_THRESHOLDS: dict[str, float] = {
    "ride.ftp": 250.0, "ride.max_hr": 188.0, "ride.threshold_hr": 165.0,
    "run.critical_speed": 3.6, "run.max_hr": 192.0, "run.threshold_hr": 172.0,
    "swim.css": 1.15,
}
# The resting heart rate his watch writes: from the first number on the first day down to the second.
RESTING_HR = (56.0, 50.0)
RESTING_BAD_NIGHT = 10  # beats too high, one day in about twenty
# After the hard block the rider types in a higher FTP.
FTP_AFTER_HARD_BLOCK = 262.0
DEFAULT_START = date(2025, 12, 1)  # a Monday
DEFAULT_DAYS = 365
DEFAULT_SEED = 1
# Somewhere made up, far from anyone (a GPX file needs positions): home, where the routes start.
ORIGIN = (46.2, 14.1)
HOME = ORIGIN
# Made up too: a park on the trip, and the virtual ride's world (in open sea, as the apps' own worlds are).
# The hikes start in the hills (madeup_trails.TRAILHEADS), a day trip from home.
TRIP_PARK = (40.78, -73.967)
VIRTUAL_WORLD = (-12.0, 167.0)
PARK_LAP_M = 6000.0  # about one lap of the park: the trip's loops are whole laps of it
CAR_DRIVE_SHARE = 0.20  # the first long run at or after this share of the span ends with a car drive home
VIRTUAL_RIDE_SHARE = 0.50  # the first Wednesday at or after this share is a virtual ride
CAR_SPEED_MPS = 15.0
BOAT_SHARES = (0.40, 0.90)  # the motorboat trips: the first free Friday at or after each share
BOAT_WATER = (46.0, 13.85)  # a made-up lake, near enough to home that the heatmap's first view stays the same
CAR_DRIVE = "car_drive"
VIRTUAL_RIDE = "virtual_ride"
BOAT_MARKED = "boat_marked"  # marked "Not training"
BOAT_NOT_MARKED = "boat_not_marked"  # should be, and isn't yet
# Where the athlete is: at home (the default home zone), or on the trip.
HOME_ZONE = "Europe/Budapest"
TRIP_ZONE = "America/New_York"
TRIP_SHARE = 0.10  # the trip starts on the first day at or after this share of the span
TRIP_DAYS = 9
TRIP_RUN_CLOCK = time(23, 15)  # runs on the trip start late in the evening
# Routes from a file: how near a route's length must be to the workout's (a ratio); how many nearest ones are
# drawn from when fewer than that are; and how near a loop's end is to its start.
ROUTE_FIT = 0.15
ROUTES_TO_FIT = 8
LOOP_CLOSES_M = 100.0
ROUTES_FILE_MAX = 200_000_000  # bytes


@dataclass(frozen=True)
class PlannedWorkout:
    day: int  # days from the start
    family: str  # the engine's sport family the file should give
    fmt: str  # "fit", "gpx" or "tcx"
    gzipped: bool
    scenario: Scenario
    variant: str = ""  # CAR_DRIVE or VIRTUAL_RIDE for the two single workouts, BOAT_... for a boat trip

    def file_bytes(self) -> bytes:
        maker = {"fit": to_fit, "gpx": to_gpx, "tcx": to_tcx}[self.fmt]
        data = maker(self.scenario)
        return gzip.compress(data, mtime=0) if self.gzipped else data


@dataclass(frozen=True)
class FileRoute:
    """A route read from a file: where it starts, its shape in metres and how long the workout along it is (an
    out-and-back twice its line)."""

    origin: tuple[float, float]  # latitude, longitude
    course: Course
    length_m: float


def _file_route(number: int, raw: object) -> FileRoute:
    """The ``number``-th route of a file. Refused with what is wrong, never with a place."""
    if not isinstance(raw, list) or len(raw) < 2:
        raise ValueError(f"route {number} has fewer than two points")
    for point in raw:
        if not (isinstance(point, list) and len(point) == 2
                and all(isinstance(value, int | float) and not isinstance(value, bool) for value in point)):
            raise ValueError(f"route {number} has a point that is not [longitude, latitude]")
        # Not a number and the infinities fail both. Short of the poles, where metres east mean nothing.
        if not (abs(point[0]) <= 180 and abs(point[1]) <= 85):
            raise ValueError(f"route {number} has a point that is off the map")
    lon0, lat0 = raw[0]
    # The course's metres, the other way round than synth places them (east by the point's own latitude).
    points = [(math.radians(lon - lon0) * EARTH_RADIUS_M * math.cos(math.radians(lat)),
               math.radians(lat - lat0) * EARTH_RADIUS_M) for lon, lat in raw]
    line = sum(math.dist(a, b) for a, b in pairwise(points))
    if line < 1.0:
        raise ValueError(f"route {number} goes nowhere")
    back = math.dist(points[0], points[-1])
    if back <= LOOP_CLOSES_M:
        return FileRoute((lat0, lon0), Course(LOOP, tuple(points)), line + back)
    return FileRoute((lat0, lon0), Course(OUT_AND_BACK, tuple(points)), 2 * line)


def read_routes(path: Path) -> tuple[FileRoute, ...]:
    """The routes of a file (the module's text). A bad file raises ``ValueError`` with plain words: what is
    wrong and in which route, never a place."""
    try:
        if path.stat().st_size > ROUTES_FILE_MAX:
            raise ValueError("the routes file is too large")
        raw = json.loads(path.read_bytes())
    except OSError:
        raise ValueError("the routes file can't be read") from None
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        raise ValueError("the routes file is not JSON") from None
    if not isinstance(raw, list):
        raise ValueError("the routes file must hold a list of routes")
    if not raw:
        raise ValueError("the routes file has no route in it")
    return tuple(_file_route(number, route) for number, route in enumerate(raw, start=1))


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


def trip_days(days: int) -> range:
    """The days of the trip (days from the start): nine days from 10 % of the span on, or fewer at its end."""
    first = next((day for day in range(days) if day / days >= TRIP_SHARE), days)
    return range(first, min(first + TRIP_DAYS, days))


def car_drive_day(start: date, days: int) -> int | None:
    """The long run that ends with a car drive: the first Sunday at or after 20 % of the span that is not a
    hike's (None: the span has none)."""
    return next((day for day in range(days) if day / days >= CAR_DRIVE_SHARE
                 and (start + timedelta(days=day)).weekday() == 6 and (day // 7) % 4 != 0), None)


def virtual_ride_day(start: date, days: int) -> int | None:
    """The virtual ride: the first Wednesday at or after 50 % of the span (None: the span has none)."""
    return next((day for day in range(days) if day / days >= VIRTUAL_RIDE_SHARE
                 and (start + timedelta(days=day)).weekday() == 2), None)


def plan(seed: int = DEFAULT_SEED, start: date = DEFAULT_START, days: int = DEFAULT_DAYS,
         routes: tuple[FileRoute, ...] = ()) -> list[PlannedWorkout]:
    """The workouts of ``days`` days from ``start``, in order. Pure: the same arguments, the same plan. With
    ``routes`` (from a file) the outdoor workouts from home go along them."""
    rng = random.Random(seed)  # noqa: S311 (made-up workouts, not a secret)
    away = trip_days(days)
    single = {car_drive_day(start, days): CAR_DRIVE, virtual_ride_day(start, days): VIRTUAL_RIDE}
    left: list[FileRoute] = []  # the file's routes not taken yet
    out: list[PlannedWorkout] = []
    for day in range(days):
        when = start + timedelta(days=day)
        week, weekday = day // 7, when.weekday()
        block = block_of(day, days)
        # Draw the same number of values every day, so a change to one day's rule leaves the others alone.
        jitter = [rng.uniform(-1.0, 1.0) for _ in range(6)]
        variant = single.get(day, "")
        workout = _day(when, week, weekday, block, jitter, seed, variant)
        if workout is not None:
            family, fmt, gzipped, scenario = workout
            # The route's shape comes from a generator of its own: the values above stay what they were.
            shapes = random.Random(f"made-up course {seed} {day}")  # noqa: S311 (made-up routes)
            scenario = _routed(scenario, family, variant, shapes, seed)
            if routes and scenario.origin == HOME and day not in away:
                left = left or list(routes)
                picks = random.Random(f"made-up route {seed} {day}")  # noqa: S311 (made-up routes)
                scenario = _along(scenario, left.pop(_fitting(left, _distance(scenario), picks)))
            scenario = _recorded(scenario, family, fmt, abroad=day in away)
            if scenario.utc_offset_s is not None:  # a file of the watch
                scenario = replace(scenario, resting_hr=resting_hr_of(day, days, seed))
            out.append(PlannedWorkout(day, family, fmt, gzipped, scenario, variant))
    return out


def plan_boats(seed: int = DEFAULT_SEED, start: date = DEFAULT_START,
               days: int = DEFAULT_DAYS) -> list[PlannedWorkout]:
    """The motorboat trips (the module's text), in order. Pure, and apart from ``plan``."""
    rng = random.Random(f"made-up boats {seed}")  # noqa: S311 (made-up workouts, not a secret)
    away = trip_days(days)
    out: list[PlannedWorkout] = []
    for share, variant in zip(BOAT_SHARES, (BOAT_MARKED, BOAT_NOT_MARKED), strict=True):
        fast, slow, turn = rng.uniform(8.0, 11.0), rng.uniform(1.5, 2.5), rng.uniform(0.0, 360.0)
        day = next((day for day in range(days) if day / days >= share and day not in away
                    and (start + timedelta(days=day)).weekday() == 4 and (day // 7) % 2 == 1), None)
        if day is None or any(day == other.day for other in out):
            continue
        parts = (Leg(1500, fast), Leg(1200, slow), Pause(1800), Leg(1800, fast), Leg(600, slow))
        course = loop(lobes=3, wobble=0.1, width=0.8, heading_deg=turn)
        scenario = Scenario(parts, "boating", start=_start(start + timedelta(days=day), 12, 0.0),
                            origin=BOAT_WATER, start_altitude_m=0.0, course=course,
                            serial_number=3_100_000_000 + seed)
        out.append(PlannedWorkout(day, "other", "fit", False,
                                  _recorded(scenario, "other", "fit", abroad=False), variant))
    return out


def resting_hr_of(day: int, days: int, seed: int) -> int:
    """What the watch writes as his resting heart rate that day (see the module's text)."""
    rng = random.Random(f"made-up resting {seed} {day}")  # noqa: S311 (made-up data, not a secret)
    first, last = RESTING_HR
    fitter = min(1.0, day / (HARD_BLOCK[1] * days))
    bad_night = RESTING_BAD_NIGHT if rng.random() < 0.05 else 0
    return round(first + (last - first) * fitter + rng.gauss(0.0, 1.2)) + bad_night


def _distance(scenario: Scenario) -> float:
    return sum(part.speed_mps * part.duration_s for part in scenario.parts if isinstance(part, Leg))


def _fitting(routes: list[FileRoute], metres: float, picks: random.Random) -> int:
    """Which of ``routes`` a workout of ``metres`` takes: one of those about as long."""
    off = sorted((abs(math.log(route.length_m / metres)), i) for i, route in enumerate(routes))
    near = sum(value <= ROUTE_FIT for value, _ in off)
    return picks.choice(off[:max(near, ROUTES_TO_FIT)])[1]


def _paced(scenario: Scenario, *, longer: float = 1.0, faster: float = 1.0) -> Scenario:
    """The scenario with its legs ``longer`` times as long (whole seconds) and ``faster`` times as fast."""
    return replace(scenario, parts=tuple(
        replace(part, duration_s=max(1, round(part.duration_s * longer)), speed_mps=part.speed_mps * faster)
        if isinstance(part, Leg) else part for part in scenario.parts))


def _along(scenario: Scenario, route: FileRoute) -> Scenario:
    """The workout along a file's route: it lasts as long as the route takes at the planned speeds. What the
    whole seconds leave goes into the speeds, so the distance is the route's and its shape keeps its size."""
    timed = _paced(scenario, longer=route.length_m / _distance(scenario))
    exact = _paced(timed, faster=route.length_m / _distance(timed))
    return replace(exact, origin=route.origin, course=route.course)


def _home_loop(shapes: random.Random, laps: int = 1) -> Course:
    return loop(lobes=shapes.randint(2, 5), wobble=shapes.uniform(0.04, 0.2), width=shapes.uniform(0.5, 1.0),
                heading_deg=shapes.uniform(0.0, 360.0), phase=shapes.uniform(0.0, 2 * math.pi), laps=laps)


def _home_out_and_back(shapes: random.Random) -> Course:
    return out_and_back(bends=shapes.uniform(1.0, 3.5), sway=shapes.uniform(0.02, 0.1),
                        heading_deg=shapes.uniform(0.0, 360.0), phase=shapes.uniform(0.0, 2 * math.pi))


def _park_laps(scenario: Scenario) -> Course:
    """Laps of the park on the trip: one fixed, long and narrow loop, as many times as the distance holds."""
    laps = max(1, round(_distance(scenario) / PARK_LAP_M))
    return loop(lobes=2, wobble=0.05, width=0.3, heading_deg=29.0, laps=laps)


def _routed(scenario: Scenario, family: str, variant: str, shapes: random.Random, seed: int) -> Scenario:
    """Where the workout's route goes (the module's text). A workout without positions keeps none."""
    if scenario.origin is None:
        return scenario
    if variant == VIRTUAL_RIDE:
        return replace(scenario, origin=VIRTUAL_WORLD, course=_home_loop(shapes, laps=shapes.randint(2, 3)))
    if family == "walk_hike":
        origin, course = madeup_trails.hike(seed, _distance(scenario), shapes)
        return replace(scenario, origin=origin, course=course)
    if variant == CAR_DRIVE:
        course = _home_loop(shapes)  # the run the first half, the car the rest (step 7b: seen on its map)
    elif shapes.random() < 0.6:
        course = _home_loop(shapes, laps=shapes.choice((1, 1, 1, 2)))
    else:
        course = _home_out_and_back(shapes)
    return replace(scenario, origin=HOME, course=course)



def _offset_s(moment: datetime) -> int:
    offset = moment.utcoffset()
    if offset is None:
        raise ValueError("an aware time")
    return int(offset.total_seconds())


def _recorded(scenario: Scenario, family: str, fmt: str, *, abroad: bool) -> Scenario:
    """Where and when the workout was recorded (see the module's text): its start, the offset its file
    carries (only a file from the watch carries one), and on the trip its place."""
    from_app = scenario.sub_sport in ("indoor_cycling", "virtual_activity")  # an app's file, not the watch's
    from_watch = fmt == "fit" and not from_app
    if not abroad:
        if not from_watch:
            return scenario
        return replace(scenario, utc_offset_s=_offset_s(scenario.start.astimezone(ZoneInfo(HOME_ZONE))))
    clock = scenario.start.replace(tzinfo=None)  # the planned clock time, read in New York
    if family == "run":
        clock = datetime.combine(clock.date(), TRIP_RUN_CLOCK)
    local = clock.replace(tzinfo=ZoneInfo(TRIP_ZONE))
    offset = _offset_s(local) if from_watch else None
    moved = replace(scenario, start=local.astimezone(UTC), utc_offset_s=offset)
    if scenario.course is None or scenario.sub_sport == "virtual_activity":
        return moved
    in_laps = family == "walk_hike" or scenario.course.kind == LOOP  # no mountain path in the park
    course = _park_laps(scenario) if in_laps else scenario.course
    return replace(moved, origin=TRIP_PARK, course=course)


def _start(when: date, hour: int, jitter: float) -> datetime:
    return datetime.combine(when, time(hour, 0), tzinfo=UTC) + timedelta(minutes=round(20 * jitter))


def _seconds(minutes: float, jitter: float) -> int:
    """About ``minutes`` long: up to 10 % shorter or longer."""
    return max(60, round(minutes * 60 * (1 + 0.1 * jitter)))


def _virtual(parts: tuple[Leg | Pause, ...]) -> tuple[Leg | Pause, ...]:
    """An indoor ride's legs as a virtual ride: the app turns the watts into a speed in its world."""
    return tuple(replace(part, speed_mps=round(4.0 + (part.power or 150) / 40, 2)) if isinstance(part, Leg)
                 else part for part in parts)


def _car_drive(run: Leg) -> tuple[Leg, Leg]:
    """The run, and a car home over the same distance with the watch still running."""
    out = run.speed_mps * run.duration_s
    car_s = max(60, round(out / CAR_SPEED_MPS))
    return run, Leg(car_s, out / car_s, 95, climb_m=-run.climb_m)


def _day(when: date, week: int, weekday: int, block: str, j: list[float],
         seed: int, variant: str = "") -> tuple[str, str, bool, Scenario] | None:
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
        if variant == VIRTUAL_RIDE:  # the same ride in an app's world: a speed and positions (laps in it)
            return "ride", "fit", False, Scenario(_virtual(parts), "cycling", "virtual_activity",
                                                 start=_start(when, 18, j[2]), origin=VIRTUAL_WORLD,
                                                 start_altitude_m=10.0, serial_number=serial)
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
        # As many metres up as down, so a path is as high on the way back as on the way there. The second half
        # is faster: what it has more is walked first, flat, round the farthest place.
        descent = round(half * 1.1 / 1.3)
        parts = (Leg(half, 1.1, 118, cadence=55, climb_m=450.0), Pause(600),
                 Leg(half - descent, 1.3, 108, cadence=58),
                 Leg(descent, 1.3, 108, cadence=58, climb_m=-450.0))
        return "walk_hike", "gpx", True, Scenario(parts, "hiking", start=_start(when, 9, j[2]), origin=ORIGIN)
    minutes = 50 if block == "easy" else 85
    run = Leg(_seconds(minutes, j[0]), 3.05 + 0.05 * j[1], 146, cadence=83, climb_m=80.0)
    parts = _car_drive(run) if variant == CAR_DRIVE else (run, Leg(600, 3.1, 144, cadence=83, climb_m=-80.0))
    return "run", "fit", False, Scenario(parts, "running", start=_start(when, 9, j[2]), origin=ORIGIN,
                                        serial_number=serial)


@dataclass(frozen=True)
class EnteredPlanned:
    """A workout entered by hand, as a row of a source's list gives it (``training.entered``)."""

    day: int  # days from the start
    name: str
    start: datetime
    family: str
    sport: str  # the list's word for the type
    elapsed_s: float
    moving_s: float
    distance_m: float | None
    climb_m: float | None
    rating: float | None

    def workout(self) -> EnteredWorkout:
        from trailden_web.training.entered import EnteredWorkout  # the web's model: loaded only here

        return EnteredWorkout(start=self.start, family=self.family, sport=self.sport, indoor=False,
                              elapsed_s=self.elapsed_s, moving_s=self.moving_s, distance_m=self.distance_m,
                              climb_m=self.climb_m, rating=self.rating)


def plan_entered(seed: int = DEFAULT_SEED, start: date = DEFAULT_START,
                 days: int = DEFAULT_DAYS) -> list[EnteredPlanned]:
    """The workouts entered by hand of ``days`` days from ``start`` (the module's text), in order. Pure: the
    same arguments, the same plan; its own random generator, so ``plan`` is not changed by it."""
    rng = random.Random(f"made-up entered {seed}")  # noqa: S311 (made-up workouts, not a secret)
    out: list[EnteredPlanned] = []
    for day in range(days):
        when = start + timedelta(days=day)
        jitter = [rng.uniform(-1.0, 1.0) for _ in range(3)]
        if when.weekday() != 0:
            continue
        week = day // 7
        if week % 2 == 0:
            seconds = float(_seconds(45, jitter[0]))
            out.append(EnteredPlanned(day, "Gym by hand", _start(when, 17, jitter[1]), "strength",
                                      "Weight Training", seconds, seconds, None, None,
                                      6.0 + round(2 * (jitter[2] + 1)) / 2))
        elif week % 4 == 1:
            moving = float(_seconds(50, jitter[0]))
            out.append(EnteredPlanned(day, "Evening walk", _start(when, 16, jitter[1]), "walk_hike", "Walk",
                                      moving + 300.0, moving, round(4500.0 + 300.0 * jitter[2], 1), 30.0,
                                      None))
        else:
            seconds = float(_seconds(30, jitter[0]))
            out.append(EnteredPlanned(day, "Circuit", _start(when, 17, jitter[1]), "other", "Workout",
                                      seconds, seconds, None, None, 7.0))
    return out


# --- weights (session 1.9) ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class PlannedWeight:
    """A made-up weight: from the scale (``at``, UTC) or typed in for a day (``at`` None)."""

    day: date
    at: datetime | None
    kilograms: float


def plan_weights(seed: int, start: date, days: int) -> list[PlannedWeight]:
    """Made-up weights over the span, from a generator of their own (the workouts stay what they were): a slow
    wave over each year with a day's noise on it, on about five mornings a week. Some mornings have a second
    one a few minutes later, some days one in the evening too. There are gaps: a week without a weight every
    few months, one of about seven weeks each year, and none in the first tenth of the span. About one day in
    fifty was typed in instead."""
    rng = random.Random(f"weights-{seed}")  # noqa: S311 (made-up data, not a secret)
    home = ZoneInfo("Europe/Budapest")
    out: list[PlannedWeight] = []
    for n in range(days // 10, days):
        day = start + timedelta(days=n)
        in_year = n % 365
        value = 74.0 + 2.6 * math.cos(2 * math.pi * n / 365) - 1.4 * n / 1825 + rng.gauss(0, 0.45)
        skipped = rng.random() > 0.72
        if 200 <= in_year < 249 or n % 97 < 8 or skipped:
            continue
        if rng.random() < 0.02:
            out.append(PlannedWeight(day, None, round(value, 1)))
            continue
        morning = datetime.combine(day, time(6, 30), tzinfo=home) + timedelta(minutes=rng.randrange(90))
        out.append(PlannedWeight(day, morning.astimezone(UTC), round(value, 2)))
        if rng.random() < 0.08:
            out.append(PlannedWeight(day, (morning + timedelta(minutes=4)).astimezone(UTC),
                                     round(value + 0.1, 2)))
        if rng.random() < 0.08:
            out.append(PlannedWeight(day, (morning + timedelta(hours=14)).astimezone(UTC),
                                     round(value + 0.9, 2)))
    return out


# --- nights on the mat -------------------------------------------------------------------------------------


def plan_nights(seed: int, start: date, days: int) -> list[Night]:
    """Made-up nights over the span, from a generator of their own: to bed around 23:00, later before a day
    off, never the same; a slow wave over the year. No mat on the trip (``trip_days``) nor in 13 days of each
    summer, a night missing now and then, none in the first tenth of the span. About one in fifteen is in two
    parts, and some Sundays have a nap."""
    rng = random.Random(f"nights-{seed}")  # noqa: S311 (made-up data, not a secret)
    home = ZoneInfo("Europe/Budapest")
    away = trip_days(days)
    out: list[Night] = []

    def add(begins: datetime, minutes: float, nap: bool = False) -> datetime:
        begins = begins.astimezone(UTC).replace(second=0, microsecond=0)
        in_bed = int(minutes) * 60
        awake = 0 if nap else int(rng.uniform(0.04, 0.14) * in_bed)
        to_sleep = min(awake, rng.randrange(4, 25) * 60)
        asleep = in_bed - awake
        deep, rem = (int(asleep * rng.uniform(low, high)) for low, high in ((0.13, 0.24), (0.15, 0.26)))
        pulse = 49.0 + 2.5 * math.cos(2 * math.pi * n / 365) + rng.gauss(0, 1.6)
        beats = max(12.0, 46.0 - 1.4 * (pulse - 49.0) + rng.gauss(0, 6.0))
        end = begins + timedelta(seconds=in_bed)
        out.append(Night(len(out) + 1, begins, end, "Europe/Budapest", 0, Measured(
            asleep_s=asleep, in_bed_s=in_bed, light_s=asleep - deep - rem, deep_s=deep, rem_s=rem,
            awake_s=awake, wake_ups=0 if nap else rng.randrange(0, 5), got_up=int(n % 3 == 0 and not nap),
            to_sleep_s=to_sleep,
            heart_rate=round(pulse, 1), lowest_heart_rate=round(pulse - rng.uniform(3, 7), 1),
            breathing=round(rng.gauss(14.2, 0.5), 1), snoring_s=max(0, int(rng.gauss(10, 12))) * 60,
            hrv_start=None if nap else round(beats, 1),
            hrv_end=None if nap else round(beats + rng.uniform(2, 14), 1))))
        return end

    for n in range(days // 10, days):
        day = start + timedelta(days=n)
        off = day.weekday() >= 5
        minutes = rng.gauss(470 if off else 440, 35) + 12 * math.cos(2 * math.pi * n / 365)
        late = rng.gauss(35 if off else 0, 28)
        missing, parts, nap = rng.random() < 0.06, rng.random() < 0.07, rng.random() < 0.3
        if n in away or 215 <= n % 365 < 228 or missing:
            continue
        bed = datetime.combine(day - timedelta(days=1), time(22, 55), tzinfo=home) + timedelta(minutes=late)
        if parts:
            up = add(bed, minutes * 0.55)
            add(up + timedelta(minutes=rng.randrange(8, 40)), minutes * 0.45)
        else:
            add(bed, minutes)
        if nap and day.weekday() == 6:
            add(datetime.combine(day, time(14, 10), tzinfo=home), rng.randrange(25, 80), nap=True)
    return out


def plan_machine_nights(seed: int, start: date, days: int) -> list[MadeNight]:
    """His nights with the machine, one that ends on each day of the span. Where he slept on the mat too
    (``plan_nights``), the mask goes on up to 25 minutes after he lies down, and comes off up to 20 before he
    gets up: the two fit, never to the minute."""
    rng = random.Random(f"machine-{seed}")  # noqa: S311 (made-up data, not a secret)
    home = ZoneInfo("Europe/Budapest")
    in_bed: dict[date, tuple[datetime, datetime]] = {}
    for night in plan_nights(seed, start, days):
        begins, ends = (moment.astimezone(home).replace(tzinfo=None) for moment in (night.start, night.end))
        if begins.hour >= 12 and ends.date() == begins.date():
            continue  # a nap
        first = in_bed.get(ends.date(), (begins, ends))[0]
        in_bed[ends.date()] = (first, ends)
    out = []
    for made in cards.plan_nights(seed, start - timedelta(days=1), days):
        bed = in_bed.get(made.evening + timedelta(days=1))
        naps = tuple(use for use in made.uses if use.start.hour < 18 and use.start.date() == made.evening)
        uses = made.uses[len(naps):]
        if bed is not None and uses:
            on = bed[0] + timedelta(minutes=rng.randrange(2, 25), seconds=rng.randrange(60))
            uses = _fitted(uses, on, bed[1] - timedelta(minutes=rng.randrange(1, 20)))
        out.append(replace(made, uses=(*naps, *uses)))
    return out


def _fitted(uses: tuple[cards.MadeUse, ...], on: datetime, off: datetime) -> tuple[cards.MadeUse, ...]:
    """The same uses, begun at ``on`` and cut or drawn out to end at ``off``."""
    moved = on - uses[0].start
    out = []
    for n, use in enumerate(uses):
        begins = use.start + moved
        left = int((off - begins).total_seconds() // 60)
        if left < 1:
            break
        minutes = left if n == len(uses) - 1 else min(use.minutes, left)
        out.append(replace(use, start=begins, minutes=minutes,
                           events=tuple(one for one in use.events if one.at_s < minutes * 60)))
    return tuple(out)


# --- years for the page "Progress" --------------------------------------------------------------------------

# What is true in them, by sport: how much better (a share) the last ``YEARS_BETTER_DAYS`` are than all
# before. The swims get plainly faster, the rides a little, with a new power meter in between: no word. The
# hikes stay the same.
YEARS_BETTER = {"swim": 0.12, "ride": 0.04, "walk_hike": 0.0}
YEARS_BETTER_DAYS = 240
YEARS_BREAK = (800, 580)  # no swim from this many days before the end to this many: a break to see
YEARS_WATCHES = (3_000_000_021, 3_000_000_022)  # the watch, and the one after the break
YEARS_METERS = (3_000_000_031, 3_000_000_032)  # the bike's power meter, and the one of the last ...
YEARS_NEW_METER_DAYS = 200  # ... this many days: so the rides of a year ago can't be told from today's


def plan_years(seed: int, last: date, years: int) -> list[PlannedWorkout]:
    """``years`` years of workouts up to ``last``, for the page "Progress": two swims a week in a 25 m pool
    (every length named), a ride with a power meter and a hike up a hill every twelve days, and five
    runs in all (too few to follow), with what ``YEARS_BETTER`` says as the one true change. Short, so that
    years of them are made in minutes. Pure, and apart from ``plan``: made only when asked for
    (``made_up_athlete --progress-years``)."""
    rng = random.Random(f"made-up years {seed}")  # noqa: S311 (made-up workouts, not a secret)
    days = 365 * years
    first = last - timedelta(days=days - 1)
    out: list[PlannedWorkout] = []

    def add(day: int, family: str, hour: int, parts: tuple[Leg | Pause, ...], sport: str, **more: object
            ) -> None:
        start = _start(first + timedelta(days=day), hour, rng.uniform(-1.0, 1.0))
        watch = YEARS_WATCHES[days - day <= YEARS_BREAK[1]]
        scenario = replace(Scenario(parts, sport, start=start, serial_number=watch), **more)  # type: ignore[arg-type]
        out.append(PlannedWorkout(day, family, "fit", False, scenario))

    for day in range(days):
        left = days - 1 - day
        weekday = (first + timedelta(days=day)).weekday()

        def able(family: str, scatter: float, left: int = left) -> float:
            better = YEARS_BETTER[family] if left < YEARS_BETTER_DAYS else 0.0
            return (1.0 + better) * (1.0 + rng.gauss(0.0, scatter))

        if weekday in (1, 4) and not YEARS_BREAK[1] <= left < YEARS_BREAK[0]:
            each = 31.0 / able("swim", 0.02)
            legs = pool_lengths(40, 25.0, round(each), rest_every=8, rest_s=20)
            times = tuple(round(each * (1.0 + rng.gauss(0.0, 0.02)), 1) if leg.speed_mps else 20.0
                          for leg in legs)
            add(day, "swim", 6, legs, "swimming", sub_sport="lap_swimming", origin=None,
                start_altitude_m=None, lengths=True, length_times_s=times, pool_length_m=25.0,
                device_distance=False, device_speed=False, stroke="freestyle")
        if day % 12 == 3:
            watts = round(170 * able("ride", 0.04))
            add(day, "ride", 15, (Leg(600, 7.5, 118, 120, 85), Leg(2400, 8.3, 138, watts, 88)), "cycling",
                origin=ORIGIN, hr_from="strap", record_every_s=2,
                meter_serial=YEARS_METERS[left < YEARS_NEW_METER_DAYS])
        if day % 12 == 7:
            up = 480.0 * able("walk_hike", 0.03)
            add(day, "walk_hike", 8, (Leg(600, 1.2, 100, climb_m=10.0), Leg(3600, 0.9, 128, climb_m=up)),
                "hiking", origin=ORIGIN, hr_from="wrist", record_every_s=2)
        if day % (days // 5) == 50:
            add(day, "run", 9, (Leg(1800, 3.0, 148),), "running", origin=ORIGIN, record_every_s=2)
    return out
