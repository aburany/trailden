"""TCX reader (Garmin Training Center v2, with the ActivityExtension v2 speed/watts/run cadence).

Garmin writes a new <Track> inside a lap when the timer is paused, so each Track counts as a stretch when
the timer ran. Only the first <Activity> is read; more are counted.

Strava's TCX export puts white space before the XML declaration (perhaps with a byte order mark): the file is
read from its declaration on (``xmlsafe.from_declaration``: only white space and BOMs, at most 4 KB). The
file's sha256 is the loader's, of the bytes as they came: leaving the prefix out changes nothing else.
"""

from __future__ import annotations

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.model import DeviceTotals, PauseSource
from trailden_engine.readers import xmlsafe
from trailden_engine.readers.common import ReaderOutput, SampleBuffer, parse_iso_time

_EXTENSIONS = {"Speed", "Watts", "RunCadence"}


def read_tcx(data: bytes) -> ReaderOutput:
    root = xmlsafe.parse(xmlsafe.from_declaration(data), Stage.TCX)
    if xmlsafe.local(root.tag) != "TrainingCenterDatabase":
        raise EngineError(ErrorCode.XML_UNEXPECTED_ROOT, Stage.TCX)

    activities_node = xmlsafe.child(root, "Activities")
    activities = list(xmlsafe.children(activities_node, "Activity")) if activities_node is not None else []
    samples = SampleBuffer()
    if len(activities) > 1:
        samples.dropped["extra_activities"] += len(activities) - 1
    if not activities:
        return ReaderOutput(samples=samples, pause_source=PauseSource.SEGMENTS, segments=[])
    activity = activities[0]

    segments: list[tuple[int, int]] = []
    lap_timer, lap_distance, lap_calories, lap_max_hr = 0.0, 0.0, 0.0, None
    hr_weighted, hr_weight = 0.0, 0.0
    laps = list(xmlsafe.children(activity, "Lap"))
    for lap in laps:
        timer = xmlsafe.to_float(xmlsafe.child_text(lap, "TotalTimeSeconds"))
        lap_timer += timer or 0.0
        lap_distance += xmlsafe.to_float(xmlsafe.child_text(lap, "DistanceMeters")) or 0.0
        lap_calories += xmlsafe.to_float(xmlsafe.child_text(lap, "Calories")) or 0.0
        max_hr = xmlsafe.to_float(xmlsafe.child_text(lap, "MaximumHeartRateBpm", "Value"))
        if max_hr is not None:
            lap_max_hr = max_hr if lap_max_hr is None else max(lap_max_hr, max_hr)
        avg_hr = xmlsafe.to_float(xmlsafe.child_text(lap, "AverageHeartRateBpm", "Value"))
        if avg_hr is not None:
            weight = timer if timer and timer > 0 else 1.0
            hr_weighted += avg_hr * weight
            hr_weight += weight
        for track in xmlsafe.children(lap, "Track"):
            first = len(samples)
            for point in xmlsafe.children(track, "Trackpoint"):
                t, naive = parse_iso_time(xmlsafe.child_text(point, "Time"))
                if t is None:
                    samples.dropped["no_timestamp"] += 1
                    continue
                if naive:
                    samples.dropped["naive_time_taken_as_utc"] += 1
                ext = xmlsafe.descendant_text(point, _EXTENSIONS)
                cadence = xmlsafe.to_float(xmlsafe.child_text(point, "Cadence"))
                samples.add(t, {
                    "lat": xmlsafe.to_float(xmlsafe.child_text(point, "Position", "LatitudeDegrees")),
                    "lon": xmlsafe.to_float(xmlsafe.child_text(point, "Position", "LongitudeDegrees")),
                    "altitude": xmlsafe.to_float(xmlsafe.child_text(point, "AltitudeMeters")),
                    "distance": xmlsafe.to_float(xmlsafe.child_text(point, "DistanceMeters")),
                    "speed": xmlsafe.to_float(ext.get("Speed")),
                    "heart_rate": xmlsafe.to_float(xmlsafe.child_text(point, "HeartRateBpm", "Value")),
                    "cadence": cadence if cadence is not None else xmlsafe.to_float(ext.get("RunCadence")),
                    "power": xmlsafe.to_float(ext.get("Watts")),
                })
            if len(samples) > first:
                segments.append((first, len(samples) - 1))

    sport = activity.get("Sport")
    totals = DeviceTotals(
        timer_s=lap_timer if laps else None,
        distance_m=lap_distance if laps else None,
        calories=lap_calories if laps else None,
        max_heart_rate=lap_max_hr,
        avg_heart_rate=hr_weighted / hr_weight if hr_weight else None,
    )
    return ReaderOutput(samples=samples, pause_source=PauseSource.SEGMENTS, segments=segments,
                        sport=sport.strip().lower()[:40] if sport else None, device_totals=totals)
