"""Load in points for one activity, by every method it supports, and the choice between them.

One scale for every sport: **one hour at your threshold = 100 points.**

    points = hours x IF^2 x 100          (swimming: IF^3)
    IF     = normalised power / FTP      (cycling with power)
           = normalised grade-adjusted speed / critical speed   (running)
           = average speed / CSS         (swimming)
    heart rate: Banister TRIMP / TRIMP of one hour at threshold heart rate x 100
    strength:   minutes x RPE x 100 / (60 x RPE_at_threshold)    (session-RPE, Foster; never heart rate)
    fallback:   hours x points per hour for the sport

``hours`` counts only active seconds (a paused timer is not training). Every method an activity supports is
worked out with its own confidence and reasons. Which one is *picked* is a policy, given by the caller
(``LoadPolicy``), because mixing methods inside one sport is an open question (see the README).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.load.codes import (
    CASCADE,
    Confidence,
    Method,
    Reason,
    cascade_for,
    lowest,
)
from trailden_engine.load.prepare import PreparedActivity, prepare_activity
from trailden_engine.load.serial import (
    finite,
    guard,
    guard_from_dict,
    iso,
    opt_float,
    parse_iso,
    req_bool,
    req_float,
    req_int,
    req_str,
)
from trailden_engine.load.thresholds import (
    BASIS_ASSUMED,
    KEY_CRITICAL_SPEED,
    KEY_CSS,
    KEY_FTP,
    NOTE_BACK_DATED,
    ThresholdHistory,
    ThresholdSet,
    ThresholdValue,
    hr_key,
    thresholds_at,
)
from trailden_engine.model import Activity, FloatArray
from trailden_engine.version import ENGINE_VERSION

NP_WINDOW_S = 30  # normalised power: 30-second rolling mean (Allen & Coggan)
MIN_VALID_SECONDS = 60
MIN_COVERAGE = 0.80  # share of the active seconds that must have data for a method to be used
MISSING_NOTED_BELOW = 0.98

BANISTER_MALE = (0.64, 1.92)  # recalled, not checked
BANISTER_FEMALE = (0.86, 1.67)  # recalled, not checked

MODE_CASCADE = "cascade"
MODE_FIXED = "fixed"

# Guesses, in points per hour (an easy hour of that sport). The README says so.
DEFAULT_FALLBACK_POINTS_PER_HOUR: dict[str, float] = {
    "ride": 50.0, "run": 60.0, "swim": 50.0, "walk_hike": 30.0, "ski": 50.0, "row": 55.0,
    "other": 30.0, "multisport": 55.0, "strength": 40.0,
}


@dataclass(frozen=True)
class LoadSettings:
    """What the profile decides. Nothing here is guessed from a name."""

    trimp_a: float = BANISTER_MALE[0]
    trimp_b: float = BANISTER_MALE[1]
    rpe_at_threshold: float = 7.0  # the RPE (CR-10) that counts as "an hour at threshold": a guess
    rpe_calibrated: bool = False  # True once the guess has been checked against real data
    fallback_points_per_hour: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_FALLBACK_POINTS_PER_HOUR))

    def __post_init__(self) -> None:
        numbers = [self.trimp_a, self.trimp_b, self.rpe_at_threshold, *self.fallback_points_per_hour.values()]
        if (any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
                for v in numbers)
                or self.rpe_at_threshold > 10 or not isinstance(self.rpe_calibrated, bool)
                or "other" not in self.fallback_points_per_hour):
            raise EngineError(ErrorCode.INVALID_INPUT, Stage.POINTS)

    def rate_for(self, family: str) -> float:
        return float(self.fallback_points_per_hour.get(family, self.fallback_points_per_hour["other"]))

    def to_dict(self) -> dict[str, Any]:
        return {"trimp_a": self.trimp_a, "trimp_b": self.trimp_b, "rpe_at_threshold": self.rpe_at_threshold,
                "rpe_calibrated": self.rpe_calibrated,
                "fallback_points_per_hour": dict(sorted(self.fallback_points_per_hour.items()))}

    @staticmethod
    @guard_from_dict(Stage.POINTS)
    def from_dict(data: Mapping[str, Any]) -> LoadSettings:
        return LoadSettings(
            trimp_a=req_float(data["trimp_a"]), trimp_b=req_float(data["trimp_b"]),
            rpe_at_threshold=req_float(data["rpe_at_threshold"]),
            rpe_calibrated=req_bool(data["rpe_calibrated"]),
            fallback_points_per_hour={req_str(k): req_float(v)
                                      for k, v in data["fallback_points_per_hour"].items()})


@dataclass(frozen=True)
class LoadPolicy:
    """Which method an activity's points come from.

    ``cascade``: the first possible method in the family's fixed order (see ``codes.CASCADE``).
    ``fixed``: one named method per family for the whole history; an activity that can't use it gets the next
    possible method *after it* in the cascade and the reason ``not_the_sport_method``. A family with no entry
    in ``fixed`` is picked by the cascade."""

    mode: str = MODE_CASCADE
    fixed: dict[str, str] = field(default_factory=dict)  # family -> Method value

    def __post_init__(self) -> None:
        if self.mode not in (MODE_CASCADE, MODE_FIXED):
            raise EngineError(ErrorCode.INVALID_INPUT, Stage.POINTS)
        for family, method in self.fixed.items():
            if family not in CASCADE or method not in {m.value for m in CASCADE[family]}:
                raise EngineError(ErrorCode.INVALID_INPUT, Stage.POINTS)

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "fixed": dict(sorted(self.fixed.items()))}

    @staticmethod
    @guard_from_dict(Stage.POINTS)
    def from_dict(data: Mapping[str, Any]) -> LoadPolicy:
        return LoadPolicy(req_str(data["mode"]), {req_str(k): req_str(v) for k, v in data["fixed"].items()})


@dataclass(frozen=True)
class MethodResult:
    """One method's answer for one activity."""

    method: Method
    possible: bool
    points: float | None
    intensity_factor: float | None  # power, grade-adjusted pace and swim pace only
    seconds_used: int  # seconds with data that went into the answer
    seconds_active: int
    confidence: Confidence | None  # None when not possible
    reasons: tuple[str, ...]  # Reason values: why not possible, or why weaker
    detail: dict[str, float | None]  # the numbers behind it (normalised power, TRIMP, ...)

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method.value, "possible": bool(self.possible), "points": finite(self.points),
            "intensity_factor": finite(self.intensity_factor), "seconds_used": int(self.seconds_used),
            "seconds_active": int(self.seconds_active),
            "confidence": None if self.confidence is None else self.confidence.value,
            "reasons": list(self.reasons), "detail": {k: finite(v) for k, v in sorted(self.detail.items())},
        }

    @staticmethod
    @guard_from_dict(Stage.POINTS)
    def from_dict(data: Mapping[str, Any]) -> MethodResult:
        confidence = data["confidence"]
        return MethodResult(
            method=Method(req_str(data["method"])), possible=req_bool(data["possible"]),
            points=opt_float(data["points"]), intensity_factor=opt_float(data["intensity_factor"]),
            seconds_used=req_int(data["seconds_used"]), seconds_active=req_int(data["seconds_active"]),
            confidence=None if confidence is None else Confidence(req_str(confidence)),
            reasons=tuple(req_str(r) for r in data["reasons"]),
            detail={req_str(k): opt_float(v) for k, v in data["detail"].items()},
        )


