"""Suggestions: what is proposed, when it is shown, and how it becomes a threshold.

Every activity is made up. Expected numbers are worked out by hand in the test. Day 0 is Monday 5 January
2026, 08:00 UTC; suggestions are made on Mondays at 00:00 UTC, so "the Monday after day d" can be read off a
calendar. A ride of ``ride_day`` has no heart rate unless asked for: its hard 20 minutes count as hard because
they stand out from the rest of the ride (280 W against 150 W).
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from load_helpers import LONG_AGO, curves, day, import_all, ride_day, suggest, suggest_history, typed

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.load import (
    ActivityCurves,
    Confidence,
    Dismissal,
    Method,
    Reason,
    Suggestion,
    ThresholdHistory,
    ThresholdSettings,
    accept,
    build_history,
    estimate_thresholds,
    load_for_activity,
    thresholds_at,
)
from trailden_engine.load.estimates import (
    NUM_HR_20MIN,
    NUM_HR_PEAK,
    NUM_POWER_20MIN,
    WARN_HR_SPIKE,
    WARN_SHORT_HR_WINDOW,
    WARN_SINGLE_ACTIVITY,
)
from trailden_engine.load.suggestions import UNIT_BPM, UNIT_PERCENT, WARN_WITH_MAX
from trailden_engine.load.thresholds import BASIS_ACCEPTED, NOTE_BACK_DATED
from trailden_engine.model import Activity
from trailden_engine.testing.arrays import active_of, blocks, make_activity

FTP = "ride.ftp"
RIDE_MAX = "ride.max_hr"
RIDE_THR = "ride.threshold_hr"
CS = "run.critical_speed"


def monday(year: int, month: int, day_of_month: int) -> datetime:
    moment = datetime(year, month, day_of_month, tzinfo=UTC)
    assert moment.weekday() == 0  # a Monday, 00:00 UTC
    return moment


def rides(hard: dict[int, float], days: int, step: int = 1) -> list[Activity]:
    """A ride every ``step`` days; the days named in ``hard`` have a hard 20 minutes at that power."""
    return [ride_day(i, hard_w=hard.get(i)) for i in range(0, days, step)]


def only(found: tuple[Suggestion, ...], key: str) -> Suggestion:
    mine = [s for s in found if s.key == key]
    assert len(mine) == 1
    return mine[0]


def ftp_at(history: ThresholdHistory, when: datetime) -> float | None:
    value = thresholds_at(history, when).get(FTP)
    return None if value is None else value.value


def hr_ride(i: float, level: float, *, best20: float | None = None, peak: float | None = None) -> Activity:
    """An hour at heart rate ``level``; optionally 20 minutes at ``best20``, whose last 10 seconds are at
    ``peak`` (so the best 20 minutes average (1190 x best20 + 10 x peak) / 1200)."""
    hr = np.full(3600, float(level))
    if best20 is not None:
        hr[1000:2200] = best20
    if peak is not None:
        hr[2190:2200] = peak
    return make_activity(sport="cycling", heart_rate=hr, start=day(i))


# ================================================================ nothing changes until it is accepted


def test_an_estimate_changes_no_load_until_it_is_accepted_and_then_from_its_valid_from_on() -> None:
    all_curves = curves(rides({2: 280.0}, 40))
    history = build_history()
    ride = ride_day(30)
    before = load_for_activity(ride, history)
    assert before.picked_method is Method.FALLBACK  # no FTP is set: 3900 s at 50 points an hour
    assert before.picked_points == pytest.approx(3900 / 3600 * 50.0)
    assert before.method_result(Method.POWER).reasons == (Reason.MISSING_THRESHOLD.value,)  # type: ignore[union-attr]

    found = suggest(all_curves, history, day(35))
    offer = only(found, FTP)
    assert offer.value == pytest.approx(266.0)  # 0.95 x 280
    assert (offer.in_force, offer.change, offer.change_unit) == (None, None, UNIT_PERCENT)
    assert offer.made_at == monday(2026, 1, 12)  # the first Monday after day 2
    assert (offer.valid_from, offer.back_dated) == (day(0), True)  # a first value: back to the first ride
    assert history.entries == ()  # suggesting changed nothing
    assert load_for_activity(ride, history).picked_method is Method.FALLBACK

    accepted = accept(history, offer)
    assert history.entries == ()  # a history is never changed in place
    entry = accepted.entries[0]
    assert (entry.key, entry.value, entry.valid_from, entry.basis) == (
        FTP,
        offer.value,
        day(0),
        BASIS_ACCEPTED,
    )
    assert entry.suggestion == offer.ref  # which suggestion it was
    assert (entry.suggestion.made_at, entry.confidence) == (offer.made_at, offer.confidence)  # type: ignore[union-attr]
    after = load_for_activity(ride, accepted)
    assert after.picked_method is Method.POWER
    # 3900 s at 150 W against 266 W: 3900 / 3600 x (150 / 266)^2 x 100
    assert after.picked_points == pytest.approx(3900 / 3600 * (150 / 266) ** 2 * 100, rel=1e-9)
    assert after.thresholds_valid_from == day(0)
    # every load from valid_from on is re-scored: also a ride from before the suggestion was made
    first_week = load_for_activity(ride_day(1), accepted).method_result(Method.POWER)
    assert first_week is not None
    assert first_week.possible
    assert Reason.THRESHOLDS_BACK_DATED.value in first_week.reasons
    value = thresholds_at(accepted, day(1)).get(FTP)
    assert value is not None
    assert value.notes == (NOTE_BACK_DATED,)


def test_an_accepted_rise_counts_from_its_monday_and_not_before() -> None:
    all_curves = curves(rides({2: 280.0, 32: 280.0, 62: 300.0, 92: 300.0}, 120))
    history = build_history(typed({FTP: 266.0}, day(0)))
    offer = only(suggest(all_curves, history, day(100)), FTP)
    assert offer.valid_from == offer.made_at == monday(2026, 3, 9)  # the Monday after day 62
    accepted = accept(history, offer)
    assert ftp_at(accepted, monday(2026, 3, 9) - timedelta(seconds=1)) == 266.0
    assert ftp_at(accepted, monday(2026, 3, 9)) == pytest.approx(285.0)
    # the same ride is an easier ride against the higher FTP: (266 / 285)^2 times the points
    early, late = load_for_activity(ride_day(50), accepted), load_for_activity(ride_day(70), accepted)
    assert late.picked_points == pytest.approx(early.picked_points * (266.0 / 285.0) ** 2, rel=1e-9)
    assert late.thresholds_valid_from == monday(2026, 3, 9)


# ================================================================ the core rule


def test_a_week_proposes_the_same_value_whatever_the_history_holds_only_whether_it_is_shown_differs() -> None:
    all_curves = curves(rides({2: 280.0, 32: 280.0, 62: 300.0, 92: 300.0}, 120))
    empty = build_history()
    first = only(suggest(all_curves, empty, day(40)), FTP)  # 266 W, the season's first value
    histories = {
        "empty": empty,
        "typed in, lower": build_history(typed({FTP: 250.0})),
        "an earlier acceptance": accept(empty, first),
        "typed in, the same": build_history(typed({FTP: 285.0})),
        "typed in, higher": build_history(typed({FTP: 400.0})),
    }
    when = day(100)  # the week of Monday 13 April: the two 300 W efforts say 0.95 x 300 = 285 W
    proposed = {name: estimate_thresholds(all_curves, when, h)[FTP] for name, h in histories.items()}
    assert {e.value for e in proposed.values()} == {285.0}
    assert len({json.dumps([x.to_dict() for x in e.evidence]) for e in proposed.values()}) == 1
    shown = {name: [s for s in suggest(all_curves, h, when) if s.key == FTP] for name, h in histories.items()}
    assert [name for name, found in shown.items() if found] == [
        "empty",
        "typed in, lower",
        "an earlier acceptance",
    ]
    for found in shown.values():
        for offer in found:
            assert offer.value == 285.0
            assert [e.start for e in offer.evidence] == [day(62), day(92)]
    # what differs is what it is compared with, and so its dates
    assert [shown[name][0].in_force for name in ("empty", "typed in, lower", "an earlier acceptance")] == [
        None,
        250.0,
        266.0,
    ]
    assert shown["empty"][0].back_dated
    assert shown["an earlier acceptance"][0].change == pytest.approx((285.0 / 266.0 - 1) * 100)


def test_accepting_every_step_of_the_past_never_changes_what_a_later_week_proposes() -> None:
    all_curves = curves(rides({2: 280.0, 32: 280.0, 62: 300.0, 92: 300.0, 122: 310.0, 152: 310.0}, 200))
    alone = [s for s in suggest_history(all_curves, build_history()) if s.key == FTP]
    assert [s.value for s in alone] == pytest.approx([266.0, 285.0, 294.5])
    history = build_history()
    for step in alone:  # accept one, ask again: the later steps are the same values, with the same dates
        history = accept(history, step)
        later = [s for s in suggest_history(all_curves, history) if s.key == FTP]
        assert [(s.value, s.made_at) for s in later] == [
            (s.value, s.made_at) for s in alone if s.value > step.value
        ]
    # and the open suggestion of any week is the step the walk lists for it
    for step in alone[1:]:
        before = build_history(tuple(e for e in history.entries if e.value < step.value))
        open_now = only(suggest(all_curves, before, step.made_at + timedelta(days=2)), FTP)
        assert (open_now.value, open_now.made_at, open_now.valid_from) == (
            step.value,
            step.made_at,
            step.valid_from,
        )


# ================================================================ what is suggested


def test_a_real_rise_with_two_hard_efforts_is_suggested_with_its_evidence() -> None:
    all_curves = curves(rides({2: 280.0, 32: 280.0, 62: 300.0, 92: 300.0}, 120))
    history = build_history(typed({FTP: 266.0}, day(0)))
    # Monday 16 March: one 300 W effort so far. It is suggested, and says that it rests on one activity
    early = only(suggest(all_curves, history, day(70)), FTP)
    assert (early.value, early.confidence, early.warnings) == (
        285.0,
        Confidence.MEDIUM,
        (WARN_SINGLE_ACTIVITY,),
    )
    assert [e.start for e in early.evidence] == [day(62)]
    # Monday 13 April: the second one agrees. The same suggestion (same value, same date), now without doubt
    offer = only(suggest(all_curves, history, day(100)), FTP)
    assert offer.value == pytest.approx(0.95 * 300.0)
    assert offer.in_force == 266.0
    assert (offer.change, offer.change_unit) == (
        pytest.approx((285.0 / 266.0 - 1) * 100),
        UNIT_PERCENT,
    )  # +7.1 %
    assert offer.confidence is Confidence.HIGH
    assert offer.warnings == ()
    assert (offer.made_at, offer.valid_from, offer.back_dated) == (early.made_at, monday(2026, 3, 9), False)
    assert [(e.start, e.numbers[NUM_POWER_20MIN], e.hard) for e in offer.evidence] == [
        (day(62), 300.0, True),
        (day(92), 300.0, True),
    ]


def test_a_rise_that_rests_on_one_file_is_suggested_and_says_so() -> None:
    # a hard 20 minutes at 250 W every week; on day 28 a race: 281 W, 12 % more
    all_curves = curves(
        [ride_day(i, hard_w=(281.0 if i == 28 else 250.0) if i % 7 == 0 else None) for i in range(0, 60, 2)]
    )
    history = build_history(typed({FTP: 237.5}, day(0)))
    offer = only(suggest(all_curves, history, day(40)), FTP)
    assert offer.value == pytest.approx(0.95 * 281.0)  # 266.95: in full, not capped
    assert offer.confidence is Confidence.MEDIUM
    assert offer.warnings == (WARN_SINGLE_ACTIVITY,)  # the next best (237.5) is more than 5 % under it
    assert [(e.start, e.numbers[NUM_POWER_20MIN]) for e in offer.evidence] == [(day(28), 281.0)]
    assert offer.made_at == monday(2026, 2, 9)


def absurd_file_season() -> list[Activity]:
    """Rides every second day; an honest hard 20 minutes at 280 W every two weeks; and on day 30 one file
    with 20 minutes at 520 W (someone else's power meter)."""
    return [
        ride_day(i, hard_w=520.0 if i == 30 else (280.0 if i % 14 == 0 else None)) for i in range(0, 200, 2)
    ]


def test_one_absurd_520_watt_file_is_suggested_with_the_file_and_its_warning_and_changes_nothing() -> None:
    """Our choice: it is shown, not hidden. The evidence is that one file and the warning says so, so it is
    spotted in seconds; and it tells him there is a file to look at."""
    all_curves = curves(absurd_file_season())
    history = build_history(typed({FTP: 266.0}, day(0)))
    offer = only(suggest(all_curves, history, day(40)), FTP)
    assert offer.value == pytest.approx(0.95 * 520.0)  # 494 W
    assert offer.change == pytest.approx((494.0 / 266.0 - 1) * 100)  # +85.7 %
    assert offer.warnings == (WARN_SINGLE_ACTIVITY,)
    assert offer.confidence is Confidence.MEDIUM
    assert [(e.start, e.numbers[NUM_POWER_20MIN]) for e in offer.evidence] == [(day(30), 520.0)]
    assert ftp_at(history, day(190)) == 266.0  # nothing was accepted: every load is still against 266 W
    # dismissed, it is gone; and when the file has left the 90-day window, nothing is open any more
    gone = suggest(all_curves, history, day(41), dismissed=[Dismissal(FTP, offer.value, day(40))])
    assert not [s for s in gone if s.key == FTP]
    assert not [s for s in suggest(all_curves, history, day(130)) if s.key == FTP]


def test_at_most_one_suggestion_per_value_and_the_same_one_every_week_while_nothing_changes() -> None:
    all_curves = curves(rides({2: 280.0, 32: 280.0, 62: 300.0, 92: 300.0}, 130))
    history = build_history(typed({FTP: 266.0}, day(0)))
    weeks = [suggest(all_curves, history, day(d)) for d in (100, 107, 114, 121, 124.9)]
    for found in weeks:
        assert len({s.key for s in found}) == len(found)
    # from Monday 13 April on both 300 W efforts are in the window: the identical suggestion, week after week
    assert all(found == weeks[0] for found in weeks[1:])
    assert only(weeks[0], FTP).made_at == monday(2026, 3, 9)
    # a different value is a new suggestion, with its own date: it takes the place of the open one
    more = curves([*rides({2: 280.0, 32: 280.0, 62: 300.0, 92: 300.0}, 130), ride_day(111.5, hard_w=320.0)])
    newer = only(suggest(more, history, day(121)), FTP)
    assert (newer.value, newer.made_at) == (pytest.approx(304.0), monday(2026, 4, 27))


def test_a_suggestion_uses_the_last_monday_and_only_what_started_before_it() -> None:
    all_curves = curves(rides({2: 280.0, 32: 280.0, 100: 300.0}, 104))  # day 100 is Wednesday 15 April
    history = build_history(typed({FTP: 266.0}, day(0)))
    assert not suggest(all_curves, history, day(103))  # Saturday: the ride is after Monday 13 April
    offer = only(suggest(all_curves, history, monday(2026, 4, 20)), FTP)  # the next Monday, at 00:00 sharp
    assert (offer.value, offer.made_at) == (285.0, monday(2026, 4, 20))


def test_a_value_he_has_just_set_gets_no_suggestion_until_the_next_monday() -> None:
    all_curves = curves(rides({2: 280.0, 32: 280.0, 62: 300.0, 92: 300.0, 110: 300.0}, 130))
    wednesday = day(100)  # after Monday 13 April
    history = build_history((*typed({FTP: 266.0}, day(0)), *typed({FTP: 270.0}, wednesday)))
    assert not suggest(all_curves, history, day(103))  # he typed 270 W on Wednesday: nothing this week
    offer = only(suggest(all_curves, history, day(108)), FTP)  # Monday 20 April: 285 W is 5.6 % over 270 W
    assert (offer.value, offer.in_force, offer.made_at) == (285.0, 270.0, monday(2026, 4, 20))
    assert ftp_at(accept(history, offer), day(109)) == 285.0  # accepting it takes effect


def test_a_steady_hard_hour_counts_as_hard_only_against_a_value_that_is_set() -> None:
    # an hour at 285 W, steady, no heart rate: it does not stand out from itself. Its 20 minutes say 270.75 W
    steady = [make_activity(sport="cycling", power=np.full(3600, 285.0), start=day(i)) for i in (10, 20)]
    all_curves = curves([*rides({}, 40), *steady])
    assert not suggest(all_curves, build_history(), day(30))  # nothing says these were hard: no first value
    offer = only(suggest(all_curves, build_history(typed({FTP: 250.0}, day(0))), day(30)), FTP)
    # over the FTP he set, they are as good as anything that value stands for
    assert (offer.value, offer.confidence, offer.warnings) == (pytest.approx(270.75), Confidence.HIGH, ())


def test_weekly_wobble_is_not_suggested_only_a_change_of_2_percent() -> None:
    history = build_history(typed({FTP: 266.0}, day(0)))
    tiny = curves(rides({2: 280.0, 32: 285.0, 62: 285.0}, 90))  # +1.8 %: under the 2 % that matters
    assert not suggest(tiny, history, day(80))
    real = curves(rides({2: 280.0, 32: 286.0, 62: 286.0}, 90))  # +2.1 %
    assert only(suggest(real, history, day(80)), FTP).value == pytest.approx(0.95 * 286.0)


# ================================================================ dismissals


def test_a_dismissed_suggestion_is_not_made_again_for_90_days_within_5_percent_of_its_value() -> None:
    hard = {2: 280.0, 32: 280.0, **{d: 300.0 for d in range(62, 300, 30)}}  # 300 W efforts go on all year
    all_curves = curves(rides(hard, 300))
    history = build_history(typed({FTP: 266.0}, day(0)))
    offer = only(suggest(all_curves, history, day(100)), FTP)
    no = [Dismissal(FTP, offer.value, day(100))]  # dismissed on day 100
    assert not suggest(all_curves, history, day(100), dismissed=no)
    assert not suggest(all_curves, history, day(189.9), dismissed=no)  # 89.9 days later: still quiet
    back = only(suggest(all_curves, history, day(190), dismissed=no), FTP)  # 90 days later it may come back
    assert back == only(suggest(all_curves, history, day(190)), FTP)
    assert back.made_at == offer.made_at  # the same suggestion as before
    # a dismissal counts from the moment it was made, not before
    assert suggest(all_curves, history, day(100), dismissed=[Dismissal(FTP, offer.value, day(101))])
    # a dismissal of another value, or of another key, hides nothing
    assert suggest(all_curves, history, day(100), dismissed=[Dismissal(FTP, 320.0, day(100))])
    assert suggest(all_curves, history, day(100), dismissed=[Dismissal(CS, offer.value, day(100))])
    # inside the band (5 %): 310 W gives 294.5, 3.3 % over the dismissed 285: still quiet
    near = curves([*rides(hard, 130), ride_day(111.5, hard_w=310.0)])
    assert not suggest(near, history, day(121), dismissed=no)
    # outside it: 320 W gives 304, 6.7 % over 285: that is news
    far = curves([*rides(hard, 130), ride_day(111.5, hard_w=320.0)])
    assert only(suggest(far, history, day(121), dismissed=no), FTP).value == pytest.approx(304.0)


def test_for_heart_rates_the_change_that_matters_is_2_bpm_and_the_dismissal_band_5_bpm() -> None:
    def season(peak: float) -> list[ActivityCurves]:
        return curves(
            [
                hr_ride(i, 130, best20=165 if i % 6 == 0 else None, peak=peak if i % 6 == 0 else None)
                for i in range(0, 60, 2)
            ]
        )

    history = build_history(typed({RIDE_MAX: 186.0, RIDE_THR: 160.0}, day(0)))
    assert not suggest(season(187.5), history, day(50))  # +1.5 bpm: no
    offer = only(suggest(season(188.5), history, day(50)), RIDE_MAX)  # +2.5 bpm (1.3 %): yes
    assert (offer.value, offer.change, offer.change_unit) == (188.5, 2.5, UNIT_BPM)
    # dismissed at 192.5 (4 bpm away): quiet. At 194 (5.5 bpm away): that was another suggestion
    assert not suggest(season(188.5), history, day(50), dismissed=[Dismissal(RIDE_MAX, 192.5, day(49))])
    assert suggest(season(188.5), history, day(50), dismissed=[Dismissal(RIDE_MAX, 194.0, day(49))])


def test_dismissals_are_checked_and_round_trip() -> None:
    with pytest.raises(EngineError):
        Dismissal("ride.flux", 250.0, day(0))
    with pytest.raises(EngineError):
        Dismissal(FTP, 250.0, datetime(2026, 1, 1))
    with pytest.raises(EngineError) as caught:
        suggest([], build_history(), day(0), dismissed=["no"])  # type: ignore[list-item]
    assert caught.value.code is ErrorCode.INVALID_INPUT
    d = Dismissal(FTP, 285.0, day(100))
    assert Dismissal.from_dict(json.loads(json.dumps(d.to_dict(), allow_nan=False))) == d


# ================================================================ a lower value is never suggested


def injury_season(comeback_w: dict[int, float] | None = None) -> list[Activity]:
    """Hard 280 W efforts every two weeks to day 90, nothing at all for 180 days, then back: rides every
    second day from day 270 with a hard 20 minutes at 230 W every two weeks (days 280, 294, 308, ...)."""
    before = [ride_day(i, hard_w=280.0 if i % 14 == 0 else None) for i in range(0, 91, 2)]
    after = [
        ride_day(i, hard_w=(comeback_w or {}).get(i, 230.0) if i % 14 == 0 else None)
        for i in range(270, 400, 2)
    ]
    return before + after


def test_after_an_injury_break_no_lower_value_is_suggested_he_types_it_in_and_rises_follow_from_there() -> (
    None
):
    all_curves = curves(injury_season())
    history = build_history(typed({FTP: 266.0}, day(0)))
    # the window does show hard efforts that fall short of 266 W: 0.95 x 230 = 218.5, three of them agree
    seen = estimate_thresholds(all_curves, day(330), history)[FTP]
    assert (seen.value, seen.confidence) == (pytest.approx(218.5), Confidence.HIGH)
    # but nothing is suggested: on no Monday of the comeback, and not in the walk over the whole past
    for week in range(38, 58):
        assert not suggest(all_curves, history, day(7 * week))
    assert not suggest_history(all_curves, history)
    assert ftp_at(history, day(390)) == 266.0
    # he types the lower value in; from then on a rise is measured from it
    lower = build_history((*history.entries, *typed({FTP: 218.5}, day(300))))
    assert ftp_at(lower, day(310)) == 218.5
    better = curves(injury_season({350: 245.0}))  # day 350: 20 minutes at 245 W
    offer = only(suggest(better, lower, day(360)), FTP)
    assert (offer.value, offer.in_force) == (pytest.approx(0.95 * 245.0), 218.5)  # 232.75 W, +6.5 %


def part_ride(i: float, parts: list[tuple[int, float | None, float | None]]) -> Activity:
    """A ride from (seconds, power, heart rate) parts; a part with power None is a pause."""
    power = [(seconds, watts) for seconds, watts, _ in parts]
    heart = [(seconds, None if watts is None else bpm) for seconds, watts, bpm in parts]
    with_hr = any(bpm is not None for _, watts, bpm in parts if watts is not None)
    return make_activity(
        sport="cycling",
        power=blocks(power),
        active=active_of(power),
        heart_rate=blocks(heart) if with_hr else None,
        start=day(i),
    )


def season_then(winter: list[Activity], with_hr: bool = True) -> list[Activity]:
    """16 weeks with one hard 20 minutes a week (280 W, 170 bpm, a peak of 176) and two easy rides, then the
    given winter."""
    out = []
    for week in range(16):
        hard = [(600, 150.0, 122.0), (1190, 280.0, 170.0), (10, 280.0, 176.0), (2100, 150.0, 122.0)]
        easy = [(3600, 150.0, 122.0)]
        for offset, parts in ((1, hard), (3, easy), (5, easy)):
            out.append(
                part_ride(7 * week + offset, parts if with_hr else [(s, w, None) for s, w, _ in parts])
            )
    return out + winter


def auto_pause_ride(i: float) -> Activity:
    """The review's shape: 90 minutes at 165 W / 128 bpm with one 10-minute tempo hill (215 W, 152 bpm, 86 %
    of the max), and a 30-second auto-pause every 15 minutes. No 20-minute window is free of a pause."""
    stream = [(165.0, 128.0)] * 1800 + [(215.0, 152.0)] * 600 + [(165.0, 128.0)] * 3000
    parts: list[tuple[int, float | None, float | None]] = []
    for k in range(0, len(stream), 900):
        chunk = stream[k : k + 900]
        for level in dict.fromkeys(chunk):
            parts.append((chunk.count(level), *level))
        if k + 900 < len(stream):
            parts.append((30, None, None))
    return part_ride(i, parts)


def ramp_ride(i: int) -> Activity:
    """The review's shape: an easy ride (155 to 170 W, 122 to 128 bpm) with one 30-second ramp at 350 W where
    the heart rate goes to 154, and is 3 bpm higher for the rest of the ride."""
    watts, bpm = 155.0 + 5 * (i % 4), 122.0 + 2 * (i % 4)
    return part_ride(
        i,
        [
            (2400, watts, bpm),
            (30, 350.0, 146.0),
            (15, watts, 154.0),
            (60, 0.7 * watts, 136.0),
            (2400, watts, bpm + 3),
        ],
    )


def hot_ride(i: float) -> Activity:
    """The review's shape: a 3-hour endurance ride on a hot day, 185 W, the heart rate drifting to 152."""
    return part_ride(
        i, [(3600, 185.0, 132.0), (3600, 185.0, 142.0), (1200, 185.0, 148.0), (2400, 190.0, 152.0)]
    )


def climb_ride(i: float, with_hr: bool) -> Activity:
    """The review's shape: an easy ride with a steady 20-minute climb at 200 W (it stands out by 33 %)."""
    hr = (120.0, 132.0) if with_hr else (None, None)
    return part_ride(i, [(1200, 150.0, hr[0]), (1200, 200.0, hr[1]), (1200, 150.0, hr[0])])


def winter(make, weeks: range = range(16, 44)) -> list[Activity]:  # type: ignore[no-untyped-def]
    return [make(7 * week + offset) for week in weeks for offset in (1, 3, 5)]


SEASON_VALUES = {FTP: 266.0, RIDE_MAX: 176.0, RIDE_THR: 161.5}  # what the season says, and he accepted

SHAPES = {
    "auto-pause, with heart rate": lambda: season_then(winter(auto_pause_ride)),
    "short heart-rate ramps": lambda: season_then(winter(ramp_ride)),
    "one long hot ride": lambda: season_then(
        [*winter(lambda i: part_ride(i, [(3600, 160.0, 125.0)])), hot_ride(32 * 7 + 6)]
    ),
    "a steady climb, with heart rate": lambda: season_then(winter(lambda i: climb_ride(i, True))),
    "a steady climb, every second ride without the strap": lambda: season_then(
        [climb_ride(7 * week + offset, offset == 1) for week in range(16, 44) for offset in (1, 4)]
    ),
    "a steady climb, no heart rate at all": lambda: season_then(
        winter(lambda i: climb_ride(i, False)), False
    ),
}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_an_easy_winter_on_the_reviewers_shapes_gives_no_suggestion_at_all(shape: str) -> None:
    """Auto-pause, short heart-rate ramps, one long hot ride, with and without heart rate: per year, each
    shape produces 0 suggestions, for every value. (Lower values are not suggested at all.)"""
    all_curves = curves(SHAPES[shape]())
    values = SEASON_VALUES if "no heart rate" not in shape else {FTP: 266.0}
    history = build_history(typed(values, day(0)))
    for week in range(1, 46):
        assert suggest(all_curves, history, day(7 * week)) == (), week
    assert suggest_history(all_curves, history) == ()


def test_why_lower_values_are_not_offered_the_detector_calls_these_easy_rides_hard() -> None:
    """With the detector that exists, the review's shapes would each produce lower suggestions (measured: 1.5
    to 4.3 a year, the same rate as a real injury break). So none is made; the estimate still says what it
    sees, with the doubt it has."""
    history = build_history(typed(SEASON_VALUES, day(0)))
    mid_winter = day(7 * 34)
    paused = estimate_thresholds(curves(SHAPES["auto-pause, with heart rate"]()), mid_winter, history)[FTP]
    # the best 20 minutes: 435 s at 165 W, a 30 s pause (0 W), 600 s at 215 W, 135 s at 165 W
    assert paused.value == pytest.approx(0.95 * (570 * 165 + 600 * 215) / 1200)  # 176.6 W, a third under 266
    assert paused.confidence is Confidence.HIGH  # "hard": 152 bpm for 10 minutes is over 85 % of 176
    assert paused.warnings == (WARN_SHORT_HR_WINDOW,)  # ... judged on 10 minutes: no 20 are free of a pause
    assert paused.evidence[0].numbers["best_hr_bpm"] == 152.0
    assert paused.evidence[0].numbers["best_hr_window_s"] == 600.0
    hot = estimate_thresholds(curves(SHAPES["one long hot ride"]()), mid_winter, history)[FTP]
    assert (hot.value, hot.confidence) == (
        pytest.approx(0.95 * 190.0),
        Confidence.MEDIUM,
    )  # 180.5 W, one ride
    assert hot.warnings == (WARN_SINGLE_ACTIVITY,)


def test_the_first_value_of_an_athlete_who_only_rides_easy_is_what_the_easy_rides_say() -> None:
    """A wrong suggestion that remains (the review's "easy rides with short ramps"). With no hard effort in
    the data, the highest heart rate seen is all there is: the max is suggested, with the three peaks behind
    it. It carries no warning: only he knows it is not his max. If he accepts it, FTP and threshold heart
    rate follow from the easy rides. Typing in the max he knows keeps all of it away."""
    all_curves = curves(
        [ramp_ride(i) for i in range(1, 120, 2)]
    )  # odd days: 160 W / 124 bpm or 170 W / 128 bpm
    first = suggest_history(all_curves, build_history())
    assert [s.key for s in first] == [RIDE_MAX]  # without a max that he set, no heart rate says "hard"
    top = first[0]
    assert (top.value, top.confidence, top.warnings, top.back_dated) == (154.0, Confidence.HIGH, (), True)
    assert [e.numbers[NUM_HR_PEAK] for e in top.evidence] == [154.0, 154.0, 154.0]  # what he can judge it by
    # ... and their best 20 minutes: 30 s at 146, 15 s at 154, 60 s at 136, then 127 or 131 bpm
    easy_20 = [
        (30 * 146 + 15 * 154 + 60 * 136 + 1095 * level) / 1200 for level in (127.0, 131.0)
    ]  # 128.3, 131.9
    assert all(any(e.numbers[NUM_HR_20MIN] == pytest.approx(v) for v in easy_20) for e in top.evidence)
    fooled, listed = import_all(all_curves)  # "accept them all": the max, then what follows from it
    assert [s.key for s in listed] == [RIDE_MAX, FTP, RIDE_THR]
    assert not [s for s in listed if s.warnings]  # accepting only the warning-free ones is no help here
    # the 170 W rides are "hard" against 154 (131.9 bpm is over 85 % of it): 20 minutes with the ramp
    assert ftp_at(fooled, day(100)) == pytest.approx(0.95 * (1170 * 170 + 30 * 350) / 1200)  # 165.8 W
    assert thresholds_at(fooled, day(100)).get(RIDE_THR).value == pytest.approx(0.95 * easy_20[1])  # type: ignore[union-attr]
    knows, listed = import_all(all_curves, typed({RIDE_MAX: 185.0}, LONG_AGO))
    assert listed == []  # against the max he typed in, none of these rides is hard: nothing is suggested
    assert ftp_at(knows, day(100)) is None


# ================================================================ the import: suggest_history


def clean_season() -> list[Activity]:
    """Two years of rides every second day, a hard 20 minutes every two weeks: at 280 W in the first year
    (day 0 to 350), at 295 W from day 364 on."""
    return [
        ride_day(i, hard_w=(280.0 if i < 364 else 295.0) if i % 14 == 0 else None) for i in range(0, 730, 2)
    ]


def test_a_clean_two_year_season_gives_the_steps_worked_out_by_hand() -> None:
    steps = suggest_history(curves(clean_season()), build_history())
    assert [s.key for s in steps] == [FTP, FTP]
    first, second = steps
    # 0.95 x 280 = 266 W, first seen on the Monday after day 0 and dated back to the first ride
    assert first.value == pytest.approx(266.0)
    assert (first.made_at, first.valid_from, first.back_dated) == (monday(2026, 1, 12), day(0), True)
    assert (first.in_force, first.change) == (None, None)
    # its first week had one hard effort; it shows the first week that supported it best: two, no warning
    assert (first.confidence, first.warnings) == (Confidence.HIGH, ())
    assert [e.start for e in first.evidence] == [day(0), day(14)]  # the week of Monday 26 January
    # 0.95 x 295 = 280.25 W, 5.4 % more, on the Monday after day 364 (Monday 4 January 2027)
    assert second.value == pytest.approx(280.25)
    assert (second.made_at, second.valid_from, second.back_dated) == (
        monday(2027, 1, 11),
        monday(2027, 1, 11),
        False,
    )
    assert (second.in_force, second.change) == (
        pytest.approx(266.0),
        pytest.approx((280.25 / 266.0 - 1) * 100),
    )
    assert (second.confidence, second.warnings) == (Confidence.HIGH, ())
    assert [e.numbers[NUM_POWER_20MIN] for e in second.evidence] == [295.0, 295.0]
    history = accept(build_history(), *steps)
    assert [ftp_at(history, day(d)) for d in (0, 200, 370, 371, 700)] == pytest.approx(
        [266, 266, 266, 280.25, 280.25]
    )
    assert suggest_history(curves(clean_season()), history) == ()  # nothing more to offer


def test_a_later_bigger_rise_is_a_new_step_and_never_rewrites_an_earlier_one() -> None:
    # 250 W efforts every week; a race at 281 W on day 28; and in the week of day 84 two efforts at 300 W
    hard = {**{d: 250.0 for d in range(0, 120, 7)}, 28: 281.0, 84: 300.0, 86: 300.0}
    steps = suggest_history(curves(rides(hard, 120)), build_history())
    assert [(s.value, s.warnings, s.made_at) for s in steps] == [
        (pytest.approx(237.5), (), monday(2026, 1, 12)),
        (
            pytest.approx(266.95),
            (WARN_SINGLE_ACTIVITY,),
            monday(2026, 2, 9),
        ),  # the race: one file, to the end
        (pytest.approx(285.0), (), monday(2026, 4, 6)),  # 6.8 % more, and two efforts behind it at once
    ]


def test_a_first_value_is_dated_back_to_the_first_activity_of_all_also_of_another_sport() -> None:
    # he runs from day 0; the bike (with a power meter) comes on day 100
    runs_ = [tempo_run(d) for d in range(0, 160, 7)]
    bike = [ride_day(d, hard_w=280.0 if d % 14 == 2 else None) for d in range(100, 160, 2)]
    steps = {s.key: s for s in suggest_history(curves([*runs_, *bike]), build_history())}
    assert (steps[CS].valid_from, steps[CS].back_dated) == (day(0), True)
    # the FTP too goes back to day 0, the first activity there is, although he had no bike then
    assert (steps[FTP].valid_from, steps[FTP].back_dated) == (day(0), True)
    assert steps[FTP].made_at == monday(2026, 4, 20)  # the Monday after day 100, the first hard ride


def test_a_change_of_exactly_2_bpm_is_a_new_step_not_the_old_one_rewritten() -> None:
    # easy rides every second day; two hard ones with a peak of 186 (days 0 and 6), and in one week of March
    # two with a peak of 188 (days 60 and 62): exactly 2 bpm more
    peaks = {0: 186.0, 6: 186.0, 60: 188.0, 62: 188.0}
    all_curves = curves(
        [hr_ride(i, 130, best20=165 if i in peaks else None, peak=peaks.get(i)) for i in range(0, 120, 2)]
    )
    steps = [s for s in suggest_history(all_curves, build_history()) if s.key == RIDE_MAX]
    # The 186 rests on two rides, to the end. The week of the 188s is better supported (188, 188, 186: no
    # warning), but 2 bpm is a change that matters: it is its own step, with its own date
    assert [(s.value, s.change, s.back_dated, s.warnings) for s in steps] == [
        (186.0, None, True, (WARN_HR_SPIKE,)),
        (188.0, 2.0, False, ()),
    ]
    assert steps[1].made_at == steps[1].valid_from == monday(2026, 3, 9)  # the Monday after day 62
    # and for an open suggestion: against 184 in force, 186 is open since Monday 12 January (the peaks of
    # days 0 and 6); 188 is another suggestion, with its own date
    history = build_history(typed({RIDE_MAX: 184.0}, day(-1)))
    early = only(suggest(all_curves, history, day(50)), RIDE_MAX)
    late = only(suggest(all_curves, history, day(100)), RIDE_MAX)
    assert (early.value, early.made_at) == (186.0, monday(2026, 1, 12))
    assert (late.value, late.made_at) == (188.0, monday(2026, 3, 9))


def test_a_step_is_not_refreshed_into_the_band_of_a_dismissal() -> None:
    # week 0: 276 W (262.2 W, one effort). Week 1: 280.5 W (266.5 W, 1.6 % more, and now two agree)
    all_curves = curves(rides({0: 276.0, 7: 280.5}, 30))
    plain = suggest_history(all_curves, build_history())
    assert [(s.value, s.warnings) for s in plain] == [(pytest.approx(266.475), ())]  # the better week
    # he has dismissed 280 W: 266.5 is within 5 % of it (266 to 294), 262.2 is not
    no = [Dismissal(FTP, 280.0, day(0))]
    kept = suggest_history(all_curves, build_history(), dismissed=no)
    assert [(s.value, s.warnings) for s in kept] == [(pytest.approx(262.2), (WARN_SINGLE_ACTIVITY,))]


def test_any_subset_of_the_steps_is_a_coherent_history() -> None:
    all_curves = curves(clean_season())
    first, second = suggest_history(all_curves, build_history())
    # only the later step: it stands by itself, from its own Monday; before it nothing is set
    late = accept(build_history(), second)
    assert [ftp_at(late, day(d)) for d in (0, 370, 371)] == [None, None, pytest.approx(280.25)]
    assert load_for_activity(ride_day(100), late).picked_method is Method.FALLBACK
    # only the first: the later one is offered again, the very same step
    early = accept(build_history(), first)
    assert suggest_history(all_curves, early) == (second,)
    # and the order in which they are accepted makes no difference
    assert accept(late, first) == accept(early, second) == accept(build_history(), first, second)


def test_a_wrong_step_hides_the_later_ones_until_it_is_dismissed() -> None:
    """Rises only: a step that is too high is the level every later step is compared with. Passing it back as
    dismissed takes it out of the walk, and the steps it was hiding are listed."""
    season = [
        ride_day(i, hard_w=520.0 if i == 30 else ((280.0 if i < 364 else 295.0) if i % 14 == 0 else None))
        for i in range(0, 730, 2)
    ]
    all_curves = curves(season)
    steps = suggest_history(all_curves, build_history())
    assert [(s.value, s.warnings) for s in steps] == [
        (pytest.approx(266.0), ()),
        (pytest.approx(494.0), (WARN_SINGLE_ACTIVITY,)),
    ]  # 280.25 is not listed
    wrong = steps[1]
    assert [(e.start, e.numbers[NUM_POWER_20MIN]) for e in wrong.evidence] == [(day(30), 520.0)]
    assert wrong.made_at == monday(2026, 2, 9)
    # accept them all: 494 W from 9 February 2026 on, for ever
    everything = accept(build_history(), *steps)
    assert ftp_at(everything, day(700)) == pytest.approx(494.0)
    # dismiss the wrong one (its own Monday is the start of the 90 days) and walk again
    again = suggest_history(
        all_curves, build_history(), dismissed=[Dismissal(FTP, wrong.value, wrong.made_at)]
    )
    assert [(s.value, s.made_at) for s in again] == [
        (pytest.approx(266.0), monday(2026, 1, 12)),
        (pytest.approx(280.25), monday(2027, 1, 11)),
    ]
    history = accept(build_history(), *again)
    assert [ftp_at(history, day(d)) for d in (50, 371)] == pytest.approx([266.0, 280.25])


def test_an_import_takes_two_rounds_the_max_heart_rate_first_then_the_threshold_heart_rate() -> None:
    # rides every second day at 125 bpm; every sixth day 20 minutes at 170 bpm with a peak of 180
    all_curves = curves(
        [
            hr_ride(i, 125, best20=170 if i % 6 == 0 else None, peak=180 if i % 6 == 0 else None)
            for i in range(0, 120, 2)
        ]
    )
    first = suggest_history(all_curves, build_history())
    assert [(s.key, s.value) for s in first] == [(RIDE_MAX, 180.0)]  # no max is set: no heart rate is "hard"
    assert first[0].back_dated
    history = accept(build_history(), *first)
    second = suggest_history(all_curves, history)
    threshold = 0.95 * (1190 * 170 + 10 * 180) / 1200  # 161.58: the peak is inside the best 20 minutes
    assert [(s.key, s.value) for s in second] == [(RIDE_THR, pytest.approx(threshold))]  # 170 is 94 % of 180
    assert (second[0].valid_from, second[0].back_dated, second[0].change_unit) == (day(0), True, UNIT_BPM)
    done, listed = import_all(all_curves)
    assert [s.key for s in listed] == [RIDE_MAX, RIDE_THR]
    assert done == accept(history, *second)


def test_the_walk_takes_typed_in_values_as_the_level_to_rise_from() -> None:
    all_curves = curves(clean_season())
    # he typed 290 W from day 400 on (a test in a lab): before it the walk lists its steps, after it the
    # 280.25 W of the efforts is no rise, so nothing
    history = build_history(typed({FTP: 290.0}, day(400)))
    steps = suggest_history(all_curves, history)
    assert [(s.value, s.made_at) for s in steps] == [
        (pytest.approx(266.0), monday(2026, 1, 12)),
        (pytest.approx(280.25), monday(2027, 1, 11)),
    ]
    merged = accept(history, *steps)
    assert [ftp_at(merged, day(d)) for d in (10, 380, 401)] == pytest.approx([266.0, 280.25, 290.0])
    # typed in lower than the season, from day 100: the season's 266 W is a rise over it on the next Monday
    low = suggest_history(all_curves, build_history(typed({FTP: 240.0}, day(100))))
    assert [(s.value, s.in_force, s.made_at) for s in low][:2] == [
        (pytest.approx(266.0), None, monday(2026, 1, 12)),
        (pytest.approx(266.0), 240.0, monday(2026, 4, 20)),
    ]


# ============================================================ "accept them all" on the second review's cases


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_accepting_everything_at_import_leaves_the_seasons_values_through_such_a_winter(shape: str) -> None:
    """Cases 2 and 4 of the second review (auto-pause; one long hot ride), and the other easy-winter shapes:
    with every step accepted, the season's values are still in force at the end of the winter."""
    history, listed = import_all(curves(SHAPES[shape]()))
    assert ftp_at(history, day(300)) == pytest.approx(266.0)  # 0.95 x 280: the season's, not the winter's
    assert not [s for s in listed if s.made_at > day(7 * 17)]  # nothing is listed in the winter
    if "no heart rate" not in shape:
        values = thresholds_at(history, day(300))
        assert values.get(RIDE_MAX).value == 176.0  # type: ignore[union-attr]
        assert values.get(RIDE_THR).value == pytest.approx(0.95 * (1190 * 170 + 10 * 176) / 1200)  # type: ignore[union-attr]


def test_case_1_two_strap_spikes_at_the_start_of_the_history() -> None:
    """Once: max 222 for ever, and no FTP or threshold heart rate found, ever. Now the FTP is found (the hard
    rides stand out), and the max is a suggestion that says "possible spike"."""
    hard = [(600, 150.0, 122.0), (1190, 280.0, 170.0), (10, 280.0, 176.0), (2100, 150.0, 122.0)]
    easy = [(3600, 150.0, 122.0)]
    spiked = [(1800, 150.0, 122.0), (20, 150.0, 222.0), (1780, 150.0, 122.0)]
    season: list[Activity] = []
    for week in range(60):
        season += [
            part_ride(7 * week + 1, hard),
            part_ride(7 * week + 2, spiked if week == 0 else easy),
            part_ride(7 * week + 4, spiked if week == 0 else easy),
        ]
    all_curves = curves(season)
    no_power = hr_ride(300.3, 150)  # an hour at 150 bpm without a power meter

    everything, listed = import_all(all_curves)
    assert [(s.key, s.value, s.warnings) for s in listed] == [
        (FTP, pytest.approx(266.0), ()),
        (RIDE_MAX, 222.0, (WARN_HR_SPIKE,)),
    ]
    assert [e.numbers[NUM_HR_PEAK] for e in listed[1].evidence] == [222.0, 222.0, 176.0]
    assert ftp_at(everything, day(400)) == pytest.approx(266.0)  # right
    assert thresholds_at(everything, day(400)).get(RIDE_MAX).value == 222.0  # type: ignore[union-attr]  # wrong: 176
    # against 222 no 20 minutes are "hard": no threshold heart rate is ever suggested, so no heart-rate load
    assert load_for_activity(no_power, everything).picked_method is Method.FALLBACK

    clean, _ = import_all(all_curves, only_clean=True)
    assert ftp_at(clean, day(400)) == pytest.approx(266.0)
    assert thresholds_at(clean, day(400)).get(RIDE_MAX) is None  # he has to type it in
    assert load_for_activity(no_power, clean).picked_method is Method.FALLBACK

    # with the max he knows typed in first, and only the warning-free steps accepted, everything is right
    knows, listed = import_all(
        all_curves, typed({RIDE_MAX: 185.0, "athlete.resting_hr": 50.0}), only_clean=True
    )
    assert [(s.key, s.warnings) for s in listed] == [(FTP, ()), (RIDE_THR, ()), (RIDE_MAX, (WARN_HR_SPIKE,))]
    values = thresholds_at(knows, day(400))
    assert values.get(RIDE_MAX).value == 185.0  # type: ignore[union-attr]
    assert values.get(RIDE_THR).value == pytest.approx(0.95 * (1190 * 170 + 10 * 176) / 1200)  # type: ignore[union-attr]
    assert load_for_activity(no_power, knows).picked_method is Method.HEART_RATE


def steady_run(i: float) -> Activity:
    """50 minutes at 3.1 m/s, the heart rate at 150 and then 156; the last 10 seconds at 3.3 m/s and 166."""
    speed = np.concatenate([np.full(2990, 3.1), np.full(10, 3.3)])
    hr = np.concatenate([np.full(1500, 150.0), np.full(1490, 156.0), np.full(10, 166.0)])
    return make_activity(
        sport="running", speed=speed, altitude=np.full(3000, 200.0), heart_rate=hr, start=day(i)
    )


def tempo_run(i: float) -> Activity:
    """10 minutes easy, 20 minutes at 3.9 m/s with the heart rate at 172 (a peak of 180), 10 minutes easy."""
    speed = np.concatenate([np.full(600, 2.9), np.full(1200, 3.9), np.full(600, 2.9)])
    hr = np.concatenate([np.full(600, 140.0), np.full(1190, 172.0), np.full(10, 180.0), np.full(600, 140.0)])
    return make_activity(
        sport="running", speed=speed, altitude=np.full(2400, 200.0), heart_rate=hr, start=day(i)
    )


def test_case_5_an_ordinary_runner_gets_no_max_suggested_and_types_it_in() -> None:
    """Two steady runs and one tempo run a week: the usual run is at 86 % of the highest heart rate seen, so
    that "max" is never established. No max, so no threshold heart rate; the pace needs neither."""
    runs_: list[Activity] = []
    for week in range(40):
        runs_ += [tempo_run(7 * week + 1), steady_run(7 * week + 3), steady_run(7 * week + 5)]
    all_curves = curves(runs_)
    history, listed = import_all(all_curves)
    assert [(s.key, s.value) for s in listed] == [(CS, pytest.approx(0.95 * 3.9))]  # 3.705 m/s: right
    seen = estimate_thresholds(all_curves, day(200))["run.max_hr"]
    assert (seen.value, seen.confidence) == (180.0, Confidence.LOW)  # the median 20 minutes: 156 of 180
    hike = make_activity(sport="hiking", heart_rate=np.full(10800, 130.0), start=day(200.3))
    assert load_for_activity(hike, history).picked_method is Method.FALLBACK  # 90 points; by heart rate ~126
    # he types in the max he knows: the threshold heart rate follows, and the hike is scored by heart rate
    knows, listed = import_all(all_curves, typed({"run.max_hr": 188.0, "athlete.resting_hr": 50.0}))
    assert sorted(s.key for s in listed) == [CS, "run.threshold_hr"]
    threshold = thresholds_at(knows, day(200)).get("run.threshold_hr")
    assert threshold is not None
    assert threshold.value == pytest.approx(0.95 * (1190 * 172 + 10 * 180) / 1200)  # 163.46
    assert load_for_activity(hike, knows).picked_method is Method.HEART_RATE


def test_case_7_three_wrong_files_accept_all_is_worse_than_the_old_cap_accept_clean_is_right() -> None:
    """A power meter that read 20 % high on three days, months apart. Once each lifted the FTP by 5 %: 266
    -> 307.9 (+15.8 %). Now each is a suggestion with ``single_activity``. Accepting them all gives 332.5 W
    (+25 %) for good; accepting only the steps without a warning gives the true 266 W."""
    hard = {7 * week + 1: 280.0 for week in range(16)}
    wrong = {110: 340.0, 243: 345.0, 390: 350.0}
    days = sorted({7 * week + offset for week in range(80) for offset in (1, 3)} | set(wrong))
    all_curves = curves([ride_day(d, hard_w={**hard, **wrong}.get(d)) for d in days])
    everything, listed = import_all(all_curves)
    assert [(s.value, s.warnings, s.made_at) for s in listed] == [
        (pytest.approx(266.0), (), monday(2026, 1, 12)),
        (pytest.approx(323.0), (WARN_SINGLE_ACTIVITY,), monday(2026, 4, 27)),  # 0.95 x 340, +21.4 %
        # 0.95 x 345 = 327.75 is 1.5 % over 323: not listed. 0.95 x 350 = 332.5 is 2.9 % over it
        (pytest.approx(332.5), (WARN_SINGLE_ACTIVITY,), monday(2027, 2, 1)),
    ]
    for step, file_day in zip(listed[1:], (110, 390), strict=True):
        assert [e.start for e in step.evidence] == [day(file_day)]  # the one file, there to be looked at
    assert ftp_at(everything, day(550)) == pytest.approx(332.5)  # true: 266
    clean, _ = import_all(all_curves, only_clean=True)
    assert ftp_at(clean, day(550)) == pytest.approx(266.0)


# ================================================================ accept: threshold under max


def low_max_season() -> tuple[list[ActivityCurves], ThresholdHistory]:
    """He typed in a max heart rate of 170 and a threshold of 150. Then, among easy rides at 125 bpm, two
    rides (days 10 and 20) with 20 minutes at 185 bpm and a peak of 192: the max he typed is too low."""
    rides_ = [
        hr_ride(i, 125, best20=185 if i in (10, 20) else None, peak=192 if i in (10, 20) else None)
        for i in range(0, 30)
    ]
    return curves(rides_), build_history(typed({RIDE_MAX: 170.0, RIDE_THR: 150.0}, day(-1)))


def test_a_threshold_over_the_max_in_force_is_suggested_only_with_the_max_and_accepted_with_it() -> None:
    all_curves, history = low_max_season()
    # Monday 19 January: one such ride. Its threshold (175.8) is over the max in force (170), and one peak
    # does not move the max (the second highest is 125): nothing can be accepted, nothing is suggested
    assert not suggest(all_curves, history, day(15))
    found = suggest(all_curves, history, day(25))  # Monday 26 January: two of them
    top, thr = only(found, RIDE_MAX), only(found, RIDE_THR)
    assert (top.value, top.in_force, top.change, top.change_unit) == (192.0, 170.0, 22.0, UNIT_BPM)
    assert top.warnings == (WARN_HR_SPIKE,)  # two peaks, 67 bpm over every other ride: he must judge
    assert thr.value == pytest.approx(0.95 * (1190 * 185 + 10 * 192) / 1200)  # 175.8
    assert thr.warnings == (WARN_WITH_MAX,)
    assert thr.made_at == top.made_at == monday(2026, 1, 26)
    # the threshold alone is refused, and nothing is changed
    with pytest.raises(EngineError) as caught:
        accept(history, thr)
    assert caught.value.code is ErrorCode.INVALID_INPUT
    assert len(history.entries) == 2
    # the two together, in one call (in any order), or the max first
    both = accept(history, thr, top)
    assert both == accept(history, top, thr) == accept(accept(history, top), thr)
    values = thresholds_at(both, day(26))
    assert values.get(RIDE_THR).value < values.get(RIDE_MAX).value  # type: ignore[union-attr]
    assert (values.get(RIDE_THR).value, values.get(RIDE_MAX).value) == (thr.value, 192.0)  # type: ignore[union-attr]
    # once the max is in force, the threshold stands alone
    alone = only(suggest(all_curves, accept(history, top), day(25)), RIDE_THR)
    assert (alone.value, alone.warnings) == (thr.value, ())


def test_a_threshold_never_starts_before_the_max_it_needs() -> None:
    # as above, and two more such rides on days 30 and 40 with a peak of 196
    peaks = {10: 192.0, 20: 192.0, 30: 196.0, 40: 196.0}
    rides_ = [hr_ride(i, 125, best20=185 if i in peaks else None, peak=peaks.get(i)) for i in range(0, 50)]
    history = build_history(typed({RIDE_MAX: 170.0, RIDE_THR: 150.0}, day(-1)))
    found = suggest(curves(rides_), history, day(45))
    top, thr = only(found, RIDE_MAX), only(found, RIDE_THR)
    # the max is a new suggestion since Monday 16 February (196, not 192 any more). The threshold has said
    # about 175.8 since 26 January, but it can only start where a max over it starts
    assert (top.value, top.made_at) == (196.0, monday(2026, 2, 16))
    assert thr.value == pytest.approx(0.95 * (1190 * 185 + 10 * 196) / 1200)
    assert (thr.made_at, thr.valid_from, thr.warnings) == (top.made_at, top.valid_from, (WARN_WITH_MAX,))
    assert accept(history, thr, top)


def test_accept_refuses_what_is_no_suggestion_and_two_values_for_one_instant() -> None:
    all_curves, history = low_max_season()
    top = only(suggest(all_curves, history, day(25)), RIDE_MAX)
    with pytest.raises(EngineError) as caught:
        accept(history, "ride.max_hr")  # type: ignore[arg-type]
    assert caught.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError) as caught:
        accept(history, top, replace(top, value=193.0))
    assert caught.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError):
        accept("history", top)  # type: ignore[arg-type]
    assert accept(history) == history  # nothing to accept


