"""Cleaning wrist heart rate, before it is used for TRIMP or for thresholds.

Three rules, in this order. Each one leaves a count (seconds) under a fixed reason code
(``trailden_engine.load.codes.CleaningRule``). All the numbers are our own choices (see the README).

1. **Impossible values** go: below 30 or above 230 bpm (a dropout often reads 0).
2. **A cold-start spike** goes: in the first 180 active seconds, seconds more than 30 bpm above the median of
   the next 240 active seconds, if there are at most 90 of them (a short burst, not a hard start).
3. **A cadence lock** is *flagged*, not removed. Optical wrist sensors sometimes lock onto the step rate and
   report it as heart rate. Running only. FIT running cadence is strides per minute per leg, so steps per
   minute = 2 x cadence. A 60-second window is locked when at least 90 % of its seconds have heart rate
   within 2 bpm of the step rate **and** the heart rate moves (range of at least 6 bpm): a steady heart rate
   that happens to sit near a steady step rate is not a lock. An activity is flagged when at least 180
   seconds are locked and they are at least 10 % of the seconds that have both values, **or** at least 600
   seconds are locked whatever the share (a 25-minute lock in a 5-hour run is under 10 %).

A flagged activity's heart rate is kept in the stream, but the load code does not use it for thresholds and
gives the heart-rate load of that activity low confidence.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.codes import CleaningRule
from trailden_engine.load.serial import expect, guard, is_bool_array, is_count_dict, is_float_array
from trailden_engine.model import BoolArray, FloatArray

HR_MIN_BPM = 30.0
HR_MAX_BPM = 230.0

COLD_ZONE_S = 180  # active seconds at the start that can hold a spike
COLD_REFERENCE_S = 240  # the active seconds after the zone that say what the heart rate really was
COLD_MARGIN_BPM = 30.0
COLD_MAX_BURST_S = 90
COLD_MIN_REFERENCE_S = 60

LOCK_TOLERANCE_BPM = 2.0
LOCK_WINDOW_S = 60
LOCK_MATCH_SHARE = 0.9
LOCK_MIN_RANGE_BPM = 6.0
LOCK_MIN_SECONDS = 180
LOCK_MIN_SHARE = 0.10
LOCK_ABSOLUTE_SECONDS = 600  # this much locked time flags the activity whatever its share
# A cadence over this per leg is not a running cadence per leg (it would be over 250 steps a minute):
# the source gave steps already, so it is not doubled.
CADENCE_PER_LEG_MAX = 125.0


@dataclass(frozen=True)
class HeartRateReport:
    """What the cleaning did to one activity. ``counts`` has seconds by ``CleaningRule`` value."""

    counts: dict[str, int]
    cadence_lock_checked: bool  # a run with both heart rate and cadence
    cadence_lock_suspected: bool

    def __post_init__(self) -> None:
        expect(is_count_dict(self.counts) and isinstance(self.cadence_lock_checked, bool)
               and isinstance(self.cadence_lock_suspected, bool), Stage.PREPARE)


@guard(Stage.PREPARE)
def clean_heart_rate(
    heart_rate: FloatArray, active: BoolArray, cadence: FloatArray | None, family: str
) -> tuple[FloatArray, HeartRateReport]:
    """Returns the cleaned heart rate (NaN where a rule removed a second) and what was done."""
    expect(is_float_array(heart_rate) and is_bool_array(active, int(heart_rate.shape[0]))
           and (cadence is None or is_float_array(cadence, int(heart_rate.shape[0])))
           and isinstance(family, str), Stage.PREPARE)
    hr = heart_rate.astype(np.float64, copy=True)
    hr[~active] = np.nan
    counts: dict[str, int] = {}

    impossible = np.isfinite(hr) & ((hr < HR_MIN_BPM) | (hr > HR_MAX_BPM))
    impossible |= ~np.isfinite(hr) & ~np.isnan(hr)  # infinity
    if impossible.any():
        hr[impossible] = np.nan
        counts[CleaningRule.HR_IMPOSSIBLE.value] = int(impossible.sum())

    spike = _cold_start_spike(hr, active)
    if spike is not None:
        hr[spike] = np.nan
        counts[CleaningRule.HR_COLD_START_SPIKE.value] = int(spike.sum())

    checked = family == "run" and cadence is not None
    locked = 0
    suspected = False
    if checked and cadence is not None:
        locked, suspected = _cadence_lock(hr, cadence, active)
        if suspected:
            counts[CleaningRule.HR_CADENCE_LOCK.value] = int(locked)
    return hr, HeartRateReport(counts=counts, cadence_lock_checked=bool(checked),
                               cadence_lock_suspected=bool(suspected))


def _cold_start_spike(hr: FloatArray, active: BoolArray) -> BoolArray | None:
    index = np.flatnonzero(active)
    zone = index[:COLD_ZONE_S]
    reference = hr[index[COLD_ZONE_S:COLD_ZONE_S + COLD_REFERENCE_S]]
    reference = reference[np.isfinite(reference)]
    if zone.shape[0] == 0 or reference.shape[0] < COLD_MIN_REFERENCE_S:
        return None  # too short to judge: nothing is removed
    limit = float(np.median(reference)) + COLD_MARGIN_BPM
    inside = hr[zone]
    candidates = zone[np.isfinite(inside) & (inside > limit)]
    if candidates.shape[0] == 0 or candidates.shape[0] > COLD_MAX_BURST_S:
        return None  # nothing there, or too long to be a burst: a hard start is real
    mask: BoolArray = np.zeros(hr.shape[0], dtype=bool)
    mask[candidates] = True
    return mask


@guard(Stage.PREPARE)
def step_rate(cadence: FloatArray) -> FloatArray:
    """Steps per minute from running cadence (strides per minute per leg x 2), unless it is steps already."""
    expect(is_float_array(cadence), Stage.PREPARE)
    valid = cadence[np.isfinite(cadence) & (cadence > 0)]
    if valid.shape[0] and float(np.median(valid)) > CADENCE_PER_LEG_MAX:
        return cadence.astype(np.float64, copy=False)
    steps: FloatArray = cadence * 2.0
    return steps


def _cadence_lock(hr: FloatArray, cadence: FloatArray, active: BoolArray) -> tuple[int, bool]:
    steps = step_rate(cadence)
    both = active & np.isfinite(hr) & np.isfinite(steps) & (steps > 0)
    n = int(hr.shape[0])
    both_count = int(both.sum())
    if n < LOCK_WINDOW_S or both_count < LOCK_MIN_SECONDS:
        return 0, False
    match = both & (np.abs(np.where(both, hr, 0.0) - np.where(both, steps, 0.0)) <= LOCK_TOLERANCE_BPM)
    w = LOCK_WINDOW_S
    c_match = np.concatenate(([0], np.cumsum(match)))
    c_both = np.concatenate(([0], np.cumsum(both)))
    full = (c_both[w:] - c_both[:-w]) >= LOCK_MATCH_SHARE * w
    matched = (c_match[w:] - c_match[:-w]) >= LOCK_MATCH_SHARE * w
    candidates = full & matched
    if not candidates.any():
        return 0, False
    # The heart rate must move inside the window; a flat line near a flat step rate is no lock.
    view_hi = np.lib.stride_tricks.sliding_window_view(np.where(both, hr, -np.inf), w).max(axis=1)
    view_lo = np.lib.stride_tricks.sliding_window_view(np.where(both, hr, np.inf), w).min(axis=1)
    locked_windows = candidates & ((view_hi - view_lo) >= LOCK_MIN_RANGE_BPM)
    if not locked_windows.any():
        return 0, False
    starts = np.flatnonzero(locked_windows)
    cover = np.zeros(n + 1, dtype=np.int64)
    np.add.at(cover, starts, 1)
    np.add.at(cover, starts + w, -1)
    locked = int(np.count_nonzero(np.cumsum(cover)[:n] > 0))
    suspected = locked >= LOCK_MIN_SECONDS and (
        locked >= LOCK_MIN_SHARE * both_count or locked >= LOCK_ABSOLUTE_SECONDS)
    return locked, bool(suspected)