@dataclass(frozen=True)
class ActivityLoad:
    """The load of one activity: the picked points, and every method's result."""

    start: datetime
    family: str
    picked_method: Method
    picked_points: float
    picked_confidence: Confidence
    picked_reasons: tuple[str, ...]  # the picked method's, plus not_the_sport_method
    methods: tuple[MethodResult, ...]  # every method the family supports, in cascade order
    policy_mode: str
    thresholds_valid_from: datetime | None  # the threshold set that was used (None: none was in force yet)
    seconds_active: int
    cleaning: dict[str, int]  # seconds removed or flagged by the cleaning rules, by CleaningRule value
    engine_version: str

    def method_result(self, method: Method) -> MethodResult | None:
        for m in self.methods:
            if m.method is method:
                return m
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": iso(self.start), "family": self.family, "picked_method": self.picked_method.value,
            "picked_points": finite(self.picked_points), "picked_confidence": self.picked_confidence.value,
            "picked_reasons": list(self.picked_reasons), "methods": [m.to_dict() for m in self.methods],
            "policy_mode": self.policy_mode, "thresholds_valid_from": iso(self.thresholds_valid_from),
            "seconds_active": int(self.seconds_active),
            "cleaning": {k: int(v) for k, v in sorted(self.cleaning.items())},
            "engine_version": self.engine_version,
        }

    @staticmethod
    @guard_from_dict(Stage.POINTS)
    def from_dict(data: Mapping[str, Any]) -> ActivityLoad:
        valid_from = data["thresholds_valid_from"]
        return ActivityLoad(
            start=parse_iso(data["start"], Stage.POINTS), family=req_str(data["family"]),
            picked_method=Method(req_str(data["picked_method"])),
            picked_points=req_float(data["picked_points"]),
            picked_confidence=Confidence(req_str(data["picked_confidence"])),
            picked_reasons=tuple(req_str(r) for r in data["picked_reasons"]),
            methods=tuple(MethodResult.from_dict(m) for m in data["methods"]),
            policy_mode=req_str(data["policy_mode"]),
            thresholds_valid_from=None if valid_from is None else parse_iso(valid_from, Stage.POINTS),
            seconds_active=req_int(data["seconds_active"]),
            cleaning={req_str(k): req_int(v) for k, v in data["cleaning"].items()},
            engine_version=req_str(data["engine_version"]),
        )


