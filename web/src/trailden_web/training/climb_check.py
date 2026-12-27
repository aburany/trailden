"""Why can so few hikes, walks and rides be compared, and which rule would change that? In counts, shares and
fixed words: safe to paste (``trailden-web climb_check``, on the NAS ``ops/manage.sh climb_check``).

**Why.** Without a power meter only climbs say something about a ride, and a hike is read uphill too
(``trailden_engine.progress.markers``). A climb counts when it has a few steady stretches: uphill all the way,
no real stop, an even effort. Those numbers were chosen on made-up workouts. On his own data 1 hike of 144
passed (27 Dec), so real hikes are not like the made-up ones, and nobody can see his files to say how.

**What it does.** It asks the engine for the markers of every workout under today's rule, then under the same
rule with **one** condition eased at a time (which one keeps them out?), then under the engine's trial rule,
which takes a stretch as it is, flat bits and short stops included (``RULES``). For each it prints how many
workouts could be compared, and what the engine's back-test says of them: a rule that lets many in whose
values jump about is no better than one that lets in none. Nothing is changed by it: today's rule stays in
force until a release brings another.

It reads the stored rows and the stored second-by-second streams, one workout at a time, in a transaction that
is read-only when it is the outermost one (on the NAS it always is). No row is written, no job queued, no lock
taken; the files themselves are not opened. A workout that can't be read is counted under a fixed code.

Never printed or logged: a value, a heart rate, a height, a day, a place, a name, an id, a word of a sensor.
How far the values of two workouts in a row are apart is told as one of five words (``SCATTER``).
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

import numpy as np
from django.db import connection, transaction

from trailden_engine.errors import EngineError
from trailden_engine.load import PreparedActivity, prepare_activity
from trailden_engine.model import Activity as EngineActivity
from trailden_engine.progress import (
    ActivityMarkers,
    MarkerSettings,
    SportCheck,
    backtest,
    by_hand,
    markers_of,
)
from trailden_engine.progress.markers import NO_STEADY_STRETCH, TOO_HIGH
from trailden_engine.progress.settings import HIKE_CLIMB_HR, RIDE_CLIMB_HR
from trailden_engine.progress.stretches import WholeRule, whole_climb
from trailden_web.core.models import Athlete
from trailden_web.training import files, processing, progress, streams
from trailden_web.training.models import ActivitySource

LOGGER = logging.getLogger("trailden_web.training")

TITLE = "TRAILDEN CLIMB CHECK"
PROGRESS_EVERY = 100
KINDS: dict[str, tuple[str, str]] = {  # the family, its kind of marker, and the word printed
    "walk_hike": (HIKE_CLIMB_HR, "Hikes and walks"), "ride": (RIDE_CLIMB_HR, "Rides")}
SPORTS: dict[str, tuple[str, ...]] = {"walk_hike": ("hiking", "walking"), "ride": ("cycling",)}
OTHER = "other"
INTERNAL = "internal_error"
# How far two workouts in a row are apart, day-to-day luck: under so much (ln units), this word.
SCATTER: tuple[tuple[float, str], ...] = ((0.03, "very small"), (0.06, "small"), (0.10, "middling"),
                                          (0.16, "large"), (math.inf, "very large"))
FEWEST_SCATTER = 8  # workouts it takes to say so
# The grade from which uphill counts, when a rule asks for less than today's.
FLATTER = {HIKE_CLIMB_HR: 0.03, RIDE_CLIMB_HR: 0.015}


@dataclass(frozen=True)
class Rule:
    """Today's rule with some of its numbers changed."""

    name: str
    tiles: dict[str, Any] = field(default_factory=dict)  # fields of the engine's ``TileRule``
    grade: dict[str, float] = field(default_factory=dict)  # by kind: uphill counts from here
    whole: WholeRule | None = None  # not today's rule at all: the engine's trial of whole stretches

    def settings(self) -> MarkerSettings:
        now = MarkerSettings()
        kinds = (HIKE_CLIMB_HR, RIDE_CLIMB_HR)
        return replace(
            now, tiles={k: replace(t, **self.tiles) if k in kinds else t for k, t in now.tiles.items()},
            climb_grade={k: (self.grade.get(k, low), high) for k, (low, high) in now.climb_grade.items()})


