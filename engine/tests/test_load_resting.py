"""The resting heart rate his watch writes into its files: what the reader takes, what a Monday proposes, and
what accepting it does to a load. Made-up numbers; every expected one is worked out by hand here.

Day 0 is Monday 5 January 2026, 08:00 UTC; home is UTC, so "the Monday after day d" is read off a calendar.
"""

from __future__ import annotations

import json
import math
import random
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from load_helpers import day, typed

from trailden_engine.errors import EngineError
from trailden_engine.load import (
    Confidence,
    DayValue,
    Dismissal,
    Method,
    Reason,
    Suggestion,
    ThresholdHistory,
    WatchReading,
    accept,
    build_history,
    curves_of,
    load_for_activity,
    prepare_activity,
    suggest,
    suggest_history,
)
from trailden_engine.load.curves import ActivityCurves
from trailden_engine.load.resting import (
    BASIS_RESTING_HR,
    WARN_FEW_DAYS,
    WARN_HARDLY_CHANGES,
    WARN_WATCHES_DIFFER,
)
from trailden_engine.pipeline import read_activity
from trailden_engine.readers.fit import RESTING_HR_MAX, RESTING_HR_MIN, watch_resting_hr
from trailden_engine.testing.arrays import make_activity
from trailden_engine.testing.synth import Leg, Scenario, to_fit, to_gpx, to_tcx

KEY = "athlete.resting_hr"


def monday(n: int) -> datetime:
    """The Monday ``n`` weeks after day 0's."""
    return datetime(2026, 1, 5, tzinfo=UTC) + timedelta(weeks=n)


def workouts(days: int, step: int = 7) -> list[ActivityCurves]:
    """Easy workouts, so that the weeks from day 0 to ``days`` are looked at: none is a hard effort."""
    return [curves_of(prepare_activity(make_activity(sport="hiking", heart_rate=np.full(1800, 110.0),
                                                     start=day(i)))) for i in range(0, days, step)]


def readings(values: list[float], first: int = 0, step: int = 2, watch: str = "a") -> list[WatchReading]:
    return [WatchReading(day(first + i * step), v, watch=watch) for i, v in enumerate(values)]


def moving(level: float, n: int) -> list[float]:
    """``n`` values round ``level`` whose median is ``level``: -1, 0, +1, 0, ..."""
    return [level + (-1, 0, 1, 0)[i % 4] for i in range(n)]


def now(found: list[WatchReading], history: ThresholdHistory, when: datetime, days: int = 400,
        dismissed: tuple[Dismissal, ...] = ()) -> Suggestion | None:
    made = [s for s in suggest(workouts(days), history, when, dismissed, home=UTC, resting=found)
            if s.key == KEY]
    assert len(made) <= 1
    return made[0] if made else None


def steps(found: list[WatchReading], days: int, history: ThresholdHistory | None = None) -> list[Suggestion]:
    return [s for s in suggest_history(workouts(days), history or build_history(), home=UTC, resting=found)
            if s.key == KEY]


# ================================================================ the reader


def scenario(resting: int | None) -> Scenario:
    return Scenario(parts=(Leg(120, 3.0, heart_rate=140),), resting_hr=resting)


def test_the_reader_takes_the_watchs_value_and_only_a_plausible_one() -> None:
    assert read_activity(to_fit(scenario(52))).watch_resting_hr == 52
    assert (RESTING_HR_MIN, RESTING_HR_MAX) == (25, 120)
    for given, taken in ((None, None), (0, None), (24, None), (25, 25), (120, 120), (121, None), (255, None)):
        assert read_activity(to_fit(scenario(given))).watch_resting_hr == taken, given
    assert read_activity(to_gpx(scenario(52))).watch_resting_hr is None
    assert read_activity(to_tcx(scenario(52))).watch_resting_hr is None


def test_a_file_with_the_value_reads_as_one_without_it() -> None:
    plain, with_value = read_activity(to_fit(scenario(None))), read_activity(to_fit(scenario(52)))
    assert plain.summary == with_value.summary
    assert "52" not in repr(with_value)


def test_several_messages_must_agree() -> None:
    assert watch_resting_hr([{"resting_heart_rate": 50}, {"weight": 80.0}, {"resting_heart_rate": 50}]) == 50
    assert watch_resting_hr([{"resting_heart_rate": 50}, {"resting_heart_rate": 51}]) is None
    assert watch_resting_hr([{"resting_heart_rate": 0}, {"resting_heart_rate": 51}]) == 51
    for odd in ("52", True, [52], 52.5, float("nan"), None):
        assert watch_resting_hr([{"resting_heart_rate": odd}]) is None


