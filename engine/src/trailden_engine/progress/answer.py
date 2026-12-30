"""How has my level moved over the years, and am I better than a year ago? One answer per sport.

``follow(markers)`` reads the stored markers of an athlete; ``Followed.answer(family, day)`` answers for a day
from the workouts before it, nothing later. An answer has

- the **level over the years** (``Level``): one point for each year back, against now, each with the range
  that should hold the truth 4 times in 5. This is the main result;
- the **questions** (``AnswerSettings.questions``): against a year ago, three and five years ago. Each is a
  change in percent, its range, and a word. Against 90 days ago only where the workouts are so many that a
  real change of 6 % would be seen in a useful share of cases (``AnswerSettings.useful``);
- **notes**: what the numbers can't see, a break, a pool set wrongly.

**The words.** ``better`` / ``worse``, for swims ``faster`` / ``slower``: only when a change the other way is
very unlikely (``sure``), the change is worth a word (``worth``), and the same word held four weeks before
(``hold_days``). ``same``: the workouts by themselves rule out a change of 6 % either way. ``cant_say``:
everything else, with a fixed code for the reason. Which kinds of marker may get a word at all stands in
``settings.WORDS``.

**Better is better at the same effort,** not faster: the markers are output per heart beat. Swims have no
heart rate, so there the answer is about pace and says so.

**After a break** (weeks with few workouts of this sport, or none) the first weeks are slower for nearly
everyone. For as long as the break was (two months at least, four at most) there is no word, and a note tells
of the break.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np

from trailden_engine.errors import Stage
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    is_aware,
    is_number,
    is_whole,
    iso,
    opt_float,
    parse_iso,
    req_float,
    req_int,
    req_str,
)
from trailden_engine.progress.markers import (
    BY_HAND,
    CADENCE_LOCK,
    E_BIKE,
    HAS_POWER,
    INDOOR,
    MISCOUNTED,
    MIXED_STROKES,
    NO_ALTITUDE,
    NO_HEART_RATE,
    NO_OUTPUT,
    NO_STEADY_STRETCH,
    NOT_READ,
    TOO_HIGH,
    TOO_HILLY,
    ActivityMarkers,
    Marker,
)
from trailden_engine.progress.model import Change, Fit, ModelSettings, seen_of
from trailden_engine.progress.pools import ALONE, LAST, same_time_other_setting, settings_seen
from trailden_engine.progress.settings import (
    HIKE_CLIMB_HR,
    KIND_FAMILY,
    KINDS,
    RIDE_CLIMB_HR,
    RIDE_POWER_HR,
    RUN_HR,
    SWIM_PACE,
    UNTOLD,
    WORDS,
    versioned,
)

SAME, CANT_SAY = "same", "cant_say"
VERDICTS: tuple[str, ...] = ("better", "worse", "faster", "slower", SAME, CANT_SAY)

AGAINST_90 = "90_days"
AGAINST_YEAR = "a_year"
AGAINST_3 = "three_years"
AGAINST_5 = "five_years"
AGAINST: dict[str, int] = {AGAINST_90: 90, AGAINST_YEAR: 365, AGAINST_3: 1096, AGAINST_5: 1826}

# Why there is no word.
NO_MARKERS = "no_markers"  # no workout of this sport can be compared at all
FEW_NOW = "few_now"
FEW_THEN = "few_then"
OTHER_POOL = "other_pool"  # the swims then were in a pool of another length
OTHER_STROKE = "other_stroke"  # ... or in another stroke
WIDE = "wide"  # the range is too wide to call
WIDE_SENSOR = "wide_sensor"  # ... because another watch, heart-rate sensor or power meter was used then
WIDE_STEP = "wide_step"  # the values may have jumped, as with a new sensor the files don't tell of
STROKE_UNTOLD = "stroke_untold"  # the files don't name the stroke
LINE_ONLY = "line_only"  # this kind never gets a word (``WORDS``)
AFTER_BREAK = "after_break"
JUST_NOW = "just_now"  # it has not held for four weeks yet
WHY_NOT: tuple[str, ...] = (NO_MARKERS, FEW_NOW, FEW_THEN, OTHER_POOL, OTHER_STROKE, WIDE, WIDE_SENSOR,
                            WIDE_STEP, STROKE_UNTOLD, LINE_ONLY, AFTER_BREAK, JUST_NOW)

# The kinds of reason (``Reason.code``): of a comparison ...
R_SESSIONS = "sessions"  # how many workouts could be compared, now and then
R_WORKOUT = "workout"  # one workout that moved the answer
R_HILLS = "hills"  # there were more, or fewer, hills than then: taken out
R_EFFORT = "effort"  # it went harder, or easier, than then: taken out
R_SENSOR = "sensor"
R_REST = "rest"  # swims: more, or less, rest at the wall than then: taken out
R_REPEAT = "repeat"  # swims: longer, or shorter, stretches without a rest: taken out
R_BREAK_THEN = "break_then"  # that time was just after a break
# ... and notes about the sport as a whole.
N_PACE_ONLY = "pace_only"
N_STROKE_UNTOLD = "stroke_not_named"
N_HEART = "heart"  # a medicine would look the same
N_METER = "meter"  # ... and so would a new power meter: the files don't name it
N_CLIMBS = "climbs"
N_HIKES = "hikes"
N_BACK = "back"  # back after a break
N_BREAK_NOW = "break_now"  # the last workout, or the last one that can be compared, is weeks ago
N_POOL_SET = "pool_set"  # some swims look as if the watch had been set to another pool
N_JUMP = "jump"  # the values jumped, and the files don't name the sensor
N_SAME_TIME = "same_time"  # another pool setting, and the same time for a length
REASON_CODES: tuple[str, ...] = (R_SESSIONS, R_WORKOUT, R_HILLS, R_EFFORT, R_SENSOR, R_REST, R_REPEAT,
                                 R_BREAK_THEN, N_PACE_ONLY, N_STROKE_UNTOLD, N_HEART, N_METER, N_CLIMBS,
                                 N_HIKES, N_BACK, N_BREAK_NOW, N_POOL_SET, N_JUMP, N_SAME_TIME)

# Where his other workouts of a sport are (``Followed.elsewhere``), and how the followed ones are told.
IN_POOL, IN_STROKE, WITH_POWER, COMPARED = "pool", "stroke", "power", "compared"
ELSEWHERE = {IN_POOL: "in this pool", IN_STROKE: "in this stroke", WITH_POWER: "with a power meter",
             COMPARED: "that can be compared"}

EIGHTY = 1.2816  # an 80 % range reaches this many spreads to each side


@dataclass(frozen=True)
class AnswerSettings:
    """When a change gets a word. ``sure``: how many spreads the change must be away from none. ``jump``: no
    word when a sudden jump of the values is likelier than this to be a sensor the files don't name: nobody
    gets fitter from one day to the next."""

    questions: tuple[str, ...] = (AGAINST_YEAR, AGAINST_3, AGAINST_5)
    maybe: tuple[str, ...] = (AGAINST_90,)  # asked only where it can be answered (``useful``)
    sure: float = 1.6
    jump: float = 0.1
    jump_told: float = 0.75  # the level over the years: so likely a jump is told in a note
    worth: float = 0.015  # a change under this (ln) never gets a word
    real: float = 0.06  # ln: the change that ``same`` rules out and that ``useful`` is about
    useful: float = 1 / 3  # a question in ``maybe`` needs this chance of seeing such a change
    hold_days: float = 28.0  # a word must have held this long; 0: at once
    around_days: float = 90.0  # workouts this near to a day are the ones around it
    min_around: int = 3  # and this many are needed, now and then
    line_min: int = 12  # comparable workouts in all before there is a level over the years
    stale_days: float = 365.0  # the level is shown until this long after the last few workouts
    break_days: float = 42.0  # so long without a workout is a break ...
    break_times: float = 4.0  # ... when it is also this many times the usual gap between two
    thin_days: float = 56.0  # so long with a few workouts is one too (an illness, with a swim now and again)
    thin_times: float = 5.0  # ... when the gaps are this many times the usual one on average
    pause_days: float = 21.0  # the last workout this long ago is told
    back_days: tuple[float, float] = (56.0, 120.0)  # how long "after a break" lasts: least and most
    segment: int = 600  # a sport's history is read in stretches of at most this many workouts ...
    segment_step: int = 200  # ... that start this many apart
    model: ModelSettings = field(default_factory=ModelSettings)

    def __post_init__(self) -> None:
        above = (self.sure, self.jump, self.jump_told, self.worth, self.real, self.around_days,
                 self.stale_days, self.break_days, self.break_times,
                 self.thin_days, self.thin_times, self.pause_days)
        expect(isinstance(self.questions, tuple) and isinstance(self.maybe, tuple)
               and len(set(self.questions + self.maybe)) == len(self.questions + self.maybe)
               and all(q in AGAINST for q in self.questions + self.maybe)
               and all(is_number(v) and v > 0 for v in above) and is_number(self.useful)
               and 0 <= self.useful <= 1 and is_number(self.hold_days) and self.hold_days >= 0
               and is_whole(self.min_around) and self.min_around >= 1 and is_whole(self.line_min)
               and self.line_min >= 1 and isinstance(self.back_days, tuple) and len(self.back_days) == 2
               and all(is_number(v) for v in self.back_days) and 0 <= self.back_days[0] <= self.back_days[1]
               and is_whole(self.segment) and is_whole(self.segment_step)
               and 0 < self.segment_step <= self.segment and isinstance(self.model, ModelSettings),
               Stage.PROGRESS)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {name: float(getattr(self, name)) for name in _FLOATS}
        out |= {name: getattr(self, name) for name in _WHOLES}
        return out | {"questions": list(self.questions), "maybe": list(self.maybe),
                      "back_days": [float(v) for v in self.back_days], "model": self.model.to_dict()}

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> AnswerSettings:
        made: dict[str, Any] = {name: req_float(data[name]) for name in _FLOATS}
        made |= {name: req_int(data[name]) for name in _WHOLES}
        low, high = data["back_days"]
        return AnswerSettings(**made, questions=tuple(req_str(q) for q in data["questions"]),
                              maybe=tuple(req_str(q) for q in data["maybe"]),
                              back_days=(req_float(low), req_float(high)),
                              model=ModelSettings.from_dict(data["model"]))

    def version(self) -> str:
        """What every stored answer carries: the engine's version, and a short hash of these settings and of
        the words."""
        return versioned({"model": "progress-answer", **self.to_dict(),
                          "words": {k: list(v) if v else None for k, v in WORDS.items()}})


_FLOATS = ("sure", "jump", "jump_told", "worth", "real", "useful", "hold_days", "around_days", "stale_days",
           "break_days", "break_times", "thin_days", "thin_times", "pause_days")
_WHOLES = ("min_around", "line_min", "segment", "segment_step")


@dataclass(frozen=True, repr=False)
class Reason:
    """One reason or note: a fixed code and its numbers. ``reason_en`` makes the sentence."""

    code: str
    values: dict[str, float | str | None]

    def __post_init__(self) -> None:
        expect(self.code in REASON_CODES and isinstance(self.values, dict)
               and all(isinstance(k, str) and (v is None or isinstance(v, str) or is_number(v))
                       for k, v in self.values.items()), Stage.PROGRESS)

    def __repr__(self) -> str:  # never a value
        return f"Reason({self.code})"

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "values": dict(sorted(self.values.items()))}

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> Reason:
        return Reason(req_str(data["code"]), dict(data["values"]))


def _in_order(low: float | None, change: float | None, high: float | None) -> bool:
    """A change inside its range, or none of the three."""
    if low is None or change is None or high is None:
        return low is change is high
    return is_number(low) and is_number(change) and is_number(high) and low <= change <= high


@dataclass(frozen=True, repr=False)
class Comparison:
    """Now against one day in the past."""

    against: str  # ``AGAINST_*``
    verdict: str
    why_not: str | None  # ``cant_say`` only: a code of ``WHY_NOT``
    change: float | None  # percent; None: too few workouts to work one out
    low: float | None  # the 80 % range, percent
    high: float | None
    sessions_now: int
    sessions_then: int
    kind: str | None  # the marker it rests on
    reasons: tuple[Reason, ...]

    def __post_init__(self) -> None:
        expect(self.against in AGAINST and self.verdict in VERDICTS
               and (self.why_not in WHY_NOT if self.verdict == CANT_SAY else self.why_not is None)
               and _in_order(self.low, self.change, self.high)
               and is_whole(self.sessions_now) and is_whole(self.sessions_then)
               and (self.kind is None or self.kind in KINDS)
               and isinstance(self.reasons, tuple) and all(isinstance(r, Reason) for r in self.reasons),
               Stage.PROGRESS)

    def __repr__(self) -> str:  # never a value, nor what it says
        return f"Comparison({self.against}, reasons={len(self.reasons)})"

    def to_dict(self) -> dict[str, Any]:
        return {"against": self.against, "verdict": self.verdict, "why_not": self.why_not,
                "change": finite(self.change), "low": finite(self.low), "high": finite(self.high),
                "sessions_now": self.sessions_now, "sessions_then": self.sessions_then, "kind": self.kind,
                "reasons": [r.to_dict() for r in self.reasons]}

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> Comparison:
        why, kind = data["why_not"], data["kind"]
        return Comparison(
            against=req_str(data["against"]), verdict=req_str(data["verdict"]),
            why_not=None if why is None else req_str(why), change=opt_float(data["change"]),
            low=opt_float(data["low"]), high=opt_float(data["high"]),
            sessions_now=req_int(data["sessions_now"]), sessions_then=req_int(data["sessions_then"]),
            kind=None if kind is None else req_str(kind),
            reasons=tuple(Reason.from_dict(r) for r in data["reasons"]))


@dataclass(frozen=True, repr=False)
class LevelPoint:
    """The level on a day against the level now, in percent (-3: 3 % lower then)."""

    day: datetime
    change: float | None  # None: too few comparable workouts around that day
    low: float | None
    high: float | None
    sessions: int

    def __post_init__(self) -> None:
        expect(is_aware(self.day) and is_whole(self.sessions) and _in_order(self.low, self.change, self.high),
               Stage.PROGRESS)

    def __repr__(self) -> str:
        return f"LevelPoint(known={self.change is not None})"

    def to_dict(self) -> dict[str, Any]:
        return {"day": iso(self.day), "change": finite(self.change), "low": finite(self.low),
                "high": finite(self.high), "sessions": self.sessions}

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> LevelPoint:
        return LevelPoint(parse_iso(data["day"], Stage.PROGRESS), opt_float(data["change"]),
                          opt_float(data["low"]), opt_float(data["high"]), req_int(data["sessions"]))


@dataclass(frozen=True, repr=False)
class Level:
    """A sport's level over the years, from one kind of marker."""

    kind: str
    group: str  # swims: the pool setting and the stroke, as ``25.00|freestyle``; else empty
    now: datetime  # the day the points are held against: today, or the last one with enough workouts
    points: tuple[LevelPoint, ...]  # the oldest first; the last one is ``now`` itself, a change of 0

    def __post_init__(self) -> None:
        expect(self.kind in KINDS and isinstance(self.group, str) and is_aware(self.now)
               and isinstance(self.points, tuple) and all(isinstance(p, LevelPoint) for p in self.points),
               Stage.PROGRESS)

    def __repr__(self) -> str:
        return f"Level({self.kind}, points={len(self.points)})"

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "group": self.group, "now": iso(self.now),
                "points": [p.to_dict() for p in self.points]}

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> Level:
        return Level(req_str(data["kind"]), req_str(data["group"]), parse_iso(data["now"], Stage.PROGRESS),
                     tuple(LevelPoint.from_dict(p) for p in data["points"]))


