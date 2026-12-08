"""FIT field names in the inventory and the ``structure`` report: never chosen by a value.

Garmin's profile has "sub-fields": the decoder adds a second name for a field when ANOTHER field holds a
certain value (``product`` becomes ``garmin_product`` or ``favero_product`` by the manufacturer,
``total_cycles`` becomes ``total_strides`` or ``total_pushes`` by the sport, ``event.data`` becomes
``radar_threat_alert`` by the event). Some sub-fields also expand into more fields (``radar_threat_count``,
``rear_gear_num``). Each of these names tells a value: a brand, a sport, an event. So the inventory and
``structure`` decode with sub-fields off: the field is counted under its own name (``product``,
``total_cycles``, ``data``), and the workout reader, which decodes with sub-fields on, is not touched. Made-up
files only.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from garmin_fit_sdk import Encoder, Profile

from trailden_engine.errors import EngineError
from trailden_engine.inventory import build_inventory
from trailden_engine.loading import load_bytes
from trailden_engine.model import Activity
from trailden_engine.pipeline import read_loaded
from trailden_engine.readers.fit import decode_fit
from trailden_engine.structure import describe

MESG = Profile["mesg_num"]
WHEN = datetime(2031, 7, 15, 6, 0, tzinfo=UTC)
HERE = Path(__file__).parent
PUBLIC = json.loads((HERE / "public_samples.json").read_text())
PUBLIC_DIR = HERE / ".public-samples"


def value_dependent_names() -> dict[str, set[str]]:
    """Per message type, the field names the decoder adds only because another field holds a certain value:
    the sub-fields of Garmin's profile, and the fields their components expand into."""
    names: dict[str, set[str]] = {}
    for message in Profile["messages"].values():
        found = names.setdefault(message["name"], set())
        for field in message["fields"].values():
            for sub in field["sub_fields"]:
                found.add(sub["name"])
                if sub["has_components"]:
                    found.update(message["fields"][number]["name"] for number in sub["components"])
    return names


def activity(manufacturer: str, sport: str, sub_sport: str) -> bytes:
    """An activity whose manufacturer, sport and events each make the decoder add a sub-field."""
    encoder = Encoder()
    encoder.write_mesg({"mesg_num": MESG["FILE_ID"], "type": "activity", "manufacturer": manufacturer,
                        "product": 22, "serial_number": 123456, "time_created": WHEN})
    encoder.write_mesg({"mesg_num": MESG["DEVICE_INFO"], "timestamp": WHEN, "manufacturer": manufacturer,
                        "product": 22, "device_type": 11, "source_type": "antplus"})
    encoder.write_mesg({"mesg_num": MESG["EVENT"], "timestamp": WHEN, "event": "timer",
                        "event_type": "start"})
    encoder.write_mesg({"mesg_num": MESG["EVENT"], "timestamp": WHEN, "event": "radar_threat_alert",
                        "event_type": "marker", "data": 3})
    encoder.write_mesg({"mesg_num": MESG["EVENT"], "timestamp": WHEN, "event": "rear_gear_change",
                        "event_type": "marker", "data": 0x0B1C0203})
    for second in range(30):
        encoder.write_mesg({"mesg_num": MESG["RECORD"], "timestamp": WHEN.replace(second=second),
                            "speed": 3.0, "distance": 3.0 * second, "heart_rate": 120, "cadence": 80})
    end = WHEN.replace(second=30)
    encoder.write_mesg({"mesg_num": MESG["EVENT"], "timestamp": end, "event": "timer",
                        "event_type": "stop_all"})
    encoder.write_mesg({"mesg_num": MESG["SESSION"], "timestamp": end, "start_time": WHEN, "sport": sport,
                        "sub_sport": sub_sport, "total_elapsed_time": 30.0, "total_timer_time": 30.0,
                        "total_distance": 90.0, "total_cycles": 40, "avg_cadence": 80, "max_cadence": 90})
    encoder.write_mesg({"mesg_num": MESG["ACTIVITY"], "timestamp": end, "total_timer_time": 30.0,
                        "num_sessions": 1, "type": "manual", "event": "activity", "event_type": "stop"})
    return bytes(encoder.close())


def monitoring(activity_type: str) -> bytes:
    """A monitoring file: ``cycles`` is named ``steps`` or ``strokes`` by the activity type."""
    encoder = Encoder()
    encoder.write_mesg({"mesg_num": MESG["FILE_ID"], "type": "monitoring_b", "manufacturer": "garmin",
                        "product": 22, "serial_number": 123456, "time_created": WHEN})
    for minute in range(3):
        encoder.write_mesg({"mesg_num": MESG["MONITORING"], "timestamp": WHEN.replace(minute=minute),
                            "activity_type": activity_type, "cycles": 10.0 + minute, "active_time": 60.0})
    return bytes(encoder.close())


ACTIVITIES = {
    "pedals.fit": activity("favero_electronics", "cycling", "road"),
    "watch.fit": activity("garmin", "running", "trail"),
    "chair.fit": activity("garmin", "wheelchair_push_run", "generic"),
    "pool.fit": activity("garmin", "swimming", "lap_swimming"),
}
FILES = {**ACTIVITIES, "walk.fit": monitoring("walking"), "swim.fit": monitoring("swimming")}

# What the reviewer saw (review 1-4, A1), and what the made-up files above add to it.
WORDS = ("favero", "garmin_product", "push", "strides", "strokes", "running_cadence", "swimming_cadence",
         "radar", "gear_change", "rear_gear", "front_gear", "antplus", "steps")


