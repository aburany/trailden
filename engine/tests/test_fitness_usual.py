"""The usual level of a sport's form: the three candidate rules of ``trailden_engine.fitness.usual``.

The expected numbers are in ``usual_known_answers.json``: worked out by a scratch script in plain Python that
imports nothing from the engine (the model written out again from its definition, the slow fatigue by its
own recursion). The seasons are constant daily loads (``usual_helpers``), so the levels can be read off:

    a run of 50 and a ride of 50 every day: run fitness 50 + 0.25 x 50 = 62.5, fatigue 50 + 0.6 x 50 = 80,
    form 100 x (1 - 80 / 62.5) = -28 %

A form is settled from day 126 on, and on that day fitness still reads 4.8 % low (0.976^126), so the form of
day 126 is -34.5 %, not -28 %: the model's own start, which no rule hides.
"""

from __future__ import annotations

import json
from datetime import UTC
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fitness_helpers import day, ten_years
from test_fitness_rows import FORBIDDEN
from usual_helpers import DAYS, WHAT, records_of, run_of, season

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.fitness import (
    FORM_TODAY,
    GAIN_EXPONENTIAL,
    KEY_FITNESS,
    KEY_FORM,
    REASON_NOT_ENOUGH_FITNESS,
    SCOPE_ALL,
    FitnessRun,
    FitnessSettings,
    MetricRow,
    continue_model,
    daily_load,
    rows_of,
    run_model,
)
from trailden_engine.fitness.usual import (
    REASON_NOT_ENOUGH_LOAD,
    REASON_NOT_SETTLED,
    REASON_TOO_FEW_DAYS,
    RULE_RECENT,
    RULE_SLOW,
    RULE_STEADY_MIX,
    RULES,
    SportSeries,
    UsualLine,
    days_before,
    inputs_of_loads,
    series_of_rows,
    series_of_run,
    slow_fatigue,
    steady_form,
    usual_level,
    usual_recent,
    usual_slow,
    usual_steady_mix,
)

KNOWN: dict[str, dict[str, dict[str, list[list[Any]]]]] = json.loads(
    (Path(__file__).parent / "usual_known_answers.json").read_text(encoding="utf-8"))
TIGHT = 1e-9  # percent points: the scratch script adds in another order than the engine
RUN, RIDE = "sport:run", "sport:ride"


def lines_of(run: FitnessRun, scope: str) -> dict[str, UsualLine]:
    series = series_of_run(run, scope)
    return {RULE_RECENT: usual_recent(series), RULE_STEADY_MIX: usual_steady_mix(series),
            RULE_SLOW: usual_slow(series)}


def level(line: UsualLine, index: int) -> float:
    value = line.value(day(index))
    assert value is not None, line.reason(day(index))
    return value


def form_of(run: FitnessRun, scope: str, index: int) -> float:
    value = run.value(day(index), scope, KEY_FORM)
    assert value is not None
    return value


def same_series(a: SportSeries, b: SportSeries) -> bool:
    return (a.scope == b.scope and a.first_day == b.first_day and a.history_first_day == b.history_first_day
            and all(np.array_equal(x, y, equal_nan=True) for x, y in (
                (a.form, b.form), (a.form_fitness, b.form_fitness),
                (a.form_all_fitness, b.form_all_fitness),
                (a.form_strength_fitness, b.form_strength_fitness),
                (a.fitness_input, b.fitness_input), (a.fatigue_input, b.fatigue_input))))


# ================================================================ the known answers


@pytest.mark.parametrize("name", sorted(KNOWN))
def test_every_pinned_day_of_every_season_is_the_scratch_scripts_number(name: str) -> None:
    assert name in WHAT
    run = run_of(name)
    assert {scope for scope in run.scopes if scope != SCOPE_ALL} == set(KNOWN[name])
    for scope, expected in KNOWN[name].items():
        lines = lines_of(run, scope)
        for index, want in expected["form"]:
            got = run.value(day(index), scope, KEY_FORM)
            assert (got is None) == (want is None), (scope, index)
            if want is not None:
                assert got == pytest.approx(want, abs=TIGHT), (scope, index)
        for rule in RULES:
            for index, want in expected[rule]:
                value, reason = lines[rule].value(day(index)), lines[rule].reason(day(index))
                assert (value is None) != (reason is None)
                if isinstance(want, str):
                    assert reason == want, (scope, rule, index, value)
                else:
                    assert value == pytest.approx(want, abs=TIGHT), (scope, rule, index, reason)


