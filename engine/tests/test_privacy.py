"""The leak test: what the engine says about a file, when it fails or when it describes it, must not
contain values from the file.

Marker values (a serial number, a device name, a place, a date, power and altitude figures, the watch's
offset from UTC) are planted in made-up files. The files are then broken in many ways. Every error text, error
report and structure report must be free of all markers.

The route line (``trailden_engine.display``) is the one result that holds the place: the last tests here check
that it leaves through ``to_dict()`` alone. What a route prints, and every error of the route and chart code,
is free of it.
"""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import math
import re
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from trailden_engine import cli, same_route
from trailden_engine.display import (
    ActivityChart,
    ActivityRoute,
    RouteLine,
    RouteSegment,
    RouteSettings,
    chart_of,
    route_of,
    squares_along,
    unpacked,
)
from trailden_engine.display.simplify import simplify
from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.load import prepare_activity
from trailden_engine.loading import load_bytes
from trailden_engine.model import Activity
from trailden_engine.pipeline import read_activity
from trailden_engine.structure import describe
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit, to_gpx, to_tcx

START = datetime(2031, 7, 15, 6, 0, tzinfo=UTC)
# The watch's offset from UTC (+13:45, a hint at where the athlete was), and the raw local_timestamp it gives.
OFFSET_S = 13 * 3600 + 45 * 60
LOCAL_TIMESTAMP = int(START.timestamp()) + 1260 - 631_065_600 + OFFSET_S  # the end, on the local clock
MARKERS = ["987650123", "ZZMARKERZZ", "47.1234", "19.6543", "2031", "1999", "4321", str(OFFSET_S), "13:45",
           str(LOCAL_TIMESTAMP)]
RESTING_HR = 113  # what the watch wrote as his resting heart rate: health data
# The offset in minutes and the resting heart rate: looked for as whole numbers only (counts are numbers too).
NUMBER_MARKERS = ["825", str(RESTING_HR)]

SCENARIO = Scenario(
    (Leg(600, 3.0, heart_rate=150, power=1999, cadence=85, climb_m=12), Pause(60), Leg(600, 3.0, power=1999)),
    start=START,
    origin=(47.123456, 19.654321),
    start_altitude_m=4321.0,
    serial_number=987650123,
    product_name="ZZMARKERZZ",
    utc_offset_s=OFFSET_S,
    resting_hr=RESTING_HR,
)
FILES = {"fit": to_fit(SCENARIO), "gpx": to_gpx(SCENARIO), "tcx": to_tcx(SCENARIO)}


