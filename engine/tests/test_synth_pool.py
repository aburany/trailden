"""The made-up file maker's pool swim (``synth``): ``length`` messages and the pool's length, written on
request, and nothing new written without it. The swim check's tests count from these files (web tests)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from trailden_engine.readers.fit import decode_fit
from trailden_engine.testing.synth import Leg, Pause, Scenario, pool_lengths, to_fit

START = datetime(2026, 2, 3, 7, 0, tzinfo=UTC)


def pool(parts: tuple[Leg | Pause, ...], **extra: Any) -> Scenario:
    return Scenario(parts, "swimming", "lap_swimming", start=START, origin=None, start_altitude_m=None,
                    **extra)


def test_pool_lengths_makes_a_leg_per_length_and_a_still_leg_per_rest() -> None:
    legs = pool_lengths(5, 25.0, 20, rest_every=2, rest_s=15, heart_rate=130)
    assert [(leg.duration_s, leg.speed_mps) for leg in legs] == [
        (20, 1.25), (20, 1.25), (15, 0.0), (20, 1.25), (20, 1.25), (15, 0.0), (20, 1.25)]
    assert all(leg.heart_rate == 130 for leg in legs)
    assert pool_lengths(3, 50.0, 40) == (Leg(40, 1.25), Leg(40, 1.25), Leg(40, 1.25))  # no rests asked for
    assert pool_lengths(2, 25.0, 20, rest_every=1, rest_s=10)[-1] == Leg(20, 1.25)  # never after the last
    with pytest.raises(ValueError, match="lengths"):
        pool_lengths(0, 25.0, 20)
    with pytest.raises(ValueError, match="lengths"):
        pool_lengths(2, 25.0, 0)


def test_lengths_and_the_pool_length_are_written_when_asked_for() -> None:
    parts = (*pool_lengths(3, 22.86, 20, rest_every=2, rest_s=15), Pause(60), Leg(20, 22.86 / 20))
    messages = decode_fit(to_fit(pool(parts, lengths=True, pool_length_m=22.86, pool_length_unit="statute",
                                      device_distance=False)))
    lengths = messages["length_mesgs"]
    # A length per leg, in order: the still leg is an idle length; the pause (timer stopped) writes none.
    assert [length["length_type"] for length in lengths] == ["active", "active", "idle", "active", "active"]
    assert [length["message_index"] for length in lengths] == [0, 1, 2, 3, 4]
    starts = [0, 20, 40, 55, 135]
    assert [length["start_time"] for length in lengths] == [START + timedelta(seconds=s) for s in starts]
    assert [length["timestamp"] for length in lengths] == [START + timedelta(seconds=s + d)
                                                           for s, d in zip(starts, (20, 20, 15, 20, 20),
                                                                           strict=True)]
    assert [length["total_timer_time"] for length in lengths] == [20.0, 20.0, 15.0, 20.0, 20.0]
    assert [length["total_elapsed_time"] for length in lengths] == [20.0, 20.0, 15.0, 20.0, 20.0]
    assert lengths[0]["avg_speed"] == pytest.approx(22.86 / 20, abs=1e-3)
    assert "avg_speed" not in lengths[2]
    session = messages["session_mesgs"][0]
    assert session["pool_length"] == pytest.approx(22.86)
    assert session["pool_length_unit"] == "statute"
    assert (session["num_lengths"], session["num_active_lengths"]) == (5, 4)
    # Without the records' distance, as asked: no record carries one.
    assert all("distance" not in record for record in messages["record_mesgs"])


def test_nothing_new_is_written_unless_asked() -> None:
    plain = decode_fit(to_fit(pool(pool_lengths(4, 25.0, 20))))
    assert not plain.get("length_mesgs")
    session = plain["session_mesgs"][0]
    assert "pool_length" not in session
    assert "num_lengths" not in session
    assert all("distance" in record for record in plain["record_mesgs"])
    # The pool length alone (no lengths), and lengths alone (no pool length).
    only_pool = decode_fit(to_fit(pool(pool_lengths(4, 50.0, 40), pool_length_m=50.0)))
    assert only_pool["session_mesgs"][0]["pool_length"] == pytest.approx(50.0)
    assert only_pool["session_mesgs"][0]["pool_length_unit"] == "metric"
    assert not only_pool.get("length_mesgs")
    only_lengths = decode_fit(to_fit(pool(pool_lengths(4, 50.0, 40), lengths=True)))
    assert len(only_lengths["length_mesgs"]) == 4
    assert "pool_length" not in only_lengths["session_mesgs"][0]


def test_lengths_as_a_real_watch_writes_them_only_when_asked() -> None:
    parts = (*pool_lengths(2, 25.0, 20), Leg(10, 0.0), Pause(30), Leg(20, 1.25))
    asked = pool(parts, lengths=True, pool_length_m=25.0, length_times_s=(19.6, 20.9, 9.5, 20.25),
                 length_stamp_late_s=7)
    lengths = decode_fit(to_fit(asked))["length_mesgs"]
    # Each length follows the one before on its real time; its start is the nearest whole second. After the
    # pause (the timer stopped) the next one starts on its leg's own second: 20 + 20 + 10 + 30.
    assert [(m["start_time"] - START).total_seconds() for m in lengths] == [0, 20, 41, 80]  # 0, 19.6, 40.5
    assert [m["total_elapsed_time"] for m in lengths] == pytest.approx([19.6, 20.9, 9.5, 20.25], abs=1e-3)
    assert [m["total_timer_time"] for m in lengths] == pytest.approx([19.6, 20.9, 9.5, 20.25], abs=1e-3)
    # The message is written 7 s after the length's end (rounded up to a whole second).
    assert [(m["timestamp"] - START).total_seconds() for m in lengths] == [27, 48, 57, 108]
    # Fields left out of every length; and records without a speed.
    bare = decode_fit(to_fit(pool(parts, lengths=True, lengths_without=("start_time", "total_timer_time"),
                                  device_speed=False)))
    assert all("start_time" not in m and "total_timer_time" not in m for m in bare["length_mesgs"])
    assert all("total_elapsed_time" in m and "timestamp" in m for m in bare["length_mesgs"])
    assert all("speed" not in record and "enhanced_speed" not in record for record in bare["record_mesgs"])
    # With the defaults nothing of this is written differently: the same bytes as a scenario that names them.
    plain = pool(parts, lengths=True, pool_length_m=25.0)
    assert plain.length_times_s is None
    assert (plain.length_stamp_late_s, plain.lengths_without, plain.device_speed) == (0, (), True)
    by_default = decode_fit(to_fit(plain))["length_mesgs"]
    assert [(m["start_time"] - START).total_seconds() for m in by_default] == [0, 20, 40, 80]
    assert [(m["timestamp"] - START).total_seconds() for m in by_default] == [20, 40, 50, 100]
    assert all("speed" in record for record in decode_fit(to_fit(plain))["record_mesgs"])
