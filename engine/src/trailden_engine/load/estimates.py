"""What the activities of one window say about each threshold: the estimates behind the suggestions.

An estimate is made for an instant from the activities that started **before** it: the last 90 days, 365 for
max heart rate. The rules, one per value, are in the README.

The suggestions make theirs for the athlete's own Mondays (00:00 in his home time zone) and count whole
**local days**: a workout is in a window when its local day (``trailden_engine.days.local_day``: the offset
its watch recorded, else the home zone) is one of the 90 (365) days before that Monday (``Table.window``).

**The value of an estimate depends on nothing but those activities.** Not on earlier estimates, and not on the
thresholds in force. The values the athlete set are used for one thing only: to say how sure the estimate is,
i.e. whether the window shows a **hard effort** near it (``_hard``):

- an activity with a usable heart rate, when he has set a max heart rate to hold it against: the best 20
  minutes (the longest of 10, 5, 3 when the activity has no 20-minute value) at or over 85 % of that max;
- without that verdict, the shape: the best effort stood out from the rest of its activity;
- either way, an estimate within 5 % of the value he set (or above it) is a hard effort.

An estimate with no hard effort near it has low confidence, and low is never suggested. What the estimator
doubts but can't rule out is said in ``warnings`` (fixed codes), and ``evidence`` lists the activities the
value rests on, each with its start instant and the numbers that count, and nothing else from the file.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

import numpy as np
import numpy.typing as npt

from trailden_engine.days import local_day
from trailden_engine.errors import Stage
from trailden_engine.load.codes import ESTIMATED_HR_GROUPS, Confidence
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
from trailden_engine.load.thresholds import (
    ALL_KEYS,
    KEY_CRITICAL_SPEED,
    KEY_CSS,
    KEY_FTP,
    ThresholdHistory,
    ThresholdSettings,
    ThresholdValue,
    hr_key,
)
from trailden_engine.model import BoolArray, FloatArray

BASIS_FTP = "best_20min_power_x095"
BASIS_CS_FIT = "critical_speed_2param_3to20min"
BASIS_CS_FALLBACK = "best_20min_speed_x095"
BASIS_CSS_FIT = "css_2param_speed_stream"
BASIS_HR_THRESHOLD = "best_20min_hr_x095"
BASIS_MAX_HR = "robust_max_5s_hr"

# Why an estimate is low (never suggested) ...
WARN_NO_HARD_EFFORT = "no_hard_effort"  # nothing in the window shows a hard effort near the estimate
WARN_NOT_ESTABLISHED = "not_established"  # a "max" heart rate that most activities come close to
WARN_SWIM_RESTS = "swim_rests_in_windows"  # a swim window holds the rests at the wall: never above low
# ... and what to look at in one that is suggested.
WARN_SINGLE_ACTIVITY = "single_activity"  # the value rests on one activity: no second one within 5 %
WARN_HR_SPIKE = "possible_hr_spike"  # the two highest peaks stand more than 5 bpm above every other activity
WARN_SHORT_HR_WINDOW = "short_hr_window"  # "hard" was judged on under 20 minutes of heart rate (pauses)
WARN_CADENCE_LOCK = "cadence_lock_nearby"  # a run in the window had its heart rate locked to the step rate
WARN_GPX_ALTITUDE = "gpx_altitude"  # a run it rests on took its grade from GPS height: its pace reads fast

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
EVIDENCE_MAX = 5  # at most this many activities are listed behind a value

# The names of the numbers in the evidence.
NUM_POWER_20MIN = "best_20min_power_w"
NUM_HR_20MIN = "best_20min_hr_bpm"
NUM_HR_SHORT = "best_hr_bpm"  # with NUM_HR_SHORT_S: the best heart rate over the longest window under 20 min
NUM_HR_SHORT_S = "best_hr_window_s"
NUM_HR_PEAK = "peak_5s_hr_bpm"
NUM_STANDOUT = "standout_ratio"  # the best effort over the median of the rest of the activity
NUM_SPEED: dict[int, str] = {d: f"best_{d // 60}min_speed_mps" for d in CS_DURATIONS_S}


@dataclass(frozen=True)
class Evidence:
    """One activity a value rests on: when it started and the numbers that count. Nothing else of the file."""

    start: datetime
    family: str
    numbers: dict[str, float]  # by NUM_*
    hard: bool  # it counts as a hard effort (max heart rate: not judged, always False)
    notes: tuple[str, ...] = ()  # WARN_* that are about this activity

    def __post_init__(self) -> None:
        expect(is_aware(self.start) and isinstance(self.family, str) and isinstance(self.numbers, dict)
               and all(isinstance(k, str) and is_number(v) for k, v in self.numbers.items())
               and isinstance(self.hard, bool) and is_text_tuple(self.notes), Stage.THRESHOLDS)

    def to_dict(self) -> dict[str, Any]:
        return {"start": iso(self.start), "family": self.family,
                "numbers": {k: finite(v) for k, v in sorted(self.numbers.items())},
                "hard": bool(self.hard), "notes": list(self.notes)}

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> Evidence:
        return Evidence(
            start=parse_iso(data["start"], Stage.THRESHOLDS), family=req_str(data["family"]),
            numbers={req_str(k): req_float(v) for k, v in data["numbers"].items()},
            hard=req_bool(data["hard"]), notes=tuple(req_str(n) for n in data["notes"]))


@dataclass(frozen=True)
class Estimate:
    """What the window before ``window_to`` says about one value."""

    key: str
    value: float
    confidence: Confidence
    basis: str  # BASIS_*
    warnings: tuple[str, ...]  # WARN_*
    evidence: tuple[Evidence, ...]  # the activities the value rests on, the most telling first
    activities_used: int  # how many activities of the window had a value to offer
    window_from: datetime
    window_to: datetime

    def __post_init__(self) -> None:
        expect(isinstance(self.key, str) and self.key in ALL_KEYS and is_number(self.value) and self.value > 0
               and isinstance(self.confidence, Confidence) and isinstance(self.basis, str)
               and is_text_tuple(self.warnings) and isinstance(self.evidence, tuple)
               and all(isinstance(e, Evidence) for e in self.evidence) and is_whole(self.activities_used)
               and self.activities_used >= 0 and is_aware(self.window_from) and is_aware(self.window_to),
               Stage.THRESHOLDS)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "value": finite(self.value), "confidence": self.confidence.value,
            "basis": self.basis, "warnings": list(self.warnings),
            "evidence": [e.to_dict() for e in self.evidence], "activities_used": int(self.activities_used),
            "window_from": iso(self.window_from), "window_to": iso(self.window_to),
        }

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> Estimate:
        return Estimate(
            key=req_str(data["key"]), value=req_float(data["value"]),
            confidence=Confidence(req_str(data["confidence"])), basis=req_str(data["basis"]),
            warnings=tuple(req_str(w) for w in data["warnings"]),
            evidence=tuple(Evidence.from_dict(e) for e in data["evidence"]),
            activities_used=req_int(data["activities_used"]),
            window_from=parse_iso(data["window_from"], Stage.THRESHOLDS),
            window_to=parse_iso(data["window_to"], Stage.THRESHOLDS))


# ---------------------------------------------------------------- the activities, as a table


def _column(curves: Sequence[ActivityCurves], channel: str, duration: int) -> FloatArray:
    out: FloatArray = np.full(len(curves), np.nan)
    for i, c in enumerate(curves):
        curve = c.curves.get(channel)
        value = curve.value_at(duration) if curve is not None else None
        if value is not None:
            out[i] = value
    return out


def ordered_curves(curves: Sequence[ActivityCurves]) -> list[ActivityCurves]:
    expect(isinstance(curves, (list, tuple)) and all(isinstance(c, ActivityCurves) for c in curves),
           Stage.THRESHOLDS)
    return sorted(curves, key=lambda c: c.start)


class Table:
    """The numbers the estimates need from each activity, as arrays in which a window is a slice.

    Without ``home`` the rows are in start order and a window is cut by the start **instants**
    (``estimate_thresholds``). With ``home`` (the athlete's home time zone) every activity counts on its
    **local day** (``trailden_engine.days.local_day``): the rows are in day order, then start order, and a
    window is a number of whole days (the suggestions)."""

    def __init__(self, ordered: Sequence[ActivityCurves], home: tzinfo | None = None) -> None:
        self.home = home
        self.days: list[date] | None = None
        if home is not None:
            by_day = sorted(((local_day(c.start, c.utc_offset_min, home), c) for c in ordered),
                            key=lambda pair: pair[0])  # stable: activities of one day stay in start order
            self.days = [day for day, _ in by_day]
            ordered = [c for _, c in by_day]
        self.starts = [c.start for c in ordered]
        self.first_start = min(self.starts) if self.starts else None  # the earliest instant, in any order
        self.families = [c.family for c in ordered]

        def flag(values: Sequence[bool]) -> BoolArray:
            return np.array(values, dtype=bool)

        self.ride = flag([c.family == "ride" for c in ordered])
        self.run_pace = flag([c.family == "run" and c.pace_excluded is None for c in ordered])
        self.swim_pace = flag([c.family == "swim" and c.pace_excluded is None for c in ordered])
        self.gpx = flag([c.gpx_altitude for c in ordered])
        self.locked_run = flag([c.family == "run" and c.hr_cadence_lock for c in ordered])
        # heart rate that may be used: of the group, and not suspected of following the step rate
        clean_hr = flag([not c.hr_cadence_lock for c in ordered])
        self.group: dict[str, BoolArray] = {
            g: flag([c.hr_group == g for c in ordered]) & clean_hr for g in ESTIMATED_HR_GROUPS}
        self.p20 = _column(ordered, CHANNEL_POWER, 1200)
        self.hr5 = np.where(clean_hr, _column(ordered, CHANNEL_HR, 5), np.nan)
        self.hr20 = np.where(clean_hr, _column(ordered, CHANNEL_HR, 1200), np.nan)
        effort = self.hr20.copy()
        effort_s: FloatArray = np.where(np.isfinite(effort), float(HR_EFFORT_DURATIONS_S[0]), np.nan)
        for duration in HR_EFFORT_DURATIONS_S[1:]:
            shorter = np.where(clean_hr, _column(ordered, CHANNEL_HR, duration), np.nan)
            take = np.isnan(effort) & np.isfinite(shorter)
            effort = np.where(take, shorter, effort)
            effort_s = np.where(take, float(duration), effort_s)
        self.hr_effort: FloatArray = effort  # the best heart rate over the longest of 20, 10, 5, 3 minutes
        self.hr_effort_s: FloatArray = effort_s
        self.gas = np.column_stack([_column(ordered, CHANNEL_GAS, d) for d in CS_DURATIONS_S]) \
            if ordered else np.zeros((0, len(CS_DURATIONS_S)))
        self.swim = np.column_stack([_column(ordered, CHANNEL_SWIM, d) for d in CS_DURATIONS_S]) \
            if ordered else np.zeros((0, len(CS_DURATIONS_S)))
        self.standout_power: FloatArray = np.array(
            [c.standout.get(CHANNEL_POWER, np.nan) for c in ordered], dtype=np.float64)
        self.standout_gas: FloatArray = np.array(
            [c.standout.get(CHANNEL_GAS, np.nan) for c in ordered], dtype=np.float64)

    def window(self, moment: datetime, days: int) -> tuple[int, int, datetime]:
        """The rows ``[lo, hi)`` of the window of ``days`` days that ends at ``moment``, and the instant the
        window starts.

        By instant: the activities that started in the ``days`` x 24 hours before ``moment``. By local day
        (``moment`` is then a midnight in the home zone): the activities whose local day is one of the
        ``days`` days before the day that starts at ``moment``."""
        if self.days is None or self.home is None:
            start = moment - timedelta(days=days)
            return bisect_left(self.starts, start), bisect_left(self.starts, moment), start
        last = local_day(moment, None, self.home)
        first = last - timedelta(days=days)
        return bisect_left(self.days, first), bisect_left(self.days, last), start_of_day(first, self.home)


def start_of_day(day: date, home: tzinfo) -> datetime:
    """The instant (UTC) at which ``day`` starts in the zone ``home``: 00:00 on the clock there. On a day
    whose midnight the clocks skip, it is the first instant of that day."""
    return datetime.combine(day, time.min, tzinfo=home).astimezone(UTC)


# ---------------------------------------------------------------- one window's candidate for one value


@dataclass(frozen=True)
class Candidate:
    """What one window says about one value, before any evidence is written out."""

    value: float
    confidence: Confidence
    basis: str
    used: int
    warnings: tuple[str, ...]
    rows: tuple[tuple[int, bool, bool], ...]  # the activities behind it: (index in the table, hard, short)
    numbers: tuple[str, ...]  # which NUM_* to show for them
    span: tuple[datetime, datetime]

    def rank(self) -> tuple[int, int]:
        """How well supported it is: surer first, then fewer warnings."""
        return self.confidence.rank, -len(self.warnings)


def _hard(t: Table, idx: npt.NDArray[np.int64], estimates: FloatArray, standout: FloatArray | None,
          standout_limit: float, in_force: float | None, max_hr: float | None,
          s: ThresholdSettings) -> tuple[BoolArray, BoolArray]:
    """Which of the activities ``idx`` show a hard effort (the module text), and for which of them that
    rests on a heart-rate window under 20 minutes alone. ``in_force`` and ``max_hr`` are values the athlete
    set (None: he set none)."""
    with np.errstate(invalid="ignore"):
        heart = t.hr_effort[idx]
        judged = np.isfinite(heart) & (max_hr is not None)
        by_heart = judged & (heart >= s.hard_hr_share * (max_hr or 0.0))
        by_shape = ~judged & (standout >= standout_limit) if standout is not None else np.zeros_like(judged)
        near = estimates >= (1 - s.witness_fraction) * in_force if in_force is not None \
            else np.zeros_like(judged)
        hard: BoolArray = by_heart | by_shape | near
        short: BoolArray = by_heart & ~near & (t.hr_effort_s[idx] < HR_EFFORT_DURATIONS_S[0])
    return hard, short


def _in_window(mask: BoolArray, lo: int, hi: int) -> npt.NDArray[np.int64]:
    found: npt.NDArray[np.int64] = np.flatnonzero(mask[lo:hi]) + lo
    return found


def _graded(idx: npt.NDArray[np.int64], estimates: FloatArray, hard: BoolArray, short: BoolArray,
            s: ThresholdSettings, basis: str, numbers: tuple[str, ...], span: tuple[datetime, datetime],
            extra: tuple[str, ...] = ()) -> Candidate:
    """A candidate from one estimate per activity (FTP, threshold heart rate): the best one; its confidence
    from the hard efforts within 5 % of it; and ``single_activity`` when no second activity is within 5 %."""
    order = np.argsort(-estimates, kind="stable")
    top = float(estimates[order[0]])
    near = estimates * (1 + s.witness_fraction) >= top
    near_hard = int(np.count_nonzero(hard & near))
    if near_hard >= 2 and order.shape[0] >= 3:
        confidence = Confidence.HIGH
    elif near_hard >= 1:
        confidence = Confidence.MEDIUM
    else:
        confidence = Confidence.LOW
    warnings: list[str] = []
    if confidence is Confidence.LOW:
        warnings.append(WARN_NO_HARD_EFFORT)
    else:
        if int(np.count_nonzero(near)) < 2:
            warnings.append(WARN_SINGLE_ACTIVITY)
        if bool(np.any(short & hard & near)):
            warnings.append(WARN_SHORT_HR_WINDOW)
    rows = tuple((int(idx[j]), bool(hard[j]), bool(short[j])) for j in order[:EVIDENCE_MAX] if near[j])
    return Candidate(top, confidence, basis, int(order.shape[0]), (*warnings, *extra), rows, numbers, span)


def _ftp_candidate(t: Table, lo: int, hi: int, in_force: float | None, max_hr: float | None,
                   s: ThresholdSettings, span: tuple[datetime, datetime]) -> Candidate | None:
    idx = _in_window(t.ride & np.isfinite(t.p20), lo, hi)
    if idx.shape[0] == 0:
        return None
    estimates = FTP_FACTOR * t.p20[idx]
    hard, short = _hard(t, idx, estimates, t.standout_power[idx], s.standout_power, in_force, max_hr, s)
    return _graded(idx, estimates, hard, short, s, BASIS_FTP, (NUM_POWER_20MIN, NUM_HR_20MIN, NUM_STANDOUT),
                   span)


def _lock_warning(t: Table, group: str, lo: int, hi: int) -> tuple[str, ...]:
    return (WARN_CADENCE_LOCK,) if group == "run" and bool(t.locked_run[lo:hi].any()) else ()


def _threshold_hr_candidate(t: Table, group: str, lo: int, hi: int, in_force: float | None,
                            max_hr: float | None, s: ThresholdSettings,
                            span: tuple[datetime, datetime]) -> Candidate | None:
    """``max_hr`` is the max heart rate the athlete set: without one, nothing says a heart rate was hard."""
    idx = _in_window(t.group[group] & np.isfinite(t.hr20), lo, hi)
    if idx.shape[0] == 0:
        return None
    estimates = HR_THRESHOLD_FACTOR * t.hr20[idx]
    hard, short = _hard(t, idx, estimates, None, 0.0, in_force, max_hr, s)
    return _graded(idx, estimates, hard, short, s, BASIS_HR_THRESHOLD, (NUM_HR_20MIN, NUM_HR_PEAK), span,
                   _lock_warning(t, group, lo, hi))


def _max_hr_candidate(t: Table, group: str, lo: int, hi: int, s: ThresholdSettings,
                      span: tuple[datetime, datetime]) -> Candidate | None:
    """Max heart rate: the second highest 5-second peak of the window (the highest of one or two). It is
    *established* when most of the window's activities stay under 85 % of it: in an easy-only window every
    day comes close to that window's own peak, and such a "max" is low."""
    idx = _in_window(t.group[group] & np.isfinite(t.hr5), lo, hi)
    n = int(idx.shape[0])
    if n == 0:
        return None
    order = np.argsort(-t.hr5[idx], kind="stable")
    peaks = t.hr5[idx][order]
    top = float(peaks[1] if n >= MAX_HR_MIN_ACTIVITIES else peaks[0])
    efforts = t.hr20[idx]
    known = efforts[np.isfinite(efforts)]
    established = (n >= MAX_HR_MIN_ACTIVITIES and known.shape[0] >= MAX_HR_MIN_ACTIVITIES
                   and float(np.median(known)) <= s.hard_hr_share * top)
    warnings: list[str] = []
    if not established:
        confidence = Confidence.LOW
        warnings.append(WARN_NOT_ESTABLISHED)
    else:
        confidence = Confidence.HIGH if peaks[0] - peaks[2] <= MAX_HR_AGREE_BPM else Confidence.MEDIUM
        if top - peaks[2] > MAX_HR_AGREE_BPM:
            warnings.append(WARN_HR_SPIKE)
    warnings.extend(_lock_warning(t, group, lo, hi))
    rows = tuple((int(idx[j]), False, False) for j in order[:MAX_HR_MIN_ACTIVITIES])
    numbers = (NUM_HR_PEAK, NUM_HR_20MIN)
    return Candidate(top, confidence, BASIS_MAX_HR, n, tuple(warnings), rows, numbers, span)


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


def _speed_with_witness(rows: FloatArray, *, fit_only: bool) -> tuple[float, str, float | None,
                                                                      tuple[int, ...]] | None:
    """The estimate from the rows (one per activity, a best speed per duration); the lowest estimate left
    when one of the activities that hold a best is taken away (None: nothing is left without it); and the
    rows that hold a best."""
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
    holders = tuple(sorted({int(i) for i, v in zip(first, best, strict=True) if np.isfinite(v)}))
    lowest = math.inf
    for holder in holders:
        without = _speed_estimate(as_list(np.where(first == holder, second, best)), fit_only=fit_only)
        if without is None:
            return full[0], full[1], None, holders
        lowest = min(lowest, without[0])
    return full[0], full[1], lowest, holders


def _critical_speed_candidate(t: Table, lo: int, hi: int, in_force: float | None, max_hr: float | None,
                              s: ThresholdSettings, span: tuple[datetime, datetime]) -> Candidate | None:
    idx = _in_window(t.run_pace & np.isfinite(t.gas).any(axis=1), lo, hi)
    found = _speed_with_witness(t.gas[idx], fit_only=False)
    if found is None:
        return None
    top, basis, witness, holders = found
    with np.errstate(invalid="ignore"):
        own = CS_FALLBACK_FACTOR * t.gas[idx][:, -1]  # what each run alone says, when it has 20 minutes
        hard, short = _hard(t, idx, own, t.standout_gas[idx], s.standout_speed, in_force, max_hr, s)
    from_hard = _speed_with_witness(t.gas[idx][hard], fit_only=False)
    hard_top = from_hard[0] if from_hard is not None else None
    hard_witness = from_hard[2] if from_hard is not None else None
    agree = 1 + s.witness_fraction
    twenty = int(np.count_nonzero(np.isfinite(t.gas[idx][:, -1])))
    warnings: list[str] = []
    if witness is None:  # the estimate hangs on a single run: nothing is left without it
        confidence = Confidence.LOW
        warnings.append(WARN_SINGLE_ACTIVITY)
    elif hard_top is None or hard_top * agree < top:
        confidence = Confidence.LOW
        warnings.append(WARN_NO_HARD_EFFORT)
    else:
        high = twenty >= 3 and hard_witness is not None and hard_witness * agree >= top
        confidence = Confidence.HIGH if high else Confidence.MEDIUM
        if witness * agree < top:  # without one of its runs the estimate is more than 5 % lower
            warnings.append(WARN_SINGLE_ACTIVITY)
        if any(hard[j] and short[j] for j in holders):
            warnings.append(WARN_SHORT_HR_WINDOW)
    if any(t.gpx[idx[j]] for j in holders):
        warnings.append(WARN_GPX_ALTITUDE)
    rows = tuple((int(idx[j]), bool(hard[j]), bool(short[j])) for j in holders[:EVIDENCE_MAX])
    numbers = (*NUM_SPEED.values(), NUM_HR_20MIN, NUM_STANDOUT)
    return Candidate(top, confidence, basis, int(idx.shape[0]), tuple(warnings), rows, numbers, span)


def _css_candidate(t: Table, lo: int, hi: int, span: tuple[datetime, datetime]) -> Candidate | None:
    """Swim windows include rests at the wall: the estimate is never above low, so it is never suggested."""
    idx = _in_window(t.swim_pace & np.isfinite(t.swim).any(axis=1), lo, hi)
    found = _speed_with_witness(t.swim[idx], fit_only=True)
    if found is None:
        return None
    return Candidate(found[0], Confidence.LOW, found[1], int(idx.shape[0]), (WARN_SWIM_RESTS,), (), (), span)


def week_candidates(t: Table, moment: datetime, set_by_him: Mapping[str, ThresholdValue],
                    s: ThresholdSettings) -> dict[str, Candidate]:
    """Every value's candidate for the windows that end at ``moment``, in the order of ``ALL_KEYS``.
    ``set_by_him`` holds the values the athlete set that are in force at ``moment``: they only tell which
    efforts count as hard (see the module text). Keys that can't be estimated are left out.

    What is in a window is the table's rule (``Table.window``): by start instant, or by local day."""
    lo, hi, short_from = t.window(moment, s.window_days)
    long_lo, _, long_from = t.window(moment, s.max_hr_window_days)
    short_span = (short_from, moment)
    long_span = (long_from, moment)

    def his(key: str) -> float | None:
        found = set_by_him.get(key)
        return found.value if found is not None else None

    out: dict[str, Candidate | None] = {
        KEY_FTP: _ftp_candidate(t, lo, hi, his(KEY_FTP), his(hr_key("ride", "max_hr")), s, short_span),
        KEY_CRITICAL_SPEED: _critical_speed_candidate(
            t, lo, hi, his(KEY_CRITICAL_SPEED), his(hr_key("run", "max_hr")), s, short_span),
        KEY_CSS: _css_candidate(t, lo, hi, short_span),
    }
    for group in ESTIMATED_HR_GROUPS:
        max_key, thr_key = hr_key(group, "max_hr"), hr_key(group, "threshold_hr")
        out[thr_key] = _threshold_hr_candidate(t, group, lo, hi, his(thr_key), his(max_key), s, short_span)
        out[max_key] = _max_hr_candidate(t, group, long_lo, hi, s, long_span)
    return {key: found for key in ALL_KEYS if (found := out.get(key)) is not None}


def _numbers(t: Table, i: int, names: Sequence[str], short: bool) -> dict[str, float]:
    """The numbers of activity ``i`` that are asked for and that it has."""
    values: dict[str, float] = {
        NUM_POWER_20MIN: float(t.p20[i]), NUM_HR_20MIN: float(t.hr20[i]), NUM_HR_PEAK: float(t.hr5[i]),
        NUM_STANDOUT: float(t.standout_power[i] if t.ride[i] else t.standout_gas[i]),
    }
    for column, duration in enumerate(CS_DURATIONS_S):
        values[NUM_SPEED[duration]] = float(t.gas[i, column])
    out = {name: values[name] for name in names if math.isfinite(values[name])}
    if short and NUM_HR_20MIN in names:  # judged on a shorter window: say which, and what it read
        out[NUM_HR_SHORT] = float(t.hr_effort[i])
        out[NUM_HR_SHORT_S] = float(t.hr_effort_s[i])
    return out


def estimate_of(t: Table, key: str, c: Candidate) -> Estimate:
    """A candidate with its evidence written out."""
    def notes(i: int, hard: bool, short: bool) -> tuple[str, ...]:
        found = ((WARN_SHORT_HR_WINDOW, short and hard),
                 (WARN_GPX_ALTITUDE, bool(t.gpx[i]) and key == KEY_CRITICAL_SPEED))
        return tuple(code for code, applies in found if applies)

    evidence = tuple(
        Evidence(t.starts[i], t.families[i], _numbers(t, i, c.numbers, short), hard, notes(i, hard, short))
        for i, hard, short in c.rows)
    return Estimate(key, float(c.value), c.confidence, c.basis, c.warnings, evidence, int(c.used),
                    c.span[0], c.span[1])


@guard(Stage.THRESHOLDS)
def estimate_thresholds(
    curves: Sequence[ActivityCurves],
    as_of: datetime,
    history: ThresholdHistory | None = None,
    settings: ThresholdSettings | None = None,
) -> dict[str, Estimate]:
    """What the activities that started **before** ``as_of`` say about each value (90 days; 365 for max heart
    rate), whether or not it would be suggested: low-confidence estimates are in it too, with the reason.

    The values depend on those activities only. ``history`` (what the athlete set) is used only to judge
    which efforts were hard, so for the confidence. Only run and ride heart rates are estimated; the resting
    heart rate never is. Keys that can't be estimated are left out."""
    expect((history is None or isinstance(history, ThresholdHistory))
           and (settings is None or isinstance(settings, ThresholdSettings)), Stage.THRESHOLDS)
    s = settings or ThresholdSettings()
    moment = require_aware(as_of, Stage.THRESHOLDS)
    table = Table(ordered_curves(curves))
    set_by_him = history.stored_at(moment) if history is not None else {}
    return {key: estimate_of(table, key, c)
            for key, c in week_candidates(table, moment, set_by_him, s).items()}


__all__ = [
    "BASIS_CSS_FIT", "BASIS_CS_FALLBACK", "BASIS_CS_FIT", "BASIS_FTP", "BASIS_HR_THRESHOLD", "BASIS_MAX_HR",
    "WARN_CADENCE_LOCK", "WARN_GPX_ALTITUDE", "WARN_HR_SPIKE", "WARN_NOT_ESTABLISHED", "WARN_NO_HARD_EFFORT",
    "WARN_SHORT_HR_WINDOW", "WARN_SINGLE_ACTIVITY", "WARN_SWIM_RESTS", "Estimate", "Evidence",
    "estimate_thresholds", "fit_critical_speed",
]
