"""Suggestions: what the estimates propose, and how a proposal becomes a threshold.

**An estimate changes no number by itself.** It is shown as a ``Suggestion``, with the activities behind it,
and only ``accept`` puts its value into the history. The rules (all our choice):

- **Made on the athlete's own Mondays.** A week starts on Monday at 00:00 in his home time zone (``home``,
  a named zone; required). A workout belongs to the week of its **local day**
  (``trailden_engine.days.local_day``: the offset its watch recorded, else the home zone), so a run late on
  a Sunday evening on a trip counts in that Sunday's week, whatever the clock at home said.
  A week's proposal is the estimate of the windows that end on that Monday: the workouts of the 90 (365)
  local days before it (``estimates.py``). Its value depends on the activities in those windows and on
  nothing else: not on earlier estimates, not on the values in force, not on what was accepted or dismissed.
- **What is shown.** A proposal becomes a suggestion when it is at least medium (the window shows a hard
  effort near it), and it is the **first value** of its key or a **rise** of at least 2 % (2 bpm) over the
  value in force. A lower value is never suggested: the athlete types it in.
- **The resting heart rate is the exception** (``resting.py``): its proposals come from what his watch wrote
  into the files (``resting``, a reading per file), not from the efforts, and one that is 5 bpm away from the
  value in force is suggested whether it is higher **or lower**. Everything else here holds for it too. Its
  suggestion rests on days (``Suggestion.days``), not on workouts.
- **Threshold under max.** A threshold heart rate is suggested only if it can be accepted: under the max
  heart rate in force, or under the max suggested with it (``accept_with_max_hr``: accept the two together).
- **At most one open suggestion per key.** ``suggest`` returns what is open now: one per key at most.
  Whatever it returns for a key replaces the suggestion that was open for it; nothing returned: it lapsed.
- **Dates.** A suggestion is dated to the first Monday of the unbroken run of weeks, up to now, in which it
  was shown against this value in force with a value that did not move by 2 % (2 bpm): weekly wobble is the
  same suggestion (``made_at``). That Monday is its ``valid_from``. The first value of a key is dated back
  to the first activity, if it fits there (``back_dated``).
- **Dismissals.** A dismissed suggestion is not made again for 90 days within 5 % (5 bpm) of its value.

``suggest_history`` is for an import: it walks every Monday of the past and lists the steps.

A Monday is worked out from its **date** (00:00 on that date in the home zone), never by adding seven days
to an instant: the week in which the clocks change is an hour shorter or longer.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from trailden_engine.days import local_day, week_start
from trailden_engine.errors import Stage
from trailden_engine.load.codes import ESTIMATED_HR_GROUPS, Confidence
from trailden_engine.load.curves import ActivityCurves
from trailden_engine.load.estimates import (
    MAX_HR_AGREE_BPM,
    Candidate,
    Evidence,
    Table,
    estimate_of,
    ordered_curves,
    start_of_day,
    week_candidates,
)
from trailden_engine.load.resting import (
    BASIS_RESTING_HR,
    CHANGE_BPM,
    DayValue,
    RestingCandidate,
    RestingDays,
    WatchReading,
)
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_aware,
    is_number,
    is_text_tuple,
    iso,
    opt_float,
    parse_iso,
    req_bool,
    req_float,
    req_str,
    require_aware,
)
from trailden_engine.load.thresholds import (
    ALL_KEYS,
    BASIS_ACCEPTED,
    KEY_RESTING_HR,
    SuggestionRef,
    ThresholdEntry,
    ThresholdHistory,
    ThresholdSettings,
    hr_key,
)
from trailden_engine.version import ENGINE_VERSION

WARN_WITH_MAX = "accept_with_max_hr"  # fits only under the max heart rate suggested with it: accept both
UNIT_PERCENT = "percent"
UNIT_BPM = "bpm"
WEEK = timedelta(days=7)

AnyCandidate = Candidate | RestingCandidate


def _is_hr(key: str) -> bool:
    return key.endswith("_hr")


def _noise(key: str, value: float, s: ThresholdSettings) -> float:
    """The change that matters for a value: 2 bpm for a heart rate (5 for the resting one), else 2 % of it."""
    if key == KEY_RESTING_HR:
        return CHANGE_BPM
    return s.noise_bpm if _is_hr(key) else s.noise_fraction * value


def _matters(key: str, c: AnyCandidate, in_force: float, s: ThresholdSettings) -> bool:
    """Whether a proposal is worth showing against the value in force: a rise that matters, and for the
    resting heart rate a fall that does too."""
    if isinstance(c, RestingCandidate):
        return c.replaces(in_force)
    return c.value >= in_force + _noise(key, in_force, s)


@dataclass(frozen=True)
class Suggestion:
    """A value the estimator proposes for one key. It changes nothing until it is accepted."""

    key: str
    value: float  # the proposed value
    in_force: float | None  # the value it would replace (None: nothing is set for the key at that time)
    change: float | None  # value against in_force, in ``change_unit`` (None: a first value)
    change_unit: str  # "percent" for power and speeds, "bpm" for heart rates
    made_at: datetime  # the Monday it was first made: 00:00 in the athlete's home zone, as an instant
    valid_from: datetime  # what an accepted entry gets: made_at, or the first activity's start (back-dated)
    back_dated: bool  # a first value, dated back to the first activity
    confidence: Confidence  # medium or high: a low estimate is never suggested
    basis: str  # the estimator's rule (estimates.BASIS_*)
    warnings: tuple[str, ...]  # estimates.WARN_*, WARN_WITH_MAX
    evidence: tuple[Evidence, ...]  # the activities it rests on (none for the resting heart rate)
    days: tuple[DayValue, ...] = ()  # the resting heart rate's: the days it rests on, oldest first
    engine_version: str = ENGINE_VERSION

    def __post_init__(self) -> None:
        expect(isinstance(self.key, str) and self.key in ALL_KEYS and is_number(self.value) and self.value > 0
               and (self.in_force is None or (is_number(self.in_force) and self.in_force > 0))
               and (self.change is None or is_number(self.change))
               and self.change_unit in (UNIT_PERCENT, UNIT_BPM) and is_aware(self.made_at)
               and is_aware(self.valid_from) and isinstance(self.back_dated, bool)
               and isinstance(self.confidence, Confidence) and self.confidence is not Confidence.LOW
               and isinstance(self.basis, str) and is_text_tuple(self.warnings)
               and isinstance(self.evidence, tuple) and all(isinstance(e, Evidence) for e in self.evidence)
               and isinstance(self.days, tuple) and all(isinstance(d, DayValue) for d in self.days)
               and isinstance(self.engine_version, str), Stage.THRESHOLDS)

    @property
    def ref(self) -> SuggestionRef:
        """What an accepted entry keeps of it."""
        return SuggestionRef(self.key, self.made_at, self.value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "value": finite(self.value), "in_force": finite(self.in_force),
            "change": finite(self.change), "change_unit": self.change_unit, "made_at": iso(self.made_at),
            "valid_from": iso(self.valid_from), "back_dated": bool(self.back_dated),
            "confidence": self.confidence.value, "basis": self.basis, "warnings": list(self.warnings),
            "evidence": [e.to_dict() for e in self.evidence], "days": [d.to_dict() for d in self.days],
            "engine_version": self.engine_version,
        }

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> Suggestion:
        return Suggestion(
            key=req_str(data["key"]), value=req_float(data["value"]), in_force=opt_float(data["in_force"]),
            change=opt_float(data["change"]), change_unit=req_str(data["change_unit"]),
            made_at=parse_iso(data["made_at"], Stage.THRESHOLDS),
            valid_from=parse_iso(data["valid_from"], Stage.THRESHOLDS),
            back_dated=req_bool(data["back_dated"]),
            confidence=Confidence(req_str(data["confidence"])), basis=req_str(data["basis"]),
            warnings=tuple(req_str(w) for w in data["warnings"]),
            evidence=tuple(Evidence.from_dict(e) for e in data["evidence"]),
            days=tuple(DayValue.from_dict(d) for d in data["days"]),
            engine_version=req_str(data["engine_version"]))


@dataclass(frozen=True)
class Dismissal:
    """A suggestion the athlete said no to: its key, its value, and the instant the 90 days start.

    For an open suggestion ``at`` is the moment he dismissed it. For a step of ``suggest_history`` it is that
    step's ``made_at``: the walk then leaves the step out, and the steps it was hiding appear."""

    key: str
    value: float
    at: datetime

    def __post_init__(self) -> None:
        expect(isinstance(self.key, str) and self.key in ALL_KEYS and is_number(self.value) and self.value > 0
               and is_aware(self.at), Stage.THRESHOLDS)

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "value": finite(self.value), "at": iso(self.at)}

    @staticmethod
    @guard_from_dict(Stage.THRESHOLDS)
    def from_dict(data: Mapping[str, Any]) -> Dismissal:
        return Dismissal(req_str(data["key"]), req_float(data["value"]),
                         parse_iso(data["at"], Stage.THRESHOLDS))


