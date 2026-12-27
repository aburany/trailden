"""The level over time and the answer from it: against histories whose truth is typed in."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

import numpy as np
import pytest
from progress_helpers import A_METER, A_WATCH, B_METER, B_WATCH, FIRST, history, marked, on

from trailden_engine.errors import EngineError, Stage
from trailden_engine.progress.answer import (
    AGAINST_3,
    AGAINST_5,
    AGAINST_90,
    AGAINST_YEAR,
    FEW_NEEDED,
    FOLLOWED,
    REASON_CODES,
    WHY_NOT,
    AnswerSettings,
    Comparison,
    LevelPoint,
    Reason,
    SportAnswer,
    TooFew,
    few_checked_en,
    follow,
    reason_en,
    too_few,
    too_few_en,
    verdict_en,
    why_not_en,
)
from trailden_engine.progress.markers import REASONS, ActivityMarkers, by_hand
from trailden_engine.progress.model import Fit, ModelSettings, seen_of
from trailden_engine.progress.pools import ALONE, settings_seen
from trailden_engine.progress.settings import (
    HIKE_CLIMB_HR,
    RIDE_CLIMB_HR,
    RIDE_POWER_HR,
    RUN_HR,
    SWIM_PACE,
)

EVERY_4 = [float(d) for d in range(0, 800, 4)]


def flat(_day: float) -> float:
    return 0.0


def ramp(at: float, size: float, days: float):  # type: ignore[no-untyped-def]
    return lambda day: size * min(max((day - at) / days, 0.0), 1.0)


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
    few_now = ask(history(flat, [*np.arange(0.0, 660, 4), 760.0, 770.0]), 780)
    assert (few_now.verdict, few_now.why_not, few_now.change) == ("cant_say", "few_now", None)
    few_then = ask(history(flat, np.arange(600.0, 780, 4).tolist()), 780)
    assert (few_then.verdict, few_then.why_not) == ("cant_say", "few_then")


def test_a_swim_is_faster_or_slower_never_better_or_worse() -> None:
    for size, word in ((1.25, "faster"), (0.80, "slower")):
        found = ask(history(ramp(500, math.log(size), 200), EVERY_4, kind=SWIM_PACE, scatter=0.005), 780,
                    family="swim")
        assert found.verdict == word
        assert verdict_en(found) == f"{word.capitalize()} than a year ago."


def test_a_word_waits_until_it_has_held_for_four_weeks() -> None:
    markers = history(ramp(500, 0.10, 100), EVERY_4)
    followed = follow(markers)
    at_once = follow(markers, AnswerSettings(hold_days=0.0))
    first = next(d for d in range(500, 770, 2)
                 if at_once.compare("run", on(d), AGAINST_YEAR).verdict == "better")
    new = followed.compare("run", on(first), AGAINST_YEAR)
    assert (new.verdict, new.why_not) == ("cant_say", "just_now")
    assert followed.compare("run", on(first + 28), AGAINST_YEAR).verdict == "better"


def test_same_needs_a_range_that_rules_a_real_change_out() -> None:
    """The same flat life: with little scatter it is "about the same", with much it is "can't say"."""
    calm = ask(history(flat, EVERY_4, scatter=0.02), 780)
    rough = ask(history(flat, EVERY_4[::4], scatter=0.12), 780)
    assert calm.verdict == "same"
    assert (rough.verdict, rough.why_not) == ("cant_say", "wide")


def test_swims_of_another_pool_length_are_not_compared() -> None:
    """From a 25 m to a 50 m pool: no number at all until there are two winters in the new one."""
    markers = [marked(d, 0.0, kind=SWIM_PACE, pool=50.0 if d >= 500 else 25.0) for d in EVERY_4]
    found = ask(markers, 780, family="swim")
    assert (found.verdict, found.why_not, found.change) == ("cant_say", "other_pool", None)
    assert ask(markers, 480, family="swim").verdict == "same"


def test_a_change_from_breaststroke_to_front_crawl_is_not_faster() -> None:
    """25 % faster because it is another stroke. While both are swum, the one swum most is followed."""
    markers = [marked(d, 0.0 if d >= 500 else -0.25, kind=SWIM_PACE,
                      stroke="freestyle" if d >= 500 else "breaststroke") for d in EVERY_4]
    found = ask(markers, 780, family="swim")
    assert (found.verdict, found.why_not, found.change) == ("cant_say", "other_stroke", None)


def test_swims_whose_files_name_no_stroke_get_a_line_but_no_word() -> None:
    markers = history(ramp(500, 0.25, 200), EVERY_4, kind=SWIM_PACE, scatter=0.005, stroke="?")
    answer = follow(markers).answer("swim", on(780))
    assert answer.level is not None
    year = answer.comparisons[0]
    assert year.change is not None
    assert year.change > 10
    assert (year.verdict, year.why_not) == ("cant_say", "stroke_untold")
    assert "stroke_not_named" in [n.code for n in answer.notes]


def test_a_watch_set_to_the_wrong_pool_makes_no_slower_swimmer() -> None:
    """A 33 m pool with the watch at 25 m from day 600: every swim 29 % too slow."""
    rng = np.random.default_rng(5)
    markers = [marked(d, (-math.log(4 / 3) if 600 <= d < 690 else 0.0) + float(rng.normal(0, 0.02)),
                      kind=SWIM_PACE) for d in EVERY_4]
    answer = follow(markers).answer("swim", on(780))
    year = answer.comparisons[0]
    assert year.verdict == "same"
    assert year.change == pytest.approx(0.0, abs=2.0)
    note = next(n for n in answer.notes if n.code == "pool_set")
    assert note.values == {"swims": 23.0}  # days 600 to 688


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
    assert (answer.level, answer.comparisons, answer.notes) == (None, (), ())
    found = too_few(history(flat, days), "run")
    assert found == TooFew(12, 12)
    assert too_few_en("run", found) == (
        "Too few runs to follow: 12 of 12 can be compared, but they are too far apart, or of too many kinds. "
        "It takes twelve of one kind, three of them within 90 days.")


def test_too_few_says_how_many_there_are_and_why_they_do_not_count() -> None:
    # "Too few swims" over 131 swims without a word why: he asked what that means.
    assert AnswerSettings().line_min == FEW_NEEDED == 12
    swims = history(flat, [float(d) for d in range(0, 400, 10)], kind=SWIM_PACE)
    bare = [replace(m, markers=(), reasons={SWIM_PACE: "no_output"}) for m in swims]
    assert too_few([*bare, *history(flat, [1.0, 2.0])], "swim") == TooFew(40, 0, "no_output")
    assert too_few_en("swim", too_few(bare, "swim")) == (
        "Too few swims to follow: none of 40 can be compared. Most of the files don't hold the single "
        "lengths. It takes twelve, three of them within 90 days.")
    assert too_few([*swims[:5], *bare[5:]], "swim") == TooFew(40, 5, "no_output")
    mixed = [replace(m, reasons={SWIM_PACE: ("miscounted", "by_hand")[i % 2]}) for i, m in enumerate(bare)]
    assert too_few(mixed, "swim") == TooFew(40, 0, None)  # no single reason for more than half
    assert too_few_en("swim", TooFew(40, 5)) == (
        "Too few swims to follow: only 5 of 40 can be compared. It takes twelve, three of them within 90 "
        "days.")
    # 15 of the 29 others are not most of the 40.
    for why, told in (("indoor", "Most of the others were indoors."),
                      ("miscounted", "In most of the others, the watch lost count of the lengths."),
                      ("no_output", "Most of the other files don't hold the single lengths.")):
        assert too_few_en("swim", TooFew(40, 11, why)) == (
            f"Too few swims to follow: only 11 of 40 can be compared. {told} It takes twelve, three of them "
            "within 90 days.")
    assert too_few_en("run", TooFew(5, 5)) == (
        "Too few runs to follow: 5 so far. It takes twelve that can be compared, three of them within 90 "
        "days.")
    # A ride with power is asked for its power, one without for its climbs.
    ride = replace(bare[0], family="ride")
    power = replace(ride, reasons={RIDE_CLIMB_HR: "has_power", RIDE_POWER_HR: "no_heart_rate"})
    climbs = replace(ride, reasons={RIDE_CLIMB_HR: "too_hilly", RIDE_POWER_HR: "no_output"})
    assert too_few([power], "ride").why == "no_heart_rate"
    assert too_few([climbs], "ride").why == "too_hilly"


def test_four_swims_in_a_row_make_a_wrong_setting_and_one_alone_a_slip() -> None:
    off = -math.log(4 / 3)

    def seen(values: list[float], apart: float = 3.0) -> list[int]:
        return settings_seen(values, [apart * i for i in range(len(values))])
    calm = [0.0, 0.01, -0.01, 0.02, 0.0]
    there_and_back = [*calm, off, off + 0.05, off - 0.05, off, 0.0, 0.01, 0.02, 0.0]
    assert seen(there_and_back) == [0] * 5 + [-3] * 4 + [0] * 4
    assert seen([*calm, off, off, off]) == [0] * 5 + [ALONE] * 3  # not sure yet: left out for now
    assert seen([*calm, off, 0.0, 0.01]) == [0] * 5 + [ALONE, 0, 0]
    # A slow change of any size, a hard month (8 %) and yards for metres (9 %) are not taken for one.
    assert set(seen([0.01 * i for i in range(40)])) == {0}
    assert set(seen([*calm, *[-0.08, -0.09] * 5])) == {0}
    # Nor is 25 % slower after half a year without a swim: that can be true.
    assert settings_seen([*calm, *[off] * 6], [*range(5), *range(200, 206)]) == [0] * 11


@pytest.mark.parametrize("seed", range(6))
def test_what_scatters_like_a_swimmer_is_not_taken_for_another_pool(seed: int) -> None:
    """300 swims with 7 % of scatter from one to the next and a mood that comes and goes over weeks."""
    rng = np.random.default_rng(seed)
    mood = np.convolve(rng.normal(0, 0.03, 320), np.exp(-np.arange(20) / 7.0) / 1.9, "valid")[:300]
    seen = settings_seen((mood + rng.normal(0, 0.07, 300)).tolist(), [3.0 * i for i in range(300)])
    assert set(seen) <= {0, ALONE}
    assert seen.count(ALONE) <= 9


def test_soon_after_a_change_of_pool_the_new_swims_are_followed_and_the_old_ones_explained() -> None:
    markers = [marked(d, 0.0, kind=SWIM_PACE, pool=50.0 if d >= 600 else 25.0) for d in EVERY_4]
    early = follow(markers).answer("swim", on(640))  # ten swims in the new pool: too few for a level
    late = follow(markers).answer("swim", on(790))
    assert early.level is not None
    assert late.level is not None
    assert (early.level.group, late.level.group) == ("25.00|freestyle", "50.00|freestyle")
    assert len(late.level.points) == 1  # today only: nothing older in this pool
    assert late.comparisons[0].why_not == "other_pool"


def test_another_pool_setting_with_the_same_time_for_a_length_is_told() -> None:
    """The setting went from 25 m to 50 m, and a length still takes 25 s: one of the two is wrong."""
    def notes(speed_after: float) -> list[str]:
        markers = [marked(d, math.log(speed_after) if d >= 600 else 0.0, kind=SWIM_PACE,
                          pool=50.0 if d >= 600 else 25.0) for d in EVERY_4]
        return [n.code for n in follow(markers).answer("swim", on(790)).notes]
    assert "same_time" in notes(2.0)
    assert notes(0.95) == ["pace_only"]


def test_a_likely_jump_is_told_next_to_the_level() -> None:
    def notes(size: float) -> list[str]:
        markers = history(step(560, size), EVERY_4, kind=RIDE_POWER_HR, meter="?")
        return [n.code for n in follow(markers).answer("ride", on(780)).notes]
    assert "jump" in notes(0.10)
    assert "jump" not in notes(0.0)
    assert "meter" in notes(0.0)  # that the files name no power meter is told either way


# ---------------------------------------------------------------- honest width


def test_a_gap_widens_the_range_and_makes_no_decline() -> None:
    before = [d for d in EVERY_4 if d < 560]
    followed = follow(history(flat, before))
    from_there = [followed.line("run", on(d), [on(400)])[0] for d in (560, 620, 700, 800, 900)]
    widths = [p.high - p.low for p in from_there if p.high is not None and p.low is not None]
    assert len(widths) == 5
    assert widths == sorted(widths)
    assert widths[-1] > 1.3 * widths[0]
    assert all(p.change is not None and abs(p.change) < 2.0 for p in from_there)


def test_a_new_named_watch_that_reads_differently_is_no_progress() -> None:
    """The new watch reads 5 % more per beat from its first day: that is the watch."""
    markers = history(step(560, 0.05), EVERY_4, sensor=lambda d: B_WATCH if d >= 560 else A_WATCH)
    told = ask(markers, 780)
    assert told.verdict in {"cant_say", "same"}
    assert any(r.code == "sensor" for r in told.reasons)
    alone = ask(history(flat, EVERY_4), 780)
    assert width(told) > 1.2 * width(alone)


def test_a_jump_gets_no_word_when_the_files_name_no_sensor() -> None:
    named = ask(history(step(560, 0.05), EVERY_4), 780)
    unnamed = ask(history(step(560, 0.05), EVERY_4, sensor=lambda _d: "c" * 16 + "?"), 780)
    assert named.verdict == "better"
    assert (unnamed.verdict, unnamed.why_not) == ("cant_say", "wide_step")


def test_a_new_power_meter_is_no_progress() -> None:
    """The new one reads 5 % more. Named: the range is wide enough for it. Not named: the jump is met."""
    def rides(first: str, second: str) -> list[ActivityMarkers]:
        rng = np.random.default_rng(4)
        return [marked(d, 1.04 + (0.05 if d >= 560 else 0.0) + float(rng.normal(0, 0.02)), kind=RIDE_POWER_HR,
                       meter=second if d >= 560 else first) for d in EVERY_4]
    told = ask(rides(A_METER, B_METER), 780, family="ride")
    assert (told.verdict, told.why_not) == ("cant_say", "wide_sensor")
    assert "sensor" in [r.code for r in told.reasons]
    untold = ask(rides("?", "?"), 780, family="ride")
    assert (untold.verdict, untold.why_not) == ("cant_say", "wide_step")
    # The one thing it can't see: the files name one meter and it was replaced by one that says the same.
    assert ask(rides(A_METER, A_METER), 780, family="ride").verdict == "better"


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
            and all(a[k] == (b[k] if b[k] is None else pytest.approx(b[k], rel=1e-7, abs=1e-7))
                    for k in numbers)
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


@pytest.mark.parametrize("day", [585, 602, 606, 610, 613, 700, 706, 713, 760])
def test_later_swims_change_no_earlier_answer_around_a_wrongly_set_pool(day: float) -> None:
    rng = np.random.default_rng(5)
    whole = [marked(d, (-math.log(4 / 3) if 600 <= d < 700 else 0.0) + float(rng.normal(0, 0.05)),
                    kind=SWIM_PACE) for d in EVERY_4]
    past = [m for m in whole if m.start < on(day)]
    alone, later = (follow(m).answer("swim", on(day)) for m in (past, whole))
    assert [n.values for n in alone.notes] == [n.values for n in later.notes]
    for one, two in zip(alone.comparisons, later.comparisons, strict=True):
        assert _same(one, two)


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


# ---------------------------------------------------------------- one marker leads


def test_a_sport_is_followed_by_one_kind_and_the_one_without_words_counts_half() -> None:
    power = history(ramp(500, 0.12, 200), EVERY_4[::2], kind=RIDE_POWER_HR)
    climbs = history(flat, [d + 1 for d in EVERY_4[::2]], kind=RIDE_CLIMB_HR, seed=2)
    found = ask([*power, *climbs], 780, family="ride")
    assert (found.kind, found.verdict) == (RIDE_POWER_HR, "better")
    # Three times as many climbs as rides with power: then the climbs lead, and there is no word.
    many = history(flat, [d + 0.5 * i for d in EVERY_4 for i in range(2)], kind=RIDE_CLIMB_HR, seed=2)
    answer = follow([*power, *many]).answer("ride", on(780))
    assert answer.level is not None
    assert answer.level.kind == RIDE_CLIMB_HR
    assert answer.comparisons == ()


@pytest.mark.parametrize(("kind", "family", "note"), [(RIDE_CLIMB_HR, "ride", "climbs"),
                                                      (HIKE_CLIMB_HR, "walk_hike", "hikes")])
def test_climbs_and_hikes_get_the_level_and_never_a_word(kind: str, family: str, note: str) -> None:
    followed = follow(history(ramp(500, 0.30, 200), EVERY_4, kind=kind))
    answer = followed.answer(family, on(780))
    assert answer.comparisons == ()
    assert answer.level is not None
    assert answer.level.points[0].change is not None
    assert answer.level.points[0].change < -10  # a year ago he was that much lower
    assert [n.code for n in answer.notes] == [note]
    asked = followed.compare(family, on(780), AGAINST_YEAR)
    assert (asked.verdict, asked.why_not) == ("cant_say", "line_only")


# ---------------------------------------------------------------- the level over the years


def test_the_level_over_the_years_has_a_point_for_each_year_back() -> None:
    days = [float(d) for d in range(0, 1500, 7)]
    level = follow(history(lambda d: 0.04 * d / 365.25, days, scatter=0.015)).years("run", on(1500))
    assert level is not None
    assert [round((level.now - p.day).days / 365.25) for p in level.points] == [4, 3, 2, 1, 0]
    assert level.points[-1] == LevelPoint(level.now, 0.0, 0.0, 0.0, 13)
    for point, back in zip(level.points, (4, 3, 2, 1), strict=False):
        real = 100 * math.expm1(-0.04 * back)
        assert point.low is not None
        assert point.high is not None
        assert point.low <= real <= point.high
    changes = [p.change for p in level.points if p.change is not None]
    assert changes == sorted(changes)


def test_a_year_with_too_few_workouts_is_a_gap_in_the_line() -> None:
    days = [float(d) for d in range(0, 1500, 7) if not 650 < d < 900]
    level = follow(history(flat, days)).years("run", on(1500))
    assert level is not None
    assert [p.change is None for p in level.points] == [False, False, True, False, False]


def test_the_level_stands_at_the_last_workouts_when_there_are_none_lately() -> None:
    followed = follow(history(flat, EVERY_4))  # the last one on day 796
    level = followed.years("run", on(1000))
    assert level is not None
    assert level.now.date() == on(796).date()
    assert followed.years("run", on(796 + 370)) is None  # and after a year there is nothing to show
    assert followed.compare("run", on(1000), AGAINST_YEAR).why_not == "few_now"
    # One run since: still a year after the last three that make a level.
    one_more = follow(history(flat, [*EVERY_4, 1100.0]))
    assert one_more.years("run", on(1150)) is not None
    assert one_more.years("run", on(1170)) is None


def test_five_years_ago_is_only_asked_when_there_is_something() -> None:
    days = [float(d) for d in range(0, 2100, 7)]
    asked = [c.against for c in follow(history(flat, days)).answer("run", on(2100)).comparisons]
    assert asked == [AGAINST_YEAR, AGAINST_3, AGAINST_5]
    asked = [c.against for c in follow(history(flat, EVERY_4)).answer("run", on(780)).comparisons]
    assert asked == [AGAINST_YEAR, AGAINST_3]
    unnamed = history(flat, days, sensor=lambda _d: "c" * 16 + "?")
    asked = [c.against for c in follow(unnamed).answer("run", on(2100)).comparisons]
    assert asked == [AGAINST_YEAR, AGAINST_3]


# ---------------------------------------------------------------- 90 days: only where it can be seen


def test_ninety_days_is_asked_only_where_a_real_change_would_be_seen() -> None:
    """Calm runs, two a day: asked. Once in eight days and with more scatter: not. For
    swims at three a week it can't be: how hard someone swims comes and goes over the same weeks."""
    often = [0.5 * i for i in range(1600)]
    calm = follow(history(flat, often, scatter=0.02))
    seldom = follow(history(flat, EVERY_4[::2], scatter=0.05))
    assert calm.chance("run", on(790), AGAINST_90) > 1 / 3 > seldom.chance("run", on(790), AGAINST_90)
    assert calm.answer("run", on(790)).comparisons[0].against == AGAINST_90
    assert seldom.answer("run", on(790)).comparisons[0].against == AGAINST_YEAR
    swims = follow(history(flat, [7 / 3 * i for i in range(340)], kind=SWIM_PACE))
    assert swims.chance("swim", on(790), AGAINST_90) < 0.15
    assert AGAINST_90 not in [c.against for c in swims.answer("swim", on(790)).comparisons]


