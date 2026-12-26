"""What the page "Thresholds" reads: the values in force today with their history, and the two lists of
suggestions (what is suggested now, and what his past would have suggested).

- ``overview``: every key, with the value in force **now** and how it came there, and every value stored for
  it, oldest first. Reads the entries only: fast, whatever the number of workouts.
- ``offered``: one list of suggestions, each with what the page shows next to it. It reads the curves of the
  workouts, so the page asks for it apart from ``overview`` (``web/README.md`` has the times).

**What is in force is the engine's word** (``history.thresholds_at``): a swim's heart rates are copies of the
run's (or the ride's) until he sets them, and the resting heart rate is a guess until he types his own.

Days are in the athlete's home zone. Nothing here is written, and nothing goes into a log line.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from enum import StrEnum

from trailden_engine.days import local_day
from trailden_engine.load import Suggestion, ThresholdHistory, build_history, thresholds_at
from trailden_engine.load.codes import HR_GROUPS, Confidence
from trailden_engine.load.estimates import Evidence
from trailden_engine.load.thresholds import (
    ALL_KEYS,
    BASIS_ASSUMED,
    BASIS_MANUAL,
    NOTE_COPIED_FROM_RIDE,
    NOTE_COPIED_FROM_RUN,
    hr_key,
)
from trailden_web.core.models import Athlete
from trailden_web.training import days, history, thresholds
from trailden_web.training.models import Activity, ThresholdEntry
from trailden_web.training.thresholds import FROM_THE_START, OfferRef, Offers

# Our own warning, next to the engine's: a first max heart rate is the highest one recorded, which may be well
# under his real one (the check of 25 Dec: wrong in 3 of 7 cases). Every first one carries it.
WARN_FIRST_MAX = "first_max_hr"


class Source(StrEnum):
    """Where a value in force came from."""

    TYPED = "typed"
    ACCEPTED = "accepted"
    COPIED_FROM_RUN = "copied_from_run"  # a heart rate of swims or other sports: the run's
    COPIED_FROM_RIDE = "copied_from_ride"
    ASSUMED = "assumed"  # the resting heart rate until he types one


@dataclass(frozen=True)
class StoredValue:
    """One value he typed in or accepted."""

    entry_id: int
    value: float
    since: date | None  # the day it counts from; None: all his past workouts
    accepted: bool
    confidence: Confidence
    back_dated: bool  # accepted as a first value: it counts from his first workout on
    made_on: date | None  # accepted: the Monday it was suggested


@dataclass(frozen=True)
class InForce:
    value: float
    source: Source
    confidence: Confidence
    since: date | None  # None: all his past workouts, or a guess (nothing was set)
    back_dated: bool


@dataclass(frozen=True)
class KeyValues:
    key: str
    low: float  # what may be typed in (thresholds.LIMITS)
    high: float
    in_force: InForce | None  # None: the app works without it
    entries: tuple[StoredValue, ...]  # oldest first


@dataclass(frozen=True)
class Overview:
    today: date  # in his home zone
    keys: tuple[KeyValues, ...]  # in the engine's order


@dataclass(frozen=True)
class EvidenceView:
    activity_id: int | None  # None: the workout is gone since
    day: date
    evidence: Evidence


@dataclass(frozen=True)
class Offer:
    """A suggestion, with what the page shows next to it."""

    suggestion: Suggestion
    in_force: float | None  # the value it would take the place of, as set now
    step_before: float | None  # a step of the past: the step (or value) it was compared with
    since: date  # the day it would count from
    made_on: date
    warnings: tuple[str, ...]  # the engine's, and WARN_FIRST_MAX
    needs: OfferRef | None  # the max heart rate of the same list it must be accepted with
    fits: bool  # False: it can't be accepted as things are (its threshold would not be under its max)
    evidence: tuple[EvidenceView, ...]


def _day(moment: datetime, home: tzinfo) -> date | None:
    """The day a value counts from; None for ``FROM_THE_START``."""
    return None if moment <= FROM_THE_START else moment.astimezone(home).date()


def _stored(row: ThresholdEntry, home: tzinfo) -> StoredValue:
    made = row.suggestion_made_at
    return StoredValue(row.pk, row.value, _day(row.valid_from, home), row.basis != BASIS_MANUAL,
                       Confidence(row.confidence), row.back_dated,
                       None if made is None else made.astimezone(home).date())


def overview(athlete: Athlete, now: datetime) -> Overview:
    """Every key with its value in force at ``now`` and its history. Two queries."""
    home = days.home_zone_of(athlete)
    rows = list(ThresholdEntry.objects.of(athlete).order_by("valid_from", "id"))
    known = build_history([history.to_engine(row) for row in rows])
    return Overview(
        now.astimezone(home).date(),
        tuple(KeyValues(key, *thresholds.LIMITS[key], _in_force(known, key, now, home),
                        tuple(_stored(row, home) for row in rows if row.key == key))
              for key in ALL_KEYS))


def _in_force(known: ThresholdHistory, key: str, now: datetime, home: tzinfo) -> InForce | None:
    found = thresholds_at(known, now).get(key)
    if found is None:
        return None
    if found.basis == BASIS_ASSUMED:
        return InForce(found.value, Source.ASSUMED, found.confidence, None, False)
    own, source = key, Source.TYPED if found.basis == BASIS_MANUAL else Source.ACCEPTED
    for note, group, copied in ((NOTE_COPIED_FROM_RUN, "run", Source.COPIED_FROM_RUN),
                                (NOTE_COPIED_FROM_RIDE, "ride", Source.COPIED_FROM_RIDE)):
        if note in found.notes:
            own, source = hr_key(group, key.partition(".")[2]), copied
    entry = known.entry_at(own, now)
    since = None if entry is None else _day(entry.valid_from, home)
    return InForce(found.value, source, found.confidence, since, entry is not None and entry.back_dated)


def offered(athlete: Athlete, which: Offers, now: datetime) -> tuple[Offer, ...]:
    """One list of suggestions: the open ones in the engine's order of keys, the steps oldest first."""
    home = days.home_zone_of(athlete)
    made = thresholds.offers(athlete, which, now)
    known = history.history_for(athlete)
    workouts = _workouts_of(athlete, made)
    return tuple(_offer(s, which, made, known, workouts, now, home) for s in made)