# ---------------------------------------------------------------- the maths


@guard(Stage.POINTS)
def normalized(values: FloatArray, window_s: int = NP_WINDOW_S) -> float | None:
    """Normalised value: 30-second rolling mean, mean of the 4th powers, 4th root (Allen & Coggan).

    ``values`` are the valid active seconds in order, paused seconds already left out. Only full windows
    count. Returns None for fewer than ``window_s`` values."""
    if values.shape[0] < window_s:
        return None
    cs = np.concatenate(([0.0], np.cumsum(values, dtype=np.float64)))
    rolling = (cs[window_s:] - cs[:-window_s]) / window_s
    return float(np.mean(rolling**4) ** 0.25)


@guard(Stage.POINTS)
def trimp_per_minute(hrr: FloatArray | float, a: float, b: float) -> FloatArray:
    """Banister: HRr x a x e^(b x HRr), per minute at that heart-rate reserve."""
    x = np.asarray(hrr, dtype=np.float64)
    out: FloatArray = x * a * np.exp(b * x)
    return out


@guard(Stage.POINTS)
def trimp(heart_rate: FloatArray, rest: float, maximum: float, a: float, b: float) -> float:
    """TRIMP of valid 1 Hz heart-rate seconds: each second adds (1/60) x HRr x a x e^(b x HRr), with
    HRr = (HR - rest) / (max - rest) clamped to 0..1."""
    if not maximum > rest:
        raise EngineError(ErrorCode.INVALID_INPUT, Stage.POINTS)
    hrr = np.clip((heart_rate - rest) / (maximum - rest), 0.0, 1.0)
    return float(trimp_per_minute(hrr, a, b).sum() / 60.0)


def points_from_intensity(hours: float, intensity_factor: float, exponent: int = 2) -> float:
    return hours * intensity_factor**exponent * 100.0


# ---------------------------------------------------------------- the methods


def _unique(reasons: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(reasons))


def _impossible(method: Method, active: int, reasons: Sequence[str], used: int = 0) -> MethodResult:
    return MethodResult(method, False, None, None, used, active, None, _unique(reasons), {})


def _threshold_reasons(values: Sequence[ThresholdValue], start: datetime) -> list[str]:
    """``thresholds_back_dated`` only when the activity started before the value was estimated: a value that
    was dated back stays in force for months, and later activities did not need dating back."""
    reasons: list[str] = []
    if any(v.confidence is Confidence.LOW and v.basis != BASIS_ASSUMED for v in values):
        reasons.append(Reason.THRESHOLD_LOW_CONFIDENCE.value)
    if any(NOTE_BACK_DATED in v.notes and v.window_to is not None and start < v.window_to for v in values):
        reasons.append(Reason.THRESHOLDS_BACK_DATED.value)
    return reasons


