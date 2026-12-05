"""Training load per sport, on one scale, and the thresholds it needs, found from the activities themselves.

The steps (see the README, "Load and thresholds"):

    prepared = prepare_activity(activity)             # cleaned heart rate, speed, grade-adjusted speed
    curves = curves_of(prepared)                      # mean-maximal curves (also the threshold inputs)
    history = build_history(all_curves, manual)       # thresholds over time, with valid_from
    load = compute_load(prepared, thresholds_at(history, prepared.start), settings, policy, rpe=...)

``load_for_activity(activity, history, ...)`` does the first and last steps in one call.
"""

from trailden_engine.load.codes import (
    CASCADE,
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
    mean_maximal,
)
from trailden_engine.load.grade import cost_ratio, grade_adjusted_speed, minetti_cost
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
    method_coverage,
    normalized,
    trimp,
)
from trailden_engine.load.prepare import PreparedActivity, prepare_activity
from trailden_engine.load.thresholds import (
    ALL_KEYS,
    ManualEntry,
    ManualThresholds,
    ThresholdHistory,
    ThresholdSet,
    ThresholdSettings,
    ThresholdValue,
    build_history,
    estimate_thresholds,
    fit_critical_speed,
    hr_key,
    thresholds_at,
)

__all__ = [
    "ALL_KEYS", "BANISTER_FEMALE", "BANISTER_MALE", "CASCADE", "CHANNEL_GAS", "CHANNEL_HR", "CHANNEL_POWER",
    "CHANNEL_SWIM", "DEFAULT_FALLBACK_POINTS_PER_HOUR", "DURATIONS_S", "FAMILIES", "HR_GROUPS",
    "ActivityCurves", "ActivityLoad", "CleaningRule", "Confidence", "CurvePoint", "HeartRateReport",
    "LoadPolicy", "LoadSettings", "ManualEntry", "ManualThresholds", "MeanMaximalCurve", "Method",
    "MethodCoverage", "MethodResult", "PreparedActivity", "Reason", "ThresholdHistory", "ThresholdSet",
    "ThresholdSettings", "ThresholdValue", "build_history", "cascade_for", "clean_heart_rate", "compute_load",
    "cost_ratio", "curves_of", "estimate_thresholds", "fit_critical_speed", "grade_adjusted_speed",
    "hr_group", "hr_key", "load_for_activity", "mean_maximal", "method_coverage", "minetti_cost",
    "normalized", "prepare_activity", "thresholds_at", "trimp",
]