def test_the_made_up_files_really_make_the_decoder_add_sub_fields() -> None:
    """Without this, a clean report would prove nothing."""
    seen: set[str] = set()
    for data in FILES.values():
        for messages in decode_fit(data).values():
            for message in messages:
                seen.update(message)
    for name in ("favero_product", "garmin_product", "total_strides", "total_strokes", "total_pushes",
                 "avg_running_cadence", "avg_swimming_cadence", "avg_push_cadence", "radar_threat_alert",
                 "radar_threat_count", "gear_change_data", "rear_gear_num", "antplus_device_type", "steps",
                 "strokes"):
        assert name in seen, name


def test_no_fit_field_name_in_the_inventory_depends_on_a_value(tmp_path: Path) -> None:
    for name, data in FILES.items():
        (tmp_path / name).write_bytes(data)
    inventory = build_inventory(tmp_path)
    forbidden = value_dependent_names()
    shown: dict[str, set[str]] = {}
    for kind in inventory.fit.types:
        for message in kind.messages:
            shown.setdefault(message.name, set()).update(message.fields)
    for message, fields in shown.items():
        assert not fields & forbidden.get(message, set()), (message, sorted(fields & forbidden[message]))
    text = inventory.to_text() + inventory.to_json()
    for word in WORDS:
        assert word not in text, word
    # The fields are still counted, under their own names: the structure stays readable.
    assert {"manufacturer", "product"} <= shown["file_id"]
    assert {"total_cycles", "avg_cadence", "max_cadence", "sport", "sub_sport"} <= shown["session"]
    assert {"event", "event_type", "data"} <= shown["event"]
    assert {"device_type", "source_type", "product"} <= shown["device_info"]
    assert {"cycles", "activity_type"} <= shown["monitoring"]
    assert (inventory.fit.activities, inventory.fit.activities_read) == (4, 4)


def test_the_structure_report_names_no_field_by_a_value() -> None:
    forbidden = value_dependent_names()
    for data in FILES.values():
        report = describe(load_bytes(data))
        messages = report["messages"]
        assert isinstance(messages, dict)
        for kind, body in messages.items():
            assert not set(body["fields"]) & forbidden.get(kind.removesuffix("_mesgs"), set()), kind
        assert not any(word in json.dumps(report) for word in WORDS)


def test_the_workout_reader_still_decodes_with_sub_fields() -> None:
    """The import path is unchanged: decode_fit's default still adds the sub-fields."""
    messages = decode_fit(ACTIVITIES["watch.fit"])
    assert messages["file_id_mesgs"][0]["garmin_product"] is not None
    assert "total_strides" in messages["session_mesgs"][0]


# ------------------------------------------------------------------ the inventory reads as the import does


def assert_same_apart_from_product(first: Activity, second: Activity) -> None:
    """Every result of the read is the same; only the device's product text may differ (the reader takes it
    from ``garmin_product`` when there is one, else from ``product``)."""
    assert first.identity.sha256 == second.identity.sha256
    for field in ("format", "was_gzipped", "fit_type", "manufacturer", "serial_number", "time_created"):
        assert getattr(first.identity, field) == getattr(second.identity, field), field
    for field in ("sport", "sub_sport", "sport_family", "indoor", "summary", "device_totals",
                  "engine_version", "utc_offset_min"):
        assert getattr(first, field) == getattr(second, field), field
    for one, two in ((first.track.channels, second.track.channels), (first.streams.channels,
                                                                         second.streams.channels)):
        assert sorted(one) == sorted(two)
        for channel in one:
            assert np.array_equal(one[channel], two[channel], equal_nan=True), channel
    assert np.array_equal(first.track.t, second.track.t)
    assert (first.track.active, first.track.dropped) == (second.track.active, second.track.dropped)
    assert np.array_equal(first.streams.active, second.streams.active)
    assert first.streams.start_epoch == second.streams.start_epoch


def read_both_ways(data: bytes) -> tuple[Activity | str, Activity | str]:
    """The import's read (the reader decodes itself) and the inventory's read (messages without
    sub-fields)."""
    results: list[Activity | str] = []
    for sub_fields in (True, False):
        try:
            loaded = load_bytes(data)
            messages = None if sub_fields else decode_fit(loaded.data, expand_sub_fields=False)
            results.append(read_loaded(loaded, messages))
        except EngineError as error:
            results.append(error.code.value)
    return results[0], results[1]


@pytest.mark.parametrize("name", sorted(ACTIVITIES))
def test_the_inventory_reads_a_made_up_activity_as_the_import_does(name: str) -> None:
    imported, inventoried = read_both_ways(ACTIVITIES[name])
    assert isinstance(imported, Activity)
    assert isinstance(inventoried, Activity)
    assert_same_apart_from_product(imported, inventoried)
    assert math.isclose(imported.summary.elapsed_s, 30.0, abs_tol=1)


@pytest.mark.parametrize("name", sorted(PUBLIC["files"]))
def test_the_inventory_reads_a_public_sample_as_the_import_does(name: str) -> None:
    path = PUBLIC_DIR / name
    if not path.exists():
        pytest.skip("public samples not fetched (run engine/scripts/fetch_public_samples.py)")
    imported, inventoried = read_both_ways(path.read_bytes())
    if isinstance(imported, str) or isinstance(inventoried, str):
        assert imported == inventoried
    else:
        assert_same_apart_from_product(imported, inventoried)