def test_the_chance_of_a_word_is_what_repeated_histories_show() -> None:
    """A real 6 % within the year, many times over: about as often as foretold it gets its word."""
    days = [float(d) for d in range(0, 790, 9)]
    s = AnswerSettings(hold_days=0.0)
    told = follow(history(flat, days, scatter=0.03), s).chance("run", on(790), AGAINST_YEAR)
    seen = [ask(history(ramp(425, 0.06, 365), days, scatter=0.03, seed=i), 790, settings=s).verdict
            for i in range(40)]
    assert 0.2 < told < 0.95
    assert seen.count("better") / 40 == pytest.approx(told, abs=0.25)


# ---------------------------------------------------------------- breaks


def ill(day: float) -> bool:
    return 600 <= day < 690


def test_after_a_break_there_is_no_word_and_a_plain_sentence() -> None:
    """Three months off, 10 % lost, back at the old level four months later: never "worse" meanwhile."""
    def lost(day: float) -> float:
        return -0.10 * min(max((day - 600) / 90, 0.0), 1.0) + 0.10 * min(max((day - 690) / 120, 0.0), 1.0)
    followed = follow(history(lost, [float(d) for d in range(0, 1300, 3) if not ill(d)]))
    codes = {}
    for day in range(700, 1300, 10):
        answer = followed.answer("run", on(day))
        codes[day] = [n.code for n in answer.notes]
        assert all(c.verdict != "worse" for c in answer.comparisons)
        if day <= 770:
            assert answer.comparisons[0].why_not == "after_break"
    back = next(n for n in followed.answer("run", on(720)).notes if n.code == "back")
    assert reason_en(back) == (
        "You are back after 13 weeks with few or no runs. The first weeks are slower for nearly everyone and "
        "don't say where you will be.")
    assert "back" in codes[770]
    assert "back" not in codes[800]
    # A year later the comparison says what that time was.
    later = followed.compare("run", on(690 + 365), AGAINST_YEAR)
    then = next(r for r in later.reasons if r.code == "break_then")
    assert reason_en(then) == (
        "Around that time you had 13 weeks with few or no runs, so it wasn't your usual level.")


