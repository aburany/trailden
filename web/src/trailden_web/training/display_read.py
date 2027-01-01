"""What the pages read to draw a workout (7b: the workout page with its map and charts; 7c: the heatmap):
plain functions, no views. The maths is the engine's (``trailden_engine.display``); the lines are stored in
``ActivityRoute`` (``routes``).

- ``route(athlete, activity_id)``: one workout's route for its map: the engine's ``ActivityRoute``, whose
  ``detail`` line is the segments with their kinds (``route``, and ``cut``: a car drive or a lift, for the
  map to draw dimmed), with each point's second; the box; indoor or not. Or "no route" (worked out, nothing
  to draw; always for a workout without a file), "pending" (not worked out yet, and a recompute of the
  athlete waits or runs: it will be there in a moment) or "missing" (not worked out, and nothing will make it
  until the next update). One query.
- ``heatmap(athlete, box, *, sport=None, first=None, last=None)``: the overview lines of every outdoor
  workout whose box meets ``box`` (and of one sport, and from the local day ``first`` to ``last``), without
  their cut segments. **It never loads a detail line**: the query names its columns, and a test runs it
  under a database role that may not read the ``detail`` column. Two queries, three with days.
- ``heatmap_detail(athlete, box, *, sport=None, first=None, last=None, max_lines, max_points)`` (heatmap round
  2): the detail lines of the same workouts, each **clipped** to ``box`` (``clipped``: the runs of its pieces
  that meet the box, every point a stored one), newest first, at most ``max_lines`` lines read and
  ``max_points`` points kept (``capped`` says one was left out). The box filter runs first, in SQL, so a
  detail line is loaded only for a workout whose box meets the one asked; its JSON is parsed only as far as
  the caps go. One query, two with days.
- ``chart(athlete, activity_id, *, max_points=1000, first_s=0, last_s=None)``: the engine's ``chart_of`` on
  the workout's stored streams, as its rows are worked out (the athlete's sport override counts). No table:
  worked out when asked. One query and the streams file. A workout without a file: no chart, no problem.

Rules decided here once:

- **Indoor workouts are never on the heatmap** (Ákos, 7 Dec): a virtual ride with positions has a route for
  its own page only. **Cut segments are never on the heatmap** either; a workout that has nothing else is
  left out. Its page draws them (the ``kind``).
- **Boxes meet across the date line.** Longitudes are continuous along a workout, so a stored box can reach
  past ±180, and so can the box asked for (a map that wraps). Two boxes meet when their latitudes overlap and
  their longitudes overlap on the circle: one's west side lies within the other's span, counted modulo 360
  (``LON_TURN``). A box 360° wide or more is all longitudes.
- **The days** are local days, as everywhere (``days.py`` and the engine's ``local_day``): rows are read with
  two days to spare and kept by their day, as ``activities_read.between`` does.
- **Up to date?** Each result says ``outdated`` (a line of another engine version or other settings: drawn as
  it is; the next update makes it again). **A route row that isn't there has one meaning everywhere** (review
  of 7b, M1): ``pending`` only while a recompute of the athlete waits or runs (``freshness_read
  .recompute_alive``, the freshness answer's own test), else ``missing`` (the engine refused the line, or a
  recompute failed: the next update's recompute makes it). A page asks again only while it is pending. The
  heatmap says the same of **the days it was asked for** (``pending``, ``missing``: some workout of those
  days has no route row; ``outdated``: some row of those days is of other settings; the workouts chosen as
  the lines are, by their start with two days to spare, then by their local day: review of 7c, S4), of the
  whole history when no day is given. The athlete's freshness answer (``freshness_read``) counts the routes
  too since step 7b: a missing or stale one is pending while a recompute waits or runs, outdated otherwise
  (``routes.stale_route``).

**Positions.** Everything returned here holds where the athlete trains, so every result prints as counts
(``repr``), never a position; nothing here logs, and an error names no value. A test that checks a result
asserts on a local yes/no or count, never on the result itself (pytest prints what an assert names).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

import numpy as np
import numpy.typing as npt
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Exists, ExpressionWrapper, F, FloatField, Q, QuerySet, TextField, Value
from django.db.models.functions import Floor

from trailden_engine.days import local_day
from trailden_engine.display import KIND_ROUTE, ActivityChart, ChartSettings, chart_of
from trailden_engine.display import ActivityRoute as EngineRoute
from trailden_engine.display.chart import DEFAULT_MAX_POINTS
from trailden_engine.load import prepare_activity
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.serial import is_number
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import days, files, processing, routes, streams
from trailden_web.training.activities_read import RANGE_BOUNDS
from trailden_web.training.freshness_read import recompute_alive
from trailden_web.training.models import (
    Activity,
    ActivityEdit,
    ActivityRoute,
    ActivitySource,
    with_file,
)

ROUTE = "route"  # worked out: a line to draw
NO_ROUTE = "none"  # worked out: nothing to draw (no position, or nothing that makes a line)
PENDING = "pending"  # no row yet, and a recompute of the athlete waits or runs: it makes the row
MISSING = "missing"  # no row, and nothing waits to make it: the next update's recompute does
STATES = (ROUTE, NO_ROUTE, PENDING, MISSING)

LON_TURN = 360.0
# A workout's local day is at most 14 hours from its UTC start (``trailden_engine.days``).
MARGIN = timedelta(days=2)

Box = tuple[float, float, float, float]  # south, west, north, east: degrees, as the engine's ``bbox``


def _athlete_id(athlete: Athlete | int) -> int:
    athlete_id = athlete.pk if isinstance(athlete, Athlete) else athlete
    if type(athlete_id) is not int:
        raise TypeError("an athlete, or the id of one")
    return athlete_id


def _activity_id(activity_id: object) -> int:
    if type(activity_id) is not int:
        raise TypeError("the id of an activity")
    return activity_id


# ------------------------------------------------------------------ one workout's route


@dataclass(frozen=True, repr=False)
class WorkoutRoute:
    """One workout's route. ``route`` is the engine's result (``detail``: the line for the map, segments with
    ``kind``, ``lat``, ``lon``, ``seconds`` and ``coordinates()``; ``bbox``; ``indoor``; ``family``), None
    while ``state`` is ``pending`` or ``missing`` (no row). Prints as counts."""

    activity_id: int
    state: str  # ROUTE, NO_ROUTE, PENDING or MISSING
    route: EngineRoute | None
    outdated: bool  # made by another engine version or other settings: the next update makes it again

    def __repr__(self) -> str:  # the route prints as counts too
        return (f"WorkoutRoute(activity_id={self.activity_id!r}, state={self.state!r}, route={self.route!r}, "
                f"outdated={self.outdated!r})")

    # Written out, not the dataclass's: pytest drills into a generated ``==`` field by field when an
    # assert fails, and would print the points.
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, WorkoutRoute):
            return NotImplemented
        return ((self.activity_id, self.state, self.route, self.outdated)
                == (other.activity_id, other.state, other.route, other.outdated))


def route(athlete: Athlete | int, activity_id: int) -> WorkoutRoute | None:
    """One workout's route; None when the athlete has no such workout (another athlete's id too). One query:
    the activity with its route row (both lines: the engine reads them back together, and checks them), and
    whether a recompute of the athlete waits or runs (no row: ``pending`` then, else ``missing``)."""
    athlete_id = _athlete_id(athlete)
    activity_id = _activity_id(activity_id)
    names = ("has_file", "route__id", *(f"route__{name}" for name in routes.COLUMNS))
    found = (Activity.objects.of(athlete_id).filter(pk=activity_id)
             .values_list(*names, Exists(recompute_alive(athlete_id))).first())
    if found is None:
        return None
    if not found[0]:
        # A workout without a file: no positions, ever. Nothing to draw (never pending or missing).
        return WorkoutRoute(activity_id, NO_ROUTE, None, outdated=False)
    if found[1] is None:
        return WorkoutRoute(activity_id, PENDING if found[-1] else MISSING, None, outdated=False)
    values = dict(zip(routes.COLUMNS, found[2:-1], strict=True))
    stored = EngineRoute.from_dict(routes.route_dict(values))  # EngineError (a fixed code) if broken
    return WorkoutRoute(activity_id, ROUTE if stored.has_route else NO_ROUTE, stored,
                        outdated=not routes.is_current(stored.engine_version, stored.settings_version))


# ------------------------------------------------------------------ the heatmap


@dataclass(frozen=True, repr=False)
class HeatmapSegment:
    """One unbroken piece of a workout's overview line (a training one: never a cut). Degrees; longitudes
    are continuous along the workout (past ±180 across the date line)."""

    lat: tuple[float, ...]
    lon: tuple[float, ...]

    def __len__(self) -> int:
        return len(self.lat)

    def __repr__(self) -> str:  # never the points
        return f"HeatmapSegment(points={len(self.lat)})"

    # Written out, not the dataclass's: pytest drills into a generated ``==`` field by field when an
    # assert fails, and would print the points.
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, HeatmapSegment):
            return NotImplemented
        return (self.lat, self.lon) == (other.lat, other.lon)

    def coordinates(self) -> list[list[float]]:
        """The points as GeoJSON wants them: ``[longitude, latitude]`` pairs."""
        return [[lon, lat] for lat, lon in zip(self.lat, self.lon, strict=True)]


@dataclass(frozen=True, repr=False)
class HeatmapLine:
    """One workout on the heatmap: its id (a click opens it), the family its line was made for, and its
    training segments."""

    activity_id: int
    family: str
    segments: tuple[HeatmapSegment, ...]

    @property
    def points(self) -> int:
        return sum(len(segment) for segment in self.segments)

    def __repr__(self) -> str:
        return (f"HeatmapLine(activity_id={self.activity_id!r}, family={self.family!r}, "
                f"segments={len(self.segments)}, points={self.points})")

    # Written out, not the dataclass's: pytest drills into a generated ``==`` field by field when an
    # assert fails, and would print the points.
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, HeatmapLine):
            return NotImplemented
        return ((self.activity_id, self.family, self.segments)
                == (other.activity_id, other.family, other.segments))


@dataclass(frozen=True, repr=False)
class Heatmap:
    lines: tuple[HeatmapLine, ...]  # oldest first
    # A workout of the athlete has no route row yet (it is not here), and a recompute waits or runs: it comes.
    pending: bool
    outdated: bool  # a route row of another engine version or other settings (drawn as it is)
    # A workout of the athlete has no route row, and nothing waits to make it: the next update does.
    missing: bool = False

    @property
    def points(self) -> int:
        return sum(line.points for line in self.lines)

    def __repr__(self) -> str:
        return (f"Heatmap(lines={len(self.lines)}, points={self.points}, pending={self.pending!r}, "
                f"outdated={self.outdated!r}, missing={self.missing!r})")

    # Written out, not the dataclass's: pytest drills into a generated ``==`` field by field when an
    # assert fails, and would print the points.
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Heatmap):
            return NotImplemented
        return ((self.lines, self.pending, self.outdated, self.missing)
                == (other.lines, other.pending, other.outdated, other.missing))


def checked_box(box: Sequence[float]) -> Box:
    """``(south, west, north, east)`` as four finite numbers: south not above north, both within ±90, west
    not above east (east may be past 180: a map that wraps). The message never holds a value."""
    if not isinstance(box, Sequence) or isinstance(box, str) or len(box) != 4:
        raise ValueError("a box is four numbers: south, west, north, east")
    if not all(is_number(value) for value in box):
        raise ValueError("a box is four finite numbers")
    south, west, north, east = (float(value) for value in box)
    if not (-90.0 <= south <= north <= 90.0 and west <= east):
        raise ValueError("a box has south not above north, both within -90 to 90, and west not above east")
    return south, west, north, east


def _turned(value: Any) -> ExpressionWrapper[Any]:
    """``value`` modulo 360, from 0 up to (not including) 360: where a longitude lies on the circle."""
    turns = Value(LON_TURN, output_field=FloatField())
    return ExpressionWrapper(value - turns * Floor(value / turns), output_field=FloatField())


def meeting(rows: QuerySet[ActivityRoute], box: Box) -> QuerySet[ActivityRoute]:
    """The rows whose box meets ``box`` (both checked): their latitudes overlap, and their longitudes overlap
    on the circle (the module's text)."""
    south, west, north, east = box
    rows = rows.filter(north__gte=south, south__lte=north)
    span = east - west
    if span >= LON_TURN:
        return rows  # every longitude
    asked_west = Value(west, output_field=FloatField())
    return rows.alias(
        # Where the box's west side lies along the row's span, and the row's west side along the box's span.
        box_west_along=_turned(asked_west - F("west")),
        row_west_along=_turned(F("west") - asked_west),
    ).filter(Q(box_west_along__lte=F("east") - F("west")) | Q(row_west_along__lte=span))


def _segments(overview: Mapping[str, Any] | None) -> tuple[HeatmapSegment, ...]:
    """The training segments of a stored overview line (``RouteLine.to_dict()``): a cut one is left out."""
    if overview is None:  # the query asks for rows with a line: never here
        return ()
    return tuple(HeatmapSegment(tuple(segment["lat"]), tuple(segment["lon"]))
                 for segment in overview["segments"] if segment["kind"] == KIND_ROUTE)


def _checked_filters(sport: str | None, first: date | None, last: date | None) -> None:
    """A sport family or None, and two local days (either may be None) in the calendar's range, in order."""
    if sport is not None and sport not in FAMILIES:
        raise ValueError("not a sport family")
    for day in (first, last):
        if day is not None and type(day) is not date:
            raise TypeError("a day is a date")
        if day is not None and not RANGE_BOUNDS[0] <= day <= RANGE_BOUNDS[1]:
            raise ValueError(f"a day is from {RANGE_BOUNDS[0]} to {RANGE_BOUNDS[1]}")
    if first is not None and last is not None and first > last:
        raise ValueError("the first day is after the last")


def _outdoor_lines(athlete_id: int, asked: Box, sport: str | None, first: date | None,
                   last: date | None) -> QuerySet[ActivityRoute]:
    """The route rows of the athlete's outdoor workouts with a line, whose box meets ``asked``, of ``sport``
    and started in time to be of the days ``first`` to ``last`` (their local day decides after)."""
    rows = meeting(ActivityRoute.objects.of(athlete_id).filter(indoor=False, overview__isnull=False), asked)
    if sport is not None:
        rows = rows.filter(family=sport)
    return rows.filter(**_starts_between("activity__start_time", first, last))


def heatmap(athlete: Athlete | int, box: Sequence[float], *, sport: str | None = None,
            first: date | None = None, last: date | None = None) -> Heatmap:
    """The overview lines of the athlete's outdoor workouts whose box meets ``box`` (``(south, west, north,
    east)`` in degrees; ``(-90, -180, 90, 180)`` is the whole world), oldest first, without cut segments.
    ``sport``: one family only (the one the line was made for: an override counts). ``first`` and ``last``:
    local days, both included (either may be left out)."""
    athlete_id = _athlete_id(athlete)
    asked = checked_box(box)
    _checked_filters(sport, first, last)
    rows = _outdoor_lines(athlete_id, asked, sport, first, last)
    # The columns by name: never ``detail``.
    found = rows.order_by("activity__start_time", "activity_id").values_list(
        "activity_id", "family", "overview", "activity__start_time", "activity__utc_offset_min")
    home = days.home_zone_of(athlete_id) if first is not None or last is not None else None
    lines = []
    for activity_id, family, overview, start, offset in found:
        if home is not None and not _within(local_day(start, offset, home), first, last):
            continue
        segments = _segments(overview)
        if segments:  # a workout with cut segments only is not on the heatmap
            lines.append(HeatmapLine(activity_id, family, segments))
    if home is None:
        pending, outdated, missing = _flags(athlete_id)
    else:
        pending, outdated, missing = _flags_of_days(athlete_id, first, last, home)
    return Heatmap(tuple(lines), pending, outdated, missing)


WORLD_BOX: Box = (-90.0, -180.0, 90.0, 180.0)
LAST_LINE_BATCH = 5  # a line is read whole, and the newest row nearly always has a training segment


def last_line_day(athlete: Athlete | int) -> date | None:
    """The local day of the newest workout ``heatmap`` draws a line of (None: there is none): the page opens
    on its year. Not the last workout's: after New Year that is often an indoor one, and the map was empty."""
    athlete_id = _athlete_id(athlete)
    rows = (_outdoor_lines(athlete_id, WORLD_BOX, None, None, None)
            .order_by("-activity__start_time", "-activity_id")
            .values_list("overview", "activity__start_time", "activity__utc_offset_min"))
    at = 0
    while found := list(rows[at:at + LAST_LINE_BATCH]):
        for overview, start, offset in found:
            if _segments(overview):
                return local_day(start, offset, days.home_zone_of(athlete_id))
        at += LAST_LINE_BATCH
    return None


def _starts_between(field: str, first: date | None, last: date | None) -> dict[str, datetime]:
    """The filter on a start instant (``field``) that keeps every workout whose local day may be from
    ``first`` to ``last`` (either may be None): their UTC days with ``MARGIN`` to spare; the local day decides
    after."""
    found: dict[str, datetime] = {}
    if first is not None:
        found[f"{field}__gte"] = datetime.combine(first, time.min, tzinfo=UTC) - MARGIN
    if last is not None:
        found[f"{field}__lt"] = datetime.combine(last + timedelta(days=1), time.min, tzinfo=UTC) + MARGIN
    return found


def _within(day: date, first: date | None, last: date | None) -> bool:
    return (first is None or day >= first) and (last is None or day <= last)


def _flags(athlete_id: int) -> tuple[bool, bool, bool]:
    """Whether a workout of the athlete has no route row with a recompute of the athlete waiting or running
    (pending), whether a row is of another engine version or other settings (outdated), and whether a workout
    has no route row with nothing waiting to make it (missing). One query."""
    found = Athlete.objects.filter(pk=athlete_id).values_list(
        Exists(Activity.objects.of(athlete_id).filter(with_file(), route__isnull=True)),
        Exists(ActivityRoute.objects.of(athlete_id).exclude(
            engine_version=ENGINE_VERSION, settings_version=routes.ROUTE_SETTINGS.version())),
        Exists(recompute_alive(athlete_id))).first()
    if found is None:
        return False, False, False  # no such athlete: nothing of theirs is stored
    without_row, outdated, recomputing = (bool(flag) for flag in found)
    return without_row and recomputing, outdated, without_row and not recomputing


def _flags_of_days(athlete_id: int, first: date | None, last: date | None,
                   home: tzinfo) -> tuple[bool, bool, bool]:
    """``_flags`` of the workouts whose local day is from ``first`` to ``last`` only (review of 7c, S4: a line
    missing in another year says nothing about this one), chosen as the lines are: their start with
    ``MARGIN`` to spare, then their local day. One query: each such workout's start, offset, whether it has a
    route row and whether that row is current, and whether a recompute of the athlete waits or runs (the
    same answer on every row)."""
    route_settings = routes.ROUTE_SETTINGS.version()
    found = (Activity.objects.of(athlete_id).filter(with_file(), **_starts_between("start_time", first, last))
             .values_list("start_time", "utc_offset_min", "route__id", "route__engine_version",
                          "route__settings_version", Exists(recompute_alive(athlete_id))))
    without_row = outdated = recomputing = False
    for start, offset, route_id, engine_version, settings_version, alive in found:
        recomputing = bool(alive)
        if not _within(local_day(start, offset, home), first, last):
            continue
        if route_id is None:
            without_row = True
        elif (engine_version, settings_version) != (ENGINE_VERSION, route_settings):
            outdated = True
    return without_row and recomputing, outdated, without_row and not recomputing


# ------------------------------------------------------------------ the heatmap's detailed lines (round 2)


@dataclass(frozen=True, repr=False)
class HeatmapDetail:
    """The detail lines of the workouts that pass through a box, each clipped to it (``clipped``), oldest
    first; ``capped``: a line was left out (the lines read, or the points kept, hit their cap: the newest are
    kept)."""

    lines: tuple[HeatmapLine, ...]
    capped: bool

    @property
    def points(self) -> int:
        return sum(line.points for line in self.lines)

    def __repr__(self) -> str:
        return f"HeatmapDetail(lines={len(self.lines)}, points={self.points}, capped={self.capped!r})"

    # Written out, not the dataclass's: pytest drills into a generated ``==`` field by field when an
    # assert fails, and would print the points.
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, HeatmapDetail):
            return NotImplemented
        return (self.lines, self.capped) == (other.lines, other.capped)


