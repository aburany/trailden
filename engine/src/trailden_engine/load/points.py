"""Load in points for one activity, by every method it supports, and the choice between them.

One scale for every sport: **one hour at your threshold = 100 points.**

    points = hours x IF^2 x 100          (swimming: IF^3)
    IF     = normalised power / FTP      (cycling with power)
           = normalised grade-adjusted speed / critical speed   (running)
           = distance / moving time / CSS   (swimming; hours = the moving time, rests at the wall left out)
    heart rate: Banister TRIMP / TRIMP of one hour at threshold heart rate x 100
    strength:   minutes x RPE x 100 / (60 x RPE_at_threshold)    (session-RPE, Foster; never heart rate)
    fallback:   hours x points per hour for the sport

``hours`` counts only training seconds: a paused timer is not training, and neither is a stretch that was cut
out because its speed was not the sport's (``implausible_speed``) or because it climbed like a lift
(``implausible_climb``). Every method an activity supports is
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
from trailden_engine.load.grade import top_speed_for
from trailden_engine.load.prepare import PreparedActivity, prepare_activity
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_aware,
    is_count_dict,
    is_float_array,
    is_number,
    is_text_tuple,
    is_whole,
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
    KEY_RESTING_HR,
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
# A level more than this many times the threshold says the threshold is wrong, not that the effort was huge.
MAX_INTENSITY_FACTOR = 10.0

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
        rates = self.fallback_points_per_hour
        expect(isinstance(rates, dict) and all(isinstance(k, str) for k in rates), Stage.POINTS)
        numbers = [self.trimp_a, self.trimp_b, self.rpe_at_threshold, *rates.values()]
        expect(all(is_number(v) and v > 0 for v in numbers) and self.rpe_at_threshold <= 10
               and isinstance(self.rpe_calibrated, bool) and "other" in rates, Stage.POINTS)

    def rate_for(self, family: str) -> float:
        expect(isinstance(family, str), Stage.POINTS)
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
        expect(isinstance(self.mode, str) and self.mode in (MODE_CASCADE, MODE_FIXED)
               and isinstance(self.fixed, dict)
               and all(isinstance(k, str) and isinstance(v, str) for k, v in self.fixed.items()),
               Stage.POINTS)
        for family, method in self.fixed.items():
            expect(family in CASCADE and method in {m.value for m in CASCADE[family]}, Stage.POINTS)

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

    def __post_init__(self) -> None:
        expect(isinstance(self.method, Method) and isinstance(self.possible, bool)
               and (self.points is None or is_number(self.points))
               and (self.intensity_factor is None or is_number(self.intensity_factor))
               and is_whole(self.seconds_used) and is_whole(self.seconds_active)
               and (self.confidence is None or isinstance(self.confidence, Confidence))
               and is_text_tuple(self.reasons) and isinstance(self.detail, dict)
               and all(isinstance(k, str) and (v is None or is_number(v)) for k, v in self.detail.items()),
               Stage.POINTS)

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

    def __post_init__(self) -> None:
        expect(is_aware(self.start) and isinstance(self.family, str)
               and isinstance(self.picked_method, Method) and is_number(self.picked_points)
               and isinstance(self.picked_confidence, Confidence) and is_text_tuple(self.picked_reasons)
               and isinstance(self.methods, tuple)
               and all(isinstance(m, MethodResult) for m in self.methods)
               and isinstance(self.policy_mode, str)
               and (self.thresholds_valid_from is None or is_aware(self.thresholds_valid_from))
               and is_whole(self.seconds_active) and is_count_dict(self.cleaning)
               and isinstance(self.engine_version, str), Stage.POINTS)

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
    expect(is_float_array(values) and is_whole(window_s) and window_s > 0, Stage.POINTS)
    if values.shape[0] < window_s:
        return None
    cs = np.concatenate(([0.0], np.cumsum(values, dtype=np.float64)))
    rolling = (cs[window_s:] - cs[:-window_s]) / window_s
    return float(np.mean(rolling**4) ** 0.25)


@guard(Stage.POINTS)
def trimp_per_minute(hrr: FloatArray | float, a: float, b: float) -> FloatArray:
    """Banister: HRr x a x e^(b x HRr), per minute at that heart-rate reserve."""
    expect((is_number(hrr) or is_float_array(hrr)) and is_number(a) and is_number(b), Stage.POINTS)
    x = np.asarray(hrr, dtype=np.float64)
    out: FloatArray = x * a * np.exp(b * x)
    return out


@guard(Stage.POINTS)
def trimp(heart_rate: FloatArray, rest: float, maximum: float, a: float, b: float) -> float:
    """TRIMP of valid 1 Hz heart-rate seconds: each second adds (1/60) x HRr x a x e^(b x HRr), with
    HRr = (HR - rest) / (max - rest) clamped to 0..1."""
    expect(is_float_array(heart_rate) and all(is_number(v) for v in (rest, maximum, a, b)), Stage.POINTS)
    if not maximum > rest:
        raise EngineError(ErrorCode.INVALID_INPUT, Stage.POINTS)
    hrr = np.clip((heart_rate - rest) / (maximum - rest), 0.0, 1.0)
    return float(trimp_per_minute(hrr, a, b).sum() / 60.0)


@guard(Stage.POINTS)
def points_from_intensity(hours: float, intensity_factor: float, exponent: int = 2) -> float:
    expect(is_number(hours) and is_number(intensity_factor) and is_whole(exponent), Stage.POINTS)
    return hours * intensity_factor**exponent * 100.0


# ---------------------------------------------------------------- the methods


def _unique(reasons: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(reasons))


def _impossible(method: Method, active: int, reasons: Sequence[str], used: int = 0) -> MethodResult:
    return MethodResult(method, False, None, None, used, active, None, _unique(reasons), {})


def _threshold_reasons(values: Sequence[ThresholdValue], start: datetime) -> list[str]:
    """``thresholds_back_dated`` only when the activity started before the suggestion was made: a value that
    was dated back stays in force for months, and later activities did not need dating back."""
    reasons: list[str] = []
    if any(v.confidence is Confidence.LOW and v.basis != BASIS_ASSUMED for v in values):
        reasons.append(Reason.THRESHOLD_LOW_CONFIDENCE.value)
    if any(NOTE_BACK_DATED in v.notes and v.made_at is not None and start < v.made_at for v in values):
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
    if not math.isfinite(factor) or factor > MAX_INTENSITY_FACTOR:
        return _impossible(method, active, [Reason.INVALID_THRESHOLD.value], used)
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


def _no_speed(prepared: PreparedActivity) -> Reason:
    """Why there is no speed: the file has none, or (indoors) it read too fast for the sport: not used."""
    return Reason.IMPLAUSIBLE_SPEED if prepared.speed_dropped else Reason.NO_SPEED_DATA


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
        no_data=_no_speed(prepared), exponent=2, mean_only=False, data_confidence=confidence,
        data_reasons=reasons)


def _swim_method(prepared: PreparedActivity, th: ThresholdSet) -> MethodResult:
    """Swim pace = distance over the seconds the swimmer was **moving**, and the hours are those seconds too:
    a rest at the wall is neither slow swimming nor swimming at an interpolated speed.

    Moving: the distance grew in that second, when the file has a distance. A pool length that the file
    counts in one jump (the distance stands still, then gains a whole length) took time too: it is taken to
    have been swum at the pace of the other lengths, so its metres add ``metres / pace`` seconds. If growing
    distance leaves hardly any second, or gives a pace no swimmer has (every length comes as a jump), the
    speed is asked instead: moving is a speed above 0. If the speed never drops to 0 either, the file does
    not show the rests: the mean speed over the whole active time is used, with low confidence and
    ``swim_rests_unknown``."""
    method, active, threshold = Method.SWIM_PACE, prepared.seconds_active, th.get(KEY_CSS)
    reasons: list[str] = []
    if prepared.speed is None:
        reasons.append(_no_speed(prepared).value)
    if threshold is None:
        reasons.append(Reason.MISSING_THRESHOLD.value)
    if prepared.speed is None or threshold is None:
        return _impossible(method, active, reasons)
    speed, steps = prepared.speed, prepared.steps
    with_speed = prepared.active & np.isfinite(speed)
    with_steps = prepared.active & np.isfinite(steps) if steps is not None else None
    by_distance = with_steps is not None and int(with_steps.sum()) >= MIN_COVERAGE * active
    known = with_steps if by_distance and with_steps is not None else with_speed
    used = int(known.sum())
    if not _enough(used, active) or threshold.value <= 0:
        return _impossible(method, active, [Reason.TOO_FEW_VALID_SECONDS.value], used)

    confidence = Confidence.HIGH
    pace: float | None = None
    seconds = 0
    if by_distance and steps is not None:
        moving = known & (steps > 0)
        seconds = int(moving.sum())
        if seconds >= MIN_VALID_SECONDS and float(steps[moving].sum()) / seconds <= top_speed_for("swim"):
            pace = float(steps[moving].sum()) / seconds
            if prepared.indoor and prepared.jump_metres > 0:  # pool lengths that came in one jump
                seconds = min(active, seconds + round(prepared.jump_metres / pace))
    if pace is None:  # no distance, or one that comes in jumps: ask the speed
        if not _enough(int(with_speed.sum()), active):
            return _impossible(method, active, [Reason.TOO_FEW_VALID_SECONDS.value], used)
        moving = with_speed & (speed > 0)
        seconds = int(moving.sum())
        if seconds < MIN_VALID_SECONDS:
            return _impossible(method, active, [Reason.TOO_FEW_VALID_SECONDS.value], used)
        pace = float(speed[moving].mean())
        if by_distance and seconds == int(with_speed.sum()):  # neither distance nor speed shows a rest
            confidence = Confidence.LOW
            reasons.append(Reason.SWIM_RESTS_UNKNOWN.value)
    factor = pace / threshold.value
    if not math.isfinite(factor) or factor > MAX_INTENSITY_FACTOR:
        return _impossible(method, active, [Reason.INVALID_THRESHOLD.value], used)
    reasons += _threshold_reasons([threshold], prepared.start)
    if used < MISSING_NOTED_BELOW * active:
        reasons.append(Reason.SOME_SECONDS_MISSING.value)
    return MethodResult(
        method, True, points_from_intensity(seconds / 3600.0, factor, 3), factor, used, active,
        lowest(confidence, threshold.confidence), _unique(reasons),
        {"mean": pace, "moving_seconds": float(seconds)})


def _heart_rate_method(prepared: PreparedActivity, th: ThresholdSet, settings: LoadSettings) -> MethodResult:
    active = prepared.seconds_active
    group = prepared.hr_group
    thr, top, rest = th.get(hr_key(group, "threshold_hr")), th.get(hr_key(group, "max_hr")), th.get(
        KEY_RESTING_HR)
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
    return _rpe_result(prepared.seconds_active, settings, rpe)


def _rpe_result(active: int, settings: LoadSettings, rpe: float | None) -> MethodResult:
    """Session-RPE (Foster): minutes x rating, an hour at ``rpe_at_threshold`` being 100 points. The training
    seconds are ``active``: a recorded workout's, or the duration of one without a recording."""
    if rpe is None:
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
    return _fallback_result(prepared.seconds_active, prepared.family, settings)


