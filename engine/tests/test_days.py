"""Which local day a workout belongs to: the offset the watch recorded, and the rule in ``days.py``.

The sign of the offset is anchored by a file written straight with Garmin's encoder from a wall clock stated
by hand (23:30 local against 04:30 UTC), not by ``synth``: a round trip through our own writer and reader
would hide the same sign error made twice.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from garmin_fit_sdk import Encoder, Profile
from garmin_fit_sdk.util import FIT_EPOCH_S as SDK_FIT_EPOCH_S

from trailden_engine import days
from trailden_engine.pipeline import read_activity
from trailden_engine.readers import fit
from trailden_engine.readers.fit import decode_fit, utc_offset_min
from trailden_engine.testing.synth import Leg, Scenario, to_fit, to_gpx, to_tcx

BUDAPEST = ZoneInfo("Europe/Budapest")
FIT_EPOCH = datetime(1989, 12, 31, tzinfo=UTC)


def fit_seconds(wall_clock: datetime) -> int:
    """A clock reading (no zone) as FIT seconds: what a watch writes into local_timestamp."""
    return int((wall_clock - FIT_EPOCH.replace(tzinfo=None)).total_seconds())


def test_the_fit_epoch_is_garmins() -> None:
    assert fit.FIT_EPOCH_S == SDK_FIT_EPOCH_S == int(FIT_EPOCH.timestamp())


def test_the_sign_from_a_hand_written_file() -> None:
    """A run that ended at 23:30 in New York in winter (UTC-5): 04:30 UTC the next day."""
    utc_end = datetime(2026, 1, 16, 4, 30, tzinfo=UTC)
    local_end = datetime(2026, 1, 15, 23, 30)  # the watch's clock
    mesg = Profile["mesg_num"]
    encoder = Encoder()
    encoder.write_mesg({"mesg_num": mesg["FILE_ID"], "type": "activity", "manufacturer": "development",
                        "product": 0, "serial_number": 1, "time_created": utc_end})
    encoder.write_mesg({"mesg_num": mesg["ACTIVITY"], "timestamp": utc_end,
                        "local_timestamp": fit_seconds(local_end), "num_sessions": 1, "type": "manual",
                        "event": "activity", "event_type": "stop"})
    activities = decode_fit(bytes(encoder.close()))["activity_mesgs"]
    # What the SDK hands back: a UTC datetime and a bare integer.
    assert activities[0]["timestamp"] == utc_end
    assert activities[0]["local_timestamp"] == fit_seconds(local_end)
    assert utc_offset_min(activities) == -300
    assert days.local_day(utc_end, -300, BUDAPEST) == date(2026, 1, 15)


@pytest.mark.parametrize(("offset_s", "expected"), [
    (-5 * 3600, -300), (10 * 3600, 600), (0, 0), (2 * 3600, 120), (5 * 3600 + 45 * 60, 345),
    (13 * 3600 + 45 * 60, 825), (14 * 3600, 840), (-12 * 3600, -720), (-9 * 3600 - 30 * 60, -570),
    # Not plausible: counts as no offset.
    (14 * 3600 + 15 * 60, None), (-12 * 3600 - 15 * 60, None), (3599, None), (3601, None), (61 * 60, None),
    (7, None), (24 * 3600, None),
])
def test_the_offset_read_from_a_made_up_fit_file(offset_s: int, expected: int | None) -> None:
    activity = read_activity(to_fit(Scenario((Leg(120, 3.0),), utc_offset_s=offset_s)))
    assert activity.utc_offset_min == expected


def test_files_without_an_offset_give_none() -> None:
    scenario = Scenario((Leg(120, 3.0),))
    assert read_activity(to_fit(scenario)).utc_offset_min is None
    # GPX and TCX never carry one; the scenario's offset is for FIT only.
    with_offset = Scenario((Leg(120, 3.0),), utc_offset_s=3600)
    assert read_activity(to_gpx(with_offset)).utc_offset_min is None
    assert read_activity(to_tcx(with_offset)).utc_offset_min is None


UTC_END = datetime(2026, 7, 1, 6, 0, tzinfo=UTC)
LOCAL_PLUS_2 = int(UTC_END.timestamp()) - fit.FIT_EPOCH_S + 7200


@pytest.mark.parametrize(("messages", "expected"), [
    ([{"timestamp": UTC_END, "local_timestamp": LOCAL_PLUS_2}], 120),
    # Chained files: every message that has both must agree.
    ([{"timestamp": UTC_END, "local_timestamp": LOCAL_PLUS_2},
      {"timestamp": UTC_END + timedelta(hours=1), "local_timestamp": LOCAL_PLUS_2 + 3600}], 120),
    ([{"timestamp": UTC_END, "local_timestamp": LOCAL_PLUS_2},
      {"timestamp": UTC_END, "local_timestamp": LOCAL_PLUS_2 + 3600}], None),
    ([{"timestamp": UTC_END, "local_timestamp": LOCAL_PLUS_2}, {"timestamp": UTC_END}], 120),
    ([], None),
    ([{"timestamp": UTC_END}], None),
    ([{"local_timestamp": LOCAL_PLUS_2}], None),
    ([{"timestamp": UTC_END, "local_timestamp": True}], None),
    ([{"timestamp": UTC_END, "local_timestamp": float(LOCAL_PLUS_2)}], None),
    ([{"timestamp": UTC_END, "local_timestamp": "7200"}], None),
    ([{"timestamp": UTC_END + timedelta(seconds=0.5), "local_timestamp": LOCAL_PLUS_2}], None),
    # A later SDK might hand back the local clock as a datetime (as if it were UTC).
    ([{"timestamp": UTC_END, "local_timestamp": UTC_END + timedelta(hours=2)}], 120),
    ([{"timestamp": UTC_END, "local_timestamp": UTC_END + timedelta(minutes=61)}], None),
])
def test_the_offset_from_activity_messages(messages: list[dict[str, object]], expected: int | None) -> None:
    assert utc_offset_min(messages) == expected


@pytest.mark.parametrize(("minutes", "plausible"), [
    (0, True), (-720, True), (840, True), (345, True), (-735, False), (855, False), (61, False),
    (True, False), (60.0, False), (None, False), ("60", False),
])
def test_plausible_offsets(minutes: object, plausible: bool) -> None:
    assert days.plausible_offset_min(minutes) is plausible


def test_a_naive_start_is_refused() -> None:
    with pytest.raises(ValueError, match="time zone"):
        days.local_day(datetime(2026, 1, 1, 23, 30), None, BUDAPEST)


def test_the_recorded_offset_wins_over_the_home_zone() -> None:
    # 23:30 at UTC-5 is 04:30 UTC the next day, and 05:30 in Budapest.
    start = datetime(2026, 1, 16, 4, 30, tzinfo=UTC)
    assert days.local_day(start, -300, BUDAPEST) == date(2026, 1, 15)
    assert days.local_day(start, None, BUDAPEST) == date(2026, 1, 16)
    assert days.local_start(start, -300, BUDAPEST).replace(tzinfo=None) == datetime(2026, 1, 15, 23, 30)
    # 00:30 at UTC+10 is 14:30 UTC the day before.
    start = datetime(2026, 1, 15, 14, 30, tzinfo=UTC)
    assert days.local_day(start, 600, BUDAPEST) == date(2026, 1, 16)
    assert days.local_day(start, None, BUDAPEST) == date(2026, 1, 15)
    # A start in another zone than UTC is the same instant.
    assert days.local_day(start.astimezone(timezone(timedelta(hours=3))), 600, BUDAPEST) == date(2026, 1, 16)


def test_an_implausible_offset_falls_back_to_the_home_zone() -> None:
    start = datetime(2026, 1, 15, 23, 30, tzinfo=UTC)  # 00:30 in Budapest
    for offset in (61, 900, -735, True):
        assert days.local_day(start, offset, BUDAPEST) == date(2026, 1, 16)


@pytest.mark.parametrize(("start", "expected"), [
    # 22:30 UTC is 23:30 in Budapest in winter (UTC+1), but 00:30 the next day in summer (UTC+2).
    (datetime(2026, 3, 28, 22, 30, tzinfo=UTC), date(2026, 3, 28)),  # the Saturday before summer time
    (datetime(2026, 3, 29, 22, 30, tzinfo=UTC), date(2026, 3, 30)),  # the Sunday it began
    (datetime(2026, 10, 24, 22, 30, tzinfo=UTC), date(2026, 10, 25)),  # the last summer-time evening
    (datetime(2026, 10, 25, 22, 30, tzinfo=UTC), date(2026, 10, 25)),  # winter time again
])
def test_without_an_offset_the_home_zone_follows_summer_time(start: datetime, expected: date) -> None:
    assert days.local_day(start, None, BUDAPEST) == expected


def test_the_week_starts_on_the_monday_on_or_before_the_day() -> None:
    # 2026-01-05 is a Monday; the week around New Year is one week, named by its Monday in December.
    assert days.week_start(date(2026, 1, 5)) == date(2026, 1, 5)
    assert days.week_start(date(2026, 1, 11)) == date(2026, 1, 5)  # Sunday
    assert days.week_start(date(2026, 1, 1)) == date(2025, 12, 29)  # Thursday


def test_a_sunday_night_in_new_york_and_a_monday_in_budapest_are_two_weeks() -> None:
    # Sunday 2026-03-08 23:30 in New York (UTC-4 that day) is Monday 04:30 in Budapest.
    start = datetime(2026, 3, 9, 3, 30, tzinfo=UTC)
    home = ZoneInfo("Europe/Budapest")
    assert days.week_start(days.local_day(start, -240, home)) == date(2026, 3, 2)
    assert days.week_start(days.local_day(start, None, home)) == date(2026, 3, 9)