def test_a_first_value_that_does_not_fit_at_the_first_activity_starts_on_its_own_monday() -> None:
    # the max he typed was 160 until day 30, and 190 from then on. The first threshold the rides show is
    # 166.25 (20 minutes at 175): dated back to day 0 it would stand over the 160 of the first month.
    all_curves = curves([hr_ride(i, 125, best20=175 if i % 6 == 0 else None) for i in range(0, 60, 2)])
    history = build_history((*typed({RIDE_MAX: 160.0}, day(-1)), *typed({RIDE_MAX: 190.0}, day(30))))
    offer = only(suggest(all_curves, history, day(50)), RIDE_THR)
    assert offer.value == pytest.approx(0.95 * 175.0)
    # 175 bpm is "hard" against 190 from the Monday after day 30 on: Monday 9 February
    assert (offer.valid_from, offer.back_dated) == (monday(2026, 2, 9), False)
    assert accept(history, offer)


# ================================================================ max heart rate: a known limit, as a test


def test_a_dismissed_spike_max_comes_back_after_90_days_while_the_files_are_in_the_year_window() -> None:
    rides_ = [
        hr_ride(i, 130, best20=165 if i % 6 == 0 else None, peak=186 if i % 6 == 0 else None)
        for i in range(0, 300, 2)
    ]
    for i in (40.5, 44.5):  # two easy rides with a 20-second strap spike at 222 bpm
        spiked = hr_ride(i, 130)
        spiked.streams.channels["heart_rate"][1500:1520] = 222.0
        rides_.append(spiked)
    all_curves = curves(rides_)
    history = build_history(typed({RIDE_MAX: 186.0}, day(0)))
    offer = only(suggest(all_curves, history, day(50)), RIDE_MAX)
    assert (offer.value, offer.warnings) == (222.0, (WARN_HR_SPIKE,))
    assert [e.numbers[NUM_HR_PEAK] for e in offer.evidence] == [222.0, 222.0, 186.0]
    assert offer.made_at == monday(2026, 2, 23)  # the Monday after the second spike ride
    no = [Dismissal(RIDE_MAX, offer.value, day(50))]
    assert not [s for s in suggest(all_curves, history, day(139), dismissed=no) if s.key == RIDE_MAX]
    again = only(
        suggest(all_curves, history, day(141), dismissed=no), RIDE_MAX
    )  # the year's window still holds them
    assert (again.value, again.made_at) == (222.0, offer.made_at)


