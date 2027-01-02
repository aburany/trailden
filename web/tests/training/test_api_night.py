"""One view of a night from the mat and the ResMed machine (``GET sleep/night``, ``training/night_page.py``),
and the machine's nights on the page "Sleep" and in its months. Every night is made up."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from io import StringIO
from typing import Any

import pytest
from api_helpers import ApiClient
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from withings_world import START, night, seal_nights

from trailden_web.core.models import Athlete
from trailden_web.training import changes_read
from trailden_web.training.models import MachineNight, MatNight

pytestmark = pytest.mark.django_db
TODAY = date(2026, 12, 20)
DAY = timedelta(days=1)
MIN, HOUR = 60, 3600
USUALS = {"use_s", "put_on", "per_hour", "leak_median", "leak_95", "obstructive_apnea", "central_apnea",
          "apnea", "hypopnea", "arousal"}


def at(text: str) -> datetime:
    """In UTC; Budapest is an hour ahead in December."""
    return datetime.fromisoformat(f"{text}+00:00")


def machine(athlete: Athlete, day: date, began: datetime, uses: list[list[int]], *, whole: bool = True,
            events: dict[str, list[list[int]]] | None = None, **more: Any) -> MachineNight:
    found = events or {}
    counted = sum(len(spans) for kind, spans in found.items() if kind != "arousal")
    return MachineNight(
        athlete=athlete, day=day, began_at=began, use_s=sum(length for _, length in uses), whole=whole,
        counted=counted, uses=uses, events=found,
        **{"leak_median": 1.2, "leak_95": 14.4, "machine_per_hour": 0.5, "machine_use_min": 400, **more})


def store(*rows: MachineNight) -> None:
    MachineNight.objects.bulk_create(rows)


def ordinary(athlete: Athlete, days_ago: int, *, hours: int = 7, hypopneas: int = 7) -> MachineNight:
    day = TODAY - days_ago * DAY
    return machine(athlete, day, at(f"{day - DAY}T22:00:00"), [[0, hours * HOUR]],
                   events={"hypopnea": [[600 * (n + 1), 20] for n in range(hypopneas)]})


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, answer.content
    return json.loads(answer.content)


def view(api: ApiClient, day: date = TODAY) -> Any:
    return body(api.get("sleep/night", day=day.isoformat()))


@pytest.fixture(autouse=True)
def _the_clock(clock_at: Callable[[datetime], None]) -> None:
    clock_at(START)  # Sunday 20 December 2026, 9:00 in Budapest


def spans(of: list[dict[str, Any]]) -> list[tuple[int, int]]:
    return [(one["at_s"], one["length_s"]) for one in of]


# ------------------------------------------------------------------ one line for both


def test_the_mat_and_the_machine_on_one_line(api: ApiClient, owner: Athlete) -> None:
    """In bed 23:10 to 7:05 (22:10 to 6:05 UTC), asleep after 20 minutes. The mask on at 23:21:30 for three
    hours, again after ten minutes for four hours."""
    seal_nights(owner, night(1, at("2026-12-19T22:10:00"), at("2026-12-20T06:05:00"), to_sleep_s=20 * MIN))
    second = 3 * HOUR + 10 * MIN
    store(machine(owner, TODAY, at("2026-12-19T22:21:30"), [[0, 3 * HOUR], [second, 4 * HOUR]], events={
        "hypopnea": [[4000, 21], [second + 100, 30]], "arousal": [[4100, 9]]}))
    found = view(api)
    line = found["line"]
    assert (line["start"], line["length_s"]) == ("2026-12-19T23:00:00+01:00", 8 * HOUR + 15 * MIN)
    assert [(one["at_s"], one["clock"]) for one in line["hours"]] == [
        (n * HOUR, f"{(23 + n) % 24:02}:00") for n in range(9)]
    assert spans(line["in_bed"]) == [(10 * MIN, 7 * HOUR + 55 * MIN)]
    assert (line["in_bed"][0]["start"], line["in_bed"][0]["end"]) == (
        "2026-12-19T23:10:00+01:00", "2026-12-20T07:05:00+01:00")
    assert (line["asleep_at_s"], line["asleep_at"]) == (30 * MIN, "2026-12-19T23:30:00+01:00")
    on = 21 * MIN + 30
    assert spans(line["mask"]) == [(on, 3 * HOUR), (on + second, 4 * HOUR)]
    of = found["machine"]
    assert (of["use_s"], of["put_on"], of["whole"], of["per_hour"]) == (7 * HOUR, 2, True, 0.3)
    assert (of["leak_median"], of["leak_95"], of["apart"]) == (1.2, 14.4, [])
    # The time the machine wrote is an event's end: each is drawn from its length before it.
    assert of["events"] == [
        {"kind": "hypopnea", "start": "2026-12-20T00:27:49+01:00", "length_s": 21, "at_s": on + 3979},
        {"kind": "arousal", "start": "2026-12-20T00:29:41+01:00", "length_s": 9, "at_s": on + 4091},
        {"kind": "hypopnea", "start": "2026-12-20T02:32:40+01:00", "length_s": 30, "at_s": on + second + 70}]
    assert [(one["kind"], one["counted"], one["events"], one["per_hour"]) for one in of["kinds"]] == [
        ("obstructive_apnea", True, 0, 0.0), ("central_apnea", True, 0, 0.0), ("apnea", True, 0, 0.0),
        ("hypopnea", True, 2, 0.3), ("arousal", False, 1, 0.1)]
    assert (of["on_after_s"], of["off_before_s"]) == (11 * MIN + 30, 33 * MIN + 30)
    last = body(api.get("sleep"))["last"]
    assert last.pop("remark")["nights"] == 0
    assert found["mat"] == last  # the mat's part is the page's, without its line on what was unusual
    assert (found["mat_since"], found["machine_until"]) == ("2026-12-20", "2026-12-20")
    assert found["unreadable"] == 0


def test_a_machine_an_hour_off_is_seen(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(machine(owner, TODAY, at("2026-12-19T23:05:00"), [[0, 7 * HOUR + 50 * MIN]]))
    found = view(api)
    assert (found["machine"]["on_after_s"], found["machine"]["off_before_s"]) == (65 * MIN, -55 * MIN)
    [in_bed], [mask] = found["line"]["in_bed"], found["line"]["mask"]
    assert (mask["at_s"] - in_bed["at_s"], found["line"]["length_s"]) == (65 * MIN, 9 * HOUR)


def test_a_night_in_two_parts_has_two_times_in_bed(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T01:00:00")),
                night(2, at("2026-12-20T01:40:00"), at("2026-12-20T06:00:00")))
    store(ordinary(owner, 0))
    assert spans(view(api)["line"]["in_bed"]) == [(0, 3 * HOUR),
                                           (3 * HOUR + 40 * MIN, 4 * HOUR + 20 * MIN)]


def test_the_night_the_clocks_change(api: ApiClient, owner: Athlete) -> None:
    """25 October 2026: 23:00 to 7:00 is nine hours, and 2:00 comes twice."""
    day = date(2026, 10, 25)
    seal_nights(owner, night(1, at("2026-10-24T21:00:00"), at("2026-10-25T06:00:00")))
    store(machine(owner, day, at("2026-10-24T21:00:00"), [[0, 9 * HOUR]]))
    line = view(api, day)["line"]
    assert [one["clock"] for one in line["hours"]] == [
        "23:00", "00:00", "01:00", "02:00", "02:00", "03:00", "04:00", "05:00", "06:00", "07:00"]
    assert (line["length_s"], spans(line["mask"]), spans(line["in_bed"])) == (
        9 * HOUR, [(0, 9 * HOUR)], [(0, 9 * HOUR)])


def test_the_line_is_on_the_clock_of_where_he_slept(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, night(1, at("2026-12-20T04:00:00"), at("2026-12-20T12:00:00"),
                             zone="America/New_York"))
    store(machine(owner, TODAY, at("2026-12-20T04:10:00"), [[0, 7 * HOUR]], events={"apnea": [[600, 10]]}))
    found = view(api)
    assert found["line"]["start"] == "2026-12-19T23:00:00-05:00"
    assert found["line"]["hours"][1]["clock"] == "00:00"
    assert found["machine"]["events"][0]["start"] == "2026-12-19T23:19:50-05:00"


def test_a_nap_the_afternoon_before_counts_and_is_not_on_the_line(api: ApiClient, owner: Athlete) -> None:
    """The machine's day goes from noon to noon. A break of three hours in the night is on the line."""
    nap = at("2026-12-19T13:00:00")
    evening, morning = 9 * HOUR, 15 * HOUR  # 22:00 and 4:00 UTC
    store(machine(owner, TODAY, nap, [[0, 40 * MIN], [evening, 3 * HOUR], [morning, HOUR]],
                  events={"apnea": [[600, 15], [evening + 600, 15]]}))
    found = view(api)
    assert found["line"]["start"] == "2026-12-19T23:00:00+01:00"
    assert spans(found["line"]["mask"]) == [(0, 3 * HOUR), (6 * HOUR, HOUR)]
    of = found["machine"]
    assert of["apart"] == [{"start": "2026-12-19T14:00:00+01:00", "end": "2026-12-19T14:40:00+01:00"}]
    assert (of["use_s"], of["put_on"]) == (4 * HOUR + 40 * MIN, 3)
    assert [one["at_s"] for one in of["events"]] == [None, 585]