def _fallback_result(active: int, family: str, settings: LoadSettings) -> MethodResult:
    """The time alone: hours x the family's points per hour (a guess per sport, ``LoadSettings``)."""
    rate = settings.rate_for(family)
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
    expect(isinstance(prepared, PreparedActivity) and isinstance(thresholds, ThresholdSet)
           and (settings is None or isinstance(settings, LoadSettings))
           and (policy is None or isinstance(policy, LoadPolicy))
           and (rpe is None or (isinstance(rpe, (int, float)) and not isinstance(rpe, bool))), Stage.POINTS)
    return _compute(prepared, thresholds, settings or LoadSettings(), policy or LoadPolicy(), rpe)


def _flag_cut(result: MethodResult, reason: Reason) -> MethodResult:
    """A stretch of the activity was cut out, for its speed (a car) or its climb (a lift). Every method lost
    those seconds, so every possible one says so; the pace methods also drop to low, as the rest of the
    speed is in doubt."""
    if not result.possible:
        return result
    pace = result.method in (Method.GRADE_ADJUSTED_PACE, Method.SWIM_PACE)
    return MethodResult(
        result.method, True, result.points, result.intensity_factor, result.seconds_used,
        result.seconds_active, Confidence.LOW if pace else result.confidence,
        _unique([*result.reasons, reason.value]), result.detail)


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
    for was_cut, reason in ((prepared.implausible_speed, Reason.IMPLAUSIBLE_SPEED),
                            (prepared.implausible_climb, Reason.IMPLAUSIBLE_CLIMB)):
        if was_cut:
            results = {method: _flag_cut(result, reason) for method, result in results.items()}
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
    expect(isinstance(activity, Activity) and isinstance(history, ThresholdHistory), Stage.POINTS)
    prepared = prepare_activity(activity)
    return compute_load(prepared, thresholds_at(history, prepared.start), settings, policy, rpe=rpe)


