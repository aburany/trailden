"""The route line of one workout: what a map and a heatmap draw.

``route_of(activity)`` reads the 1 Hz positions and gives an ``ActivityRoute``: the line as **segments**,
each simplified twice (``detail`` for a map at street level, ``overview`` for a heatmap of every route), with
the bounding box. It is the one result of the engine that holds positions.

**Privacy.** A position never goes into an error, a log line, a report or a test failure message. The
results here print as counts only (``repr``), every failure leaves as an ``EngineError`` with a fixed code,
and ``to_dict()`` is the one door a position leaves through: its output goes to the database and to the
page, never to a log. Compare two routes as ``same = a == b`` and then ``assert same``: pytest explains a
failed ``assert a == b`` field by field, with the values.

**Segments, not one line.** The line is made of links between seconds that have a position. Two such seconds
are linked when nothing says the line was broken between them:

- **a pause** (the timer stopped at any second between them): no link. Where I went with the watch stopped is
  not known.
- **a gap** (no usable position for more than ``max_gap_s``, 30 s, and the two ends more than ``max_gap_m``,
  100 m, apart): no link. A hole of up to 30 s is missing data and is bridged, as the 1 Hz grid itself does.
  A longer one is bridged only when it is narrow: a watch that writes nothing while I stand still, or an
  open-water swim with one fix a minute, would otherwise fall into pieces, and a straight line that short
  hides little.
- **a jump**: a point is kept only when it can be reached from the last kept point at the sport's top speed
  (step 5a's ``PLAUSIBLE_TOP_SPEED_MPS``) in the seconds between them. A point that cannot is left out, like
  a missing one, and the line goes on to the next point that can. When no point can be reached for
  ``max_gap_s``, the line ends there and a new one starts at the first point that was left out (the GPS had
  moved for good). The cleaner checks the *distance* channel, which with a foot pod or a wheel sensor never
  sees a GPS jump, so the same limit is applied to the positions here.
- **a cut stretch** (a car, a lift: timer running, not training time): its links make segments of their own,
  ``kind == "cut"``, which share their end points with the training segments around them. A map can draw
  them dimmed; a heatmap leaves them out. With ``keep_cut`` off they are not made at all. Inside a cut the
  jump limit is the table's highest (70 m/s): a car is not a jump.

A segment is at least two seconds with a position; a single point between two breaks is dropped.

**Simplified** with Douglas-Peucker (``simplify``), each segment on its own flat projection in metres, so
every point left out is within the tolerance of the drawn line, and the first and last point of a segment
are always kept. Every kept point is a recorded one, rounded to ``DECIMALS`` (6: 0.11 m).

**±180°.** Longitudes are continuous along the workout: each kept point is within 180° of the one before it,
so a line that crosses the date line carries on past 180° (or below -180°) instead of jumping across the
map. The bounding box is in the same numbers: its east side can be above 180°.

**No position at all** (indoors, a pool, a file without GPS) is "no route": both lines are None. That is a
result, not an error.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

import numpy as np

from trailden_engine.display.simplify import IntArray, simplify
from trailden_engine.errors import Stage
from trailden_engine.geo import EARTH_RADIUS_M, haversine_steps
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.grade import PLAUSIBLE_TOP_SPEED_MPS, top_speed_for
from trailden_engine.load.prepare import PreparedActivity, prepare_activity
from trailden_engine.load.serial import (
    expect,
    guard,
    guard_from_dict,
    is_bool_array,
    is_count_dict,
    is_float_array,
    is_number,
    is_whole,
    req_bool,
    req_float,
    req_int,
    req_str,
)
from trailden_engine.model import Activity, BoolArray, FloatArray
from trailden_engine.records.efforts import versioned
from trailden_engine.resample import MAX_INTERP_GAP_S
from trailden_engine.version import ENGINE_VERSION

KIND_ROUTE = "route"  # a stretch of training
KIND_CUT = "cut"  # a stretch the cleaning cut out of the training time: a car, a lift
KINDS: tuple[str, ...] = (KIND_ROUTE, KIND_CUT)

DECIMALS = 6  # of a degree: 0.11 m of latitude. Well under the tolerance and any GPS, above a file's own step
SETTINGS_NAME = "route-line"

# Measured on the public samples (README, "The route line"): the points halve from 1 m to 3 m and the line
# stays inside what a GPS itself wobbles; at 25 m a heatmap of years of routes is a quarter of that again.
DEFAULT_DETAIL_M = 3.0
DEFAULT_OVERVIEW_M = 25.0
DEFAULT_DETAIL_POINTS = 20_000
DEFAULT_OVERVIEW_POINTS = 2_000
# A guess: what a run covers in the 30 seconds the grid itself fills in. A hole that narrow is bridged however
# long it lasted.
DEFAULT_GAP_M = 100.0
MAX_TOLERANCE_M = math.pi * EARTH_RADIUS_M  # half way round the Earth: nothing is further from anything

# The fastest anything recorded goes: the limit for a jump inside a cut stretch (a car is not a jump).
CUT_TOP_SPEED_MPS = max(PLAUSIBLE_TOP_SPEED_MPS.values())

COUNT_POSITIONS = "positions"  # seconds that have a usable position
COUNT_IMPOSSIBLE = "impossible"  # seconds whose position is no place on Earth, or (0, 0)
COUNT_JUMPED = "jumped"  # positions left out because they could not be reached (a stray GPS point)
COUNT_SINGLE = "single"  # positions left out because they stood alone between two breaks
COUNT_OVER_LIMIT = "over_limit"  # 1: more segments than a line may hold points, so there is no line


@dataclass(frozen=True)
class RouteSettings:
    """How a route line is made. Changing one changes ``version()``."""

    detail_m: float = DEFAULT_DETAIL_M  # the tolerance of the line for a map at street level, in metres
    overview_m: float = DEFAULT_OVERVIEW_M  # the tolerance of the line for a heatmap
    max_gap_s: int = int(MAX_INTERP_GAP_S)  # a hole in the positions longer than this breaks the line ...
    max_gap_m: float = DEFAULT_GAP_M  # ... unless its two ends are no further apart than this
    keep_cut: bool = True  # make segments for the stretches cut out of the training time (a car, a lift)
    detail_points: int = DEFAULT_DETAIL_POINTS  # a line never holds more points: the tolerance is doubled
    overview_points: int = DEFAULT_OVERVIEW_POINTS

    def __post_init__(self) -> None:
        expect(is_number(self.detail_m) and self.detail_m >= 0 and is_number(self.overview_m)
               and self.overview_m >= 0 and is_whole(self.max_gap_s) and self.max_gap_s >= 1
               and is_number(self.max_gap_m) and self.max_gap_m >= 0
               and isinstance(self.keep_cut, bool) and is_whole(self.detail_points)
               and self.detail_points >= 2 and is_whole(self.overview_points)
               and self.overview_points >= 2, Stage.ROUTE)

    def to_dict(self) -> dict[str, Any]:
        return {"detail_m": float(self.detail_m), "overview_m": float(self.overview_m),
                "max_gap_s": int(self.max_gap_s), "max_gap_m": float(self.max_gap_m),
                "keep_cut": bool(self.keep_cut),
                "detail_points": int(self.detail_points), "overview_points": int(self.overview_points)}

    @staticmethod
    @guard_from_dict(Stage.ROUTE)
    def from_dict(data: Mapping[str, Any]) -> RouteSettings:
        return RouteSettings(
            detail_m=req_float(data["detail_m"]), overview_m=req_float(data["overview_m"]),
            max_gap_s=req_int(data["max_gap_s"]), max_gap_m=req_float(data["max_gap_m"]),
            keep_cut=req_bool(data["keep_cut"]),
            detail_points=req_int(data["detail_points"]), overview_points=req_int(data["overview_points"]))

    def version(self) -> str:
        """What every route stores: the engine's version and a short hash of these settings (and of the
        precision, which is not a setting)."""
        return versioned({"model": SETTINGS_NAME, "decimals": DECIMALS, **self.to_dict()}, Stage.ROUTE)


def _is_degrees(values: object, most: float) -> bool:
    return (isinstance(values, tuple) and all(is_number(v) and abs(v) <= most for v in values))


@dataclass(frozen=True, repr=False)
class RouteSegment:
    """One unbroken piece of the line. ``lat`` and ``lon`` are degrees, one entry per kept point; ``seconds``
    says when each point was recorded, in seconds after the first second of the activity's grid (the detail
    line has it, so a chart can show where I was; the overview has None)."""

    kind: str  # KIND_ROUTE or KIND_CUT
    lat: tuple[float, ...]
    lon: tuple[float, ...]  # continuous along the workout: can be outside -180..180 past the date line
    seconds: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        count = len(self.lat) if isinstance(self.lat, tuple) else -1
        expect(self.kind in KINDS and count >= 2 and _is_degrees(self.lat, 90.0)
               and _is_degrees(self.lon, math.inf) and len(self.lon) == count, Stage.ROUTE)
        if self.seconds is not None:
            expect(isinstance(self.seconds, tuple) and len(self.seconds) == count
                   and all(is_whole(s) and s >= 0 for s in self.seconds)
                   and all(a < b for a, b in pairwise(self.seconds)), Stage.ROUTE)

    def __len__(self) -> int:
        return len(self.lat)

    def __repr__(self) -> str:  # never the points: this may end up in a log or a failed test
        return f"RouteSegment(kind={self.kind!r}, points={len(self.lat)})"

    def coordinates(self) -> list[list[float]]:
        """The points as GeoJSON wants them: ``[longitude, latitude]`` pairs."""
        return [[lon, lat] for lat, lon in zip(self.lat, self.lon, strict=True)]

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "lat": [float(v) for v in self.lat],
                               "lon": [float(v) for v in self.lon]}
        if self.seconds is not None:
            out["t"] = [int(s) for s in self.seconds]
        return out

    @staticmethod
    def _from(data: Mapping[str, Any]) -> RouteSegment:
        seconds = data.get("t")
        return RouteSegment(
            kind=req_str(data["kind"]), lat=tuple(req_float(v) for v in data["lat"]),
            lon=tuple(req_float(v) for v in data["lon"]),
            seconds=None if seconds is None else tuple(req_int(s) for s in seconds))


@dataclass(frozen=True, repr=False)
class RouteLine:
    """The route at one tolerance: its segments in the order of time."""

    tolerance_m: float  # what it was simplified with: the setting, or more when the line was too long
    segments: tuple[RouteSegment, ...]

    def __post_init__(self) -> None:
        expect(is_number(self.tolerance_m) and self.tolerance_m >= 0 and isinstance(self.segments, tuple)
               and len(self.segments) >= 1 and all(isinstance(s, RouteSegment) for s in self.segments),
               Stage.ROUTE)

    @property
    def points(self) -> int:
        return sum(len(segment) for segment in self.segments)

    def __repr__(self) -> str:
        return (f"RouteLine(tolerance_m={self.tolerance_m!r}, segments={len(self.segments)}, "
                f"points={self.points})")

    def to_dict(self) -> dict[str, Any]:
        return {"tolerance_m": float(self.tolerance_m), "segments": [s.to_dict() for s in self.segments]}

    @staticmethod
    @guard_from_dict(Stage.ROUTE)
    def from_dict(data: Mapping[str, Any]) -> RouteLine:
        """One stored line alone (``ActivityRoute.from_dict`` reads the whole route)."""
        return RouteLine._from(data)

    @staticmethod
    def _from(data: Mapping[str, Any]) -> RouteLine:
        return RouteLine(tolerance_m=req_float(data["tolerance_m"]),
                         segments=tuple(RouteSegment._from(raw) for raw in data["segments"]))


@dataclass(frozen=True, repr=False)
class ActivityRoute:
    """The route of one activity. Stored per activity; ``detail`` and ``overview`` are None when it has no
    route (no position at all, or nothing that makes a line).

    ``bbox`` is (south, west, north, east) in degrees, of the training segments (of the cut ones only when
    there is nothing else), measured on every point before simplifying. West is never above east; east can be
    above 180° (see the module text)."""

    family: str
    indoor: bool  # a virtual ride or a treadmill with positions: a heatmap leaves it out
    seconds: int  # the length of the activity's 1 Hz grid
    detail: RouteLine | None
    overview: RouteLine | None
    bbox: tuple[float, float, float, float] | None
    counts: dict[str, int] = field(default_factory=dict)  # whole numbers by fixed name (``COUNT_*``)
    engine_version: str = ENGINE_VERSION
    settings_version: str = ""  # ``RouteSettings.version()`` of the settings it was made with

    def __post_init__(self) -> None:
        box = self.bbox
        expect(isinstance(self.family, str) and self.family in FAMILIES and isinstance(self.indoor, bool)
               and is_whole(self.seconds) and self.seconds >= 0
               and (self.detail is None or isinstance(self.detail, RouteLine))
               and (self.overview is None or isinstance(self.overview, RouteLine))
               and (self.detail is None) == (self.overview is None) == (box is None)
               and is_count_dict(self.counts) and isinstance(self.engine_version, str)
               and isinstance(self.settings_version, str), Stage.ROUTE)
        if box is not None:
            expect(isinstance(box, tuple) and len(box) == 4 and all(is_number(v) for v in box)
                   and -90.0 <= box[0] <= box[2] <= 90.0 and box[1] <= box[3], Stage.ROUTE)

    @property
    def has_route(self) -> bool:
        return self.detail is not None

    def __repr__(self) -> str:
        return (f"ActivityRoute(family={self.family!r}, indoor={self.indoor!r}, seconds={self.seconds!r}, "
                f"detail={self.detail!r}, overview={self.overview!r}, "
                f"bbox={'None' if self.bbox is None else 'set'}, counts={self.counts!r})")

    def to_dict(self) -> dict[str, Any]:
        """Strict JSON, and the one place the positions leave the engine: for the database and the page."""
        return {
            "family": self.family,
            "indoor": bool(self.indoor),
            "seconds": int(self.seconds),
            "detail": None if self.detail is None else self.detail.to_dict(),
            "overview": None if self.overview is None else self.overview.to_dict(),
            "bbox": None if self.bbox is None else [float(v) for v in self.bbox],
            "counts": {name: int(count) for name, count in sorted(self.counts.items())},
            "engine_version": self.engine_version,
            "settings_version": self.settings_version,
        }

    @staticmethod
    @guard_from_dict(Stage.ROUTE)
    def from_dict(data: Mapping[str, Any]) -> ActivityRoute:
        detail, overview, box = data["detail"], data["overview"], data["bbox"]
        return ActivityRoute(
            family=req_str(data["family"]),
            indoor=req_bool(data["indoor"]),
            seconds=req_int(data["seconds"]),
            detail=None if detail is None else RouteLine._from(detail),
            overview=None if overview is None else RouteLine._from(overview),
            bbox=None if box is None else _box(box),
            counts={req_str(name): req_int(count) for name, count in data["counts"].items()},
            engine_version=req_str(data["engine_version"]),
            settings_version=req_str(data["settings_version"]),
        )


def _box(raw: object) -> tuple[float, float, float, float]:
    if not isinstance(raw, list) or len(raw) != 4:
        raise TypeError("four numbers expected")
    return req_float(raw[0]), req_float(raw[1]), req_float(raw[2]), req_float(raw[3])


# ---------------------------------------------------------------- the maths


def _metres(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> float:
    """The distance between two places (``geo.haversine_steps`` for one pair). The longitudes may be a whole
    turn apart: either side of the date line is next door."""
    phi_a, phi_b = math.radians(lat_a), math.radians(lat_b)
    half_lat = math.sin((phi_b - phi_a) / 2.0)
    half_lon = math.sin(math.radians(lon_b - lon_a) / 2.0)
    a = half_lat * half_lat + math.cos(phi_a) * math.cos(phi_b) * half_lon * half_lon
    return 2.0 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, max(0.0, a))))


@dataclass(frozen=True)
class Pieces:
    """What the walk along the positions found: the unbroken pieces of the line, each as the indices of its
    points (indices into the grid's seconds that have a position), and how many points were left out."""

    pieces: tuple[tuple[str, IntArray], ...]
    jumped: int
    single: int


def pieces_of(lat: FloatArray, lon: FloatArray, second: IntArray, paused_before: IntArray,
              cut_before: IntArray, top_speed: float, max_gap_s: int, max_gap_m: float,
              keep_cut: bool) -> Pieces:
    """Walk along the positions and link them into pieces (the module text has the rules).

    ``lat``, ``lon`` and ``second`` describe the seconds that have a position, in the order of time.
    ``paused_before[s]`` is how many seconds before grid second ``s`` the timer was stopped, and
    ``cut_before[s]`` how many were cut, so a difference of two of them says whether there is a pause, or a
    cut second, between two points.

    Most links join two neighbours that are plainly reachable; those are found for the whole line at once,
    and the walk runs along them a stretch at a time. Only around a point that is left out is a link worked
    out on its own."""
    m = int(second.shape[0])
    if m == 0:
        return Pieces((), 0, 0)
    limits = (float(top_speed), max(float(top_speed), CUT_TOP_SPEED_MPS))
    # Every link between two neighbours: 0 not plain, 1 a training link, 2 a cut link.
    gap = np.diff(second)
    paused = np.diff(paused_before[second]) > 0
    cut = np.diff(cut_before[second]) > 0
    hard = paused | cut if not keep_cut else paused
    metres = haversine_steps(lat, lon) if m > 1 else np.zeros(0)
    fast = metres > np.where(cut, limits[1], limits[0]) * gap
    wide = (gap > max_gap_s) & (metres > max_gap_m)
    label = np.where(hard | wide | fast, 0, np.where(cut, 2, 1))
    # Where a stretch of equal labels ends: the first link after ``k`` whose label differs.
    turn = np.flatnonzero(label[1:] != label[:-1]) + 1 if m > 2 else np.zeros(0, dtype=np.int64)

    lat_list, lon_list, sec_list = lat.tolist(), lon.tolist(), second.tolist()
    label_list = label.tolist()
    paused_list, cut_list = paused_before[second].tolist(), cut_before[second].tolist()
    kinds = (KIND_ROUTE, KIND_CUT)

    found: list[tuple[str, IntArray]] = []
    in_piece = np.zeros(m, dtype=bool)
    was_left = np.zeros(m, dtype=bool)

    def close(kind: int, points: list[int]) -> None:
        if len(points) >= 2:
            index: IntArray = np.asarray(points, dtype=np.int64)
            found.append((kinds[kind], index))
            in_piece[index] = True

    start = 0
    while start < m:
        last, kind, points, following, first_left = start, -1, [start], m, -1
        q = start + 1
        while q < m:
            if q == last + 1 and label_list[last]:
                # In step: run to the end of this stretch of plain links of one kind.
                here = label_list[last] - 1
                at = int(np.searchsorted(turn, last, side="right"))
                end = int(turn[at]) if at < turn.shape[0] else m - 1
                if kind not in (-1, here):
                    close(kind, points)
                    points = [last]
                kind = here
                points.extend(range(last + 1, end + 1))
                last, first_left, q = end, -1, end + 1
                continue
            seconds = sec_list[q] - sec_list[last]
            here = 1 if cut_list[q] > cut_list[last] else 0
            if paused_list[q] > paused_list[last] or (here and not keep_cut):
                following = q  # a hard break: whatever was left out before it stays out
                break
            apart = _metres(lat_list[last], lon_list[last], lat_list[q], lon_list[q])
            reachable = apart <= limits[here] * seconds
            if seconds > max_gap_s and not (reachable and apart <= max_gap_m):
                following = first_left if first_left >= 0 else q
                break
            if not reachable:
                if first_left < 0:
                    first_left = q
                was_left[q] = True
                q += 1
                continue
            if kind not in (-1, here):
                close(kind, points)
                points = [last]
            kind = here
            points.append(q)
            last, first_left, q = q, -1, q + 1
        close(kind, points)
        start = following
    out = ~in_piece
    return Pieces(tuple(found), int((out & was_left).sum()), int((out & ~was_left).sum()))


def _flat(lat: FloatArray, lon: FloatArray) -> tuple[FloatArray, FloatArray]:
    """One piece of the line in metres on a flat sheet: east and north of its own middle. Good to a few
    parts in a thousand for a piece that spans a degree of latitude, which a tolerance does not notice."""
    middle = math.radians((float(lat.min()) + float(lat.max())) / 2.0)
    x: FloatArray = EARTH_RADIUS_M * math.cos(middle) * np.radians(lon - lon[0])
    y: FloatArray = EARTH_RADIUS_M * np.radians(lat - lat[0])
    return x, y


def _line(pieces: list[tuple[str, FloatArray, FloatArray, IntArray, FloatArray, FloatArray]],
          tolerance: float, most: int, timed: bool) -> RouteLine | None:
    """The pieces simplified with one tolerance. A line that would hold more than ``most`` points is made
    again with twice the tolerance, until it fits (None: it has more pieces than it may hold points)."""
    if not pieces or 2 * len(pieces) > most:
        return None
    step = float(tolerance)
    while True:
        segments: list[RouteSegment] = []
        room = most
        for at, (kind, lat, lon, second, x, y) in enumerate(pieces):
            # Leave room for the two ends of every piece still to come.
            kept = simplify(x, y, step, limit=room - 2 * (len(pieces) - at - 1))
            if kept is None:
                break
            room -= int(kept.shape[0])
            segments.append(RouteSegment(
                kind=kind,
                lat=tuple((np.round(lat[kept], DECIMALS) + 0.0).tolist()),  # + 0.0: never a "-0.0"
                lon=tuple((np.round(lon[kept], DECIMALS) + 0.0).tolist()),
                seconds=tuple(second[kept].tolist()) if timed else None))
        else:
            return RouteLine(step, tuple(segments))
        if step >= MAX_TOLERANCE_M:  # further than anything is from anything: there is no such line
            return None
        step = min(max(step * 2.0, 1.0), MAX_TOLERANCE_M)  # from 0 the next try is 1 m


@guard(Stage.ROUTE)
def route_of(
    activity: Activity,
    settings: RouteSettings | None = None,
    *,
    prepared: PreparedActivity | None = None,
) -> ActivityRoute:
    """The route line of one activity (see the module text).

    ``prepared`` is the activity's own, when the caller has made it already; it is made here when not given.
    Only the 1 Hz streams are read, so an activity rebuilt from its stored streams gives the same line.
    Never changes the activity."""
    expect(isinstance(activity, Activity) and (settings is None or isinstance(settings, RouteSettings))
           and (prepared is None or isinstance(prepared, PreparedActivity)), Stage.ROUTE)
    s = settings or RouteSettings()
    ready = prepared if prepared is not None else prepare_activity(activity)
    timer: BoolArray = activity.streams.active
    n = int(timer.shape[0]) if is_bool_array(timer) else -1
    expect(n >= 0 and is_bool_array(ready.active, n) and ready.family == activity.sport_family
           and ready.start_epoch == activity.streams.start_epoch, Stage.ROUTE)
    counts: dict[str, int] = {}

    def nothing() -> ActivityRoute:
        return ActivityRoute(family=ready.family, indoor=bool(ready.indoor), seconds=n, detail=None,
                             overview=None, bbox=None, counts=dict(sorted(counts.items())),
                             engine_version=ENGINE_VERSION, settings_version=s.version())

    lat_all, lon_all = activity.streams.channels.get("lat"), activity.streams.channels.get("lon")
    if lat_all is None or lon_all is None or n == 0:
        return nothing()
    expect(is_float_array(lat_all, n) and is_float_array(lon_all, n), Stage.ROUTE)
    with np.errstate(invalid="ignore"):
        known = timer & np.isfinite(lat_all) & np.isfinite(lon_all)
        possible = ((np.abs(lat_all) <= 90.0) & (np.abs(lon_all) <= 180.0)
                    & ~((lat_all == 0.0) & (lon_all == 0.0)))
    impossible = int((known & ~possible).sum())
    if impossible:
        counts[COUNT_IMPOSSIBLE] = impossible
    second: IntArray = np.flatnonzero(known & possible).astype(np.int64)
    counts[COUNT_POSITIONS] = int(second.shape[0])
    if second.shape[0] == 0:
        return nothing()
    lat = lat_all[second].astype(np.float64)
    lon = lon_all[second].astype(np.float64)

    stopped = np.concatenate(([0], np.cumsum(~timer))).astype(np.int64)
    cut = np.concatenate(([0], np.cumsum(timer & ~ready.active))).astype(np.int64)
    walked = pieces_of(lat, lon, second, stopped, cut, top_speed_for(ready.family), int(s.max_gap_s),
                       float(s.max_gap_m), bool(s.keep_cut))
    for name, count in ((COUNT_JUMPED, walked.jumped), (COUNT_SINGLE, walked.single)):
        if count:
            counts[name] = count
    if not walked.pieces:
        return nothing()

    # Longitudes continuous along the kept points, in the order of time, across every piece.
    used = np.unique(np.concatenate([index for _, index in walked.pieces]))
    turn = (np.diff(lon[used]) + 180.0) % 360.0 - 180.0
    along = np.full(lon.shape[0], np.nan)
    along[used] = lon[used[0]] + np.concatenate(([0.0], np.cumsum(turn)))

    pieces = []
    for kind, index in walked.pieces:
        x, y = _flat(lat[index], along[index])
        pieces.append((kind, lat[index], along[index], second[index], x, y))
    detail = _line(pieces, float(s.detail_m), int(s.detail_points), timed=True)
    overview = _line(pieces, float(s.overview_m), int(s.overview_points), timed=False)
    if detail is None or overview is None:
        counts[COUNT_OVER_LIMIT] = 1
        return nothing()

    training = [piece for piece in pieces if piece[0] == KIND_ROUTE] or pieces
    south = min(float(piece[1].min()) for piece in training)
    north = max(float(piece[1].max()) for piece in training)
    west = min(float(piece[2].min()) for piece in training)
    east = max(float(piece[2].max()) for piece in training)
    return ActivityRoute(
        family=ready.family,
        indoor=bool(ready.indoor),
        seconds=n,
        detail=detail,
        overview=overview,
        bbox=(round(south, DECIMALS) + 0.0, round(west, DECIMALS) + 0.0, round(north, DECIMALS) + 0.0,
              round(east, DECIMALS) + 0.0),
        counts=dict(sorted(counts.items())),
        engine_version=ENGINE_VERSION,
        settings_version=s.version(),
    )


__all__ = [
    "COUNT_IMPOSSIBLE", "COUNT_JUMPED", "COUNT_OVER_LIMIT", "COUNT_POSITIONS", "COUNT_SINGLE",
    "CUT_TOP_SPEED_MPS", "DECIMALS", "DEFAULT_DETAIL_M", "DEFAULT_DETAIL_POINTS", "DEFAULT_GAP_M",
    "DEFAULT_OVERVIEW_M", "DEFAULT_OVERVIEW_POINTS", "KINDS", "KIND_CUT", "KIND_ROUTE", "ActivityRoute",
    "Pieces", "RouteLine", "RouteSegment", "RouteSettings", "pieces_of", "route_of",
]
