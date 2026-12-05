"""The threshold history (only what the athlete set), and what the windows of made-up seasons say."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from load_helpers import curves, day, ride_day, steady, typed

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.load import (
    Confidence,
    Method,
    Reason,
    SuggestionRef,
    ThresholdEntry,
    ThresholdHistory,
    ThresholdSettings,
    build_history,
    compute_load,
    estimate_thresholds,
    fit_critical_speed,
    hr_key,
    load_for_activity,
    prepare_activity,
    thresholds_at,
)
from trailden_engine.load.estimates import (
    BASIS_CS_FALLBACK,
    BASIS_CS_FIT,
    BASIS_FTP,
    NUM_HR_20MIN,
    NUM_HR_PEAK,
    NUM_POWER_20MIN,
    WARN_HR_SPIKE,
    WARN_NO_HARD_EFFORT,
    WARN_NOT_ESTABLISHED,
    WARN_SINGLE_ACTIVITY,
    WARN_SWIM_RESTS,
)
from trailden_engine.load.thresholds import (
    BASIS_ACCEPTED,
    BASIS_ASSUMED,
    BASIS_MANUAL,
    NOTE_BACK_DATED,
    NOTE_COPIED_FROM_RIDE,
)
from trailden_engine.model import Activity
from trailden_engine.testing.arrays import make_activity

FTP_KEY = "ride.ftp"
RIDE_MAX = "ride.max_hr"
RIDE_THR = "ride.threshold_hr"


def season(hard: dict[int, float], days: int, **kwargs: object) -> list[Activity]:
    """A ride every day; the days named in ``hard`` have a hard 20 minutes at that power."""
    return [ride_day(i, hard_w=hard.get(i), **kwargs) for i in range(days)]  # type: ignore[arg-type]


def ftp_at(history: ThresholdHistory, when: datetime) -> float | None:
    value = thresholds_at(history, when).get(FTP_KEY)
    return None if value is None else value.value


# ---------------------------------------------------------------- the history: only what he set


def test_a_history_is_made_of_entries_and_there_is_no_way_to_put_an_estimate_in() -> None:
    assert build_history().entries == ()
    history = build_history(typed({FTP_KEY: 250.0}, day(0)))
    assert [(e.key, e.value, e.basis) for e in history.entries] == [(FTP_KEY, 250.0, BASIS_MANUAL)]
    # the season's hard efforts say 266 W; nothing of that is in force until a suggestion is accepted
    all_curves = curves(season({2: 280.0, 32: 280.0}, 60))
    assert estimate_thresholds(all_curves, day(50), history)[FTP_KEY].value == pytest.approx(266.0)
    assert ftp_at(history, day(50)) == 250.0
    with pytest.raises(EngineError):
        build_history(all_curves)  # type: ignore[arg-type]  # curves are no entries


def test_with_no_entry_for_a_value_the_load_falls_back_and_says_missing_threshold() -> None:
    result = load_for_activity(ride_day(10), build_history())
    assert result.picked_method is Method.FALLBACK
    power = result.method_result(Method.POWER)
    assert power is not None
    assert not power.possible
    assert power.reasons == (Reason.MISSING_THRESHOLD.value,)


def test_a_typed_in_value_is_in_force_from_its_date_and_a_later_one_replaces_it() -> None:
    entries = (ThresholdEntry(FTP_KEY, 240.0, day(0)), ThresholdEntry(FTP_KEY, 255.0, day(50)))
    history = build_history(entries)
    assert ftp_at(history, day(0) - timedelta(seconds=1)) is None
    assert ftp_at(history, day(49)) == 240.0
    assert ftp_at(history, day(50)) == 255.0
    value = thresholds_at(history, day(60)).get(FTP_KEY)
    assert value is not None
    assert (value.basis, value.confidence, value.notes) == (BASIS_MANUAL, Confidence.HIGH, ())
    assert value.made_at is None
    assert thresholds_at(history, day(60)).valid_from == day(50)
    assert build_history(tuple(reversed(entries))) == history  # the order they are given in does not matter


def test_entries_are_checked() -> None:
    for key, value in (("ride.ftp", -1.0), ("ride.ftp", float("nan")), ("ride.flux", 1.0)):
        with pytest.raises(EngineError) as caught:
            ThresholdEntry(key, value, day(0))
        assert caught.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError):
        ThresholdEntry("ride.ftp", 250.0, datetime(2026, 1, 1))  # a naive time
    with pytest.raises(EngineError):  # a typed-in value has no suggestion behind it ...
        ThresholdEntry("ride.ftp", 250.0, day(0), BASIS_MANUAL, Confidence.HIGH,
                       SuggestionRef("ride.ftp", day(0), 250.0))
    with pytest.raises(EngineError):  # ... and an accepted one must say which
        ThresholdEntry("ride.ftp", 250.0, day(0), BASIS_ACCEPTED, Confidence.MEDIUM)
    with pytest.raises(EngineError):  # a suggestion is never low, so an accepted entry is not either
        ThresholdEntry("ride.ftp", 250.0, day(0), BASIS_ACCEPTED, Confidence.LOW,
                       SuggestionRef("ride.ftp", day(0), 250.0))
    with pytest.raises(EngineError):  # the reference is to a suggestion of this key and value
        ThresholdEntry("ride.ftp", 250.0, day(0), BASIS_ACCEPTED, Confidence.MEDIUM,
                       SuggestionRef("ride.ftp", day(0), 251.0))


def test_two_entries_for_the_same_value_and_instant_are_refused() -> None:
    with pytest.raises(EngineError) as caught:
        build_history((ThresholdEntry(FTP_KEY, 240.0, day(0)), ThresholdEntry(FTP_KEY, 255.0, day(0))))
    assert caught.value.code is ErrorCode.INVALID_INPUT


def test_an_accepted_entry_carries_its_suggestion_and_its_confidence_into_the_lookup() -> None:
    made = datetime(2026, 2, 9, tzinfo=UTC)
    entry = ThresholdEntry(FTP_KEY, 266.0, day(0), BASIS_ACCEPTED, Confidence.MEDIUM,
                           SuggestionRef(FTP_KEY, made, 266.0), back_dated=True)
    value = thresholds_at(build_history((entry,)), day(3)).get(FTP_KEY)
    assert value is not None
    assert (value.value, value.basis, value.confidence) == (266.0, BASIS_ACCEPTED, Confidence.MEDIUM)
    assert value.notes == (NOTE_BACK_DATED,)
    assert value.made_at == made
    assert ThresholdEntry.from_dict(entry.to_dict()) == entry


def test_a_load_says_back_dated_only_when_its_activity_started_before_the_suggestion_was_made() -> None:
    made = datetime(2026, 1, 12, tzinfo=UTC)  # the first Monday after day 0
    entry = ThresholdEntry(FTP_KEY, 266.0, day(0), BASIS_ACCEPTED, Confidence.HIGH,
                           SuggestionRef(FTP_KEY, made, 266.0), back_dated=True)
    history = build_history((entry,))
    early = load_for_activity(ride_day(5), history).method_result(Method.POWER)
    assert early is not None
    assert Reason.THRESHOLDS_BACK_DATED.value in early.reasons  # day 5 is before Monday 12 January
    assert load_for_activity(ride_day(5), history).thresholds_valid_from == day(0)
    # the value stays in force for months, but a ride after that Monday did not need dating back
    later = load_for_activity(ride_day(30), history).method_result(Method.POWER)
    assert later is not None
    assert Reason.THRESHOLDS_BACK_DATED.value not in later.reasons


# ---------------------------------------------------------------- lookups


def test_thresholds_at_needs_the_start_instant_not_a_date() -> None:
    history = build_history(typed({FTP_KEY: 266.0}, day(0)))
    with pytest.raises(EngineError) as caught:
        thresholds_at(history, date(2026, 1, 20))  # type: ignore[arg-type]
    assert caught.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError):
        thresholds_at(history, datetime(2026, 1, 20, 9, 0))
    assert thresholds_at(history, datetime(2026, 1, 20, 9, 0, tzinfo=UTC)).valid_from == day(0)


def test_thresholds_at_uses_the_instant_to_the_second() -> None:
    history = build_history(typed({FTP_KEY: 255.0}, day(50)))
    assert ftp_at(history, day(50) - timedelta(seconds=1)) is None
    assert ftp_at(history, day(50)) == 255.0


def test_before_any_entry_only_the_assumed_resting_heart_rate_exists() -> None:
    empty = thresholds_at(build_history(), day(5))
    assert empty.valid_from is None
    assert set(empty.values) == {"athlete.resting_hr"}  # one value for the athlete, not one per group
    value = empty.values["athlete.resting_hr"]
    assert value.value == 60.0
    assert value.basis == BASIS_ASSUMED
    assert value.confidence is Confidence.LOW


def test_resting_heart_rate_is_assumed_until_it_is_entered_by_hand() -> None:
    activity = steady("cycling", 1800, hr=140.0)
    without_rest = typed({RIDE_THR: 160.0, RIDE_MAX: 190.0}, day(0))
    result = compute_load(prepare_activity(activity), thresholds_at(build_history(without_rest), day(1)))
    hr = result.method_result(Method.HEART_RATE)
    assert hr is not None
    assert Reason.ASSUMED_RESTING_HR.value in hr.reasons
    assert hr.confidence is Confidence.LOW
    entered = (*without_rest, ThresholdEntry("athlete.resting_hr", 50.0, day(0)))
    result = compute_load(prepare_activity(activity), thresholds_at(build_history(entered), day(1)))
    hr = result.method_result(Method.HEART_RATE)
    assert hr is not None
    assert Reason.ASSUMED_RESTING_HR.value not in hr.reasons
    assert hr.confidence is Confidence.HIGH


def test_swim_and_hiking_heart_rates_take_the_ride_values_in_force_one_level_less_sure() -> None:
    found = thresholds_at(build_history(typed({RIDE_THR: 166.0, RIDE_MAX: 175.0}, day(0))), day(9))
    copied = found.get(hr_key("other", "max_hr"))
    assert copied is not None
    assert copied.value == 175.0
    assert NOTE_COPIED_FROM_RIDE in copied.notes
    assert copied.confidence is Confidence.MEDIUM  # one level under the typed-in value
    swim = found.get(hr_key("swim", "threshold_hr"))
    assert swim is not None
    assert swim.value == 166.0


# ---------------------------------------------------------------- what a window says: FTP


def test_four_months_of_rides_with_hard_20_minute_efforts_give_95_percent_of_the_best() -> None:
    hard = {2: 280.0, 32: 280.0, 62: 280.0, 92: 280.0}
    found = estimate_thresholds(curves(season(hard, 120)), day(110))[FTP_KEY]
    assert found.value == pytest.approx(0.95 * 280.0)  # 266 W
    assert found.basis == BASIS_FTP
    assert found.confidence is Confidence.HIGH  # days 32, 62 and 92 are in the 90 days; each stands out
    assert found.warnings == ()
    assert found.activities_used == 90  # day 20 to day 109: a ride a day
    assert found.window_to - found.window_from == timedelta(days=90)
    # the evidence: the three hard rides, each with the number that counts
    assert sorted(e.start for e in found.evidence) == [day(32), day(62), day(92)]
    for e in found.evidence:
        assert e.hard
        assert e.family == "ride"
        assert e.numbers[NUM_POWER_20MIN] == pytest.approx(280.0)


def test_an_easy_only_window_says_what_it_says_at_low_confidence() -> None:
    hard = {2: 280.0, 32: 280.0}  # then only easy riding, for months
    all_curves = curves(season(hard, 220))
    # day 200: the hard efforts are out of the window. The easy 150 W gives 142.5 W, with nothing hard behind
    found = estimate_thresholds(all_curves, day(200))[FTP_KEY]
    assert found.value == pytest.approx(0.95 * 150.0)
    assert found.confidence is Confidence.LOW
    assert found.warnings == (WARN_NO_HARD_EFFORT,)


def test_the_value_of_an_estimate_is_the_same_whatever_the_athlete_has_set() -> None:
    hard = {2: 280.0, 32: 280.0}
    all_curves = curves([ride_day(i, hard_w=hard.get(i), hard_hr=170.0 if i in hard else None, with_hr=True)
                         for i in range(220)])
    histories = [
        build_history(),
        build_history(typed({FTP_KEY: 266.0, RIDE_MAX: 176.0, RIDE_THR: 160.0}, day(0))),
        build_history(typed({FTP_KEY: 150.0, RIDE_MAX: 130.0, RIDE_THR: 100.0}, day(0))),
        build_history((ThresholdEntry(FTP_KEY, 400.0, day(0), BASIS_ACCEPTED, Confidence.HIGH,
                                      SuggestionRef(FTP_KEY, day(0), 400.0)),)),
    ]
    for when in (day(40), day(200)):
        values = [{key: e.value for key, e in estimate_thresholds(all_curves, when, h).items()}
                  for h in histories]
        assert set(values[0]) == {FTP_KEY, RIDE_MAX, RIDE_THR}
        assert all(v == values[0] for v in values[1:])
    # What he set changes only how sure an estimate is. Day 200, easy 150 W rides at 120 bpm: against an
    # FTP of 150 W they are as good as the value in force (hard); against nothing, 266 W or 400 W, not.
    easy = [estimate_thresholds(all_curves, day(200), h)[FTP_KEY].confidence for h in histories]
    assert easy == [Confidence.LOW, Confidence.LOW, Confidence.HIGH, Confidence.LOW]


def test_the_window_before_a_date_never_holds_the_activity_that_starts_on_it() -> None:
    all_curves = curves(season({10: 300.0}, 30))
    assert FTP_KEY not in estimate_thresholds([c for c in all_curves if c.start >= day(10)], day(10))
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
    assert found[RIDE_MAX].value == pytest.approx(188.0)  # inside the 365
    assert RIDE_MAX not in estimate_thresholds(curves([old]), day(400))


# ---------------------------------------------------------------- heart rate thresholds


def hr_rides() -> list[Activity]:
    return [
        ride_day(i, hard_w=280.0 if i % 30 == 2 else None, hard_hr=175.0 if i % 30 == 2 else None,
                 easy_hr=120.0, with_hr=True)
        for i in range(100)
    ]


def test_max_heart_rate_and_threshold_heart_rate_come_from_the_hard_efforts() -> None:
    all_curves = curves(hr_rides())
    found = estimate_thresholds(all_curves, day(99))
    top = found[RIDE_MAX]
    assert top.value == pytest.approx(175.0)  # the second highest 5-second mean of the year
    assert top.confidence is Confidence.HIGH  # the three highest peaks agree
    assert [e.numbers[NUM_HR_PEAK] for e in top.evidence] == [175.0, 175.0, 175.0]
    thr = found[RIDE_THR]
    assert thr.value == pytest.approx(0.95 * 175.0)  # the best 20 minutes of the last 90 days
    # Without a max heart rate that he set, nothing says a heart rate was hard: low, never suggested.
    assert thr.confidence is Confidence.LOW
    assert thr.warnings == (WARN_NO_HARD_EFFORT,)
    # Against the max he set (175 bpm for 20 minutes is 92 % of 190): the efforts of days 32, 62 and 92.
    his = build_history(typed({RIDE_MAX: 190.0}, day(0)))
    sure = estimate_thresholds(all_curves, day(99), his)[RIDE_THR]
    assert sure.value == thr.value
    assert sure.confidence is Confidence.HIGH
    assert [e.numbers[NUM_HR_20MIN] for e in sure.evidence] == [175.0, 175.0, 175.0]
    # only run and ride heart rates are estimated; swim, "other" and the resting heart rate never are
    assert not [key for key in found if key.startswith(("swim.", "other.", "athlete."))]


def peak_rides(peaks: tuple[float, ...]) -> list[Activity]:
    out = []
    for i, peak in enumerate(peaks):
        hr = np.full(1500, 120.0)
        hr[500:520] = peak
        out.append(make_activity(sport="cycling", heart_rate=hr, start=day(i)))
    return out


def test_one_wild_peak_does_not_set_the_maximum() -> None:
    found = estimate_thresholds(curves(peak_rides((178.0, 176.0, 177.0, 215.0))), day(10))[RIDE_MAX]
    assert found.value == pytest.approx(178.0)  # the second highest of four
    assert found.activities_used == 4
    assert found.confidence is Confidence.MEDIUM  # the top peak does not agree with the others
    assert found.warnings == ()  # 178 has its second witness (177): the wild peak is simply ignored


def test_two_peaks_that_stand_alone_are_flagged_as_a_possible_spike() -> None:
    found = estimate_thresholds(curves(peak_rides((222.0, 176.0, 222.0, 175.0, 174.0))), day(10))[RIDE_MAX]
    assert found.value == pytest.approx(222.0)  # two files agree: the second highest is 222
    assert found.confidence is Confidence.MEDIUM
    assert found.warnings == (WARN_HR_SPIKE,)  # but the third highest is 46 bpm lower
    assert [e.numbers[NUM_HR_PEAK] for e in found.evidence] == [222.0, 222.0, 176.0]  # he sees why


def test_a_maximum_is_high_confidence_only_when_the_top_three_agree() -> None:
    agree = estimate_thresholds(curves(peak_rides((178.0, 176.0, 175.0, 120.0))), day(10))[RIDE_MAX]
    assert agree.value == pytest.approx(176.0)
    assert agree.confidence is Confidence.HIGH
    # A single true maximum among easy rides is ignored: with this little data it can't be told from a wild
    # reading. The value (120) is then the level of every ride, which no maximum is: low, never suggested.
    thin = estimate_thresholds(curves(peak_rides((175.0, 120.0, 120.0))), day(10))[RIDE_MAX]
    assert thin.value == pytest.approx(120.0)
    assert thin.confidence is Confidence.LOW
    assert thin.warnings == (WARN_NOT_ESTABLISHED,)


def test_an_easy_window_gives_no_threshold_heart_rate_it_can_trust() -> None:
    rides = []
    for i in range(5):  # easy rides with one 30-second burst to 190 each: the max is known, no hard 20 min
        hr = np.full(1500, 125.0)
        hr[700:730] = 190.0
        rides.append(make_activity(sport="cycling", heart_rate=hr, start=day(i)))
    history = build_history(typed({RIDE_MAX: 190.0}, day(-1)))
    found = estimate_thresholds(curves(rides), day(10), history)
    assert found[RIDE_MAX].value == pytest.approx(190.0)
    thr = found[RIDE_THR]
    # the best 20 minutes average 126.6 bpm, under 85 % of the 190 maximum: not a hard effort
    assert thr.value == pytest.approx(0.95 * (1170 * 125 + 30 * 190) / 1200)
    assert thr.confidence is Confidence.LOW
    assert thr.warnings == (WARN_NO_HARD_EFFORT,)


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
    # minutes is 3.01 m/s, 14 % lower. So it is medium, not high, and it says so.
    assert found.confidence is Confidence.MEDIUM
    assert found.warnings == (WARN_SINGLE_ACTIVITY,)
    assert found.activities_used == 4
    assert [e.start for e in found.evidence] == [day(i) for i in range(4)]  # the runs that hold a best
    assert found.evidence[3].numbers["best_20min_speed_mps"] == pytest.approx(3.5 + 200.0 / 1200)


def test_when_the_fit_is_nonsense_critical_speed_falls_back_to_95_percent_of_the_best_20_minutes() -> None:
    runs = [
        make_activity(sport="running", speed=np.full(1500, 3.0), altitude=np.full(1500, 100.0), start=day(i))
        for i in range(3)
    ]
    found = estimate_thresholds(curves(runs), day(20))["run.critical_speed"]
    assert found.basis == BASIS_CS_FALLBACK
    assert found.value == pytest.approx(0.95 * 3.0)


def test_critical_speed_from_a_single_run_is_low_confidence() -> None:
    v = np.full(900, 3.0)
    v[:180] = 3.8  # a 15-minute run with a fast first 3 minutes
    one = make_activity(sport="running", speed=v, altitude=np.full(900, 100.0), start=day(0))
    found = estimate_thresholds(curves([one]), day(7))["run.critical_speed"]
    assert found.confidence is Confidence.LOW  # nothing is left without that run
    assert found.warnings == (WARN_SINGLE_ACTIVITY,)
    assert found.activities_used == 1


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


def test_css_is_estimated_at_low_confidence_only_and_typed_in_values_are_what_swim_load_uses() -> None:
    swims = [swim_for(i, t, 1.0 + 30.0 / t) for i, t in enumerate((180, 300, 600, 1200))]  # CSS 1.0, D' 30 m
    found = estimate_thresholds(curves(swims), day(20))["swim.css"]
    assert found.value == pytest.approx(1.0, abs=1e-6)
    assert found.confidence is Confidence.LOW  # so it is never suggested: CSS is typed in
    assert found.warnings == (WARN_SWIM_RESTS,)
    history = build_history(typed({"swim.css": 0.95}, day(0)))
    assert thresholds_at(history, day(20)).get("swim.css").value == 0.95  # type: ignore[union-attr]


def test_settings_are_checked_and_round_trip() -> None:
    with pytest.raises(EngineError):
        ThresholdSettings(window_days=0)
    with pytest.raises(EngineError):
        ThresholdSettings(window_days=90, max_hr_window_days=30)
    with pytest.raises(EngineError):
        ThresholdSettings(noise_fraction=float("nan"))
    with pytest.raises(EngineError):
        ThresholdSettings(snooze_days=0)
    s = ThresholdSettings(window_days=60, noise_bpm=3.0, snooze_days=30)
    assert ThresholdSettings.from_dict(s.to_dict()) == s