@dataclass(frozen=True, repr=False)
class SportAnswer:
    family: str
    as_of: datetime  # aware, UTC: only workouts that started before it were read
    level: Level | None  # None: too few comparable workouts for this sport (``too_few_en``)
    comparisons: tuple[Comparison, ...]  # empty when there is no level, or the kind never gets a word
    notes: tuple[Reason, ...]
    version: str  # ``AnswerSettings.version()``

    def __post_init__(self) -> None:
        expect(self.family in FOLLOWED and is_aware(self.as_of) and isinstance(self.comparisons, tuple)
               and (self.level is None or isinstance(self.level, Level))
               and all(isinstance(c, Comparison) for c in self.comparisons)
               and isinstance(self.notes, tuple) and all(isinstance(n, Reason) for n in self.notes)
               and isinstance(self.version, str), Stage.PROGRESS)

    def __repr__(self) -> str:
        return f"SportAnswer({self.family}, comparisons={len(self.comparisons)})"

    def to_dict(self) -> dict[str, Any]:
        return {"family": self.family, "as_of": iso(self.as_of),
                "level": None if self.level is None else self.level.to_dict(),
                "comparisons": [c.to_dict() for c in self.comparisons],
                "notes": [n.to_dict() for n in self.notes], "version": self.version}

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> SportAnswer:
        level = data["level"]
        return SportAnswer(req_str(data["family"]), parse_iso(data["as_of"], Stage.PROGRESS),
                           None if level is None else Level.from_dict(level),
                           tuple(Comparison.from_dict(c) for c in data["comparisons"]),
                           tuple(Reason.from_dict(n) for n in data["notes"]), req_str(data["version"]))


