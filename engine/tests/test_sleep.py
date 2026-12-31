"""Nights, naps and what is usual: worked out by hand here, never with the code's own functions."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import permutations
from zoneinfo import ZoneInfo

import pytest

from trailden_engine import sleep
from trailden_engine.sleep import Measured, Sleep, Stay

HOME = ZoneInfo("Europe/Budapest")
HOUR = 3600


def at(text: str, zone: ZoneInfo = HOME) -> datetime:
    return datetime.fromisoformat(f"2026-{text}").replace(tzinfo=zone)


def stay(start: str, end: str, asleep_h: float | None = None, *, zone: ZoneInfo = HOME, changed: int = 0,
         listed: bool = True, **more: float) -> Stay:
    first, last = at(start, zone), at(end, zone)
    seconds = (last - first).total_seconds() * 0.9 if asleep_h is None else asleep_h * HOUR
    return Stay(first, last, Measured(asleep_s=int(seconds), **more), changed, listed)  # type: ignore[arg-type]


def nights(*stays: Stay) -> dict[str, tuple[str | None, list[str]]]:
    """Each day: when its night began, and when its naps did."""
    return {f"{one.day:%m-%d}": (None if one.night is None else f"{one.night.start:%H:%M}",
                                 [f"{nap.start:%H:%M}" for nap in one.naps]) for one in sleep.by_day(stays)}


def test_a_night_belongs_to_the_day_he_wakes_up_on() -> None:
    assert nights(stay("12-28T23:10", "12-29T07:00"), stay("12-30T00:40", "12-30T07:30")) == {
        "12-29": ("23:10", []), "12-30": ("00:40", [])}


@pytest.mark.parametrize(("start", "end", "asleep_h", "is_nap"), [
    ("12-29T13:00", "12-29T14:30", 1.2, True),
    ("12-29T20:30", "12-29T22:00", 1.2, True),  # dozed off in the evening
    ("12-29T08:30", "12-29T11:00", 2.4, True),
    ("12-29T04:00", "12-29T11:30", 6.5, False),  # home late
    ("12-29T13:00", "12-29T16:30", 3.1, False),  # as long as a night's part: he worked the night, say
    ("12-28T23:00", "12-29T01:30", 2.2, False),  # a night that ended early
    ("12-29T07:00", "12-29T09:59", 2.0, False),
    ("12-29T07:00", "12-29T10:00", 2.0, True),
])
def test_what_is_a_nap(start: str, end: str, asleep_h: float, is_nap: bool) -> None:
    found = nights(stay(start, end, asleep_h))["12-29"]
    assert (found[0] is None, len(found[1])) == (is_nap, int(is_nap))


def test_a_nap_is_apart_and_never_the_night_of_its_day() -> None:
    assert nights(stay("12-28T23:00", "12-29T07:00"), stay("12-29T14:00", "12-29T15:00")) == {
        "12-29": ("23:00", ["14:00"])}
    # Two that are no naps: the longer is the night.
    assert nights(stay("12-28T21:00", "12-29T01:00"), stay("12-29T03:00", "12-29T08:00")) == {
        "12-29": ("03:00", ["21:00"])}


def test_two_parts_with_a_short_gap_are_one_night() -> None:
    first = stay("12-28T23:00", "12-29T02:00", 2.5, in_bed_s=3 * HOUR, light_s=2 * HOUR, deep_s=1000,
                 rem_s=800, awake_s=1800, wake_ups=1, got_up=0, to_sleep_s=600, heart_rate=50,
                 lowest_heart_rate=47, breathing=14, snoring_s=0, hrv_start=40, hrv_end=45)
    second = stay("12-29T03:00", "12-29T07:00", 3.75, in_bed_s=4 * HOUR, light_s=3 * HOUR, deep_s=2000,
                  rem_s=700, awake_s=900, wake_ups=2, got_up=1, to_sleep_s=60, heart_rate=54,
                  lowest_heart_rate=45, breathing=14, snoring_s=300, hrv_start=50, hrv_end=60)
    [one] = sleep.by_day([second, first])
    assert one.night is not None
    assert (one.night.start, one.night.end, one.night.parts, one.naps) == (first.start, second.end, 2, ())
    found = one.night.measured
    assert (found.asleep_s, found.in_bed_s, found.light_s, found.deep_s, found.rem_s) == (
        int(6.25 * HOUR), 7 * HOUR, 5 * HOUR, 3000, 1500)
    assert (found.awake_s, found.wake_ups, found.got_up, found.to_sleep_s) == (
        1800 + 900 + HOUR, 3, 2, 600)  # up between the two
    assert found.heart_rate == pytest.approx((50 * 2.5 + 54 * 3.75) / 6.25)
    assert (found.lowest_heart_rate, found.breathing, found.snoring_s) == (45, 14, 300)
    assert (found.hrv_start, found.hrv_end) == (40, 60)
    # A minute more between them: two sleeps.
    assert nights(first, stay("12-29T03:01", "12-29T07:00")) == {"12-29": ("03:01", ["23:00"])}


def test_a_number_one_part_lacks_is_not_added_up() -> None:
    [night] = sleep.joined([stay("12-28T23:00", "12-29T02:00", awake_s=60, heart_rate=50),
                            stay("12-29T02:30", "12-29T07:00", rem_s=60)])
    assert (night.measured.awake_s, night.measured.rem_s, night.measured.lowest_heart_rate) == (None,) * 3
    assert night.measured.heart_rate == 50


def test_of_two_at_the_same_time_one_counts() -> None:
    old = stay("12-28T23:00", "12-29T06:00", changed=1)
    new = stay("12-28T23:05", "12-29T07:00", changed=2)
    dropped = stay("12-28T23:00", "12-29T08:00", changed=9, listed=False)
    next_one = stay("12-29T23:00", "12-30T07:00")
    for order in permutations([old, new, dropped, next_one]):
        assert sleep.one_at_a_time(order) == [new, next_one]
    # Some minutes over each other are two parts of one night.
    [night] = sleep.joined([stay("12-28T23:00", "12-29T03:00"), stay("12-29T02:55", "12-29T07:00")])
    assert (night.parts, night.end) == (2, at("12-29T07:00"))
    assert night.stays == ((at("12-28T23:00"), at("12-29T03:00")), (at("12-29T02:55"), at("12-29T07:00")))


def test_the_clock_is_where_he_slept_and_the_clock_change_is_no_hour_lost() -> None:
    new_york = ZoneInfo("America/New_York")
    assert nights(stay("11-02T23:30", "11-03T07:00", zone=new_york)) == {"11-03": ("23:30", [])}
    # 25 October 2026: the clocks go back an hour, so 23:00 to 07:00 is nine hours.
    [night] = sleep.joined([stay("10-24T23:00", "10-25T07:00", 8.5)])
    assert (night.end.astimezone(UTC) - night.start.astimezone(UTC)).total_seconds() == 9 * HOUR
    assert (sleep.NUMBERS["start"](night), sleep.NUMBERS["end"](night)) == (-60, 420)
    # Up at 2:30, back at 2:45 on the clock that was turned back meanwhile: 75 minutes, so two sleeps.
    first, second = stay("10-24T22:00", "10-25T02:30"), stay("10-25T02:45", "10-25T07:00")
    late = Stay(second.start.replace(fold=1), second.end, second.measured)
    assert [len(sleep.joined([first, one])) for one in (second, late)] == [1, 2]


def night_of(day: date, asleep_s: int, bed: int = -60, **more: float) -> Sleep:
    midnight = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return Sleep(midnight + timedelta(minutes=bed), midnight + timedelta(hours=7),
                 Measured(asleep_s=asleep_s, **more))  # type: ignore[arg-type]


def test_usual_is_the_middle_of_the_last_28_nights_before_it() -> None:
    day = date(2026, 12, 29)
    older = [night_of(day - timedelta(days=n), 1000 * n) for n in range(40, 0, -1)]
    found = sleep.usual([*older, night_of(day, 99_000)], day)["asleep_s"]
    # 1000 to 28000: the middle 14500, a quarter of the way 7750, three quarters 21250.
    assert (found.low, found.middle, found.high, found.nights) == (7750, 14500, 21250, 28)


def test_usual_needs_seven_nights_that_have_the_number_and_none_too_old() -> None:
    day = date(2026, 12, 29)
    some = [night_of(day - timedelta(days=n), 25_000, **({"heart_rate": 50} if n < 7 else {}))
            for n in range(7, 0, -1)]
    assert set(sleep.usual(some, day)) == {"start", "end", "asleep_s"}
    assert "asleep_s" not in sleep.usual(some[1:], day)
    old = [night_of(day - timedelta(days=84 + n), 25_000) for n in range(7, 0, -1)]
    assert sleep.usual(old, day) == {}  # one of them is 91 days before it
    assert sleep.usual(old[1:] + some[:1], day)["asleep_s"].nights == 7


def test_the_same_rule_for_the_numbers_of_another_source() -> None:
    day = date(2026, 12, 29)
    before = [(day - timedelta(days=n), (1000.0 * n, None if n > 6 else 2.0)) for n in range(9, 0, -1)]
    found = sleep.usual_numbers(before, {"use": lambda one: one[0], "leak": lambda one: one[1]}, day)
    assert found == {"use": sleep.Usual(3000, 5000, 7000, 9)}  # six nights with a leak are too few


def test_a_bedtime_never_jumps_at_midnight() -> None:
    day = date(2026, 12, 29)
    before = [night_of(day - timedelta(days=n), 25_000, bed) for n, bed in enumerate(
        (-20, 10, -10, 20, 0, -30, 30), start=1)]
    found = sleep.usual(before[::-1], day)["start"]
    assert (found.low, found.middle, found.high) == (-15, 0, 15)


def test_no_value_is_in_a_text_about_it() -> None:
    one = stay("12-28T23:00", "12-29T07:00", heart_rate=51)
    [day] = sleep.by_day([one])
    assert "51" not in repr(one.measured).split(" at 0x")[0]
    assert "2026" not in repr(one) + repr(day) + repr(day.night)