# ---------------------------------------------------------------- a workout without a recording


@guard(Stage.POINTS)
def load_from_duration(
    start: datetime,
    family: str,
    seconds: int,
    settings: LoadSettings | None = None,
    policy: LoadPolicy | None = None,
    *,
    rpe: float | None = None,
) -> ActivityLoad:
    """The load of a workout known only by its duration, and perhaps a rating: one entered by hand, with no
    file. ``seconds`` are its training seconds (whole, 0 or more); ``rpe`` is the session's rating (CR-10),
    None: none.

    The points come from the **rating** when there is one, by the strength method (session-RPE, Foster:
    minutes x rating, an hour at ``rpe_at_threshold`` being 100 points; low confidence while that is a guess),
    else from **the time alone** (the fallback: hours x the family's points per hour, a guess per sport). No
    method of the family's cascade that reads samples (power, pace, swim pace, heart rate) is possible: each
    says ``no_recording``. ``methods`` lists the rating first, then the family's cascade (strength's has the
    rating already), so the result names every method, as a recorded workout's does. No threshold is read
    (``thresholds_valid_from`` None), no cleaning ran (``cleaning`` empty).

    A ``fixed`` policy can't be followed here: such a workout has no method but these two. When the family's
    fixed method is another one, the picked one says ``not_the_sport_method``."""
    expect(is_aware(start) and isinstance(family, str) and family in CASCADE and is_whole(seconds)
           and seconds >= 0 and (settings is None or isinstance(settings, LoadSettings))
           and (policy is None or isinstance(policy, LoadPolicy))
           and (rpe is None or (isinstance(rpe, (int, float)) and not isinstance(rpe, bool))), Stage.POINTS)
    chosen_settings = settings or LoadSettings()
    chosen_policy = policy or LoadPolicy()
    active = int(seconds)
    order = (Method.RPE, *(method for method in cascade_for(family) if method is not Method.RPE))
    results: dict[Method, MethodResult] = {}
    for method in order:
        if method is Method.RPE:
            results[method] = _rpe_result(active, chosen_settings, rpe)
        elif method is Method.FALLBACK:
            results[method] = _fallback_result(active, family, chosen_settings)
        else:
            results[method] = _impossible(method, active, [Reason.NO_RECORDING.value])
    picked = Method.RPE if results[Method.RPE].possible else Method.FALLBACK
    chosen = results[picked]
    wanted = chosen_policy.fixed.get(family) if chosen_policy.mode == MODE_FIXED else None
    reasons = list(chosen.reasons)
    if wanted is not None and wanted != picked.value:
        reasons.append(Reason.NOT_THE_SPORT_METHOD.value)
    return ActivityLoad(
        start=start, family=family, picked_method=picked,
        picked_points=chosen.points if chosen.points is not None else 0.0,  # a possible method has points
        picked_confidence=chosen.confidence or Confidence.LOW, picked_reasons=_unique(reasons),
        methods=tuple(results[method] for method in order), policy_mode=chosen_policy.mode,
        thresholds_valid_from=None, seconds_active=active, cleaning={}, engine_version=ENGINE_VERSION)


@dataclass(frozen=True)
class MethodCoverage:
    """For one family: how many of its activities each method could be worked out for, and how many
    each method was picked for. ``possible`` is what a `fixed` policy on that method would cover."""

    family: str
    activities: int
    possible: dict[str, int]
    picked: dict[str, int]
    not_the_sport_method: int

    def __post_init__(self) -> None:
        expect(isinstance(self.family, str) and is_whole(self.activities) and is_count_dict(self.possible)
               and is_count_dict(self.picked) and is_whole(self.not_the_sport_method), Stage.POINTS)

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
    expect(isinstance(results, (list, tuple)) and all(isinstance(r, ActivityLoad) for r in results)
           and isinstance(family, str), Stage.POINTS)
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
