"""The suggestions' week is the athlete's own: Monday 00:00 in his home zone, a workout on its local day.

Every activity is made up. A ride here is an easy hour at 150 W with 20 minutes at ``hard_w`` in it, so its
best 20 minutes are ``hard_w`` and it proposes an FTP of 0.95 x ``hard_w``. An FTP of 250 W is typed in long
before, so every proposal is a rise over a value in force: its ``valid_from`` is the Monday it was made (a
first value would be dated back to the first activity instead).

Budapest is UTC+1 in winter and UTC+2 from Sunday 29 March 2026, 01:00 UTC. So its Mondays start at 23:00 UTC
on the Sunday before in winter, and at 22:00 UTC in summer. The dates are read off a 2026 calendar.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from load_helpers import LONG_AGO, typed

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.load import (
    ActivityCurves,
    Suggestion,
    build_history,
    curves_of,
    prepare_activity,
    suggest,
    suggest_history,
)
from trailden_engine.model import Activity
from trailden_engine.testing.arrays import active_of, blocks, make_activity

BUDAPEST = ZoneInfo("Europe/Budapest")
FTP = "ride.ftp"
HISTORY = build_history(typed({FTP: 250.0}, LONG_AGO))
NEW_YORK_MIN = -300  # UTC-5
TOKYO_MIN = 540  # UTC+9


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def ride(start: datetime, hard_w: float = 150.0, offset_min: int | None = None) -> Activity:
    """10 minutes easy, 20 minutes at ``hard_w``, 35 minutes easy. ``offset_min``: what the watch recorded."""
    parts = [(600, 150.0), (1200, hard_w), (2100, 150.0)]
    made = make_activity(sport="cycling", power=blocks(parts), active=active_of(parts), start=start)
    return replace(made, utc_offset_min=offset_min)


def curves(*activities: Activity) -> list[ActivityCurves]:
    return [curves_of(prepare_activity(a)) for a in activities]


def easy_january() -> list[Activity]:
    """An easy ride at 08:00 UTC on each of the 35 days from Monday 5 January to Sunday 8 February 2026."""
    return [ride(utc(2026, 1, 5, 8) + timedelta(days=i)) for i in range(35)]


def ftp_offer(found: tuple[Suggestion, ...]) -> Suggestion | None:
    mine = [s for s in found if s.key == FTP]
    assert len(mine) <= 1
    return mine[0] if mine else None


# ================================================================ the offset reaches the curves


def test_the_offset_the_watch_recorded_reaches_the_curves_and_old_stored_curves_still_read() -> None:
    with_offset = curves(ride(utc(2026, 2, 9, 3), 280.0, NEW_YORK_MIN))[0]
    assert with_offset.utc_offset_min == NEW_YORK_MIN
    assert ActivityCurves.from_dict(with_offset.to_dict()) == with_offset
    without = curves(ride(utc(2026, 2, 9, 3), 280.0))[0]
    assert without.utc_offset_min is None
    assert without.to_dict()["utc_offset_min"] is None
    # Curves stored before the offset existed have no such key: they read as "no offset recorded".
    old = with_offset.to_dict()
    del old["utc_offset_min"]
    assert ActivityCurves.from_dict(old) == without
    for bad in ("-300", 1.5, True):
        with pytest.raises(EngineError) as refused:
            ActivityCurves.from_dict({**with_offset.to_dict(), "utc_offset_min": bad})
        assert refused.value.code is ErrorCode.INVALID_INPUT


# ================================================================ Monday 00:30 at home is Sunday in UTC


def test_a_ride_on_monday_0030_in_budapest_belongs_to_that_monday_week_not_to_the_utc_sunday() -> None:
    """Sunday 8 February 23:30 UTC is Monday 9 February 00:30 in Budapest."""
    hard = ride(utc(2026, 2, 8, 23, 30), 280.0)  # no offset recorded: the home zone decides its day
    all_curves = curves(*easy_january(), hard)
    this_monday, next_monday = utc(2026, 2, 9, 6), utc(2026, 2, 16, 6)

    # At home in UTC the ride is on Sunday: Monday 9 February proposes 0.95 x 280 = 266 W.
    in_utc = ftp_offer(suggest(all_curves, HISTORY, this_monday, home=UTC))
    assert in_utc is not None
    assert in_utc.value == pytest.approx(266.0)
    assert in_utc.made_at == in_utc.valid_from == utc(2026, 2, 9)

    # At home in Budapest it is a Monday ride: that Monday's windows end before it ...
    assert ftp_offer(suggest(all_curves, HISTORY, this_monday, home=BUDAPEST)) is None
    # ... and the Monday after proposes it. Monday 16 February 00:00 in Budapest is Sunday 23:00 UTC.
    at_home = ftp_offer(suggest(all_curves, HISTORY, next_monday, home=BUDAPEST))
    assert at_home is not None
    assert at_home.value == pytest.approx(266.0)
    assert at_home.made_at == at_home.valid_from == utc(2026, 2, 15, 23)
    local = at_home.valid_from.astimezone(BUDAPEST)
    assert (local.weekday(), local.hour, local.minute) == (0, 0, 0)  # the athlete's own Monday, 00:00
    assert not at_home.back_dated

    # The import walks the same Mondays.
    assert [(s.value, s.made_at) for s in suggest_history(all_curves, HISTORY, home=UTC)] \
        == [(pytest.approx(266.0), utc(2026, 2, 9))]
    assert [(s.value, s.made_at) for s in suggest_history(all_curves, HISTORY, home=BUDAPEST)] \
        == [(pytest.approx(266.0), utc(2026, 2, 15, 23))]


# ================================================================ a trip: the watch's own offset decides


def test_a_sunday_evening_ride_in_new_york_counts_in_that_sunday_week() -> None:
    """Monday 9 February 03:00 UTC is 04:00 on Monday in Budapest, and 22:00 on Sunday in New York."""
    moment = utc(2026, 2, 9, 3)
    monday_at_home = utc(2026, 2, 8, 23)  # Monday 9 February 00:00 in Budapest
    on_the_trip = curves(*easy_january(), ride(moment, 280.0, NEW_YORK_MIN))
    offer = ftp_offer(suggest(on_the_trip, HISTORY, utc(2026, 2, 9, 6), home=BUDAPEST))
    assert offer is not None  # a Sunday ride where it was ridden: Monday 9 February proposes it
    assert offer.value == pytest.approx(266.0)
    assert offer.made_at == offer.valid_from == monday_at_home
    # Known and accepted: the ride started four hours after the instant its suggestion is dated to.
    assert [e.start for e in offer.evidence] == [moment]
    assert moment > offer.valid_from
    # The offset says where the athlete was: it decides the week and is not in what is suggested.
    stored = json.dumps(offer.to_dict(), allow_nan=False)
    assert "offset" not in stored
    assert str(NEW_YORK_MIN) not in stored

    # The same ride with no offset in its file is a Monday ride at home: proposed a week later.
    at_home = curves(*easy_january(), ride(moment, 280.0))
    assert ftp_offer(suggest(at_home, HISTORY, utc(2026, 2, 9, 6), home=BUDAPEST)) is None
    later = ftp_offer(suggest(at_home, HISTORY, utc(2026, 2, 16, 6), home=BUDAPEST))
    assert later is not None
    assert later.made_at == utc(2026, 2, 15, 23)
    # An offset that is not plausible (7 minutes) counts as none: the day rule's own words.
    broken = curves(*easy_january(), ride(moment, 280.0, 7))
    assert ftp_offer(suggest(broken, HISTORY, utc(2026, 2, 9, 6), home=BUDAPEST)) is None


def test_a_monday_morning_ride_in_tokyo_counts_in_that_monday_week() -> None:
    """Sunday 8 February 21:00 UTC is 22:00 on Sunday in Budapest, and 06:00 on Monday in Tokyo."""
    moment = utc(2026, 2, 8, 21)
    on_the_trip = curves(*easy_january(), ride(moment, 280.0, TOKYO_MIN))
    assert ftp_offer(suggest(on_the_trip, HISTORY, utc(2026, 2, 9, 6), home=BUDAPEST)) is None
    later = ftp_offer(suggest(on_the_trip, HISTORY, utc(2026, 2, 16, 6), home=BUDAPEST))
    assert later is not None
    assert later.made_at == utc(2026, 2, 15, 23)
    # With no offset it is a Sunday evening ride at home: Monday 9 February proposes it.
    at_home = curves(*easy_january(), ride(moment, 280.0))
    offer = ftp_offer(suggest(at_home, HISTORY, utc(2026, 2, 9, 6), home=BUDAPEST))
    assert offer is not None
    assert offer.made_at == utc(2026, 2, 8, 23)


def test_the_order_of_the_activities_does_not_matter_with_offsets_either() -> None:
    """The trip ride starts after the home ride, but its local day is the day before."""
    home_ride = ride(utc(2026, 2, 8, 23, 15), 270.0)  # Monday 00:15 in Budapest
    trip_ride = ride(utc(2026, 2, 9, 4, 30), 280.0, NEW_YORK_MIN)  # Sunday 23:30 in New York
    all_curves = curves(*easy_january(), home_ride, trip_ride)
    forward = suggest_history(all_curves, HISTORY, home=BUDAPEST)
    assert forward == suggest_history(list(reversed(all_curves)), HISTORY, home=BUDAPEST)
    # Monday 9 February sees the trip ride only (266 W); the home ride is of the week after and is lower.
    assert [(s.value, s.made_at) for s in forward] == [(pytest.approx(266.0), utc(2026, 2, 8, 23))]
    as_of = utc(2026, 2, 20)
    assert suggest(all_curves, HISTORY, as_of, home=BUDAPEST) \
        == suggest(list(reversed(all_curves)), HISTORY, as_of, home=BUDAPEST)


# ================================================================ the week the clocks change


def test_mondays_keep_to_the_clock_at_home_when_summer_time_starts() -> None:
    """The clocks in Budapest go forward on Sunday 29 March 2026. Monday 23 March starts at 23:00 UTC on the
    Sunday, Monday 30 March and Monday 6 April at 22:00 UTC: six days and 23 hours later, not seven days."""
    first = ride(utc(2026, 3, 18, 8), 280.0)  # Wednesday: 266 W, proposed on Monday 23 March
    second = ride(utc(2026, 3, 25, 8), 300.0)  # Wednesday: 285 W (+7.1 %), proposed on Monday 30 March
    # Sunday 29 March 22:30 UTC is Monday 30 March 00:30 in Budapest (summer time): 304 W (+6.7 %), proposed
    # on Monday 6 April. In UTC it is a Sunday ride, and Monday 30 March would propose it at once.
    third = ride(utc(2026, 3, 29, 22, 30), 320.0)
    all_curves = curves(first, second, third)
    steps = suggest_history(all_curves, HISTORY, home=BUDAPEST)
    assert [(s.value, s.made_at) for s in steps] == [
        (pytest.approx(266.0), utc(2026, 3, 22, 23)),
        (pytest.approx(285.0), utc(2026, 3, 29, 22)),
        (pytest.approx(304.0), utc(2026, 4, 5, 22)),
    ]
    for step in steps:
        local = step.valid_from.astimezone(BUDAPEST)
        assert step.valid_from == step.made_at
        assert (local.weekday(), local.hour, local.minute) == (0, 0, 0)
    in_utc = suggest_history(all_curves, HISTORY, home=UTC)
    assert [(s.value, s.made_at) for s in in_utc] == [
        (pytest.approx(266.0), utc(2026, 3, 23)), (pytest.approx(304.0), utc(2026, 3, 30))]
    # The open suggestion keeps the Monday its run of weeks began, also across the change.
    open_now = ftp_offer(suggest(all_curves, HISTORY, utc(2026, 4, 15), home=BUDAPEST))
    assert open_now is not None
    assert (open_now.value, open_now.made_at) == (pytest.approx(304.0), utc(2026, 4, 5, 22))


def test_a_monday_whose_midnight_the_clocks_skip_starts_at_its_first_instant() -> None:
    """Tehran, Monday 22 March 2021: at 00:00 the clocks went forward to 01:00 (UTC+3:30 to UTC+4:30), so
    that Monday has no 00:00. Its first instant is 20:30 UTC on Sunday the 21st, 01:00 on the clock there."""
    tehran = ZoneInfo("Asia/Tehran")
    steps = suggest_history(curves(ride(utc(2021, 3, 17, 8), 280.0)), HISTORY, home=tehran)
    assert [(s.value, s.made_at) for s in steps] == [(pytest.approx(266.0), utc(2021, 3, 21, 20, 30))]
    local = steps[0].made_at.astimezone(tehran)
    assert (local.date().isoformat(), local.weekday(), local.hour) == ("2021-03-22", 0, 1)
    # One second earlier it is still Sunday there: a ride then is of the week before.
    sunday = curves(ride(utc(2021, 3, 21, 20, 29), 280.0))
    assert [s.made_at for s in suggest_history(sunday, HISTORY, home=tehran)] == [utc(2021, 3, 21, 20, 30)]
    monday = curves(ride(utc(2021, 3, 21, 20, 30), 280.0))  # 01:00 on Monday: of the week that starts then
    assert [s.made_at for s in suggest_history(monday, HISTORY, home=tehran)] == [utc(2021, 3, 28, 19, 30)]


def test_a_window_is_ninety_whole_local_days() -> None:
    """Monday 30 March 2026 minus 90 days is Tuesday 30 December 2025. In Budapest that day starts at 23:00
    UTC on the 29th (winter time), while the Monday itself starts at 22:00 UTC (summer time): 90 x 24 hours
    before that instant would be 22:00 UTC, an hour too early."""
    as_of = utc(2026, 3, 30, 12)
    # 29 December 22:30 UTC is 23:30 that evening in Budapest: the 91st day before, outside the window.
    outside = curves(ride(utc(2025, 12, 29, 22, 30), 280.0))
    assert ftp_offer(suggest(outside, HISTORY, as_of, home=BUDAPEST)) is None
    # 29 December 23:30 UTC is 00:30 on 30 December in Budapest: the 90th day before, inside it.
    inside = curves(ride(utc(2025, 12, 29, 23, 30), 280.0))
    offer = ftp_offer(suggest(inside, HISTORY, as_of, home=BUDAPEST))
    assert offer is not None
    assert offer.value == pytest.approx(266.0)


# ================================================================ whose Mondays must be said


def test_the_home_zone_must_be_a_time_zone() -> None:
    all_curves = curves(ride(utc(2026, 2, 4, 8), 280.0))
    for bad in ("Europe/Budapest", None, 60):
        with pytest.raises(EngineError) as refused:
            suggest(all_curves, HISTORY, utc(2026, 2, 16), home=bad)  # type: ignore[arg-type]
        assert refused.value.code is ErrorCode.INVALID_INPUT
        with pytest.raises(EngineError) as refused:
            suggest_history(all_curves, HISTORY, home=bad)  # type: ignore[arg-type]
        assert refused.value.code is ErrorCode.INVALID_INPUT
