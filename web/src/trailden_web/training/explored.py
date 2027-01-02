"""The map's squares each workout's line was in, kept beside that line (``ActivityRoute.squares``). The
maths is the engine's (``trailden_engine.display.explored``); what the pages read is ``explored_read``.

**Written with the line** (``routes.store_route``, ``columns``), so every path that makes a line makes its
squares. **Fresh** (``fresh``): of this engine's grid, made from the line that is in the row now
(``squares_line`` is that line's ``computed_at``), and readable. A release without the columns can write a
new line beside old squares, and a stored value can be damaged: they are then made again, and until then no
reader takes them.

**The workouts stored before** get theirs from their stored lines (``fill``): no file is read and no engine
version bumped, so every other page stays right meanwhile. A job does it (``jobs.fill_squares``), saved by
the recompute of every update and by the look of every hour, in steps: a step works its squares out first,
and holds the athlete's lock only to write them. A line that was written again meanwhile keeps its own
(``computed_at`` must still be the one read). **A line that can't be read** has no squares (None) and is
done, or the job would take it up for ever: the readers say it is missing. The next line written there tries
again.

A square is a position: nothing here logs one, nor a workout: counts and codes only.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from django.db import transaction
from django.db.models import BooleanField, F, Func, Q, QuerySet

from trailden_engine.display import GRID_VERSION, RouteLine, packed, squares_of
from trailden_engine.errors import EngineError
from trailden_web.training import locks
from trailden_web.training.models import ActivityRoute

LOGGER = logging.getLogger("trailden_web.training")

STEP = 50  # lines in one step


def columns(line: RouteLine | None, made_at: datetime) -> dict[str, Any]:
    """The columns of the squares of a row whose detail line is ``line``, written at ``made_at``."""
    try:
        squares: bytes | None = packed(squares_of(line))
    except EngineError as exc:  # it never should: the workout keeps its line
        LOGGER.warning("explored: the squares of a line could not be worked out: %s", exc.code.value)
        squares = None
    return {"squares": squares, "squares_grid": GRID_VERSION, "squares_line": made_at}


class _Readable(Func):
    """Whether the engine's ``unpacked`` takes stored bytes (a test holds the two equal): four bytes a square,
    the last of them below 16, since there are 2 to the 28 squares. 3 ms for ten years of workouts."""

    template = "(encode(%(expressions)s, 'hex') ~ '^(.{6}0.)*$')"
    output_field = BooleanField()


def fresh() -> Q:
    """The rows (a filter on ``ActivityRoute``) whose squares are those of their line. With None for squares:
    the line could not be read."""
    return (Q(squares_grid=GRID_VERSION, squares_line=F("computed_at"))
            & (Q(squares__isnull=True) | Q(_Readable(F("squares")))))


def unfilled(athlete_id: int) -> QuerySet[ActivityRoute]:
    """The athlete's rows whose squares are still to be worked out."""
    return ActivityRoute.objects.of(athlete_id).exclude(fresh())


def _columns_of(stored: Any, made_at: datetime) -> dict[str, Any]:
    try:
        line = None if stored is None else RouteLine.from_dict(stored)
    except EngineError as exc:
        LOGGER.warning("explored: a stored line could not be read: %s", exc.code.value)
        return {**columns(None, made_at), "squares": None}
    return columns(line, made_at)


def fill(athlete_id: int, *, seconds: float | None = None, stop: Callable[[], bool] = lambda: False) -> int:
    """Work out the squares that are still to come, newest workout first, for about ``seconds`` (None: all of
    them) or until ``stop`` says so. Returns how many rows it wrote. Each step takes other rows than the one
    before, whatever becomes of them."""
    until = None if seconds is None else time.monotonic() + seconds
    written = 0
    waiting = list(unfilled(athlete_id).order_by("-activity__start_time", "-pk").values_list("pk", flat=True))
    for first in range(0, len(waiting), STEP):
        step = list(ActivityRoute.objects.of(athlete_id).filter(pk__in=waiting[first:first + STEP])
                    .values_list("pk", "computed_at", "detail"))
        made = [(pk, made_at, _columns_of(detail, made_at)) for pk, made_at, detail in step]
        with transaction.atomic():
            locks.lock_athlete(athlete_id)
            written += sum(ActivityRoute.objects.of(athlete_id).filter(pk=pk, computed_at=made_at)
                           .update(**values) for pk, made_at, values in made)
        if stop() or (until is not None and time.monotonic() >= until):
            break
    if written:
        LOGGER.info("explored: the squares of %s workouts worked out", written)
    return written
