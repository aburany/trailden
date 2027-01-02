"""The scale's weights, the mat's nights and what he types in on the page "Health" as they are stored: sealed
(``trailden_connectors.sealing`` says how), with the server's key.

**The key** is ``TRAILDEN_ENCRYPTION_KEY``, made once by ``ops/bootstrap.sh`` and kept beside the app's other
secrets: in no dump, no log and no report. Without it nothing of these is stored, fetched or read, and
everything else goes on.

**Losing it.** The weights and the nights come again: he connects Withings again. **What he typed in on the
page "Health" is lost for good**, and he has to type it again. So he keeps a copy of the key
(``ops/README.md``, "Keep a copy of the key").

**In the clear** are only the weights he typed in, and what the rows are matched and cut out by
(``ScaleWeight``, ``MatNight``, ``HealthEntry``).

``move_clear`` takes the scale's weights an older release left in ``BodyMeasurement`` (up to v0.7.0 they
were stored there) and seals them. The migration runs it, and so does the worker every five minutes: for a
migration that found no key, and for a time in which the older release ran on this database.
"""

from __future__ import annotations

import logging
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import DatabaseError, connection, transaction

from trailden_connectors.sealing import CannotOpen, NoKey, Place, Sealer
from trailden_connectors.withings import MAX_KG, MIN_KG, Night
from trailden_engine.sleep import Measured
from trailden_web import clock
from trailden_web.training import models
from trailden_web.training.codes import HealthKind, WeightSource

LOGGER = logging.getLogger("trailden_web.training")

BATCH = 1000
# Emptying the old table's file waits at most this long for whoever reads it (a dump, say).
LOCK_TIMEOUT = "5s"


def sealer() -> Sealer | None:
    """None: there is no key."""
    key = settings.TRAILDEN_ENCRYPTION_KEY
    try:
        return Sealer(key) if key else None
    except NoKey:
        return None


def _place(athlete_id: int, number: int) -> Place:
    return "training_scaleweight", athlete_id, number


def seal_weight(with_: Sealer, athlete_id: int, number: int, kilograms: Decimal) -> bytes:
    """Whole grams in four bytes, so every sealed weight is as long as the next."""
    return with_.seal(_place(athlete_id, number), int(kilograms * 1000).to_bytes(4, "big"))


def open_weight(with_: Sealer, athlete_id: int, number: int, sealed: bytes) -> Decimal:
    kilograms = Decimal(int.from_bytes(with_.open(_place(athlete_id, number), sealed), "big")
                        ).scaleb(-3)
    if not MIN_KG <= kilograms <= MAX_KG:
        raise CannotOpen
    return kilograms


# A night: how it is laid out, its start, end and last change (seconds since 1970), its numbers in tenths (-1:
# not measured), and the zone's name. Every one is as long as the next. **The order is what is stored**: a
# number added later needs a layout of its own.
_LAYOUT = 1
_NUMBERS = ("asleep_s", "in_bed_s", "light_s", "deep_s", "rem_s", "awake_s", "wake_ups", "got_up",
            "to_sleep_s", "heart_rate", "lowest_heart_rate", "breathing", "snoring_s", "hrv_start", "hrv_end")
_WHOLE = frozenset(name for name in _NUMBERS if name.endswith(("_s", "_ups", "_up")))
_NIGHT = struct.Struct(f">B3q{len(_NUMBERS)}i40s")


def _night_place(athlete_id: int, number: int) -> Place:
    return "training_matnight", athlete_id, number


def seal_night(with_: Sealer, athlete_id: int, night: Night) -> bytes:
    numbers = [getattr(night.measured, name) for name in _NUMBERS]
    return with_.seal(_night_place(athlete_id, night.number), _NIGHT.pack(
        _LAYOUT, int(night.start.timestamp()), int(night.end.timestamp()), night.changed,
        *(-1 if value is None else round(value * 10) for value in numbers),
        (night.zone or "").encode("ascii")))


