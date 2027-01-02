"""How often does he do the same route again? In counts only: safe to paste (``trailden-web route_check``, on
the NAS ``ops/manage.sh route_check``). The counts decide whether a page about it is worth building.

The rule is the engine's (``trailden_engine.same_route``): two lines are the same route when nearly all of
each lies near the other, in the same order. It is asked three times, tight, middle and loose: when the three
say much the same, the count doesn't hang on the numbers chosen.

**What counts.** Outdoor workouts with a line on the map, of the sport he gave them (else the file's): runs,
rides, hikes and walks. Not the ones marked "Not training", and no e-bike ride: a page would put times side by
side, and a motor did part of those. What is still under "Other" is counted apart: it can't be the same route
as his rides and hikes until it has its sport.

**It reads only.** The stored lines are read in one transaction that is read-only when it is the outermost one
(on the NAS it always is) and over before the comparing starts. No row is written, no job queued, no lock
taken, no file opened. A line that can't be read is counted, and the others go on.

Never printed or logged: a position, a place, a name, a day, a length, a time, an id. Nor the metres of the
rules: they are the engine's own, and the docs have them.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from django.db import connection, transaction
from django.db.models import BooleanField, Exists, ExpressionWrapper, F, OuterRef, Value
from django.db.models.functions import Coalesce, NullIf

from trailden_engine.display import ActivityRoute as EngineRoute
from trailden_engine.same_route import RULES, SPORTS, RouteShape, routes_done_again, shape_of
from trailden_engine.sports import is_e_bike
from trailden_web.core.models import Athlete
from trailden_web.training import routes
from trailden_web.training.freshness_read import recompute_alive
from trailden_web.training.models import Activity, SourceRecord, is_training

LOGGER = logging.getLogger("trailden_web.training")

TITLE = "TRAILDEN ROUTE CHECK"
NAMES = {"run": "Runs", "ride": "Rides", "walk_hike": "Hikes and walks"}
OTHER = "other"
TIMES = (2, 3, 5, 10)
OFTEN = 3  # "on a route done this many times or more"
DECIDES = 5  # the plan's question: about five routes done so often or more
CHUNK = 100  # lines read from the database at a time


@dataclass
class Found:
    """What the database holds, ready to be compared. The shapes hold positions, and print as counts."""

    shapes: dict[str, list[RouteShape]] = field(default_factory=lambda: {sport: [] for sport in SPORTS})
    other: int = 0  # outdoors, with a line, still under "Other"
    e_bikes: int = 0
    broken: int = 0
    not_training: int = 0
    pending: int = 0  # no line yet, and a recompute waits or runs
    missing: int = 0  # no line, and nothing makes it until the next update
    outdated: int = 0  # a line of another version or another sport than now


def check(athlete: Athlete, write: Callable[[str], None]) -> None:
    """Print the counts, line by line."""
    write(TITLE)
    write("Counts only: no place, no name, no day, no length. Safe to paste.")
    found = read(athlete)
    with_line = sum(len(shapes) for shapes in found.shapes.values())
    write(f'Still under "Other", outdoors and with a line: {found.other}')
    if found.other:
        write("  They are not in the counts below: give them their sport first, then run this again.")
    write(f'Marked "Not training", left out: {found.not_training}')
    write(f"Lines the app still owes: {found.pending} on their way, {found.missing} missing, "
          f"{found.outdated} out of date")
    if found.broken:
        write(f"Lines that could not be read: {found.broken}")
    write(f"Runs, rides, hikes and walks with a line: {with_line}. Comparing them can take a few minutes.")
    often: Counter[tuple[str, bool]] = Counter()
    for sport in SPORTS:
        shapes = found.shapes[sport]
        write("")
        write(f"{NAMES[sport]}: {len(shapes)} with a line, "
              f"{sum(not shape.comparable for shape in shapes)} of them too small to compare"
              + (f"; e-bike rides, left out: {found.e_bikes}" if sport == "ride" else ""))
        write(line("routes done at least", [f"{times} times" for times in TIMES],
                   f"workouts on those done {OFTEN} times or more"))
        for rule in RULES:
            for anywhere in (False, True):
                done = [len(route) for route in routes_done_again(shapes, rule, anywhere=anywhere)]
                often[rule.name, anywhere] += sum(times >= DECIDES for times in done)
                write(line(rule.name + (", loops joined" if anywhere else ""),
                           [sum(n >= times for n in done) for times in TIMES],
                           sum(n for n in done if n >= OFTEN)))
    write("")
    write(f"All sports, routes done {DECIDES} times or more:")
    for anywhere, name in ((False, "as they are"), (True, "loops joined")):
        write(f"  {name}: " + ", ".join(f"{rule.name} {often[rule.name, anywhere]}" for rule in RULES))
    write('("Loops joined": a loop begun at another place on it is the same route too.)')


def line(name: str, cells: Sequence[object], last: object) -> str:
    return f"  {name:<22}" + "".join(f"{cell!s:>10}" for cell in cells) + f"   | {last}"


def read(athlete: Athlete) -> Found:
    """Everything the check needs, in one transaction; a line's JSON is dropped once its shape is made."""
    found = Found()
    with transaction.atomic():
        if len(connection.savepoint_ids) == 0:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
        mine = Activity.objects.of(athlete)
        found.not_training = mine.filter(edit__not_training=True).count()
        counted = mine.filter(is_training())
        without = counted.filter(has_file=True, route__isnull=True).count()
        if recompute_alive(athlete.pk).exists():
            found.pending = without
        else:
            found.missing = without
        found.outdated = counted.filter(routes.outdated_route()).count()
        on_the_list = SourceRecord.objects.of(athlete).filter(raw_file__source__activity=OuterRef("pk"),
                                                              e_bike=True)
        rows = (counted.filter(route__indoor=False, route__detail__isnull=False)
                .annotate(used_family=Coalesce(NullIf(F("edit__sport_override"), Value("")), F("family")),
                          e_bike=ExpressionWrapper(Exists(on_the_list), output_field=BooleanField()))
                .filter(used_family__in=(*SPORTS, OTHER)).order_by("start_time", "id")
                .values_list("used_family", "e_bike", "sport", "sub_sport",
                             *(f"route__{name}" for name in routes.COLUMNS)))
        for family, listed, sport, sub_sport, *stored in rows.iterator(chunk_size=CHUNK):
            try:
                shape = shape_of(EngineRoute.from_dict(
                    routes.route_dict(dict(zip(routes.COLUMNS, stored, strict=True)))))
            except Exception as exc:  # noqa: BLE001 (one line stops no other: its class name is all that is kept)
                LOGGER.error("route_check: a line was not read (cause %s)", type(exc).__name__)
                found.broken += 1
                continue
            if shape is None:  # a car or a lift, and nothing else
                continue
            if family == OTHER:
                found.other += 1
            elif family == "ride" and (listed or is_e_bike(sport, sub_sport)):
                found.e_bikes += 1
            else:
                found.shapes[family].append(shape)
    return found


__all__ = ["check"]
