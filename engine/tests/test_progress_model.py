"""The level over time and the answer from it: against histories whose truth is typed in."""

from __future__ import annotations

import json
import math
import time
from dataclasses import replace

import numpy as np
import pytest
from progress_helpers import A_WATCH, B_WATCH, FIRST, history, marked, on

from trailden_engine.errors import EngineError, Stage
from trailden_engine.progress.answer import (
    AGAINST_90,
    AGAINST_YEAR,
    WHY_NOT,
    AnswerSettings,
    Comparison,
    Reason,
    SportAnswer,
    follow,
    reason_en,
    why_not_en,
)
from trailden_engine.progress.markers import ActivityMarkers
from trailden_engine.progress.model import Fit, ModelSettings, seen_of
from trailden_engine.progress.settings import HIKE_CLIMB_HR, RIDE_CLIMB_HR, RIDE_POWER_HR, RUN_HR, SWIM_PACE

EVERY_4 = [float(d) for d in range(0, 800, 4)]


def flat(_day: float) -> float:
    return 0.0


def step(at: float, size: float):  # type: ignore[no-untyped-def]
    return lambda day: size if day >= at else 0.0


def ask(markers: list[ActivityMarkers], day: float, against: str = AGAINST_YEAR, family: str = "run",
        settings: AnswerSettings | None = None) -> Comparison:
    return follow(markers, settings).compare(family, on(day), against)


def width(found: Comparison) -> float:
    assert found.low is not None
    assert found.high is not None
    return found.high - found.low


# ---------------------------------------------------------------- the words


def test_a_flat_year_is_about_the_same() -> None:
    found = ask(history(flat, EVERY_4), 780)
    assert found.verdict == "same"
    assert found.low is not None
    assert found.high is not None
    assert found.low <= 0.0 <= found.high
    assert found.sessions_now == 22  # days 692 to 776: the last 90
    assert found.sessions_then == 45  # and 90 on both sides of day 415: 328 to 504


def test_eight_percent_more_per_beat_is_better_and_eight_less_is_worse() -> None:
    better = ask(history(step(560, math.log(1.08)), EVERY_4), 780)
    assert better.verdict == "better"
    assert better.low is not None
    assert better.high is not None
    assert better.low <= 8.0 <= better.high
    worse = ask(history(step(560, math.log(0.92)), EVERY_4), 780)
    assert worse.verdict == "worse"
    assert worse.low is not None
    assert worse.high is not None
    assert worse.low <= -8.0 <= worse.high


def test_without_scatter_the_model_finds_the_level_itself() -> None:
    """With no scatter at all the change is that of the level: +10 %, gained over four months."""
    markers = [marked(d, -3.38 + math.log(1.10) * min(max((d - 500) / 120, 0.0), 1.0)) for d in EVERY_4]
    found = ask(markers, 799)
    assert found.change == pytest.approx(10.0, abs=1.0)


def test_nothing_is_said_without_enough_workouts_on_both_sides() -> None:
    assert ask([], 100).why_not == "no_markers"
    few_now = ask(history(flat, [*np.arange(0.0, 680, 4), 760.0, 770.0]), 780)
    assert (few_now.verdict, few_now.why_not, few_now.change) == ("cant_say", "few_now", None)
    few_then = ask(history(flat, np.arange(600.0, 780, 4).tolist()), 780)
    assert (few_then.verdict, few_then.why_not) == ("cant_say", "few_then")


def test_a_swim_is_never_called_worse() -> None:
    slower = history(step(560, math.log(0.80)), EVERY_4, kind=SWIM_PACE, scatter=0.005)
    found = ask(slower, 780, family="swim")
    assert found.change is not None
    assert found.change < -5
    assert (found.verdict, found.why_not) == ("cant_say", "slower_or_easier")
    faster = history(step(560, math.log(1.25)), EVERY_4, kind=SWIM_PACE, scatter=0.005)
    assert ask(faster, 780, family="swim").verdict == "better"


def test_another_pool_is_no_progress_and_says_so() -> None:
    """From a 25 m to a 50 m pool, where he swims 6 % slower: fewer turns. The pool gets the blame."""
    rng = np.random.default_rng(5)
    markers = [marked(d, (-0.06 if d >= 500 else 0.0) + float(rng.normal(0, 0.02)), kind=SWIM_PACE,
                      pool=50.0 if d >= 500 else 25.0) for d in EVERY_4]
    found = ask(markers, 780, family="swim")
    assert found.verdict in {"same", "cant_say"}
    assert found.change == pytest.approx(0.0, abs=1.5)
    assert any(r.code == "pool" for r in found.reasons)
    back = [m for m in markers if m.start < on(500)]
    assert width(found) > 1.1 * width(ask(back, 480, family="swim"))