def test_steady_run_and_ride_every_rule_reads_minus_28_and_form_minus_usual_is_0() -> None:
    run = run_of("steady_long")  # 1500 days: the start has faded out of every number
    for scope in (RUN, RIDE):
        lines = lines_of(run, scope)
        form = form_of(run, scope, 1499)
        assert form == pytest.approx(-28.0, abs=TIGHT)
        for rule in RULES:
            assert level(lines[rule], 1499) == pytest.approx(-28.0, abs=TIGHT)
            assert form - level(lines[rule], 1499) == pytest.approx(0.0, abs=TIGHT)
    # After one year the start is still in it: fitness reads 0.02 % low on day 400.
    year = run_of("steady_run_ride")
    lines = lines_of(year, RUN)
    assert form_of(year, RUN, 400) == pytest.approx(-28.0083, abs=1e-4)
    assert level(lines[RULE_RECENT], 400) == pytest.approx(-28.0244, abs=1e-4)
    # The two levels made from the mix read -28 from the first settled day on; the form of that day does not.
    assert form_of(year, RUN, 126) == pytest.approx(-34.4556, abs=1e-4)
    for index in range(126, DAYS):
        assert level(lines[RULE_STEADY_MIX], index) == pytest.approx(-28.0, abs=TIGHT)
        assert level(lines[RULE_SLOW], index) == pytest.approx(-28.0, abs=TIGHT)


def test_one_sport_alone_has_a_usual_level_of_0() -> None:
    run = run_of("run_alone")
    lines = lines_of(run, RUN)
    for index in range(126, DAYS):
        assert level(lines[RULE_STEADY_MIX], index) == 0.0
        assert level(lines[RULE_SLOW], index) == pytest.approx(0.0, abs=TIGHT)
    assert form_of(run, RUN, 419) == pytest.approx(-0.0041, abs=1e-4)  # the start, fading
    assert level(lines[RULE_RECENT], 419) == pytest.approx(-0.0120, abs=1e-4)


def test_a_taper_lifts_the_form_and_leaves_the_levels_of_the_mix_where_they_are() -> None:
    run = run_of("taper")  # days 300 to 313 at half
    lines = lines_of(run, RUN)
    assert form_of(run, RUN, 300) == pytest.approx(-28.0929, abs=1e-4)  # made from day 299: not yet
    assert form_of(run, RUN, 314) == pytest.approx(16.6247, abs=1e-4)  # the freshest day
    assert form_of(run, RUN, 345) == pytest.approx(-36.8399, abs=1e-4)  # back at full load: below, for weeks
    for index in range(300, DAYS):  # half of both sports is the same mix
        assert level(lines[RULE_STEADY_MIX], index) == pytest.approx(-28.0, abs=TIGHT)
        assert level(lines[RULE_SLOW], index) == pytest.approx(-28.0, abs=TIGHT)
    # The median does not see two weeks (day 314: -28.19) but it takes in the weeks after them (day 419).
    assert level(lines[RULE_RECENT], 314) == pytest.approx(-28.1938, abs=1e-4)
    assert level(lines[RULE_RECENT], 419) == pytest.approx(-32.4237, abs=1e-4)