# ================================================================ the load that changes


def test_accepting_a_lower_value_raises_the_load_of_a_hike_and_leaves_one_at_threshold() -> None:
    """An hour of hiking at 120, threshold 160, max 190. Points = 100 x (x / t) x e^(1.92 (x - t)) with x
    and t the shares of the way from rest to max (the 0.64 cancels):
    rest 60 (the guess): x = 60/130, t = 100/130: 0.6 x e^(-1.92 x 40/130) = 33.23 points;
    rest 50 (accepted):  x = 70/140, t = 110/140: 0.63636 x e^(-1.92 x 40/140) = 36.77 points."""
    hike = make_activity(sport="hiking", heart_rate=np.full(3600, 120.0), start=day(60))
    history = build_history(typed({"run.threshold_hr": 160.0, "run.max_hr": 190.0}))
    before = load_for_activity(hike, history)
    assert before.picked_method is Method.HEART_RATE
    assert before.picked_points == pytest.approx(33.234, abs=0.001)
    assert Reason.ASSUMED_RESTING_HR.value in before.method_result(Method.HEART_RATE).reasons  # type: ignore[union-attr]

    offer = now(readings(moving(50, 20)), history, monday(6))
    assert offer is not None
    assert load_for_activity(hike, history).picked_points == before.picked_points  # offering changes nothing
    accepted = accept(history, offer)
    after = load_for_activity(hike, accepted)
    assert after.picked_points == pytest.approx(36.768, abs=0.001)
    assert Reason.ASSUMED_RESTING_HR.value not in after.method_result(Method.HEART_RATE).reasons  # type: ignore[union-attr]
    at_threshold = make_activity(sport="hiking", heart_rate=np.full(3600, 160.0), start=day(60))
    for known in (history, accepted):
        assert load_for_activity(at_threshold, known).picked_points == pytest.approx(100.0, abs=1e-9)


# ================================================================ a first value


def test_a_first_value_is_the_median_of_the_last_six_weeks_and_counts_from_the_first_workout() -> None:
    values = [49, 50, 51, 52, 50, 49, 50, 53, 50, 51, 50, 49, 50, 51]  # 14 days; the middle two: 50, 50
    offer = now(readings(values), build_history(), monday(4))  # days 0 to 26, before 2 February
    assert offer is not None
    assert (offer.value, offer.in_force, offer.change) == (50.0, None, None)
    assert (offer.confidence, offer.warnings, offer.basis) == (Confidence.HIGH, (), BASIS_RESTING_HR)
    assert (offer.valid_from, offer.back_dated) == (day(0), True)
    assert offer.evidence == ()
    assert offer.days == tuple(DayValue(date(2026, 1, 5) + timedelta(days=2 * i), float(v))
                               for i, v in enumerate(values))


def test_it_takes_five_days_and_says_when_they_are_few() -> None:
    assert now(readings([50, 51, 52, 50]), build_history(), monday(2)) is None
    offer = now(readings([50, 51, 52, 50, 51]), build_history(), monday(2))
    assert offer is not None
    assert (offer.value, offer.confidence, offer.warnings) == (51.0, Confidence.MEDIUM, (WARN_FEW_DAYS,))


def test_one_odd_file_and_a_week_ill_do_not_move_it() -> None:
    values = moving(50, 20)
    calm = now(readings(values), build_history(), monday(6))
    values[7] = 110
    values[12:16] = [62, 63, 61, 60]
    ill = now(readings(values), build_history(), monday(6))
    assert calm is not None
    assert ill is not None
    assert calm.value == ill.value == 50.0


def test_a_day_counts_once_whatever_the_number_of_its_files() -> None:
    found = readings([50, 51, 52, 50, 51])
    many = [WatchReading(day(8) + timedelta(minutes=i), 70.0, watch="a") for i in range(20)]
    offer = now([*found[:4], *many], build_history(), monday(2))  # days 0, 2, 4, 6: 50 51 52 50; day 8: 70
    assert offer is not None
    assert (offer.value, len(offer.days)) == (51.0, 5)


def test_a_reading_counts_on_its_local_day() -> None:
    """23:30 on a Sunday in New York is Monday 04:30 UTC: that day belongs to the week before."""
    late = datetime(2026, 1, 19, 4, 30, tzinfo=UTC)
    found = [*readings([50, 51, 52, 50]), WatchReading(late, 51.0, utc_offset_min=-300, watch="a")]
    assert now(found, build_history(), monday(2)) is not None
    at_home = [*found[:4], WatchReading(late, 51.0, watch="a")]
    assert now(at_home, build_history(), monday(2)) is None
    made = suggest(workouts(30), build_history(), monday(3), home=ZoneInfo("America/New_York"),
                   resting=at_home)
    assert [d.day for s in made for d in s.days][-1] == date(2026, 1, 18)


