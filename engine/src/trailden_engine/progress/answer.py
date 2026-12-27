"""Am I better than 90 days ago, and than a year ago? One answer per sport, with its reasons.

``follow(markers)`` reads the stored markers of an athlete; ``Followed.answer(family, day)`` answers for a
day from the workouts before it, nothing later. An answer has two comparisons. Each is a change in percent,
the range that should hold the truth 4 times in 5, and one of four words:

- ``better`` / ``worse``: only when a change the other way is very unlikely (``AnswerSettings.sure``) and the
  change is worth a word (``worth``);
- ``same``: the whole range lies within a few percent of no change;
- ``cant_say``: everything else, with a fixed code for the reason.

**Better is better at the same effort,** not faster: the markers are output per heart beat. Swims have no
heart rate, so there the answer is about the pace at like distances and says so (``effort_not_seen``); a
slower pace is never called worse, because an easier swim looks the same.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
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
from trailden_engine.model import FloatArray
from trailden_engine.progress.markers import ActivityMarkers, Marker
from trailden_engine.progress.model import Change, Fit, ModelSettings, seen_of
from trailden_engine.progress.settings import (
    EFFORT_KNOWN,
    HIKE_CLIMB_HR,
    KIND_FAMILY,
    KINDS,
    RIDE_POWER_HR,
    RUN_HR,
    SWIM_PACE,
    versioned,
)

BETTER, WORSE, SAME, CANT_SAY = "better", "worse", "same", "cant_say"
VERDICTS: tuple[str, ...] = (BETTER, WORSE, SAME, CANT_SAY)

AGAINST_90 = "90_days"
AGAINST_YEAR = "a_year"
AGAINST: dict[str, int] = {AGAINST_90: 90, AGAINST_YEAR: 365}

# Why there is no better, worse or same.
NO_MARKERS = "no_markers"  # no workout of this sport can be compared at all
FEW_NOW = "few_now"
FEW_THEN = "few_then"
WIDE = "wide"  # the range is too wide to call
WIDE_SENSOR = "wide_sensor"  # ... because another watch or heart-rate sensor was used then
WIDE_STEP = "wide_step"  # ... because the values jumped, as with a new sensor the files don't tell of
WIDE_POOL = "wide_pool"  # ... because it was another pool then
WIDE_SEASON = "wide_season"  # ... because it was another season: heat raises the heart rate
SLOWER_OR_EASIER = "slower_or_easier"  # a slower pace, where the effort can't be seen
WHY_NOT: tuple[str, ...] = (NO_MARKERS, FEW_NOW, FEW_THEN, WIDE, WIDE_SENSOR, WIDE_STEP, WIDE_POOL,
                            WIDE_SEASON, SLOWER_OR_EASIER)

# The kinds of reason (``Reason.code``).
R_SESSIONS = "sessions"  # how many workouts could be compared, now and then
R_WORKOUT = "workout"  # one workout that moved the answer
R_HILLS = "hills"  # there were more, or fewer, hills than then: taken out
R_EFFORT = "effort"  # it went harder, or easier, than then: taken out
R_SENSOR = "sensor"
R_REST = "rest"  # swims: more, or less, rest at the wall than then: taken out
R_REPEAT = "repeat"  # swims: longer, or shorter, stretches without a rest: taken out
R_POOL = "pool"  # swims: another pool length
R_EFFORT_NOT_SEEN = "effort_not_seen"
REASON_CODES: tuple[str, ...] = (R_SESSIONS, R_WORKOUT, R_HILLS, R_EFFORT, R_SENSOR, R_REST, R_REPEAT,
                                 R_POOL, R_EFFORT_NOT_SEEN)

EIGHTY = 1.2816  # an 80 % range reaches this many spreads to each side


@dataclass(frozen=True)
class AnswerSettings:
    """When a change gets a word. ``sure``: how many spreads the change must be away from none; ``sure_jump``:
    the same when a sudden jump of the values may be a new sensor (likelier than ``jump``)."""

    sure: float = 1.6
    sure_jump: float = 2.6
    jump: float = 0.1
    worth: float = 0.015  # a change under this (ln) is never called better or worse
    same: float = 0.04  # ``same``: the whole 80 % range lies within this
    around_days: float = 45.0  # workouts this near to a day are the ones around it, against 90 days ago ...
    around_year_days: float = 90.0  # ... and against a year ago: some sports have few workouts
    min_around: int = 3  # and this many are needed, now and then
    shared: float = 0.5  # how alike the errors of two markers of one sport are taken to be
    segment: int = 600  # a sport's history is read in stretches of at most this many workouts ...
    segment_step: int = 200  # ... that start this many apart
    model: ModelSettings = field(default_factory=ModelSettings)

    def __post_init__(self) -> None:
        numbers = (self.sure, self.sure_jump, self.jump, self.worth, self.same, self.around_days,
                   self.around_year_days)
        expect(all(is_number(v) and v > 0 for v in numbers)
               and is_whole(self.min_around) and self.min_around >= 1 and is_number(self.shared)
               and 0 <= self.shared <= 1 and is_whole(self.segment) and is_whole(self.segment_step)
               and 0 < self.segment_step <= self.segment and isinstance(self.model, ModelSettings),
               Stage.PROGRESS)

    def to_dict(self) -> dict[str, Any]:
        return {"sure": float(self.sure), "sure_jump": float(self.sure_jump), "jump": float(self.jump),
                "worth": float(self.worth), "same": float(self.same),
                "around_days": float(self.around_days),
                "around_year_days": float(self.around_year_days), "min_around": self.min_around,
                "shared": float(self.shared), "segment": self.segment, "segment_step": self.segment_step,
                "model": self.model.to_dict()}

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> AnswerSettings:
        return AnswerSettings(
            sure=req_float(data["sure"]), sure_jump=req_float(data["sure_jump"]),
            jump=req_float(data["jump"]), worth=req_float(data["worth"]), same=req_float(data["same"]),
            around_days=req_float(data["around_days"]),
            around_year_days=req_float(data["around_year_days"]), min_around=req_int(data["min_around"]),
            shared=req_float(data["shared"]), segment=req_int(data["segment"]),
            segment_step=req_int(data["segment_step"]), model=ModelSettings.from_dict(data["model"]))

    def version(self) -> str:
        """What every stored answer carries: the engine's version and a short hash of these settings."""
        return versioned({"model": "progress-answer", **self.to_dict()})