def test_a_use_far_from_the_rest_is_on_the_line_when_he_was_in_bed(api: ApiClient, owner: Athlete) -> None:
    """The mask lay beside him from 1:00 to 5:30."""
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(machine(owner, TODAY, at("2026-12-19T22:00:00"), [[0, 2 * HOUR], [int(6.5 * HOUR), HOUR]]))
    found = view(api)
    assert (len(found["line"]["mask"]), found["machine"]["apart"]) == (2, [])
    MatNight.objects.all().delete()
    assert (len(view(api)["line"]["mask"]), len(view(api)["machine"]["apart"])) == (1, 1)


def test_recordings_that_overlap_are_each_drawn(api: ApiClient, owner: Athlete) -> None:
    """And said: the machine's clock was set in between. The hours count both, as the machine's do."""
    store(machine(owner, TODAY, at("2026-12-19T22:00:00"), [[0, 3 * HOUR], [2 * HOUR, 4 * HOUR]]),
          machine(owner, TODAY - DAY, at("2026-12-18T22:00:00"), [[0, 3 * HOUR], [3 * HOUR - 50, HOUR]]))
    found = view(api)
    assert spans(found["line"]["mask"]) == [(0, 3 * HOUR), (2 * HOUR, 4 * HOUR)]
    assert (found["machine"]["overlap"], found["machine"]["use_s"]) == (True, 7 * HOUR)
    assert view(api, TODAY - DAY)["machine"]["overlap"] is False  # under a minute


