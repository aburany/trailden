"""Thresholds found from made-up seasons, and their history."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from load_helpers import day, ride_day, steady

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.load import (
    ActivityCurves,
    Confidence,
    ManualEntry,
    ManualThresholds,
    Method,
    Reason,
    ThresholdSettings,
    build_history,
    compute_load,
    curves_of,
    estimate_thresholds,
    fit_critical_speed,
    hr_key,
    load_for_activity,
    prepare_activity,
    thresholds_at,
)
from trailden_engine.load.thresholds import (
    BASIS_ASSUMED,
    BASIS_CS_FALLBACK,
    BASIS_CS_FIT,
    BASIS_FTP,
    BASIS_MANUAL,
    NOTE_BACK_DATED,
    NOTE_COPIED_FROM_RIDE,
    NOTE_NO_HARD_EFFORT,
    NOTE_NOT_ESTABLISHED,
)
from trailden_engine.model import Activity
from trailden_engine.testing.arrays import make_activity

FTP_KEY = "ride.ftp"


def curves(activities: list[Activity]) -> list[ActivityCurves]:
    return [curves_of(prepare_activity(a)) for a in activities]


def season(hard: dict[int, float], days: int, **kwargs: object) -> list[Activity]:
    """A ride every day; the days named in ``hard`` have a hard 20 minutes at that power."""
    return [ride_day(i, hard_w=hard.get(i), **kwargs) for i in range(days)]  # type: ignore[arg-type]


def ftp_at(history, when: datetime) -> float | None:
    value = thresholds_at(history, when).get(FTP_KEY)
    return None if value is None else value.value


# ---------------------------------------------------------------- FTP from a made-up season


def test_four_months_of_rides_with_hard_20_minute_efforts_give_95_percent_of_the_best() -> None:
    hard = {2: 280.0, 32: 280.0, 62: 280.0, 92: 280.0}
    history = build_history(curves(season(hard, 120)))
    assert ftp_at(history, day(110)) == pytest.approx(0.95 * 280.0)  # 266 W
    value = thresholds_at(history, day(110)).get(FTP_KEY)
    assert value is not None
    assert value.basis == BASIS_FTP
    assert value.confidence in (Confidence.MEDIUM, Confidence.HIGH)
    assert value.activities_used >= 2
    assert value.window_to is not None
    assert value.window_from is not None
    assert value.window_to - value.window_from == timedelta(days=90)
    assert len(history.sets) == 1  # the same value every week: no new entry


def test_the_first_estimate_is_back_dated_to_the_first_activity_and_marked() -> None:
    history = build_history(curves(season({2: 280.0}, 40)))
    first = history.sets[0]
    assert first.valid_from == day(0)  # the first activity's start, not the first weekly evaluation
    assert first.back_dated
    value = first.get(FTP_KEY)
    assert value is not None
    assert NOTE_BACK_DATED in value.notes
    assert ftp_at(history, day(0)) == pytest.approx(266.0)
    assert ftp_at(history, day(0) - timedelta(seconds=1)) is None  # nothing before the first activity


def test_a_load_that_uses_a_back_dated_threshold_says_so() -> None:
    history = build_history(curves(season({2: 280.0}, 40)))
    result = load_for_activity(ride_day(5), history)
    power = result.method_result(Method.POWER)
    assert power is not None
    assert Reason.THRESHOLDS_BACK_DATED.value in power.reasons  # day 5 is before the estimate of day 7
    assert result.thresholds_valid_from == day(0)
    # the set stays in force for months, but a ride after the estimate date did not need dating back
    later = load_for_activity(ride_day(30), history).method_result(Method.POWER)
    assert later is not None
    assert Reason.THRESHOLDS_BACK_DATED.value not in later.reasons
    assert load_for_activity(ride_day(30), history).thresholds_valid_from == day(0)


def test_a_ride_on_day_10_and_one_on_day_100_use_the_sets_valid_on_those_days() -> None:
    # 290 W is 3.6 % over 280 W: the 280 W efforts still in the window are its second witness (within 5 %),
    # so the rise is taken at once. (A bigger jump from one ride is capped: see test_load_review_cases.)
    hard = {2: 280.0, 32: 280.0, 62: 290.0, 92: 290.0, 122: 290.0}
    history = build_history(curves(season(hard, 150)))
    assert len(history.sets) == 2
    early, late = history.sets
    assert early.get(FTP_KEY).value == pytest.approx(266.0)  # type: ignore[union-attr]
    assert late.get(FTP_KEY).value == pytest.approx(275.5)  # type: ignore[union-attr]  # 0.95 x 290
    # the first Monday 00:00 UTC after the 290 W effort of day 62 (day 0 is Monday 5 January 2026, 08:00)
    assert late.valid_from == datetime(2026, 3, 9, tzinfo=UTC)
    assert day(62) < late.valid_from <= day(70)
    ride10 = load_for_activity(ride_day(10, hard_w=250.0), history)
    ride100 = load_for_activity(ride_day(100, hard_w=250.0), history)
    assert ride10.thresholds_valid_from == early.valid_from
    assert ride100.thresholds_valid_from == late.valid_from
    # the same ride is a harder ride against the lower FTP
    assert ride10.picked_points > ride100.picked_points


def test_a_tiny_change_makes_no_new_entry_and_a_real_one_does() -> None:
    tiny = {2: 280.0, 32: 281.0, 62: 280.0, 92: 281.0}  # 0.36 % at the largest: under the 2 % noise
    assert len(build_history(curves(season(tiny, 120))).sets) == 1
    real = {2: 280.0, 32: 287.0, 62: 287.0, 92: 287.0}  # 2.5 %: over it
    history = build_history(curves(season(real, 120)))
    assert len(history.sets) == 2
    assert ftp_at(history, day(110)) == pytest.approx(0.95 * 287.0)


def test_a_window_without_a_hard_effort_keeps_the_last_value() -> None:
    hard = {2: 280.0, 32: 280.0}  # then only easy riding, for months
    all_curves = curves(season(hard, 220))
    history = build_history(all_curves)
    assert len(history.sets) == 1
    assert ftp_at(history, day(200)) == pytest.approx(
        266.0
    )  # day 200: the hard efforts are out of the window
    # what the estimate itself says on that day: the easy 150 W gives 142.5 W, with nothing hard behind it
    found = estimate_thresholds(all_curves, day(200), reference={FTP_KEY: 266.0})[FTP_KEY]
    assert found.value == pytest.approx(0.95 * 150.0)
    assert found.confidence is Confidence.LOW
    assert NOTE_NO_HARD_EFFORT in found.notes
    # It is the lack of a hard effort that holds the value: the same months with two hard 20-minute efforts
    # at 230 W (which agree with each other) come down to 0.95 x 230 = 218.5 W.
    with_efforts = curves(season({**hard, 150: 230.0, 164: 230.0}, 220))
    assert ftp_at(build_history(with_efforts), day(200)) == pytest.approx(218.5)


def test_a_wrong_high_first_value_is_let_go_when_it_has_left_the_window() -> None:
    """The first value may come from one hard effort (there is nothing yet to protect). If that effort was
    wrong (someone else's bike, 330 W), it is held only while it is in the 90-day window: after that the
    honest efforts, which agree with each other, take over. A manual value ends it at once."""
    hard = {2: 330.0, 32: 280.0, 62: 280.0, 92: 280.0, 122: 280.0, 152: 280.0}
    all_curves = curves(season(hard, 180))
    history = build_history(all_curves)
    assert ftp_at(history, day(20)) == pytest.approx(0.95 * 330.0)  # 313.5 W
    assert ftp_at(history, day(90)) == pytest.approx(0.95 * 330.0)  # day 2 is still inside the 90 days
    # Monday 13 April (day 97.67): the window starts on day 7.67, the 330 W ride is out, and the 280 W
    # efforts of days 32, 62 and 92 agree: 266 W
    assert ftp_at(history, datetime(2026, 4, 13, tzinfo=UTC)) == pytest.approx(266.0)
    assert ftp_at(history, day(175)) == pytest.approx(266.0)
    released = build_history(all_curves, ManualThresholds((ManualEntry(FTP_KEY, 266.0, day(10)),)))
    assert ftp_at(released, day(20)) == 266.0


def test_a_real_but_small_fall_is_followed() -> None:
    hard = {2: 280.0, 32: 280.0, 62: 260.0, 92: 260.0, 122: 260.0, 152: 260.0}  # 7 % lower
    history = build_history(curves(season(hard, 180)))
    assert ftp_at(history, day(175)) == pytest.approx(0.95 * 260.0)  # 247 W: followed, not held


def test_the_window_before_a_date_never_holds_the_activity_that_starts_on_it() -> None:
    all_curves = curves(season({10: 300.0}, 30))
    assert FTP_KEY not in {
        k for k in estimate_thresholds([c for c in all_curves if c.start >= day(10)], day(10))
    }
    after = estimate_thresholds(all_curves, day(10) + timedelta(seconds=1))
    assert after[FTP_KEY].value == pytest.approx(0.95 * 300.0)
    before = estimate_thresholds(all_curves, day(10))  # the ride that starts at this instant is not yet known
    assert before[FTP_KEY].value == pytest.approx(0.95 * 150.0)


def test_old_rides_leave_the_90_day_window_but_not_the_year_for_max_heart_rate() -> None:
    old = make_activity(
        sport="cycling", power=np.full(1500, 200.0), heart_rate=np.full(1500, 188.0), start=day(0)
    )
    found = estimate_thresholds(curves([old]), day(150))
    assert FTP_KEY not in found  # day 0 is 150 days before: outside the 90
    assert found[hr_key("ride", "max_hr")].value == pytest.approx(188.0)  # inside the 365
    gone = estimate_thresholds(curves([old]), day(400))
    assert hr_key("ride", "max_hr") not in gone


def test_a_value_first_found_later_is_dated_back_into_the_earlier_entries() -> None:
    powerless = [
        make_activity(sport="cycling", heart_rate=np.full(3900, 120.0), start=day(i), speed=None)
        for i in range(30)
    ]
    later = [ride_day(i, hard_w=280.0) for i in range(30, 60)]
    history = build_history(curves(powerless + later))
    assert len(history.sets) >= 1
    assert ftp_at(history, day(1)) == pytest.approx(266.0)  # known only from day 30 on, true from the start
    value = thresholds_at(history, day(1)).get(FTP_KEY)
    assert value is not None
    assert NOTE_BACK_DATED in value.notes


# ---------------------------------------------------------------- manual values always win


def test_a_manual_value_wins_from_its_date_and_the_estimate_stays_before_it() -> None:
    manual = ManualThresholds((ManualEntry(FTP_KEY, 300.0, day(20)),))
    hard = {2: 280.0, 32: 290.0, 62: 290.0, 92: 290.0}
    history = build_history(curves(season(hard, 120)), manual)
    assert ftp_at(history, day(10)) == pytest.approx(266.0)  # the estimate, before the manual date
    after = thresholds_at(history, day(25)).get(FTP_KEY)
    assert after is not None
    assert after.value == 300.0
    assert after.basis == BASIS_MANUAL
    assert after.confidence is Confidence.HIGH
    assert ftp_at(history, day(110)) == 300.0  # a later estimate (275.5) does not displace it


def test_a_manual_value_older_than_the_activities_beats_a_back_dated_estimate() -> None:
    manual = ManualThresholds((ManualEntry(FTP_KEY, 210.0, datetime(2025, 6, 1, tzinfo=UTC)),))
    history = build_history(curves(season({2: 280.0}, 40)), manual)
    assert ftp_at(history, day(0)) == 210.0
    assert ftp_at(history, day(30)) == 210.0


def test_a_later_manual_value_replaces_an_earlier_one() -> None:
    manual = ManualThresholds((ManualEntry(FTP_KEY, 240.0, day(0)), ManualEntry(FTP_KEY, 255.0, day(50))))
    history = build_history([], manual)
    assert ftp_at(history, day(49)) == 240.0
    assert ftp_at(history, day(50)) == 255.0


def test_manual_values_are_checked() -> None:
    for bad in (("ride.ftp", -1.0), ("ride.ftp", float("nan")), ("ride.flux", 1.0)):
        with pytest.raises(EngineError) as caught:
            ManualEntry(bad[0], bad[1], day(0))
        assert caught.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError):
        ManualEntry("ride.ftp", 250.0, datetime(2026, 1, 1))


# ---------------------------------------------------------------- lookups


def test_thresholds_at_needs_the_start_instant_not_a_date() -> None:
    history = build_history(curves(season({2: 280.0}, 40)))
    with pytest.raises(EngineError) as caught:
        thresholds_at(history, date(2026, 1, 20))  # type: ignore[arg-type]
    assert caught.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError):
        thresholds_at(history, datetime(2026, 1, 20, 9, 0))
    assert thresholds_at(history, datetime(2026, 1, 20, 9, 0, tzinfo=UTC)).valid_from == day(0)


def test_thresholds_at_uses_the_instant_to_the_second() -> None:
    manual = ManualThresholds((ManualEntry(FTP_KEY, 255.0, day(50)),))
    history = build_history([], manual)
    assert ftp_at(history, day(50) - timedelta(seconds=1)) is None
    assert ftp_at(history, day(50)) == 255.0


def test_before_any_entry_only_the_assumed_resting_heart_rate_exists() -> None:
    empty = thresholds_at(build_history([]), day(5))
    assert empty.valid_from is None
    assert set(empty.values) == {"athlete.resting_hr"}  # one value for the athlete, not one per group
    value = empty.values["athlete.resting_hr"]
    assert value.value == 60.0
    assert value.basis == BASIS_ASSUMED
    assert value.confidence is Confidence.LOW


def test_resting_heart_rate_is_assumed_until_it_is_entered_by_hand() -> None:
    activity = steady("cycling", 1800, hr=140.0)
    manual_without_rest = ManualThresholds(
        (ManualEntry("ride.threshold_hr", 160.0, day(0)), ManualEntry("ride.max_hr", 190.0, day(0)))
    )
    result = compute_load(
        prepare_activity(activity), thresholds_at(build_history([], manual_without_rest), day(1))
    )
    hr = result.method_result(Method.HEART_RATE)
    assert hr is not None
    assert Reason.ASSUMED_RESTING_HR.value in hr.reasons
    assert hr.confidence is Confidence.LOW
    entered = ManualThresholds(
        (*manual_without_rest.entries, ManualEntry("athlete.resting_hr", 50.0, day(0)))
    )
    result = compute_load(prepare_activity(activity), thresholds_at(build_history([], entered), day(1)))
    hr = result.method_result(Method.HEART_RATE)
    assert hr is not None
    assert Reason.ASSUMED_RESTING_HR.value not in hr.reasons
    assert hr.confidence is Confidence.HIGH


# ---------------------------------------------------------------- heart rate thresholds


def test_max_heart_rate_and_threshold_heart_rate_come_from_the_hard_efforts() -> None:
    activities = [
        ride_day(
            i,
            hard_w=280.0 if i % 30 == 2 else None,
            hard_hr=175.0 if i % 30 == 2 else None,
            easy_hr=120.0,
            with_hr=True,
        )
        for i in range(100)
    ]
    history = build_history(curves(activities))
    final = thresholds_at(history, day(99))
    top, thr = final.get(hr_key("ride", "max_hr")), final.get(hr_key("ride", "threshold_hr"))
    assert top is not None
    assert thr is not None
    assert top.value == pytest.approx(175.0)  # the second highest 5-second mean of the year
    assert thr.value == pytest.approx(0.95 * 175.0)  # the best 20 minutes of the last 90 days
    assert thr.confidence in (Confidence.MEDIUM, Confidence.HIGH)
    # swimming and hiking heart rates take the ride values in force (there are no runs), one level less sure.
    # They are worked out when the set is looked up; an estimate holds only run and ride values.
    copied = final.get(hr_key("other", "max_hr"))
    assert copied is not None
    assert copied.value == pytest.approx(175.0)
    assert NOTE_COPIED_FROM_RIDE in copied.notes
    assert copied.confidence.rank == top.confidence.rank - 1
    swim = final.get(hr_key("swim", "threshold_hr"))
    assert swim is not None
    assert swim.value == thr.value
    found = estimate_thresholds(curves(activities), day(99))
    assert not [key for key in found if key.startswith(("swim.", "other.", "athlete."))]


def test_one_wild_peak_does_not_set_the_maximum() -> None:
    rides = []
    for i, peak in enumerate((178.0, 176.0, 177.0, 215.0)):  # 215 is a single odd activity
        hr = np.full(1500, 120.0)
        hr[500:520] = peak
        rides.append(make_activity(sport="cycling", heart_rate=hr, start=day(i)))
    found = estimate_thresholds(curves(rides), day(10))[hr_key("ride", "max_hr")]
    assert found.value == pytest.approx(178.0)  # the second highest of four
    assert found.activities_used == 4
    assert found.confidence is Confidence.MEDIUM  # the top peak does not agree with the others


def test_a_maximum_is_high_confidence_only_when_the_top_three_agree() -> None:
    def rides(peaks: tuple[float, ...]) -> list[Activity]:
        out = []
        for i, peak in enumerate(peaks):
            hr = np.full(1500, 120.0)
            hr[500:520] = peak
            out.append(make_activity(sport="cycling", heart_rate=hr, start=day(i)))
        return out

    key = hr_key("ride", "max_hr")
    agree = estimate_thresholds(curves(rides((178.0, 176.0, 175.0, 120.0))), day(10))[key]
    assert agree.value == pytest.approx(176.0)
    assert agree.confidence is Confidence.HIGH
    # A single true maximum among easy rides is ignored: with this little data it can't be told from a wild
    # reading. The value (120) is then the level of every ride, which no maximum is: low confidence, so it
    # never enters the history.
    thin = estimate_thresholds(curves(rides((175.0, 120.0, 120.0))), day(10))[key]
    assert thin.value == pytest.approx(120.0)
    assert thin.confidence is Confidence.LOW
    assert NOTE_NOT_ESTABLISHED in thin.notes


def test_an_easy_window_gives_no_threshold_heart_rate_it_can_trust() -> None:
    rides = []
    for i in range(
        5
    ):  # easy rides with one 30-second burst to 190 each: the maximum is known, no hard 20 minutes
        hr = np.full(1500, 125.0)
        hr[700:730] = 190.0
        rides.append(make_activity(sport="cycling", heart_rate=hr, start=day(i)))
    found = estimate_thresholds(curves(rides), day(10))
    assert found[hr_key("ride", "max_hr")].value == pytest.approx(190.0)
    thr = found[hr_key("ride", "threshold_hr")]
    # the best 20 minutes average 126.6 bpm, under 80 % of the 190 maximum: not a hard effort
    assert thr.value == pytest.approx(0.95 * (1170 * 125 + 30 * 190) / 1200)
    assert thr.confidence is Confidence.LOW
    assert NOTE_NO_HARD_EFFORT in thr.notes


# ---------------------------------------------------------------- critical speed and CSS


def test_the_two_parameter_model_finds_cs_and_d_prime_exactly_from_exact_data() -> None:
    best = {t: 3.5 + 200.0 / t for t in (180, 300, 600, 1200)}  # CS 3.5 m/s, D' 200 m
    cs, d_prime, misfit = fit_critical_speed(best)  # type: ignore[misc]
    assert cs == pytest.approx(3.5, abs=1e-9)
    assert d_prime == pytest.approx(200.0, abs=1e-6)
    assert misfit == pytest.approx(0.0, abs=1e-12)


def test_the_fit_is_refused_when_it_is_nonsense() -> None:
    assert fit_critical_speed({180: 3.5, 300: 3.5}) is None  # two points
    assert fit_critical_speed({t: 3.0 for t in (180, 300, 600, 1200)}) is None  # flat: D' is 0
    assert fit_critical_speed({180: 3.0, 300: 3.1, 600: 3.3, 1200: 3.6}) is None  # faster for longer: D' < 0
    assert fit_critical_speed({t: 3.5 + 900.0 / t for t in (180, 300, 600, 1200)}) is None  # D' 900 m
    noisy = {180: 4.6, 300: 4.0, 600: 4.2, 1200: 3.4}
    assert fit_critical_speed(noisy) is None  # the model is 9 % off the 3-minute speed


def run_for(i: int, minutes_s: int, speed: float) -> Activity:
    """A 25-minute outdoor run: 5 easy minutes, ``minutes_s`` seconds at ``speed``, easy again."""
    parts = np.concatenate(
        [np.full(300, 2.5), np.full(minutes_s, speed), np.full(1500 - 300 - minutes_s, 2.5)]
    )
    return make_activity(sport="running", speed=parts, altitude=np.full(1500, 100.0), start=day(i))


def test_critical_speed_is_found_from_efforts_of_3_to_20_minutes() -> None:
    runs = [run_for(i, t, 3.5 + 200.0 / t) for i, t in enumerate((180, 300, 600, 1200))]
    found = estimate_thresholds(curves(runs), day(20))["run.critical_speed"]
    assert found.value == pytest.approx(3.5, abs=1e-6)
    assert found.basis == BASIS_CS_FIT
    # Each best hangs on one run: without the 20-minute run the fit is refused and 95 % of the next best 20
    # minutes is 3.01 m/s, 14 % lower. So it is medium, not high: there is no second witness.
    assert found.confidence is Confidence.MEDIUM
    assert found.activities_used == 4


def test_when_the_fit_is_nonsense_critical_speed_falls_back_to_95_percent_of_the_best_20_minutes() -> None:
    runs = [
        make_activity(sport="running", speed=np.full(1500, 3.0), altitude=np.full(1500, 100.0), start=day(i))
        for i in range(3)
    ]
    found = estimate_thresholds(curves(runs), day(20))["run.critical_speed"]
    assert found.basis == BASIS_CS_FALLBACK
    assert found.value == pytest.approx(0.95 * 3.0)


def test_treadmill_runs_do_not_make_pace_markers() -> None:
    belts = [
        make_activity(
            sport="running", sub_sport="treadmill", speed=np.full(1500, 5.0), has_gps=False, start=day(i)
        )
        for i in range(3)
    ]
    assert "run.critical_speed" not in estimate_thresholds(curves(belts), day(20))


def swim_for(i: int, effort_s: int, speed: float) -> Activity:
    """A swim with a speed stream: easy at 0.8 m/s, an effort of ``effort_s`` seconds at ``speed``."""
    stream = np.concatenate(
        [np.full(300, 0.8), np.full(effort_s, speed), np.full(1500 - 300 - effort_s, 0.8)]
    )
    return make_activity(
        sport="swimming", sub_sport="lap_swimming", speed=stream, has_gps=False, start=day(i)
    )


def test_css_is_only_a_low_confidence_suggestion_and_manual_values_are_what_swim_load_uses() -> None:
    swims = [swim_for(i, t, 1.0 + 30.0 / t) for i, t in enumerate((180, 300, 600, 1200))]  # CSS 1.0, D' 30 m
    suggestion = estimate_thresholds(curves(swims), day(20))["swim.css"]
    assert suggestion.value == pytest.approx(1.0, abs=1e-6)
    assert suggestion.confidence is Confidence.LOW
    history = build_history(curves(swims))
    assert thresholds_at(history, day(20)).get("swim.css") is None  # never taken into the history by itself
    manual = build_history(curves(swims), ManualThresholds((ManualEntry("swim.css", 0.95, day(0)),)))
    assert thresholds_at(manual, day(20)).get("swim.css").value == 0.95  # type: ignore[union-attr]


def test_settings_are_checked_and_round_trip() -> None:
    with pytest.raises(EngineError):
        ThresholdSettings(window_days=0)
    with pytest.raises(EngineError):
        ThresholdSettings(window_days=90, max_hr_window_days=30)
    with pytest.raises(EngineError):
        ThresholdSettings(noise_fraction=float("nan"))
    s = ThresholdSettings(window_days=60, noise_bpm=3.0)
    assert ThresholdSettings.from_dict(s.to_dict()) == s