def test_an_illness_with_a_workout_now_and_then_is_a_break_too() -> None:
    days = [float(d) for d in range(0, 800, 3) if not ill(d) or d in (621, 645, 669)]
    notes = follow(history(flat, days)).answer("run", on(720)).notes
    back = [n for n in notes if n.code == "back"]
    assert [n.values["weeks"] for n in back] == [13.0]


def test_a_holiday_or_a_quiet_month_is_no_break() -> None:
    days = [float(d) for d in range(0, 800, 3) if not 660 <= d < 690]  # a month
    quiet = [float(d) for d in range(0, 800, 3) if not 640 <= d < 700 or d % 12 == 0]  # less often
    for given in (days, quiet):
        assert "back" not in [n.code for n in follow(history(flat, given)).answer("run", on(720)).notes]


def test_workouts_typed_in_by_hand_are_no_break() -> None:
    files = history(flat, [float(d) for d in range(0, 800, 3) if not ill(d)], kind=SWIM_PACE)
    typed = [by_hand(on(d), None, "swim") for d in range(600, 690, 3)]
    typed = [replace(m, settings_version=files[0].settings_version) for m in typed]
    assert "back" in [n.code for n in follow(files).answer("swim", on(720)).notes]
    assert "back" not in [n.code for n in follow([*files, *typed]).answer("swim", on(720)).notes]