@dataclass(frozen=True, repr=False)
class Reason:
    """One reason: a fixed code and its numbers. ``reason_en`` makes the sentence."""

    code: str
    values: dict[str, float | str | None]

    def __post_init__(self) -> None:
        expect(self.code in REASON_CODES and isinstance(self.values, dict)
               and all(isinstance(k, str) and (v is None or isinstance(v, str) or is_number(v))
                       for k, v in self.values.items()), Stage.PROGRESS)

    def __repr__(self) -> str:  # never a value
        return f"Reason({self.code})"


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
    shares: dict[str, float]  # by kind of marker: how much each counts, adding up to 1
    reasons: tuple[Reason, ...]

    def __post_init__(self) -> None:
        numbers = (self.change, self.low, self.high)
        expect(self.against in AGAINST and self.verdict in VERDICTS
               and (self.why_not in WHY_NOT if self.verdict == CANT_SAY else self.why_not is None)
               and (all(is_number(v) for v in numbers) or all(v is None for v in numbers))
               and is_whole(self.sessions_now) and is_whole(self.sessions_then)
               and isinstance(self.shares, dict)
               and all(k in KINDS and is_number(v) for k, v in self.shares.items())
               and isinstance(self.reasons, tuple) and all(isinstance(r, Reason) for r in self.reasons),
               Stage.PROGRESS)

    def __repr__(self) -> str:  # never a value, nor what it says
        return f"Comparison({self.against}, reasons={len(self.reasons)})"

    def to_dict(self) -> dict[str, Any]:
        return {"against": self.against, "verdict": self.verdict, "why_not": self.why_not,
                "change": finite(self.change), "low": finite(self.low), "high": finite(self.high),
                "sessions_now": self.sessions_now, "sessions_then": self.sessions_then,
                "shares": {k: finite(v) for k, v in sorted(self.shares.items())},
                "reasons": [{"code": r.code, "values": dict(sorted(r.values.items()))} for r in self.reasons]}

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> Comparison:
        why = data["why_not"]
        return Comparison(
            against=req_str(data["against"]), verdict=req_str(data["verdict"]),
            why_not=None if why is None else req_str(why), change=opt_float(data["change"]),
            low=opt_float(data["low"]), high=opt_float(data["high"]),
            sessions_now=req_int(data["sessions_now"]), sessions_then=req_int(data["sessions_then"]),
            shares={req_str(k): req_float(v) for k, v in data["shares"].items()},
            reasons=tuple(Reason(req_str(r["code"]), dict(r["values"])) for r in data["reasons"]))