def test_an_event_just_after_the_mask_came_off_is_drawn(api: ApiClient, owner: Athlete) -> None:
    """A recording counts in whole minutes, its events don't. The night's own is never the nap's."""
    nap, evening = at("2026-12-19T13:00:00"), 9 * HOUR
    end = evening + 7 * HOUR
    store(machine(owner, TODAY, nap, [[0, 40 * MIN], [evening, 7 * HOUR]], events={
        "central_apnea": [[end + 38, 15]], "apnea": [[40 * MIN + 30, 12]]}))
    found = view(api)
    assert [(one["kind"], one["at_s"]) for one in found["machine"]["events"]] == [
        ("apnea", None), ("central_apnea", 7 * HOUR + 23)]
    assert found["line"]["length_s"] == 7 * HOUR + 15 * MIN  # the event is on it


def test_an_event_of_a_recording_that_is_lost_is_drawn_where_it_was(api: ApiClient, owner: Athlete) -> None:
    store(machine(owner, TODAY, at("2026-12-19T22:00:00"), [[0, HOUR]], whole=False,
                  events={"apnea": [[3 * HOUR, 20]]}))
    found = view(api)
    assert (found["machine"]["events"][0]["at_s"], found["line"]["length_s"]) == (3 * HOUR - 20, 3 * HOUR)