def test_more_rest_at_the_wall_is_taken_out_and_said() -> None:
    rng = np.random.default_rng(6)
    markers = []
    for day in EVERY_4:
        rest = float(rng.uniform(-0.1, 0.1)) + (0.2 if day >= 600 else 0.0)
        markers.append(marked(day, 0.2 * rest + float(rng.normal(0, 0.01)), kind=SWIM_PACE, rest=rest))
    found = ask(markers, 780, family="swim")
    assert found.change == pytest.approx(0.0, abs=2.0)  # 4 % faster, all of it from the rest
    assert found.verdict in {"same", "cant_say"}
    assert "You rested more at the wall than then. That is taken out." in [
        reason_en(r) for r in found.reasons]


def test_twelve_runs_in_ten_years_are_simply_too_few() -> None:
    days = [30.0, 400, 420, 800, 1300, 1310, 1800, 2200, 2700, 3000, 3300, 3600]
    answer = follow(history(flat, days)).answer("run", on(3650))
    assert [c.verdict for c in answer.comparisons] == ["cant_say", "cant_say"]
    assert [why_not_en(str(c.why_not)) for c in answer.comparisons] == [
        "Too few comparable workouts lately. It takes three."] * 2
    assert all(c.change is None for c in answer.comparisons)


# ---------------------------------------------------------------- honest width


def test_a_gap_widens_the_range_and_makes_no_decline() -> None:
    before = [d for d in EVERY_4 if d < 560]
    markers = history(flat, before)
    followed = follow(markers)
    days = [on(d) for d in (560, 620, 700, 800, 1000)]
    from_there = [followed.line("run", day, [on(500)])[0] for day in days]
    widths = [high - low for _, low, high in from_there]
    assert widths == sorted(widths)
    assert widths[-1] > 1.5 * widths[0]
    assert all(abs(middle) < 2.0 for middle, _, _ in from_there)


def test_a_new_named_watch_that_reads_differently_is_no_progress() -> None:
    """The new watch reads 5 % more per beat from its first day: that is the watch."""
    markers = history(step(560, 0.05), EVERY_4, sensor=lambda d: B_WATCH if d >= 560 else A_WATCH)
    told = ask(markers, 780)
    assert told.verdict in {"cant_say", "same"}
    assert any(r.code == "sensor" for r in told.reasons)
    alone = ask(history(flat, EVERY_4), 780)
    assert width(told) > 1.2 * width(alone)


def test_a_jump_from_one_day_to_the_next_counts_less_when_the_files_name_no_sensor() -> None:
    named = ask(history(step(560, 0.05), EVERY_4), 780)
    unnamed = ask(history(step(560, 0.05), EVERY_4, sensor=lambda _d: "c" * 16 + "?"), 780)
    assert named.verdict == "better"
    assert unnamed.verdict == "cant_say"
    assert width(unnamed) > 1.2 * width(named)


def test_harder_running_is_taken_out_by_his_own_history() -> None:
    """At a higher effort this athlete gets 3 % less per beat for every 0.1 of effort, in every year. Going
    harder this year (4.5 % less per beat) is not getting worse."""
    rng = np.random.default_rng(3)
    markers = []
    for day in EVERY_4:
        effort = float(rng.uniform(-0.2, 0.2)) + (0.15 if day >= 600 else 0.0)
        markers.append(marked(day, -3.38 - 0.3 * effort + float(rng.normal(0, 0.02)), effort=effort))
    found = ask(markers, 780)
    assert found.verdict in {"same", "cant_say"}
    assert found.change == pytest.approx(0.0, abs=1.5)
    assert any(r.code == "effort" for r in found.reasons)


def test_one_wild_value_hardly_moves_the_answer() -> None:
    calm = history(flat, EVERY_4)
    hurt = [*calm[:-3], marked(EVERY_4[-3], -3.38 + 0.9), *calm[-2:]]
    one, two = ask(calm, 780), ask(hurt, 780)
    assert one.change is not None
    assert two.change is not None
    assert abs(one.change - two.change) < 1.0


def test_a_summer_wave_is_not_called_progress() -> None:
    """Every summer 6 % less per beat, back every winter, three years long: from August to November
    is no progress."""
    days = [float(d) for d in range(0, 1200, 4)]
    markers = history(lambda d: 0.03 * math.cos(2 * math.pi * d / 365.25), days, scatter=0.015)
    for day in (930, 1020, 1110, 1190):
        assert ask(markers, day, AGAINST_90).verdict not in {"better", "worse"}


# ---------------------------------------------------------------- nothing later is read


