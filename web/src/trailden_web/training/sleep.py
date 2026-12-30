"""His sleep: the nights of the Withings mat, how they are stored, and what the pages read.

**Stored** is every time in bed as Withings lists it, encrypted (``sealing``); in the clear only its id and
the date (UTC) it ended on. What makes a night, which day it belongs to, what a nap is and what is usual for
him is worked out when it is read, by ``trailden_engine.sleep`` alone. So a rule can change without fetching
again.

**The clock** is that of the zone Withings gives with the entry; without one, or with one that doesn't exist,
his home zone's.

One that can't be opened is left out and counted (``unreadable``): the pages say so, and the next good fetch
writes it again. ``keep`` and ``compare`` are the fetch's (``withings_nights``). Nothing here is ever logged.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, date, timedelta, tzinfo

from django.db import transaction

from trailden_connectors.sealing import CannotOpen, NoKey, Sealer
from trailden_connectors.withings import Night
from trailden_engine import sleep as engine
from trailden_engine.sleep import SleepDay, Stay, Usual
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.training import days, sealing
from trailden_web.training.models import MatNight, WithingsLink
from trailden_web.training.weight import Compared, Kept, settle, the_connection
from trailden_web.training.zones import ZoneRefused, checked_zone

LOGGER = logging.getLogger("trailden_web.training")

# A night that ends on a day of his ends, in UTC, on that day or one beside it.
DAY = timedelta(days=1)


# --- fetched -----------------------------------------------------------------------------------------------


def keep(athlete_id: int, mark: str, nights: Sequence[Night], not_his: Collection[int]) -> Kept:
    """Store what a list says: new ones, corrected ones, and away with those that are from a watch. One that
    is stored but can't be opened counts as new: it is written again. ``NoKey``: nothing is stored."""
    listed = {one.number: one for one in nights}
    now = clock.now()
    with_ = sealing.sealer()
    if with_ is None:
        raise NoKey
    with transaction.atomic():
        the_connection(athlete_id, mark)
        held = {row.source_id: row for row in MatNight.objects.of(athlete_id).filter(
            source_id__in=list(listed))}
        written, new, changed = [], 0, 0
        for number, one in listed.items():
            row = held.get(number)
            stored = None if row is None else _opened(with_, athlete_id, number, row.sealed)
            if stored == one:
                continue
            new, changed = new + (stored is None), changed + (stored is not None)
            written.append(MatNight(
                athlete_id=athlete_id, source_id=number, ended_on=one.end.astimezone(UTC).date(),
                sealed=sealing.seal_night(with_, athlete_id, one), created_at=now, updated_at=now))
        MatNight.objects.of(athlete_id).filter(source_id__in=list(held), missing_since__isnull=False
                                               ).update(missing_since=None)
        MatNight.objects.of(athlete_id).bulk_create(
            written, batch_size=sealing.BATCH, update_conflicts=True, unique_fields=["athlete", "source_id"],
            update_fields=["ended_on", "sealed", "updated_at"])
        removed = 0
        if not_his:
            removed, _ = MatNight.objects.of(athlete_id).filter(
                source_id__in=set(not_his) - set(listed)).delete()
    return Kept(new, changed, removed)


def compare(athlete_id: int, mark: str, listed: Collection[int], first: date | None, last: date | None
            ) -> Compared:
    """After a **complete** list of the nights that ended between two days (None: no limit): what is missing
    from it goes as a weight does (``weight.settle``)."""
    now = clock.now()
    with transaction.atomic():
        the_connection(athlete_id, mark)
        rows = MatNight.objects.of(athlete_id).all()
        if first is not None:
            rows = rows.filter(ended_on__gte=first)
        if last is not None:
            rows = rows.filter(ended_on__lte=last)
        return settle(rows, listed, now)


