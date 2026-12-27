"""Am I getting better? Each sport against 90 days ago and a year ago, with a range and reasons.

- ``markers_of(activity)``: what one workout says (output per heart beat on its steady stretches). Stored per
  workout (``ActivityMarkers.to_dict()``).
- ``follow(markers)``: an athlete's stored markers, ready to answer: ``.answer(family, day)``, ``.line(...)``.
- ``backtest(markers)``: would the answers have been right on this athlete's own past? No value in it.

``settings.py`` holds the kinds and the numbers of the markers, ``model.py`` the level over time."""

from trailden_engine.progress.answer import (
    AGAINST,
    FOLLOWED,
    REASON_CODES,
    VERDICTS,
    WHY_NOT,
    AnswerSettings,
    Comparison,
    Followed,
    Reason,
    SportAnswer,
    follow,
    reason_en,
    why_not_en,
)
from trailden_engine.progress.backtest import DOUBTS, AskCheck, BacktestReport, SportCheck, backtest
from trailden_engine.progress.markers import REASONS, ActivityMarkers, Marker, markers_of, sensor_key
from trailden_engine.progress.model import KindNumbers, ModelSettings
from trailden_engine.progress.settings import EFFORT_KNOWN, KIND_FAMILY, KINDS, MarkerSettings, TileRule

__all__ = [
    "AGAINST", "DOUBTS", "EFFORT_KNOWN", "FOLLOWED", "KINDS", "KIND_FAMILY", "REASONS", "REASON_CODES",
    "VERDICTS", "WHY_NOT", "ActivityMarkers", "AnswerSettings", "AskCheck", "BacktestReport", "Comparison",
    "Followed", "KindNumbers", "Marker", "MarkerSettings", "ModelSettings", "Reason", "SportAnswer",
    "SportCheck", "TileRule", "backtest", "follow", "markers_of", "reason_en", "sensor_key", "why_not_en",
]
