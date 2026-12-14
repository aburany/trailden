"""Stage B: records over the history, and each activity's rank at the time it was done.

Everything here is worked out from stored stage-A results (``HistoryItem``) alone: no stream is read.

**What is ranked.** Per sport family: every best effort by distance (lower time is better), every best
effort by duration (higher is better), and three "longest" marks of a whole activity: ``longest:distance``,
``longest:moving_time`` and ``most:climb``. Each one all-time (period ``all``) and per calendar year (period
``year:2026``: the year of the activity's local day).

**Who may set a record** (our choices):

- An activity that had a stretch **cut out** (a car, a lift) sets none, except by its power: the slow parts
  of a drive survive the cut, so what is left is not a pace or a distance to compare.
- **Indoor distance is not a record** on a run, ride, walk or anything else measured by a belt, a trainer
  or a guess: no distance effort, no longest distance, no most climbing. A **pool swim** is the exception:
  its distance is counted lengths. Time and power are real indoors: longest moving time and power count.
- **A swim recorded with GPS** sets no record by distance (Ákos, 14 Dec): a GPS track in water is too rough
  for a 100 m time. That is a swim that is not indoor (``ActivityEfforts.indoor``): its file has positions and
  does not say lap swimming (open water; the swim check's kind "with GPS"). A file that says lap swimming is a
  pool swim whatever else it carries, and a swim without positions is one too (an old watch's "generic"
  swim). A GPS swim's longest distance and longest time still count, and so does its speed over a duration.
- **A pool swim's distance records are on swim time** (``efforts``): the rests at the wall are left out. Its
  race clock time (the rests in) is carried next to the entry (``RecordEntry.race_s``) and ranks nothing.
- Grade-adjusted speed made from **GPS height** (a GPX file) reads a little fast, so it sets no record.

**Rank at the time.** Activities are taken in the order they started. An effort's rank at the time is 1 plus
the number of **earlier** efforts that were as good or better; ``rank_now`` counts the later ones too. So
``rank_now`` is never smaller than ``rank_at_time``, and today's three best all have a rank at the time of 3
or better.

**Ties.** Values are compared in the units people read them in, rounded half up: whole seconds, whole watts,
whole metres, hundredths of a m/s. Two efforts equal in those units are a tie, and **the earlier one stays
ahead**: equalling a record is not a new record. Two activities that start in the same instant are ordered
by ``ref``.

**Keys.** Every entry has a key made from the family, the effort, the period and the activity's own identity:
its start instant in whole seconds (and, only when two activities of one family start in the same second,
their order by ``ref``). **The rank is not in the key.** So a recompute gives the same keys, an import of
older history changes the ranks stored under the keys of later activities without making a new key, and
the same history gives the same keys for any athlete and any row ids. A key is a hash, but of things that
can be guessed: it is treated like the value it names, and never goes into a log line, an error or a job's
arguments.
"""

from __future__ import annotations

import hashlib
import math
from bisect import bisect_left, bisect_right, insort
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from typing import Any

from trailden_engine.errors import Stage
from trailden_engine.fitness.daily import is_day
from trailden_engine.load.codes import FAMILIES
from trailden_engine.load.curves import CHANNEL_GAS, CHANNEL_POWER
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
from trailden_engine.records.efforts import (
    KIND_DISTANCE,
    ActivityEfforts,
    duration_channel,
    effort_kind,
    versioned,
)
from trailden_engine.records.items import Dated, HistoryItem, dated
from trailden_engine.version import ENGINE_VERSION

PERIOD_ALL = "all"
YEAR_PREFIX = "year:"

EFFORT_LONGEST_DISTANCE = "longest:distance"
EFFORT_LONGEST_TIME = "longest:moving_time"
EFFORT_MOST_CLIMB = "most:climb"
WHOLE_ACTIVITY_EFFORTS: tuple[str, ...] = (EFFORT_LONGEST_DISTANCE, EFFORT_LONGEST_TIME, EFFORT_MOST_CLIMB)

# The steps values are compared in (our choice): what a page shows. Rounded half up.
STEP_TIME_S = 1.0
STEP_POWER_W = 1.0
STEP_SPEED_MPS = 0.01
STEP_DISTANCE_M = 1.0
STEP_CLIMB_M = 1.0

KEY_NAME = "trailden-record"
KEY_REVISION = 1  # of the key's recipe: never change it without a plan for the keys that are stored
KEY_LENGTH = 32  # hex digits
SETTINGS_NAME = "records"


def year_period(year: int) -> str:
    expect(is_whole(year) and 1 <= year <= 9999, Stage.RECORDS)
    return f"{YEAR_PREFIX}{year}"


def is_period(value: object) -> bool:
    if value == PERIOD_ALL:
        return True
    return (isinstance(value, str) and value.startswith(YEAR_PREFIX)
            and value[len(YEAR_PREFIX):].isascii() and value[len(YEAR_PREFIX):].isdigit()
            and len(value) == len(YEAR_PREFIX) + 4)


def is_effort(value: object) -> bool:
    return value in WHOLE_ACTIVITY_EFFORTS or effort_kind(value) is not None