def test_while_ill_it_says_how_long_ago_the_last_one_was() -> None:
    answer = follow(history(flat, [float(d) for d in range(0, 700, 3)])).answer("run", on(698 + 31))
    note = next(n for n in answer.notes if n.code == "break_now")
    assert reason_en(note) == "Your last run was 4 weeks ago. This is how you were then."
    assert answer.comparisons[0].verdict == "same"  # as of the last runs


def test_newer_ones_that_cannot_be_compared_are_not_called_no_runs() -> None:
    # He runs on, but too short to compare: "Your last run was 4 weeks ago" would be untrue.
    files = history(flat, [float(d) for d in range(0, 700, 3)])
    short = [replace(by_hand(on(d), None, "run"), settings_version=files[0].settings_version)
             for d in range(701, 728, 3)]
    notes = follow([*files, *short]).answer("run", on(698 + 31)).notes
    note = next(n for n in notes if n.code == "break_now")
    assert reason_en(note) == "The last run that can be compared was 4 weeks ago. This is how you were then."


def _swims(days: Iterable[float], pool: float = 25.0, stroke: str = "freestyle") -> list[ActivityMarkers]:
    return history(flat, [float(d) for d in days], kind=SWIM_PACE, pool=pool, stroke=stroke)


@pytest.mark.parametrize(("pool", "stroke", "since", "bare", "told"), [
    (25.0, "freestyle", {"pool": 33.33}, False, "Your last front crawl in a 25 m pool was"),
    (25.0, "freestyle", {"stroke": "breaststroke"}, False, "Your last front crawl in a 25 m pool was"),
    (50.0, "?", {"pool": 25.0, "stroke": "?"}, False, "Your last swim in a 50 m pool was"),
    # Some of the newer ones can't be compared at all: they may have been in the same pool.
    (25.0, "freestyle", {"pool": 33.33}, True,
     "The last front crawl in a 25 m pool that can be compared was"),
    (25.0, "freestyle", None, True, "The last swim that can be compared was"),
    (25.0, "freestyle", None, False, "Your last swim was"),
])
def test_the_last_one_is_told_by_its_pool_and_stroke_when_he_swam_since(
        pool: float, stroke: str, since: dict[str, Any] | None, bare: bool, told: str) -> None:
    """Eight weeks in another pool are no eight weeks without a swim (second look, T4)."""
    files = _swims(range(0, 700, 3), pool, stroke)
    if since is not None:
        files += _swims(range(702, 756, 9), **{"pool": pool, "stroke": stroke} | since)
    if bare:
        files += [replace(m, markers=(), reasons={SWIM_PACE: "no_output"}) for m in _swims([730.0, 750.0])]
    notes = follow(files).answer("swim", on(699 + 58)).notes
    note = next(n for n in notes if n.code == "break_now")
    assert reason_en(note) == f"{told} 8 weeks ago. This is how you were then."
    assert Reason.from_dict(note.to_dict()) == note