def test_a_build_block_lowers_the_form_and_leaves_the_levels_of_the_mix_where_they_are() -> None:
    run = run_of("build_block")  # days 300 to 327 at 70 + 70
    lines = lines_of(run, RUN)
    assert form_of(run, RUN, 313) == pytest.approx(-55.6375, abs=1e-4)
    assert form_of(run, RUN, 328) == pytest.approx(-49.2721, abs=1e-4)
    assert form_of(run, RUN, 345) == pytest.approx(-16.5207, abs=1e-4)  # back at 50 + 50: fresher, for weeks
    for index in range(300, DAYS):
        assert level(lines[RULE_STEADY_MIX], index) == pytest.approx(-28.0, abs=TIGHT)
        assert level(lines[RULE_SLOW], index) == pytest.approx(-28.0, abs=TIGHT)
    assert level(lines[RULE_RECENT], 328) == pytest.approx(-28.2718, abs=1e-4)
    assert level(lines[RULE_RECENT], 419) == pytest.approx(-21.4956, abs=1e-4)  # led by the weeks after


def test_a_sport_just_started_moves_each_level_at_its_own_pace() -> None:
    run = run_of("sport_started")  # a ride of 80; from day 260 a run of 30 as well
    lines = lines_of(run, RUN)
    # Before its first run the sport has a form already: a quarter of the rides is its fitness (20), 0.6 of
    # them its fatigue (48): 100 x (1 - 48 / 20) = -140 %.
    assert level(lines[RULE_STEADY_MIX], 259) == pytest.approx(-140.0, abs=TIGHT)
    assert level(lines[RULE_SLOW], 259) == pytest.approx(-140.0, abs=TIGHT)
    # Where it ends: fitness 30 + 20 = 50, fatigue 30 + 48 = 78: -56 %.
    assert form_of(run, RUN, 267) == pytest.approx(-175.3448, abs=1e-4)  # fatigue first
    assert form_of(run, RUN, 302) == pytest.approx(-99.4594, abs=1e-4)
    assert form_of(run, RUN, 419) == pytest.approx(-58.0583, abs=1e-4)
    # steady_mix: there once its 42 days are all of the new mix (day 302). slow: at the pace of fitness.
    # recent: still at the old level after six weeks.
    assert level(lines[RULE_STEADY_MIX], 302) == pytest.approx(-56.0, abs=TIGHT)
    assert level(lines[RULE_SLOW], 302) == pytest.approx(-71.5938, abs=1e-4)
    assert level(lines[RULE_RECENT], 302) == pytest.approx(-140.8065, abs=1e-4)
    assert level(lines[RULE_SLOW], 419) == pytest.approx(-56.7365, abs=1e-4)
    assert level(lines[RULE_RECENT], 419) == pytest.approx(-62.1719, abs=1e-4)
    # The rides' own level moves too: 0 before, 100 x (1 - 98 / 87.5) = -12 % with the runs.
    of_ride = lines_of(run, RIDE)
    assert level(of_ride[RULE_STEADY_MIX], 259) == 0.0
    assert level(of_ride[RULE_STEADY_MIX], 302) == pytest.approx(-12.0, abs=TIGHT)
    assert level(of_ride[RULE_SLOW], 419) == pytest.approx(-11.7622, abs=1e-4)


def test_a_sport_under_the_floor_has_no_level_and_then_too_few_days() -> None:
    run = run_of("under_floor")  # a ride of 16: run fitness 4, under the floor of 5, until the runs start
    lines = lines_of(run, RUN)
    for index in (126, 200, 259, 260, 261):
        assert run.form_reason(day(index), RUN) == REASON_NOT_ENOUGH_FITNESS
        for rule in RULES:
            assert lines[rule].value(day(index)) is None
            assert lines[rule].reason(day(index)) == REASON_NOT_ENOUGH_FITNESS
    assert form_of(run, RUN, 262) == pytest.approx(-244.0476, abs=1e-4)  # the first form: two runs in
    assert level(lines[RULE_SLOW], 262) == pytest.approx(-95.1491, abs=1e-4)
    assert level(lines[RULE_STEADY_MIX], 262) == pytest.approx(-94.8387, abs=1e-4)
    # recent needs 28 days with a settled form: days 262 to 289.
    assert [lines[RULE_RECENT].reason(day(index)) for index in (262, 288, 289)] == [
        REASON_TOO_FEW_DAYS, REASON_TOO_FEW_DAYS, None]