@dataclass(frozen=True, repr=False)
class SportAnswer:
    family: str
    as_of: datetime  # aware, UTC: only workouts that started before it were read
    comparisons: tuple[Comparison, ...]
    version: str  # ``AnswerSettings.version()``

    def __post_init__(self) -> None:
        expect(self.family in FOLLOWED and is_aware(self.as_of) and isinstance(self.comparisons, tuple)
               and all(isinstance(c, Comparison) for c in self.comparisons) and isinstance(self.version, str),
               Stage.PROGRESS)

    def __repr__(self) -> str:
        return f"SportAnswer({self.family}, comparisons={len(self.comparisons)})"

    def to_dict(self) -> dict[str, Any]:
        return {"family": self.family, "as_of": iso(self.as_of),
                "comparisons": [c.to_dict() for c in self.comparisons], "version": self.version}

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> SportAnswer:
        return SportAnswer(req_str(data["family"]), parse_iso(data["as_of"], Stage.PROGRESS),
                           tuple(Comparison.from_dict(c) for c in data["comparisons"]),
                           req_str(data["version"]))


# The sports that can have an answer, in the order they matter to him.
FOLLOWED: tuple[str, ...] = ("swim", "ride", "walk_hike", "run")


def _day(moment: datetime) -> float:
    return moment.timestamp() / 86400.0


class KindHistory:
    """The markers of one kind, in time order, and what the model makes of them.

    The model reads a long history in stretches (``AnswerSettings.segment``) that start at fixed places, so a
    day's answer reads the same stretch whatever comes later."""

    def __init__(self, kind: str, found: list[tuple[ActivityMarkers, Marker]], s: AnswerSettings) -> None:
        self.kind, self.s = kind, s
        self.found = sorted(found, key=lambda pair: (pair[0].start, pair[1].value))
        self.day = np.asarray([_day(a.start) for a, _ in self.found], dtype=np.float64)
        self._fits: dict[int, Fit] = {}

    def before(self, day: float) -> int:
        return int(np.searchsorted(self.day, day, side="left"))

    def around(self, day: float, n: int, reach: float, *, after: bool) -> Any:
        """The workouts among the first ``n`` that lie around a day (``after``: on both sides of it)."""
        apart = self.day[:n] - day
        return np.flatnonzero((apart > -reach) & (apart <= (reach if after else 0.0)))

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
                [_sensor(self.kind, a, m) for a, m in part],
                numbers), numbers, s.model)
        return self._fits[start], start

    def track_record(self, n: int) -> float:
        """How much wider than foretold the last workouts scattered (1: as foretold, or less)."""
        fit, start = self.fit(n)
        told = fit.foretold[max(0, n - start - 60):n - start]
        miss = (fit.y[max(0, n - start - 60):n - start] - told[:, 0]) / told[:, 1]
        square = float(np.minimum(miss**2, 9.0).sum())
        return math.sqrt(max(1.0, (square + 20.0) / (miss.shape[0] + 20.0)))


@dataclass(frozen=True)
class _Part:
    history: KindHistory
    n: int
    change: Change
    sd: float
    now: Any  # indexes of the workouts around now, and then
    then: Any