def broken_versions(data: bytes) -> Iterator[bytes]:
    for keep in (12, 13, 40, len(data) // 4, len(data) // 2, len(data) - 2):
        yield data[:keep]
    for position in (14, 30, len(data) // 3, len(data) // 2, len(data) - 1):
        flipped = bytearray(data)
        flipped[position] ^= 0x5A
        yield bytes(flipped)
    yield gzip.compress(data)[:-10]
    yield data + b"\x00garbage"


def assert_clean(text: str) -> None:
    for marker in MARKERS:
        assert marker not in text, f"marker {marker!r} leaked"
    for number in NUMBER_MARKERS:
        assert not re.search(rf"(?<![\d.]){number}(?![\d.])", text), f"marker {number!r} leaked"


@pytest.mark.parametrize("fmt", list(FILES))
def test_errors_never_carry_values(fmt: str) -> None:
    failures = 0
    for data in broken_versions(FILES[fmt]):
        try:
            read_activity(data)
        except EngineError as error:
            failures += 1
            assert_clean(str(error))
            assert_clean(repr(error))
            assert_clean(json.dumps(error.report()))
    assert failures > 5  # most broken versions must fail; the test is meaningless otherwise


@pytest.mark.parametrize("fmt", list(FILES))
def test_structure_report_has_no_values(fmt: str) -> None:
    report = describe(load_bytes(FILES[fmt]))
    assert_clean(json.dumps(report, default=str))


def test_markers_really_are_in_the_files() -> None:
    # Guards the test itself: if the markers weren't in the data, the checks above would prove nothing.
    activity = read_activity(FILES["fit"])
    assert activity.identity.serial_number == 987650123
    assert activity.identity.product == "ZZMARKERZZ"
    assert activity.summary.start_time.year == 2031
    assert activity.summary.max_power == 1999
    assert activity.utc_offset_min == 825
    assert activity.watch_resting_hr == RESTING_HR
    assert LOCAL_TIMESTAMP.to_bytes(4, "little") in FILES["fit"]
    assert b"2031-07-15" in FILES["gpx"]
    assert b"47.1234" in FILES["gpx"]


def test_an_unreadable_path_never_shows_its_name(tmp_path: Path) -> None:
    missing = tmp_path / "export_ZZMARKERZZ_987650123" / "activity_1999.fit"
    folder = tmp_path / "activity_ZZMARKERZZ.fit"
    folder.mkdir()  # a folder where a file is expected
    for path in (missing, folder):
        with pytest.raises(EngineError) as caught:
            read_activity(path)
        assert caught.value.code == ErrorCode.FILE_UNREADABLE
        assert_clean(str(caught.value))
        assert_clean(json.dumps(caught.value.report()))
        assert_clean(json.dumps(main_output(path)))


def main_output(path: Path) -> dict[str, object]:
    """What the command line prints for this path (it prints the error report)."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        assert cli.main(["inspect", str(path)]) == 2
    printed: dict[str, object] = json.loads(buffer.getvalue())
    return printed


def test_an_activity_and_its_streams_print_as_counts() -> None:
    """An ``Activity`` and its ``Streams1Hz`` hold the place, the time and the device: a log line, an f-string
    or a failed assert that names one prints none of them (the web app keeps routes since step 7)."""
    import logging

    from _pytest._io.saferepr import saferepr

    activity = planted_activity()
    # Guards the test itself: the planted values really are in the object (what a plain dataclass printed).
    channels = activity.streams.channels
    inside = " ".join([str(channels["lat"].tolist()), str(channels["lon"].tolist()), repr(activity.identity),
                       repr(activity.summary)])
    holds_the_values = all(marker in inside for marker in ("47.1234", "19.6543", "987650123", "2031"))
    assert holds_the_values
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "activity %s, streams %r",
                               (activity, activity.streams), None)
    shown = [repr(activity), str(activity), f"{activity}", f"{activity!r}", repr(activity.streams),
             str(activity.streams), repr([activity, activity.streams]), repr({"activity": activity}),
             saferepr(activity), saferepr(activity.streams), record.getMessage()]
    for text in shown:
        assert_clean(text)
    # What a failed assert prints (pytest rewrites the asserts of this module): the object's repr.
    for failing in (lambda: activity is None, lambda: activity.streams == 0):
        with pytest.raises(AssertionError) as caught:
            assert failing()
        assert_clean(str(caught.value))
    with pytest.raises(AssertionError) as caught:
        assert activity is None
    message = str(caught.value)
    names_it = "Activity(family='run'" in message
    assert names_it  # the message did name the activity, as counts
    assert_clean(message)
    # The counts and fixed names are there; an unknown family or channel name is never printed.
    seconds = len(activity.streams)
    assert repr(activity.streams).startswith(f"Streams1Hz(seconds={seconds}, channels=(")
    odd = replace(activity, sport_family="ZZMARKERZZ",
                  streams=replace(activity.streams, channels={"lat": activity.streams.channels["lat"],
                                                              "47.1234": activity.streams.channels["lon"]}))
    for text in (repr(odd), repr(odd.streams)):
        assert_clean(text)
        assert "'other'" in text
    broken = replace(activity, streams=replace(activity.streams, active=None, channels=None),  # type: ignore[arg-type]
                     track=None)  # type: ignore[arg-type]
    assert repr(broken) == "Activity(family='run', seconds=-1, samples=-1, channels=())"


def test_a_raw_track_prints_as_counts() -> None:
    """The track holds the samples as recorded (positions, times): it prints as counts too, like the activity
    that carries it (step 7b)."""
    import logging

    from _pytest._io.saferepr import saferepr

    from trailden_engine.model import PauseSource

    activity = planted_activity()
    track = activity.track
    # Guards the test itself: the planted place and times really are in the track.
    inside = " ".join([str(track.channels["lat"].tolist()), str(track.channels["lon"].tolist()),
                       str(track.t.tolist()), str(track.active)])
    holds_the_values = all(marker in inside for marker in ("47.1234", "19.6543"))
    starts_then = str(int(START.timestamp())) in inside
    assert holds_the_values
    assert starts_then
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "track %s, %r", (track, track), None)
    shown = [repr(track), str(track), f"{track}", f"{track!r}", repr([track]), repr({"track": track}),
             saferepr(track), record.getMessage(), repr(activity)]
    for text in shown:
        assert_clean(text)
        assert str(int(START.timestamp())) not in text
    # What a failed assert names: the counts.
    with pytest.raises(AssertionError) as caught:
        assert activity.track is None
    message = str(caught.value)
    names_it = "RawTrack(samples=" in message
    assert names_it
    assert_clean(message)
    channels = ("altitude", "cadence", "distance", "heart_rate", "lat", "lon", "power", "speed")
    expected = (f"RawTrack(samples={len(track.t)}, intervals={len(track.active)}, "
                f"pause_source='timer_events', channels={channels!r}, derived=(), "
                f"dropped={sum(track.dropped.values())})")
    printed = repr(track)
    assert printed == expected
    # A name a broken caller made up is never printed, nor a reason a sample was dropped; a broken track still
    # prints.
    odd = replace(track, channels={"lat": track.channels["lat"], "47.1234": track.channels["lon"]},
                  derived=("ZZMARKERZZ", 1999), dropped={"19.6543": 2, "x": 3})
    odd_text = repr(odd)
    assert_clean(odd_text)
    assert odd_text.endswith("channels=('lat', 'other'), derived=('other',), dropped=5)")
    broken = replace(track, t=None, channels=None, active=None, pause_source="2031",  # type: ignore[arg-type]
                     dropped={"a": "1999"}, derived=None)  # type: ignore[arg-type]
    assert repr(broken) == ("RawTrack(samples=-1, intervals=-1, pause_source='?', channels=(), derived=(), "
                            "dropped=-1)")
    assert repr(replace(track, pause_source=PauseSource.SEGMENTS)).count("'segments'") == 1


def test_error_counts_refuse_anything_but_whole_numbers() -> None:
    from trailden_engine.errors import Stage

    with pytest.raises(TypeError):
        EngineError(ErrorCode.INTERNAL, Stage.LOAD, {"name": "a value"})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        EngineError(ErrorCode.INTERNAL, Stage.LOAD, {"has space": 1})


# ---------------------------------------------------------------- the route line: where the positions live


def planted_activity() -> Activity:
    return read_activity(FILES["fit"])


def with_channel(activity: Activity, name: str, values: object) -> Activity:
    """The activity with one stream swapped for something else (a broken caller)."""
    channels = {**activity.streams.channels, name: values}
    return replace(activity, streams=replace(activity.streams, channels=channels))  # type: ignore[dict-item]


def test_the_route_holds_the_place_and_prints_none_of_it() -> None:
    activity = planted_activity()
    route = route_of(activity)
    assert route.detail is not None
    assert route.overview is not None
    assert route.bbox is not None
    # Guards the test itself: the planted place really is in what goes to the database...
    stored = json.dumps(route.to_dict())
    holds_the_place = "47.1234" in stored and "19.6543" in stored
    assert holds_the_place
    # ... and in nothing a log line or a failed test would show.
    for shown in (repr(route), str(route), f"{route}", repr(route.detail), repr(route.overview),
                  repr(route.detail.segments), repr(list(route.overview.segments)), repr(RouteSettings()),
                  repr(route.counts)):
        assert_clean(shown)
    # A chart holds no place at all, not even in what it sends (its numbers have three decimals at most).
    sent = json.dumps(chart_of(activity).to_dict())
    holds_no_place = "47.1234" not in sent and "19.6543" not in sent
    assert holds_no_place


def test_route_and_chart_errors_never_carry_a_position(monkeypatch: pytest.MonkeyPatch) -> None:
    activity = planted_activity()
    place = np.array([47.123456, 19.654321])
    good = route_of(activity).to_dict()
    segment = good["detail"]["segments"][0]
    other = prepare_activity(read_activity(to_fit(replace(SCENARIO, parts=SCENARIO.parts[:1]))))
    calls: list[Callable[[], object]] = [
        lambda: route_of(with_channel(activity, "lat", place)),  # a stream of the wrong length
        lambda: route_of(with_channel(activity, "lon", [19.654321] * len(activity.streams))),  # not an array
        lambda: route_of(with_channel(activity, "lat", "47.123456")),
        lambda: route_of(activity, prepared=other),
        lambda: route_of(activity, {"detail_m": 47.123456}),  # type: ignore[arg-type]
        lambda: chart_of(with_channel(activity, "altitude", place)),
        lambda: chart_of(activity, prepared=other),
        lambda: chart_of(activity, first_s=0, last_s=19_654_321),
        lambda: simplify(place, np.array([19.654321, np.nan]), 3.0),
        lambda: simplify(place, place, 47.123456, limit=-19),
        lambda: RouteSegment("route", (47.123456, 147.123456), (19.654321, 19.654321)),  # no such latitude
        lambda: RouteSegment("route", (47.123456,), (19.654321,)),
        lambda: RouteSegment("route", (47.123456, 47.123457), (19.654321, 19.654322), (4321, 1999)),
        lambda: ActivityRoute.from_dict({**good, "bbox": [47.123456, 19.654321]}),
        lambda: ActivityRoute.from_dict({**good, "bbox": ["47.123456", "19.654321", "47.2", "19.7"]}),
        lambda: ActivityRoute.from_dict({**good, "detail": {**good["detail"], "segments": [
            {**segment, "lat": [str(value) for value in segment["lat"]]}]}}),
        lambda: ActivityRoute.from_dict({**good, "detail": {**good["detail"], "segments": [
            {**segment, "lon": segment["lon"][:1]}]}}),
        lambda: ActivityRoute.from_dict({"lat": 47.123456, "lon": 19.654321}),
        lambda: ActivityChart.from_dict({**chart_of(activity).to_dict(), "elapsed_s": [47.123456, "19.65"]}),
        lambda: RouteLine.from_dict({"tolerance_m": 3.0, "segments": [47.123456, "19.654321"]}),
        lambda: squares_along([147.123456], [19.654321]),
        lambda: squares_along(place, np.array([19.654321])),
        lambda: unpacked(b"47.123456"),
    ]

    def failing(*args: object, **kwargs: object) -> None:
        raise ValueError("no line through 47.123456, 19.654321")  # what a library's message could say

    failures = 0
    for call in calls:
        with pytest.raises(EngineError) as caught:
            call()
        failures += 1
        error = caught.value
        assert error.code is ErrorCode.INVALID_INPUT
        for text in (str(error), repr(error), json.dumps(error.report())):
            assert_clean(text)
    for target, call in (("trailden_engine.display.route.simplify", lambda: route_of(activity)),
                         ("trailden_engine.display.explored._on_grid",
                          lambda: squares_along([47.123456], [19.654321])),
                         ("trailden_engine.display.route.haversine_steps", lambda: route_of(activity)),
                         ("trailden_engine.display.chart.cleaned_distance", lambda: chart_of(activity))):
        with monkeypatch.context() as patch:
            patch.setattr(target, failing)
            with pytest.raises(EngineError) as caught:
                call()
        failures += 1
        error = caught.value
        assert error.code is ErrorCode.INTERNAL
        assert error.cause_type == "ValueError"  # the class name, never the message
        for text in (str(error), repr(error), json.dumps(error.report())):
            assert_clean(text)
    assert failures == len(calls) + 4


def test_comparing_routes_prints_and_says_no_position(monkeypatch: pytest.MonkeyPatch) -> None:
    """``trailden_engine.same_route``: a line made ready to be compared holds the place as metres from the
    middle of the Earth. Neither those nor its length are in what it prints or in an error; what the grouping
    answers with are places in the list that was given."""
    shape = same_route.shape_of(route_of(planted_activity()))
    assert shape is not None
    where = shape.points[len(shape) // 2]
    held = [f"{value:.0f}" for value in where] + [f"{shape.metres:.0f}", f"{shape.across_m:.0f}",
                                                  shape.content.hex()[:12]]
    spot = math.degrees(math.atan2(where[2], math.hypot(where[0], where[1])))
    holds_the_place = abs(spot - 47.123456) < 0.02
    assert holds_the_place
    for shown in (repr(shape), str(shape), f"{shape}", repr([shape]), repr({"line": shape})):
        assert_clean(shown)
        assert [marker for marker in held if marker in shown] == []
        assert "points=" in shown
    assert same_route.routes_done_again([shape] * 3) == [(0, 1, 2)]

    def failing(*args: object, **kwargs: object) -> None:
        raise ValueError(f"no such cube: {where}, 47.123456, 19.654321")

    for name, call in (("haversine_steps", lambda: same_route.shape_of(route_of(planted_activity()))),
                       ("_near", lambda: same_route.likeness(shape, shape)),
                       ("_cube_of", lambda: same_route.routes_done_again([shape] * 3))):
        with monkeypatch.context() as patch:
            patch.setattr(same_route, name, failing)
            with pytest.raises(EngineError) as caught:
                call()
        assert (caught.value.code, caught.value.cause_type) == (ErrorCode.INTERNAL, "ValueError")
        for text in (str(caught.value), repr(caught.value), json.dumps(caught.value.report())):
            assert_clean(text)
            assert [marker for marker in held if marker in text] == []