def _same(one: Comparison, two: Comparison) -> bool:
    a, b = one.to_dict(), two.to_dict()
    numbers = ("change", "low", "high")
    return ([a[k] for k in ("verdict", "why_not", "sessions_now", "sessions_then")]
            == [b[k] for k in ("verdict", "why_not", "sessions_now", "sessions_then")]
            and all(a[k] == pytest.approx(b[k], rel=1e-7, abs=1e-7) for k in numbers)
            and [r["code"] for r in a["reasons"]] == [r["code"] for r in b["reasons"]])


@pytest.mark.parametrize("day", [420, 500, 640, 780])
def test_later_workouts_change_no_earlier_answer(day: float) -> None:
    """The answer for a day, with the years after it known and turned upside down, and without them."""
    whole = history(lambda d: 0.05 * math.sin(d / 90), EVERY_4)
    past = [m for m in whole if m.start < on(day)]
    wilder = [*past, *history(step(0, 0.4), [d for d in np.arange(day, day + 500, 3.0)], scatter=0.1,
                              sensor=lambda _d: B_WATCH)]
    for against in (AGAINST_90, AGAINST_YEAR):
        alone = ask(past, day, against)
        assert _same(alone, ask(whole, day, against))
        assert _same(alone, ask(wilder, day, against))


def test_a_workout_that_starts_at_the_very_moment_is_not_read() -> None:
    markers = history(flat, EVERY_4)
    at = follow(markers).compare("run", on(780), AGAINST_YEAR)
    assert at.sessions_now == 22
    assert follow([*markers, marked(780.0, -3.0)]).compare("run", on(780), AGAINST_YEAR).change == at.change


def test_a_full_run_is_the_same_as_one_continued_day_by_day() -> None:
    """Long enough that the history is read in more than one stretch."""
    settings = AnswerSettings(segment=60, segment_step=20)
    whole = history(lambda d: 0.03 * math.sin(d / 70), EVERY_4)
    full = follow(whole, settings)
    for day in range(400, 800, 57):
        continued = follow([m for m in whole if m.start < on(day)], settings)
        assert _same(full.compare("run", on(day), AGAINST_90), continued.compare("run", on(day), AGAINST_90))


def test_the_order_the_markers_come_in_does_not_matter() -> None:
    markers = history(flat, EVERY_4)
    assert _same(ask(markers, 780), ask(markers[::-1], 780))


# ---------------------------------------------------------------- more than one marker of a sport


def test_a_sport_leans_on_the_marker_that_scatters_less() -> None:
    good = history(flat, EVERY_4, kind=RIDE_POWER_HR, scatter=0.015)
    poor = history(flat, [d + 1 for d in EVERY_4[::3]], kind=RIDE_CLIMB_HR, scatter=0.09, seed=2)
    found = ask([*good, *poor], 780, family="ride")
    assert set(found.shares) == {RIDE_POWER_HR, RIDE_CLIMB_HR}
    assert found.shares[RIDE_POWER_HR] > 0.6
    assert sum(found.shares.values()) == pytest.approx(1.0)


def test_two_markers_that_disagree_make_the_range_wider() -> None:
    power = history(step(560, 0.10), EVERY_4, kind=RIDE_POWER_HR)
    agree = history(step(560, 0.10), [d + 1 for d in EVERY_4], kind=RIDE_CLIMB_HR, seed=2)
    differ = history(step(560, -0.10), [d + 1 for d in EVERY_4], kind=RIDE_CLIMB_HR, seed=2)
    assert width(ask([*power, *differ], 780, family="ride")) > 1.5 * width(
        ask([*power, *agree], 780, family="ride"))


# ---------------------------------------------------------------- reasons


def test_the_workouts_that_moved_it_are_named_and_were_among_the_last_ones() -> None:
    found = ask(history(step(560, 0.10), EVERY_4), 780)
    moved = [r for r in found.reasons if r.code == "workout"]
    assert 1 <= len(moved) <= 4
    for reason in moved:
        assert on(690).isoformat()[:10] <= str(reason.values["start"])[:10] <= on(780).isoformat()[:10]
        assert float(str(reason.values["apart"])) != 0


