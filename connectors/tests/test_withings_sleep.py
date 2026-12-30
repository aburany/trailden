"""The list of nights: what is asked for, and what of an answer is believed. Without a server."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Any

import pytest
from test_withings import NOW, Server, client, ok

from trailden_connectors.errors import ErrorCode
from trailden_connectors.form import FormReply
from trailden_connectors.withings import NIGHT_FIELDS, SLEEP_PATH, NightPage, WithingsError

END = int(NOW.timestamp()) - 6 * 3600
START = END - 8 * 3600
DATA = {"total_timeinbed": 28800, "total_sleep_time": 25200, "lightsleepduration": 14400,
        "deepsleepduration": 5400, "remsleepduration": 5400, "wakeupduration": 3600, "wakeupcount": 3,
        "out_of_bed_count": 1, "sleep_latency": 720, "hr_average": 51, "hr_min": 44, "rr_average": 14,
        "snoring": 600, "rmssd_start_avg": 41.26, "rmssd_end_avg": 55, "sleep_score": 81,
        "apnea_hypopnea_index": 7}


def night(number: int = 9001, **changes: Any) -> dict[str, Any]:
    data = {name: value for name, value in {**DATA, **changes.pop("data", {})}.items() if value is not None}
    return {"id": number, "timezone": "Europe/Budapest", "model": 32, "model_id": 63, "startdate": START,
            "enddate": END, "date": "2026-12-20", "created": END, "modified": END + 60,
            "hash_deviceid": "DEVICEMARKER", "completed": True, "data": data, **changes}


def listed(*entries: Any, **more: Any) -> NightPage:
    server = Server()
    server.answers[SLEEP_PATH] = ok({"series": list(entries), **more})
    return client(server).nights("ACCESSMARKER1", changed_since=NOW)


def kinds(page: NightPage) -> dict[str, int]:
    return {"nights": len(page.nights), "others": len(page.others), "unread": len(page.unread),
            "empty": page.empty, "unnamed": page.unnamed, "unfinished": page.unfinished, "odd": page.odd}


NOTHING = dict.fromkeys(("nights", "others", "unread", "empty", "unnamed", "unfinished", "odd"), 0)


def test_only_what_is_used_is_asked_for() -> None:
    server = Server()
    server.answers[SLEEP_PATH] = ok({"series": []})
    client(server).nights("ACCESSMARKER1", days=(date(2026, 1, 1), date(2026, 1, 7)), offset=300)
    client(server).nights("ACCESSMARKER1", changed_since=NOW)
    fields = ",".join(theirs for theirs, *_ in NIGHT_FIELDS.values())
    assert [form for _, form, _ in server.asked] == [
        {"action": "getsummary", "data_fields": fields, "startdateymd": "2026-01-01",
         "enddateymd": "2026-01-07", "offset": "300"},
        {"action": "getsummary", "data_fields": fields, "lastupdate": str(int(NOW.timestamp()))}]
    assert {header["Authorization"] for _, _, header in server.asked} == {"Bearer ACCESSMARKER1"}
    for word in ("score", "apnea", "breathing_disturbances", "index", "temperature"):
        assert word not in fields
    with pytest.raises(ValueError, match="a moment, or two days"):
        client(server).nights("ACCESSMARKER1")


def test_a_night_in_our_words() -> None:
    page = listed(night())
    assert kinds(page) == {**NOTHING, "nights": 1}
    [one] = page.nights
    assert (one.number, one.zone, one.changed) == (9001, "Europe/Budapest", END + 60)
    assert (one.start, one.end) == (datetime.fromtimestamp(START, UTC), datetime.fromtimestamp(END, UTC))
    assert asdict(one.measured) == {
        "asleep_s": 25200, "in_bed_s": 28800, "light_s": 14400, "deep_s": 5400, "rem_s": 5400,
        "awake_s": 3600, "wake_ups": 3, "got_up": 1, "to_sleep_s": 720, "heart_rate": 51.0,
        "lowest_heart_rate": 44.0,
        "breathing": 14.0, "snoring_s": 600, "hrv_start": 41.3, "hrv_end": 55.0}


@pytest.mark.parametrize(("device", "kind"), [
    ({"model": 16, "model_id": 93}, "others"), ({"model": 16, "model_id": 63}, "others"),
    ({"model": 32, "model_id": 93}, "others"), ({"model": 32, "model_id": 64}, "others"),
    ({"model": 32, "model_id": 60}, "nights"), ({"model": 32, "model_id": 61}, "nights"),
    ({"model": 32, "model_id": None}, "nights"),  # "a Sleep Monitor", whatever its number
    ({"model": "32"}, "unread"), ({"model": None}, "unread"), ({"model_id": "63"}, "unread"),
])
def test_only_the_mats_nights_are_nights(device: dict[str, Any], kind: str) -> None:
    assert kinds(listed(night(**device))) == {**NOTHING, kind: 1, **({"odd": 1} if kind == "unread" else {})}


@pytest.mark.parametrize("odd", [
    {"startdate": None}, {"startdate": END}, {"startdate": END + 5}, {"startdate": END - 90_000},
    {"startdate": "1700000000"}, {"enddate": int(NOW.timestamp()) + 90_000}, {"enddate": True},
    {"data": None}, {"data": "x"}, {"data": {"total_sleep_time": "25200"}},
    {"data": {"total_sleep_time": -1}},
    {"data": {"total_sleep_time": 90_000}}, {"data": {"total_sleep_time": True}},
])
def test_a_night_that_cannot_be_is_left_out_alone(odd: dict[str, Any]) -> None:
    broken = {**night(9002), **odd}
    if isinstance(odd.get("data"), dict):
        broken["data"] = {**DATA, **odd["data"]}
    page = listed(night(), broken, night(9003))
    assert kinds(page) == {**NOTHING, "nights": 2, "unread": 1, "odd": 1}
    assert page.unread == (9002,)


@pytest.mark.parametrize("entry", [None, [], "x", {}, {"id": "9001"}, {"id": 0}, {"id": True}])
def test_an_entry_without_an_id_is_counted(entry: Any) -> None:
    assert kinds(listed(entry, night())) == {**NOTHING, "nights": 1, "unnamed": 1, "odd": 1}


@pytest.mark.parametrize("data", [{}, [], {"total_sleep_time": 0, "total_timeinbed": 900}, {"hr_min": 50}])
def test_nobody_slept_or_the_numbers_are_gone(data: Any) -> None:
    assert kinds(listed({**night(), "data": data})) == {**NOTHING, "empty": 1}


def test_a_number_that_cannot_be_is_left_out_and_the_night_stays() -> None:
    odd = {"hr_average": 0, "hr_min": 999, "rr_average": "14", "wakeupcount": -1, "deepsleepduration": True,
           "rmssd_start_avg": 0, "rmssd_end_avg": None}
    [one] = listed(night(data=odd)).nights
    lost = {name for name, value in asdict(one.measured).items() if value is None}
    assert lost == {"heart_rate", "lowest_heart_rate", "breathing", "wake_ups", "deep_s", "hrv_start",
                    "hrv_end"}
    server = Server()
    text = json.dumps({"status": 0, "body": {"series": [night()]}}).replace("41.26", "NaN").replace(
        '"hr_min": 44', '"hr_min": Infinity')
    server.answers[SLEEP_PATH] = FormReply(200, text.encode())
    [one] = client(server).nights("ACCESSMARKER1", changed_since=NOW).nights
    assert (one.measured.hrv_start, one.measured.lowest_heart_rate) == (None, None)
    assert one.measured.heart_rate == 51


def test_a_night_that_goes_on_waits_but_not_for_ever() -> None:
    assert kinds(listed(night(completed=False))) == {**NOTHING, "unread": 1, "unfinished": 1}
    old = 13 * 3600
    assert kinds(listed(night(completed=False, startdate=START - old, enddate=END - old))) == {
        **NOTHING, "nights": 1}
    assert kinds(listed(night(completed=None))) == {**NOTHING, "nights": 1}


@pytest.mark.parametrize("zone", [None, "", 7, "Europe/Budapest'; --", "x" * 41, "Köln"])
def test_a_zone_that_is_no_name_is_none(zone: Any) -> None:
    assert listed(night(timezone=zone)).nights[0].zone is None


@pytest.mark.parametrize("body", [{}, {"series": None}, {"series": {}}, {"series": [], "more": True},
                                  {"series": [], "more": True, "offset": 0}])
def test_another_shape_is_refused(body: dict[str, Any]) -> None:
    server = Server()
    server.answers[SLEEP_PATH] = ok(body)
    with pytest.raises(WithingsError) as refused:
        client(server).nights("ACCESSMARKER1", changed_since=NOW)
    assert (refused.value.code, refused.value.stage) == (ErrorCode.BAD_RESPONSE, "nights")


def test_more_nights_say_where_to_go_on() -> None:
    assert listed(more=True, offset=300).next_offset == 300
    assert listed(more=False, offset=0).next_offset is None


def test_a_question_withings_does_not_take_is_no_lost_login() -> None:
    """The status numbers mean for this list what they mean for the weights'."""
    for number, code in ((503, "http_error"), (277, "forbidden"), (401, "token_rejected"),
                         (601, "rate_limited"), (522, "service_unavailable")):
        server = Server()
        server.answers[SLEEP_PATH] = ok({}, number)
        with pytest.raises(WithingsError) as refused:
            client(server).nights("ACCESSMARKER1", changed_since=NOW)
        assert (refused.value.code.value, refused.value.number) == (code, number)


def test_nothing_of_a_night_is_in_a_repr() -> None:
    said = repr(listed(night(), night(9002, model=16), night(9003, startdate=None)))
    for private in ("9001", "9002", "9003", "25200", "Budapest", "2026", str(END)):
        assert private not in said