def test_a_return_after_a_break() -> None:
    run = run_of("return_after_break")  # days 260 to 301 nothing
    lines = lines_of(run, RUN)
    assert form_of(run, RUN, 274) == pytest.approx(79.2367, abs=1e-4)  # two weeks off: fresh
    assert form_of(run, RUN, 302) == pytest.approx(99.4557, abs=1e-4)  # fitness 22.9 left, fatigue 0.1
    assert form_of(run, RUN, 320) == pytest.approx(-104.4698, abs=1e-4)  # full load on what fitness is left
    assert form_of(run, RUN, 419) == pytest.approx(-33.0569, abs=1e-4)
    for index in range(260, DAYS):  # the mix never changed: slow stays at -28, break or not
        assert level(lines[RULE_SLOW], index) == pytest.approx(-28.0, abs=TIGHT)
    # steady_mix: the same, but with no value while its 42 days hold next to nothing (days 299 to 305).
    gone = [index for index in range(260, DAYS) if lines[RULE_STEADY_MIX].value(day(index)) is None]
    assert gone == list(range(299, 306))
    assert {lines[RULE_STEADY_MIX].reason(day(index)) for index in gone} == {REASON_NOT_ENOUGH_LOAD}
    for index in set(range(260, DAYS)) - set(gone):
        assert level(lines[RULE_STEADY_MIX], index) == pytest.approx(-28.0, abs=TIGHT)
    # recent: holds through six weeks off, then is led by the weeks of coming back.
    assert level(lines[RULE_RECENT], 302) == pytest.approx(-28.2590, abs=1e-4)
    assert level(lines[RULE_RECENT], 345) == pytest.approx(-22.4681, abs=1e-4)
    assert level(lines[RULE_RECENT], 419) == pytest.approx(-43.9912, abs=1e-4)


def test_a_changed_mix() -> None:
    run = run_of("changed_mix")  # from day 260 a run of 80 and no ride: the same fatigue, more run fitness
    lines = lines_of(run, RUN)
    assert form_of(run, RUN, 302) == pytest.approx(-8.7011, abs=1e-4)  # on its way from -28 to 0
    assert level(lines[RULE_SLOW], 302) == pytest.approx(-8.6260, abs=1e-4)  # goes with it
    assert level(lines[RULE_STEADY_MIX], 302) == 0.0  # there already
    assert level(lines[RULE_RECENT], 302) == pytest.approx(-28.2590, abs=1e-4)  # not yet moved
    assert level(lines[RULE_RECENT], 350) == pytest.approx(-7.9421, abs=1e-4)
    assert form_of(run, RUN, 419) == pytest.approx(-0.4797, abs=1e-4)
    assert level(lines[RULE_SLOW], 419) == pytest.approx(-0.4755, abs=1e-4)


def test_strength_counts_for_every_sports_fatigue_and_for_no_other_fitness() -> None:
    run = run_of("with_strength")  # run 50 + ride 50 + strength 20
    # Run: fitness 62.5, fatigue 50 + 0.6 x (50 + 20) = 92: -47.2 %. Strength: fitness 20, fatigue
    # 20 + 0.6 x 100 = 80: -300 %.
    for scope, steady in ((RUN, -47.2), (RIDE, -47.2), ("sport:strength", -300.0)):
        lines = lines_of(run, scope)
        for index in range(126, DAYS):
            assert level(lines[RULE_STEADY_MIX], index) == pytest.approx(steady, abs=TIGHT)
            assert level(lines[RULE_SLOW], index) == pytest.approx(steady, abs=TIGHT)
        assert level(lines[RULE_RECENT], 419) == pytest.approx(steady, abs=0.05)


# ================================================================ no value, and its order


