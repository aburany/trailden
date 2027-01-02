"""The nights with his ResMed machine, as they are stored (``MachineNight``): putting a card's nights in, and
reading them.

**A card brings what it knows, and never takes anything away** (``decide``). The machine writes a night to the
card while it goes on, and he copies the card when he likes, also an older copy after a newer one:

- a night the app hasn't got is new;
- one it has is replaced only when the card knows at least as much of it in every way and more in one: use,
  each kind of event, the machine's own numbers, being whole;
- or when the stored one isn't whole and the card's is (``_mends``);
- or when both know the same, and the stored one's recordings lie over each other and the card's don't: its
  times were read wrong then (``resmed``: a clock that was not put forward yet);
- else it stays as it is, also when both know the same: then not a byte is written;
- a night that is no longer on the card stays.

Nothing here logs, and no error text of ours holds a day or a value.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from django.db import transaction
from django.utils import timezone

from trailden_engine.readers.resmed import COUNTED_KINDS, CardNight, EventKind, overlap
from trailden_web.core.models import Athlete
from trailden_web.training import locks
from trailden_web.training.models import MachineNight, mask_on_s

VALUES = ("began_at", "use_s", "counted", "whole", "machine_use_min", "machine_per_hour", "leak_median",
          "leak_95", "uses", "events")
_AT_ONCE = 200
_A_RECORD_OR_TWO_S = 120


@dataclass(repr=False)
class Decision:
    """What a card's nights would do. Its rows are ready to be written."""

    new: list[MachineNight] = field(default_factory=list)
    replaced: list[MachineNight] = field(default_factory=list)  # the stored rows, with the card's values
    same: int = 0
    card_knows_less: int = 0
    each_knows_something: int = 0  # the card more of one thing, the app of another: it stays as it is
    not_on_the_card: int = 0


@dataclass(frozen=True, repr=False)
class Short:
    day: date
    mask_s: int  # ``MachineNight.mask_s``
    per_hour: float | None  # None: the night isn't whole


def row_of(athlete: Athlete, night: CardNight) -> MachineNight:
    machine = night.machine
    events: dict[str, list[list[int]]] = {}
    for event in night.events:
        events.setdefault(event.kind.value, []).append([event.at_s, event.length_s])
    return MachineNight(
        athlete=athlete, day=night.day, began_at=night.began_at, use_s=night.use_s,
        counted=night.count(COUNTED_KINDS), whole=night.whole,
        machine_use_min=None if machine is None else machine.use_min,
        machine_per_hour=None if machine is None else machine.events_per_hour,
        leak_median=None if machine is None else machine.leak_median,
        leak_95=None if machine is None else machine.leak_95,
        uses=[[use.start_s, use.length_s] for use in night.uses], events=events)


def _known(row: MachineNight) -> tuple[int, ...]:
    """How much a row knows of its night: more is more, place by place."""
    return (row.use_s, int(row.whole), -1 if row.machine_use_min is None else row.machine_use_min,
            *(int(number is not None) for number in (row.machine_per_hour, row.leak_median, row.leak_95)),
            *(len(row.events.get(kind.value, ())) for kind in EventKind))


def _mends(old: MachineNight, row: MachineNight) -> bool:
    """A whole night for a damaged one, about as long: a damaged file may have looked a record or two longer
    than it was, or held an event that was none. Not a whole copy from earlier in the night."""
    return (row.whole and not old.whole and row.use_s >= old.use_s - _A_RECORD_OR_TWO_S
            and (row.machine_use_min or 0) >= (old.machine_use_min or 0))


def _untangles(old: MachineNight, row: MachineNight) -> bool:
    """Recordings that lay over each other no longer do."""
    was, now = (overlap((start, length) for start, length in one.uses) for one in (old, row))
    return was and not now


def decide(athlete: Athlete, nights: Sequence[CardNight]) -> Decision:
    """What the card's nights would do to the stored ones. Two queries; writes nothing."""
    out = Decision()
    stored = {row.day: row for row in MachineNight.objects.of(athlete).filter(
        day__in=[night.day for night in nights])}
    out.not_on_the_card = MachineNight.objects.of(athlete).count() - len(stored)
    for night in nights:
        row, old = row_of(athlete, night), stored.get(night.day)
        if old is None:
            out.new.append(row)
            continue
        pairs = list(zip(_known(old), _known(row), strict=True))
        more, less = any(b > a for a, b in pairs), any(b < a for a, b in pairs)
        if (more and not less) or _mends(old, row) or (not less and _untangles(old, row)):
            for name in VALUES:
                setattr(old, name, getattr(row, name))
            old.updated_at = timezone.now()
            out.replaced.append(old)
        elif more:
            out.each_knows_something += 1
        elif less:
            out.card_knows_less += 1
        else:
            out.same += 1
    return out


def store(athlete: Athlete, nights: Sequence[CardNight]) -> Decision:
    """Put the card's nights in: all of them, or on any failure none."""
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        decision = decide(athlete, nights)
        MachineNight.objects.of(athlete).bulk_create(decision.new, batch_size=_AT_ONCE)
        MachineNight.objects.of(athlete).bulk_update(decision.replaced, [*VALUES, "updated_at"],
                                                     batch_size=_AT_ONCE)
    return decision


def between(athlete: Athlete, first: date, last: date) -> list[MachineNight]:
    """The nights of the days ``first`` to ``last``, by day, in one query. Without their events (``counted``
    has how many count): asking a row for them would ask the database again."""
    return list(MachineNight.objects.of(athlete).filter(day__gte=first, day__lte=last).defer("events")
                .order_by("day"))


def whole_between(athlete: Athlete, first: date, last: date) -> list[MachineNight]:
    """The same with their events, for what is usual by kind: for some months, not for years."""
    return list(MachineNight.objects.of(athlete).filter(day__gte=first, day__lte=last).order_by("day"))


def in_short(athlete: Athlete) -> list[Short]:
    """Every night, by day, in a few numbers. One query."""
    return [Short(day, mask_on_s(use_s, whole, own), counted * 3600 / use_s if whole else None)
            for day, use_s, counted, whole, own in MachineNight.objects.of(athlete).order_by("day")
            .values_list("day", "use_s", "counted", "whole", "machine_use_min")]


def night_of(athlete: Athlete, day: date) -> MachineNight | None:
    """One night, whole."""
    return MachineNight.objects.of(athlete).filter(day=day).first()