def open_night(with_: Sealer, athlete_id: int, number: int, sealed: bytes) -> Night:
    plain = with_.open(_night_place(athlete_id, number), sealed)
    if len(plain) != _NIGHT.size or plain[0] != _LAYOUT:
        raise CannotOpen  # a later release's: this one can't read it
    _, start, end, changed, *tenths, zone = _NIGHT.unpack(plain)
    numbers: dict[str, Any] = {name: None if value < 0 else value // 10 if name in _WHOLE else value / 10
                               for name, value in zip(_NUMBERS, tenths, strict=True)}
    return Night(number, datetime.fromtimestamp(start, UTC), datetime.fromtimestamp(end, UTC),
                 zone.rstrip(b"\0").decode("ascii") or None, changed, Measured(**numbers))


def _health_place(athlete_id: int, kind: HealthKind, day: date, number: int) -> Place:
    return "training_healthentry", athlete_id, kind.value, day.isoformat(), number


def seal_health(with_: Sealer, athlete_id: int, kind: HealthKind, day: date, number: int,
                plain: bytes) -> bytes:
    """``plain``: as ``health_values`` lays it out, every one of a kind as long as the next."""
    return with_.seal(_health_place(athlete_id, kind, day, number), plain)


def open_health(with_: Sealer, athlete_id: int, kind: HealthKind, day: date, number: int, sealed: bytes
                ) -> bytes:
    return with_.open(_health_place(athlete_id, kind, day, number), sealed)


# --- what an older release left in the clear ---------------------------------------------------------------


@dataclass(frozen=True)
class Tables:
    """The three it touches. A migration has its own idea of them."""

    body: Any = models.BodyMeasurement
    scale: Any = models.ScaleWeight
    link: Any = models.WithingsLink


NOW = Tables()


def athletes_in_the_clear(tables: Tables = NOW) -> list[int]:
    return list(tables.body.objects.filter(source=WeightSource.WITHINGS.value).order_by("athlete_id")
                .values_list("athlete_id", flat=True).distinct())


def move_clear(with_: Sealer, athlete_id: int, tables: Tables = NOW) -> int:
    """Seal the athlete's, and delete the clear ones. How many. The clear one wins over a sealed one of the
    same entry: only an older release writes them, so it was written later."""
    scale = tables.scale
    now = clock.now()
    with transaction.atomic():
        # As a fetch and a disconnect do: one after the other.
        tables.link.objects.filter(athlete_id=athlete_id).select_for_update().first()
        clear = tables.body.objects.filter(athlete_id=athlete_id, source=WeightSource.WITHINGS.value)
        found = list(clear.select_for_update())
        tables.scale.objects.filter(athlete_id=athlete_id).bulk_create(
            [scale(athlete_id=athlete_id, source_id=row.source_id, measured_at=row.measured_at,
                   sealed=seal_weight(with_, athlete_id, row.source_id, row.kilograms),
                   missing_since=row.missing_since, created_at=row.created_at, updated_at=now)
             for row in found],
            batch_size=BATCH, update_conflicts=True, unique_fields=["athlete", "source_id"],
            update_fields=["measured_at", "sealed", "missing_since", "updated_at"])
        clear.filter(pk__in=[row.pk for row in found]).delete()
    return len(found)


def move_all_clear(athletes: Sequence[int] | None = None) -> None:
    """The worker's look (None: everybody's), and before a fetch, that athlete's."""
    with_ = sealer()
    if with_ is None:
        return
    moved = sum([move_clear(with_, athlete_id)
                 for athlete_id in (athletes_in_the_clear() if athletes is None else athletes)])
    if moved:
        LOGGER.info("weights an older release stored in the clear were sealed")
        wipe_the_old_table()


def wipe_the_old_table() -> None:
    """Deleted rows stay in a table's file until it is written anew, and samples of them in the server's own
    statistics (of a table that is empty now, for good). Neither is in a dump. Not in a transaction.

    One try is not enough: it may be stopped or locked out, and it keeps what an older snapshot can still
    see. So a fetch of the whole history (once a week) does it again. The table is tiny."""
    if connection.in_atomic_block:
        return
    table = "training_bodymeasurement"
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('lock_timeout', %s, false)", [LOCK_TIMEOUT])
            try:
                # The same type again changes nothing but the column's statistics: they go.
                cursor.execute(f"ALTER TABLE {table} ALTER COLUMN kilograms TYPE numeric(6, 3)")
                cursor.execute(f"VACUUM (FULL, ANALYZE) {table}")
            finally:
                cursor.execute("RESET lock_timeout")
    except DatabaseError as error:
        LOGGER.warning("the old table of weights could not be written anew: %s", type(error).__name__)