_WHOLE = {"part_s": 240, "lead_s": 0}  # a stretch is looked at as a whole, not minute by minute
TODAY = Rule("today's rule")
EASED: tuple[Rule, ...] = (
    Rule("two stretches are enough", {"min_tiles": 2}),
    Rule("stretches of two minutes", {"tile_s": 120}),
    Rule("an uneven effort allowed", {"spread": 10.0}),
    Rule("each stretch judged as a whole", _WHOLE),
    Rule("as a whole, and stops of 20 seconds allowed", {**_WHOLE, "stop_s": 20, "settle_s": 0}),
    Rule("gentler slopes count", {}, FLATTER),
)
# The engine's trial (``progress.stretches``): the mean of a whole stretch, flat bits and short stops too.
LOOSER: tuple[Rule, ...] = (
    Rule("ten minutes as they are, 5 % uphill", whole=WholeRule()),
    Rule("ten minutes as they are, 3 % uphill", whole=WholeRule(grade=0.03)),
    Rule("five minutes as they are, 5 % uphill", whole=WholeRule(length_s=300)),
    Rule("five minutes as they are, 3 % uphill, three of them",
         whole=WholeRule(length_s=300, grade=0.03, fewest=3)),
    Rule("ten minutes as they are, level or uphill", whole=WholeRule(grade=-0.01)),
)
RULES: tuple[Rule, ...] = (TODAY, *EASED, *LOOSER)
# Two more, for the counts only: how many steady stretches there are, and how many minutes uphill at all.
STRETCHES = Rule("stretches", {"min_tiles": 1})
UPHILL = Rule("uphill", {"min_tiles": 1, "tile_s": 60, "part_s": 60, "lead_s": 0, "spread": 10.0,
                         "stop_s": 100_000, "settle_s": 0})
UPHILL_MINUTES: tuple[tuple[float, str], ...] = ((10, "under 10"), (20, "10 to 20"), (40, "20 to 40"),
                                                 (math.inf, "40 or more"))


@dataclass
class _Family:
    """What was found for one family, by rule."""

    found: dict[str, list[ActivityMarkers]] = field(default_factory=lambda: {r.name: [] for r in RULES})
    sports: dict[str, Counter[str]] = field(default_factory=lambda: {r.name: Counter() for r in RULES})
    read: Counter[str] = field(default_factory=Counter)  # by sport: the ones a climb could be looked for in
    without: Counter[str] = field(default_factory=Counter)  # why no rule could find one
    stretches: Counter[int] = field(default_factory=Counter)
    uphill: Counter[str] = field(default_factory=Counter)
    without_file: int = 0


def check(athlete: Athlete, now: datetime, write: Callable[[str], None]) -> None:
    """Print the report, line by line."""
    write(TITLE)
    settings = {rule.name: rule.settings() for rule in (*RULES, STRETCHES, UPHILL)}
    found = {family: _Family() for family in KINDS}
    with transaction.atomic():
        if len(connection.savepoint_ids) == 0:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
        rows = list(progress._counted(athlete, now).filter(used_family__in=KINDS, e_bike=False)
                    .order_by("start_time", "id")
                    .values_list("id", "start_time", "utc_offset_min", "used_family", "has_file"))
        for done, (pk, start, offset, family, has_file) in enumerate(rows, start=1):
            mine = found[family]
            if has_file:
                _look(mine, athlete, pk, settings)
            else:
                mine.without_file += 1
                for rule in RULES:  # training all the same: without it there would be a break
                    mine.found[rule.name].append(by_hand(start, offset, family, settings[rule.name]))
            if done % PROGRESS_EVERY == 0:
                write(f"... {done} of {len(rows)} workouts read")
    for family, (kind, name) in KINDS.items():
        for line in _lines(found[family], family, kind, name, now):
            write(line)


