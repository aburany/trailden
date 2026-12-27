"""Build made-up workout files from a short description.

A ``Scenario`` is a list of legs (steady movement) and pauses (timer stopped, no movement). The builder
walks it second by second and writes the same workout as FIT, GPX or TCX, so tests can compare formats
and check the engine against answers worked out by hand.

By default the route runs due north from ``origin``: along a meridian the great-circle distance is exactly
radius x latitude change, so a leg of ``speed x duration`` metres moves the latitude by that much.
Points are placed with the engine's own Earth radius; the expected distances in the tests are plain
``speed x duration`` sums.

**A course, on request.** ``Scenario.course`` (None by default, and then nothing above changes) lays the
same points out along a shape: a loop that comes back to the start (``loop``), or an out-and-back that turns
at half the distance and comes back the same way (``out_and_back``). The shape is scaled to the workout's
distance, and a point ``d`` metres into the workout is ``d`` metres along the scaled shape, so the distance
the file records is still ``speed x duration``; the distance between the points is that within a fraction
of a per cent (a curve's chords are a little shorter than its arc). The made-up athlete uses it.

**A pool swim, on request** (FIT only; off by default, and then nothing above changes). ``Scenario.lengths``
writes a ``length`` message per part, as a pool watch does: a leg that moves (speed above 0) is an active
length, a leg that stands still an idle one (a rest at the wall, the timer running), and a pause (the timer
stopped) writes none; each length's start, end and times are its leg's, and the session gets its count of
lengths and of active ones. So each leg is one length (``pool_lengths`` makes such legs). ``pool_length_m``
writes the pool's length into the session, in metres, with ``pool_length_unit`` (``metric``, or ``statute``
for a pool in yards: 25 yd is 22.86 m). ``device_distance`` False gives a pool swim whose records carry no
distance, ``device_speed`` False one whose records carry no speed either (as most real pool files).

**As a real watch writes them**, on request (each off by default, and then the bytes are as before). Seen in
a real Garmin file (``trailden_engine.pool``): a length's ``start_time`` is in whole seconds, its times in
milliseconds, and its ``timestamp`` some seconds after its end.

- ``length_times_s``: the real time of each length, one per leg that writes one, with fractions (19.563). The
  lengths then follow each other on those times, each ``start_time`` is the nearest whole second, and its
  elapsed and timer time are the real time. After a pause the next length starts on the leg's own second. The
  records still follow the legs' whole seconds.
- ``length_stamp_late_s``: every length's ``timestamp`` is that many seconds after its end.
- ``lengths_without``: fields left out of every length message (``start_time``, ``total_elapsed_time``,
  ``total_timer_time``, ``timestamp``): a file that lacks a time.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from xml.sax.saxutils import escape

from garmin_fit_sdk import Encoder, Profile

from trailden_engine.geo import EARTH_RADIUS_M

_DEG_TO_SEMICIRCLE = 2**31 / 180.0
FIT_EPOCH_S = 631_065_600  # 1989-12-31 00:00: where FIT times count from
# The name a GPX track gets when a scenario has no title of its own (TCX then gets no <Notes>).
DEFAULT_TITLE = "made-up"


@dataclass(frozen=True)
class Leg:
    duration_s: int
    speed_mps: float = 0.0
    heart_rate: int | None = None
    power: int | None = None
    cadence: int | None = None
    climb_m: float = 0.0  # altitude change over the leg, spread evenly


@dataclass(frozen=True)
class Pause:
    duration_s: int


LOOP = "loop"
OUT_AND_BACK = "out_and_back"


@dataclass(frozen=True)
class Course:
    """A shape for the route (the module's text). ``points`` are metres east and north of the origin, the
    first one (0, 0); only the shape counts, the size is the workout's. A loop goes from the last point back
    to the first and is walked ``laps`` times; an out-and-back goes to the last point and back."""

    kind: str
    points: tuple[tuple[float, float], ...]
    laps: int = 1

    def __post_init__(self) -> None:
        if self.kind not in (LOOP, OUT_AND_BACK):
            raise ValueError("a course is a loop or an out-and-back")
        if len(self.points) < 2 or self.points[0] != (0.0, 0.0):
            raise ValueError("a course has two points at least and starts at (0, 0)")
        if not isinstance(self.laps, int) or self.laps < 1 or (self.kind == OUT_AND_BACK and self.laps != 1):
            raise ValueError("a loop is walked once or more; an out-and-back once")


def _turned(points: list[tuple[float, float]], heading_deg: float) -> tuple[tuple[float, float], ...]:
    """The points turned so that their x axis points along the compass heading (0 north, 90 east), shifted to
    start at (0, 0)."""
    h = math.radians(heading_deg)
    ahead, side = (math.sin(h), math.cos(h)), (math.cos(h), -math.sin(h))
    x0, y0 = points[0]
    turned = [((x - x0) * ahead[0] + (y - y0) * side[0], (x - x0) * ahead[1] + (y - y0) * side[1])
              for x, y in points]
    return ((0.0, 0.0), *turned[1:])


def loop(*, lobes: int = 3, wobble: float = 0.12, width: float = 1.0, heading_deg: float = 0.0,
         phase: float = 0.0, laps: int = 1, samples: int = 240) -> Course:
    """A loop round a centre: a circle whose radius swells and shrinks ``lobes`` times by ``wobble`` (under 1,
    so the line never crosses itself), squeezed across to ``width``, set off on ``heading_deg``."""
    points = []
    for i in range(samples):
        a = 2 * math.pi * i / samples
        r = 1.0 + wobble * math.sin(lobes * a + phase)
        # Starts on the circle behind its centre: once turned, the loop lies ahead, along the heading.
        points.append((r * math.cos(a + math.pi) + 1.0, width * r * math.sin(a + math.pi)))
    return Course(LOOP, _turned(points, heading_deg), laps)


def out_and_back(*, bends: float = 2.0, sway: float = 0.08, heading_deg: float = 0.0, phase: float = 0.0,
                 samples: int = 120) -> Course:
    """A line out along ``heading_deg`` that bends ``bends`` times by ``sway`` of its length to each side, and
    back the same way."""
    points = [(t, sway * (math.sin(math.pi * bends * t + phase) - math.sin(phase)))
              for t in (i / (samples - 1) for i in range(samples))]
    return Course(OUT_AND_BACK, _turned(points, heading_deg))


@dataclass(frozen=True)
class Scenario:
    parts: tuple[Leg | Pause, ...]
    sport: str = "running"
    sub_sport: str = "generic"
    start: datetime = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    origin: tuple[float, float] | None = (47.5, 19.05)  # None = indoor: no positions at all
    start_altitude_m: float | None = 100.0
    record_every_s: int = 1  # >1 imitates "smart recording"
    device_distance: bool = True  # write the cumulative distance the watch measured
    device_speed: bool = True  # FIT only: write the speed into every record (a pool watch often writes none)
    timer_events: bool = True  # FIT only
    serial_number: int = 3_000_000_001
    product_name: str | None = None
    # Free text written into the file: the GPX track's <name> and the TCX activity's <Notes>. Tests plant a
    # marker here to check that nothing from inside a file reaches a log.
    title: str = DEFAULT_TITLE
    # FIT only: the offset from UTC the watch recorded, in seconds (east is positive), written as the activity
    # message's local_timestamp. None: no local_timestamp, as before. Any number: tests write broken ones too.
    utc_offset_s: int | None = None
    # The shape of the route (the module's text). None: due north from the origin, as before.
    course: Course | None = None
    # FIT only: the file_id's time created. None: the start, as before. Another time: the same recording in
    # other bytes that starts later (a trimmed copy), or an app's placeholder written into every file.
    time_created: datetime | None = None
    # FIT only, a pool swim: the module's **pool swim** text. None and False: neither is written, as before.
    pool_length_m: float | None = None
    pool_length_unit: str = "metric"
    lengths: bool = False
    # FIT only, with ``lengths``: the module's **as a real watch writes them** text. The defaults write the
    # lengths as before.
    length_times_s: tuple[float, ...] | None = None
    length_stamp_late_s: int = 0
    lengths_without: tuple[str, ...] = ()
    # FIT only: the resting heart rate the watch writes into its user_profile message (any number up to 255:
    # tests write broken ones too). None: no such message, as before.
    resting_hr: int | None = None
    # FIT only, each None as before. ``stroke``: what the watch calls every active length (with ``lengths``).
    # ``hr_from``: "strap" or "wrist", what measured the heart rate. ``meter_serial``: a power meter's number.
    stroke: str | None = None
    hr_from: str | None = None
    meter_serial: int | None = None


def pool_lengths(count: int, pool_m: float, seconds: int, *, rest_every: int = 0, rest_s: int = 0,
                 heart_rate: int | None = None) -> tuple[Leg, ...]:
    """The legs of a pool swim, one per length (for ``Scenario.lengths``): ``count`` lengths of ``pool_m``
    metres, each in ``seconds``, and after every ``rest_every`` lengths (0: never) a rest of ``rest_s`` at the
    wall (a leg that stands still), never after the last length."""
    if count < 1 or seconds < 1 or pool_m <= 0:
        raise ValueError("a pool swim has lengths, each of some metres and seconds")
    legs: list[Leg] = []
    for number in range(1, count + 1):
        legs.append(Leg(seconds, pool_m / seconds, heart_rate=heart_rate))
        if rest_every > 0 and rest_s > 0 and number % rest_every == 0 and number < count:
            legs.append(Leg(rest_s, 0.0, heart_rate=heart_rate))
    return tuple(legs)


@dataclass(frozen=True)
class Point:
    t: int  # seconds from the start
    lat: float | None
    lon: float | None
    altitude: float | None
    distance: float
    speed: float
    heart_rate: int | None
    power: int | None
    cadence: int | None


@dataclass
class Built:
    points: list[Point] = field(default_factory=list)
    segments: list[tuple[int, int]] = field(default_factory=list)  # point index ranges [first, last]
    timer: list[tuple[int, str]] = field(default_factory=list)  # (t, "start" | "stop")
    elapsed_s: int = 0
    timer_s: int = 0
    distance_m: float = 0.0


def build(scenario: Scenario) -> Built:
    out = Built()
    t = 0
    distance = 0.0
    altitude = scenario.start_altitude_m
    out.timer.append((0, "start"))
    segment_start: int | None = None
    parts = scenario.parts
    walk = _walk(scenario)
    for i, part in enumerate(parts):
        if isinstance(part, Pause):
            out.timer.append((t, "stop"))
            t += part.duration_s
            out.timer.append((t, "start"))
            continue
        if segment_start is None:
            segment_start = len(out.points)
        # One point at each recording step inside the leg. The leg's last second belongs to the next
        # leg, unless a pause or the end follows: then the moment the timer stops is recorded too.
        closes = i == len(parts) - 1 or isinstance(parts[i + 1], Pause)
        steps = range(0, part.duration_s + (1 if closes else 0), scenario.record_every_s)
        offsets = list(steps)
        if closes and offsets[-1] != part.duration_s:
            offsets.append(part.duration_s)
        for offset in offsets:
            fraction = offset / part.duration_s if part.duration_s else 0.0
            d = distance + part.speed_mps * offset
            lat, lon = _position(scenario, d) if walk is None else walk(d)
            out.points.append(Point(
                t=t + offset,
                lat=lat,
                lon=lon,
                altitude=None if altitude is None else altitude + part.climb_m * fraction,
                distance=d,
                speed=part.speed_mps,
                heart_rate=part.heart_rate,
                power=part.power,
                cadence=part.cadence,
            ))
        t += part.duration_s
        distance += part.speed_mps * part.duration_s
        out.timer_s += part.duration_s
        if altitude is not None:
            altitude += part.climb_m
        if closes:
            out.segments.append((segment_start, len(out.points) - 1))
            segment_start = None
    out.timer.append((t, "stop"))
    out.elapsed_s = t
    out.distance_m = distance
    return out


def _position(scenario: Scenario, distance: float) -> tuple[float | None, float | None]:
    if scenario.origin is None:
        return None, None
    lat0, lon0 = scenario.origin
    return lat0 + math.degrees(distance / EARTH_RADIUS_M), lon0


def _walk(scenario: Scenario) -> Callable[[float], tuple[float, float]] | None:
    """Where the point ``d`` metres into the workout is, along the scenario's course (the module's text).
    None: no course, or no positions at all."""
    course, origin = scenario.course, scenario.origin
    if course is None or origin is None:
        return None
    total = 0.0
    for part in scenario.parts:  # the same sum ``build`` makes
        if isinstance(part, Leg):
            total += part.speed_mps * part.duration_s
    loop_back = course.kind == LOOP
    path = list(course.points) + ([course.points[0]] if loop_back else [])
    along = [0.0]
    for (x0, y0), (x1, y1) in pairwise(path):
        along.append(along[-1] + math.hypot(x1 - x0, y1 - y0))
    length = along[-1]
    rounds = course.laps if loop_back else 2
    scale = total / (rounds * length) if total > 0 and length > 0 else 0.0
    lat0, lon0 = origin
    last = len(path) - 2

    def place(d: float) -> tuple[float, float]:
        u = min(max(d / total, 0.0), 1.0) if total > 0 else 0.0
        # The share of the path: round and round for a loop; out to its end and back for an out-and-back.
        share = (u * rounds) % 1.0 if loop_back else 1.0 - abs(1.0 - 2 * u)
        target = share * length
        i = min(max(bisect_right(along, target) - 1, 0), last)
        step = along[i + 1] - along[i]
        f = (target - along[i]) / step if step > 0 else 0.0
        (x0, y0), (x1, y1) = path[i], path[i + 1]
        east, north = (x0 + f * (x1 - x0)) * scale, (y0 + f * (y1 - y0)) * scale
        lat = lat0 + math.degrees(north / EARTH_RADIUS_M)
        lon = lon0 + math.degrees(east / (EARTH_RADIUS_M * max(math.cos(math.radians(lat)), 1e-9)))
        return lat, lon

    return place


def _when(scenario: Scenario, t: int) -> datetime:
    return scenario.start + timedelta(seconds=t)


# ---------------------------------------------------------------- FIT


def to_fit(scenario: Scenario) -> bytes:
    built = build(scenario)
    mesg = Profile["mesg_num"]
    encoder = Encoder()
    file_id: dict[str, object] = {
        "mesg_num": mesg["FILE_ID"], "type": "activity", "manufacturer": "development", "product": 0,
        "serial_number": scenario.serial_number,
        "time_created": scenario.start if scenario.time_created is None else scenario.time_created,
    }
    if scenario.product_name:
        file_id["product_name"] = scenario.product_name
    encoder.write_mesg(file_id)
    if scenario.resting_hr is not None:
        encoder.write_mesg({"mesg_num": mesg["USER_PROFILE"], "resting_heart_rate": scenario.resting_hr})

    for source, kind, serial in (
            *([("antplus", 120, 1)] if scenario.hr_from == "strap" else []),
            *([("local", 10, None)] if scenario.hr_from == "wrist" else []),
            *([("antplus", 11, scenario.meter_serial)] if scenario.meter_serial is not None else [])):
        device: dict[str, object] = {"mesg_num": mesg["DEVICE_INFO"], "timestamp": scenario.start,
                                     "source_type": source, "device_type": kind}
        if serial is not None:
            device["serial_number"] = serial
        encoder.write_mesg(device)

    events = built.timer if scenario.timer_events else []
    pending = list(events)
    for point in built.points:
        while pending and pending[0][0] <= point.t:
            _write_event(encoder, scenario, *pending.pop(0))
        record: dict[str, object] = {"mesg_num": mesg["RECORD"], "timestamp": _when(scenario, point.t)}
        if scenario.device_speed:
            record["speed"] = point.speed
        if point.lat is not None and point.lon is not None:
            record["position_lat"] = round(point.lat * _DEG_TO_SEMICIRCLE)
            record["position_long"] = round(point.lon * _DEG_TO_SEMICIRCLE)
        if point.altitude is not None:
            record["altitude"] = point.altitude
        if scenario.device_distance:
            record["distance"] = point.distance
        for name in ("heart_rate", "power", "cadence"):
            value = getattr(point, name)
            if value is not None:
                record[name] = value
        encoder.write_mesg(record)
    for event in pending:
        _write_event(encoder, scenario, *event)

    end = _when(scenario, built.elapsed_s)
    session: dict[str, object] = {
        "mesg_num": mesg["SESSION"], "timestamp": end, "start_time": scenario.start,
        "sport": scenario.sport, "sub_sport": scenario.sub_sport,
        "total_elapsed_time": float(built.elapsed_s), "total_timer_time": float(built.timer_s),
        "total_distance": built.distance_m,
    }
    if scenario.lengths:
        session["num_lengths"], session["num_active_lengths"] = _write_lengths(encoder, scenario)
    if scenario.pool_length_m is not None:
        session["pool_length"] = scenario.pool_length_m
        session["pool_length_unit"] = scenario.pool_length_unit
    encoder.write_mesg(session)
    activity: dict[str, object] = {"mesg_num": mesg["ACTIVITY"], "timestamp": end,
                                   "total_timer_time": float(built.timer_s), "num_sessions": 1,
                                   "type": "manual", "event": "activity", "event_type": "stop"}
    if scenario.utc_offset_s is not None:
        # The local clock as a whole number of FIT seconds: the SDK's encoder would turn a datetime into UTC.
        activity["local_timestamp"] = int(end.timestamp()) - FIT_EPOCH_S + scenario.utc_offset_s
    encoder.write_mesg(activity)
    return bytes(encoder.close())


def _write_lengths(encoder: Encoder, scenario: Scenario) -> tuple[int, int]:
    """A ``length`` message per leg (the module's pool swim text). Returns how many, and how many active."""
    t, written, active = 0, 0, 0
    times = scenario.length_times_s
    clock: float | None = None  # with ``length_times_s``: where the next length really starts
    for part in scenario.parts:
        if isinstance(part, Leg):
            moving = part.speed_mps > 0
            start_s, end_s, seconds = t, t + part.duration_s, float(part.duration_s)
            if times is not None:
                begins = float(t) if clock is None else clock
                seconds = float(times[written])
                clock = begins + seconds
                start_s, end_s = math.floor(begins + 0.5), math.ceil(clock)
            length: dict[str, object] = {
                "mesg_num": Profile["mesg_num"]["LENGTH"], "message_index": written,
                "timestamp": _when(scenario, end_s + scenario.length_stamp_late_s),
                "start_time": _when(scenario, start_s),
                "total_elapsed_time": seconds, "total_timer_time": seconds,
                "length_type": "active" if moving else "idle", "event": "length", "event_type": "stop",
            }
            for name in scenario.lengths_without:
                del length[name]
            if moving:
                length["avg_speed"] = part.speed_mps
                if scenario.stroke is not None:
                    length["swim_stroke"] = scenario.stroke
                active += 1
            encoder.write_mesg(length)
            written += 1
        else:
            clock = None  # the timer stopped: the next length starts on its leg's own second
        t += part.duration_s
    return written, active


def _write_event(encoder: Encoder, scenario: Scenario, t: int, kind: str) -> None:
    encoder.write_mesg({"mesg_num": Profile["mesg_num"]["EVENT"], "timestamp": _when(scenario, t),
                        "event": "timer", "event_type": "start" if kind == "start" else "stop_all"})


# ---------------------------------------------------------------- GPX


def to_gpx(scenario: Scenario) -> bytes:
    if scenario.origin is None:
        raise ValueError("GPX needs positions; an indoor scenario can only be FIT or TCX")
    built = build(scenario)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="trailden-engine synth" xmlns="http://www.topografix.com/GPX/1/1"'
        ' xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">',
        f"<trk><name>{escape(scenario.title)}</name><type>{escape(scenario.sport)}</type>",
    ]
    for first, last in built.segments:
        lines.append("<trkseg>")
        for point in built.points[first:last + 1]:
            garmin = ""
            if point.heart_rate is not None:
                garmin += f"<gpxtpx:hr>{point.heart_rate}</gpxtpx:hr>"
            if point.cadence is not None:
                garmin += f"<gpxtpx:cad>{point.cadence}</gpxtpx:cad>"
            extensions = ""
            if garmin:
                extensions += f"<gpxtpx:TrackPointExtension>{garmin}</gpxtpx:TrackPointExtension>"
            if point.power is not None:
                extensions += f"<power>{point.power}</power>"
            if extensions:
                extensions = f"<extensions>{extensions}</extensions>"
            ele = f"<ele>{point.altitude:.2f}</ele>" if point.altitude is not None else ""
            lines.append(f'<trkpt lat="{point.lat:.8f}" lon="{point.lon:.8f}">{ele}'
                         f"<time>{_iso(scenario, point.t)}</time>{extensions}</trkpt>")
        lines.append("</trkseg>")
    lines.append("</trk></gpx>")
    return "\n".join(lines).encode()


