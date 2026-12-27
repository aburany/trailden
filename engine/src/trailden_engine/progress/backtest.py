"""Would the answers have been right, on this athlete's own past? A report without a value from it.

There is no truth to check against in a real history, so three things are checked that can be:

- **The next workouts.** Before every comparable workout the model foretells its value with an 80 % range,
  from the workouts before it. About 4 in 5 must fall inside. The same for the mean of the next three, which
  tests the level itself rather than the scatter of one day.
- **The same question later.** An answer given for a day is asked again with the workouts of the following
  four months read as well. A claim ("better", "worse") must keep its sign, and the later figure should lie
  in the range given at first.
- **Changing its mind.** How often "better" turned into "worse" or back within four months.

The verdict (``SportCheck.trusted``) decides whether a number may be shown at all. The report holds counts,
shares and fixed words only: no change in percent, no heart rate, no pace, no day, no name.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.serial import (
    expect,
    guard,
    guard_from_dict,
    is_number,
    is_whole,
    opt_float,
    req_int,
    req_str,
)
from trailden_engine.progress.answer import (
    AGAINST,
    BETTER,
    EIGHTY,
    FOLLOWED,
    VERDICTS,
    WHY_NOT,
    WORSE,
    AnswerSettings,
    Followed,
    KindHistory,
    follow,
)
from trailden_engine.progress.markers import REASONS, ActivityMarkers
from trailden_engine.progress.settings import KINDS

ASK_EVERY_DAYS = 14
LATER_DAYS = 120
NEXT_FEW = 3
NEXT_FEW_WITHIN_DAYS = 90.0
READ_FIRST = 20  # workouts of a kind before its foretelling is judged

# What the verdict asks for.
MIN_NEXT = 40  # foretold workouts
MIN_FEW = 10
HELD_LEAST = 0.70  # of the 80 % ranges
KEPT_LEAST = 0.85  # of the claims, when asked again later
MIN_CLAIMS = 5  # under this many claims there is nothing to keep
SWINGS_MOST = 0.5  # a year

# Why a sport is not trusted.
TOO_LITTLE = "too_little"
NEXT_MISSED = "next_missed"  # too few of the next workouts fell in their ranges
FEW_MISSED = "few_missed"  # the same for the mean of the next three
CLAIMS_TAKEN_BACK = "claims_taken_back"
CHANGES_ITS_MIND = "changes_its_mind"
DOUBTS: tuple[str, ...] = (TOO_LITTLE, NEXT_MISSED, FEW_MISSED, CLAIMS_TAKEN_BACK, CHANGES_ITS_MIND)


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


@dataclass(frozen=True)
class AskCheck:
    """One comparison (90 days, or a year), asked every two weeks over the whole history."""

    against: str
    asked: int
    ranged: int  # with a change and a range
    verdicts: dict[str, int]
    why_not: dict[str, int]
    later_asked: int  # asked again four months later
    later_held: int  # the later figure lies in the first range
    claims: int  # better or worse, and asked again
    claims_kept: int  # still the same sign
    swings: int  # better to worse or back, within four months

    def __post_init__(self) -> None:
        expect(self.against in AGAINST and all(is_whole(v) and v >= 0 for v in (
            self.asked, self.ranged, self.later_asked, self.later_held, self.claims, self.claims_kept,
            self.swings))
            and _counts(self.verdicts, VERDICTS) and _counts(self.why_not, WHY_NOT), Stage.PROGRESS)

    def to_dict(self) -> dict[str, Any]:
        return {"against": self.against, "asked": self.asked, "ranged": self.ranged,
                "verdicts": dict(sorted(self.verdicts.items())), "why_not":
                dict(sorted(self.why_not.items())), "later_asked": self.later_asked, "later_held":
                self.later_held, "claims": self.claims, "claims_kept": self.claims_kept, "swings":
                self.swings}

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> AskCheck:
        return AskCheck(req_str(data["against"]), req_int(data["asked"]), req_int(data["ranged"]),
                        _read_counts(data["verdicts"]), _read_counts(data["why_not"]),
                        req_int(data["later_asked"]), req_int(data["later_held"]), req_int(data["claims"]),
                        req_int(data["claims_kept"]), req_int(data["swings"]))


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
    asks: tuple[AskCheck, ...]
    swings_a_year: float | None
    trusted: bool
    doubts: tuple[str, ...]

    def __post_init__(self) -> None:
        expect(self.family in FOLLOWED and _counts(self.marked, KINDS)
               and _counts(self.unmarked, tuple(f"{k}:{r}" for k in KINDS for r in REASONS))
               and all(is_whole(v) and v >= 0 for v in (self.workouts, self.next_asked, self.next_held,
                                                        self.few_asked, self.few_held))
               and isinstance(self.asks, tuple) and all(isinstance(a, AskCheck) for a in self.asks)
               and (self.swings_a_year is None or is_number(self.swings_a_year))
               and isinstance(self.trusted, bool) and isinstance(self.doubts, tuple)
               and all(d in DOUBTS for d in self.doubts) and self.trusted == (not self.doubts),
               Stage.PROGRESS)

    def to_dict(self) -> dict[str, Any]:
        return {"family": self.family, "workouts": self.workouts, "marked": dict(sorted(self.marked.items())),
                "unmarked": dict(sorted(self.unmarked.items())), "next_asked": self.next_asked,
                "next_held": self.next_held, "few_asked": self.few_asked, "few_held": self.few_held,
                "asks": [a.to_dict() for a in self.asks], "swings_a_year": self.swings_a_year,
                "trusted": self.trusted, "doubts": list(self.doubts)}

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> SportCheck:
        doubts = tuple(req_str(d) for d in data["doubts"])
        return SportCheck(req_str(data["family"]), req_int(data["workouts"]), _read_counts(data["marked"]),
                          _read_counts(data["unmarked"]), req_int(data["next_asked"]),
                          req_int(data["next_held"]), req_int(data["few_asked"]), req_int(data["few_held"]),
                          tuple(AskCheck.from_dict(a) for a in data["asks"]),
                          opt_float(data["swings_a_year"]), bool(data["trusted"]), doubts)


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
        out = [f"Progress back-test ({self.settings_version})"]
        for sport in self.sports:
            out.append("")
            out.append(f"{sport.family}: {'a number may be shown' if sport.trusted else 'NO number yet'}"
                       + ("" if sport.trusted else f" ({', '.join(sport.doubts)})"))
            out.append(f"  workouts: {sport.workouts}; with a marker: " + (", ".join(
                f"{kind} {count}" for kind, count in sorted(sport.marked.items())) or "none"))
            if sport.unmarked:
                out.append("  without: " + ", ".join(
                    f"{why} {n}" for why, n in sorted(sport.unmarked.items())))
            out.append(f"  80 % range held the next workout: {_told(sport.next_held, sport.next_asked)}; "
                       f"the mean of the next three: {_told(sport.few_held, sport.few_asked)}")
            for ask in sport.asks:
                words = ", ".join(f"{word} {_percent(ask.verdicts.get(word, 0), ask.asked)}"
                                  for word in VERDICTS)
                out.append(f"  against {ask.against}: asked {ask.asked}; had a range "
                           f"{_percent(ask.ranged, ask.asked)}; {words}")
                if ask.why_not:
                    out.append("    can't say because: " + ", ".join(
                        f"{why} {n}" for why, n in sorted(ask.why_not.items())))
                out.append(f"    asked again four months later: in the first range "
                           f"{_told(ask.later_held, ask.later_asked)}; better/worse kept "
                           f"{_told(ask.claims_kept, ask.claims)}; changed its mind {ask.swings} times")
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


def _asks(followed: Followed, family: str, against: str) -> tuple[AskCheck, float]:
    histories = followed.of(family)
    first = min(h.found[0][0].start for h in histories)
    last = max(h.found[-1][0].start for h in histories)
    verdicts: Counter[str] = Counter()
    why_not: Counter[str] = Counter()
    asked = ranged = later_asked = later_held = claims = kept = swings = 0
    said: tuple[str, int] | None = None  # the last claim, and when
    moment = first + timedelta(days=AGAINST[against])
    while moment <= last:
        now = followed.compare(family, moment, against, reasons=False)
        asked += 1
        verdicts[now.verdict] += 1
        if now.why_not is not None:
            why_not[now.why_not] += 1
        if now.change is not None and now.low is not None and now.high is not None:
            ranged += 1
            later = moment + timedelta(days=LATER_DAYS)
            if later <= last:
                again = followed.compare(family, moment, against, reasons=False, read_until=later)
                if again.change is not None:
                    later_asked += 1
                    later_held += int(now.low <= again.change <= now.high)
                    if now.verdict in (BETTER, WORSE):
                        claims += 1
                        kept += int((again.change > 0) == (now.verdict == BETTER))
        if now.verdict in (BETTER, WORSE):
            soon = said is not None and (asked - said[1]) * ASK_EVERY_DAYS <= LATER_DAYS
            if said is not None and soon and said[0] != now.verdict:
                swings += 1
            said = now.verdict, asked
        moment += timedelta(days=ASK_EVERY_DAYS)
    return AskCheck(against, asked, ranged, dict(verdicts), dict(why_not), later_asked, later_held, claims,
                    kept, swings), asked * ASK_EVERY_DAYS / 365.25


def _check(followed: Followed, family: str, markers: list[ActivityMarkers]) -> SportCheck:
    mine = [m for m in markers if m.family == family]
    marked = Counter(marker.kind for m in mine for marker in m.markers)
    unmarked = Counter(f"{kind}:{why}" for m in mine for kind, why in m.reasons.items())
    histories = followed.of(family)
    ones = [_next_one(h) for h in histories]
    fews = [_next_few(h) for h in histories]
    next_asked, next_held = sum(a for a, _ in ones), sum(h for _, h in ones)
    few_asked, few_held = sum(a for a, _ in fews), sum(h for _, h in fews)
    asks: list[AskCheck] = []
    years = 0.0
    for against in AGAINST if histories else ():
        made, length = _asks(followed, family, against)
        asks.append(made)
        years = max(years, length)
    claims, kept = sum(a.claims for a in asks), sum(a.claims_kept for a in asks)
    swings = max((a.swings for a in asks), default=0)
    a_year = round(swings / years, 2) if years >= 1 else None
    doubts = []
    if next_asked < MIN_NEXT or few_asked < MIN_FEW or a_year is None:
        doubts.append(TOO_LITTLE)
    if next_asked and next_held < HELD_LEAST * next_asked:
        doubts.append(NEXT_MISSED)
    if few_asked and few_held < _least(few_asked):
        doubts.append(FEW_MISSED)
    if claims >= MIN_CLAIMS and kept < KEPT_LEAST * claims:
        doubts.append(CLAIMS_TAKEN_BACK)
    if a_year is not None and a_year > SWINGS_MOST:
        doubts.append(CHANGES_ITS_MIND)
    return SportCheck(family, len(mine), dict(marked), dict(unmarked), next_asked, next_held, few_asked,
                      few_held, tuple(asks), a_year, not doubts, tuple(doubts))


def _least(asked: int) -> float:
    """How many of ``asked`` 80 % ranges must hold: 70 %, less one spread of plain luck when they are few."""
    return HELD_LEAST * asked - (math.sqrt(asked * 0.8 * 0.2) if asked < MIN_NEXT else 0.0)


@guard(Stage.PROGRESS)
def backtest(markers: Iterable[ActivityMarkers], settings: AnswerSettings | None = None) -> BacktestReport:
    """Check the answers of every sport on the athlete's own history (some seconds for ten years)."""
    listed = list(markers)
    followed = follow(listed, settings)
    there = {m.family for m in listed}
    sports = tuple(_check(followed, family, listed) for family in FOLLOWED if family in there)
    return BacktestReport(sports, followed.version)


__all__ = ["DOUBTS", "AskCheck", "BacktestReport", "SportCheck", "backtest"]
