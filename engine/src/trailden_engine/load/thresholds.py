"""The threshold history: only what the athlete set.

The values (key -> unit):

    ride.ftp               W         functional threshold power
    run.critical_speed     m/s       critical speed, in grade-adjusted speed
    swim.css               m/s       critical swim speed
    <group>.threshold_hr   bpm       heart rate at threshold      \\  per heart-rate group: run, ride,
    <group>.max_hr         bpm       maximum heart rate           /   swim, other
    athlete.resting_hr     bpm       resting heart rate: one value for the athlete

A history is a list of **entries the athlete made**: a value he typed in (basis ``manual``), or a suggestion
he accepted (basis ``accepted_suggestion``, with a reference to that suggestion). Every entry has a
``valid_from``.
Nothing the estimator works out ever enters a history by itself: estimates are suggestions
(``load/suggestions.py``), and a suggestion changes a number only once it is accepted.

- A key with no entry yet is simply missing; the load then falls back (``missing_threshold``).
- In every group the threshold heart rate is below the max heart rate, at every instant. Entries that break
  this are refused (``invalid_input``): type in, or accept, the two values together.
- Swim and "other" heart rates need no entries: ``thresholds_at`` takes them from the run and ride values in
  force at that moment. The resting heart rate is typed in or an accepted suggestion (from what his watch
  wrote into the files: ``resting.py``), else an assumed default.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import pairwise
from typing import Any

from trailden_engine.errors import Stage
from trailden_engine.load.codes import DERIVED_HR_GROUPS, HR_GROUPS, Confidence, lower_by_one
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

BASIS_MANUAL = "manual"  # typed in
BASIS_ACCEPTED = "accepted_suggestion"  # an estimate the athlete accepted
BASIS_ASSUMED = "assumed_default"  # the resting heart rate until one is set
ENTRY_BASES: tuple[str, ...] = (BASIS_MANUAL, BASIS_ACCEPTED)

NOTE_BACK_DATED = "back_dated"  # a first value: suggested later, and dated back to the first activity
NOTE_COPIED_FROM_RUN = "copied_from_run"
NOTE_COPIED_FROM_RIDE = "copied_from_ride"


@dataclass(frozen=True)
class ThresholdSettings:
    """The numbers the estimates and the suggestions use (every one of them our choice or a guess)."""

    window_days: int = 90
    max_hr_window_days: int = 365
    noise_fraction: float = 0.02  # a power or speed value must be 2 % over the value in force to be suggested
    noise_bpm: float = 2.0  # a heart-rate value must be 2 bpm over it
    # Two estimates "agree" within this fraction: a rise whose second-best activity is further off rests on a
    # single activity. It is also the band around a dismissed value (5 bpm for heart rates).
    witness_fraction: float = 0.05
    hard_hr_share: float = 0.85  # best 20-minute heart rate at or over 85 % of max heart rate: a hard effort
    # With no heart-rate verdict, an effort is hard when it stood out from the rest of its activity:
    standout_power: float = 1.30  # the best 20 minutes were 30 % over the rest of the ride
    standout_speed: float = 1.10  # the best 3 to 20 minutes were 10 % faster than the rest of the run
    snooze_days: int = 90  # a dismissed suggestion is not made again for this long
    assumed_resting_hr: float = 60.0  # a guess: used until he types a resting heart rate in or accepts one

    def __post_init__(self) -> None:
        ints = (self.window_days, self.max_hr_window_days, self.snooze_days)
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
            "snooze_days": self.snooze_days, "assumed_resting_hr": self.assumed_resting_hr,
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
            snooze_days=req_int(data["snooze_days"]),
            assumed_resting_hr=req_float(data["assumed_resting_hr"]),
        )


@dataclass(frozen=True)
class ThresholdValue:
    """One value in force, as a lookup gives it."""

    value: float
    confidence: Confidence  # typed in: high. Accepted: the suggestion's. A copy: one level under its source
    basis: str  # BASIS_*
    notes: tuple[str, ...] = ()  # NOTE_*
    made_at: datetime | None = None  # an accepted suggestion: the Monday it was made. Else None

    def __post_init__(self) -> None:
        expect(is_number(self.value) and self.value > 0 and isinstance(self.confidence, Confidence)
               and isinstance(self.basis, str) and is_text_tuple(self.notes)
               and (self.made_at is None or is_aware(self.made_at)), Stage.THRESHOLDS)

    def to_dict(self) -> dict[str, Any]:
        return {"value": finite(self.value), "confidence": self.confidence.value, "basis": self.basis,
                "notes": list(self.notes), "made_at": iso(self.made_at)}

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ThresholdValue:
        made = data["made_at"]
        return ThresholdValue(
            value=req_float(data["value"]), confidence=Confidence(req_str(data["confidence"])),
            basis=req_str(data["basis"]), notes=tuple(req_str(n) for n in data["notes"]),
            made_at=None if made is None else parse_iso(made, Stage.THRESHOLDS))


@dataclass(frozen=True)
class ThresholdSet:
    """The thresholds in force from ``valid_from`` (None: before any entry)."""

    valid_from: datetime | None
    values: dict[str, ThresholdValue]

    def __post_init__(self) -> None:
        expect((self.valid_from is None or is_aware(self.valid_from)) and isinstance(self.values, dict)
               and all(isinstance(k, str) and isinstance(v, ThresholdValue) for k, v in self.values.items()),
               Stage.THRESHOLDS)

    def get(self, key: str) -> ThresholdValue | None:
        return self.values.get(key)

    def to_dict(self) -> dict[str, Any]:
        return {"valid_from": iso(self.valid_from),
                "values": {k: v.to_dict() for k, v in sorted(self.values.items())}}

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ThresholdSet:
        start = data["valid_from"]
        return ThresholdSet(
            valid_from=None if start is None else parse_iso(start, Stage.THRESHOLDS),
            values={req_str(k): ThresholdValue.from_dict(v) for k, v in data["values"].items()})


@dataclass(frozen=True)
class SuggestionRef:
    """Which suggestion an accepted entry came from: its key, the Monday it was made and the value it
    proposed. (At most one suggestion is made per key and Monday, so this names it.)"""

    key: str
    made_at: datetime
    value: float

    def __post_init__(self) -> None:
        expect(isinstance(self.key, str) and self.key in ALL_KEYS and is_aware(self.made_at)
               and is_number(self.value) and self.value > 0, Stage.THRESHOLDS)

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "made_at": iso(self.made_at), "value": finite(self.value)}

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> SuggestionRef:
        return SuggestionRef(req_str(data["key"]), parse_iso(data["made_at"], Stage.THRESHOLDS),
                             req_float(data["value"]))


@dataclass(frozen=True)
class ThresholdEntry:
    """One value the athlete set, in force from ``valid_from`` until a later entry for the same key.

    Typed in: ``ThresholdEntry(key, value, valid_from)``. An accepted suggestion (``accept`` makes these) also
    says which suggestion it was, how sure that was, and whether it was dated back to the first activity."""

    key: str
    value: float
    valid_from: datetime
    basis: str = BASIS_MANUAL
    confidence: Confidence = Confidence.HIGH
    suggestion: SuggestionRef | None = None
    back_dated: bool = False

    def __post_init__(self) -> None:
        expect(isinstance(self.key, str) and self.key in ALL_KEYS and is_number(self.value)
               and self.value > 0 and is_aware(self.valid_from) and self.basis in ENTRY_BASES
               and isinstance(self.confidence, Confidence) and isinstance(self.back_dated, bool)
               and (self.suggestion is None or isinstance(self.suggestion, SuggestionRef)), Stage.THRESHOLDS)
        if self.basis == BASIS_MANUAL:
            expect(self.suggestion is None and self.confidence is Confidence.HIGH and not self.back_dated,
                   Stage.THRESHOLDS)
        else:  # a suggestion is never made at low confidence, and the entry is that suggestion's value
            expect(self.suggestion is not None and self.suggestion.key == self.key
                   and self.suggestion.value == self.value and self.confidence is not Confidence.LOW,
                   Stage.THRESHOLDS)

    def in_force(self) -> ThresholdValue:
        notes = (NOTE_BACK_DATED,) if self.back_dated else ()
        made = self.suggestion.made_at if self.suggestion is not None else None
        return ThresholdValue(self.value, self.confidence, self.basis, notes, made)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "value": finite(self.value), "valid_from": iso(self.valid_from),
            "basis": self.basis, "confidence": self.confidence.value,
            "suggestion": None if self.suggestion is None else self.suggestion.to_dict(),
            "back_dated": bool(self.back_dated),
        }

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ThresholdEntry:
        ref = data["suggestion"]
        return ThresholdEntry(
            key=req_str(data["key"]), value=req_float(data["value"]),
            valid_from=parse_iso(data["valid_from"], Stage.THRESHOLDS), basis=req_str(data["basis"]),
            confidence=Confidence(req_str(data["confidence"])),
            suggestion=None if ref is None else SuggestionRef.from_dict(ref),
            back_dated=req_bool(data["back_dated"]))


def _order_holds(by_key: Mapping[str, Sequence[ThresholdEntry]]) -> bool:
    """In every group the threshold heart rate in force is below the max heart rate in force, at every
    instant. (Only entries are compared; the copies for swim and "other" are sorted out at lookup.)"""
    for group in HR_GROUPS:
        thresholds = by_key.get(hr_key(group, "threshold_hr"), ())
        maxima = by_key.get(hr_key(group, "max_hr"), ())
        if not thresholds or not maxima:
            continue
        changes = sorted([(e.valid_from, 0, e.value) for e in thresholds]
                         + [(e.valid_from, 1, e.value) for e in maxima])
        current: list[float | None] = [None, None]
        for i, (moment, which, value) in enumerate(changes):
            current[which] = value
            settled = i + 1 == len(changes) or changes[i + 1][0] != moment  # both changes of one instant
            low, high = current
            if settled and low is not None and high is not None and low >= high:
                return False
    return True


@dataclass(frozen=True)
class ThresholdHistory:
    """The values the athlete set, over time. Swim and "other" heart rates and the assumed resting heart rate
    are added when a set is looked up."""

    entries: tuple[ThresholdEntry, ...]  # by valid_from, then by key
    assumed_resting_hr: float
    engine_version: str
    _starts: tuple[datetime, ...] = field(default=(), init=False, repr=False, compare=False)
    _stored: tuple[dict[str, ThresholdValue], ...] = field(default=(), init=False, repr=False, compare=False)
    _by_key: dict[str, tuple[tuple[datetime, ...], tuple[ThresholdEntry, ...]]] = field(
        default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        expect(isinstance(self.entries, tuple) and all(isinstance(e, ThresholdEntry) for e in self.entries)
               and is_number(self.assumed_resting_hr) and self.assumed_resting_hr > 0
               and isinstance(self.engine_version, str), Stage.THRESHOLDS)
        ordered = tuple(sorted(self.entries, key=_entry_order))
        # one value per key and instant, and a threshold heart rate under its max heart rate, always
        expect(all(_entry_order(a) != _entry_order(b) for a, b in pairwise(ordered)), Stage.THRESHOLDS)
        by_key: dict[str, list[ThresholdEntry]] = {}
        for entry in ordered:
            by_key.setdefault(entry.key, []).append(entry)
        expect(_order_holds(by_key), Stage.THRESHOLDS)
        starts: list[datetime] = []
        stored: list[dict[str, ThresholdValue]] = []
        for entry in ordered:
            if not starts or starts[-1] != entry.valid_from:
                starts.append(entry.valid_from)
                stored.append(dict(stored[-1]) if stored else {})
            stored[-1][entry.key] = entry.in_force()
        object.__setattr__(self, "entries", ordered)
        object.__setattr__(self, "_starts", tuple(starts))
        object.__setattr__(self, "_stored", tuple(stored))
        object.__setattr__(self, "_by_key", {
            key: (tuple(e.valid_from for e in found), tuple(found)) for key, found in by_key.items()})

    @guard(Stage.THRESHOLDS)
    def entry_at(self, key: str, when: datetime) -> ThresholdEntry | None:
        """The entry in force for ``key`` at ``when`` (None: nothing was set for it by then)."""
        expect(isinstance(key, str) and is_aware(when), Stage.THRESHOLDS)
        starts, found = self._by_key.get(key, ((), ()))
        i = bisect_right(starts, when) - 1
        return found[i] if i >= 0 else None

    @guard(Stage.THRESHOLDS)
    def stored_at(self, when: datetime) -> Mapping[str, ThresholdValue]:
        """The values in force at ``when``, as set: no copies for swim and "other", no assumed default."""
        expect(is_aware(when), Stage.THRESHOLDS)
        i = bisect_right(self._starts, when) - 1
        return self._stored[i] if i >= 0 else {}

    @guard(Stage.THRESHOLDS)
    def with_entries(self, added: Iterable[ThresholdEntry]) -> ThresholdHistory:
        """A new history that also holds ``added``. An entry for a key and instant that already has one takes
        its place. Refused (``invalid_input``) when ``added`` names a key and instant twice, or when a
        threshold heart rate would not be under its max heart rate."""
        expect(isinstance(added, Iterable) and not isinstance(added, (str, bytes)), Stage.THRESHOLDS)
        new = tuple(added)
        expect(all(isinstance(e, ThresholdEntry) for e in new), Stage.THRESHOLDS)
        replaced = {_entry_order(e) for e in new}
        kept = tuple(e for e in self.entries if _entry_order(e) not in replaced)
        return ThresholdHistory((*kept, *new), self.assumed_resting_hr, self.engine_version)

    @guard(Stage.THRESHOLDS)
    def fits(self, added: Iterable[ThresholdEntry]) -> bool:
        """Whether ``with_entries(added)`` would keep every threshold heart rate under its max heart rate."""
        expect(isinstance(added, Iterable) and not isinstance(added, (str, bytes)), Stage.THRESHOLDS)
        new = tuple(added)
        expect(all(isinstance(e, ThresholdEntry) for e in new), Stage.THRESHOLDS)
        replaced = {_entry_order(e) for e in new}
        by_key: dict[str, list[ThresholdEntry]] = {}
        for entry in (*(e for e in self.entries if _entry_order(e) not in replaced), *new):
            by_key.setdefault(entry.key, []).append(entry)
        return _order_holds(by_key)

    def to_dict(self) -> dict[str, Any]:
        return {"entries": [e.to_dict() for e in self.entries],
                "assumed_resting_hr": finite(self.assumed_resting_hr), "engine_version": self.engine_version}

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> ThresholdHistory:
        return ThresholdHistory(tuple(ThresholdEntry.from_dict(e) for e in data["entries"]),
                                req_float(data["assumed_resting_hr"]), req_str(data["engine_version"]))


def _entry_order(entry: ThresholdEntry) -> tuple[datetime, int]:
    return entry.valid_from, ALL_KEYS.index(entry.key)


def _assumed(value: float) -> ThresholdValue:
    return ThresholdValue(value, Confidence.LOW, BASIS_ASSUMED)


def _with_derived(values: Mapping[str, ThresholdValue],
                  assumed_resting_hr: float) -> dict[str, ThresholdValue]:
    """What a lookup adds to the values that were set: the resting heart rate when none was typed in, and the
    swim and "other" heart rates (hiking, skiing, rowing...), which can't be found from their own activities.

    They take the **run** values in force (the **ride** values if there is no run one), one level less sure.
    The maximum is the higher of the two: it is the same heart. A value typed in for the group itself wins.
    If a copied value does not fit (the threshold would not be under the maximum), the copy is left out."""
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
            del out[thr_key if copied_thr else max_key]  # two entries for the group itself always fit
    return out


@guard(Stage.THRESHOLDS)
def build_history(entries: Sequence[ThresholdEntry] = (),
                  settings: ThresholdSettings | None = None) -> ThresholdHistory:
    """The history made of the given entries (any order): what was typed in, and what was accepted.

    Refused (``invalid_input``): two entries for the same key and instant, and a threshold heart rate that is
    not under the max heart rate of its group at some instant."""
    expect(isinstance(entries, (list, tuple)) and all(isinstance(e, ThresholdEntry) for e in entries)
           and (settings is None or isinstance(settings, ThresholdSettings)), Stage.THRESHOLDS)
    s = settings or ThresholdSettings()
    return ThresholdHistory(tuple(entries), s.assumed_resting_hr, ENGINE_VERSION)


@guard(Stage.THRESHOLDS)
def thresholds_at(history: ThresholdHistory, when: datetime) -> ThresholdSet:
    """The thresholds in force at ``when``, the activity's **start instant** (an aware datetime; a bare date
    or a naive time is refused). Swim and "other" heart rates are taken from the run and ride values in force
    at that moment. Before the first entry the set holds only the assumed resting heart rate."""
    expect(isinstance(history, ThresholdHistory), Stage.THRESHOLDS)
    moment = require_aware(when, Stage.THRESHOLDS)
    i = bisect_right(history._starts, moment) - 1
    if i < 0:
        return ThresholdSet(None, _with_derived({}, history.assumed_resting_hr))
    return ThresholdSet(history._starts[i], _with_derived(history._stored[i], history.assumed_resting_hr))


__all__ = [
    "ALL_KEYS", "BASIS_ACCEPTED", "BASIS_ASSUMED", "BASIS_MANUAL", "HR_KEYS", "KEY_CRITICAL_SPEED", "KEY_CSS",
    "KEY_FTP", "KEY_RESTING_HR", "NOTE_BACK_DATED", "NOTE_COPIED_FROM_RIDE", "NOTE_COPIED_FROM_RUN",
    "SuggestionRef", "ThresholdEntry", "ThresholdHistory", "ThresholdSet", "ThresholdSettings",
    "ThresholdValue", "build_history", "hr_key", "thresholds_at",
]