def test_the_sentences_are_plain_and_right() -> None:
    def told(kind: str, output: float, hr: float | None, apart: float) -> str:
        return reason_en(Reason("workout", {
            "start": "2030-01-07T07:00:00+00:00", "kind": kind, "output": output, "heart_rate": hr,
            "minutes": 27.0, "apart": apart}))
    assert told(RUN_HR, 1000 / 330, 147.6, 4.4) == \
        "5:30 per km, hills taken out at 148 beats for 27 minutes: 4 % above your level then."
    assert told(SWIM_PACE, 100 / 125, None, -3.0) == \
        "2:05 per 100 m for 27 minutes: 3 % below your level then."
    assert told(RIDE_POWER_HR, 181.0, 140.0, 0.2) == \
        "181 W at 140 beats for 27 minutes: 0 % above your level then."
    assert "walking uphill" in told(HIKE_CLIMB_HR, 5.5, 120.0, 1.0)
    assert reason_en(Reason("sessions", {"days": 90.0, "now": 9.0, "then": 14.0})) == \
        "9 comparable workouts in the last 90 days, 14 around that time."
    assert reason_en(Reason("hills", {"kind": RUN_HR, "more": 0.04})) == \
        "There were more hills than then. That is taken out."
    assert reason_en(Reason("effort", {"kind": RUN_HR, "more": -0.04})) == \
        "You went easier than then. That is taken out."
    assert reason_en(Reason("rest", {"kind": SWIM_PACE, "more": 0.1})) == \
        "You rested more at the wall than then. That is taken out."
    assert reason_en(Reason("repeat", {"kind": SWIM_PACE, "more": -0.5})) == \
        "You swam shorter stretches without a rest than then. That is taken out."
    assert all(why_not_en(code).endswith(".") for code in WHY_NOT)


# ---------------------------------------------------------------- stored and read again


def test_answers_and_settings_come_back_from_what_is_stored() -> None:
    answer = follow(history(step(560, 0.10), EVERY_4)).answer("run", on(780))
    told = json.loads(json.dumps(answer.to_dict(), allow_nan=False))
    assert SportAnswer.from_dict(told) == answer
    settings = AnswerSettings()
    again = AnswerSettings.from_dict(json.loads(json.dumps(settings.to_dict())))
    assert again == settings
    assert again.version() == settings.version() == answer.version
    assert replace(settings, sure=2.0).version() != settings.version()
    assert replace(settings, model=replace(settings.model, habit_days=60.0)).version() != settings.version()


@pytest.mark.parametrize("wrong", [
    lambda: AnswerSettings(sure=-1.0), lambda: AnswerSettings(sure=float("nan")),
    lambda: AnswerSettings(segment=10, segment_step=20), lambda: ModelSettings(level_sizes=()),
    lambda: ModelSettings(level_days=0.0), lambda: follow([1]),  # type: ignore[list-item]
    lambda: follow([]).compare("run", FIRST.replace(tzinfo=None), AGAINST_YEAR),
    lambda: follow([]).compare("run", FIRST, "a_decade"), lambda: follow([]).answer("flying", FIRST),
    lambda: follow([]).line("run", FIRST, ["x"]) or follow(history(flat, EVERY_4)).line(  # type: ignore[list-item]
        "run", on(780), [on(790)]),
])
def test_wrong_input_is_refused_with_a_code(wrong) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(EngineError) as caught:
        wrong()
    assert caught.value.stage is Stage.PROGRESS


def test_the_foretelling_of_one_workout_is_the_plain_formula() -> None:
    """Two workouts, one size, one scatter: the second one's foretelling worked out by hand from the first."""
    s = ModelSettings(level_sizes=(0.05,), kinds={k: replace(v, scatter=(0.03,), conditions={})
                                                  for k, v in ModelSettings().kinds.items()})
    numbers = s.kinds[RUN_HR]
    seen = seen_of([0.0, 30.0], [-3.30, -3.35], [1.0, 1.0], [{}, {}], [A_WATCH, A_WATCH], numbers)
    fit = Fit(seen, numbers, s)

    def matern(gap: float, scale: float) -> float:
        r = math.sqrt(3) * gap / scale
        return (1 + r) * math.exp(-r)

    def shared(gap: float) -> float:
        turn = 2 * math.pi * gap / 365.25
        return (0.5**2 + 0.08**2 * matern(gap, 900) + 0.05**2 * matern(gap, 150)
                + 0.012**2 * math.exp(-gap / 12) + numbers.habit**2 * math.exp(-gap / 45)
                + 0.03**2 * (math.cos(turn) + 0.35**2 * math.cos(2 * turn)) + 0.035**2)

    own = shared(0.0) + 0.03**2
    assert fit.foretold[0] == pytest.approx([0.0, math.sqrt(own)])
    share = shared(30.0) / own
    assert fit.foretold[1] == pytest.approx([share * 0.08, math.sqrt(own - share * shared(30.0))])


def test_ten_years_of_workouts_take_seconds() -> None:
    markers = history(flat, [4.0 * i for i in range(900)])
    begun = time.perf_counter()
    follow(markers).answer("run", on(3600))
    assert time.perf_counter() - begun < 12.0