# ================================================================ against a value in force


@pytest.mark.parametrize(("in_force", "shown"),
                         [(55, True), (54, False), (50, False), (46, False), (45, True)])
def test_a_change_of_five_beats_is_suggested_up_or_down(in_force: int, shown: bool) -> None:
    offer = now(readings(moving(50, 20)), build_history(typed({KEY: float(in_force)})), monday(6))
    assert (offer is not None) is shown
    if offer is not None:
        assert (offer.value, offer.change) == (50.0, 50.0 - in_force)
        assert (offer.valid_from, offer.back_dated) == (offer.made_at, False)


def test_a_fall_is_dated_to_the_monday_it_was_first_seen() -> None:
    """58 until day 40, then 50 every second day. The window of 42 days before a Monday: on 9 March (day 63)
    it holds days 21 to 62: 10 days at 58 (days 22 to 40) and 11 at 50 (days 42 to 62), so the middle one of
    21 is a 50-value for the first time."""
    values = [58.0] * 21 + moving(50, 40)
    values[:3] = [57.0, 59.0, 58.0]
    history = build_history(typed({KEY: 58.0}))
    offer = now(readings(values), history, monday(14))
    assert offer is not None
    assert offer.made_at == offer.valid_from == monday(9)
    assert offer.value == 50.0
    assert now(readings(values), history, monday(8)) is None


def test_not_now_holds_for_90_days() -> None:
    history = build_history(typed({KEY: 58.0}))
    found = readings(moving(50, 150))
    no = (Dismissal(KEY, 50.0, monday(10)),)
    assert now(found, history, monday(10) + timedelta(days=89), dismissed=no) is None
    assert now(found, history, monday(10) + timedelta(days=90), dismissed=no) is not None


# ================================================================ a watch that never measured


def test_a_number_that_never_changes_is_a_first_value_with_a_warning_and_never_against_his_own() -> None:
    same = readings([55.0] * 200)
    offer = now(same, build_history(), monday(50))
    assert offer is not None
    assert (offer.value, offer.confidence) == (55.0, Confidence.MEDIUM)
    assert offer.warnings == (WARN_HARDLY_CHANGES,)
    assert now(same, build_history(typed({KEY: 45.0})), monday(50)) is None


def test_the_apps_own_guess_written_for_ever_is_not_suggested() -> None:
    assert now(readings([60.0] * 200), build_history(), monday(50)) is None
    assert steps(readings([60.0] * 200), 400) == []
    offer = now(readings(moving(60, 20)), build_history(), monday(6))  # measured: then 60 is his
    assert offer is not None
    assert (offer.value, offer.warnings) == (60.0, ())


def test_next_to_a_watch_that_measures_one_that_does_not_is_left_out() -> None:
    old, new = readings([60.0] * 60), readings(moving(48, 12), first=61, watch="b")
    offer = now([*old, *new], build_history(), monday(13))  # 6 April: the window is days 49 to 90
    assert offer is not None
    assert (offer.value, len(offer.days)) == (48.0, 12)
    assert WARN_HARDLY_CHANGES not in offer.warnings


# ================================================================ two watches


def test_two_watches_worn_in_turn_never_push_the_value_back_and_forth() -> None:
    pairs = zip(moving(48, 120), moving(56, 120), strict=True)
    found = [r for i, (a, b) in enumerate(pairs)
             for r in (WatchReading(day(3 * i), a, watch="a"), WatchReading(day(3 * i + 1), b, watch="b"))]
    offer = now(found, build_history(), monday(20))
    assert offer is not None
    assert offer.warnings == (WARN_WATCHES_DIFFER,)
    for own in (48.0, 52.0, 56.0):  # one of the two is near it, or they are on both sides of it
        assert now(found, build_history(typed({KEY: own})), monday(20)) is None
    both_lower = now(found, build_history(typed({KEY: 64.0})), monday(20))
    assert both_lower is not None
    assert len(steps(found, 360)) == 1