@dataclass(frozen=True)
class RecordSettings:
    """``max_rank``: entries are made for ranks at the time up to this one (3: best, 2nd and 3rd best so
    far, as Strava shows them). Changing it changes ``version()``."""

    max_rank: int = 3

    def __post_init__(self) -> None:
        expect(is_whole(self.max_rank) and 1 <= self.max_rank <= 100, Stage.RECORDS)

    def to_dict(self) -> dict[str, Any]:
        return {"max_rank": int(self.max_rank)}

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> RecordSettings:
        return RecordSettings(max_rank=req_int(data["max_rank"]))

    def version(self) -> str:
        """The engine's version and a short hash of these settings and of the steps values are compared in."""
        return versioned({
            "model": SETTINGS_NAME, **self.to_dict(),
            "steps": [STEP_TIME_S, STEP_POWER_W, STEP_SPEED_MPS, STEP_DISTANCE_M, STEP_CLIMB_M],
        })


@guard(Stage.RECORDS)
def record_key(family: str, effort: str, period: str, start_epoch: int, duplicate: int = 0) -> str:
    """The key of one activity's place in one list (the module text). 32 hex digits.

    ``start_epoch`` is the activity's start in whole seconds since 1970 (UTC); ``duplicate`` is 0, or the
    activity's place among the activities of its family that start in that same second."""
    expect(isinstance(family, str) and family in FAMILIES and is_effort(effort) and is_period(period)
           and is_whole(start_epoch) and is_whole(duplicate) and duplicate >= 0, Stage.RECORDS)
    text = f"{KEY_NAME}|{KEY_REVISION}|{family}|{effort}|{period}|{start_epoch}|{duplicate}"
    return hashlib.sha256(text.encode()).hexdigest()[:KEY_LENGTH]


@dataclass(frozen=True)
class RecordEntry:
    """One activity's place in one list: a family's efforts of one kind, all-time or in one year.

    ``value`` is as measured (seconds, W, m/s or metres); ``score`` is the same in the whole steps ranks
    compare. An entry exists for every rank at the time up to ``RecordSettings.max_rank``."""

    key: str
    family: str
    effort: str
    period: str  # "all" or "year:<year>"
    ref: int  # the caller's own number of the activity
    start: datetime  # the activity's start (aware, UTC)
    day: date  # its local day
    value: float
    score: int
    rank_at_time: int  # 1: the best so far when it was done
    rank_now: int  # among everything in the history today
    engine_version: str
    settings_version: str
    # A pool swim's distance entry only: its race clock time for that distance, in seconds (the rests at the
    # wall in), next to ``value``, which is swim time. None: every other entry. It ranks nothing.
    race_s: float | None = None

    def __post_init__(self) -> None:
        expect(
            isinstance(self.key, str) and len(self.key) == KEY_LENGTH
            and isinstance(self.family, str) and self.family in FAMILIES and is_effort(self.effort)
            and is_period(self.period) and is_whole(self.ref) and is_aware(self.start) and is_day(self.day)
            and is_number(self.value) and is_whole(self.score)
            and is_whole(self.rank_at_time) and is_whole(self.rank_now)
            and 1 <= self.rank_at_time <= self.rank_now
            and isinstance(self.engine_version, str) and isinstance(self.settings_version, str)
            and (self.race_s is None or (is_number(self.race_s) and self.race_s > 0)),
            Stage.RECORDS)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "family": self.family, "effort": self.effort, "period": self.period,
            "ref": int(self.ref), "start": iso(self.start), "day": self.day.isoformat(),
            "value": finite(self.value), "score": int(self.score),
            "rank_at_time": int(self.rank_at_time), "rank_now": int(self.rank_now),
            "engine_version": self.engine_version, "settings_version": self.settings_version,
            "race_s": finite(self.race_s),
        }

    @staticmethod
    @guard_from_dict(Stage.RECORDS)
    def from_dict(data: Mapping[str, Any]) -> RecordEntry:
        return RecordEntry(
            key=req_str(data["key"]), family=req_str(data["family"]), effort=req_str(data["effort"]),
            period=req_str(data["period"]), ref=req_int(data["ref"]),
            start=parse_iso(data["start"], Stage.RECORDS), day=date.fromisoformat(req_str(data["day"])),
            value=req_float(data["value"]), score=req_int(data["score"]),
            rank_at_time=req_int(data["rank_at_time"]), rank_now=req_int(data["rank_now"]),
            engine_version=req_str(data["engine_version"]),
            settings_version=req_str(data["settings_version"]),
            race_s=opt_float(data.get("race_s")))


def _steps(value: float, step: float) -> int:
    """``value`` in whole steps, rounded half up."""
    return math.floor(value / step + 0.5)


