"""His weight: what is stored, what he types in, and the days the page "Weight" shows.

**Which weight a day has** (nothing else decides):

- The one he typed in for the day, when there is one: his own word wins over the scale's.
- Else the scale's first of that day: a weight in the morning compares best with other mornings.

The scale's weights are stored by their moment in UTC; their day is worked out here, in his home zone
(``trailden_engine.days.local_day``: a scale records no offset), so it follows the zone when he changes it.

``keep`` and ``compare`` are the fetch's (``withings_sync``); each checks, under the connection's lock,
that it is still the connection the fetch began with. A weight is a measured value: never logged.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from decimal import Decimal
from enum import StrEnum

from django.db import transaction

from trailden_connectors.withings import GRAM, MAX_KG, MIN_KG, Weighing
from trailden_engine import weight as engine
from trailden_engine.days import local_day
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.training import days
from trailden_web.training.codes import WeightSource
from trailden_web.training.models import BodyMeasurement, WithingsLink

FIRST_DAY = date(1970, 1, 1)

# **Absence is weak evidence**, so three things must hold before a stored weight goes because a list lacks it:
# the list is not empty; it doesn't lack more than this many **and** more than half of what we have (more
# likely a broken answer than a history he deleted; if he did: disconnect, and choose to delete them); and a
# second list, at least this much later, lacks it too.
MISSING_ALWAYS_BELIEVED = 2
MISSING_FOR = timedelta(hours=1)


class Refusal(StrEnum):
    OUT_OF_RANGE = "value_out_of_range"
    DAY = "day_refused"  # after today, or before FIRST_DAY


class WeightRefused(Exception):
    """Nothing was stored. ``code`` only: never the value."""

    def __init__(self, code: Refusal) -> None:
        self.code = code
        super().__init__(code.value)


class ConnectionGone(Exception):
    """He disconnected, or connected again, while a fetch was running: it stores nothing."""


# --- typed in ----------------------------------------------------------------------------------------------


def type_in(athlete: Athlete, day: date, kilograms: float) -> None:
    """His weight of a day: added, or put in the place of the one he typed in before."""
    if not FIRST_DAY <= day <= clock.today_in(days.home_zone_of(athlete)):
        raise WeightRefused(Refusal.DAY)
    if not float(MIN_KG) <= kilograms <= float(MAX_KG):  # also refuses what is not a number
        raise WeightRefused(Refusal.OUT_OF_RANGE)
    now = clock.now()
    BodyMeasurement.objects.of(athlete).update_or_create(
        athlete=athlete, day=day,
        defaults={"kilograms": Decimal(repr(kilograms)).quantize(GRAM), "updated_at": now},
        create_defaults={"kilograms": Decimal(repr(kilograms)).quantize(GRAM), "updated_at": now,
                         "created_at": now, "source": WeightSource.TYPED.value})


def remove_typed(athlete: Athlete, day: date) -> bool:
    """False: none was typed in for the day. The scale's weight of the day, if any, counts again."""
    deleted, _ = BodyMeasurement.objects.of(athlete).filter(day=day).delete()
    return deleted > 0


# --- fetched -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Kept:
    new: int = 0
    changed: int = 0
    removed: int = 0


def _the_connection(athlete_id: int, mark: str) -> None:
    """Hold the connection's row until the transaction ends; ``ConnectionGone`` when it is no longer it."""
    found = WithingsLink.objects.of(athlete_id).select_for_update().values_list("mark", flat=True).first()
    if not mark or found != mark:
        raise ConnectionGone