def _first_monday_after(day: date) -> date:
    """The first Monday whose windows hold a workout of ``day``: the Monday strictly after it."""
    return week_start(day) + WEEK


def _dismissed(key: str, value: float, when: datetime, dismissed: Sequence[Dismissal],
               s: ThresholdSettings) -> bool:
    """Whether a proposal falls in the band of a dismissal that is still running at ``when``."""
    for d in dismissed:
        band = MAX_HR_AGREE_BPM if _is_hr(key) else s.witness_fraction * d.value
        running = d.at <= when < d.at + timedelta(days=s.snooze_days)
        if d.key == key and running and abs(value - d.value) <= band:
            return True
    return False


@dataclass
class _Pick:
    """One key's proposal that would be shown on one Monday."""

    key: str
    candidate: AnyCandidate
    replaces: ThresholdEntry | None  # the entry in force (None: a first value)
    made_at: datetime
    valid_from: datetime
    back_dated: bool
    with_max: bool = False

    def entry(self) -> ThresholdEntry:
        c = self.candidate
        return ThresholdEntry(self.key, float(c.value), self.valid_from, BASIS_ACCEPTED, c.confidence,
                              SuggestionRef(self.key, self.made_at, float(c.value)), self.back_dated)


def _place(history: ThresholdHistory, pick: _Pick, first_start: datetime,
           partner: _Pick | None = None) -> bool:
    """Give a pick its ``valid_from`` so that it fits under (or over) the heart rates in force: a first value
    is dated back to the first activity (``first_start``) if it fits there, else it starts on its Monday.
    False: it fits nowhere (with ``partner`` accepted too, when given)."""
    others = [partner.entry()] if partner is not None else []
    options = [(pick.made_at, False)]
    if pick.replaces is None:
        options.insert(0, (first_start, True))
    for valid_from, back_dated in options:
        pick.valid_from, pick.back_dated = valid_from, back_dated
        if not _is_hr(pick.key) or history.fits([*others, pick.entry()]):
            return True
    return False