def test_a_new_watch_that_reads_lower_counts_once_the_old_one_is_out_of_the_window() -> None:
    found = [*readings(moving(56, 50)), *readings(moving(48, 50), first=100, watch="b")]  # from 15 April
    history = build_history(typed({KEY: 56.0}))
    offer = now(found, history, monday(28))
    assert offer is not None
    # The old watch's last days: 94, 96, 98 (three count as worn). A window that starts after day 94 holds
    # two. A Monday is day 7n and its window starts on day 7n - 42: day 91 for n = 19, day 98 for n = 20.
    assert offer.made_at == monday(20)
    assert WARN_WATCHES_DIFFER not in offer.warnings


# ================================================================ gaps and the past


def test_after_a_long_break_it_waits_for_enough_days_again() -> None:
    found = [*readings(moving(50, 20)), *readings([60, 61, 59, 60, 61], first=200)]
    history = build_history(typed({KEY: 50.0}))
    assert now(found, history, monday(20)) is None  # nothing in the window: nothing to say
    assert now(found, history, monday(29)) is None  # day 203: two days
    offer = now(found, history, monday(30))  # day 210: five days
    assert offer is not None
    assert (offer.value, offer.warnings) == (60.0, (WARN_FEW_DAYS,))


def test_the_past_gets_few_steps_each_near_the_truth() -> None:
    """Five years with a known truth: 60, falling by 10 over a year and a half, 6 up for four months after an
    injury, a season's swing of 2 either way, a daily noise of 2.5 beats; 3 workouts a week."""
    dice = random.Random(4)  # noqa: S311 (made-up test data, not a secret)
    days_ = 5 * 365

    def true(d: int) -> float:
        level = 60 - 10 * min(1.0, max(0, d - 300) / 550) + (6 if 1200 <= d < 1320 else 0)
        return level + 2 * math.sin(2 * math.pi * d / 365)

    trained = [d for d in range(days_) if dice.random() < 3 / 7]
    found = [WatchReading(day(d), float(round(true(d) + dice.gauss(0, 2.5))), watch="a") for d in trained]
    listed = steps(found, days_)
    assert 3 <= len(listed) <= 8  # not one a week
    assert listed[0].back_dated
    assert all(abs(b.value - a.value) >= 5 for a, b in pairwise(listed))
    assert any(b.value > a.value for a, b in pairwise(listed))  # up again too
    history = accept(build_history(), *listed)
    off = []
    for d in trained:
        entry = history.entry_at(KEY, day(d))
        assert entry is not None
        off.append(abs(entry.value - true(d)))
    guess = [abs(60 - true(d)) for d in trained]
    assert sum(off) / len(off) < 2.5 < 6 < sum(guess) / len(guess)
    assert suggest_history(workouts(days_), history, home=UTC, resting=found) == ()  # all taken


def test_a_step_takes_the_better_supported_week_as_long_as_it_stays_a_step() -> None:
    first = steps(readings(moving(50, 30)), 70)
    assert len(first) == 1
    assert (first[0].confidence, first[0].warnings) == (Confidence.HIGH, ())
    assert first[0].made_at == monday(2)  # found on five days, shown with the week that has fourteen
    assert len(first[0].days) >= 14


def test_the_other_values_are_the_same_with_and_without_readings() -> None:
    all_curves = workouts(200)
    alone = suggest_history(all_curves, build_history(), home=UTC)
    both = suggest_history(all_curves, build_history(), home=UTC, resting=readings(moving(50, 60)))
    assert [s for s in both if s.key != KEY] == list(alone)


# ================================================================ odd input, and nothing shown


def test_a_suggestion_comes_back_from_its_stored_form() -> None:
    offer = now(readings(moving(50, 20)), build_history(), monday(6))
    assert offer is not None
    assert Suggestion.from_dict(json.loads(json.dumps(offer.to_dict()))) == offer
    for broken in ({"day": "2026-01-05"}, {"day": 5, "bpm": 50.0}, {"day": "x", "bpm": 50.0}):
        with pytest.raises(EngineError):
            DayValue.from_dict(broken)


def test_odd_readings_are_refused_and_none_prints_a_value() -> None:
    for start, bpm in ((datetime(2026, 1, 5), 50.0), (day(0), 0.0), (day(0), float("nan"))):
        with pytest.raises(EngineError):
            WatchReading(start, bpm)
    with pytest.raises(EngineError):
        suggest(workouts(10), build_history(), monday(2), home=UTC, resting=[50])  # type: ignore[list-item]
    reading = WatchReading(day(0), 47.0, 60, "serial-1234")
    printed = repr([reading, DayValue(date(2026, 1, 5), 47.0)])
    assert "47" not in printed
    assert "1234" not in printed
    assert "2026" not in printed