def _valid(series: FloatArray, prepared: PreparedActivity) -> FloatArray:
    values: FloatArray = series[prepared.active & np.isfinite(series)]
    return values


def _enough(valid: int, active: int) -> bool:
    return valid >= MIN_VALID_SECONDS and valid >= MIN_COVERAGE * active


def _intensity_method(
    method: Method, prepared: PreparedActivity, series: FloatArray | None, threshold: ThresholdValue | None,
    *, no_data: Reason, exponent: int, mean_only: bool, data_confidence: Confidence,
    data_reasons: Sequence[str],
) -> MethodResult:
    active = prepared.seconds_active
    reasons: list[str] = []
    if series is None:
        reasons.append(no_data.value)
    if threshold is None:
        reasons.append(Reason.MISSING_THRESHOLD.value)
    if series is None or threshold is None:
        return _impossible(method, active, reasons)
    values = _valid(series, prepared)
    used = int(values.shape[0])
    if not _enough(used, active) or (not mean_only and used < NP_WINDOW_S):
        return _impossible(method, active, [Reason.TOO_FEW_VALID_SECONDS.value], used)
    level = float(values.mean()) if mean_only else normalized(values)
    if level is None or threshold.value <= 0:
        return _impossible(method, active, [Reason.TOO_FEW_VALID_SECONDS.value], used)
    factor = level / threshold.value
    points = points_from_intensity(active / 3600.0, factor, exponent)
    reasons = [*data_reasons, *_threshold_reasons([threshold], prepared.start)]
    if used < MISSING_NOTED_BELOW * active:
        reasons.append(Reason.SOME_SECONDS_MISSING.value)
    return MethodResult(
        method, True, points, factor, used, active, lowest(data_confidence, threshold.confidence),
        _unique(reasons), {"average": float(values.mean()), "normalized" if not mean_only else "mean": level})


def _power_method(prepared: PreparedActivity, th: ThresholdSet) -> MethodResult:
    return _intensity_method(
        Method.POWER, prepared, prepared.power, th.get(KEY_FTP), no_data=Reason.NO_POWER_DATA, exponent=2,
        mean_only=False, data_confidence=Confidence.HIGH, data_reasons=())


def _gap_method(prepared: PreparedActivity, th: ThresholdSet) -> MethodResult:
    reasons: list[str] = []
    confidence = Confidence.HIGH
    if prepared.grade_source == "flat_indoor":
        reasons.append(Reason.INDOOR_GRADE_FLAT.value)
        confidence = Confidence.MEDIUM
    elif prepared.grade_source == "flat_no_altitude":
        reasons.append(Reason.GRADE_ASSUMED_FLAT.value)
        confidence = Confidence.LOW
    elif prepared.altitude_from_gpx:
        reasons.append(Reason.GPX_ALTITUDE.value)
        confidence = Confidence.LOW
    return _intensity_method(
        Method.GRADE_ADJUSTED_PACE, prepared, prepared.gas, th.get(KEY_CRITICAL_SPEED),
        no_data=Reason.NO_SPEED_DATA, exponent=2, mean_only=False, data_confidence=confidence,
        data_reasons=reasons)


def _swim_method(prepared: PreparedActivity, th: ThresholdSet) -> MethodResult:
    return _intensity_method(
        Method.SWIM_PACE, prepared, prepared.speed, th.get(KEY_CSS), no_data=Reason.NO_SPEED_DATA, exponent=3,
        mean_only=True, data_confidence=Confidence.HIGH, data_reasons=())


