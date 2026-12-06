"""Real-device FIT files (public samples). Skipped until scripts/fetch_public_samples.py has run.

These files come from many devices and firmware versions, so they catch what made-up files can't.
The checks are about behaviour, never about the values inside the files.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from trailden_engine.days import plausible_offset_min
from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.loading import load_bytes
from trailden_engine.pipeline import read_activity
from trailden_engine.readers.fit import decode_fit, utc_offset_min
from trailden_engine.structure import describe

HERE = Path(__file__).parent
MANIFEST = json.loads((HERE / "public_samples.json").read_text())
SAMPLES = HERE / ".public-samples"


def _cases(expect: str) -> list[str]:
    return [name for name, entry in MANIFEST["files"].items() if entry["expect"] == expect]


def _load(name: str) -> bytes:
    path = SAMPLES / name
    if not path.exists():
        pytest.skip("public samples not fetched (run engine/scripts/fetch_public_samples.py)")
    data = path.read_bytes()
    assert hashlib.sha256(data).hexdigest() == MANIFEST["files"][name]["sha256"]
    return data


@pytest.mark.parametrize("name", _cases("activity"))
def test_real_activity_reads(name: str) -> None:
    activity = read_activity(_load(name))
    s = activity.summary
    assert s.sample_count > 0
    assert 0 <= s.timer_s <= s.elapsed_s + 1
    assert len(activity.streams) >= 1
    if s.distance_m is not None:
        assert s.distance_m >= 0
    if s.avg_heart_rate is not None:
        assert 20 < s.avg_heart_rate < 250
    # Our timer time against the device's own, where it states one. Not equal by design (the device
    # may count differently), but far apart would mean we misread pauses.
    device_timer = activity.device_totals.timer_s
    if device_timer and device_timer > 60:
        assert s.timer_s == pytest.approx(device_timer, rel=0.05, abs=30)
    # The offset the watch recorded: none, or one a real zone could have (never its value here).
    assert activity.utc_offset_min is None or plausible_offset_min(activity.utc_offset_min)


def test_real_watches_record_their_offset() -> None:
    """Most of these files carry activity.local_timestamp: the reader must find an offset in some of them."""
    offsets = [utc_offset_min(decode_fit(_load(name)).get("activity_mesgs") or [])
               for name in _cases("activity")]
    assert any(offset is not None for offset in offsets)
    assert all(offset is None or plausible_offset_min(offset) for offset in offsets)


@pytest.mark.parametrize("name", _cases("not_an_activity"))
def test_real_non_activity_is_named_as_such(name: str) -> None:
    with pytest.raises(EngineError) as caught:
        read_activity(_load(name))
    assert caught.value.code == ErrorCode.NOT_AN_ACTIVITY


@pytest.mark.parametrize("name", _cases("error"))
def test_real_broken_file_gives_a_typed_error(name: str) -> None:
    with pytest.raises(EngineError) as caught:
        read_activity(_load(name))
    expected = MANIFEST["files"][name].get("code")
    if expected:
        assert caught.value.code == ErrorCode(expected)


PLAIN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}|[0-9]{1,5}|\(other\)")


def _leaves(node: object) -> list[object]:
    if isinstance(node, dict):
        return [*node.keys(), *(leaf for value in node.values() for leaf in _leaves(value))]
    if isinstance(node, list):
        return [leaf for value in node for leaf in _leaves(value)]
    return [node]


@pytest.mark.parametrize("name", _cases("activity") + _cases("not_an_activity"))
def test_structure_report_holds_only_names_and_counts(name: str) -> None:
    report = describe(load_bytes(_load(name)))
    assert report["format"] == "fit"
    assert report["messages"]
    assert report.pop("engine_version")  # ours, not from the file
    # A position, time, serial number or measurement can only appear as a float, a date or free text.
    # The report may hold plain names, whole-number counts and true/false, nothing else.
    for leaf in _leaves(report):
        if isinstance(leaf, str):
            assert PLAIN_NAME.fullmatch(leaf), leaf
        else:
            assert type(leaf) in (int, bool), type(leaf)