def keep(athlete_id: int, mark: str, weighings: Sequence[Weighing], not_his: Collection[int]) -> Kept:
    """Store what a list says: new ones, corrected ones, and away with those Withings says are not his."""
    listed = {one.number: one for one in weighings}
    now = clock.now()
    with transaction.atomic():
        _the_connection(athlete_id, mark)
        held = {row.source_id: row for row in BodyMeasurement.objects.of(athlete_id).filter(
            source_id__in=list(listed))}
        added = [BodyMeasurement(athlete_id=athlete_id, source=WeightSource.WITHINGS.value, source_id=number,
                                 measured_at=one.at, kilograms=one.kilograms, created_at=now, updated_at=now)
                 for number, one in listed.items() if number not in held]
        changed = []
        for number, row in held.items():
            one = listed[number] if number is not None else None
            if one is not None and (row.measured_at, row.kilograms) != (one.at, one.kilograms):
                row.measured_at, row.kilograms, row.updated_at = one.at, one.kilograms, now
                changed.append(row)
        BodyMeasurement.objects.of(athlete_id).filter(source_id__in=list(held), missing_since__isnull=False
                                                      ).update(missing_since=None)
        BodyMeasurement.objects.of(athlete_id).bulk_create(added, batch_size=1000)
        BodyMeasurement.objects.of(athlete_id).bulk_update(
            changed, ["measured_at", "kilograms", "updated_at"], batch_size=1000)
        removed = 0
        if not_his:
            removed, _ = BodyMeasurement.objects.of(athlete_id).filter(
                source_id__in=set(not_his) - set(listed)).delete()
    return Kept(len(added), len(changed), removed)


@dataclass(frozen=True)
class Compared:
    removed: int = 0
    not_believed: int = 0  # so many weights are missing from the list, and nothing was removed for it


def compare(athlete_id: int, mark: str, listed: Collection[int], since: datetime | None) -> Compared:
    """After a **complete** list of everything since a moment (None: ever): what he deleted there is seen
    only by being missing. Away with it when two lists lack it: see ``MISSING_ALWAYS_BELIEVED``."""
    now = clock.now()
    with transaction.atomic():
        _the_connection(athlete_id, mark)
        rows = BodyMeasurement.objects.of(athlete_id).filter(source=WeightSource.WITHINGS.value)
        if since is not None:
            rows = rows.filter(measured_at__gte=since)
        held = dict(rows.values_list("source_id", "missing_since"))
        missing = {number: seen for number, seen in held.items() if number not in listed}
        if missing and (not listed
                        or (len(missing) > MISSING_ALWAYS_BELIEVED and 2 * len(missing) > len(held))):
            return Compared(not_believed=len(missing))
        gone = [number for number, seen in missing.items() if seen is not None and now - seen >= MISSING_FOR]
        # A mark of the future was made by a wrong clock: it begins again.
        first = [number for number, seen in missing.items() if seen is None or seen > now]
        rows.filter(source_id__in=first).update(missing_since=now)
        rows.filter(source_id__in=gone).delete()
    return Compared(removed=len(gone))


def some_missing(athlete_id: int) -> bool:
    """Some weight waits for a second list to say that it is gone."""
    return BodyMeasurement.objects.of(athlete_id).filter(missing_since__isnull=False).exists()


# --- read --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Weights:
    """One weight a day, oldest first; ``smoothed`` beside each. ``typed``: the days he typed in, all of
    them. Empty lists: no weight yet."""

    today: date
    days: list[date]
    kilograms: list[float]
    smoothed: list[float]
    line_starts: list[date]
    typed: list[date]
    four_weeks: tuple[date, float] | None  # since which day, and by how much the smoothed value changed
    a_year: tuple[date, float] | None


def read(athlete: Athlete | int, *, home: tzinfo | None = None) -> Weights:
    """Two queries: the home zone and the weights. ``home``: his home zone, when the caller has it already."""
    if home is None:
        home = days.home_zone_of(athlete)
    chosen: dict[date, float] = {}
    typed: list[date] = []
    rows = BodyMeasurement.objects.of(athlete).order_by("measured_at", "source_id", "day").values_list(
        "day", "measured_at", "kilograms")
    for day, _, kilograms in rows:
        if day is not None:
            typed.append(day)
            chosen[day] = float(kilograms)
    said = set(typed)
    for _, measured_at, kilograms in rows:
        if measured_at is not None:
            day = local_day(measured_at, None, home)
            if day not in said:
                chosen.setdefault(day, float(kilograms))
    ordered = sorted(chosen)
    values = [chosen[day] for day in ordered]
    smoothed = engine.smoothed(ordered, values)
    return Weights(today=clock.today_in(home), days=ordered, kilograms=values, smoothed=smoothed,
                   line_starts=engine.line_starts(ordered), typed=sorted(typed),
                   four_weeks=engine.change(ordered, smoothed, engine.FOUR_WEEKS),
                   a_year=engine.change(ordered, smoothed, engine.A_YEAR))