def forget_other_nights(athlete_id: int) -> bool:
    """Delete the nights that are not of the account the connection's row names: v0.7.2 has disconnected and
    deleted what was Withings', or connected another account, and knows of no nights. False: there were
    none."""
    with transaction.atomic():
        link = WithingsLink.objects.of(athlete_id).select_for_update().first()
        if link is None or (link.nights_account or "") == link.account:
            return False
        gone, _ = MatNight.objects.of(athlete_id).delete()
        WithingsLink.objects.of(athlete_id).filter(pk=link.pk).update(
            nights_account=link.account, nights_until=None, nights_whole_at=None, nights_back_to=None)
    return gone > 0


def forget_strays() -> None:
    """The same for everybody: the worker's look."""
    for athlete_id in MatNight.objects.order_by("athlete_id").values_list("athlete_id", flat=True).distinct():
        if forget_other_nights(athlete_id):
            LOGGER.info("nights of an account that is gone were deleted")


def numbers(athlete_id: int, since: date) -> set[int]:
    """Withings' ids of the nights we have that ended since."""
    return set(MatNight.objects.of(athlete_id).filter(ended_on__gte=since)
               .values_list("source_id", flat=True))


def _opened(with_: Sealer | None, athlete_id: int, number: int, sealed: bytes | memoryview) -> Night | None:
    """None: it can't be opened (another key, no key, changed or moved)."""
    if with_ is None:
        return None
    try:
        return sealing.open_night(with_, athlete_id, number, bytes(sealed))
    except CannotOpen:
        return None


@dataclass(frozen=True)
class Held:
    """What is stored of the mat's, for the fetch and the settings."""

    stored: int = 0
    unreadable: int = 0  # so many of them can't be opened (all, without a key)
    missing: date | None = None  # the end of the oldest that waits for a second list to say that it is gone
    oldest: date | None = None


def of_the_mat(athlete_id: int) -> Held:
    """One query."""
    with_ = sealing.sealer()
    rows = list(MatNight.objects.of(athlete_id).order_by("ended_on").values_list(
        "source_id", "sealed", "ended_on", "missing_since"))
    if not rows:
        return Held()
    return Held(len(rows), sum(_opened(with_, athlete_id, number, sealed) is None
                               for number, sealed, *_ in rows),
                next((ended_on for _, _, ended_on, missing in rows if missing is not None), None), rows[0][2])


# --- read --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Nights:
    """``days``: every day with a sleep, oldest first. ``unreadable``: so many can't be opened, and are in
    nothing here."""

    today: date
    days: list[SleepDay]
    unreadable: int = 0

    @property
    def with_a_night(self) -> list[engine.Sleep]:
        return [one.night for one in self.days if one.night is not None]

    def usual_before(self, day: date) -> dict[str, Usual]:
        return engine.usual(self.with_a_night, day)


def read(athlete: Athlete | int, *, home: tzinfo | None = None, first: date | None = None,
         last: date | None = None) -> Nights:
    """The days from ``first`` to ``last`` (None: all). Two queries: the home zone, unless the caller has it,
    and the nights."""
    if home is None:
        home = days.home_zone_of(athlete)
    athlete_id = athlete if isinstance(athlete, int) else athlete.pk
    rows = MatNight.objects.of(athlete_id).all()
    if first is not None:
        rows = rows.filter(ended_on__gte=first - DAY)
    if last is not None:
        rows = rows.filter(ended_on__lte=last + 2 * DAY)  # and what may be joined with its night
    with_, unread, stays = sealing.sealer(), 0, []
    zones: dict[str | None, tzinfo] = {None: home}
    for number, sealed, missing in rows.values_list("source_id", "sealed", "missing_since"):
        night = _opened(with_, athlete_id, number, sealed)
        if night is None:
            unread += 1
            continue
        zone = zones.get(night.zone)
        if zone is None:
            zone = zones[night.zone] = _zone(night.zone, home)
        stays.append(Stay(night.start.astimezone(zone), night.end.astimezone(zone), night.measured,
                          night.changed, missing is None))
    return Nights(clock.today_in(home), [one for one in engine.by_day(stays) if (
        first is None or one.day >= first) and (last is None or one.day <= last)], unread)


def _zone(name: str | None, home: tzinfo) -> tzinfo:
    try:
        return checked_zone(name)
    except ZoneRefused:
        return home