def _heart_rate_method(prepared: PreparedActivity, th: ThresholdSet, settings: LoadSettings) -> MethodResult:
    active = prepared.seconds_active
    group = prepared.hr_group
    thr, top, rest = (th.get(hr_key(group, kind)) for kind in ("threshold_hr", "max_hr", "resting_hr"))
    reasons: list[str] = []
    if prepared.hr is None:
        reasons.append(Reason.NO_HEART_RATE_DATA.value)
    if thr is None or top is None or rest is None:
        reasons.append(Reason.MISSING_THRESHOLD.value)
    if prepared.hr is None or thr is None or top is None or rest is None:
        return _impossible(Method.HEART_RATE, active, reasons)
    if not 0 < rest.value < thr.value < top.value:
        return _impossible(Method.HEART_RATE, active, [Reason.INVALID_THRESHOLD.value])
    values = _valid(prepared.hr, prepared)
    used = int(values.shape[0])
    if not _enough(used, active):
        return _impossible(Method.HEART_RATE, active, [Reason.TOO_FEW_VALID_SECONDS.value], used)
    a, b = settings.trimp_a, settings.trimp_b
    # Seconds without heart rate are taken to be like the others, so they count in the active time.
    total = trimp(values, rest.value, top.value, a, b) * (active / used)
    threshold_hr = (thr.value - rest.value) / (top.value - rest.value)
    one_hour = 60.0 * float(trimp_per_minute(threshold_hr, a, b))
    confidence = lowest(Confidence.HIGH, thr.confidence, top.confidence, rest.confidence)
    reasons = _threshold_reasons([thr, top], prepared.start)
    if rest.basis == BASIS_ASSUMED:
        reasons.append(Reason.ASSUMED_RESTING_HR.value)
    if prepared.cadence_lock:
        reasons.append(Reason.CADENCE_LOCK.value)
        confidence = Confidence.LOW
    if used < MISSING_NOTED_BELOW * active:
        reasons.append(Reason.SOME_SECONDS_MISSING.value)
    return MethodResult(
        Method.HEART_RATE, True, total / one_hour * 100.0, None, used, active, confidence, _unique(reasons),
        {"trimp": total, "trimp_threshold_hour": one_hour, "average_hr": float(values.mean())})


def _rpe_method(prepared: PreparedActivity, settings: LoadSettings, rpe: float | None) -> MethodResult:
    active = prepared.seconds_active
    if rpe is None or isinstance(rpe, bool):
        return _impossible(Method.RPE, active, [Reason.NO_RPE.value])
    if not math.isfinite(rpe) or not 0 < rpe <= 10:
        return _impossible(Method.RPE, active, [Reason.RPE_OUT_OF_RANGE.value])
    minutes = active / 60.0
    points = minutes * rpe * 100.0 / (60.0 * settings.rpe_at_threshold)
    confidence = Confidence.MEDIUM if settings.rpe_calibrated else Confidence.LOW
    reasons = [] if settings.rpe_calibrated else [Reason.RPE_CALIBRATION_GUESS.value]
    return MethodResult(Method.RPE, True, points, None, active, active, confidence, tuple(reasons),
                        {"minutes": minutes, "rpe": float(rpe)})


def _fallback_method(prepared: PreparedActivity, settings: LoadSettings) -> MethodResult:
    active = prepared.seconds_active
    rate = settings.rate_for(prepared.family)
    return MethodResult(
        Method.FALLBACK, True, active / 3600.0 * rate, None, active, active, Confidence.LOW,
        (Reason.FALLBACK_DEFAULT_RATE.value,), {"points_per_hour": rate})


# ---------------------------------------------------------------- the choice


def _pick(family: str, results: Mapping[Method, MethodResult], policy: LoadPolicy) -> tuple[Method, bool]:
    """The picked method, and whether it is not the sport's fixed method."""
    order = cascade_for(family)
    start = 0
    wanted = policy.fixed.get(family) if policy.mode == MODE_FIXED else None
    if wanted is not None:
        fixed = Method(wanted)
        if results[fixed].possible:
            return fixed, False
        start = order.index(fixed) + 1  # on: the next methods after the fixed one, in cascade order
    for method in order[start:]:
        if results[method].possible:
            return method, wanted is not None
    return Method.FALLBACK, wanted is not None  # unreachable: the fallback is always possible


def compute_load(
    prepared: PreparedActivity,
    thresholds: ThresholdSet,
    settings: LoadSettings | None = None,
    policy: LoadPolicy | None = None,
    *,
    rpe: float | None = None,
) -> ActivityLoad:
    """Every supported method's points for one prepared activity, and the picked one."""
    return _compute(prepared, thresholds, settings or LoadSettings(), policy or LoadPolicy(), rpe)


