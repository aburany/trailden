"""What he types in on the page "Health" (``health_values`` has the shapes): stored encrypted, one row each.

**A new value never takes the place of an older one**: "a year ago" needs the ones of then (not for the
height: the newest one counts for every day). Of two for the same day the one typed in later counts. The
same value typed in again for the same day is stored once (a Save pressed again because no answer came).

**One that can't be opened** (another key, no key, changed or moved) is there, without its value: it is never
"missing", and never an error. The page says to type it in again. Unlike a weight of Withings' it can't come
back by itself.

Nothing here is ever logged.
"""

from __future__ import annotations

import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from trailden_connectors.sealing import CannotOpen, NoKey, Sealer
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.training import days, sealing
from trailden_web.training.codes import HealthKind
from trailden_web.training.health_values import KIND_OF, Refusal, Value, ValueRefused, pack, unpack
from trailden_web.training.models import HealthEntry
from trailden_web.training.weight import FIRST_DAY


@dataclass(frozen=True, repr=False)
class Entry:
    id: int
    kind: HealthKind
    day: date
    value: Value | None  # None: it can't be opened


def type_in(athlete: Athlete, day: date, value: Value) -> None:
    """``NoKey``: nothing can be stored. ``ValueRefused``: a day that can't be."""
    if not FIRST_DAY <= day <= clock.today_in(days.home_zone_of(athlete)):
        raise ValueRefused(Refusal.DAY, "day")
    with_ = sealing.sealer()
    if with_ is None:
        raise NoKey
    kind = KIND_OF[type(value)]
    same_day = [one for one in entries(athlete) if (one.kind, one.day) == (kind, day)]
    if same_day and same_day[-1].value == value:
        return
    number = secrets.randbits(62)
    HealthEntry.objects.create(
        athlete=athlete, kind=kind.value, day=day, number=number, created_at=clock.now(),
        sealed=sealing.seal_health(with_, athlete.pk, kind, day, number, pack(value)))


def remove(athlete: Athlete, entry_id: int) -> bool:
    """False: he has no such entry."""
    deleted, _ = HealthEntry.objects.of(athlete).filter(pk=entry_id).delete()
    return deleted > 0


def entries(athlete: Athlete | int) -> list[Entry]:
    """All of them, by day, then in the order they were typed in. One query."""
    athlete_id = athlete if isinstance(athlete, int) else athlete.pk
    with_ = sealing.sealer()
    return [Entry(pk, HealthKind(kind), day,
                  _opened(with_, athlete_id, HealthKind(kind), day, number, sealed))
            for pk, kind, day, number, sealed in HealthEntry.objects.of(athlete_id)
            .filter(kind__in=list(HealthKind))  # a later release may know more
            .order_by("day", "id").values_list("id", "kind", "day", "number", "sealed")]


def _opened(with_: Sealer | None, athlete_id: int, kind: HealthKind, day: date, number: int,
            sealed: bytes | memoryview) -> Value | None:
    if with_ is None:
        return None
    try:
        return unpack(kind, sealing.open_health(with_, athlete_id, kind, day, number, bytes(sealed)))
    except CannotOpen:
        return None


def newest(found: Sequence[Entry], kind: HealthKind, day: date) -> Entry | None:
    """The one of ``kind`` measured last, up to ``day``. ``found``: as ``entries`` gives them."""
    return next((one for one in reversed(found) if one.kind is kind and one.day <= day), None)


def height(found: Sequence[Entry]) -> Entry | None:
    """The newest one, for every day, also a year ago: he is grown up, so a later one is a correction."""
    return next((one for one in reversed(found) if one.kind is HealthKind.HEIGHT), None)
