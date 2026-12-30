"""How has my level moved over the years, and am I better than a year ago?

- ``markers_of(activity)``: what one workout says (output per heart beat on its steady stretches; the pace of
  a swim). Stored per workout (``ActivityMarkers.to_dict()``); ``by_hand(...)`` for one without a file.
- ``follow(markers)``: an athlete's stored markers, ready to answer: ``.answer(family, day)``.
- ``backtest(markers)``: do the ranges fit this athlete's own past, and what could point at a wrong cause? No
  value in it.

``settings.py`` holds the kinds, the words and the numbers of the markers, ``model.py`` the level over time,
``pools.py`` the swims whose watch was set to another pool."""

from trailden_engine.progress.answer import (
    AGAINST,
    FOLLOWED,
    REASON_CODES,
    VERDICTS,
    WHY_NOT,
    AnswerSettings,
    Comparison,
    Followed,
    Level,
    LevelPoint,
    Reason,
    SportAnswer,
    few_checked_en,
    follow,
    reason_en,
    too_few,
    too_few_en,
    verdict_en,
    why_not_en,
)
from trailden_engine.progress.backtest import CAUSES, DOUBTS, AskCheck, BacktestReport, SportCheck, backtest
from trailden_engine.progress.markers import (
    REASONS,
    ActivityMarkers,
    Marker,
    as_e_bike,
    by_hand,
    markers_of,
    sensor_key,
)
from trailden_engine.progress.model import KindNumbers, ModelSettings
from trailden_engine.progress.settings import KIND_FAMILY, KINDS, WORDS, MarkerSettings, TileRule, WholeRule

__all__ = [
    "AGAINST", "CAUSES", "DOUBTS", "FOLLOWED", "KINDS", "KIND_FAMILY", "REASONS", "REASON_CODES", "VERDICTS",
    "WHY_NOT", "WORDS", "ActivityMarkers", "AnswerSettings", "AskCheck", "BacktestReport", "Comparison",
    "Followed", "KindNumbers", "Level", "LevelPoint", "Marker", "MarkerSettings", "ModelSettings", "Reason",
    "SportAnswer", "SportCheck", "TileRule", "WholeRule", "as_e_bike", "backtest", "by_hand",
    "few_checked_en", "follow", "markers_of", "reason_en", "sensor_key", "too_few", "too_few_en",
    "verdict_en", "why_not_en",
]