def test_the_codes_of_no_value_come_in_a_fixed_order() -> None:
    run = run_of("steady_run_ride")
    lines = lines_of(run, RUN)
    for rule in RULES:  # not settled: before day 126, whatever else is true
        assert {lines[rule].reason(day(index)) for index in range(126)} == {REASON_NOT_SETTLED}
        assert all(lines[rule].value(day(index)) is None for index in range(126))
        assert (lines[rule].scope, lines[rule].rule, lines[rule].first_day, lines[rule].days) == (
            RUN, rule, day(0), DAYS)
    # recent: the first value on the 28th settled day.
    assert [lines[RULE_RECENT].reason(day(index)) for index in (126, 152, 153)] == [
        REASON_TOO_FEW_DAYS, REASON_TOO_FEW_DAYS, None]
    assert [lines[rule].reason(day(126)) for rule in (RULE_STEADY_MIX, RULE_SLOW)] == [None, None]
    # A day of one line is asked for by its date; a day outside it is refused.
    with pytest.raises(EngineError) as refused:
        lines[RULE_SLOW].value(day(DAYS))
    assert refused.value.code is ErrorCode.INVALID_INPUT


def test_the_classic_number_has_no_usual_level_to_work_out() -> None:
    run = run_of("steady_run_ride")
    with pytest.raises(EngineError) as refused:
        series_of_run(run, SCOPE_ALL)
    assert refused.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError):
        series_of_rows(rows_of(run), SCOPE_ALL)
    # Every sport counts fully for both of its averages, so the level of its mix is 0 whatever the mix.
    assert [steady_form(100.0, 100.0), steady_form(7.5, 7.5)] == [0.0, 0.0]
    assert steady_form(62.5, 80.0) == pytest.approx(-28.0, abs=TIGHT)
    assert steady_form(4.99, 3.0) is None


# ================================================================ the slow fatigue


def direct_slow(run: FitnessRun, scope: str) -> list[float]:
    """The scope's fatigue input averaged with the fitness gain, day by day, from 0."""
    gain, value, out = run.settings.gain_of(run.settings.fitness_days), 0.0, []
    for counted in run.fatigue_input[:, run.column(scope)].tolist():
        value += (counted - value) * gain
        out.append(value)
    return out


@pytest.mark.parametrize("settings", [
    FitnessSettings(), FitnessSettings(gain=GAIN_EXPONENTIAL), FitnessSettings(cross_fitness=0.4,
                                                                               cross_fatigue=0.9)])
def test_the_slow_fatigue_follows_from_three_stored_fitness_values(settings: FitnessSettings) -> None:
    run = run_model(daily_load(ten_years(days=400), UTC, day(399)), settings)  # five sports, strength too
    everything = run.fitness[:, run.column(SCOPE_ALL)]
    strength = run.fitness[:, run.column("sport:strength")]
    for scope in run.scopes[1:]:
        family = scope.removeprefix("sport:")
        got = slow_fatigue(family, run.fitness[:, run.column(scope)], everything, strength, settings)
        assert got == pytest.approx(direct_slow(run, scope), rel=1e-11, abs=1e-11)
    # One day's numbers, as numbers.
    one = slow_fatigue("run", float(run.fitness[399, run.column(RUN)]), float(everything[399]),
                       float(strength[399]), settings)
    assert one == pytest.approx(direct_slow(run, RUN)[399], rel=1e-11)
    with pytest.raises(EngineError):  # with a cross weight of 1 a sport's own load can't be told apart
        slow_fatigue("run", 1.0, 2.0, 0.0, FitnessSettings(cross_fitness=1.0))
    assert slow_fatigue("strength", 1.0, 2.0, 1.0, FitnessSettings(cross_fitness=1.0)) == pytest.approx(1.6)


def test_form_minus_the_slow_level_is_the_form_of_equal_cross_weights_stretched() -> None:
    """With both cross weights at 0.6 a sport's form is (slow fatigue - fatigue) / slow fatigue. Form minus
    the slow level is (slow fatigue - fatigue) / fitness: the same number times slow fatigue / fitness, which
    is 1 - level / 100 (1.28 for a run of 50 and a ride of 50)."""
    equal = FitnessSettings(cross_fitness=0.6)
    checked = 0
    for name in ("taper", "build_block", "sport_started", "return_after_break", "changed_mix"):
        run, same = run_of(name), run_of(name, equal)
        for scope in run.scopes[1:]:
            line = usual_slow(series_of_run(run, scope))
            for index in range(126, DAYS):
                form, other = form_of(run, scope, index), form_of(same, scope, index)
                at = level(line, index)
                assert form - at == pytest.approx(other * (1.0 - at / 100.0), abs=TIGHT)
                assert (form - at > 0) == (other > 0) or abs(other) < TIGHT  # the same sign: the same zero
                checked += 1
    assert checked == 10 * (DAYS - 126)
    run, same = run_of("taper"), run_of("taper", equal)
    assert form_of(run, RUN, 314) - level(usual_slow(series_of_run(run, RUN)), 314) == pytest.approx(
        44.6247, abs=1e-4)
    assert form_of(same, RUN, 314) == pytest.approx(34.8631, abs=1e-4)  # x 1.28 = 44.62


