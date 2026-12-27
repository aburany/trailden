"""Do the ranges fit this athlete's own past, and what could point at a wrong cause? No value in it.

**What it tests.** Before every comparable workout the model foretells its value with an 80 % range, from the
workouts before it. About 4 in 5 must fall inside; the same for the mean of the next three, which tests the
level rather than the scatter of one day. ``SportCheck.ranges_fit`` is that and nothing more: how much the
days scatter and how fast the level moves are like the model believes. **It is asked of the workouts the
sport's line follows** (``Followed.lead``: one kind of marker, for swims one pool setting and stroke): a pool
left years ago says nothing about the ranges he sees, neither for nor against them.

**What it can't test: the cause.** A new power meter, a medicine, a pull buoy, another stroke the files don't
name move the values for good, and every range fits them. So ``ranges_fit`` is one gate and never the only
one. Next to it stand the counts that can point at such a cause (``CAUSES``): how often the pool setting, the
stroke, the watch, the power meter or the usual rest changed, and how many sudden jumps there are. Someone who
reads "2 jumps, 0 changes of the watch" knows what to look for.

The report holds counts, shares and fixed words only: no change in percent, no heart rate, no pace, no pool
length, no day, no name.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.serial import (
    expect,
    guard,
    guard_from_dict,
    is_aware,
    is_whole,
    req_bool,
    req_int,
    req_str,
)
from trailden_engine.progress.answer import (
    AGAINST,
    CANT_SAY,
    EIGHTY,
    FOLLOWED,
    VERDICTS,
    WHY_NOT,
    AnswerSettings,
    Followed,
    KindHistory,
    follow,
)
from trailden_engine.progress.markers import REASONS, REST, ActivityMarkers
from trailden_engine.progress.settings import KINDS, RIDE_POWER_HR, SWIM_PACE, UNTOLD

ASK_EVERY_DAYS = 28
NEXT_FEW = 3
NEXT_FEW_WITHIN_DAYS = 90.0
READ_FIRST = 20  # workouts of a kind before its foretelling is judged

# What the verdict asks for.
MIN_NEXT = 40  # foretold workouts
MIN_FEW = 10
HELD_LEAST = 0.70  # of the 80 % ranges

# Why the ranges aren't said to fit.
TOO_LITTLE = "too_little"
NEXT_MISSED = "next_missed"  # too few of the next workouts fell in their ranges
FEW_MISSED = "few_missed"  # the same for the mean of the next three
DOUBTS: tuple[str, ...] = (TOO_LITTLE, NEXT_MISSED, FEW_MISSED)

# What can point at a wrong cause: counts.
POOL_SETTINGS = "pool_settings"  # different pool lengths
POOL_CHANGES = "pool_changes"  # from one swim to the next
POOL_SET_WRONG = "pool_set_wrong"  # swims left out because the watch was probably set to another pool
STROKES = "strokes"  # different strokes swims are followed by
STROKE_CHANGES = "stroke_changes"
STROKE_NOT_NAMED = "stroke_not_named"  # swims
REST_CHANGES = "rest_changes"  # how often the usual share of rest moved by a tenth of the swim
SENSOR_CHANGES = "sensor_changes"  # another watch, or a strap for the wrist
SENSOR_NOT_NAMED = "sensor_not_named"  # workouts
METER_CHANGES = "meter_changes"
METER_NOT_NAMED = "meter_not_named"  # rides
JUMPS = "sudden_jumps"
BREAKS = "breaks"
CAUSES: tuple[str, ...] = (POOL_SETTINGS, POOL_CHANGES, POOL_SET_WRONG, STROKES, STROKE_CHANGES,
                           STROKE_NOT_NAMED, REST_CHANGES, SENSOR_CHANGES, SENSOR_NOT_NAMED, METER_CHANGES,
                           METER_NOT_NAMED, JUMPS, BREAKS)
REST_SIDE = 15  # swims on each side of such a change
REST_MOVED = 0.1
JUMP_SIDE = 8  # workouts on each side of a jump ...
JUMP_LEAST = 0.06  # ... whose middles differ by this much (ln) ...
JUMP_SURE = 4.0  # ... and by this many times what scatter alone does


@dataclass(frozen=True)
class AskCheck:
    """One question, asked every four weeks over the whole history."""

    against: str
    asked: int
    ranged: int  # with a change and a range
    answerable: int  # enough workouts that a real change would be seen (``Followed.can_answer``)
    verdicts: dict[str, int]
    why_not: dict[str, int]
    new_words: int  # how often another word than the last one came up

    def __post_init__(self) -> None:
        expect(self.against in AGAINST and all(is_whole(v) and v >= 0 for v in (
            self.asked, self.ranged, self.answerable, self.new_words))
            and max(self.ranged, self.answerable, self.new_words) <= self.asked
            and _counts(self.verdicts, VERDICTS) and _counts(self.why_not, WHY_NOT)
            and sum(self.verdicts.values()) == self.asked
            and sum(self.why_not.values()) == self.verdicts.get(CANT_SAY, 0), Stage.PROGRESS)

    def to_dict(self) -> dict[str, Any]:
        return {"against": self.against, "asked": self.asked, "ranged": self.ranged,
                "answerable": self.answerable, "verdicts": dict(sorted(self.verdicts.items())),
                "why_not": dict(sorted(self.why_not.items())), "new_words": self.new_words}

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> AskCheck:
        return AskCheck(req_str(data["against"]), req_int(data["asked"]), req_int(data["ranged"]),
                        req_int(data["answerable"]), _read_counts(data["verdicts"]),
                        _read_counts(data["why_not"]), req_int(data["new_words"]))


def _counts(value: object, words: tuple[str, ...]) -> bool:
    return isinstance(value, dict) and all(k in words and is_whole(v) and v >= 0 for k, v in value.items())


def _read_counts(data: Mapping[str, Any]) -> dict[str, int]:
    return {req_str(k): req_int(v) for k, v in data.items()}


@dataclass(frozen=True)
class SportCheck:
    family: str
    workouts: int
    marked: dict[str, int]  # by kind of marker: workouts that have it
    unmarked: dict[str, int]  # "kind:reason": workouts that have no such marker, and why
    next_asked: int
    next_held: int
    few_asked: int
    few_held: int
    followed: int  # the workouts that both were asked of: the ones the line follows
    asks: tuple[AskCheck, ...]
    causes: dict[str, int]  # by a word of ``CAUSES``
    ranges_fit: bool  # one gate, never the only one: see the module's text
    doubts: tuple[str, ...]

    def __post_init__(self) -> None:
        expect(self.family in FOLLOWED and _counts(self.marked, KINDS)
               and _counts(self.unmarked, tuple(f"{k}:{r}" for k in KINDS for r in REASONS))
               and _counts(self.causes, CAUSES)
               and all(is_whole(v) and v >= 0 for v in (self.workouts, self.next_asked, self.next_held,
                                                        self.few_asked, self.few_held, self.followed))
               and self.next_held <= self.next_asked and self.few_held <= self.few_asked
               and isinstance(self.asks, tuple) and all(isinstance(a, AskCheck) for a in self.asks)
               and isinstance(self.ranges_fit, bool) and isinstance(self.doubts, tuple)
               and all(d in DOUBTS for d in self.doubts) and self.ranges_fit == (not self.doubts),
               Stage.PROGRESS)

    def to_dict(self) -> dict[str, Any]:
        return {"family": self.family, "workouts": self.workouts, "marked": dict(sorted(self.marked.items())),
                "unmarked": dict(sorted(self.unmarked.items())), "next_asked": self.next_asked,
                "next_held": self.next_held, "few_asked": self.few_asked, "few_held": self.few_held,
                "followed": self.followed, "asks": [a.to_dict() for a in self.asks],
                "causes": dict(sorted(self.causes.items())),
                "ranges_fit": self.ranges_fit, "doubts": list(self.doubts)}

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> SportCheck:
        return SportCheck(req_str(data["family"]), req_int(data["workouts"]), _read_counts(data["marked"]),
                          _read_counts(data["unmarked"]), req_int(data["next_asked"]),
                          req_int(data["next_held"]), req_int(data["few_asked"]), req_int(data["few_held"]),
                          req_int(data["followed"]),
                          tuple(AskCheck.from_dict(a) for a in data["asks"]), _read_counts(data["causes"]),
                          req_bool(data["ranges_fit"]), tuple(req_str(d) for d in data["doubts"]))


@dataclass(frozen=True)
class BacktestReport:
    """Safe to paste: counts, shares and fixed words."""

    sports: tuple[SportCheck, ...]
    settings_version: str

    def __post_init__(self) -> None:
        expect(isinstance(self.sports, tuple) and all(isinstance(s, SportCheck) for s in self.sports)
               and isinstance(self.settings_version, str), Stage.PROGRESS)

    def to_dict(self) -> dict[str, Any]:
        return {"sports": [s.to_dict() for s in self.sports], "settings_version": self.settings_version}

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> BacktestReport:
        return BacktestReport(tuple(SportCheck.from_dict(s) for s in data["sports"]),
                              req_str(data["settings_version"]))

    def lines(self) -> tuple[str, ...]:
        """The report as text, for pasting."""
        out = [f"Progress back-test ({self.settings_version})",
               "It checks whether the ranges fit the data. It can't see a wrong cause: look at the counts."]
        for sport in self.sports:
            out.append("")
            out.append(f"{sport.family}: the ranges " + ("fit" if sport.ranges_fit else
                       f"are NOT shown to fit ({', '.join(sport.doubts)})"))
            out.append(f"  workouts: {sport.workouts}; with a marker: " + (", ".join(
                f"{kind} {count}" for kind, count in sorted(sport.marked.items())) or "none"))
            if sport.unmarked:
                out.append("  without: " + ", ".join(
                    f"{why} {n}" for why, n in sorted(sport.unmarked.items())))
            out.append(f"  of the {sport.followed} the line follows, "
                       f"the 80 % range held the next workout: {_told(sport.next_held, sport.next_asked)}; "
                       f"the mean of the next three: {_told(sport.few_held, sport.few_asked)}")
            if sport.causes:
                out.append("  may point at another cause: " + ", ".join(
                    f"{word} {n}" for word, n in sorted(sport.causes.items())))
            for ask in sport.asks:
                words = ", ".join(f"{word} {_percent(ask.verdicts[word], ask.asked)}"
                                  for word in VERDICTS if ask.verdicts.get(word))
                out.append(f"  against {ask.against}: asked {ask.asked}; had a range "
                           f"{_percent(ask.ranged, ask.asked)}; enough to see a change "
                           f"{_percent(ask.answerable, ask.asked)}; {words or 'no word'}; "
                           f"another word {ask.new_words} times")
                if ask.why_not:
                    out.append("    can't say because: " + ", ".join(
                        f"{why} {n}" for why, n in sorted(ask.why_not.items())))
        return tuple(out)


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f} %" if whole else "-"


def _told(part: int, whole: int) -> str:
    return f"{_percent(part, whole)} of {whole}"


def _next_one(history: KindHistory) -> tuple[int, int]:
    """How many of the 80 % ranges held the very next workout."""
    asked = held = 0
    total = len(history.found)
    at = READ_FIRST
    while at < total:
        fit, start = history.fit(at + 1)
        # Every workout this stretch is the one to be asked for.
        until = min(total, start + history.s.segment)
        told = fit.foretold[at - start:until - start]
        miss = np.abs(fit.y[at - start:until - start] - told[:, 0])
        asked += until - at
        held += int((miss <= EIGHTY * told[:, 1]).sum())
        at = until
    return asked, held


def _next_few(history: KindHistory) -> tuple[int, int]:
    asked = held = 0
    at = READ_FIRST
    total = len(history.found)
    while at + NEXT_FEW <= total:
        if history.day[at + NEXT_FEW - 1] - history.day[at] <= NEXT_FEW_WITHIN_DAYS:
            fit, start = history.fit(at + NEXT_FEW)
            middle, spread, was = fit.foretell(at - start, np.arange(at, at + NEXT_FEW) - start)
            asked += 1
            held += int(abs(was - middle) <= EIGHTY * spread)
        at += NEXT_FEW
    return asked, held


def _asks(followed: Followed, family: str, against: str) -> AskCheck:
    histories = followed.of(family)
    days = np.sort(np.concatenate([h.day for h in histories]))
    first = min(h.found[0][0].start for h in histories)
    last = max(h.found[-1][0].start for h in histories)
    verdicts: Counter[str] = Counter()
    why_not: Counter[str] = Counter()
    asked = ranged = answerable = changes = 0
    word: str | None = None
    moment = first + timedelta(days=min(AGAINST[against], 365))
    while moment <= last:
        now = moment.timestamp() / 86400.0
        # Not in a year without a workout: one with a wrong date would water every share down.
        if int(np.searchsorted(days, now)) > int(np.searchsorted(days, now - 365.0)):
            found = followed.compare(family, moment, against, reasons=False)
            asked += 1
            verdicts[found.verdict] += 1
            if found.why_not is not None:
                why_not[found.why_not] += 1
            ranged += int(found.change is not None)
            answerable += int(found.change is not None and followed.can_answer(family, moment, against))
            if found.verdict != CANT_SAY:
                changes += int(word is not None and found.verdict != word)
                word = found.verdict
        moment += timedelta(days=ASK_EVERY_DAYS)
    return AskCheck(against, asked, ranged, answerable, dict(verdicts), dict(why_not), changes)


def sudden_jumps(values: Sequence[float]) -> int:
    """How often the values moved from one workout to the next and stayed there."""
    x = np.asarray(values, dtype=np.float64)
    if x.shape[0] < 2 * JUMP_SIDE:
        return 0
    scatter = 1.4826 * float(np.median(np.abs(np.diff(x)))) / math.sqrt(2.0)
    least = max(JUMP_LEAST, JUMP_SURE * 1.25 * scatter * math.sqrt(2.0 / JUMP_SIDE))
    return _moves(x, JUMP_SIDE, least)


def _moves(x: Any, side: int, least: float) -> int:
    """How often the middle of ``side`` values differs by ``least`` from that of the ``side`` before them."""
    size = np.zeros(x.shape[0] + 1)
    for i in range(side, x.shape[0] - side + 1):
        size[i] = abs(float(np.median(x[i:i + side]) - np.median(x[i - side:i])))
    found = 0
    while size.max() >= least:
        at = int(size.argmax())
        size[max(0, at - side):at + side + 1] = 0.0
        found += 1
    return found


def _changes(words: Sequence[str]) -> int:
    return sum(a != b for a, b in pairwise(words))


def _causes(followed: Followed, family: str, mine: list[ActivityMarkers]) -> dict[str, int]:
    """What could make the values move without the athlete getting better or worse, counted."""
    histories = followed.of(family)
    if not histories:
        return {}
    marked = sorted((m for m in mine if m.markers), key=lambda m: m.start)
    out = {JUMPS: sum(sudden_jumps([m.value for _, m in h.found]) for h in histories),
           BREAKS: followed.breaks(family)}
    if family == "swim":
        swims = [m for m in (a.marker(SWIM_PACE) for a in marked) if m is not None]
        pools, strokes = zip(*(m.group.split("|") for m in swims), strict=True)
        rests = [m.conditions[REST] for m in swims]
        out |= {POOL_SETTINGS: len(set(pools)), POOL_CHANGES: _changes(pools),
                POOL_SET_WRONG: sum(len(h.comparable(len(h.found))[2]) for h in histories),
                STROKES: len(set(strokes) - {UNTOLD}), STROKE_CHANGES: _changes(strokes),
                STROKE_NOT_NAMED: strokes.count(UNTOLD),
                REST_CHANGES: _moves(np.asarray(rests), REST_SIDE, REST_MOVED)}
        return out
    sensors = [m.sensor for m in marked]
    out |= {SENSOR_CHANGES: _changes(sensors), SENSOR_NOT_NAMED: sum(s.endswith(UNTOLD) for s in sensors)}
    meters = [m.meter for m in marked if m.marker(RIDE_POWER_HR) is not None]
    if meters:
        out |= {METER_CHANGES: _changes(meters), METER_NOT_NAMED: sum(m in ("", UNTOLD) for m in meters)}
    return out


def _check(followed: Followed, family: str, markers: list[ActivityMarkers], now: float) -> SportCheck:
    mine = [m for m in markers if m.family == family]
    marked = Counter(marker.kind for m in mine for marker in m.markers)
    unmarked = Counter(f"{kind}:{why}" for m in mine for kind, why in m.reasons.items())
    lead = followed.lead(family, now)
    # Without a line there is nothing to check for the page: then it is all of them, for the counts' sake.
    histories = [h.comparable(len(h.found))[0] for h in (followed.of(family) if lead is None else [lead])]
    ones = [_next_one(h) for h in histories]
    fews = [_next_few(h) for h in histories]
    next_asked, next_held = sum(a for a, _ in ones), sum(h for _, h in ones)
    few_asked, few_held = sum(a for a, _ in fews), sum(h for _, h in fews)
    doubts = []
    if next_asked < MIN_NEXT or few_asked < MIN_FEW:
        doubts.append(TOO_LITTLE)
    if next_asked and next_held < HELD_LEAST * next_asked:
        doubts.append(NEXT_MISSED)
    if few_asked and few_held < _least(few_asked):
        doubts.append(FEW_MISSED)
    return SportCheck(family, len(mine), dict(marked), dict(unmarked), next_asked, next_held, few_asked,
                      few_held, sum(len(h.found) for h in histories),
                      tuple(_asks(followed, family, against) for against in AGAINST)
                      if histories else (), _causes(followed, family, mine), not doubts, tuple(doubts))


def _least(asked: int) -> float:
    """How many of ``asked`` 80 % ranges must hold: 70 %, less one spread of plain luck when they are few."""
    return HELD_LEAST * asked - (math.sqrt(asked * 0.8 * 0.2) if asked < MIN_NEXT else 0.0)


@guard(Stage.PROGRESS)
def backtest(markers: Iterable[ActivityMarkers], settings: AnswerSettings | None = None, *,
             as_of: datetime | None = None) -> BacktestReport:
    """Check the ranges of every sport on the athlete's own history (some seconds for ten years). ``as_of``:
    the moment the answers are asked for, which says what each line follows; None: after the last workout."""
    listed = list(markers)
    expect(as_of is None or is_aware(as_of), Stage.PROGRESS)
    followed = follow(listed, settings)
    now = as_of.timestamp() / 86400.0 if as_of is not None else \
        max((m.start.timestamp() for m in listed), default=0.0) / 86400.0 + 1e-3
    there = {m.family for m in listed}
    sports = tuple(_check(followed, family, listed, now) for family in FOLLOWED if family in there)
    return BacktestReport(sports, followed.version)


__all__ = ["CAUSES", "DOUBTS", "AskCheck", "BacktestReport", "SportCheck", "backtest"]
