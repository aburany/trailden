"""The back-test: whether the ranges fit, what could point at a wrong cause, and no value in either."""

from __future__ import annotations

import json
import math
import re
from dataclasses import replace
from typing import Any

import numpy as np
import pytest
from progress_helpers import A_METER, A_WATCH, B_METER, B_WATCH, history, marked, on

from trailden_engine.errors import EngineError, Stage
from trailden_engine.progress.answer import AGAINST, AnswerSettings
from trailden_engine.progress.backtest import DOUBTS, BacktestReport, backtest
from trailden_engine.progress.markers import ActivityMarkers
from trailden_engine.progress.model import ModelSettings
from trailden_engine.progress.settings import RIDE_POWER_HR, RUN_HR, SWIM_PACE

EVERY_4 = [float(d) for d in range(0, 1000, 4)]


def test_a_calm_history_fits_and_is_counted_right() -> None:
    markers = history(lambda _d: 0.0, EVERY_4, scatter=0.03)
    markers.append(ActivityMarkers(markers[-1].start, None, "run", "a" * 16, (), {RUN_HR: "indoor"}))
    report = backtest(markers)
    (run,) = report.sports
    assert (run.family, run.ranges_fit, run.doubts) == ("run", True, ())
    assert run.workouts == 251
    assert run.marked == {RUN_HR: 250}
    assert run.unmarked == {"run_hr:indoor": 1}
    assert run.next_asked == 230  # all but the first twenty
    assert run.few_asked == 76  # 230 / 3
    assert 0.7 <= run.next_held / run.next_asked <= 0.95
    asks = {a.against: a for a in run.asks}
    assert tuple(asks) == tuple(AGAINST)
    # Days 0 to 996: asked every 28 days from day 90, and from day 365.
    assert (asks["90_days"].asked, asks["a_year"].asked, asks["five_years"].asked) == (33, 23, 23)
    assert (asks["a_year"].ranged, asks["five_years"].ranged) == (23, 0)
    assert all(sum(a.verdicts.values()) == a.asked for a in run.asks)
    assert asks["a_year"].verdicts.get("better", 0) + asks["a_year"].verdicts.get("worse", 0) == 0
    assert run.causes == {"sudden_jumps": 0, "breaks": 0, "sensor_changes": 0, "sensor_not_named": 0}


def test_a_history_that_goes_up_fits_too_and_its_words_are_counted() -> None:
    markers = history(lambda d: 0.10 * min(max((d - 500) / 60, 0.0), 1.0), EVERY_4)
    (run,) = backtest(markers).sports
    year = next(a for a in run.asks if a.against == "a_year")
    assert year.verdicts["better"] >= 5
    assert run.ranges_fit
    assert 1 <= year.new_words <= 3


def test_what_can_point_at_a_wrong_cause_is_counted() -> None:
    """The ranges fit every one of these: only the counts can tell."""
    rng = np.random.default_rng(3)
    swims = [marked(d, (0.10 if d >= 600 else 0.0) + float(rng.normal(0, 0.015)), kind=SWIM_PACE,
                    pool=25.0 if d < 300 else 50.0, stroke="breaststroke" if d < 100 else "freestyle",
                    rest=0.15 if d >= 600 else 0.0) for d in EVERY_4]
    rides = [marked(d + 0.3, 1.04 + float(rng.normal(0, 0.015)), kind=RIDE_POWER_HR,
                    sensor=A_WATCH if d < 400 else B_WATCH + "?", meter=A_METER if d < 500 else B_METER)
             for d in EVERY_4 if not 700 < d < 800]
    swim, ride = backtest([*swims, *rides]).sports
    assert swim.ranges_fit
    assert swim.causes == {"pool_settings": 2, "pool_changes": 1, "pool_set_wrong": 0, "strokes": 2,
                           "stroke_changes": 1, "stroke_not_named": 0, "rest_changes": 1, "sudden_jumps": 1,
                           "breaks": 0}
    assert ride.causes == {"sudden_jumps": 0, "breaks": 1, "sensor_changes": 1, "sensor_not_named": 126,
                           "meter_changes": 1, "meter_not_named": 0}
    text = "\n".join(backtest([*swims, *rides]).lines())
    assert "It can't see a wrong cause: look at the counts." in text
    assert "trust" not in text


def test_a_model_that_is_too_sure_of_itself_does_not_fit() -> None:
    """Told that nothing scatters, the same history falls outside its ranges: the back-test must say so."""
    model = ModelSettings()
    sure = replace(model, wobble_size=0.0, kinds={
        k: replace(v, scatter=(0.004,), habit=0.0) for k, v in model.kinds.items()}, wild=1000.0)
    markers = history(lambda _d: 0.0, EVERY_4, scatter=0.04)
    (run,) = backtest(markers, AnswerSettings(model=sure)).sports
    assert not run.ranges_fit
    assert "next_missed" in run.doubts


