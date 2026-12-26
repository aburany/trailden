"""Training load per sport, on one scale, and the thresholds it needs, found from the activities themselves.

The steps (see the README, "Load and thresholds"):

    prepared = prepare_activity(activity)             # cleaned heart rate, speed, grade-adjusted speed
    curves = curves_of(prepared)                      # mean-maximal curves (also the threshold inputs)
    history = build_history(entries)                  # the thresholds the athlete set, each with a valid_from
    load = compute_load(prepared, thresholds_at(history, prepared.start), settings, policy, rpe=...)

``load_for_activity(activity, history, ...)`` does the first and last steps in one call.

A workout without a recording (entered by hand) has no samples: ``load_from_duration(start, family, seconds,
rpe=...)`` gives its load from its rating (as strength's) or, without one, from its time alone.

The thresholds change only when the athlete says so. What the activities say is offered as suggestions:

    open_now = suggest(all_curves, history, as_of, home=home, resting=readings)  # one per value at most
    steps = suggest_history(all_curves, history, home=home, resting=readings)    # at an import: the past
    history = accept(history, *chosen)                          # only now does a load change

``readings`` are the resting heart rates his watch wrote into his files (``resting.py``): what the suggestion
for that one value is made from. ``home`` is the athlete's home time zone: a week starts on Monday at 00:00
there, and a workout belongs to the week of its local day (``trailden_engine.days``).
"""

from trailden_engine.load.codes import (
    CASCADE,
    DERIVED_HR_GROUPS,
    ESTIMATED_HR_GROUPS,
    FAMILIES,
    HR_GROUPS,
    CleaningRule,
    Confidence,
    Method,
    Reason,
    cascade_for,
    hr_group,
)
from trailden_engine.load.curves import (
    CHANNEL_GAS,
    CHANNEL_HR,
    CHANNEL_POWER,
    CHANNEL_SWIM,
    DURATIONS_S,
    ActivityCurves,
    CurvePoint,
    MeanMaximalCurve,
    curves_of,
    fill_short_holes,
    mean_maximal,
)
from trailden_engine.load.estimates import Estimate, Evidence, estimate_thresholds, fit_critical_speed
from trailden_engine.load.grade import (
    MAX_CLIMB_SPEED_MPS,
    MAX_VERTICAL_SPEED_MPS,
    PLAUSIBLE_TOP_SPEED_MPS,
    checked_speed,
    cost_ratio,
    grade_adjusted_speed,
    lift_seconds,
    minetti_cost,
)
from trailden_engine.load.heart_rate import HeartRateReport, clean_heart_rate
from trailden_engine.load.points import (
    BANISTER_FEMALE,
    BANISTER_MALE,
    DEFAULT_FALLBACK_POINTS_PER_HOUR,
    ActivityLoad,
    LoadPolicy,
    LoadSettings,
    MethodCoverage,
    MethodResult,
    compute_load,
    load_for_activity,
    load_from_duration,
    method_coverage,
    normalized,
    trimp,
)
from trailden_engine.load.prepare import PreparedActivity, prepare_activity
from trailden_engine.load.resting import DayValue, WatchReading
from trailden_engine.load.suggestions import Dismissal, Suggestion, accept, suggest, suggest_history
from trailden_engine.load.thresholds import (
    ALL_KEYS,
    KEY_RESTING_HR,
    SuggestionRef,
    ThresholdEntry,
    ThresholdHistory,
    ThresholdSet,
    ThresholdSettings,
    ThresholdValue,
    build_history,
    hr_key,
    thresholds_at,
)

__all__ = [
    "ALL_KEYS", "BANISTER_FEMALE", "BANISTER_MALE", "CASCADE", "CHANNEL_GAS", "CHANNEL_HR", "CHANNEL_POWER",
    "CHANNEL_SWIM", "DEFAULT_FALLBACK_POINTS_PER_HOUR", "DERIVED_HR_GROUPS", "DURATIONS_S",
    "ESTIMATED_HR_GROUPS", "FAMILIES", "HR_GROUPS", "KEY_RESTING_HR", "MAX_CLIMB_SPEED_MPS",
    "MAX_VERTICAL_SPEED_MPS", "PLAUSIBLE_TOP_SPEED_MPS", "ActivityCurves", "ActivityLoad", "CleaningRule",
    "Confidence", "CurvePoint", "DayValue", "Dismissal", "Estimate", "Evidence", "HeartRateReport",
    "LoadPolicy", "LoadSettings", "MeanMaximalCurve", "Method", "MethodCoverage", "MethodResult",
    "PreparedActivity", "Reason", "Suggestion", "SuggestionRef", "ThresholdEntry", "ThresholdHistory",
    "ThresholdSet", "ThresholdSettings", "ThresholdValue", "WatchReading", "accept", "build_history",
    "cascade_for", "checked_speed", "clean_heart_rate", "compute_load", "cost_ratio", "curves_of",
    "estimate_thresholds", "fill_short_holes", "fit_critical_speed", "grade_adjusted_speed", "hr_group",
    "hr_key", "lift_seconds", "load_for_activity", "load_from_duration", "mean_maximal", "method_coverage",
    "minetti_cost", "normalized", "prepare_activity", "suggest", "suggest_history", "thresholds_at", "trimp",
]