# The sports that can have an answer, in the order they matter to him.
FOLLOWED: tuple[str, ...] = ("swim", "ride", "walk_hike", "run")


def _day(moment: datetime) -> float:
    return moment.timestamp() / 86400.0


def _moment(day: float) -> datetime:
    return datetime.fromtimestamp(day * 86400.0, UTC)


class KindHistory:
    """The comparable markers of one kind (and one ``Marker.group``), in time order, and what the model makes
    of them.

    The model reads a long history in stretches (``AnswerSettings.segment``) that start at fixed places, so a
    day's answer reads the same stretch whatever comes later."""

    def __init__(self, kind: str, group: str, found: list[tuple[ActivityMarkers, Marker]],
                 s: AnswerSettings, *, one_setting: bool = False) -> None:
        self.kind, self.group, self.s = kind, group, s
        self.found = sorted(found, key=lambda pair: (pair[0].start, pair[1].value))
        self.day = np.asarray([_day(a.start) for a, _ in self.found], dtype=np.float64)
        self._fits: dict[int, Fit] = {}
        self._parts: dict[tuple[int, int], KindHistory] = {}
        self._settings: list[int] = []  # swims: which real pool each belongs to (``pools.settings_seen``)
        if kind == SWIM_PACE and not one_setting:
            self._settings = self._seen(len(self.found))

    def before(self, day: float) -> int:
        return int(np.searchsorted(self.day, day, side="left"))

    def around(self, day: float, n: int, *, after: bool) -> Any:
        """The workouts among the first ``n`` that lie around a day (``after``: on both sides of it)."""
        apart = self.day[:n] - day
        reach = self.s.around_days
        return np.flatnonzero((apart > -reach) & (apart <= (reach if after else 0.0)))

    def comparable(self, n: int) -> tuple[KindHistory, int, Any]:
        """Of the first ``n`` workouts those that can be held against each other, as a history of its own: all
        of them, but for swims with the watch set to another pool than most of the last year's. The last
        value: the days of the swims left out."""
        if n == 0 or not any(self._settings):
            return self, n, self.day[:0]
        # As it looked then: the next few swims change what is said of the last ones.
        labels = np.asarray(self._seen(n))
        lately = labels[(self.day[:n] > self.day[n - 1] - 365.0) & (labels != ALONE)].tolist()
        main = max(sorted(set(lately)), key=lately.count) if lately else 0
        mine = np.flatnonzero(labels == main)
        whole = np.flatnonzero(np.asarray(self._settings) == main)
        # Nearly always the start of what it is today, so one model serves all of its days.
        key, at = ((main, 0), whole) if np.array_equal(mine, whole[:mine.shape[0]]) else ((main, n), mine)
        if key not in self._parts:
            self._parts[key] = KindHistory(self.kind, self.group, [self.found[i] for i in at], self.s,
                                           one_setting=True)
        return self._parts[key], int(mine.shape[0]), self.day[:n][labels != main]

    def _seen(self, n: int) -> list[int]:
        return settings_seen([m.value for _, m in self.found[:n]], self.day[:n].tolist())

    def fit(self, n: int) -> tuple[Fit, int]:
        """The model that has read the first ``n`` workouts (and maybe more), and where its stretch starts."""
        s = self.s
        start = 0 if n <= s.segment else math.ceil((n - s.segment) / s.segment_step) * s.segment_step
        if start not in self._fits:
            part = self.found[start:start + s.segment]
            numbers = s.model.kinds[self.kind]
            self._fits[start] = Fit(seen_of(
                self.day[start:start + s.segment].tolist(), [m.value for _, m in part],
                [m.noise for _, m in part], [m.conditions for _, m in part],
                [_sensor(self.kind, a) for a, _ in part], [self._often(a) for a, _ in part],
                numbers), numbers, s.model)
        return self._fits[start], start

    def _often(self, activity: ActivityMarkers) -> float:
        """How often a year something that measures may have changed without the file telling."""
        m = self.s.model
        if activity.sensor.endswith(UNTOLD):
            return m.steps_untold
        unnamed = self.kind == RIDE_POWER_HR and activity.meter in ("", UNTOLD)
        return m.steps_meter if unnamed else m.steps_told

    def track_record(self, n: int) -> float:
        """How much wider than foretold the last workouts scattered (1: as foretold, or less)."""
        fit, start = self.fit(n)
        told = fit.foretold[max(0, n - start - 60):n - start]
        miss = (fit.y[max(0, n - start - 60):n - start] - told[:, 0]) / told[:, 1]
        square = float(np.minimum(miss**2, 9.0).sum())
        return math.sqrt(max(1.0, (square + 20.0) / (miss.shape[0] + 20.0)))