def ranked_efforts(efforts: ActivityEfforts) -> Iterator[tuple[str, float, int]]:
    """What one activity enters the lists with: (effort, value, strength), where a larger strength is
    better (a time counts as its negative). The rules of who may set a record are in the module text."""
    expect(isinstance(efforts, ActivityEfforts), Stage.RECORDS)
    clean = efforts.cut is None
    measured = not efforts.indoor or efforts.family == "swim"  # the distance is not a belt's or a guess
    timed = not (efforts.family == "swim" and not efforts.indoor)  # a swim with GPS: no time over a distance
    for found in efforts.efforts:
        if effort_kind(found.code) == KIND_DISTANCE:
            if clean and measured and timed:
                yield found.code, found.value, -_steps(found.value, STEP_TIME_S)
            continue
        channel = duration_channel(found.code)
        if channel == CHANNEL_POWER:
            yield found.code, found.value, _steps(found.value, STEP_POWER_W)
        elif clean and not (channel == CHANNEL_GAS and efforts.gpx_altitude):
            yield found.code, found.value, _steps(found.value, STEP_SPEED_MPS)
    if not clean:
        return
    if efforts.distance_m is not None and efforts.distance_m > 0 and measured:
        yield EFFORT_LONGEST_DISTANCE, efforts.distance_m, _steps(efforts.distance_m, STEP_DISTANCE_M)
    if efforts.moving_s > 0:
        yield EFFORT_LONGEST_TIME, float(efforts.moving_s), int(efforts.moving_s)
    if efforts.climb_m is not None and efforts.climb_m > 0 and not efforts.indoor:
        yield EFFORT_MOST_CLIMB, efforts.climb_m, _steps(efforts.climb_m, STEP_CLIMB_M)


def _ranks(strengths: Sequence[int]) -> list[tuple[int, int]]:
    """(rank at the time, rank now) of each strength, given in the order of time."""
    seen: list[int] = []  # the earlier ones, sorted
    at_time: list[int] = []
    equal_before: list[int] = []
    for strength in strengths:
        low, high = bisect_left(seen, strength), bisect_right(seen, strength)
        at_time.append(1 + len(seen) - low)  # every earlier one that is as good or better
        equal_before.append(high - low)
        insort(seen, strength)
    total = len(seen)
    return [(at, 1 + total - bisect_right(seen, strength) + equal)
            for strength, at, equal in zip(strengths, at_time, equal_before, strict=True)]


@guard(Stage.RECORDS)
def records_of(items: Sequence[HistoryItem], home: tzinfo,
               settings: RecordSettings | None = None) -> tuple[RecordEntry, ...]:
    """Every activity's place in every list it has a rank at the time of ``max_rank`` or better in.

    ``home`` is the athlete's home time zone: it decides the local day, and so the year, of an activity
    whose file recorded no offset. There is no default. The result is sorted by family, effort, period and
    start, and does not depend on the order of ``items``."""
    expect(settings is None or isinstance(settings, RecordSettings), Stage.RECORDS)
    s = settings or RecordSettings()
    version = s.version()
    history = dated(items, home)

    # The activity's own identity: its start second, and its place among those of its family that share it.
    identity: dict[int, tuple[int, int]] = {}
    sharing: dict[tuple[str, int], int] = {}
    for entry in history:
        second = math.floor(entry.epoch)
        place = sharing.get((entry.item.efforts.family, second), 0)
        sharing[(entry.item.efforts.family, second)] = place + 1
        identity[entry.ref] = (second, place)

    lists: dict[tuple[str, str], list[tuple[Dated, float, int]]] = {}
    for entry in history:  # in the order of time, so every list is too
        for effort, value, strength in ranked_efforts(entry.item.efforts):
            lists.setdefault((entry.item.efforts.family, effort), []).append((entry, value, strength))

    found: list[RecordEntry] = []
    for (family, effort), rows in lists.items():
        periods: dict[str, list[tuple[Dated, float, int]]] = {PERIOD_ALL: rows}
        for row in rows:
            periods.setdefault(year_period(row[0].day.year), []).append(row)
        for period, members in periods.items():
            for (entry, value, strength), (at_time, now) in zip(
                    members, _ranks([m[2] for m in members]), strict=True):
                if at_time > s.max_rank:
                    continue
                second, place = identity[entry.ref]
                own = entry.item.efforts.effort(effort) if effort_kind(effort) == KIND_DISTANCE else None
                found.append(RecordEntry(
                    key=record_key(family, effort, period, second, place), family=family, effort=effort,
                    period=period, ref=entry.ref, start=entry.item.efforts.start, day=entry.day,
                    value=float(value), score=abs(strength), rank_at_time=at_time, rank_now=now,
                    engine_version=ENGINE_VERSION, settings_version=version,
                    race_s=None if own is None else own.race_s))
    found.sort(key=lambda r: (FAMILIES.index(r.family), r.effort, r.period, r.start.timestamp(), r.ref))
    return tuple(found)


__all__ = [
    "EFFORT_LONGEST_DISTANCE", "EFFORT_LONGEST_TIME", "EFFORT_MOST_CLIMB", "KEY_LENGTH", "PERIOD_ALL",
    "WHOLE_ACTIVITY_EFFORTS", "RecordEntry", "RecordSettings", "is_effort", "is_period", "ranked_efforts",
    "record_key", "records_of", "year_period",
]