def test_an_event_far_from_the_line_does_not_widen_it(api: ApiClient, owner: Athlete) -> None:
    """The nap's recording is lost, its event file isn't."""
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(machine(owner, TODAY, at("2026-12-19T22:00:00"), [[0, 8 * HOUR]], whole=False,
                  events={"apnea": [[-9 * HOUR, 15], [600, 15]]}))
    found = view(api)
    assert (found["line"]["length_s"], [one["at_s"] for one in found["machine"]["events"]]) == (
        8 * HOUR, [None, 585])


def test_the_nights_events_are_not_the_naps_when_the_night_is_lost(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(machine(owner, TODAY, at("2026-12-19T13:00:00"), [[0, 40 * MIN]], whole=False, machine_use_min=460,
                  events={"apnea": [[600, 15], [11 * HOUR, 15]]}))
    found = view(api)
    assert (found["line"]["mask"], [one["at_s"] for one in found["machine"]["events"]]) == (
        [], [None, 2 * HOUR - 15])
    MatNight.objects.all().delete()  # the line is the nap's: the night's event is too far from it
    assert [one["at_s"] is None for one in view(api)["machine"]["events"]] == [False, True]


def test_nothing_is_said_of_when_the_mask_came_off_with_recordings_missing(api: ApiClient, owner: Athlete
                                                                           ) -> None:
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(machine(owner, TODAY, at("2026-12-19T22:05:00"), [[0, 3 * HOUR]], whole=False, machine_use_min=460))
    of = view(api)["machine"]
    assert (of["on_after_s"], of["off_before_s"]) == (None, None)


def test_a_card_copied_between_the_nap_and_the_night(api: ApiClient, owner: Athlete) -> None:
    """Its last night is the nap alone; it says so until the next copy, or until a later night is there."""
    store(machine(owner, TODAY, at("2026-12-19T13:00:00"), [[0, 40 * MIN]]), ordinary(owner, 1))
    assert view(api)["machine"]["before_the_night"] is True
    assert view(api, TODAY - DAY)["machine"]["before_the_night"] is False
    store(ordinary(owner, -1))
    assert view(api)["machine"]["before_the_night"] is False  # he slept without the mask
    assert view(api, TODAY + DAY)["machine"]["before_the_night"] is False


def test_a_nap_with_the_mask_and_none_at_night(api: ApiClient, owner: Athlete) -> None:
    """The line is the time in bed; the nap is named, and nothing is said of how far the two are apart."""
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(machine(owner, TODAY, at("2026-12-19T13:00:00"), [[0, 40 * MIN]], events={"apnea": [[600, 15]]}))
    found = view(api)
    assert (found["line"]["length_s"], found["line"]["mask"]) == (8 * HOUR, [])
    of = found["machine"]
    assert (len(of["apart"]), of["on_after_s"], of["off_before_s"], of["events"][0]["at_s"]) == (
        1, None, None, None)


def test_a_longer_nap_with_the_mask_than_the_night(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(machine(owner, TODAY, at("2026-12-19T13:00:00"), [[0, 3 * HOUR], [9 * HOUR + 600, 2 * HOUR]]))
    found = view(api)
    assert (spans(found["line"]["mask"]), found["machine"]["on_after_s"]) == ([(600, 2 * HOUR)], 600)


def test_a_short_nap_alone_has_an_hour_under_its_line(api: ApiClient, owner: Athlete) -> None:
    store(machine(owner, TODAY, at("2026-12-19T13:20:00"), [[0, 20 * MIN]]))
    line = view(api)["line"]
    assert (line["start"], line["length_s"], line["hours"]) == (
        "2026-12-19T14:15:00+01:00", 45 * MIN, [{"at_s": 45 * MIN, "clock": "15:00"}])


# ------------------------------------------------------------------ one of the two, neither, not whole


def test_only_the_mat_only_the_machine_or_neither(api: ApiClient, owner: Athlete) -> None:
    nothing = {"mat": None, "machine": None, "line": None, "unreadable": 0}
    assert view(api) == {**nothing, "day": "2026-12-20", "today": "2026-12-20", "mat_since": None,
                         "machine_until": None}
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")),
                night(2, at("2026-12-14T13:00:00"), at("2026-12-14T14:00:00")))
    store(ordinary(owner, 1))
    mat, machines, nap = view(api), view(api, TODAY - DAY), view(api, date(2026, 12, 14))
    assert (mat["mat"]["day"]["night"]["asleep_s"], mat["machine"], mat["line"]) == (25_920, None, None)
    assert (mat["mat_since"], mat["machine_until"]) == ("2026-12-14", "2026-12-19")
    assert (machines["mat"], machines["machine"]["use_s"], machines["line"]["in_bed"]) == (None, 7 * HOUR, [])
    assert (machines["line"]["asleep_at_s"], machines["machine"]["on_after_s"]) == (None, None)
    assert (nap["mat"]["day"]["night"], len(nap["mat"]["day"]["naps"]), nap["line"]) == (None, 1, None)


def test_with_recordings_missing_the_hours_are_the_machines_own(api: ApiClient, owner: Athlete) -> None:
    """Of 7 hours only 3 could be read: not "4 h less than usual", here and in every other place."""
    store(*(ordinary(owner, n) for n in range(1, 9)))
    store(machine(owner, TODAY, at("2026-12-19T22:00:00"), [[0, 3 * HOUR]], whole=False, machine_use_min=420))
    of = view(api)["machine"]
    assert (of["use_s"], of["read_s"], of["put_on"]) == (7 * HOUR, 3 * HOUR, None)
    assert body(api.get("sleep"))["machine"]["mask_s"][-1] == 7 * HOUR
    assert body(api.get("sleep/month", month="2026-12"))["days"][0]["machine"]["use_s"] == 7 * HOUR
    store(ordinary(owner, -1))
    MachineNight.objects.filter(day__lt=TODAY - DAY).delete()
    store(*(machine(owner, TODAY - n * DAY, at("2026-12-01T22:00:00"), [[0, 3 * HOUR]], whole=False,
                    machine_use_min=420) for n in range(2, 8)))
    usual = view(api, TODAY + DAY)["machine"]["usual"]
    assert (usual["use_s"]["low"], usual["put_on"]) == (7 * HOUR, None)
    # Ten minutes are our whole minutes; a night that is whole is as it was read; no summary, no other time.
    for whole, own, hours in ((False, 190, 3), (False, None, 3), (True, 420, 3)):
        MachineNight.objects.filter(day=TODAY).update(whole=whole, machine_use_min=own)
        of = view(api)["machine"]
        assert (of["use_s"], of["read_s"], of["put_on"]) == (hours * HOUR, None, 1)


def test_a_night_that_is_not_whole_has_no_events_an_hour_of_ours(api: ApiClient, owner: Athlete) -> None:
    store(*(ordinary(owner, n) for n in range(1, 9)))
    store(machine(owner, TODAY, at("2026-12-19T22:00:00"), [[0, 5 * HOUR]], whole=False,
                  machine_per_hour=3.14, machine_use_min=305,
                  events={"hypopnea": [[600, 20]], "arousal": [[900, 5]]}))
    of = view(api)["machine"]
    assert (of["whole"], of["per_hour"], of["machine_per_hour"]) == (False, None, 3.1)
    assert {one["per_hour"] for one in of["kinds"]} == {None}
    assert [one["events"] for one in of["kinds"]] == [0, 0, 0, 1, 1]
    assert of["usual"]["per_hour"] == {"low": 1.0, "middle": 1.0, "high": 1.0, "nights": 8}
    page = body(api.get("sleep"))["machine"]
    assert (page["mask_s"][-1], page["per_hour"][-1], page["per_hour"][-2]) == (5 * HOUR, None, 1.0)
    [newest, *_] = body(api.get("sleep/month", month="2026-12"))["days"]
    assert newest["machine"] == {"use_s": 5 * HOUR, "per_hour": None}


# ------------------------------------------------------------------ what is usual


def test_usual_is_of_the_machines_nights_before_it(api: ApiClient, owner: Athlete) -> None:
    """The same rule as for the mat: at least 7, the last 28, and one not whole has no events an hour."""
    store(*(ordinary(owner, n, hours=5 + n % 3, hypopneas=5 + n % 3) for n in range(1, 7)))
    store(ordinary(owner, 0))
    assert set(view(api)["machine"]["usual"].values()) == {None}
    assert set(view(api)["machine"]["usual"]) == USUALS
    store(machine(owner, TODAY - 7 * DAY, at("2026-12-12T22:00:00"), [[0, 9 * HOUR], [10 * HOUR, HOUR]],
                  whole=False, machine_use_min=600))
    usual = view(api)["machine"]["usual"]
    assert usual["use_s"] == {"low": 5.5 * HOUR, "middle": 6 * HOUR, "high": 7 * HOUR, "nights": 7}
    assert (usual["put_on"]["middle"], usual["leak_95"]["nights"]) == (1.0, 7)
    assert (usual["per_hour"], usual["hypopnea"]) == (None, None)  # six that are whole
    store(machine(owner, TODAY - 91 * DAY, at("2026-09-19T22:00:00"), [[0, 7 * HOUR]]))
    assert view(api)["machine"]["usual"]["per_hour"] is None  # too old
    store(ordinary(owner, 8))
    assert view(api)["machine"]["usual"]["hypopnea"] == {"low": 1.0, "middle": 1.0, "high": 1.0, "nights": 7}


# ------------------------------------------------------------------ the page and its months


def test_the_page_and_the_months_have_the_machines_nights(api: ApiClient, owner: Athlete) -> None:
    assert body(api.get("sleep"))["machine"] is None
    seal_nights(owner, night(1, at("2026-12-18T22:00:00"), at("2026-12-19T06:00:00")))
    store(ordinary(owner, 1, hours=6, hypopneas=9), ordinary(owner, 3), ordinary(owner, 25),
          ordinary(owner, 400))
    found = body(api.get("sleep"))
    assert found["last"]["day"]["day"] == "2026-12-19"  # "last night" is the mat's
    assert found["months"] == [{"month": "2026-12", "days": 2}, {"month": "2026-11", "days": 1},
                               {"month": "2025-11", "days": 1}]
    of = found["machine"]
    assert (of["latest"], len(of["mask_s"]), len(of["per_hour"])) == ("2026-12-19", 365, 365)
    assert {365 - i: (one, of["per_hour"][i]) for i, one in enumerate(of["mask_s"]) if one is not None} == {
        2: (6 * HOUR, 1.5), 4: (7 * HOUR, 1.0), 26: (7 * HOUR, 1.0)}
    days = body(api.get("sleep/month", month="2026-12"))["days"]
    assert [(one["day"], one["night"] is not None, one["machine"]) for one in days] == [
        ("2026-12-19", True, {"use_s": 6 * HOUR, "per_hour": 1.5}),
        ("2026-12-17", False, {"use_s": 7 * HOUR, "per_hour": 1.0})]


def test_without_the_mat_the_machine_stands_alone(api: ApiClient, owner: Athlete) -> None:
    store(*(ordinary(owner, n) for n in range(5, 9)))
    found = body(api.get("sleep"))
    assert (found["last"], found["now"]["situation"]) == (None, "not_connected")
    assert (found["machine"]["latest"], found["months"]) == ("2026-12-15", [{"month": "2026-12", "days": 4}])


def test_a_nap_with_the_machine_this_afternoon_is_a_night_of_tomorrow(api: ApiClient, owner: Athlete) -> None:
    """Until then no list has it: a day that hasn't come would be the newest night."""
    store(machine(owner, TODAY + DAY, at("2026-12-20T07:00:00"), [[0, 30 * MIN]]))
    found = body(api.get("sleep"))
    assert (found["machine"], found["months"]) == (None, [])
    assert body(api.get("sleep/month", month="2026-12"))["days"] == []
    store(ordinary(owner, 0))
    found = body(api.get("sleep"))
    assert (found["machine"]["latest"], found["months"]) == ("2026-12-20", [{"month": "2026-12", "days": 1}])
    assert [one["day"] for one in body(api.get("sleep/month", month="2026-12"))["days"]] == ["2026-12-20"]
    assert view(api, TODAY + DAY)["machine"]["use_s"] == 30 * MIN


# ------------------------------------------------------------------ whose, refused, in no log


def test_another_athletes_nights_are_nobodys_business(api: ApiClient, owner: Athlete,
                                                      other_athlete: Athlete) -> None:
    seal_nights(other_athlete, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(*(ordinary(other_athlete, n) for n in range(10)))
    found = view(api)
    assert (found["mat"], found["machine"], found["mat_since"], found["machine_until"]) == (None,) * 4
    assert body(api.get("sleep"))["machine"] is None
    assert body(api.get("sleep/month", month="2026-12"))["days"] == []
    store(ordinary(owner, 0))
    assert set(view(api)["machine"]["usual"].values()) == {None}


def test_a_day_that_is_none_is_refused_and_in_no_log(api: ApiClient,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        for day in ("2026-02-30", "2026-13-01", "0001-01-01", "9999-12-31"):
            assert body(api.get("sleep/night", day=day), 422)["code"] == "night_refused"
        for day in ("", "2026-12", "x", "2026-12-20x", "20261220"):
            assert api.get("sleep/night", day=day).status_code == 422
    for private in ("2026-02-30", "2026-13-01", "9999"):
        assert private not in caplog.text


def test_no_number_of_the_machine_is_in_a_log_or_a_report(api: ApiClient, owner: Athlete,
                                                          caplog: pytest.LogCaptureFixture) -> None:
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00"), asleep_s=23_457))
    store(machine(owner, TODAY, at("2026-12-19T22:21:37"), [[0, 24_691]], leak_95=17.3, machine_use_min=413,
                  events={"hypopnea": [[7919, 37]]}))
    caplog.set_level(logging.DEBUG)
    view(api)
    body(api.get("sleep"))
    body(api.get("sleep/month", month="2026-12"))
    out = StringIO()
    call_command("status_report", stdout=out)
    logged = "\n".join(record.getMessage() for record in caplog.records
                       if record.name != "django.db.backends")
    for text in (logged, out.getvalue()):
        for private in ("24691", "17.3", "413", "7919", "23457", "22:21", "23:21", "2026-12-20T"):
            assert private not in text


def test_an_open_page_sees_a_card_that_came_in(owner: Athlete) -> None:
    def word() -> str:
        return changes_read.changed(owner, today=TODAY, outdated=False)

    before = word()
    store(ordinary(owner, 0))
    assert word() != before
    MachineNight.objects.of(owner).delete()
    assert word() == before


def test_what_can_not_be_opened_is_counted(api: ApiClient, owner: Athlete) -> None:
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(ordinary(owner, 0))
    MatNight.objects.update(sealed=b"\x01")
    found = view(api)
    assert (found["mat"], found["unreadable"], found["line"]["in_bed"]) == (None, 1, [])


# ------------------------------------------------------------------ queries and time


def queries(api: ApiClient, path: str, **asked: str) -> int:
    with CaptureQueriesContext(connection) as context:
        body(api.get(path, **asked))
    return sum("training_" in one["sql"] for one in context.captured_queries)


def test_five_years_in_the_same_queries_and_well_under_a_second(api: ApiClient, owner: Athlete) -> None:
    asked: list[tuple[str, dict[str, str]]] = [
        ("sleep/night", {"day": "2026-12-20"}), ("sleep/month", {"month": "2026-12"}), ("sleep", {})]
    seal_nights(owner, night(1, at("2026-12-19T22:00:00"), at("2026-12-20T06:00:00")))
    store(ordinary(owner, 0))
    api.token()
    few = [queries(api, path, **more) for path, more in asked]
    assert few[:2] == [5, 3]
    ends = [at("2026-12-20T06:00:00") - n * DAY for n in range(1, 1826)]
    seal_nights(owner, *(night(n, end - timedelta(hours=8), end) for n, end in enumerate(ends, 2)))
    store(*(ordinary(owner, n, hypopneas=60) for n in range(1, 1826)))
    assert [queries(api, path, **more) for path, more in asked] == few
    for path, more in asked:
        began = time.perf_counter()
        body(api.get(path, **more))
        took = time.perf_counter() - began
        assert took < 1.5, path  # about 0.02 to 0.1 s on the development box