@dataclass(frozen=True, repr=False)
class _Part:
    """One comparison as it is worked out."""

    history: KindHistory
    n: int
    change: Change
    sd: float
    now: Any  # indexes of the workouts around now, and then
    then: Any


@dataclass(frozen=True, repr=False)
class _Break:
    weeks: int
    ago: float  # days since its end; 0: it is still going on


class Followed:
    """An athlete's markers, ready to answer. Made by ``follow``."""

    def __init__(self, markers: list[ActivityMarkers], s: AnswerSettings) -> None:
        self.s = s
        self.version = s.version()
        by_kind: dict[tuple[str, str], list[tuple[ActivityMarkers, Marker]]] = {}
        days: dict[str, list[float]] = {}
        for activity in markers:
            days.setdefault(activity.family, []).append(_day(activity.start))
            for marker in activity.markers:
                by_kind.setdefault((marker.kind, marker.group), []).append((activity, marker))
        self.histories = [KindHistory(kind, group, by_kind[kind, group], s)
                          for kind, group in sorted(by_kind)]
        self.trained = {family: np.sort(np.asarray(found)) for family, found in days.items()}

    def __repr__(self) -> str:
        return f"Followed(histories={len(self.histories)})"

    def families(self) -> tuple[str, ...]:
        """The sports with any marker at all."""
        there = {KIND_FAMILY[h.kind] for h in self.histories}
        return tuple(f for f in FOLLOWED if f in there)

    def of(self, family: str) -> list[KindHistory]:
        return [h for h in self.histories if KIND_FAMILY[h.kind] == family]

    # ------------------------------------------------------------ what is followed

    def lead(self, family: str, now: float) -> KindHistory | None:
        """The one kind (and pool setting, and stroke) a sport is followed by: the one with the most workouts
        in the last year, among those with enough of them for a level. A kind that may get a word counts
        double. One at a time: two kinds together would let the word rest on one that must not have any."""
        best, most = None, (False, 0, 0)
        for history in self.of(family):
            n = history.before(now)
            lately = n - history.before(now - 365.0)
            count = (n >= self.s.line_min, lately * (1 if WORDS[history.kind] is None else 2), n)
            if lately and count > most:
                best, most = history, count
        return best

    def _measured(self, history: KindHistory, now: float, then: float) -> _Part:
        """The change of the level between two days, from the workouts before the later one."""
        part, n, _ = history.comparable(history.before(now))
        near_now = part.around(now, n, after=False)
        near_then = part.around(then, n, after=True)
        if n == 0:
            return _Part(part, n, Change(0.0, math.inf, 0.0, 0.0, np.zeros(0)), math.inf, near_now, near_then)
        fit, start = part.fit(n)
        change = fit.change(now, then, n - start)
        return _Part(part, n, change, change.sd * part.track_record(n), near_now, near_then)

    # ------------------------------------------------------------ the answer

    @guard(Stage.PROGRESS)
    def answer(self, family: str, as_of: datetime) -> SportAnswer:
        """The answer of one sport for one moment, from the workouts that started before it."""
        expect(family in FOLLOWED and is_aware(as_of), Stage.PROGRESS)
        level = self.years(family, as_of)
        asked: list[Comparison] = []
        if level is not None and WORDS[level.kind] is not None:
            for against in (*self.s.maybe, *self.s.questions):
                if against in self.s.maybe and not self.can_answer(family, as_of, against):
                    continue
                found = self.compare(family, as_of, against)
                # Five years are only asked where they can have an answer: not of a short history, nor where
                # the files don't name what measured (over five years a new one is likely).
                if against != AGAINST_5 or (found.change is not None and found.why_not != WIDE_STEP):
                    asked.append(found)
        notes = () if level is None else self._notes(family, level, _day(as_of))
        return SportAnswer(family, as_of.astimezone(UTC), level, tuple(asked), notes, self.version)

    @guard(Stage.PROGRESS)
    def compare(self, family: str, as_of: datetime, against: str, *, reasons: bool = True) -> Comparison:
        """One comparison, whether or not ``answer`` would ask it."""
        expect(family in FOLLOWED and is_aware(as_of) and against in AGAINST, Stage.PROGRESS)
        now = _day(as_of)
        history = self.lead(family, now)
        if history is not None:
            now = self._asked_day(history, now)
        then = now - AGAINST[against]
        if history is None:
            return Comparison(against, CANT_SAY, FEW_NOW if self.of(family) else NO_MARKERS, None, None, None,
                              0, 0, None, ())
        part = self._measured(history, now, then)
        few = min(len(part.now), len(part.then)) < self.s.min_around
        verdict, why_not = self._word(family, history, part, now, then)
        if few:
            return Comparison(against, verdict, why_not, None, None, None, len(part.now), len(part.then),
                              history.kind, ())
        mean, reach = part.change.mean, EIGHTY * part.sd
        return Comparison(against, verdict, why_not, _percent(mean), _percent(mean - reach),
                          _percent(mean + reach), len(part.now), len(part.then), history.kind,
                          self._reasons(family, part, then) if reasons else ())

    @guard(Stage.PROGRESS)
    def can_answer(self, family: str, as_of: datetime, against: str) -> bool:
        """Whether a real change of ``AnswerSettings.real`` would get its word in a useful share of cases,
        with the workouts there are around the two days."""
        expect(family in FOLLOWED and is_aware(as_of) and against in AGAINST, Stage.PROGRESS)
        return self.chance(family, as_of, against) >= self.s.useful

    def chance(self, family: str, as_of: datetime, against: str) -> float:
        """How likely a real change of ``real`` would be called better (or faster) now."""
        now = _day(as_of)
        history = self.lead(family, now)
        if history is None:
            return 0.0
        now = self._asked_day(history, now)
        part = self._measured(history, now, now - AGAINST[against])
        if min(len(part.now), len(part.then)) < self.s.min_around:
            return 0.0
        # The model leans towards "no change": of a real one it shows the share ``told``, and that figure
        # itself scatters by ``sd`` times the root of ``told``.
        told = part.change.told
        if told <= 0 or part.change.step > self.s.jump:
            return 0.0
        reach = (told * self.s.real - max(self.s.sure * part.sd, self.s.worth)) / (
            part.sd * math.sqrt(told))
        return 0.5 * math.erfc(-reach / math.sqrt(2.0))

    def _side(self, part: _Part) -> int:
        """1: clearly up, -1: clearly down, 0: neither."""
        mean = part.change.mean
        if abs(mean) < self.s.worth or abs(mean) < self.s.sure * part.sd:
            return 0
        return 1 if mean > 0 else -1

    def _word(self, family: str, history: KindHistory, part: _Part, now: float,
              then: float) -> tuple[str, str | None]:
        s, words = self.s, WORDS[history.kind]
        if len(part.now) < s.min_around:
            return CANT_SAY, FEW_NOW
        if len(part.then) < s.min_around:
            return CANT_SAY, self._why_few(history, now, then)
        if words is None:
            return CANT_SAY, LINE_ONLY
        if history.group.endswith(UNTOLD):
            return CANT_SAY, STROKE_UNTOLD
        if self._break(family, now) is not None:
            return CANT_SAY, AFTER_BREAK
        if part.change.step > s.jump:
            return CANT_SAY, WIDE_STEP
        side = self._side(part)
        if side:
            if s.hold_days:
                earlier = self._measured(history, now - s.hold_days, then - s.hold_days)
                if self._side(earlier) != side:
                    return CANT_SAY, JUST_NOW
            return words[0 if side > 0 else 1], None
        if _other_sensor(part):  # nor "the same": that would rest on how alike two sensors usually read
            return CANT_SAY, WIDE_SENSOR
        # What the workouts say by themselves, without the model's lean towards "no change".
        told = part.change.told
        if told > 0 and (abs(part.change.mean) / told + EIGHTY * part.sd / math.sqrt(told)) < s.real:
            return SAME, None
        return CANT_SAY, WIDE

    def _why_few(self, history: KindHistory, now: float, then: float) -> str:
        """Too few then: or were they there, in another pool or stroke?"""
        for other in self.of(KIND_FAMILY[history.kind]):
            if other.kind == history.kind and other.group != history.group \
                    and len(other.around(then, other.before(now), after=True)) >= self.s.min_around:
                same_pool = other.group.split("|")[0] == history.group.split("|")[0]
                return OTHER_STROKE if same_pool else OTHER_POOL
        return FEW_THEN

    # ------------------------------------------------------------ breaks

    def _break(self, family: str, day: float) -> _Break | None:
        """The latest break of a sport before a day: still going on, or over since ``back_days`` at most."""
        s = self.s
        trained = self.trained[family]
        n = int(np.searchsorted(trained, day, side="left"))
        if n < 6:
            return None
        days = np.append(trained[:n][trained[:n] > trained[n - 1] - 730.0], day)
        found = None
        for first, last in _breaks(days, s):
            weeks, ago = int((days[last] - days[first]) // 7), day - float(days[last])
            if last == days.shape[0] - 1:
                return _Break(weeks, 0.0)
            if ago <= min(max(float(days[last] - days[first]), s.back_days[0]), s.back_days[1]):
                found = _Break(weeks, max(ago, 1e-9))
        return found

    def breaks(self, family: str) -> int:
        """How many breaks a sport has had (the back-test's count)."""
        return len(_breaks(self.trained[family], self.s)) if self.trained[family].shape[0] > 6 else 0

    # ------------------------------------------------------------ the level over the years

    @guard(Stage.PROGRESS)
    def years(self, family: str, as_of: datetime) -> Level | None:
        """The level one, two, three ... years back, as far as there are workouts (only ``now`` when they
        began within the year). None: too few of them."""
        expect(family in FOLLOWED and is_aware(as_of), Stage.PROGRESS)
        s, history = self.s, self.lead(family, _day(as_of))
        if history is None:
            return None
        found = self._told_from(history, _day(as_of))
        if found is None:
            return None
        part, n, now = found
        back = [k for k in range(1, 60) if now - 365.25 * k >= part.day[0] - s.around_days / 2]
        points = self._points(part, n, now, [now - 365.25 * k for k in reversed(back)])
        points.append(LevelPoint(_moment(now), 0.0, 0.0, 0.0, len(part.around(now, n, after=False))))
        return Level(history.kind, history.group, _moment(now), tuple(points))

    @guard(Stage.PROGRESS)
    def line(self, family: str, as_of: datetime, days: Iterable[datetime], *, as_years: bool = False
             ) -> tuple[LevelPoint, ...]:
        """The level on any past days as it looks from ``as_of``, for a finer chart. ``as_years``: against the
        same day as ``years`` (``Level.now``: the last workouts, when they are weeks ago), so the two lines
        are one; a day after it has no level, and there is no line where ``years`` is None."""
        expect(family in FOLLOWED and is_aware(as_of) and isinstance(as_years, bool), Stage.PROGRESS)
        wanted = list(days)
        expect(all(isinstance(d, datetime) and is_aware(d) and d <= as_of for d in wanted), Stage.PROGRESS)
        now, history = _day(as_of), self.lead(family, _day(as_of))
        if history is None:
            return ()
        if not as_years:
            part, n, _ = history.comparable(history.before(now))
            return tuple(self._points(part, n, now, [_day(d) for d in wanted])) \
                if n >= self.s.min_around else ()
        found = self._told_from(history, now)
        if found is None:
            return ()
        part, n, now = found
        told = iter(self._points(part, n, now, [_day(d) for d in wanted if _day(d) <= now + 1e-6]))
        return tuple(next(told) if _day(d) <= now + 1e-6
                     else LevelPoint(d.astimezone(UTC), None, None, None, 0) for d in wanted)

    def _told_from(self, history: KindHistory, day: float) -> tuple[KindHistory, int, float] | None:
        """The workouts a level rests on, and the day it is told for. None: too few, or too long ago."""
        now = self._anchor(history, day)
        if now is None:
            return None
        part, n, _ = history.comparable(history.before(now))
        return None if n < self.s.line_min else (part, n, now)

    def _points(self, part: KindHistory, n: int, now: float, days: list[float]) -> list[LevelPoint]:
        fit, start = part.fit(n)
        wider = part.track_record(n)
        out = []
        for day in days:
            sessions = len(part.around(day, n, after=True))
            if sessions < self.s.min_around:
                out.append(LevelPoint(_moment(day), None, None, None, sessions))
                continue
            back = fit.change(day, now, n - start)
            reach = EIGHTY * back.sd * wider
            out.append(LevelPoint(_moment(day), _percent(back.mean), _percent(back.mean - reach),
                                  _percent(back.mean + reach), sessions))
        return out

    def _anchor(self, history: KindHistory, day: float) -> float | None:
        """The day the level is told for: ``day``, or right after the last workout that had enough others
        before it. None: that was too long ago."""
        part, n, _ = history.comparable(history.before(day))
        least = self.s.min_around
        if len(part.around(day, n, after=False)) >= least:
            return day
        for i in range(n - 1, least - 2, -1):
            if part.day[i] - part.day[i - least + 1] < self.s.around_days:
                found = float(part.day[i]) + 1e-3
                return found if day - found <= self.s.stale_days else None
        return None

    def _asked_day(self, history: KindHistory, day: float) -> float:
        """Today, or for up to ``around_days`` after the last few workouts the day of the last of them: the
        first weeks of a break say nothing new (a note tells how long it was)."""
        found = self._anchor(history, day)
        return found if found is not None and day - found <= self.s.around_days else day

    # ------------------------------------------------------------ why

    def _notes(self, family: str, level: Level, now: float) -> tuple[Reason, ...]:
        history = next(h for h in self.histories if (h.kind, h.group) == (level.kind, level.group))
        n = history.before(now)
        out: list[Reason] = []
        found = self._break(family, now)
        gone = now - float(history.day[n - 1])
        if found is not None and found.ago > 0:
            out.append(Reason(N_BACK, {"family": family, "weeks": float(found.weeks)}))
        elif found is not None or gone >= max(self.s.pause_days, self.s.break_times * _usual_gap(history, n)):
            out.append(Reason(N_BREAK_NOW, {"family": family, "weeks": float(gone // 7),
                                            **self._newer(history, now)}))
        part, k, _ = history.comparable(n)
        fit, start = part.fit(k)
        if fit.change(_day(level.now), _day(level.points[0].day), k - start).step > self.s.jump_told:
            out.append(Reason(N_JUMP, {}))
        if history.kind == SWIM_PACE:
            odd = history.comparable(n)[2]
            if len(odd):
                out.append(Reason(N_POOL_SET, {"swims": float(len(odd))}))
            if self._same_time(history, now):
                out.append(Reason(N_SAME_TIME, {}))
            out.append(Reason(N_PACE_ONLY, {}))
            if history.group.endswith(UNTOLD):
                out.append(Reason(N_STROKE_UNTOLD, {}))
        elif history.kind == RIDE_POWER_HR:
            unnamed = any(a.meter in ("", UNTOLD) for a, _ in history.found[:n])
            out.append(Reason(N_METER if unnamed else N_HEART, {}))
        else:
            code = {RIDE_CLIMB_HR: N_CLIMBS, HIKE_CLIMB_HR: N_HIKES, RUN_HR: N_HEART}[history.kind]
            out.append(Reason(code, {}))
        return tuple(out)

    def _newer(self, history: KindHistory, now: float) -> dict[str, float | str | None]:
        """What he did of this sport since the last workout of the ones followed. ``newer``: some that can't
        be compared at all. ``group``: the pool and the stroke followed, when he swam in others since."""
        family, since = KIND_FAMILY[history.kind], float(history.day[history.before(now) - 1]) + 1.0
        others = [h.day[(h.day >= since) & (h.day < now)] for h in self.of(family) if h is not history]
        trained = self.trained[family]
        trained = trained[(trained >= since) & (trained < now)]
        known = np.concatenate([np.zeros(0), *others])
        swam = history.kind == SWIM_PACE and known.shape[0] > 0
        # Without a pool to name, a newer one of another kind is as good as none.
        return {"newer": float(np.setdiff1d(trained, known if swam else np.zeros(0)).shape[0] > 0),
                "group": history.group if swam else None}

    @guard(Stage.PROGRESS)
    def elsewhere(self, family: str, as_of: datetime) -> str | None:
        """Where most of his other workouts of a sport are, when those followed are only a part of them
        (``ELSEWHERE``): in another pool, in another stroke, rides without a power meter, or ones that can't
        be compared. None: there are no twelve others."""
        expect(family in FOLLOWED and is_aware(as_of), Stage.PROGRESS)
        now = _day(as_of)
        lead = self.lead(family, now)
        if lead is None:
            return None
        n = lead.before(now)
        others = [(h, h.before(now)) for h in self.of(family) if h is not lead]
        if lead.kind == SWIM_PACE:
            pool = lead.group.split("|")[0]
            same = sum(k for h, k in others if h.group.split("|")[0] == pool)
            apart = sum(k for _, k in others) - same
            if same + apart >= FEW_NEEDED:
                return IN_POOL if apart >= same else IN_STROKE
        elif lead.kind == RIDE_POWER_HR and sum(k for _, k in others) >= FEW_NEEDED:
            return WITH_POWER
        trained = int(np.searchsorted(self.trained[family], now, side="left"))
        return COMPARED if trained - n - sum(k for _, k in others) >= FEW_NEEDED else None

    def _same_time(self, history: KindHistory, now: float) -> bool:
        """Whether the swims before these, at another pool setting, took the same time for a length."""
        n = history.before(now)
        metres, stroke = history.group.split("|")
        begun = float(history.day[0])
        for other in self.of("swim"):
            other_m, other_stroke = other.group.split("|")
            k = other.before(begun)
            if other is history or other_stroke != stroke or k == 0 or begun - other.day[k - 1] > 180.0:
                continue
            if same_time_other_setting([m.value for _, m in other.found[max(0, k - LAST):k]], float(other_m),
                                       [m.value for _, m in history.found[:min(n, LAST)]], float(metres)):
                return True
        return False

    def _reasons(self, family: str, part: _Part, then: float) -> tuple[Reason, ...]:
        history, kind = part.history, part.history.kind
        out = [Reason(R_SESSIONS, {"family": family, "days": self.s.around_days, "now": float(len(part.now)),
                                   "then": float(len(part.then))})]
        broken = self._break(family, then + self.s.around_days / 2)
        if broken is not None:
            out.append(Reason(R_BREAK_THEN, {"family": family, "weeks": float(broken.weeks)}))
        fit, start = history.fit(part.n)
        if int(part.now[0]) >= start:
            apart = fit.against(then, part.now - start, part.n - start)
            moved = part.change.pull[part.now - start] * apart
            order = np.argsort(-np.abs(moved), kind="stable")
            side = 1.0 if part.change.mean >= 0 else -1.0
            picked = [i for i in order.tolist() if moved[i] * side > 0][:3]
            picked += [i for i in order.tolist() if moved[i] * side < 0][:1]
            for i in picked:
                activity, marker = history.found[int(part.now[i])]
                out.append(Reason(R_WORKOUT, {
                    "start": iso(activity.start), "kind": kind, "output": finite(marker.output),
                    "heart_rate": finite(marker.heart_rate), "minutes": finite(marker.minutes),
                    "stroke": marker.group.split("|")[1] if kind == SWIM_PACE else None,
                    "apart": _percent(float(apart[i]))}))
        pairs = [history.found[int(i)][1].conditions for i in part.now], \
                [history.found[int(i)][1].conditions for i in part.then]
        for code, name, least in ((R_HILLS, "hills", 0.02), (R_EFFORT, "effort", 0.03),
                                  (R_REST, "rest", 0.05), (R_REPEAT, "repeat", 0.3)):
            if name in pairs[0][0]:
                gap = float(np.mean([c[name] for c in pairs[0]]) - np.mean([c[name] for c in pairs[1]]))
                if abs(gap) >= least:
                    out.append(Reason(code, {"kind": kind, "more": gap}))
        if _other_sensor(part):
            out.append(Reason(R_SENSOR, {}))
        return tuple(out)


def _breaks(days: Any, s: AnswerSettings) -> list[tuple[int, int]]:
    """The breaks in a row of days, each as the index of the last day before it and the first one after it, in
    order: one long gap, or a stretch of them with a few workouts in between."""
    gaps = np.diff(days)
    usual = max(float(np.median(gaps)), 0.5)
    over = gaps / usual - s.break_times / 2  # a stretch goes on while its gaps are long on the whole
    out: list[tuple[int, int]] = []
    todo = [(0, gaps.shape[0])]
    while todo:
        low, high = todo.pop()
        best, total, begin, at = 0.0, 0.0, low, (low, low)
        for i in range(low, high):
            if total <= 0:
                total, begin = 0.0, i
            total += float(over[i])
            if total > best:
                best, at = total, (begin, i + 1)
        if best <= 0:
            continue
        first, last = at
        length = float(days[last] - days[first])
        if last - first > 1 and length < max(s.thin_days, s.thin_times * usual * (last - first)):
            first += int(np.argmax(gaps[first:last]))
            last, length = first + 1, float(gaps[first])
        if last - first > 1 or length >= max(s.break_days, s.break_times * usual):
            out.append((first, last))
        todo += [(low, first), (last, high)]
    return sorted(out)


def _usual_gap(history: KindHistory, n: int) -> float:
    return float(np.median(np.diff(history.day[max(0, n - 40):n]))) if n > 1 else 30.0


def _sensor(kind: str, activity: ActivityMarkers) -> str:
    """What may read a little differently: the watch and its heart-rate sensor, and a ride's power meter. A
    swim has neither."""
    if kind == SWIM_PACE:
        return ""
    return f"{activity.sensor}|{activity.meter}" if kind == RIDE_POWER_HR else activity.sensor


def _other_sensor(part: _Part) -> bool:
    """Whether most workouts now were measured by a sensor that few had then."""
    kind, found = part.history.kind, part.history.found
    names = [[_sensor(kind, found[int(i)][0]) for i in side] for side in (part.now, part.then)]
    usual = max(sorted(set(names[0])), key=names[0].count)
    return names[1].count(usual) < 0.25 * len(names[1])


def _percent(change: float) -> float:
    return 100.0 * math.expm1(change)


@guard(Stage.PROGRESS)
def follow(markers: Iterable[ActivityMarkers], settings: AnswerSettings | None = None) -> Followed:
    """Read an athlete's stored markers, in any order. The model does its work on the first question. All of
    them must have been made with the same settings (``ActivityMarkers.settings_version``): a mix would look
    like a change of the athlete, so it is refused."""
    listed = list(markers)
    expect(all(isinstance(m, ActivityMarkers) for m in listed)
           and len({m.settings_version for m in listed}) <= 1
           and (settings is None or isinstance(settings, AnswerSettings)), Stage.PROGRESS)
    return Followed(listed, settings or AnswerSettings())


# ---------------------------------------------------------------- sentences

_SPORT = {"run": "run", "ride": "ride", "swim": "swim", "walk_hike": "hike"}
_WHEN = {AGAINST_90: "90 days ago", AGAINST_YEAR: "a year ago", AGAINST_3: "three years ago",
         AGAINST_5: "five years ago"}
_WHY_NOT = {
    NO_MARKERS: "None of these workouts can be compared yet.",
    FEW_NOW: "Too few comparable workouts in the last 90 days. It takes three.",
    FEW_THEN: "Too few comparable workouts around that time. It takes three.",
    OTHER_POOL: "Your swims around that time were in a pool of another length. The two aren't compared.",
    OTHER_STROKE: "Your swims around that time were in another stroke. The two aren't compared.",
    WIDE: "Your workouts vary too much to tell.",
    WIDE_SENSOR: "You used another watch, heart-rate sensor or power meter then. Two can read differently, "
                 "so this can't be told.",
    WIDE_STEP: "You may have changed a sensor in that time. That would look like a change of yours, so this "
               "can't be told.",
    STROKE_UNTOLD: "The files of these swims don't name the stroke, and another stroke is another pace.",
    LINE_ONLY: "Better or worse is not said for this.",
    AFTER_BREAK: "You are just back from a break. The first weeks say little about where you will be.",
    JUST_NOW: "This is new. It is said here once it has held for four weeks.",
}
_STROKE = {"freestyle": "front crawl", "breaststroke": "breaststroke", "backstroke": "backstroke",
           "butterfly": "butterfly", UNTOLD: "swimming"}
_NOTES = {
    N_PACE_ONLY: "This is your pace. How hard you swam isn't known, nor whether you used a pull buoy or "
                 "paddles.",
    N_STROKE_UNTOLD: "The files don't name the stroke, so all lengths are counted. Another stroke would look "
                     "the same.",
    N_HEART: "A medicine that slows the heart would look the same as getting better.",
    N_METER: "A new power meter, or a medicine that slows the heart, would look the same as getting better.",
    N_CLIMBS: "Better or worse is not said here: bags, another bike or an e-bike recorded as a normal one "
              "would look the same. Measured on climbs only.",
    N_HIKES: "Better or worse is not said here: a heavy pack, snow or slower company would look "
             "the same. Measured uphill and below 2,000 m only.",
    N_JUMP: "At some point the values jumped from one workout to the next. A new sensor is the likely "
            "reason, but the files don't name one. The levels before and after can't be compared.",
    N_SAME_TIME: "When the pool length on your watch changed, the time for one length didn't. One of the two "
                 "settings is probably wrong.",
}


def why_not_en(code: str) -> str:
    expect(code in _WHY_NOT, Stage.PROGRESS)
    return _WHY_NOT[code]


def verdict_en(comparison: Comparison) -> str:
    """The answer to one question in a few words; the change and its range stand next to it."""
    expect(isinstance(comparison, Comparison), Stage.PROGRESS)
    when, swim = _WHEN[comparison.against], comparison.kind == SWIM_PACE
    if comparison.verdict == SAME:
        return f"About the same pace as {when}." if swim else f"About the same as {when}."
    if comparison.verdict == CANT_SAY:
        return f"No comparison with {when}." if comparison.change is None \
            else f"Can't tell if you are {'faster' if swim else 'better'} than {when}."
    return f"{comparison.verdict.capitalize()} than {when}."


@dataclass(frozen=True)
class TooFew:
    """How many workouts a sport has, how many of them can be compared, and the commonest reason of the
    others (a code of ``markers.REASONS``; None: no single one holds for more than half of them)."""

    workouts: int
    compared: int
    why: str | None = None


def few_checked_en(kind: str, elsewhere: str | None) -> str:
    """The headline of a sport with too few workouts to check its ranges: it gets no word yet."""
    expect(kind in KIND_FAMILY and (elsewhere is None or elsewhere in ELSEWHERE), Stage.PROGRESS)
    which = "" if elsewhere is None else f" {ELSEWHERE[elsewhere]}"
    words = " or ".join(WORDS[kind] or ("better", "worse"))
    return f"Too few {_SPORT[KIND_FAMILY[kind]]}s{which} to say {words} yet."


FEW_NEEDED = 12  # ``AnswerSettings.line_min``, as the sentence says it (a test holds the two together)
_FEW_WHY = {
    NO_HEART_RATE: "Most have no heart rate.",
    CADENCE_LOCK: "In most, the watch counted steps instead of heartbeats.",
    INDOOR: "Most were indoors.",
    NO_ALTITUDE: "Most of the files hold no altitude.",
    NO_STEADY_STRETCH: "Most are too short, or never steady for long.",
    TOO_HILLY: "Most were too hilly.",
    MISCOUNTED: "In most, the watch lost count of the lengths.",
    MIXED_STROKES: "In most, no single stroke was swum for long.",
    E_BIKE: "Most were on an e-bike.",
    TOO_HIGH: "Most were too high up, in thin air.",
    BY_HAND: "Most have no file to read.",
    NOT_READ: "Most of the files could not be read once more.",
}
_FEW_NO_OUTPUT = {"swim": "Most of the files don't hold the single lengths."}


def _why_none(reasons: Mapping[str, str]) -> str:
    """Why a workout can't be compared. A ride has two reasons: that of its power when it has any, else that
    of its climbs."""
    if reasons.get(RIDE_CLIMB_HR) == HAS_POWER:
        return reasons.get(RIDE_POWER_HR, "")
    return reasons.get(RIDE_CLIMB_HR) or next(iter(reasons.values()), "")


def too_few(markers: Iterable[ActivityMarkers], family: str) -> TooFew:
    """The counts for ``too_few_en``."""
    ours = [m for m in markers if m.family == family]
    without = [m for m in ours if not m.markers]
    whys = Counter(_why_none(m.reasons) for m in without)
    why, count = whys.most_common(1)[0] if whys else ("", 0)
    return TooFew(len(ours), len(ours) - len(without), why if why and 2 * count > len(without) else None)


def too_few_en(family: str, found: TooFew) -> str:
    """What stands there instead of a level."""
    expect(family in FOLLOWED, Stage.PROGRESS)
    first = f"Too few {_SPORT[family]}s to follow"
    if found.workouts < FEW_NEEDED:
        return f"{first}: {found.workouts} so far. It takes twelve that can be compared, three of them " \
               "within 90 days."
    if found.compared >= FEW_NEEDED:
        return f"{first}: {found.compared} of {found.workouts} can be compared, but they are too far " \
               "apart, or of too many kinds. It takes twelve of one kind, three of them within 90 days."
    some = "none" if found.compared == 0 else f"only {found.compared}"
    why = _FEW_NO_OUTPUT.get(family, "Most of the files hold no speed.") if found.why == NO_OUTPUT \
        else _FEW_WHY.get(found.why or "")
    if family == "walk_hike" and found.why == NO_STEADY_STRETCH:
        why = "Most have no ten minutes that go uphill."
    if why and found.compared:  # counted among those that can't be compared, not among all
        for most, of_the_others in (("Most of the files ", "Most of the other files "),
                                    ("In most, ", "In most of the others, "),
                                    ("Most ", "Most of the others ")):
            if why.startswith(most):
                why = of_the_others + why.removeprefix(most)
                break
    return f"{first}: {some} of {found.workouts} can be compared. {why + ' ' if why else ''}" \
           "It takes twelve, three of them within 90 days."


def _pace(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def _weeks(value: object) -> str:
    count = round(float(str(value)))
    return "1 week" if count == 1 else f"{count} weeks"


@guard(Stage.PROGRESS)
def reason_en(reason: Reason) -> str:
    """The reason as an English sentence. A workout's day is left to the caller: it knows the time zone."""
    expect(isinstance(reason, Reason), Stage.PROGRESS)
    v = reason.values
    if reason.code in _NOTES:
        return _NOTES[reason.code]
    more = float(v["more"] or 0) > 0 if "more" in v else False
    if reason.code == R_SESSIONS:
        sport, days = _SPORT[str(v["family"])], float(v["days"] or 0)
        return (f"{v['now']:.0f} comparable {sport}s in the last {days:.0f} days, {v['then']:.0f} in the "
                f"{2 * days:.0f} days around that day.")
    if reason.code == R_WORKOUT:
        return _workout_en(v)
    if reason.code == R_HILLS:
        return f"There were {'more' if more else 'fewer'} hills than then. That is taken out."
    if reason.code == R_EFFORT:
        return f"You went {'harder' if more else 'easier'} than then. That is taken out."
    if reason.code == R_REST:
        return f"You rested {'more' if more else 'less'} at the wall than then. That is taken out."
    if reason.code == R_REPEAT:
        return (f"You swam {'longer' if more else 'shorter'} stretches without a rest than then. That is "
                "taken out.")
    if reason.code == R_BREAK_THEN:
        return (f"Around that time you had {_weeks(v['weeks'])} with few or no "
                f"{_SPORT[str(v['family'])]}s, so it wasn't your usual level.")
    if reason.code == N_BACK:
        return (f"You are back after {_weeks(v['weeks'])} with few or no {_SPORT[str(v['family'])]}s. The "
                "first weeks are slower for nearly everyone and don't say where you will be.")
    if reason.code == N_BREAK_NOW:
        which = f"last {_SPORT[str(v['family'])]}"
        if v["group"] is not None:
            pool, stroke = str(v["group"]).split("|")
            which = f"last {'swim' if stroke == UNTOLD else _STROKE[stroke]} in a {float(pool):.4g} m pool"
        which = f"The {which} that can be compared" if v["newer"] else f"Your {which}"
        return f"{which} was {_weeks(v['weeks'])} ago. This is how you were then."
    if reason.code == N_POOL_SET:
        count = round(float(v["swims"] or 0))
        return (f"{'1 swim is' if count == 1 else f'{count} swims are'} left out: the pace is so far off the "
                "others that the watch was probably set to another pool.")
    return "Another watch, heart-rate sensor or power meter was used then, so the range is wider."


def _workout_en(v: Mapping[str, float | str | None]) -> str:
    output, rate, apart = float(v["output"] or 0), v["heart_rate"], float(v["apart"] or 0)
    kind = v["kind"]
    if kind == RUN_HR:
        told = f"{_pace(1000 / output)} per km, hills taken out"
    elif kind == SWIM_PACE:
        told = f"{_pace(100 / output)} per 100 m, the middle length of"
    elif kind == RIDE_POWER_HR:
        told = f"{output:.0f} W"
    else:
        told = f"{output:.1f} W per kg {'walking' if kind == HIKE_CLIMB_HR else 'riding'} uphill"
    if rate is not None:
        told += f" at {float(rate):.0f} beats"
    told += f" {float(v['minutes'] or 0):.0f} minutes of {_STROKE[str(v['stroke'])]}" if kind == SWIM_PACE \
        else f" for {float(v['minutes'] or 0):.0f} minutes"
    side = ("faster" if apart >= 0 else "slower") + " than you were then" if kind == SWIM_PACE \
        else ("above" if apart >= 0 else "below") + " your level then"
    return f"{told}: {abs(apart):.0f} % {side}."