# ================================================================ results


def test_suggestions_are_strict_json_round_trip_and_hold_nothing_of_the_file() -> None:
    marked = [replace_sha(a) for a in rides({2: 280.0, 32: 280.0, 62: 300.0}, 80)]
    found = suggest(curves(marked), build_history(typed({FTP: 266.0}, day(0))), day(70))
    offer = only(found, FTP)
    text = json.dumps(offer.to_dict(), allow_nan=False)
    assert Suggestion.from_dict(json.loads(text)) == offer
    assert set(offer.to_dict()) == {
        "key",
        "value",
        "in_force",
        "change",
        "change_unit",
        "made_at",
        "valid_from",
        "back_dated",
        "confidence",
        "basis",
        "warnings",
        "evidence",
        "days",
        "engine_version",
    }
    assert set(offer.to_dict()["evidence"][0]) == {"start", "family", "numbers", "hard", "notes"}
    assert "ab" * 32 not in text  # no hash; and the made-up activities have no serial number or position
    first = only(suggest(curves(marked), build_history(), day(70)), FTP)  # a first value: in_force is null
    assert json.loads(json.dumps(first.to_dict(), allow_nan=False))["in_force"] is None
    assert Suggestion.from_dict(first.to_dict()) == first


def replace_sha(activity: Activity) -> Activity:
    return replace(activity, identity=replace(activity.identity, sha256="ab" * 32))


