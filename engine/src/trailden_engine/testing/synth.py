"""Build made-up workout files from a short description.

A ``Scenario`` is a list of legs (steady movement) and pauses (timer stopped, no movement). The builder
walks it second by second and writes the same workout as FIT, GPX or TCX, so tests can compare formats
and check the engine against answers worked out by hand.

The route runs due north from ``origin``: along a meridian the great-circle distance is exactly
radius x latitude change, so a leg of ``speed x duration`` metres moves the latitude by that much.
Points are placed with the engine's own Earth radius; the expected distances in the tests are plain
``speed x duration`` sums.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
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
    timer_events: bool = True  # FIT only
    serial_number: int = 3_000_000_001
    product_name: str | None = None
    # Free text written into the file: the GPX track's <name> and the TCX activity's <Notes>. Tests plant a
    # marker here to check that nothing from inside a file reaches a log.
    title: str = DEFAULT_TITLE
    # FIT only: the offset from UTC the watch recorded, in seconds (east is positive), written as the activity
    # message's local_timestamp. None: no local_timestamp, as before. Any number: tests write broken ones too.
    utc_offset_s: int | None = None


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
            lat, lon = _position(scenario, d)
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


def _when(scenario: Scenario, t: int) -> datetime:
    return scenario.start + timedelta(seconds=t)


# ---------------------------------------------------------------- FIT


def to_fit(scenario: Scenario) -> bytes:
    built = build(scenario)
    mesg = Profile["mesg_num"]
    encoder = Encoder()
    file_id: dict[str, object] = {
        "mesg_num": mesg["FILE_ID"], "type": "activity", "manufacturer": "development", "product": 0,
        "serial_number": scenario.serial_number, "time_created": scenario.start,
    }
    if scenario.product_name:
        file_id["product_name"] = scenario.product_name
    encoder.write_mesg(file_id)

    events = built.timer if scenario.timer_events else []
    pending = list(events)
    for point in built.points:
        while pending and pending[0][0] <= point.t:
            _write_event(encoder, scenario, *pending.pop(0))
        record: dict[str, object] = {"mesg_num": mesg["RECORD"], "timestamp": _when(scenario, point.t),
                                     "speed": point.speed}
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
    encoder.write_mesg({
        "mesg_num": mesg["SESSION"], "timestamp": end, "start_time": scenario.start,
        "sport": scenario.sport, "sub_sport": scenario.sub_sport,
        "total_elapsed_time": float(built.elapsed_s), "total_timer_time": float(built.timer_s),
        "total_distance": built.distance_m,
    })
    activity: dict[str, object] = {"mesg_num": mesg["ACTIVITY"], "timestamp": end,
                                   "total_timer_time": float(built.timer_s), "num_sessions": 1,
                                   "type": "manual", "event": "activity", "event_type": "stop"}
    if scenario.utc_offset_s is not None:
        # The local clock as a whole number of FIT seconds: the SDK's encoder would turn a datetime into UTC.
        activity["local_timestamp"] = int(end.timestamp()) - FIT_EPOCH_S + scenario.utc_offset_s
    encoder.write_mesg(activity)
    return bytes(encoder.close())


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