def test_too_few_of_what_is_followed_says_where_the_others_are() -> None:
    old, now = range(0, 600, 3), on(700)
    new = _swims(range(601, 700, 3), 33.33)
    crawl = _swims(range(601, 700, 3), 50.0)
    rides = history(flat, [float(d) for d in range(601, 700, 3)], kind=RIDE_POWER_HR)
    climbs = history(flat, [float(d) for d in range(0, 600, 9)], kind=RIDE_CLIMB_HR)
    bare = [replace(m, markers=(), reasons={SWIM_PACE: "no_output"}) for m in _swims(old)]
    for files, family, where, told in (
            ([*_swims(old), *new], "swim", "pool", "Too few swims in this pool to say faster or slower yet."),
            ([*_swims(old, 33.33, "backstroke"), *new], "swim", "stroke",
             "Too few swims in this stroke to say faster or slower yet."),
            ([*bare, *new], "swim", "compared",
             "Too few swims that can be compared to say faster or slower yet."),
            ([*climbs, *rides], "ride", "power",
             "Too few rides with a power meter to say better or worse yet."),
            ([*crawl, *_swims([1.0, 2.0])], "swim", None, "Too few swims to say faster or slower yet.")):
        followed = follow(files)
        level = followed.answer(family, now).level
        assert level is not None
        assert followed.elsewhere(family, now) == where
        assert few_checked_en(level.kind, where) == told
    assert follow([]).elsewhere("swim", now) is None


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
            "minutes": 27.0, "apart": apart,
            "stroke": "freestyle" if kind == SWIM_PACE else None}))
    assert told(RUN_HR, 1000 / 330, 147.6, 4.4) == \
        "5:30 per km, hills taken out at 148 beats for 27 minutes: 4 % above your level then."
    assert told(SWIM_PACE, 100 / 125, None, -3.0) == \
        "2:05 per 100 m, the middle length of 27 minutes of front crawl: 3 % slower than you were then."
    assert told(RIDE_POWER_HR, 181.0, 140.0, 0.2) == \
        "181 W at 140 beats for 27 minutes: 0 % above your level then."
    assert "walking uphill" in told(HIKE_CLIMB_HR, 5.5, 120.0, 1.0)
    assert reason_en(Reason("sessions", {"family": "swim", "days": 90.0, "now": 9.0, "then": 14.0})) == \
        "9 comparable swims in the last 90 days, 14 in the 180 days around that day."
    assert reason_en(Reason("hills", {"kind": RUN_HR, "more": 0.04})) == \
        "There were more hills than then. That is taken out."
    assert reason_en(Reason("effort", {"kind": RUN_HR, "more": -0.04})) == \
        "You went easier than then. That is taken out."
    assert reason_en(Reason("rest", {"kind": SWIM_PACE, "more": 0.1})) == \
        "You rested more at the wall than then. That is taken out."
    assert reason_en(Reason("repeat", {"kind": SWIM_PACE, "more": -0.5})) == \
        "You swam shorter stretches without a rest than then. That is taken out."
    assert all(why_not_en(code).endswith(".") for code in WHY_NOT)
    values = {"family": "swim", "days": 90.0, "now": 9.0, "then": 14.0, "more": 1.0, "weeks": 1.0,
              "newer": 0.0, "group": None,
              "swims": 1.0, "kind": SWIM_PACE, "output": 1.0, "heart_rate": None, "minutes": 9.0,
              "apart": 1.0, "stroke": "freestyle"}
    told_all = [reason_en(Reason(code, dict(values))) for code in REASON_CODES]
    assert all(sentence.endswith(".") and sentence[0] in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
               for sentence in told_all)
    assert len(set(told_all)) == len(REASON_CODES)
    assert "Your last swim was 1 week ago. This is how you were then." in told_all
    told = {too_few_en(family, TooFew(40, 3, why)) for family in FOLLOWED for why in (None, *REASONS)}
    assert all(one.endswith("within 90 days.") and "  " not in one for one in told)