def _candidates(table: Table, resting: RestingDays, monday: date, moment: datetime,
                history: ThresholdHistory, s: ThresholdSettings) -> dict[str, AnyCandidate]:
    """Every key's proposal of one Monday (``moment``: its 00:00 at home)."""
    out: dict[str, AnyCandidate] = {**week_candidates(table, moment, history.stored_at(moment), s)}
    if (found := resting.candidate(monday, history.assumed_resting_hr)) is not None:
        out[KEY_RESTING_HR] = found
    return out


def _decide(candidates: Mapping[str, AnyCandidate], moment: datetime, history: ThresholdHistory,
            first_start: datetime, dismissed: Sequence[Dismissal], s: ThresholdSettings) -> dict[str, _Pick]:
    """Which of one Monday's candidates would be shown against ``history`` (the module text)."""
    picks: dict[str, _Pick] = {}
    for key, c in candidates.items():
        if c.confidence is Confidence.LOW or _dismissed(key, c.value, moment, dismissed, s):
            continue
        entry = history.entry_at(key, moment)
        if entry is not None and not _matters(key, c, entry.value, s):
            continue
        picks[key] = _Pick(key, c, entry, moment, moment, False)
    _settle(picks, history, first_start)
    return picks


def _settle(picks: dict[str, _Pick], history: ThresholdHistory, first_start: datetime) -> None:
    """Give every pick its ``valid_from``, and drop the heart rates that could not be accepted: a threshold
    heart rate stays under the max heart rate, in force or suggested with it. Of a max and a threshold that
    don't fit together, the max is kept."""
    for pick in picks.values():
        if not _is_hr(pick.key) or pick.key == KEY_RESTING_HR:  # nothing to fit under
            _place(history, pick, first_start)
    for group in ESTIMATED_HR_GROUPS:
        max_key, thr_key = hr_key(group, "max_hr"), hr_key(group, "threshold_hr")
        top, thr = picks.get(max_key), picks.get(thr_key)
        if top is not None and not _place(history, top, first_start):
            del picks[max_key]
            top = None
        if thr is None:
            continue
        fits = _place(history, thr, first_start, top)
        if not fits and top is not None and thr.made_at < top.made_at:
            thr.made_at = top.made_at  # it can't start before the max it needs
            fits = _place(history, thr, first_start, top)
        if not fits:
            del picks[thr_key]
            continue
        thr.with_max = top is not None and not history.fits([thr.entry()])