class Followed:
    """An athlete's markers, ready to answer. Made by ``follow``."""

    def __init__(self, markers: list[ActivityMarkers], s: AnswerSettings) -> None:
        self.s = s
        self.version = s.version()
        by_kind: dict[str, list[tuple[ActivityMarkers, Marker]]] = {k: [] for k in KINDS}
        for activity in markers:
            for marker in activity.markers:
                by_kind[marker.kind].append((activity, marker))
        self.kinds = {k: KindHistory(k, found, s) for k, found in by_kind.items() if found}

    def families(self) -> tuple[str, ...]:
        """The sports with any marker at all."""
        there = {KIND_FAMILY[k] for k in self.kinds}
        return tuple(f for f in FOLLOWED if f in there)

    def of(self, family: str) -> list[KindHistory]:
        return [h for k, h in self.kinds.items() if KIND_FAMILY[k] == family]

    @guard(Stage.PROGRESS)
    def answer(self, family: str, as_of: datetime) -> SportAnswer:
        """The answer of one sport for one moment, from the workouts that started before it."""
        expect(family in FOLLOWED and is_aware(as_of), Stage.PROGRESS)
        return SportAnswer(family, as_of.astimezone(UTC),
                           tuple(self.compare(family, as_of, against) for against in AGAINST), self.version)

    @guard(Stage.PROGRESS)
    def compare(self, family: str, as_of: datetime, against: str, *, reasons: bool = True,
                read_until: datetime | None = None) -> Comparison:
        """One comparison. ``read_until`` (the back-test's): read the workouts up to that later moment too."""
        expect(family in FOLLOWED and is_aware(as_of) and against in AGAINST
               and (read_until is None or is_aware(read_until)), Stage.PROGRESS)
        now = _day(as_of)
        then = _day(as_of - timedelta(days=AGAINST[against]))
        until = now if read_until is None else _day(read_until)
        reach = self.s.around_days if against == AGAINST_90 else self.s.around_year_days
        parts: list[_Part] = []
        most_now = most_then = 0
        for history in self.of(family):
            n = history.before(until)
            near_now = history.around(now, history.before(now), reach, after=False)
            near_then = history.around(then, history.before(now), reach, after=True)
            most_now, most_then = max(most_now, len(near_now)), max(most_then, len(near_then))
            if min(len(near_now), len(near_then)) < self.s.min_around:
                continue
            fit, start = history.fit(n)
            change = fit.change(now, then, n - start)
            parts.append(_Part(history, n, change, change.sd * history.track_record(n), near_now, near_then))
        if not parts:
            why = NO_MARKERS if not self.of(family) else \
                FEW_NOW if most_now < self.s.min_around else FEW_THEN
            return Comparison(against, CANT_SAY, why, None, None, None, most_now, most_then, {}, ())
        weight, mean, sd = self._together(parts)
        low, high = mean - EIGHTY * sd, mean + EIGHTY * sd
        verdict, why_not = self._word(parts, weight, mean, sd, low, high)
        return Comparison(
            against, verdict, why_not, _percent(mean), _percent(low), _percent(high),
            sum(len(p.now) for p in parts), sum(len(p.then) for p in parts),
            {p.history.kind: float(w) for p, w in zip(parts, weight, strict=True)},
            self._reasons(parts, weight, mean, then, reach) if reasons else ())

    def _together(self, parts: list[_Part]) -> tuple[FloatArray, float, float]:
        """The markers of a sport as one: each counts by how sure it is, and where they disagree by more than
        that, the range is as much wider."""
        mean = np.asarray([p.change.mean for p in parts])
        sd = np.asarray([p.sd for p in parts])
        weight = 1.0 / sd**2
        weight = weight / weight.sum()
        centre = float(weight @ mean)
        alone = weight * sd
        var = float((1 - self.s.shared) * (alone**2).sum() + self.s.shared * alone.sum() ** 2)
        if len(parts) > 1:
            var *= max(1.0, float((((mean - centre) / sd) ** 2).sum()) / (len(parts) - 1))
        return weight, centre, math.sqrt(var)

    def _word(self, parts: list[_Part], weight: FloatArray, mean: float, sd: float, low: float,
              high: float) -> tuple[str, str | None]:
        s = self.s
        main = parts[int(np.argmax(weight))]
        sure = s.sure if main.change.step < s.jump else s.sure_jump
        if abs(mean) >= s.worth and abs(mean) >= sure * sd:
            if mean > 0:
                return BETTER, None
            if all(EFFORT_KNOWN[p.history.kind] for p in parts):
                return WORSE, None
            return CANT_SAY, SLOWER_OR_EASIER
        if low >= -s.same and high <= s.same:
            return SAME, None
        if _other_sensor(main):
            return CANT_SAY, WIDE_POOL if main.history.kind == SWIM_PACE else WIDE_SENSOR
        if main.change.step > 0.4:
            return CANT_SAY, WIDE_STEP
        if main.change.season > 0.4:
            return CANT_SAY, WIDE_SEASON
        return CANT_SAY, WIDE

    def _reasons(self, parts: list[_Part], weight: FloatArray, mean: float,
                 then: float, reach: float) -> tuple[Reason, ...]:
        main = parts[int(np.argmax(weight))]
        kind = main.history.kind
        out = [Reason(R_SESSIONS, {"days": reach, "now": sum(len(p.now) for p in parts),
                                   "then": sum(len(p.then) for p in parts)})]
        fit, start = main.history.fit(main.n)
        if int(main.now[0]) >= start:
            apart = fit.against(then, main.now - start, main.n - start)
            moved = main.change.pull[main.now - start] * apart
            order = np.argsort(-np.abs(moved), kind="stable")
            side = 1.0 if mean >= 0 else -1.0
            picked = [i for i in order.tolist() if moved[i] * side > 0][:3]
            picked += [i for i in order.tolist() if moved[i] * side < 0][:1]
            for i in picked:
                activity, marker = main.history.found[int(main.now[i])]
                out.append(Reason(R_WORKOUT, {
                    "start": iso(activity.start), "kind": kind, "output": finite(marker.output),
                    "heart_rate": finite(marker.heart_rate), "minutes": finite(marker.minutes),
                    "apart": _percent(float(apart[i]))}))
        pairs = [main.history.found[int(i)][1].conditions for i in main.now], \
                [main.history.found[int(i)][1].conditions for i in main.then]
        for code, name, least in ((R_HILLS, "hills", 0.02), (R_EFFORT, "effort", 0.03),
                                  (R_REST, "rest", 0.05), (R_REPEAT, "repeat", 0.3)):
            if name in pairs[0][0]:
                gap = float(np.mean([c[name] for c in pairs[0]]) - np.mean([c[name] for c in pairs[1]]))
                if abs(gap) >= least:
                    out.append(Reason(code, {"kind": kind, "more": gap}))
        if _other_sensor(main):
            out.append(Reason(R_POOL if kind == SWIM_PACE else R_SENSOR, {}))
        if not EFFORT_KNOWN[kind]:
            out.append(Reason(R_EFFORT_NOT_SEEN, {}))
        return tuple(out)

    @guard(Stage.PROGRESS)
    def line(self, family: str, as_of: datetime, days: Iterable[datetime]) -> tuple[tuple[float, ...], ...]:
        """The level on past days as it looks from ``as_of``, for a chart: for each day the level against
        ``as_of`` in percent, and its 80 % range. From the sport's marker with the most workouts."""
        expect(family in FOLLOWED and is_aware(as_of), Stage.PROGRESS)
        histories = self.of(family)
        if not histories:
            return ()
        now = _day(as_of)
        history = max(histories, key=lambda h: h.before(now))
        n = history.before(now)
        if n < self.s.min_around:
            return ()
        fit, start = history.fit(n)
        wider = history.track_record(n)
        out = []
        for moment in days:
            expect(is_aware(moment) and moment <= as_of, Stage.PROGRESS)
            back = fit.change(_day(moment), now, n - start)
            out.append((_percent(back.mean), _percent(back.mean - EIGHTY * back.sd * wider),
                        _percent(back.mean + EIGHTY * back.sd * wider)))
        return tuple(out)


