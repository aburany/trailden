"""The leak test: what the engine says about a file, when it fails or when it describes it, must not
contain values from the file.

Marker values (a serial number, a device name, a place, a date, power and altitude figures, the watch's
offset from UTC) are planted in made-up files. The files are then broken in many ways. Every error text, error
report and structure report must be free of all markers.
"""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from trailden_engine import cli
from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.loading import load_bytes
from trailden_engine.pipeline import read_activity
from trailden_engine.structure import describe
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit, to_gpx, to_tcx

START = datetime(2031, 7, 15, 6, 0, tzinfo=UTC)
# The watch's offset from UTC (+13:45, a hint at where the athlete was), and the raw local_timestamp it gives.
OFFSET_S = 13 * 3600 + 45 * 60
LOCAL_TIMESTAMP = int(START.timestamp()) + 1260 - 631_065_600 + OFFSET_S  # the end, on the local clock
MARKERS = ["987650123", "ZZMARKERZZ", "47.1234", "19.6543", "2031", "1999", "4321", str(OFFSET_S), "13:45",
           str(LOCAL_TIMESTAMP)]
NUMBER_MARKERS = ["825"]  # the offset in minutes: looked for as a whole number only (counts are numbers too)

SCENARIO = Scenario(
    (Leg(600, 3.0, heart_rate=150, power=1999, cadence=85, climb_m=12), Pause(60), Leg(600, 3.0, power=1999)),
    start=START,
    origin=(47.123456, 19.654321),
    start_altitude_m=4321.0,
    serial_number=987650123,
    product_name="ZZMARKERZZ",
    utc_offset_s=OFFSET_S,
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


def test_error_counts_refuse_anything_but_whole_numbers() -> None:
    from trailden_engine.errors import Stage

    with pytest.raises(TypeError):
        EngineError(ErrorCode.INTERNAL, Stage.LOAD, {"name": "a value"})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        EngineError(ErrorCode.INTERNAL, Stage.LOAD, {"has space": 1})