@pytest.mark.parametrize(("verdict", "change", "kind", "told"), [
    ("faster", 6.0, SWIM_PACE, "Faster than a year ago."),
    ("same", 1.0, SWIM_PACE, "About the same pace as a year ago."),
    ("same", 1.0, RIDE_POWER_HR, "About the same as a year ago."),
    ("worse", -6.0, RIDE_POWER_HR, "Worse than a year ago."),
    ("cant_say", 1.0, RIDE_POWER_HR, "Can't tell if you are better than a year ago."),
    ("cant_say", 1.0, SWIM_PACE, "Can't tell if you are faster than a year ago."),
    ("cant_say", None, RIDE_POWER_HR, "No comparison with a year ago."),
])
def test_the_answer_in_a_few_words(verdict: str, change: float | None, kind: str, told: str) -> None:
    low, high = (None, None) if change is None else (change - 1, change + 1)
    why = "few_then" if verdict == "cant_say" else None
    assert verdict_en(Comparison(AGAINST_YEAR, verdict, why, change, low, high, 3, 3, kind, ())) == told


def test_a_range_must_hold_its_own_middle() -> None:
    with pytest.raises(EngineError):
        Comparison(AGAINST_YEAR, "same", None, 5.0, -1.0, 1.0, 3, 3, SWIM_PACE, ())
    with pytest.raises(EngineError):
        LevelPoint(on(1), 1.0, None, 2.0, 3)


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
    lambda: AnswerSettings(segment=10, segment_step=20), lambda: AnswerSettings(questions=("a_decade",)),
    lambda: AnswerSettings(maybe=(AGAINST_YEAR,)), lambda: AnswerSettings(back_days=(120.0, 56.0)),
    lambda: ModelSettings(level_sizes=()),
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