@guard(Stage.POINTS)
def _compute(prepared: PreparedActivity, thresholds: ThresholdSet, settings: LoadSettings,
             policy: LoadPolicy, rpe: float | None) -> ActivityLoad:
    family = prepared.family
    builders = {
        Method.POWER: lambda: _power_method(prepared, thresholds),
        Method.GRADE_ADJUSTED_PACE: lambda: _gap_method(prepared, thresholds),
        Method.SWIM_PACE: lambda: _swim_method(prepared, thresholds),
        Method.HEART_RATE: lambda: _heart_rate_method(prepared, thresholds, settings),
        Method.RPE: lambda: _rpe_method(prepared, settings, rpe),
        Method.FALLBACK: lambda: _fallback_method(prepared, settings),
    }
    order = cascade_for(family)
    results = {method: builders[method]() for method in order}
    picked, not_sport_method = _pick(family, results, policy)
    chosen = results[picked]
    reasons = list(chosen.reasons)
    if not_sport_method:
        reasons.append(Reason.NOT_THE_SPORT_METHOD.value)
    return ActivityLoad(
        start=prepared.start, family=family, picked_method=picked,
        picked_points=chosen.points if chosen.points is not None else 0.0,  # a possible method has points
        picked_confidence=chosen.confidence or Confidence.LOW, picked_reasons=_unique(reasons),
        methods=tuple(results[m] for m in order), policy_mode=policy.mode,
        thresholds_valid_from=thresholds.valid_from, seconds_active=prepared.seconds_active,
        cleaning=dict(prepared.counts), engine_version=ENGINE_VERSION,
    )


@guard(Stage.POINTS)
def load_for_activity(
    activity: Activity,
    history: ThresholdHistory,
    settings: LoadSettings | None = None,
    policy: LoadPolicy | None = None,
    *,
    rpe: float | None = None,
) -> ActivityLoad:
    """Prepare an activity, look up the thresholds valid at its start, and work out its load."""
    prepared = prepare_activity(activity)
    return compute_load(prepared, thresholds_at(history, prepared.start), settings, policy, rpe=rpe)


@dataclass(frozen=True)
class MethodCoverage:
    """For one family: how many of its activities each method could be worked out for, and how many
    each method was picked for. ``possible`` is what a `fixed` policy on that method would cover."""

    family: str
    activities: int
    possible: dict[str, int]
    picked: dict[str, int]
    not_the_sport_method: int

    def to_dict(self) -> dict[str, Any]:
        return {"family": self.family, "activities": int(self.activities),
                "possible": dict(sorted(self.possible.items())), "picked": dict(sorted(self.picked.items())),
                "not_the_sport_method": int(self.not_the_sport_method)}

    @staticmethod
    @guard_from_dict(Stage.POINTS)
    def from_dict(data: Mapping[str, Any]) -> MethodCoverage:
        return MethodCoverage(
            req_str(data["family"]), req_int(data["activities"]),
            {req_str(k): req_int(v) for k, v in data["possible"].items()},
            {req_str(k): req_int(v) for k, v in data["picked"].items()},
            req_int(data["not_the_sport_method"]))


@guard(Stage.POINTS)
def method_coverage(results: Sequence[ActivityLoad], family: str) -> MethodCoverage:
    """Count, over the given results of one family, how many activities each method covers."""
    mine = [r for r in results if r.family == family]
    possible: Counter[str] = Counter({m.value: 0 for m in cascade_for(family)})
    picked: Counter[str] = Counter({m.value: 0 for m in cascade_for(family)})
    flagged = 0
    for result in mine:
        for m in result.methods:
            if m.possible:
                possible[m.method.value] += 1
        picked[result.picked_method.value] += 1
        flagged += Reason.NOT_THE_SPORT_METHOD.value in result.picked_reasons
    return MethodCoverage(family, len(mine), {k: int(v) for k, v in possible.items()},
                          {k: int(v) for k, v in picked.items()}, int(flagged))
