"""Thresholds found from the activities' own curves, and their history.

The values (key -> unit):

    ride.ftp               W         functional threshold power
    run.critical_speed     m/s       critical speed, in grade-adjusted speed
    swim.css               m/s       critical swim speed
    <group>.threshold_hr   bpm       heart rate at threshold      \\  per heart-rate group: run, ride,
    <group>.max_hr         bpm       maximum heart rate           /   swim, other
    athlete.resting_hr     bpm       resting heart rate: one value for the athlete

Every value carries its confidence, a fixed basis code, how many activities it used and the window of
activity dates it came from. The rules (one per value, each with its source) are in the README.

How the history is built (``build_history``), in short:
- estimates are made **every Monday at 00:00 UTC**; only activities that started **before** it count (causal),
  from the last 90 days (365 for max heart rate);
- an estimate has at least medium confidence only with **evidence of a hard effort** (``_hard``); an
  easy-only window gives low confidence, and low never enters the history;
- **a rise needs a second witness**: the estimate must still stand without its most supportive activity
  (within 5 %). One activity alone lifts a value by 5 % at most;
- **a hold ends**: when nothing in the window reaches the value any more and the best of the window is a
  hard effort, the value follows it down: at once when two hard efforts agree (within 5 %), after four
  weekly estimates in a row with a single one. Without a hard effort (no data, easy riding only) it is kept;
- a new entry appears only when a value *changes*: by at least 2 % (power and speeds) or 2 bpm;
- the **first** estimate of a value is back-dated to the first activity, and marked ``back_dated``;
- **manual values always win** and are laid over the estimates last;
- in every set the threshold heart rate is below the max heart rate: the weaker of the two is left out.

Swim and "other" heart rates are not stored: ``thresholds_at`` takes them from the run and ride values in
force at that moment. The resting heart rate is manual, else an assumed default.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

import numpy as np
import numpy.typing as npt

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.load.codes import (
    DERIVED_HR_GROUPS,
    ESTIMATED_HR_GROUPS,
    HR_GROUPS,
    Confidence,
    lower_by_one,
)
from trailden_engine.load.curves import (
    CHANNEL_GAS,
    CHANNEL_HR,
    CHANNEL_POWER,
    CHANNEL_SWIM,
    ActivityCurves,
)
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_aware,
    is_number,
    is_text_tuple,
    is_whole,
    iso,
    parse_iso,
    req_bool,
    req_float,
    req_int,
    req_str,
    require_aware,
)
from trailden_engine.model import BoolArray, FloatArray
from trailden_engine.version import ENGINE_VERSION

KEY_FTP = "ride.ftp"
KEY_CRITICAL_SPEED = "run.critical_speed"
KEY_CSS = "swim.css"
KEY_RESTING_HR = "athlete.resting_hr"
HR_KINDS: tuple[str, ...] = ("threshold_hr", "max_hr")


def hr_key(group: str, kind: str) -> str:
    return f"{group}.{kind}"


HR_KEYS: tuple[str, ...] = tuple(hr_key(g, k) for g in HR_GROUPS for k in HR_KINDS)
ALL_KEYS: tuple[str, ...] = (KEY_FTP, KEY_CRITICAL_SPEED, KEY_CSS, KEY_RESTING_HR, *HR_KEYS)

BASIS_MANUAL = "manual"
BASIS_ASSUMED = "assumed_default"
BASIS_FTP = "best_20min_power_x095"
BASIS_CS_FIT = "critical_speed_2param_3to20min"
BASIS_CS_FALLBACK = "best_20min_speed_x095"
BASIS_CSS_FIT = "css_2param_speed_stream"
BASIS_HR_THRESHOLD = "best_20min_hr_x095"
BASIS_MAX_HR = "robust_max_5s_hr"

NOTE_BACK_DATED = "back_dated"
NOTE_NO_HARD_EFFORT = "no_hard_effort"  # nothing in the window shows a hard effort near the estimate
NOTE_SINGLE_ACTIVITY = "single_activity"  # the estimate hangs on one activity: no second witness
NOTE_RISE_CAPPED = "rise_capped"  # one activity alone may lift a value by a small step only
NOTE_NOT_ESTABLISHED = "not_established"  # a max heart rate that most activities come close to
NOTE_COPIED_FROM_RUN = "copied_from_run"
NOTE_COPIED_FROM_RIDE = "copied_from_ride"

FTP_FACTOR = 0.95  # FTP = 95 % of the best 20-minute power (Allen & Coggan)
CS_FALLBACK_FACTOR = 0.95  # our choice, by analogy with FTP
HR_THRESHOLD_FACTOR = 0.95  # our choice, by analogy with FTP: a guess
CS_DURATIONS_S: tuple[int, ...] = (180, 300, 600, 1200)
CS_MIN_POINTS = 3
CS_MIN_D_PRIME_M = 20.0
CS_MAX_D_PRIME_M = 600.0
CS_MAX_MISFIT = 0.03  # the model may be 3 % off a best speed at most
MAX_HR_AGREE_BPM = 5.0
MAX_HR_MIN_ACTIVITIES = 3
HR_EFFORT_DURATIONS_S: tuple[int, ...] = (1200, 600, 300, 180)  # the longest one an activity has is used


@dataclass(frozen=True)
class ThresholdSettings:
    window_days: int = 90
    max_hr_window_days: int = 365
    noise_fraction: float = 0.02  # a power or speed value must change by 2 % to make a new entry
    noise_bpm: float = 2.0  # a heart-rate value must change by 2 bpm
    # Two estimates "agree" within this fraction. It is also the most one activity alone may lift a value.
    witness_fraction: float = 0.05
    hard_hr_share: float = 0.85  # best 20-minute heart rate at or over 85 % of max heart rate: a hard effort
    standout_power: float = 1.30  # no heart rate: the best 20 minutes were 30 % over the rest of the ride
    standout_speed: float = 1.10  # no heart rate: the best 3 to 20 minutes were 10 % faster than the rest
    # A hold ends at once when two hard efforts agree; with a single one, after this many weekly estimates
    # in a row that stay within ``witness_fraction`` of each other.
    hold_end_weeks: int = 4
    assumed_resting_hr: float = 60.0  # a guess: used until a resting heart rate is entered by hand

    def __post_init__(self) -> None:
        ints = (self.window_days, self.max_hr_window_days, self.hold_end_weeks)
        floats = (self.noise_fraction, self.noise_bpm, self.witness_fraction, self.hard_hr_share,
                  self.standout_power, self.standout_speed, self.assumed_resting_hr)
        expect(all(is_whole(v) and v > 0 for v in ints) and all(is_number(v) and v > 0 for v in floats)
               and self.max_hr_window_days >= self.window_days and self.noise_fraction < 1
               and self.witness_fraction < 1 and self.hard_hr_share <= 1 and self.standout_power >= 1
               and self.standout_speed >= 1, Stage.THRESHOLDS)

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_days": self.window_days, "max_hr_window_days": self.max_hr_window_days,
            "noise_fraction": self.noise_fraction, "noise_bpm": self.noise_bpm,
            "witness_fraction": self.witness_fraction, "hard_hr_share": self.hard_hr_share,
            "standout_power": self.standout_power, "standout_speed": self.standout_speed,
            "hold_end_weeks": self.hold_end_weeks, "assumed_resting_hr": self.assumed_resting_hr,
        }

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ThresholdSettings:
        return ThresholdSettings(
            window_days=req_int(data["window_days"]), max_hr_window_days=req_int(data["max_hr_window_days"]),
            noise_fraction=req_float(data["noise_fraction"]), noise_bpm=req_float(data["noise_bpm"]),
            witness_fraction=req_float(data["witness_fraction"]),
            hard_hr_share=req_float(data["hard_hr_share"]),
            standout_power=req_float(data["standout_power"]),
            standout_speed=req_float(data["standout_speed"]),
            hold_end_weeks=req_int(data["hold_end_weeks"]),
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

    def __post_init__(self) -> None:
        expect(is_number(self.value) and self.value > 0 and isinstance(self.confidence, Confidence)
               and isinstance(self.basis, str) and is_whole(self.activities_used)
               and self.activities_used >= 0
               and (self.window_from is None or is_aware(self.window_from))
               and (self.window_to is None or is_aware(self.window_to))
               and is_text_tuple(self.notes), Stage.THRESHOLDS)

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

    def __post_init__(self) -> None:
        expect((self.valid_from is None or is_aware(self.valid_from)) and isinstance(self.back_dated, bool)
               and isinstance(self.values, dict)
               and all(isinstance(k, str) and isinstance(v, ThresholdValue) for k, v in self.values.items()),
               Stage.THRESHOLDS)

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
            values={req_str(k): ThresholdValue.from_dict(v) for k, v in data["values"].items()},
        )


@dataclass(frozen=True)
class ManualEntry:
    """A value typed in by hand, in force from ``valid_from``. It always wins over an estimate."""

    key: str
    value: float
    valid_from: datetime

    def __post_init__(self) -> None:
        expect(isinstance(self.key, str) and self.key in ALL_KEYS and is_number(self.value)
               and self.value > 0 and is_aware(self.valid_from), Stage.THRESHOLDS)


@dataclass(frozen=True)
class ManualThresholds:
    entries: tuple[ManualEntry, ...] = ()

    def __post_init__(self) -> None:
        expect(isinstance(self.entries, tuple) and all(isinstance(e, ManualEntry) for e in self.entries),
               Stage.THRESHOLDS)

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
    """The stored values over time: estimates for run and ride, and whatever was typed in by hand. Swim and
    "other" heart rates and the assumed resting heart rate are added when a set is looked up."""

    sets: tuple[ThresholdSet, ...]  # oldest first, valid_from rising
    assumed_resting_hr: float
    engine_version: str
    _starts: tuple[datetime, ...] = field(default=(), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        expect(isinstance(self.sets, tuple) and all(isinstance(s, ThresholdSet) for s in self.sets)
               and all(s.valid_from is not None for s in self.sets)
               and is_number(self.assumed_resting_hr) and self.assumed_resting_hr > 0
               and isinstance(self.engine_version, str), Stage.THRESHOLDS)
        starts = tuple(s.valid_from for s in self.sets if s.valid_from is not None)
        expect(all(a < b for a, b in pairwise(starts)), Stage.THRESHOLDS)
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


def _is_manual(value: ThresholdValue) -> bool:
    return value.basis == BASIS_MANUAL


def _with_derived(values: Mapping[str, ThresholdValue],
                  assumed_resting_hr: float) -> dict[str, ThresholdValue]:
    """What a lookup adds to the stored values: the resting heart rate when none was typed in, and the swim
    and "other" heart rates (hiking, skiing, rowing...), which can't be found from their own activities.

    They take the **run** values in force (the **ride** values if there is no run one), one level less sure.
    The maximum is the higher of the two: it is the same heart. A value typed in for the group itself wins.
    If a copied threshold would not be under the copied maximum, the threshold is left out."""
    out = dict(values)
    out.setdefault(KEY_RESTING_HR, _assumed(assumed_resting_hr))
    run_thr, ride_thr = values.get(hr_key("run", "threshold_hr")), values.get(hr_key("ride", "threshold_hr"))
    run_max, ride_max = values.get(hr_key("run", "max_hr")), values.get(hr_key("ride", "max_hr"))
    for group in DERIVED_HR_GROUPS:
        thr_key, max_key = hr_key(group, "threshold_hr"), hr_key(group, "max_hr")
        copied_thr = False
        if thr_key not in out:
            chosen = run_thr if run_thr is not None else ride_thr
            if chosen is not None:
                note = NOTE_COPIED_FROM_RUN if chosen is run_thr else NOTE_COPIED_FROM_RIDE
                out[thr_key] = replace(chosen, confidence=lower_by_one(chosen.confidence),
                                       notes=(*chosen.notes, note))
                copied_thr = True
        if max_key not in out:
            candidates = [m for m in (run_max, ride_max) if m is not None]
            if candidates:
                top = max(candidates, key=lambda m: m.value)
                note = NOTE_COPIED_FROM_RUN if top is run_max else NOTE_COPIED_FROM_RIDE
                out[max_key] = replace(top, confidence=lower_by_one(top.confidence), notes=(*top.notes, note))
        thr, top_value = out.get(thr_key), out.get(max_key)
        if thr is not None and top_value is not None and thr.value >= top_value.value:
            del out[thr_key if copied_thr or not _is_manual(thr) else max_key]
    return out


@guard(Stage.THRESHOLDS)
def thresholds_at(history: ThresholdHistory, when: datetime) -> ThresholdSet:
    """The thresholds in force at ``when``, the activity's **start instant** (an aware datetime; a bare date
    or a naive time is refused). Swim and "other" heart rates are taken from the run and ride values in force
    at that moment. Before the first entry there are no estimates: the set holds only the assumed resting
    heart rate."""
    expect(isinstance(history, ThresholdHistory), Stage.THRESHOLDS)
    moment = require_aware(when, Stage.THRESHOLDS)
    i = bisect_right(history._starts, moment) - 1
    if i < 0:
        return ThresholdSet(None, False, _with_derived({}, history.assumed_resting_hr))
    stored = history.sets[i]
    return ThresholdSet(stored.valid_from, stored.back_dated,
                        _with_derived(stored.values, history.assumed_resting_hr))


# ---------------------------------------------------------------- the activities, as a table


def _column(curves: Sequence[ActivityCurves], channel: str, duration: int) -> FloatArray:
    out: FloatArray = np.full(len(curves), np.nan)
    for i, c in enumerate(curves):
        curve = c.curves.get(channel)
        value = curve.value_at(duration) if curve is not None else None
        if value is not None:
            out[i] = value
    return out


class _Table:
    """The numbers the estimates need from each activity, as arrays in start order: a window is a slice."""

    def __init__(self, ordered: Sequence[ActivityCurves]) -> None:
        self.starts = [c.start for c in ordered]

        def flag(values: Sequence[bool]) -> BoolArray:
            return np.array(values, dtype=bool)

        self.ride = flag([c.family == "ride" for c in ordered])
        self.run_pace = flag([c.family == "run" and c.pace_excluded is None for c in ordered])
        self.swim_pace = flag([c.family == "swim" and c.pace_excluded is None for c in ordered])
        # heart rate that may be used: of the group, and not suspected of following the step rate
        clean_hr = flag([not c.hr_cadence_lock for c in ordered])
        self.group: dict[str, BoolArray] = {
            g: flag([c.hr_group == g for c in ordered]) & clean_hr for g in ESTIMATED_HR_GROUPS}
        self.p20 = _column(ordered, CHANNEL_POWER, 1200)
        self.hr5 = np.where(clean_hr, _column(ordered, CHANNEL_HR, 5), np.nan)
        self.hr20 = np.where(clean_hr, _column(ordered, CHANNEL_HR, 1200), np.nan)
        effort = self.hr20.copy()
        for duration in HR_EFFORT_DURATIONS_S[1:]:
            shorter = np.where(clean_hr, _column(ordered, CHANNEL_HR, duration), np.nan)
            effort = np.where(np.isnan(effort), shorter, effort)
        self.hr_effort: FloatArray = effort
        self.gas = np.column_stack([_column(ordered, CHANNEL_GAS, d) for d in CS_DURATIONS_S]) \
            if ordered else np.zeros((0, len(CS_DURATIONS_S)))
        self.swim = np.column_stack([_column(ordered, CHANNEL_SWIM, d) for d in CS_DURATIONS_S]) \
            if ordered else np.zeros((0, len(CS_DURATIONS_S)))
        self.standout_power: FloatArray = np.array(
            [c.standout.get(CHANNEL_POWER, np.nan) for c in ordered], dtype=np.float64)
        self.standout_gas: FloatArray = np.array(
            [c.standout.get(CHANNEL_GAS, np.nan) for c in ordered], dtype=np.float64)


# ---------------------------------------------------------------- one week's candidate for one value


@dataclass(frozen=True)
class _Candidate:
    """What one window says about one value.

    ``top`` is the plain estimate (the README's rule for the value). ``witness`` is the same estimate made
    without its most supportive activity: None when nothing is left without it. ``hard_top`` and
    ``hard_witness`` are the same two numbers from the hard efforts only."""

    top: float
    witness: float | None
    hard_top: float | None
    hard_witness: float | None
    confidence: Confidence
    basis: str
    used: int
    notes: tuple[str, ...] = ()


def _hard(t: _Table, idx: npt.NDArray[np.int64], estimates: FloatArray, standout: FloatArray | None,
          standout_limit: float, in_force: float | None, max_hr: float | None,
          s: ThresholdSettings) -> BoolArray:
    """Which of the activities ``idx`` show a hard effort (the README, "Evidence of a hard effort").

    - With a usable heart rate and a max heart rate to hold it against, the heart rate decides: the best 20
      minutes (the longest of 20, 10, 5, 3 when the activity is shorter) at or over 85 % of max.
    - Without that verdict, the shape decides: the best effort stood out from the rest of its activity.
    - Either way, an estimate within 5 % of the value in force (or above it) is a hard effort: it is as good
      as anything the value stands for."""
    with np.errstate(invalid="ignore"):
        heart = t.hr_effort[idx]
        judged = np.isfinite(heart) & (max_hr is not None)
        by_heart = judged & (heart >= s.hard_hr_share * (max_hr or 0.0))
        by_shape = ~judged & (standout >= standout_limit) if standout is not None else np.zeros_like(judged)
        near = estimates >= (1 - s.witness_fraction) * in_force if in_force is not None \
            else np.zeros_like(judged)
        result: BoolArray = by_heart | by_shape | near
    return result


def _graded(estimates: FloatArray, hard: BoolArray, s: ThresholdSettings, basis: str) -> _Candidate:
    """A candidate from one estimate per activity (FTP, threshold heart rate): the best one, the second best
    as its witness, and the confidence from the hard efforts near the best."""
    order = np.sort(estimates)[::-1]
    hard_order = np.sort(estimates[hard])[::-1]
    top = float(order[0])
    near_hard = int(np.count_nonzero(hard & (estimates * (1 + s.witness_fraction) >= top)))
    if near_hard >= 2 and order.shape[0] >= 3:
        confidence = Confidence.HIGH
    elif near_hard >= 1:
        confidence = Confidence.MEDIUM
    else:
        confidence = Confidence.LOW
    notes: tuple[str, ...] = (NOTE_NO_HARD_EFFORT,) if confidence is Confidence.LOW else ()
    return _Candidate(
        top=top, witness=float(order[1]) if order.shape[0] > 1 else None,
        hard_top=float(hard_order[0]) if hard_order.shape[0] else None,
        hard_witness=float(hard_order[1]) if hard_order.shape[0] > 1 else None,
        confidence=confidence, basis=basis, used=int(order.shape[0]), notes=notes)


def _in_window(mask: BoolArray, lo: int, hi: int) -> npt.NDArray[np.int64]:
    found: npt.NDArray[np.int64] = np.flatnonzero(mask[lo:hi]) + lo
    return found


def _ftp_candidate(t: _Table, lo: int, hi: int, in_force: float | None, max_hr: float | None,
                   s: ThresholdSettings) -> _Candidate | None:
    idx = _in_window(t.ride & np.isfinite(t.p20), lo, hi)
    if idx.shape[0] == 0:
        return None
    estimates = FTP_FACTOR * t.p20[idx]
    hard = _hard(t, idx, estimates, t.standout_power[idx], s.standout_power, in_force, max_hr, s)
    return _graded(estimates, hard, s, BASIS_FTP)


def _threshold_hr_candidate(t: _Table, group: str, lo: int, hi: int, in_force: float | None,
                            max_hr: float | None, ceiling: float | None,
                            s: ThresholdSettings) -> _Candidate | None:
    """``max_hr`` is what hard efforts are judged against. ``ceiling`` is the max heart rate in force: an
    activity whose estimate would be at or above it is not used (a threshold is under the maximum)."""
    idx = _in_window(t.group[group] & np.isfinite(t.hr20), lo, hi)
    if ceiling is not None:
        idx = idx[HR_THRESHOLD_FACTOR * t.hr20[idx] < ceiling]
    if idx.shape[0] == 0:
        return None
    estimates = HR_THRESHOLD_FACTOR * t.hr20[idx]
    hard = _hard(t, idx, estimates, None, 0.0, in_force, max_hr, s)
    return _graded(estimates, hard, s, BASIS_HR_THRESHOLD)


def _robust_max(peaks: FloatArray) -> float:
    """The second highest of three or more peaks (sorted, highest first); the highest of one or two."""
    return float(peaks[1] if peaks.shape[0] >= MAX_HR_MIN_ACTIVITIES else peaks[0])


def _max_hr_candidate(t: _Table, group: str, lo: int, hi: int, in_force: float | None,
                      reference: float | None, s: ThresholdSettings) -> _Candidate | None:
    """Max heart rate: the second highest 5-second peak of the window. ``reference`` is the max heart rate
    hard efforts are judged against (a manual value, or the last witnessed estimate); without one the
    window's own estimate is used, if it is *established*: most of the window's activities must stay
    under 85 % of it. (In an easy-only window every day looks hard against that window's own peak.)"""
    idx = _in_window(t.group[group] & np.isfinite(t.hr5), lo, hi)
    n = int(idx.shape[0])
    if n == 0:
        return None
    peaks = np.sort(t.hr5[idx])[::-1]
    top = _robust_max(peaks)
    efforts = t.hr20[idx]
    known = efforts[np.isfinite(efforts)]
    established = (n >= MAX_HR_MIN_ACTIVITIES and known.shape[0] >= MAX_HR_MIN_ACTIVITIES
                   and float(np.median(known)) <= s.hard_hr_share * top)
    yardstick = reference if reference is not None else (top if established else None)
    with np.errstate(invalid="ignore"):
        hard = np.zeros(n, dtype=bool) if yardstick is None else (efforts >= s.hard_hr_share * yardstick)
        if in_force is not None:
            hard |= t.hr5[idx] >= (1 - s.witness_fraction) * in_force
    hard_peaks = np.sort(t.hr5[idx][hard])[::-1]
    enough_hard = hard_peaks.shape[0] >= MAX_HR_MIN_ACTIVITIES
    notes: tuple[str, ...] = ()
    if not established:
        confidence, notes = Confidence.LOW, (NOTE_NOT_ESTABLISHED,)
    elif peaks[0] - peaks[2] <= MAX_HR_AGREE_BPM:
        confidence = Confidence.HIGH
    else:
        confidence = Confidence.MEDIUM
    return _Candidate(
        top=top, witness=float(peaks[2]) if n >= MAX_HR_MIN_ACTIVITIES else None,
        hard_top=float(hard_peaks[1]) if enough_hard else None,
        hard_witness=float(hard_peaks[2]) if enough_hard else None,
        confidence=confidence, basis=BASIS_MAX_HR, used=n, notes=notes)


def _fit(durations: Sequence[int], speeds: Sequence[float]) -> tuple[float, float, float] | None:
    """Least squares of distance = CS x time + D' on a handful of points. None when it is nonsense."""
    n = len(durations)
    if n < CS_MIN_POINTS:
        return None
    distances = [v * d for v, d in zip(speeds, durations, strict=True)]
    mean_t = sum(durations) / n
    mean_y = sum(distances) / n
    spread = sum((d - mean_t) ** 2 for d in durations)
    if spread <= 0:
        return None
    slope = sum((d - mean_t) * (y - mean_y) for d, y in zip(durations, distances, strict=True)) / spread
    intercept = mean_y - slope * mean_t
    if (not math.isfinite(slope) or slope <= 0 or not CS_MIN_D_PRIME_M <= intercept <= CS_MAX_D_PRIME_M
            or slope >= speeds[-1]):
        return None
    misfit = max(abs(slope + intercept / d - v) / v for v, d in zip(speeds, durations, strict=True))
    if misfit > CS_MAX_MISFIT:
        return None
    return slope, intercept, misfit


@guard(Stage.THRESHOLDS)
def fit_critical_speed(best: Mapping[int, float]) -> tuple[float, float, float] | None:
    """The 2-parameter model, distance = CS x time + D', on the best speeds at 3 to 20 minutes.

    Ordinary least squares on (time, distance). Returns (CS, D', largest misfit), the misfit being the biggest
    relative gap between a best speed and the speed the model gives for that time (CS + D' / time). Returns
    None when the fit is nonsense: fewer than 3 durations, a slope that is not positive, D' outside 20..600 m,
    a misfit over 3 %, or a CS that is not under the speed of the longest effort."""
    expect(isinstance(best, Mapping) and all(is_whole(d) and d > 0 and is_number(v) for d, v in best.items()),
           Stage.THRESHOLDS)
    durations = sorted(d for d in best if best[d] > 0)
    return _fit(durations, [float(best[d]) for d in durations])


def _speed_estimate(bests: Sequence[float], *, fit_only: bool) -> tuple[float, str] | None:
    """Critical speed from the best speeds at ``CS_DURATIONS_S`` (NaN: none): the fit, or when the fit is
    refused 95 % of the best 20 minutes."""
    have = [(d, v) for d, v in zip(CS_DURATIONS_S, bests, strict=True) if v == v and v > 0]
    fit = _fit([d for d, _ in have], [v for _, v in have])
    if fit is not None:
        return fit[0], BASIS_CSS_FIT if fit_only else BASIS_CS_FIT
    twenty = bests[-1]
    if not fit_only and twenty == twenty and twenty > 0:
        return CS_FALLBACK_FACTOR * twenty, BASIS_CS_FALLBACK
    return None


def _speed_with_witness(rows: FloatArray, *, fit_only: bool) -> tuple[float, str, float | None] | None:
    """The estimate from the rows (one per activity, a best speed per duration), and the lowest estimate
    left when one of the activities that hold a best is taken away (None: nothing is left without it)."""
    if rows.shape[0] == 0:
        return None
    filled = np.where(np.isfinite(rows), rows, -np.inf)
    order = np.argsort(-filled, axis=0, kind="stable")
    first = order[0]
    best = filled[first, np.arange(filled.shape[1])]
    second = filled[order[1], np.arange(filled.shape[1])] if rows.shape[0] > 1 \
        else np.full(filled.shape[1], -np.inf)

    def as_list(values: FloatArray) -> list[float]:
        return [float(v) if np.isfinite(v) else math.nan for v in values]

    full = _speed_estimate(as_list(best), fit_only=fit_only)
    if full is None:
        return None
    lowest = math.inf
    for holder in sorted({int(i) for i, v in zip(first, best, strict=True) if np.isfinite(v)}):
        without = _speed_estimate(as_list(np.where(first == holder, second, best)), fit_only=fit_only)
        if without is None:
            return full[0], full[1], None
        lowest = min(lowest, without[0])
    return full[0], full[1], lowest


def _critical_speed_candidate(t: _Table, lo: int, hi: int, in_force: float | None, max_hr: float | None,
                              s: ThresholdSettings) -> _Candidate | None:
    idx = _in_window(t.run_pace & np.isfinite(t.gas).any(axis=1), lo, hi)
    found = _speed_with_witness(t.gas[idx], fit_only=False)
    if found is None:
        return None
    top, basis, witness = found
    with np.errstate(invalid="ignore"):
        own = CS_FALLBACK_FACTOR * t.gas[idx][:, -1]  # what each run alone says, when it has 20 minutes
        hard = _hard(t, idx, own, t.standout_gas[idx], s.standout_speed, in_force, max_hr, s)
    from_hard = _speed_with_witness(t.gas[idx][hard], fit_only=False)
    hard_top = from_hard[0] if from_hard is not None else None
    hard_witness = from_hard[2] if from_hard is not None else None
    agree = 1 + s.witness_fraction
    twenty = int(np.count_nonzero(np.isfinite(t.gas[idx][:, -1])))
    notes: tuple[str, ...] = ()
    if witness is None:  # the estimate hangs on a single run
        confidence, notes = Confidence.LOW, (NOTE_SINGLE_ACTIVITY,)
    elif hard_top is None or hard_top * agree < top:
        confidence, notes = Confidence.LOW, (NOTE_NO_HARD_EFFORT,)
    elif twenty >= 3 and hard_witness is not None and hard_witness * agree >= top:
        confidence = Confidence.HIGH
    else:
        confidence = Confidence.MEDIUM
    return _Candidate(top, witness, hard_top, hard_witness, confidence, basis, int(idx.shape[0]), notes)


def _css_candidate(t: _Table, lo: int, hi: int) -> _Candidate | None:
    """Swim windows include rests at the wall: the estimate is only a suggestion, never above low."""
    idx = _in_window(t.swim_pace & np.isfinite(t.swim).any(axis=1), lo, hi)
    found = _speed_with_witness(t.swim[idx], fit_only=True)
    if found is None:
        return None
    return _Candidate(found[0], found[2], None, None, Confidence.LOW, found[1], int(idx.shape[0]))


# ---------------------------------------------------------------- estimates (no memory)


def _value(c: _Candidate, span: tuple[datetime, datetime], value: float | None = None,
           confidence: Confidence | None = None, notes: tuple[str, ...] | None = None) -> ThresholdValue:
    return ThresholdValue(float(c.top if value is None else value), confidence or c.confidence, c.basis,
                          int(c.used), span[0], span[1], c.notes if notes is None else notes)


@guard(Stage.THRESHOLDS)
def estimate_thresholds(
    curves: Sequence[ActivityCurves],
    as_of: datetime,
    settings: ThresholdSettings | None = None,
    reference: Mapping[str, float] | None = None,
) -> dict[str, ThresholdValue]:
    """The estimates one would make on ``as_of``, from activities that started **before** it (90 days;
    365 for max heart rate), with no memory of earlier weeks: each value is the README's plain rule, and its
    confidence says whether the window shows a hard effort near it. Keys that can't be estimated are left out.
    ``reference`` holds values in force (key -> value): an estimate within 5 % of its reference counts as a
    hard effort, and a reference max heart rate is what heart rates are judged against. Only run and ride
    heart rates are estimated; resting heart rate never is."""
    expect(settings is None or isinstance(settings, ThresholdSettings), Stage.THRESHOLDS)
    expect(reference is None or (isinstance(reference, Mapping) and all(
        isinstance(k, str) and is_number(v) and v > 0 for k, v in reference.items())), Stage.THRESHOLDS)
    s = settings or ThresholdSettings()
    moment = require_aware(as_of, Stage.THRESHOLDS)
    ordered = _ordered(curves)
    table = _Table(ordered)
    given = dict(reference or {})
    week = _Week(table, moment, s)
    out: dict[str, ThresholdValue] = {}
    max_hr: dict[str, float | None] = {}
    for group in ESTIMATED_HR_GROUPS:
        key = hr_key(group, "max_hr")
        found = week.max_hr(group, given.get(key), given.get(key))
        if found is not None:
            out[key] = _value(found, week.long_span)
        own = found.top if found is not None and found.confidence is not Confidence.LOW else None
        max_hr[group] = given.get(key, own)
        key = hr_key(group, "threshold_hr")
        ceiling = given.get(hr_key(group, "max_hr"), found.top if found is not None else None)
        thr = week.threshold_hr(group, given.get(key), max_hr[group], ceiling)
        if thr is not None:
            out[key] = _value(thr, week.short_span)
    for key, candidate in ((KEY_FTP, week.ftp(given.get(KEY_FTP), max_hr["ride"])),
                           (KEY_CRITICAL_SPEED, week.critical_speed(given.get(KEY_CRITICAL_SPEED),
                                                                    max_hr["run"])),
                           (KEY_CSS, week.css())):
        if candidate is not None:
            out[key] = _value(candidate, week.short_span)
    return out


def _ordered(curves: Sequence[ActivityCurves]) -> list[ActivityCurves]:
    expect(isinstance(curves, (list, tuple)) and all(isinstance(c, ActivityCurves) for c in curves),
           Stage.THRESHOLDS)
    return sorted(curves, key=lambda c: c.start)


class _Week:
    """The windows of one evaluation date, and the candidates they give."""

    def __init__(self, table: _Table, moment: datetime, s: ThresholdSettings) -> None:
        self.t, self.s = table, s
        self.hi = bisect_left(table.starts, moment)
        self.short_span = (moment - timedelta(days=s.window_days), moment)
        self.long_span = (moment - timedelta(days=s.max_hr_window_days), moment)
        self.lo = bisect_left(table.starts, self.short_span[0])
        self.long_lo = bisect_left(table.starts, self.long_span[0])

    def max_hr(self, group: str, in_force: float | None, reference: float | None) -> _Candidate | None:
        return _max_hr_candidate(self.t, group, self.long_lo, self.hi, in_force, reference, self.s)

    def threshold_hr(self, group: str, in_force: float | None, max_hr: float | None,
                     ceiling: float | None) -> _Candidate | None:
        return _threshold_hr_candidate(self.t, group, self.lo, self.hi, in_force, max_hr, ceiling, self.s)

    def ftp(self, in_force: float | None, max_hr: float | None) -> _Candidate | None:
        return _ftp_candidate(self.t, self.lo, self.hi, in_force, max_hr, self.s)

    def critical_speed(self, in_force: float | None, max_hr: float | None) -> _Candidate | None:
        return _critical_speed_candidate(self.t, self.lo, self.hi, in_force, max_hr, self.s)

    def css(self) -> _Candidate | None:
        return _css_candidate(self.t, self.lo, self.hi)


# ---------------------------------------------------------------- history


@dataclass(frozen=True)
class _Held:
    """A value in force, with what the weekly update has to remember about it.

    ``anchor``: the last level that had a second witness (or was a first value, or was held after its window
    emptied). One activity alone may lift the value 5 % over the anchor, once.
    ``short_weeks``, ``short_level``: how many weekly estimates in a row fell short of the value with a hard
    effort behind them, and the level they agree on."""

    value: ThresholdValue
    anchor: float
    short_weeks: int = 0
    short_level: float = 0.0

    def settled(self, anchor: float) -> _Held:
        """The same value, with this anchor and no count of short weeks (itself when nothing changes)."""
        if self.anchor == anchor and self.short_weeks == 0:
            return self
        return _Held(self.value, anchor)


def _update(key: str, held: _Held | None, c: _Candidate | None, span: tuple[datetime, datetime],
            s: ThresholdSettings) -> _Held | None:
    """The value in force after one week's candidate (the README, "Rises and holds").

    Returns an object with the same ``value`` when the value does not change."""
    if c is None:
        return held  # a window with no data at all keeps the last value
    if held is None:
        if c.confidence is Confidence.LOW:
            return None  # no evidence of a hard effort (or a single run): nothing enters
        return _Held(_value(c, span), c.top)
    current = held.value.value
    noise = s.noise_bpm if key.endswith("_hr") else s.noise_fraction * current
    agree = 1 + s.witness_fraction
    confidence = c.confidence if c.confidence is not Confidence.LOW else Confidence.MEDIUM

    if c.top >= current + noise:  # a rise
        if c.witness is not None and c.witness * agree >= c.top:  # it stands without its best activity
            return _Held(_value(c, span, confidence=confidence, notes=()), c.top)
        capped = min(c.top, agree * max(held.anchor, c.witness or 0.0))  # one activity alone: a small step
        if capped >= current + noise:
            notes = (NOTE_SINGLE_ACTIVITY,) if capped == c.top else (NOTE_SINGLE_ACTIVITY, NOTE_RISE_CAPPED)
            return _Held(_value(c, span, capped, confidence, notes), held.anchor)
        return held.settled(held.anchor)

    if c.top <= current - noise:  # nothing in the window reaches the value any more
        # Easy weeks say nothing. The value comes down only when the best of the window is a hard effort.
        backed = c.hard_top is not None and c.hard_top * agree >= c.top
        if not backed:
            return held.settled(current)
        pair = c.hard_witness is not None and c.hard_top is not None and c.hard_witness * agree >= c.hard_top
        same = (held.short_weeks > 0 and held.short_level <= c.top * agree
                and c.top <= held.short_level * agree)
        weeks = held.short_weeks + 1 if same else 1
        if pair or weeks >= s.hold_end_weeks:
            return _Held(_value(c, span, confidence=confidence, notes=()), c.top)
        return _Held(held.value, current, weeks, held.short_level if same else c.top)

    # within the noise of the value: nothing to change
    witnessed = c.witness is not None and c.witness >= current - noise
    return held.settled(current if witnessed else held.anchor)


def _first_monday_after(moment: datetime) -> datetime:
    """Monday 00:00 UTC strictly after ``moment``. (The athlete's own time zone comes in step 5b.)"""
    day = moment.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    monday = day - timedelta(days=day.weekday())
    return monday + timedelta(days=7)


def _manual_at(manual: Mapping[str, list[ManualEntry]], key: str, moment: datetime) -> float | None:
    value: float | None = None
    for entry in manual.get(key, ()):
        if entry.valid_from <= moment:
            value = entry.value
    return value


def _estimated_entries(ordered: Sequence[ActivityCurves], s: ThresholdSettings,
                       manual: Mapping[str, list[ManualEntry]]) -> list[
        tuple[datetime, dict[str, ThresholdValue]]]:
    """The estimated values over time: (valid_from, values) entries, the first one back-dated."""
    if not ordered:
        return []
    table = _Table(ordered)
    first, last = table.starts[0], table.starts[-1]
    entries: list[tuple[datetime, dict[str, ThresholdValue]]] = []
    state: dict[str, _Held] = {}
    moment = _first_monday_after(first)
    while True:
        week = _Week(table, moment, s)
        before = {key: held.value for key, held in state.items()}

        def step(key: str, candidate: _Candidate | None, span: tuple[datetime, datetime],
                 state: dict[str, _Held] = state) -> None:
            after = _update(key, state.get(key), candidate, span, s)
            if after is not None:
                state[key] = after

        def in_force(key: str, state: dict[str, _Held] = state) -> float | None:
            return state[key].value.value if key in state else None

        max_hr: dict[str, float | None] = {}
        for group in ESTIMATED_HR_GROUPS:
            key = hr_key(group, "max_hr")
            typed = _manual_at(manual, key, moment)
            anchor = state[key].anchor if key in state else None
            step(key, week.max_hr(group, in_force(key), typed if typed is not None else anchor),
                 week.long_span)
            # what hard efforts are judged against: a typed-in max, else the last witnessed estimate
            max_hr[group] = typed if typed is not None else (state[key].anchor if key in state else None)
            ceiling = typed if typed is not None else in_force(key)
            key = hr_key(group, "threshold_hr")
            step(key, week.threshold_hr(group, in_force(key), max_hr[group], ceiling), week.short_span)
        step(KEY_FTP, week.ftp(in_force(KEY_FTP), max_hr["ride"]), week.short_span)
        step(KEY_CRITICAL_SPEED, week.critical_speed(in_force(KEY_CRITICAL_SPEED), max_hr["run"]),
             week.short_span)

        first_time = {key: replace(held.value, notes=(*held.value.notes, NOTE_BACK_DATED))
                      for key, held in state.items() if key not in before}
        changed = any(key in before and held.value is not before[key] for key, held in state.items())
        if first_time or changed:
            for key, value in first_time.items():
                state[key] = _Held(value, state[key].anchor)
            if not entries:
                entries.append((first, dict(first_time)))
            else:
                for _, values in entries:  # a value first found now is also true for every earlier entry
                    values.update(first_time)
            if changed:
                entries.append((moment, {key: held.value for key, held in state.items()}))
        if moment > last:
            break
        moment += timedelta(days=7)
    return entries


def _weaker(threshold: ThresholdValue, maximum: ThresholdValue) -> str:
    """Which of a threshold heart rate and a max heart rate that don't fit together is left out: "thr" or
    "max". A typed-in value stays; of two estimates the less sure goes, then the older, then the threshold."""
    if _is_manual(threshold) != _is_manual(maximum):
        return "max" if _is_manual(threshold) else "thr"
    if threshold.confidence.rank != maximum.confidence.rank:
        return "thr" if threshold.confidence.rank < maximum.confidence.rank else "max"
    if threshold.window_to is not None and maximum.window_to is not None \
            and maximum.window_to < threshold.window_to:
        return "max"
    return "thr"


def _keep_order(values: dict[str, ThresholdValue]) -> None:
    """In a set, the threshold heart rate of a group is below its max heart rate. Two typed-in values that
    break this are refused; otherwise the weaker one is left out for as long as they don't fit."""
    for group in HR_GROUPS:
        thr_key, max_key = hr_key(group, "threshold_hr"), hr_key(group, "max_hr")
        threshold, maximum = values.get(thr_key), values.get(max_key)
        if threshold is None or maximum is None or threshold.value < maximum.value:
            continue
        if _is_manual(threshold) and _is_manual(maximum):
            raise EngineError(ErrorCode.INVALID_INPUT, Stage.THRESHOLDS)
        del values[thr_key if _weaker(threshold, maximum) == "thr" else max_key]


@guard(Stage.THRESHOLDS)
def build_history(
    curves: Sequence[ActivityCurves],
    manual: ManualThresholds | None = None,
    settings: ThresholdSettings | None = None,
) -> ThresholdHistory:
    """The thresholds over time, from the curves of all activities (any order) and the manual values."""
    expect((manual is None or isinstance(manual, ManualThresholds))
           and (settings is None or isinstance(settings, ThresholdSettings)), Stage.THRESHOLDS)
    s = settings or ThresholdSettings()
    ordered = _ordered(curves)
    manual_by_key: dict[str, list[ManualEntry]] = {}
    for entry in sorted((manual or ManualThresholds()).entries, key=lambda e: e.valid_from):
        manual_by_key.setdefault(entry.key, []).append(entry)
    entries = _estimated_entries(ordered, s, manual_by_key)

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
        _keep_order(values)
        signature = tuple(sorted((k, v.value, v.basis, v.confidence.value) for k, v in values.items()))
        if signature == previous:
            continue
        previous = signature
        dated_back = first_estimated is not None and moment == first_estimated
        sets.append(ThresholdSet(moment, bool(dated_back), values))
    return ThresholdHistory(tuple(sets), s.assumed_resting_hr, ENGINE_VERSION)