FloatArray = npt.NDArray[np.float64]


def _pieces_meeting(lat: FloatArray, lon: FloatArray, box: Box) -> npt.NDArray[np.bool_]:
    """Which pieces of a line (from each point to the next) meet ``box``: each piece's own box against it, by
    ``meeting``'s rule (latitudes overlap; longitudes overlap on the circle, a box 360 degrees wide is all of
    them)."""
    south, west, north, east = box
    low_lat, high_lat = np.minimum(lat[:-1], lat[1:]), np.maximum(lat[:-1], lat[1:])
    low_lon, high_lon = np.minimum(lon[:-1], lon[1:]), np.maximum(lon[:-1], lon[1:])
    across: npt.NDArray[np.bool_] = (high_lat >= south) & (low_lat <= north)
    span = east - west
    if span >= LON_TURN:
        return across
    box_west_along = np.mod(west - low_lon, LON_TURN) <= high_lon - low_lon
    piece_west_along = np.mod(low_lon - west, LON_TURN) <= span
    found: npt.NDArray[np.bool_] = across & (box_west_along | piece_west_along)
    return found


def clipped(segment: HeatmapSegment, box: Box) -> tuple[HeatmapSegment, ...]:
    """The parts of ``segment`` in ``box``: each run of its pieces that meet the box, with both ends of every
    piece. So every point is a stored one (none is made up at the box's edge), a piece that crosses the box
    with both ends outside is kept, and a line that leaves the box and comes back is two parts. Longitudes
    stay as stored (continuous along the workout); the box may be a turn away."""
    lat = np.asarray(segment.lat, dtype=np.float64)
    lon = np.asarray(segment.lon, dtype=np.float64)
    meets = _pieces_meeting(lat, lon, box)
    if not meets.any():
        return ()
    # Where runs of meeting pieces start and end: a run of pieces i..j holds the points i..j+1.
    edges = np.flatnonzero(np.diff(np.concatenate(([False], meets, [False])).astype(np.int8))).tolist()
    return tuple(HeatmapSegment(tuple(lat[start:end + 1].tolist()), tuple(lon[start:end + 1].tolist()))
                 for start, end in zip(edges[::2], edges[1::2], strict=True))