def _offer(s: Suggestion, which: Offers, made: Sequence[Suggestion], known: ThresholdHistory,
           workouts: dict[tuple[datetime, str], Activity], now: datetime, home: tzinfo) -> Offer:
    entry = known.entry_at(s.key, now if which is Offers.OPEN else s.valid_from)
    first_max = s.key.endswith(".max_hr") and entry is None
    needs, fits = _needs(s, made, known)
    return Offer(
        suggestion=s, in_force=None if entry is None else entry.value,
        step_before=s.in_force if which is Offers.STEPS else None,
        since=s.valid_from.astimezone(home).date(), made_on=s.made_at.astimezone(home).date(),
        warnings=(*s.warnings, WARN_FIRST_MAX) if first_max else s.warnings,
        needs=needs, fits=fits, evidence=tuple(_evidence(e, workouts, home) for e in s.evidence))


def _needs(s: Suggestion, made: Sequence[Suggestion],
           known: ThresholdHistory) -> tuple[OfferRef | None, bool]:
    """The max heart rate a suggestion must be accepted with, if any, and whether it can be accepted at all.
    Of the list's max heart rates for the group made up to that week, the newest it fits under."""
    if known.fits([thresholds.entry_of(s)]):
        return None, True
    group = next((g for g in HR_GROUPS if s.key == hr_key(g, "threshold_hr")), None)
    if group is not None:
        for other in reversed(made):
            if (other.key == hr_key(group, "max_hr") and other.made_at <= s.made_at
                    and known.fits([thresholds.entry_of(other), thresholds.entry_of(s)])):
                return OfferRef(other.key, other.made_at, other.value), True
    return None, False


def _workouts_of(athlete: Athlete, made: Sequence[Suggestion]) -> dict[tuple[datetime, str], Activity]:
    """The workouts the suggestions rest on, by start and sport (two may start at one instant)."""
    starts = {e.start for s in made for e in s.evidence}
    # A workout without a file has no curves, so no suggestion rests on one; it may start at the same instant.
    rows = (Activity.objects.of(athlete).filter(start_time__in=starts, curves__isnull=False)
            .select_related("curves")
            .only("athlete", "start_time", "utc_offset_min", "curves__family").order_by("id"))
    return {(row.start_time, row.curves.family): row for row in rows}


def _evidence(e: Evidence, workouts: dict[tuple[datetime, str], Activity], home: tzinfo) -> EvidenceView:
    row = workouts.get((e.start, e.family))
    offset = None if row is None else row.utc_offset_min
    return EvidenceView(None if row is None else row.pk, local_day(e.start, offset, home), e)


__all__ = ["WARN_FIRST_MAX", "EvidenceView", "InForce", "KeyValues", "Offer", "Overview",
           "Source", "StoredValue", "offered", "overview"]