def _look(mine: _Family, athlete: Athlete, pk: int, settings: dict[str, MarkerSettings]) -> None:
    """One workout with a file, under every rule."""
    try:
        engine, prepared, words = _workout(athlete, pk)
    except (EngineError, files.StorageError, processing.ProcessingRefused) as exc:
        code = getattr(exc, "code", INTERNAL)
        mine.without[str(getattr(code, "value", code))] += 1
        return
    except Exception as exc:  # noqa: BLE001 (one workout stops no other: its class name is all that is kept)
        LOGGER.error("climb_check: a workout was not read: %s (cause %s)", INTERNAL, type(exc).__name__)
        mine.without[INTERNAL] += 1
        return

    def under(rule: Rule) -> ActivityMarkers:
        if rule.whole is None:
            return markers_of(engine, settings[rule.name], prepared=prepared, sensor=words[0], meter=words[1])
        made = whole_climb(kind, engine, prepared, rule.whole)
        return replace(first, markers=() if made is None else (made,),
                       reasons={k: why for k, why in {kind: NO_STEADY_STRETCH, **first.reasons}.items()
                                if made is None or k != kind})

    first = markers_of(engine, settings[TODAY.name], prepared=prepared, sensor=words[0], meter=words[1])
    kind = KINDS[first.family][0]
    why = first.reasons.get(kind)
    if why not in (None, NO_STEADY_STRETCH, TOO_HIGH):  # no rule about climbs changes that
        mine.without[why or INTERNAL] += 1
        for rule in RULES:
            mine.found[rule.name].append(replace(first, markers=(),
                                                 settings_version=settings[rule.name].version()))
        return
    sport = engine.sport if engine.sport in SPORTS[first.family] else OTHER
    mine.read[sport] += 1
    for rule in RULES:
        made = first if rule is TODAY else under(rule)
        # Only the climb's own marker: a ride with a power meter is followed by that one.
        climb = made.marker(kind)
        mine.found[rule.name].append(replace(made, markers=() if climb is None else (climb,)))
        mine.sports[rule.name][sport] += climb is not None
    steady, uphill = under(STRETCHES).marker(kind), under(UPHILL).marker(kind)
    tile = settings[STRETCHES.name].tiles[kind].tile_s / 60.0
    mine.stretches[0 if steady is None else min(4, round(steady.minutes / tile))] += 1
    minutes = 0.0 if uphill is None else uphill.minutes
    mine.uphill[next(word for most, word in UPHILL_MINUTES if minutes < most)] += 1


def _workout(athlete: Athlete, pk: int) -> tuple[EngineActivity, PreparedActivity, tuple[str, str]]:
    """The workout as its stored row and streams have it, his own sport applied (as ``progress`` reads it)."""
    link = (ActivitySource.objects.of(athlete).filter(activity_id=pk, primary=True)
            .select_related("activity", "raw_file").get())
    activity, raw = link.activity, link.raw_file
    engine = processing.worked_out_as(
        processing.rebuilt(activity, raw, streams.read(activity.streams_path)), processing.edit_of(activity))
    return engine, prepare_activity(engine), (raw.sensor_word or "?", raw.meter_word)


def _lines(mine: _Family, family: str, kind: str, name: str, now: datetime) -> Iterator[str]:
    looked = sum(mine.read.values())
    yield ""
    yield (f"{name}: {looked + sum(mine.without.values()) + mine.without_file} workouts; "
           f"a climb could be looked for in {looked} ({_counts(mine.read)})")
    yield (f"  not in the others: no file {mine.without_file}"
           + "".join(f", {why} {n}" for why, n in sorted(mine.without.items())))
    if not looked:
        return
    yield "  minutes uphill in each: " + ", ".join(
        f"{word}: {mine.uphill[word]}" for _, word in UPHILL_MINUTES)
    yield "  steady stretches in each (four are asked for): " + ", ".join(
        f"{'4 or more' if n == 4 else n}: {mine.stretches[n]}" for n in range(5))
    for title, rules in (("One condition eased at a time", (TODAY, *EASED)),
                         ("Another rule: the mean of whole stretches", LOOSER)):
        yield f"  {title}:"
        for rule in rules:
            yield f"    {rule.name}: {_verdict(mine, rule, family, kind, now)}"


def _verdict(mine: _Family, rule: Rule, family: str, kind: str, now: datetime) -> str:
    count = sum(mine.sports[rule.name].values())
    told = f"{count} can be compared"
    if not count:
        return told
    told += f" ({_counts(mine.sports[rule.name])})"
    found = mine.found[rule.name]
    sport: SportCheck = next(s for s in backtest(found, progress.ANSWER_SETTINGS, as_of=now).sports
                             if s.family == family)
    values = [m.value for m in (a.marker(kind) for a in found) if m is not None]
    return (f"{told}; from one to the next: {_scatter(values)}; the range held the next "
            f"{_share(sport.next_held, sport.next_asked)}, "
            f"the mean of three {_share(sport.few_held, sport.few_asked)}")


def _scatter(values: Sequence[float]) -> str:
    if len(values) < FEWEST_SCATTER:
        return "too few to say"
    apart = 1.4826 * float(np.median(np.abs(np.diff(np.asarray(values))))) / math.sqrt(2.0)
    return next(word for most, word in SCATTER if apart < most)


def _counts(those: Counter[str]) -> str:
    return ", ".join(f"{word} {n}" for word, n in sorted(those.items()) if n) or "none"


def _share(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f} % of {whole}" if whole else "- of 0"


__all__ = ["RULES", "Rule", "check"]