# ================================================================ rows, windows, rest days


def through_json(rows: list[MetricRow]) -> list[MetricRow]:
    return [MetricRow.from_dict(json.loads(json.dumps(row.to_dict(), allow_nan=False))) for row in rows]


@pytest.mark.parametrize("settings", [FitnessSettings(), FitnessSettings(form_day=FORM_TODAY)])
def test_stored_rows_give_the_same_series_as_the_run_bit_for_bit(settings: FitnessSettings) -> None:
    for name in ("with_strength", "under_floor", "return_after_break"):
        run = run_of(name, settings)
        rows = through_json(rows_of(run))
        for scope in run.scopes[1:]:
            from_run, from_rows = series_of_run(run, scope), series_of_rows(rows, scope, settings)
            assert same_series(from_run, from_rows)
            for rule in RULES:
                assert usual_level(from_rows, rule) == usual_level(from_run, rule)
    # Rows of other settings, a missing day and a missing scope are refused.
    run = run_of("steady_run_ride")
    rows = rows_of(run)
    for broken in (
            [row for row in rows if not (row.date == day(200) and row.scope == RUN)],
            [row for row in rows if row.scope != SCOPE_ALL],
            [row for row in rows if not (row.scope == RUN and row.key == "load")],
            [*rows, next(row for row in rows if row.scope == RUN and row.key == KEY_FITNESS)]):
        with pytest.raises(EngineError) as refused:
            series_of_rows(broken, RUN)
        assert refused.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError):
        series_of_rows(rows, RUN, FitnessSettings(fatigue_days=8.0))
    with pytest.raises(EngineError):
        series_of_rows([], RUN)
    # Strength load in the days, and no strength row given: refused (the slow level needs its fitness).
    strong = rows_of(run_of("with_strength"))
    assert series_of_rows(strong, RUN).form_strength_fitness[-1] == pytest.approx(20.0, abs=1e-2)
    with pytest.raises(EngineError):
        series_of_rows([row for row in strong if row.scope != "sport:strength"], RUN)


def test_a_rule_reads_only_its_window_before_the_first_day_asked_for() -> None:
    assert [days_before(rule) for rule in RULES] == [89, 42, 0]
    assert days_before(RULE_STEADY_MIX, FitnessSettings(form_day=FORM_TODAY)) == 41
    run = run_of("return_after_break")
    rows = rows_of(run)
    whole = {rule: usual_level(series_of_run(run, RUN), rule) for rule in RULES}
    for rule in RULES:
        for first in (150, 262, 300, 330):
            cut = day(first - days_before(rule))
            late = [row for row in rows if row.date >= cut]
            part = usual_level(series_of_rows(late, RUN), rule, since=day(first))
            assert part.first_day == day(first)
            assert part.values == whole[rule].values[first:]  # the very same numbers
            assert part.reasons == whole[rule].reasons[first:]
        if days_before(rule):  # a day whose window is not all there is refused, not guessed
            short = series_of_rows([row for row in rows if row.date >= day(200)], RUN)
            assert usual_level(short, rule).first_day == day(200 + days_before(rule))
            with pytest.raises(EngineError) as refused:
                usual_level(short, rule, since=day(200 + days_before(rule) - 1))
            assert refused.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(EngineError):
        usual_level(series_of_run(run, RUN), "median")
    with pytest.raises(EngineError):
        usual_recent(series_of_run(run, RUN), min_days=0)