def _suggestion(table: Table, pick: _Pick) -> Suggestion:
    in_force = pick.replaces.value if pick.replaces is not None else None
    if isinstance(c := pick.candidate, RestingCandidate):
        return Suggestion(
            key=pick.key, value=c.value, in_force=in_force,
            change=None if in_force is None else c.value - in_force, change_unit=UNIT_BPM,
            made_at=pick.made_at, valid_from=pick.valid_from, back_dated=pick.back_dated,
            confidence=c.confidence, basis=BASIS_RESTING_HR, warnings=c.warnings, evidence=(), days=c.days)
    estimate = estimate_of(table, pick.key, c)
    hr = _is_hr(pick.key)
    change: float | None = None
    if in_force is not None:
        change = estimate.value - in_force if hr else (estimate.value / in_force - 1.0) * 100.0
    warnings = (*estimate.warnings, WARN_WITH_MAX) if pick.with_max else estimate.warnings
    return Suggestion(
        key=pick.key, value=estimate.value, in_force=in_force, change=change,
        change_unit=UNIT_BPM if hr else UNIT_PERCENT, made_at=pick.made_at, valid_from=pick.valid_from,
        back_dated=pick.back_dated, confidence=estimate.confidence, basis=estimate.basis, warnings=warnings,
        evidence=estimate.evidence)


def _checked(curves: Sequence[ActivityCurves], history: ThresholdHistory, dismissed: Sequence[Dismissal],
             settings: ThresholdSettings | None, home: tzinfo, resting: Sequence[WatchReading],
             ) -> tuple[Table, RestingDays, ThresholdSettings]:
    expect(isinstance(history, ThresholdHistory) and isinstance(dismissed, (list, tuple))
           and all(isinstance(d, Dismissal) for d in dismissed)
           and (settings is None or isinstance(settings, ThresholdSettings))
           and isinstance(home, tzinfo), Stage.THRESHOLDS)
    return Table(ordered_curves(curves), home), RestingDays(resting, home), settings or ThresholdSettings()


