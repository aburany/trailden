"""The back-test: it trusts answers that held, says no to ones that didn't, and holds no value."""

from __future__ import annotations

import json
import math
import re
from dataclasses import replace

import pytest
from progress_helpers import history

from trailden_engine.errors import EngineError, Stage
from trailden_engine.progress.answer import AnswerSettings
from trailden_engine.progress.backtest import DOUBTS, BacktestReport, backtest
from trailden_engine.progress.markers import ActivityMarkers
from trailden_engine.progress.model import ModelSettings
from trailden_engine.progress.settings import RUN_HR, SWIM_PACE

EVERY_4 = [float(d) for d in range(0, 1000, 4)]


def test_a_calm_history_is_trusted_and_counted_right() -> None:
    markers = history(lambda _d: 0.0, EVERY_4, scatter=0.03)
    markers.append(ActivityMarkers(markers[-1].start, None, "run", "a" * 16, (), {RUN_HR: "indoor"}))
    report = backtest(markers)
    (run,) = report.sports
    assert (run.family, run.trusted, run.doubts) == ("run", True, ())
    assert run.workouts == 251
    assert run.marked == {RUN_HR: 250}
    assert run.unmarked == {"run_hr:indoor": 1}
    assert run.next_asked == 230  # all but the first twenty
    assert run.few_asked == 76  # 230 / 3
    assert 0.7 <= run.next_held / run.next_asked <= 0.95
    ninety, year = run.asks
    # Days 0 to 996: asked from day 90, and from day 365, every 14 days.
    assert (ninety.asked, year.asked) == (65, 46)
    assert sum(ninety.verdicts.values()) == ninety.asked
    assert year.verdicts.get("better", 0) + year.verdicts.get("worse", 0) == 0
    assert run.swings_a_year == 0


def test_a_real_change_is_claimed_and_the_claim_kept() -> None:
    markers = history(lambda d: 0.10 * min(max((d - 500) / 60, 0.0), 1.0), EVERY_4)
    (run,) = backtest(markers).sports
    year = run.asks[1]
    assert year.verdicts["better"] >= 5
    assert year.claims >= 5
    assert year.claims_kept == year.claims
    assert run.trusted


def test_a_model_that_is_too_sure_of_itself_is_not_trusted() -> None:
    """Told that nothing scatters, the same history falls outside its ranges: the back-test must say no."""
    model = ModelSettings()
    sure = replace(model, wobble_size=0.0, kinds={
        k: replace(v, scatter=(0.004,), habit=0.0) for k, v in model.kinds.items()}, wild=1000.0)
    markers = history(lambda _d: 0.0, EVERY_4, scatter=0.04)
    (run,) = backtest(markers, AnswerSettings(model=sure)).sports
    assert not run.trusted
    assert "next_missed" in run.doubts


def test_a_short_history_is_too_little() -> None:
    (run,) = backtest(history(lambda _d: 0.0, EVERY_4[:30])).sports
    assert not run.trusted
    assert run.doubts == ("too_little",)
    assert backtest([]).sports == ()


def test_the_report_comes_back_from_what_is_stored() -> None:
    report = backtest(history(lambda _d: 0.0, EVERY_4[:150]))
    assert BacktestReport.from_dict(json.loads(json.dumps(report.to_dict(), allow_nan=False))) == report
    told = report.to_dict()
    told["sports"][0]["doubts"] = ["his heart rate is 150"]
    with pytest.raises(EngineError) as caught:
        BacktestReport.from_dict(told)
    assert caught.value.stage is Stage.PROGRESS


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
    body = "\n".join(report.lines()[1:])  # the first line is the version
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
    assert floats(report.to_dict()) == [report.sports[0].swings_a_year]
    assert set(report.sports[0].doubts) <= set(DOUBTS)