def _sensor(kind: str, activity: ActivityMarkers, marker: Marker) -> str:
    """What may read a little differently: the watch and its heart-rate sensor; for a swim, the pool."""
    return f"{marker.conditions['pool']:.3f}" if kind == SWIM_PACE else activity.sensor


def _other_sensor(part: _Part) -> bool:
    """Whether most workouts now were measured by a sensor (swum in a pool) that had few of those then."""
    kind, found = part.history.kind, part.history.found
    names = [[_sensor(kind, *found[int(i)]) for i in side] for side in (part.now, part.then)]
    usual = max(sorted(set(names[0])), key=names[0].count)
    return names[1].count(usual) < 0.25 * len(names[1])


def _percent(change: float) -> float:
    return 100.0 * math.expm1(change)


@guard(Stage.PROGRESS)
def follow(markers: Iterable[ActivityMarkers], settings: AnswerSettings | None = None) -> Followed:
    """Read an athlete's stored markers, in any order. The model does its work on the first question."""
    listed = list(markers)
    expect(all(isinstance(m, ActivityMarkers) for m in listed)
           and (settings is None or isinstance(settings, AnswerSettings)), Stage.PROGRESS)
    return Followed(listed, settings or AnswerSettings())


# ---------------------------------------------------------------- sentences

