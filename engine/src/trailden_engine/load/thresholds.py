"""Thresholds found from the activities' own curves, and their history.

The values (key -> unit):

    ride.ftp               W         functional threshold power
    run.critical_speed     m/s       critical speed, in grade-adjusted speed
    swim.css               m/s       critical swim speed
    <group>.threshold_hr   bpm       heart rate at threshold      \\  per heart-rate group: run, ride,
    <group>.max_hr         bpm       maximum heart rate            >  swim, other (running and cycling
    <group>.resting_hr     bpm       resting heart rate           /   heart rates differ)

Every value carries its confidence, a fixed basis code, how many activities it used and the window of
activity dates it came from. The rules (one per value, each with its source) are in the README.

How the history is built (``build_history``):
- from all activities sorted by date, **weekly**; at each evaluation date only activities **before** it count
  (causal), from the last 90 days (365 for max heart rate);
- a new entry appears only when a value *changes*: by at least 2 % (power and speeds) or 2 bpm, and the new
  estimate has at least medium confidence;
- **no hard effort keeps the last value**: an estimate more than 10 % below the value in force is taken as a
  window without a hard effort (you rested, you didn't get worse that fast): it gets low confidence, so it is
  never taken;
- the **first** estimate of a value is back-dated to the first activity, and marked ``back_dated``;
- **manual values always win** and are laid over the estimates last.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.load.codes import HR_GROUPS, Confidence, lower_by_one
from trailden_engine.load.curves import (
    CHANNEL_GAS,
    CHANNEL_HR,
    CHANNEL_POWER,
    CHANNEL_SWIM,
    ActivityCurves,
)
from trailden_engine.load.serial import (
    finite,
    guard,
    guard_from_dict,
    iso,
    parse_iso,
    req_bool,
    req_float,
    req_int,
    req_str,
    require_aware,
)
from trailden_engine.version import ENGINE_VERSION

KEY_FTP = "ride.ftp"
KEY_CRITICAL_SPEED = "run.critical_speed"
KEY_CSS = "swim.css"
HR_KINDS: tuple[str, ...] = ("threshold_hr", "max_hr", "resting_hr")


def hr_key(group: str, kind: str) -> str:
    return f"{group}.{kind}"


HR_KEYS: tuple[str, ...] = tuple(hr_key(g, k) for g in HR_GROUPS for k in HR_KINDS)
ALL_KEYS: tuple[str, ...] = (KEY_FTP, KEY_CRITICAL_SPEED, KEY_CSS, *HR_KEYS)

BASIS_MANUAL = "manual"
BASIS_ASSUMED = "assumed_default"
BASIS_FTP = "best_20min_power_x095"
BASIS_CS_FIT = "critical_speed_2param_3to20min"
BASIS_CS_FALLBACK = "best_20min_speed_x095"
BASIS_CSS_FIT = "css_2param_speed_stream"
BASIS_HR_THRESHOLD = "best_20min_hr_x095"
BASIS_MAX_HR = "robust_max_5s_hr"

NOTE_BACK_DATED = "back_dated"
NOTE_NO_HARD_EFFORT = "no_hard_effort"
NOTE_COPIED_FROM_RUN = "copied_from_run"
NOTE_COPIED_FROM_RIDE = "copied_from_ride"

FTP_FACTOR = 0.95  # FTP = 95 % of the best 20-minute power (Allen & Coggan)
CS_FALLBACK_FACTOR = 0.95  # our choice, by analogy with FTP
HR_THRESHOLD_FACTOR = 0.95  # our choice, by analogy with FTP
CS_DURATIONS_S: tuple[int, ...] = (180, 300, 600, 1200)
CS_MIN_POINTS = 3
CS_MIN_D_PRIME_M = 20.0
CS_MAX_D_PRIME_M = 600.0
CS_MAX_MISFIT = 0.03  # the model may be 3 % off a best speed at most
NEAR_BEST_FRACTION = 0.95
MAX_HR_AGREE_BPM = 5.0
LOW_HARD_HR_SHARE = 0.80  # best 20-minute heart rate under 80 % of max heart rate: not a hard effort


@dataclass(frozen=True)
class ThresholdSettings:
    window_days: int = 90
    max_hr_window_days: int = 365
    step_days: int = 7
    noise_fraction: float = 0.02  # a power or speed value must change by 2 % to make a new entry
    noise_bpm: float = 2.0  # a heart-rate value must change by 2 bpm
    hard_effort_fraction: float = 0.90  # below 90 % of the value in force: a window without a hard effort
    assumed_resting_hr: float = 60.0  # a guess: used until a resting heart rate is entered by hand

    def __post_init__(self) -> None:
        ints = (self.window_days, self.max_hr_window_days, self.step_days)
        floats = (self.noise_fraction, self.noise_bpm, self.hard_effort_fraction, self.assumed_resting_hr)
        if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in ints) or any(
            not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in floats
        ) or self.hard_effort_fraction > 1 or self.max_hr_window_days < self.window_days:
            raise EngineError(ErrorCode.INVALID_INPUT, Stage.THRESHOLDS)

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_days": self.window_days, "max_hr_window_days": self.max_hr_window_days,
            "step_days": self.step_days, "noise_fraction": self.noise_fraction, "noise_bpm": self.noise_bpm,
            "hard_effort_fraction": self.hard_effort_fraction, "assumed_resting_hr": self.assumed_resting_hr,
        }

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ThresholdSettings:
        return ThresholdSettings(
            window_days=req_int(data["window_days"]), max_hr_window_days=req_int(data["max_hr_window_days"]),
            step_days=req_int(data["step_days"]), noise_fraction=req_float(data["noise_fraction"]),
            noise_bpm=req_float(data["noise_bpm"]),
            hard_effort_fraction=req_float(data["hard_effort_fraction"]),
            assumed_resting_hr=req_float(data["assumed_resting_hr"]),
        )


@dataclass(frozen=True)
class ThresholdValue:
    value: float
    confidence: Confidence
    basis: str  # BASIS_*
    activities_used: int
    window_from: datetime | None
    window_to: datetime | None
    notes: tuple[str, ...] = ()  # NOTE_*

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": finite(self.value), "confidence": self.confidence.value, "basis": self.basis,
            "activities_used": int(self.activities_used), "window_from": iso(self.window_from),
            "window_to": iso(self.window_to), "notes": list(self.notes),
        }

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ThresholdValue:
        start, end = data["window_from"], data["window_to"]
        return ThresholdValue(
            value=req_float(data["value"]), confidence=Confidence(req_str(data["confidence"])),
            basis=req_str(data["basis"]), activities_used=req_int(data["activities_used"]),
            window_from=None if start is None else parse_iso(start, Stage.THRESHOLDS),
            window_to=None if end is None else parse_iso(end, Stage.THRESHOLDS),
            notes=tuple(req_str(n) for n in data["notes"]),
        )


@dataclass(frozen=True)
class ThresholdSet:
    """The thresholds in force from ``valid_from`` (None: from the beginning, before any entry)."""

    valid_from: datetime | None
    back_dated: bool  # the values were first estimated later and are dated back to the first activity
    values: dict[str, ThresholdValue]

    def get(self, key: str) -> ThresholdValue | None:
        return self.values.get(key)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid_from": iso(self.valid_from), "back_dated": bool(self.back_dated),
            "values": {k: v.to_dict() for k, v in sorted(self.values.items())},
        }

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ThresholdSet:
        start = data["valid_from"]
        return ThresholdSet(
            valid_from=None if start is None else parse_iso(start, Stage.THRESHOLDS),
            back_dated=req_bool(data["back_dated"]),
            values={k: ThresholdValue.from_dict(v) for k, v in data["values"].items()},
        )


@dataclass(frozen=True)
class ManualEntry:
    """A value typed in by hand, in force from ``valid_from``. It always wins over an estimate."""

    key: str
    value: float
    valid_from: datetime

    def __post_init__(self) -> None:
        if (self.key not in ALL_KEYS or isinstance(self.value, bool)
                or not isinstance(self.value, (int, float))
                or not math.isfinite(self.value) or self.value <= 0
                or not isinstance(self.valid_from, datetime) or self.valid_from.tzinfo is None):
            raise EngineError(ErrorCode.INVALID_INPUT, Stage.THRESHOLDS)


@dataclass(frozen=True)
class ManualThresholds:
    entries: tuple[ManualEntry, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"entries": [{"key": e.key, "value": e.value, "valid_from": iso(e.valid_from)}
                            for e in self.entries]}

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ManualThresholds:
        return ManualThresholds(tuple(
            ManualEntry(req_str(e["key"]), req_float(e["value"]),
                        parse_iso(e["valid_from"], Stage.THRESHOLDS))
            for e in data["entries"]))


@dataclass(frozen=True)
class ThresholdHistory:
    sets: tuple[ThresholdSet, ...]  # oldest first, valid_from rising
    assumed_resting_hr: float
    engine_version: str
    _starts: tuple[datetime, ...] = field(default=(), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        starts = tuple(s.valid_from for s in self.sets if s.valid_from is not None)
        object.__setattr__(self, "_starts", starts)

    def to_dict(self) -> dict[str, Any]:
        return {"sets": [s.to_dict() for s in self.sets],
                "assumed_resting_hr": finite(self.assumed_resting_hr), "engine_version": self.engine_version}

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ThresholdHistory:
        return ThresholdHistory(tuple(ThresholdSet.from_dict(s) for s in data["sets"]),
                                req_float(data["assumed_resting_hr"]), req_str(data["engine_version"]))


def _assumed(value: float) -> ThresholdValue:
    return ThresholdValue(value, Confidence.LOW, BASIS_ASSUMED, 0, None, None)


@guard(Stage.THRESHOLDS)
def thresholds_at(history: ThresholdHistory, when: datetime) -> ThresholdSet:
    """The thresholds in force at ``when``, the activity's **start instant** (an aware datetime; a bare date
    or a naive time is refused). Before the first entry there are no estimates: the set holds only the
    assumed resting heart rates."""
    moment = require_aware(when, Stage.THRESHOLDS)
    i = bisect_right(history._starts, moment) - 1
    if i < 0:
        rest = {hr_key(g, "resting_hr"): _assumed(history.assumed_resting_hr) for g in HR_GROUPS}
        return ThresholdSet(None, False, rest)
    return history.sets[i]


# ---------------------------------------------------------------- estimates


def _graded(used: int, near: int) -> Confidence:
    """The confidence from how many activities gave the value, and how many came within 5 % of the best."""
    if used >= 3 and near >= 2:
        return Confidence.HIGH
    if used >= 2:
        return Confidence.MEDIUM
    return Confidence.LOW


def _values(window: Iterable[ActivityCurves], channel: str, duration: int,
            predicate: Callable[[ActivityCurves], bool] | None = None) -> list[float]:
    out: list[float] = []
    for c in window:
        if predicate is not None and not predicate(c):
            continue
        curve = c.curves.get(channel)
        value = curve.value_at(duration) if curve is not None else None
        if value is not None:
            out.append(value)
    return out


def _near(values: Sequence[float], best: float) -> int:
    return sum(1 for v in values if v >= NEAR_BEST_FRACTION * best)


@guard(Stage.THRESHOLDS)
def fit_critical_speed(best: Mapping[int, float]) -> tuple[float, float, float] | None:
    """The 2-parameter model, distance = CS x time + D', on the best speeds at 3 to 20 minutes.

    Ordinary least squares on (time, distance). Returns (CS, D', largest misfit), the misfit being the biggest
    relative gap between a best speed and the speed the model gives for that time (CS + D' / time). Returns
    None when the fit is nonsense: fewer than 3 durations, a slope that is not positive, D' outside 20..600 m,
    a misfit over 3 %, or a CS that is not under the speed of the longest effort."""
    durations = sorted(d for d in best if best[d] > 0)
    if len(durations) < CS_MIN_POINTS:
        return None
    t = np.array(durations, dtype=np.float64)
    speeds = np.array([best[d] for d in durations], dtype=np.float64)
    slope, intercept = (float(v) for v in np.polyfit(t, speeds * t, 1))
    if slope <= 0 or not CS_MIN_D_PRIME_M <= intercept <= CS_MAX_D_PRIME_M or slope >= float(speeds[-1]):
        return None
    misfit = float(np.max(np.abs(slope + intercept / t - speeds) / speeds))
    if misfit > CS_MAX_MISFIT:
        return None
    return slope, intercept, misfit


def _estimate_speed_threshold(
    window: Sequence[ActivityCurves], channel: str, *, swim: bool
) -> tuple[float, Confidence, str, int] | None:
    best: dict[int, float] = {}
    for d in CS_DURATIONS_S:
        values = _values(window, channel, d)
        if values:
            best[d] = max(values)
    if not best:
        return None
    twenty = _values(window, channel, 1200)
    fit = fit_critical_speed(best)
    if swim:
        # Swim windows include rests at the wall: the estimate is only a suggestion, never used by itself.
        return (fit[0], Confidence.LOW, BASIS_CSS_FIT, len(twenty)) if fit is not None else None
    if fit is not None:
        return fit[0], (Confidence.HIGH if len(twenty) >= 3 else Confidence.MEDIUM), BASIS_CS_FIT, len(twenty)
    if twenty:
        confidence = Confidence.MEDIUM if len(twenty) >= 2 else Confidence.LOW
        return CS_FALLBACK_FACTOR * max(twenty), confidence, BASIS_CS_FALLBACK, len(twenty)
    return None


def _estimate_max_hr(window: Sequence[ActivityCurves], group: str) -> tuple[float, Confidence, int] | None:
    peaks = sorted(_values(window, CHANNEL_HR, 5, lambda c: c.hr_group == group and not c.hr_cadence_lock),
                   reverse=True)
    if not peaks:
        return None
    n = len(peaks)
    if n >= 3:  # the second highest: one wild peak can't set the maximum (nor can one true one)
        agree = peaks[0] - peaks[2] <= MAX_HR_AGREE_BPM  # high only when the top three agree
        return peaks[1], (Confidence.HIGH if agree else Confidence.MEDIUM), n
    if n == 2 and peaks[0] - peaks[1] <= MAX_HR_AGREE_BPM:
        return peaks[0], Confidence.MEDIUM, n
    return peaks[0], Confidence.LOW, n


def _estimate_threshold_hr(window: Sequence[ActivityCurves], group: str,
                           max_hr: float | None) -> tuple[float, Confidence, int, bool] | None:
    values = _values(window, CHANNEL_HR, 1200, lambda c: c.hr_group == group and not c.hr_cadence_lock)
    if not values:
        return None
    best = max(values)
    confidence = _graded(len(values), _near(values, best))
    soft = max_hr is not None and best < LOW_HARD_HR_SHARE * max_hr
    return HR_THRESHOLD_FACTOR * best, confidence, len(values), soft


@guard(Stage.THRESHOLDS)
def estimate_thresholds(
    curves: Sequence[ActivityCurves],
    as_of: datetime,
    settings: ThresholdSettings | None = None,
    reference: Mapping[str, float] | None = None,
) -> dict[str, ThresholdValue]:
    """The estimates one would make on ``as_of``, from activities that started **before** it (90 days;
    365 for max heart rate). Keys that can't be estimated are left out. ``reference`` holds the values in
    force (key -> value): an estimate under 90 % of its reference is a window without a hard effort and gets
    ``low`` confidence and the note ``no_hard_effort``. Resting heart rate is never estimated."""
    s = settings or ThresholdSettings()
    moment = require_aware(as_of, Stage.THRESHOLDS)
    ordered = sorted(curves, key=lambda c: c.start)
    starts = [c.start for c in ordered]
    return _estimate(ordered, starts, moment, s, reference or {})


@guard(Stage.THRESHOLDS)
def _estimate(ordered: Sequence[ActivityCurves], starts: Sequence[datetime], as_of: datetime,
              s: ThresholdSettings, reference: Mapping[str, float]) -> dict[str, ThresholdValue]:
    hi = bisect_left(starts, as_of)
    long_lo = bisect_left(starts, as_of - timedelta(days=s.max_hr_window_days))
    short_lo = bisect_left(starts, as_of - timedelta(days=s.window_days))
    window = ordered[short_lo:hi]
    long_window = ordered[long_lo:hi]
    short_span = (as_of - timedelta(days=s.window_days), as_of)
    long_span = (as_of - timedelta(days=s.max_hr_window_days), as_of)
    out: dict[str, ThresholdValue] = {}

    def put(key: str, value: float, confidence: Confidence, basis: str, used: int,
            span: tuple[datetime, datetime], notes: tuple[str, ...] = ()) -> None:
        held = reference.get(key)
        if confidence is not Confidence.LOW and held is not None and value < s.hard_effort_fraction * held:
            confidence, notes = Confidence.LOW, (*notes, NOTE_NO_HARD_EFFORT)
        out[key] = ThresholdValue(float(value), confidence, basis, int(used), span[0], span[1], notes)

    rides = [c for c in window if c.family == "ride"]
    powers = _values(rides, CHANNEL_POWER, 1200)
    if powers:
        best = max(powers)
        put(KEY_FTP, FTP_FACTOR * best, _graded(len(powers), _near(powers, best)), BASIS_FTP, len(powers),
            short_span)

    outdoor_runs = [c for c in window if c.family == "run" and c.pace_excluded is None]
    run_cs = _estimate_speed_threshold(outdoor_runs, CHANNEL_GAS, swim=False)
    if run_cs is not None:
        put(KEY_CRITICAL_SPEED, run_cs[0], run_cs[1], run_cs[2], run_cs[3], short_span)
    swim_css = _estimate_speed_threshold([c for c in window if c.family == "swim"], CHANNEL_SWIM, swim=True)
    if swim_css is not None:
        put(KEY_CSS, swim_css[0], swim_css[1], swim_css[2], swim_css[3], short_span)

    for group in ("run", "ride"):
        peak = _estimate_max_hr(long_window, group)
        if peak is not None:
            put(hr_key(group, "max_hr"), peak[0], peak[1], BASIS_MAX_HR, peak[2], long_span)
        known_max = out[hr_key(group, "max_hr")].value if hr_key(group, "max_hr") in out else None
        thr = _estimate_threshold_hr(window, group, known_max)
        if thr is not None and (known_max is None or thr[0] < known_max):
            notes = (NOTE_NO_HARD_EFFORT,) if thr[3] else ()
            put(hr_key(group, "threshold_hr"), thr[0], Confidence.LOW if thr[3] else thr[1],
                BASIS_HR_THRESHOLD, thr[2], short_span, notes)

    _copy_heart_rates(out)
    return out


def _copy_heart_rates(out: dict[str, ThresholdValue]) -> None:
    """Swim and 'other' heart rates (hiking, skiing, rowing...) can't be found from their own activities:
    they take the run values (the ride values if there are no run ones), one level less sure. The maximum
    is the higher of the two: it is the same heart."""
    for group in ("swim", "other"):
        run_thr, ride_thr = out.get(hr_key("run", "threshold_hr")), out.get(hr_key("ride", "threshold_hr"))
        chosen = run_thr if run_thr is not None else ride_thr
        if chosen is not None:
            note = NOTE_COPIED_FROM_RUN if chosen is run_thr else NOTE_COPIED_FROM_RIDE
            out[hr_key(group, "threshold_hr")] = replace(
                chosen, confidence=lower_by_one(chosen.confidence), notes=(*chosen.notes, note))
        run_max, ride_max = out.get(hr_key("run", "max_hr")), out.get(hr_key("ride", "max_hr"))
        candidates = [m for m in (run_max, ride_max) if m is not None]
        if candidates:
            top = max(candidates, key=lambda m: m.value)
            note = NOTE_COPIED_FROM_RUN if top is run_max else NOTE_COPIED_FROM_RIDE
            out[hr_key(group, "max_hr")] = replace(
                top, confidence=lower_by_one(top.confidence), notes=(*top.notes, note))


# ---------------------------------------------------------------- history


def _changes(key: str, current: ThresholdValue | None, new: ThresholdValue, s: ThresholdSettings) -> bool:
    if new.confidence is Confidence.LOW:
        return False
    if current is None:
        return True
    gap = abs(new.value - current.value)
    return gap >= (s.noise_bpm if key.endswith("_hr") else s.noise_fraction * current.value)


def _estimated_entries(ordered: Sequence[ActivityCurves], s: ThresholdSettings) -> list[
        tuple[datetime, dict[str, ThresholdValue]]]:
    """The estimated values over time: (valid_from, values) entries, the first one back-dated."""
    if not ordered:
        return []
    starts = [c.start for c in ordered]
    first, last = starts[0], starts[-1]
    entries: list[tuple[datetime, dict[str, ThresholdValue]]] = []
    state: dict[str, ThresholdValue] = {}
    step = timedelta(days=s.step_days)
    k = 1
    while True:
        moment = first + k * step
        found = _estimate(ordered, starts, moment, s, {key: v.value for key, v in state.items()})
        first_time = {k_: v for k_, v in found.items()
                      if k_ not in state and v.confidence is not Confidence.LOW}
        changed = {k_: v for k_, v in found.items()
                   if k_ in state and _changes(k_, state[k_], v, s)}
        if first_time or changed:
            dated_back = {k_: replace(v, notes=(*v.notes, NOTE_BACK_DATED)) for k_, v in first_time.items()}
            if not entries:
                entries.append((first, dict(dated_back)))
            else:
                for _, values in entries:  # a value first found now is also true for every earlier entry
                    values.update(dated_back)
            state.update(dated_back)
            state.update(changed)
            if changed:
                entries.append((moment, dict(state)))
        if moment > last:
            break
        k += 1
    return entries


@guard(Stage.THRESHOLDS)
def build_history(
    curves: Sequence[ActivityCurves],
    manual: ManualThresholds | None = None,
    settings: ThresholdSettings | None = None,
) -> ThresholdHistory:
    """The thresholds over time, from the curves of all activities (any order) and the manual values."""
    s = settings or ThresholdSettings()
    ordered = sorted(curves, key=lambda c: c.start)
    entries = _estimated_entries(ordered, s)
    manual_by_key: dict[str, list[ManualEntry]] = {}
    for entry in sorted((manual or ManualThresholds()).entries, key=lambda e: e.valid_from):
        manual_by_key.setdefault(entry.key, []).append(entry)

    instants = sorted({moment for moment, _ in entries} | {e.valid_from for lst in manual_by_key.values()
                                                           for e in lst})
    first_estimated = entries[0][0] if entries else None
    sets: list[ThresholdSet] = []
    previous: tuple[Any, ...] | None = None
    for moment in instants:
        values: dict[str, ThresholdValue] = {}
        in_force = [vals for when, vals in entries if when <= moment]
        if in_force:
            values.update(in_force[-1])
        for key, lst in manual_by_key.items():
            applicable = [e for e in lst if e.valid_from <= moment]
            if applicable:  # manual always wins, and is applied last
                values[key] = ThresholdValue(
                    applicable[-1].value, Confidence.HIGH, BASIS_MANUAL, 0, None, None)
        for group in HR_GROUPS:
            values.setdefault(hr_key(group, "resting_hr"), _assumed(s.assumed_resting_hr))
        signature = tuple(sorted((k, v.value, v.basis, v.confidence.value) for k, v in values.items()))
        if signature == previous:
            continue
        previous = signature
        dated_back = first_estimated is not None and moment == first_estimated
        sets.append(ThresholdSet(moment, bool(dated_back), values))
    return ThresholdHistory(tuple(sets), s.assumed_resting_hr, ENGINE_VERSION)