@guard(Stage.THRESHOLDS)
def suggest(
    curves: Sequence[ActivityCurves],
    history: ThresholdHistory,
    as_of: datetime,
    dismissed: Sequence[Dismissal] = (),
    settings: ThresholdSettings | None = None,
    *,
    home: tzinfo,
    resting: Sequence[WatchReading] = (),
) -> tuple[Suggestion, ...]:
    """The suggestions that are open at ``as_of``: at most one per key, in the order of ``ALL_KEYS``.

    ``home`` is the athlete's home time zone (a named zone such as ``ZoneInfo("Europe/Budapest")``): weeks
    start on Monday at 00:00 there, and a workout belongs to the week of its local day (the module text).
    ``resting``: the resting heart rates his watch wrote into his files (``resting.py``); none: no suggestion
    for that value.

    The proposal is that of the last Monday at or before ``as_of``, against the values in force then. To
    date it, the Mondays of the last year are replayed: a suggestion keeps the first Monday of the unbroken
    run of weeks in which it was shown against the same entry in force, with a value less than 2 % (2 bpm)
    off the run's first. So the same call a week later, with nothing new, returns the identical suggestion.
    (A year is as far back as a date goes: a suggestion open for longer moves its date along.)
    Dismissals are applied last, at ``as_of``. A key whose value the athlete set after that last Monday gets
    no suggestion until the next one: he has just decided it."""
    table, rests, s = _checked(curves, history, dismissed, settings, home, resting)
    now = require_aware(as_of, Stage.THRESHOLDS)
    if table.first_start is None or table.days is None:
        return ()
    first_start = table.first_start
    last = week_start(local_day(now, None, home))
    monday = max(_first_monday_after(table.days[0]), last - WEEK * (s.max_hr_window_days // 7 + 1))
    # The run of each open suggestion: its first value, the entry it would replace, whether it leans on a
    # max suggested with it, and the Monday the run began.
    running: dict[str, tuple[float, ThresholdEntry | None, bool, datetime]] = {}
    picks: dict[str, _Pick] = {}
    while monday <= last:
        moment = start_of_day(monday, home)
        picks = _decide(_candidates(table, rests, monday, moment, history, s), moment, history, first_start,
                        (), s)
        for key in [k for k in running if k not in picks]:
            del running[key]
        for key, pick in picks.items():
            before = running.get(key)
            same = (before is not None and before[1] is pick.replaces and before[2] == pick.with_max
                    and abs(pick.candidate.value - before[0]) < _noise(key, before[0], s))
            if before is None or not same:
                running[key] = (pick.candidate.value, pick.replaces, pick.with_max, moment)
        monday += WEEK
    # The last Monday's picks, without the dismissed ones, dated to the start of their run.
    final = {key: pick for key, pick in picks.items()
             if history.entry_at(key, now) is pick.replaces
             and not _dismissed(key, pick.candidate.value, now, dismissed, s)}
    for key, pick in final.items():
        pick.made_at = running[key][3]
    _settle(final, history, first_start)
    return tuple(_suggestion(table, final[key]) for key in ALL_KEYS if key in final)


@guard(Stage.THRESHOLDS)
def suggest_history(
    curves: Sequence[ActivityCurves],
    history: ThresholdHistory,
    dismissed: Sequence[Dismissal] = (),
    settings: ThresholdSettings | None = None,
    *,
    home: tzinfo,
    resting: Sequence[WatchReading] = (),
) -> tuple[Suggestion, ...]:
    """For an import of past activities: every step the weekly suggestions would have made, oldest first.

    ``home`` is the athlete's home time zone and ``resting`` his watch's readings, as for ``suggest``.

    Every Monday from the first activity on is visited. Its proposals are what ``suggest`` would propose that
    week: their values, confidence, warnings and evidence come from that week's windows and from ``history``
    (what the athlete really set) only. A step is **listed** when it is a first value or a rise of at least
    2 % (2 bpm) over the previous listed step of its key, or over an entry of ``history`` that started later.
    That comparison is the only thing a listed step is used for. (The resting heart rate: a change of 5 bpm,
    up or down.)

    **A listed step shows the week that supported it best.** While the following weeks propose a value that
    is not under the listed one and less than 2 % (2 bpm) over it (no new step; for the resting heart rate
    less than 5 bpm away on either side, and still 5 bpm from the step before), the first of them that is
    better supported (surer, or with fewer warnings) takes the step's place, whole: value, confidence,
    warnings and evidence of that one week. The step keeps its dates. So a first value found in a week with
    one hard effort does not carry ``single_activity`` for ever when the next weeks confirm it.

    Each step stands by itself: ``accept`` takes any subset. A step the athlete does not want is passed back
    in ``dismissed`` (with its ``made_at`` as ``at``); the walk then leaves it out for the 90 days after it,
    and the steps it was hiding are listed."""
    table, rests, s = _checked(curves, history, dismissed, settings, home, resting)
    if table.first_start is None or table.days is None:
        return ()
    first_start, last_day = table.first_start, table.days[-1]
    merged = history  # what the athlete set, plus the steps listed so far: only for "is it a rise"
    listed: list[Suggestion] = []
    running: dict[str, tuple[int, float, _Pick]] = {}  # the open step of a key: index, first value, pick
    monday = _first_monday_after(table.days[0])
    while True:
        moment = start_of_day(monday, home)
        candidates = _candidates(table, rests, monday, moment, history, s)
        for key, (index, original, shown) in list(running.items()):
            c = candidates.get(key)
            if c is None or abs(c.value - original) >= _noise(key, original, s):
                del running[key]  # the run of this step is over: a change that matters is another step
                continue
            was = shown.candidate
            if c.confidence is Confidence.LOW or c.rank() <= was.rank():
                continue
            if c.value < was.value and key != KEY_RESTING_HR:
                continue
            if shown.replaces is not None and not _matters(key, c, shown.replaces.value, s):
                continue  # (only a resting heart rate can: the others don't come back down here)
            if _dismissed(key, c.value, moment, dismissed, s):
                continue
            better = replace(shown, candidate=c)
            if _is_hr(key) and not merged.fits([better.entry()]):
                continue
            merged = merged.with_entries([better.entry()])
            listed[index] = _suggestion(table, better)
            running[key] = (index, original, better)
        picks = _decide(candidates, moment, merged, first_start, dismissed, s)
        for key in ALL_KEYS:
            if (pick := picks.get(key)) is not None:
                running[key] = (len(listed), pick.candidate.value, pick)
                listed.append(_suggestion(table, pick))
        if picks:
            merged = merged.with_entries(pick.entry() for pick in picks.values())
        if monday > last_day:  # the Monday after the last workout's day has been visited
            break
        monday += WEEK
    return tuple(listed)


@guard(Stage.THRESHOLDS)
def accept(history: ThresholdHistory, *suggestions: Suggestion) -> ThresholdHistory:
    """The history with the given suggestions accepted: each becomes an entry (basis ``accepted_suggestion``)
    that is in force from the suggestion's ``valid_from``. An entry already there for the same key and
    instant is replaced.

    The rule that a threshold heart rate is under its max heart rate is checked once, on the result: so a
    threshold and the max it needs are accepted **in one call**. Refused (``invalid_input``, and nothing is
    changed) when the result would break the rule, or when two of the suggestions are for the same key and
    instant."""
    expect(isinstance(history, ThresholdHistory) and all(isinstance(x, Suggestion) for x in suggestions),
           Stage.THRESHOLDS)
    return history.with_entries(
        ThresholdEntry(x.key, x.value, x.valid_from, BASIS_ACCEPTED, x.confidence, x.ref, x.back_dated)
        for x in suggestions)


__all__ = ["UNIT_BPM", "UNIT_PERCENT", "WARN_WITH_MAX", "Dismissal", "Suggestion", "accept", "suggest",
           "suggest_history"]