def _two_pools(wild_then: bool) -> list[ActivityMarkers]:
    """600 days in a 50 m pool, then 600 in one of 25 m. In one of them the pace jumps every few weeks."""
    rng = np.random.default_rng(5)
    out = []
    for i, day in enumerate(float(d) for d in range(0, 1200, 4)):
        wild = (day < 600) == wild_then
        shift = 0.06 * (-1.0) ** (i // 7) if wild else 0.0
        out.append(marked(day, shift + float(rng.normal(0, 0.02)), kind=SWIM_PACE,
                          pool=50.0 if day < 600 else 25.0))
    return out


@pytest.mark.parametrize("wild_then", [True, False])
def test_the_ranges_are_checked_on_what_the_line_follows(wild_then: bool) -> None:
    """A pool he left long ago neither takes today's words away nor gives them."""
    markers = _two_pools(wild_then)
    (swim,) = backtest(markers).sports
    assert swim.followed == 150
    assert swim.next_asked == 130
    assert swim.ranges_fit is wild_then
    # Asked for a day on which he still swam in the other one, that is the one checked.
    (then,) = backtest([m for m in markers if m.start < on(590)], as_of=on(590)).sports
    assert then.ranges_fit is not wild_then


def test_a_short_history_is_too_little() -> None:
    (run,) = backtest(history(lambda _d: 0.0, EVERY_4[:30])).sports
    assert not run.ranges_fit
    assert run.doubts == ("too_little",)
    assert backtest([]).sports == ()


def test_a_workout_with_a_wrong_date_does_not_water_the_shares_down() -> None:
    """One dated 1999: the 30 years without a workout after it are not asked about."""
    markers = history(lambda _d: 0.0, EVERY_4)
    alone, with_it = (backtest(m).sports[0] for m in (markers, [marked(-11000.0, -3.38), *markers]))
    assert with_it.asks[1].asked <= alone.asks[1].asked + 27


def test_the_report_comes_back_from_what_is_stored() -> None:
    report = backtest(history(lambda _d: 0.0, EVERY_4[:150]))
    assert BacktestReport.from_dict(json.loads(json.dumps(report.to_dict(), allow_nan=False))) == report


@pytest.mark.parametrize("wrong", [
    {"doubts": ["his heart rate is 150"]}, {"ranges_fit": 1}, {"ranges_fit": "yes"}, {"next_held": 10**6},
    {"causes": {"his pace": 1}}, {"causes": {"breaks": -1}}, {"doubts": ["too_little"]},
])
def test_a_damaged_report_is_refused_with_a_code(wrong: dict[str, Any]) -> None:
    told = backtest(history(lambda _d: 0.0, EVERY_4[:150])).to_dict()
    assert told["sports"][0]["ranges_fit"] is True
    told["sports"][0].update(wrong)
    with pytest.raises(EngineError) as caught:
        BacktestReport.from_dict(told)
    assert caught.value.stage is Stage.PROGRESS


def test_the_gate_is_yes_or_no_and_never_a_number() -> None:
    (run,) = backtest(history(lambda _d: 0.0, EVERY_4[:150])).sports
    with pytest.raises(EngineError):
        replace(run, ranges_fit=1)  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", [RUN_HR, SWIM_PACE])
def test_the_report_holds_no_value_no_day_and_no_sensor(kind: str) -> None:
    """Every word of the text comes from a fixed list, and every number is a whole count or a share."""
    markers = history(lambda d: 0.05 * math.sin(d / 100), EVERY_4, kind=kind)
    report = backtest(markers)
    text = "\n".join(report.lines())
    assert "2030" not in text
    assert "2031" not in text
    assert "aaaa" not in text
    assert "beats" not in text
    assert ":0" not in text
    body = "\n".join(report.lines()[2:])  # the first line is the version, the second a fixed sentence
    assert re.fullmatch(r"[a-z0-9_ %:;,./()'NO-]*", body.replace("\n", "")), "an unexpected sign"
    numbers = re.findall(r"\d+(?:\.\d+)?", body)
    assert all("." not in n for n in numbers), "only whole counts and percents"
    assert max(int(n) for n in numbers) <= 365

    def floats(value: object) -> list[float]:
        if isinstance(value, dict):
            return [f for v in value.values() for f in floats(v)]
        if isinstance(value, (list, tuple)):
            return [f for v in value for f in floats(v)]
        return [value] if isinstance(value, float) else []
    assert floats(report.to_dict()) == []
    assert set(report.sports[0].doubts) <= set(DOUBTS)