_SPORT = {"run": "runs", "ride": "rides", "swim": "swims", "walk_hike": "hikes"}
_WHY_NOT = {
    NO_MARKERS: "None of these workouts can be compared yet.",
    FEW_NOW: "Too few comparable workouts lately. It takes three.",
    FEW_THEN: "Too few comparable workouts around that time. It takes three.",
    WIDE: "The workouts scatter too much to tell.",
    WIDE_SENSOR: "Another watch or heart-rate sensor was used then, and two can read a few beats apart.",
    WIDE_STEP: "The heart rate jumped from one workout to the next, as it does with a new sensor.",
    WIDE_POOL: "It was another pool then, and pools differ a little.",
    WIDE_SEASON: "It was another season then, and heat alone raises the heart rate.",
    SLOWER_OR_EASIER: "The pace was slower, but an easier swim looks the same.",
}


def why_not_en(code: str) -> str:
    expect(code in _WHY_NOT, Stage.PROGRESS)
    return _WHY_NOT[code]


def _pace(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


@guard(Stage.PROGRESS)
def reason_en(reason: Reason) -> str:
    """The reason as an English sentence. A workout's day is left to the caller: it knows the time zone."""
    expect(isinstance(reason, Reason), Stage.PROGRESS)
    v = reason.values
    if reason.code == R_SESSIONS:
        return (f"{v['now']:.0f} comparable workouts in the last {v['days']:.0f} days, "
                f"{v['then']:.0f} around that time.")
    if reason.code == R_WORKOUT:
        output, rate, apart = float(v["output"] or 0), v["heart_rate"], float(v["apart"] or 0)
        kind = v["kind"]
        if kind == RUN_HR:
            told = f"{_pace(1000 / output)} per km, hills taken out"
        elif kind == SWIM_PACE:
            told = f"{_pace(100 / output)} per 100 m"
        elif kind == RIDE_POWER_HR:
            told = f"{output:.0f} W"
        else:
            told = f"{output:.1f} W per kg {'walking' if kind == HIKE_CLIMB_HR else 'riding'} uphill"
        if rate is not None:
            told += f" at {float(rate):.0f} beats"
        return (f"{told} for {float(v['minutes'] or 0):.0f} minutes: "
                f"{abs(apart):.0f} % {'above' if apart >= 0 else 'below'} your level then.")
    if reason.code == R_HILLS:
        more = "more" if float(v["more"] or 0) > 0 else "fewer"
        return f"There were {more} hills than then. That is taken out."
    if reason.code == R_EFFORT:
        harder = "harder" if float(v["more"] or 0) > 0 else "easier"
        return f"You went {harder} than then. That is taken out."
    if reason.code == R_REST:
        more = "more" if float(v["more"] or 0) > 0 else "less"
        return f"You rested {more} at the wall than then. That is taken out."
    if reason.code == R_REPEAT:
        longer = "longer" if float(v["more"] or 0) > 0 else "shorter"
        return f"You swam {longer} stretches without a rest than then. That is taken out."
    if reason.code == R_POOL:
        return "The pool had another length then, so the range is wider."
    if reason.code == R_SENSOR:
        return "Another watch or heart-rate sensor was used then, so the range is wider."
    return "Swims have no usable heart rate, so this is about your pace, not about how hard it was."