def _iso(scenario: Scenario, t: int) -> str:
    return _when(scenario, t).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- TCX


def to_tcx(scenario: Scenario) -> bytes:
    built = build(scenario)
    sport = {"running": "Running", "cycling": "Biking"}.get(scenario.sport, "Other")
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"'
        ' xmlns:ns3="http://www.garmin.com/xmlschemas/ActivityExtension/v2">',
        f'<Activities><Activity Sport="{sport}"><Id>{_iso(scenario, 0)}</Id>',
        f'<Lap StartTime="{_iso(scenario, 0)}"><TotalTimeSeconds>{built.timer_s}</TotalTimeSeconds>'
        f"<DistanceMeters>{built.distance_m:.2f}</DistanceMeters><Calories>0</Calories>"
        "<Intensity>Active</Intensity><TriggerMethod>Manual</TriggerMethod>",
    ]
    for first, last in built.segments:
        lines.append("<Track>")
        for point in built.points[first:last + 1]:
            parts = [f"<Time>{_iso(scenario, point.t)}</Time>"]
            if point.lat is not None:
                parts.append(f"<Position><LatitudeDegrees>{point.lat:.8f}</LatitudeDegrees>"
                             f"<LongitudeDegrees>{point.lon:.8f}</LongitudeDegrees></Position>")
            if point.altitude is not None:
                parts.append(f"<AltitudeMeters>{point.altitude:.2f}</AltitudeMeters>")
            if scenario.device_distance:
                parts.append(f"<DistanceMeters>{point.distance:.2f}</DistanceMeters>")
            if point.heart_rate is not None:
                parts.append(f"<HeartRateBpm><Value>{point.heart_rate}</Value></HeartRateBpm>")
            if point.cadence is not None:
                parts.append(f"<Cadence>{point.cadence}</Cadence>")
            ext = f"<ns3:Speed>{point.speed:.3f}</ns3:Speed>"
            if point.power is not None:
                ext += f"<ns3:Watts>{point.power}</ns3:Watts>"
            parts.append(f"<Extensions><ns3:TPX>{ext}</ns3:TPX></Extensions>")
            lines.append(f"<Trackpoint>{''.join(parts)}</Trackpoint>")
        lines.append("</Track>")
    notes = f"<Notes>{escape(scenario.title)}</Notes>" if scenario.title != DEFAULT_TITLE else ""
    lines.append(f"</Lap>{notes}</Activity></Activities></TrainingCenterDatabase>")
    return "\n".join(lines).encode()