def test_rest_days_worked_out_from_the_last_stored_day_give_the_full_runs_levels() -> None:
    """What the web reader does: the stored rows end on the last workout's day, and the days after it are the
    stored state continued with no load. ``slow`` needs those days' rows only; the two others the stored rows
    of their window as well."""
    loads = season("steady_run_ride")
    records = records_of(loads)
    stored = run_model(daily_load(records, UTC, day(DAYS - 1)))
    full = run_model(daily_load(records, UTC, day(DAYS + 59)))  # sixty rest days: the same history, run whole
    rest = continue_model(stored.end_state, daily_load([], UTC, day(DAYS + 59), since=day(DAYS)))
    rest_rows = rows_of(rest)
    for scope in (RUN, RIDE):
        whole = {rule: usual_level(series_of_run(full, scope), rule) for rule in RULES}
        alone = usual_slow(series_of_rows(rest_rows, scope))
        assert (alone.first_day, alone.values) == (day(DAYS), whole[RULE_SLOW].values[DAYS:])
        assert alone == usual_slow(series_of_run(rest, scope))
        for rule in (RULE_RECENT, RULE_STEADY_MIX):
            cut = day(DAYS - days_before(rule))
            both = [*(row for row in rows_of(stored) if row.date >= cut), *rest_rows]
            line = usual_level(series_of_rows(both, scope), rule, since=day(DAYS))
            assert (line.values, line.reasons) == (whole[rule].values[DAYS:], whole[rule].reasons[DAYS:])
    # What the days of rest read: the form climbs, slow stays, steady_mix stays until its window is empty.
    lines = {rule: usual_level(series_of_run(full, RUN), rule) for rule in RULES}
    assert form_of(full, RUN, DAYS + 20) == pytest.approx(90.5027, abs=1e-4)
    assert level(lines[RULE_SLOW], DAYS + 59) == pytest.approx(-28.0, abs=TIGHT)
    assert level(lines[RULE_STEADY_MIX], DAYS + 38) == pytest.approx(-28.0, abs=TIGHT)
    assert lines[RULE_STEADY_MIX].reason(day(DAYS + 39)) == REASON_NOT_ENOUGH_LOAD
    assert level(lines[RULE_RECENT], DAYS + 20) == pytest.approx(-28.0093, abs=1e-4)


def test_a_days_inputs_follow_from_every_familys_own_load() -> None:
    run = run_model(daily_load(ten_years(days=60), UTC, day(59)))
    own = {scope.removeprefix("sport:"): run.load[:, run.column(scope)].copy() for scope in run.scopes[1:]}
    for scope in run.scopes[1:]:
        fitness_input, fatigue_input = inputs_of_loads(scope.removeprefix("sport:"), own)
        assert fitness_input == pytest.approx(run.fitness_input[:, run.column(scope)], rel=1e-12)
        assert fatigue_input == pytest.approx(run.fatigue_input[:, run.column(scope)], rel=1e-12)
    with pytest.raises(EngineError):
        inputs_of_loads("ski", own)


# ================================================================ nothing else moves, no word of risk


def test_the_rules_change_no_row_and_no_version() -> None:
    run = run_of("taper")
    before = [row.to_dict() for row in rows_of(run)]
    version = FitnessSettings().model_version()
    for scope in run.scopes[1:]:
        for rule in RULES:
            usual_level(series_of_run(run, scope), rule)
            usual_level(series_of_rows(rows_of(run), scope), rule)
    assert [row.to_dict() for row in rows_of(run)] == before
    assert FitnessSettings().model_version() == version == run.model_version
    assert {row.key for row in rows_of(run)} == {"load", KEY_FITNESS, "fatigue", KEY_FORM}


def test_no_name_or_code_of_the_usual_level_is_a_word_of_risk() -> None:
    import trailden_engine.fitness.usual as module

    texts = [*dir(module), *RULES, REASON_NOT_SETTLED, REASON_TOO_FEW_DAYS, REASON_NOT_ENOUGH_LOAD]
    for text in texts:
        assert not [word for word in FORBIDDEN if word in text.lower()], text