def test_markers_of_two_settings_are_refused() -> None:
    """After an update of the markers' numbers, old and new ones side by side would look like a change."""
    markers = history(flat, EVERY_4)
    with pytest.raises(EngineError):
        follow([*markers[:-1], replace(markers[-1], settings_version="another")])


def test_the_foretelling_of_one_workout_is_the_plain_formula() -> None:
    """Two workouts, one size, one scatter: the second one's foretelling worked out by hand from the first."""
    s = ModelSettings(level_sizes=(0.05,), kinds={k: replace(v, scatter=(0.03,), conditions={})
                                                  for k, v in ModelSettings().kinds.items()})
    numbers = s.kinds[RUN_HR]
    seen = seen_of([0.0, 30.0], [-3.30, -3.35], [1.0, 1.0], [{}, {}], [A_WATCH, A_WATCH], [0.0, 0.0], numbers)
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


def test_the_fine_line_goes_through_the_points_of_the_years_after_a_pause() -> None:
    """The chart draws ``line``, the answer tells ``years``: one zero for both, also when the last workouts
    are weeks ago. A day after that zero has no level."""
    followed = follow(history(lambda d: 0.05 * d / 365.25, EVERY_4))
    last = EVERY_4[-1]
    for pause in (0.5, 60.0, 100.0, 200.0):
        level = followed.years("run", on(last + pause))
        assert level is not None
        line = followed.line("run", on(last + pause), [p.day for p in level.points], as_years=True)
        for fine, year in zip(line, level.points, strict=True):
            assert (fine.day, fine.sessions) == (year.day, year.sessions)
            assert fine.change == pytest.approx(year.change, abs=1e-3)
            assert fine.high == pytest.approx(year.high, abs=1e-3)
        if pause > 90.0:
            assert followed.line("run", on(last + pause), [on(last + 80.0)],
                                 as_years=True)[0].change is None