def _cap(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("a cap is a whole number, 1 or more")
    return value


def heatmap_detail(athlete: Athlete | int, box: Sequence[float], *, sport: str | None = None,
                   first: date | None = None, last: date | None = None, max_lines: int = 1000,
                   max_points: int = 80_000) -> HeatmapDetail:
    """The detail (3 m) lines of the athlete's outdoor workouts whose box meets ``box``, without cut segments,
    each clipped to ``box`` (``clipped``), the newest first: at most ``max_lines`` lines are read, and a line
    whose points would take the answer past ``max_points`` ends it (the older ones left out, as the overview's
    cap does). Oldest first. ``sport``, ``first`` and ``last`` as ``heatmap``'s.

    One query reads the lines: the box filter on the stored box first, newest first, ``max_lines`` + 1 rows at
    most (so a detail line is loaded only for a workout whose box meets ``box``, and never more of them than
    the cap reads). Each line comes as text and is parsed only when it is reached: the caps end the parsing
    too."""
    athlete_id = _athlete_id(athlete)
    asked = checked_box(box)
    _checked_filters(sport, first, last)
    most_lines, most_points = _cap(max_lines), _cap(max_points)
    rows = _outdoor_lines(athlete_id, asked, sport, first, last)
    # The detail column as it comes (the driver gives jsonb as text), read as text: parsed below one line at a
    # time, so the rows past a cap cost no parsing. Not a cast in SQL: the database would make the text of
    # every meeting row before it sorts and limits them (measured: twice the time at home over ten years).
    found = list(rows.annotate(detail_text=ExpressionWrapper(F("detail"), output_field=TextField()))
                 .order_by("-activity__start_time", "-activity_id")
                 .values_list("activity_id", "family", "detail_text", "activity__start_time",
                              "activity__utc_offset_min")[:most_lines + 1])
    home = days.home_zone_of(athlete_id) if first is not None or last is not None else None
    capped = len(found) > most_lines
    lines: list[HeatmapLine] = []
    points = 0
    for activity_id, family, text, start, offset in found[:most_lines]:
        if home is not None and not _within(local_day(start, offset, home), first, last):
            continue
        segments = tuple(part for segment in _segments(json.loads(text)) for part in clipped(segment, asked))
        if not segments:  # the box meets the workout's box, not its training line
            continue
        line = HeatmapLine(activity_id, family, segments)
        if points + line.points > most_points:
            capped = True
            break
        lines.append(line)
        points += line.points
    lines.reverse()
    return HeatmapDetail(tuple(lines), capped)


# ------------------------------------------------------------------ one workout's chart


@dataclass(frozen=True)
class WorkoutChart:
    """One workout's thinned streams: the engine's ``ActivityChart`` (prints as counts), or None when its
    streams can't be read (``problem``: a fixed code, such as ``streams_missing`` after a restore of the
    database alone; the next version recompute reads the raw file again), or when it is a workout without a
    file (``problem`` empty: it has no streams, and that is no problem)."""

    activity_id: int
    chart: ActivityChart | None
    problem: str  # "" or a fixed code


FIRST_S = "first_s"
LAST_S = "last_s"


class WindowRefused(ValueError):
    """A chart window the workout doesn't have: it holds no second (``last_s`` not after ``first_s``), it
    starts at or after the workout's end (``first_s``), or it ends after it (``last_s``). ``field`` names the
    bound at fault, as the API's query calls it; the text never holds a value."""

    def __init__(self, field: str) -> None:
        self.field = field
        super().__init__(f"the window's {field} is outside the workout")


def _edit_of(activity: Activity) -> ActivityEdit | None:
    try:
        edit = activity.edit
    except ObjectDoesNotExist:
        return None
    return edit if isinstance(edit, ActivityEdit) else None


def chart(athlete: Athlete | int, activity_id: int, *, max_points: int = DEFAULT_MAX_POINTS,
          first_s: int = 0, last_s: int | None = None) -> WorkoutChart | None:
    """The engine's ``chart_of`` on one workout's stored streams: at most ``max_points`` buckets per channel,
    of the grid's seconds from ``first_s`` up to (not including) ``last_s`` (the end when None: a page that
    zooms in asks again with a window). A window must hold a second of the workout: ``WindowRefused`` names
    the bound at fault (``first_s`` at or after its end, ``last_s`` not after ``first_s`` or after its end).
    None when the athlete has no such workout. Worked out as its rows are (``processing.worked_out_as``: the
    sport override counts). One query, then the streams file."""
    athlete_id = _athlete_id(athlete)
    activity_id = _activity_id(activity_id)
    if type(max_points) is not int or max_points < 1:
        raise ValueError("max_points is a whole number of at least 1")
    if type(first_s) is not int or first_s < 0 or (last_s is not None and type(last_s) is not int):
        raise ValueError("a window is whole seconds from 0")
    if last_s is not None and last_s <= first_s:
        raise WindowRefused(LAST_S)  # it holds no second
    # The workout's primary file: the one its streams came from (the merge, part 4a: a workout can have the
    # same recording from two sources).
    source = (ActivitySource.objects.of(athlete_id).filter(activity_id=activity_id, primary=True)
              .select_related("activity", "activity__edit", "raw_file").first())
    if source is None:
        # A workout without a file has no streams: no chart, and that is no problem (never an error). No such
        # workout: None.
        if Activity.objects.of(athlete_id).filter(pk=activity_id, has_file=False).exists():
            return WorkoutChart(activity_id, None, "")
        return None
    activity = source.activity
    try:
        stored = streams.read(activity.streams_path)
    except files.StorageError as exc:
        return WorkoutChart(activity_id, None, exc.code)
    if first_s >= len(stored):
        raise WindowRefused(FIRST_S)  # it starts at or after the workout's end: no second of it
    if last_s is not None and last_s > len(stored):
        raise WindowRefused(LAST_S)  # it ends after the workout
    last = len(stored) if last_s is None else last_s
    rebuilt = processing.rebuilt(activity, source.raw_file, stored)
    engine = processing.worked_out_as(rebuilt, _edit_of(activity))
    found = chart_of(engine, ChartSettings(max_points=max_points), prepared=prepare_activity(engine),
                     first_s=first_s, last_s=last)
    return WorkoutChart(activity_id, found, "")
