"""Real-device FIT files (public samples). Skipped until scripts/fetch_public_samples.py has run.

These files come from many devices and firmware versions, so they catch what made-up files can't.
The checks are about behaviour, never about the values inside the files.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from pathlib import Path

import numpy as np
import pytest

from trailden_engine.days import plausible_offset_min
from trailden_engine.display import chart_of, route_of
from trailden_engine.display.route import (
    COUNT_JUMPED,
    COUNT_POSITIONS,
    COUNT_SINGLE,
    CUT_TOP_SPEED_MPS,
    KIND_CUT,
)
from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.geo import haversine_steps
from trailden_engine.load import prepare_activity
from trailden_engine.load.grade import top_speed_for
from trailden_engine.loading import load_bytes
from trailden_engine.pipeline import read_activity
from trailden_engine.pool import LAY_SLACK_S, layout
from trailden_engine.readers.fit import decode_fit, utc_offset_min
from trailden_engine.records import effort_kind, efforts_of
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


@pytest.mark.parametrize("name", _cases("activity"))
def test_real_activity_gives_a_route_and_a_chart(name: str) -> None:
    """Behaviour only: counts, seconds and yes/no. These are other people's recordings, so no assert names a
    position, the activity or a stored dict: a failed one would print it. Each check is a local first."""
    activity = read_activity(_load(name))
    prepared = prepare_activity(activity)
    n = len(activity.streams)
    has_gps = bool(activity.summary.has_gps)

    chart = chart_of(activity, prepared=prepared)
    json.dumps(chart.to_dict(), allow_nan=False)
    buckets, chart_seconds = len(chart), chart.seconds
    clock_runs_on = bool(np.all(np.diff(chart.elapsed_s) > 0))
    never_backwards = chart.distance_m is None or bool(np.all(np.diff(chart.distance_m) >= 0))
    assert 1 <= buckets <= 1000
    assert chart_seconds == n
    assert clock_runs_on
    assert never_backwards  # the cleaned distance

    route = route_of(activity, prepared=prepared)
    json.dumps(route.to_dict(), allow_nan=False)
    has_route = route.has_route
    assert has_route == has_gps
    if route.detail is None or route.overview is None:
        return
    positions = route.counts[COUNT_POSITIONS]
    assert 2 <= route.overview.points <= route.detail.points <= positions + len(route.detail.segments)
    # The jump rule is a second cleaning rule: on a real file it may drop a handful of fixes, not more.
    left_out = route.counts.get(COUNT_JUMPED, 0) + route.counts.get(COUNT_SINGLE, 0)
    assert left_out <= 5 + positions // 500
    assert len(route.overview.segments) == len(route.detail.segments)
    last = -1
    top = top_speed_for(prepared.family)
    for segment in route.detail.segments:
        seconds = segment.seconds
        assert seconds is not None
        assert last <= seconds[0] < seconds[-1] < n  # in the order of time
        last = seconds[-1]
        # No piece of the line is longer than the sport could have covered in its seconds: no straight line
        # across a jump. (That a pause or a wide gap in the recording is never drawn across is proved on the
        # made-up activities, where the recording is known.)
        metres = haversine_steps(np.asarray(segment.lat), np.asarray(segment.lon))
        limit = CUT_TOP_SPEED_MPS if segment.kind == KIND_CUT else top
        plausible = bool(np.all(metres <= limit * np.diff(np.asarray(seconds)) + 1.0))
        assert plausible


def test_real_watches_record_their_offset() -> None:
    """Most of these files carry activity.local_timestamp: the reader must find an offset in some of them."""
    offsets = [utc_offset_min(decode_fit(_load(name)).get("activity_mesgs") or [])
               for name in _cases("activity")]
    assert any(offset is not None for offset in offsets)
    assert all(offset is None or plausible_offset_min(offset) for offset in offsets)


def test_a_real_pool_swim_is_read_from_its_lengths() -> None:
    """The one real lap swim among the samples (a Garmin watch's): its shape is what ``trailden_engine.pool``
    is built on. Behaviour only: counts, yes/no and how values relate, never a value of the recording."""
    data = _load("event_timestamp.fit")
    messages = decode_fit(data)
    lengths = messages["length_mesgs"]
    # A length's own timestamp is written after it ended, and after the next one started: it is not its end.
    ends = [m["start_time"].timestamp() + m["total_elapsed_time"] for m in lengths]
    assert all(m["timestamp"].timestamp() >= end for m, end in zip(lengths, ends, strict=True))
    late = sum(m["timestamp"] > after["start_time"] for m, after in itertools.pairwise(lengths))
    assert late > len(lengths) // 2
    # The next length starts where the one before ended, within the slack, but for one real pause.
    gaps = [after["start_time"].timestamp() - end for after, end in zip(lengths[1:], ends, strict=False)]
    assert sum(abs(gap) > LAY_SLACK_S for gap in gaps) == 1
    assert all(m["start_time"].microsecond == 0 for m in lengths)
    assert messages["session_mesgs"][0]["pool_length_unit"] == "statute"  # a pool in yards, kept in metres

    activity = read_activity(data)
    pool = activity.streams.pool
    assert pool is not None
    assert len(pool.lengths) == len(lengths)
    assert activity.summary.distance_source == "lengths"
    active = sum(1 for length in pool.lengths if length.active)
    assert activity.summary.distance_m == pytest.approx(active * pool.pool_m)
    assert activity.summary.distance_m == pytest.approx(activity.device_totals.distance_m, rel=1e-6)
    assert activity.summary.sample_count == len(activity.track.t)  # the records' own count
    spans = layout(pool)
    assert spans is not None  # laid on the clock
    # The laid clock stays within the slack of the watch's own start stamps: it does not drift.
    assert all(abs(span[0] - length.start) <= LAY_SLACK_S
               for span, length in zip(spans, pool.lengths, strict=True) if span is not None)
    speed = activity.streams.channels["speed"]
    assert float(np.nanmax(speed)) < top_speed_for("swim")  # no second counted twice
    assert float(np.nanmin(speed)) == 0.0  # the rests at the wall
    prepared = prepare_activity(activity)
    assert prepared.speed_source == "lengths"
    assert prepared.jump_metres == 0.0
    found = efforts_of(activity, prepared=prepared)
    assert found.distance_m == pytest.approx(activity.summary.distance_m)
    by_distance = [e for e in found.efforts if effort_kind(e.code) == "distance"]
    assert len(by_distance) == 5  # every swim distance: it is long enough
    # On each distance the race clock is there, and never shorter than swim time.
    assert all(e.race_s is not None and e.race_s >= e.value - 1e-6 for e in by_distance)
    assert any(e.race_s > e.value + 1.0 for e in by_distance)  # the rests show somewhere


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
