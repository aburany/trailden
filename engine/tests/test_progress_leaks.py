"""What the progress code prints when it is logged, or when it fails, holds nothing of the athlete.

Marks (a heart rate, a speed, a date, a serial number) are planted in a made-up workout. They must not turn
up in any ``repr`` nor in any error; stored results leave through ``to_dict()`` alone."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from progress_helpers import history, steady_run

from trailden_engine.errors import EngineError
from trailden_engine.model import Activity, PoolLength, PoolSwim
from trailden_engine.progress.answer import AGAINST_YEAR, Comparison, Reason, follow
from trailden_engine.progress.markers import ActivityMarkers, Marker, markers_of
from trailden_engine.progress.model import Change, Fit, ModelSettings, seen_of
from trailden_engine.progress.settings import RUN_HR
from trailden_engine.readers.fit import power_meter
from trailden_engine.testing.arrays import make_activity

MARKS = ("167", "3.21", "3217", "2033", "987650123", "456789012", "strap", "-3.5", "04:44", "feedbeef",
         "33.33", "breaststroke")


def _planted() -> Activity:
    run = steady_run(start=datetime(2033, 3, 1, 4, 44, tzinfo=UTC), heart_rate=167.0, speed=3.217)
    identity = replace(run.identity, manufacturer="acme", product=9, serial_number=987650123)
    return replace(run, identity=identity, hr_sensor="strap", power_meter="feedbeef" * 2)


def _swim() -> Activity:
    made = make_activity(sport="swimming", sub_sport="lap_swimming", seconds=1400, has_gps=False,
                         start=datetime(2033, 3, 1, 4, 44, tzinfo=UTC))
    lengths = tuple(PoolLength(True, 0.0, 33.333, 33.333, "breaststroke") for _ in range(40))
    return replace(made, streams=replace(made.streams, pool=PoolSwim(100 / 3, "metric", lengths)))


def clean(text: str) -> None:
    for mark in MARKS:
        assert mark not in text, "a planted value came out"


def test_no_print_of_a_result_holds_a_value() -> None:
    activity = _planted()
    made = markers_of(activity)
    assert made.markers[0].output == pytest.approx(3.217)  # the marks are really there ...
    assert "2033" in str(made.to_dict())
    for thing in (activity, made, made.markers[0], (made,), {"a": made}):  # ... and don't print
        clean(repr(thing))
        clean(str(thing))
    swim = _swim()
    assert swim.streams.pool is not None
    swum = markers_of(swim)
    assert swum.markers[0].group == "33.33|breaststroke"
    for thing in (swim, swim.streams.pool, swim.streams.pool.lengths[0], swum, swum.markers[0]):
        clean(repr(thing))
    word = power_meter([{"antplus_device_type": "bike_power", "manufacturer": "acme",
                         "serial_number": 456789012}])
    clean(str(word))
    many = history(lambda _d: 0.0, [float(d) for d in range(0, 500, 4)])
    followed = follow(many)
    answer = followed.answer("run", datetime(2031, 5, 20, tzinfo=UTC))
    change = answer.comparisons[0].change
    assert change is not None
    for thing in (followed, answer, answer.comparisons, answer.comparisons[0].reasons, answer.level,
                  answer.notes, answer.level.points if answer.level else None):
        text = repr(thing)
        assert "2031" not in text
        assert "2030" not in text
        assert f"{change:.2f}" not in text
        assert "same" not in text
    numbers = ModelSettings().kinds[RUN_HR]
    seen = seen_of([1.0], [-3.217], [1.0], [{}], ["strap"], [0.1], numbers)
    fit = Fit(seen, numbers, ModelSettings())
    for thing in (seen, fit, Change(3.217, 1.0, 0.0, 0.0, seen.day)):
        clean(repr(thing))


@pytest.mark.parametrize("fail", [
    lambda a, d: markers_of(replace(a, sport_family="ride"), prepared=_prepared(a)),
    lambda a, d: ActivityMarkers.from_dict({**d, "start": "2033-03-01 at 04:44"}),
    lambda a, d: ActivityMarkers.from_dict({**d, "family": "987650123"}),
    lambda a, d: ActivityMarkers.from_dict({**d, "markers": [{"kind": "3.217"}]}),
    lambda a, d: Marker("run_hr", 3.217, -167.0, 167.0, 1.0, 1.0, {}),
    lambda a, d: Reason("167", {}),
    lambda a, d: Comparison.from_dict({"against": "2033"}),
    lambda a, d: follow([ActivityMarkers.from_dict(d)]).compare(
        "987650123", a.summary.start_time, AGAINST_YEAR),
])
def test_no_error_holds_a_value(fail: Any) -> None:
    activity = _planted()
    told = markers_of(activity).to_dict()
    with pytest.raises(EngineError) as caught:
        fail(activity, told)
    error = caught.value
    clean(str(error))
    clean(repr(error))


def _prepared(activity: Activity) -> Any:
    from trailden_engine.load import prepare_activity
    return prepare_activity(activity)