def test_a_suggestion_is_never_low_and_bad_dicts_are_invalid_input() -> None:
    offer = only(suggest(curves(rides({2: 280.0}, 20)), build_history(), day(15)), FTP)
    with pytest.raises(EngineError):
        replace(offer, confidence=Confidence.LOW)
    with pytest.raises(EngineError):
        replace(offer, made_at=datetime(2026, 1, 12))
    good = offer.to_dict()
    for key in good:
        broken = {k: v for k, v in good.items() if k != key}
        with pytest.raises(EngineError) as caught:
            Suggestion.from_dict(broken)
        assert caught.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError):
        Suggestion.from_dict({**good, "value": "266"})


def test_same_input_same_output_and_the_order_of_the_activities_does_not_matter() -> None:
    all_curves = curves(clean_season())
    history = build_history(typed({FTP: 250.0}, day(0)))
    assert suggest_history(all_curves, history) == suggest_history(list(reversed(all_curves)), history)
    assert suggest(all_curves, history, day(500)) == suggest(list(reversed(all_curves)), history, day(500))


def test_bad_arguments_raise_engine_error_only() -> None:
    all_curves = curves(rides({2: 280.0}, 20))
    for call in (
        lambda: suggest(all_curves, build_history(), datetime(2026, 2, 1)),  # a naive time
        lambda: suggest(all_curves, "history", day(15)),  # type: ignore[arg-type]
        lambda: suggest("curves", build_history(), day(15)),  # type: ignore[arg-type]
        lambda: suggest_history(all_curves, None),  # type: ignore[arg-type]
        lambda: suggest_history(all_curves, build_history(), settings="s"),  # type: ignore[arg-type]
    ):
        with pytest.raises(EngineError) as caught:
            call()
        assert caught.value.code is ErrorCode.INVALID_INPUT
    assert suggest([], build_history(), day(15)) == ()
    assert suggest_history([], build_history()) == ()
    assert suggest(all_curves, build_history(), day(0)) == ()  # before the first Monday there is nothing


def test_the_walk_over_ten_years_of_daily_rides_takes_well_under_a_second() -> None:
    import time

    one = curves([ride_day(0, hard_w=280.0), ride_day(1)])
    many = [replace(one[0 if i % 14 == 0 else 1], start=day(i)) for i in range(3650)]
    start = time.perf_counter()
    steps = suggest_history(many, build_history())
    assert time.perf_counter() - start < 1.0
    assert [s.value for s in steps] == [266.0]
    start = time.perf_counter()
    suggest(many, build_history(), day(3650), settings=ThresholdSettings())
    assert time.perf_counter() - start < 0.2
