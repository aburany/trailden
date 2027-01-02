"""What the pages read of the explored areas: the map's squares he has been in (``explored``, the engine's
``display.explored``). Plain functions, no views.

- ``explored(athlete, year=None, sport=None)``: for the heatmap page's "Explored": every square of a year,
  or of all years, of one sport or all; how many there are, how many were new that year, the largest block;
  and for each square how many workouts passed, and the first and the newest of them.
- ``new_squares(athlete, activity_id)``: in how many squares a workout was the first. For its page.
- ``ladder(athlete)``: the round numbers of squares reached (``squares_ladder``). For Records and Home.

**What counts**: every outdoor workout with a line that is training (``models.is_training``), whatever its
sport: a virtual ride, an indoor one and one marked "Not training" are in none of it, and its cut stretches
have no squares (the engine).

**Who was first** is worked out here each time, in the order of the start instants (two that start together:
by their id), never stored: an edit, a merge, a deleted workout or "Not training" changes it by itself.
**With a sport, everything is of that sport alone**: a square first reached by ride counts as new for rides,
also when he had walked there before. Measured on ten made-up years (web README, "Explored areas"): fast
enough to need no table of its own.

**Until every line has its squares** (``explored.fill``, after an update) the numbers would be wrong, not
just incomplete: a new workout would seem first in squares that an older one was in. So ``new_squares`` and
``ladder`` say None while a row that counts is still to be filled, or a recompute is making a line
(``_line_coming``). The map shows what there is and says ``pending``. Squares that can't be read count as
still to be filled. A line that isn't there and that nothing makes now, or that can't be read (``missing``),
doesn't hold them up: it may stay so.

**Squares are positions**: results print as counts, nothing here logs, and no error names a value.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, tzinfo

import numpy as np
from django.db.models import Aggregate, BinaryField, Count, Exists, Q, QuerySet

from trailden_engine.days import local_day
from trailden_engine.display import (
    SQUARE_BYTES,
    SquareArray,
    Visits,
    columns_and_rows,
    largest_block,
    unpacked,
    visits_of,
)
from trailden_engine.load.codes import FAMILIES
from trailden_engine.records.milestones import SQUARE_GOALS, MilestoneLadder, squares_ladder
from trailden_web.core.models import Athlete
from trailden_web.training import days
from trailden_web.training import explored as stored
from trailden_web.training.freshness_read import recompute_alive
from trailden_web.training.models import Activity, ActivityRoute, is_training, with_file

# The most squares one answer holds (about 0.6 MB): the newest visited are kept. The numbers are of them all.
SQUARES_MAX = 20_000


def _athlete_id(athlete: Athlete | int) -> int:
    athlete_id = athlete.pk if isinstance(athlete, Athlete) else athlete
    if type(athlete_id) is not int:
        raise TypeError("an athlete, or the id of one")
    return athlete_id


def _counted(athlete_id: int) -> QuerySet[ActivityRoute]:
    """The lines whose squares count (the module's text)."""
    return ActivityRoute.objects.of(athlete_id).filter(is_training("activity__"), indoor=False,
                                                       south__isnull=False)


@dataclass(frozen=True, repr=False, eq=False)
class _Workout:
    activity_id: int
    family: str
    start: datetime
    offset: int | None
    squares: SquareArray

    def __repr__(self) -> str:
        return "_Workout()"


def _workouts(athlete_id: int) -> tuple[list[_Workout], bool, bool]:
    """Every workout that counts, in the order of time, with its squares; whether some are still to get
    theirs (left out here); and whether the line of some can't be read (here without squares)."""
    rows = list(_counted(athlete_id).annotate(there=stored.fresh())
                .order_by("activity__start_time", "activity_id")
                .values_list("activity_id", "family", "activity__start_time", "activity__utc_offset_min",
                             "squares", "there"))
    there = [row for row in rows if row[-1]]
    each = _squares_each([row[4] for row in there])
    return ([_Workout(*row[:4], squares) for row, squares in zip(there, each, strict=True)],
            len(there) < len(rows), any(row[4] is None for row in there))


def _squares_each(stored_squares: list[bytes | memoryview | None]) -> list[SquareArray]:
    """The stored squares of many workouts, read in one go: a call each would be half of the time."""
    packed = [bytes(one or b"") for one in stored_squares]
    every = unpacked(b"".join(packed))
    ends = np.cumsum([len(one) // SQUARE_BYTES for one in packed], dtype=np.int64).tolist()
    return [every[start:end] for start, end in zip([0, *ends], ends, strict=False)]


def _without_line(athlete_id: int) -> Exists:
    """Whether a workout has no line yet."""
    return Exists(Activity.objects.of(athlete_id).filter(with_file(), route__isnull=True))


def _line_coming(athlete_id: int) -> Q:
    """Whether a workout has no line yet and a recompute is on its way to it. Asked beside the rows of another
    query: the database works it out once."""
    return Q(_without_line(athlete_id)) & Q(Exists(recompute_alive(athlete_id)))


def _lines_to_come(athlete_id: int) -> tuple[bool, bool]:
    """Whether a workout has no line yet with a recompute on its way (``pending``), or with none (``missing``:
    the next update's)."""
    found = Athlete.objects.filter(pk=athlete_id).values_list(
        _without_line(athlete_id), Exists(recompute_alive(athlete_id))).first()
    without, recomputing = (bool(flag) for flag in found) if found is not None else (False, False)
    return without and recomputing, without and not recomputing


# ------------------------------------------------------------------ the map


@dataclass(frozen=True, repr=False, eq=False)
class Squares:
    """The squares he was in, as columns of equal length, one value a square: thousands of objects would take
    longer to make than everything else here. ``column`` and ``row`` are the web map's at zoom 14."""

    column: list[int]
    row: list[int]
    workouts: list[int]  # how many passed, in all years
    in_year: list[int]  # and in the year asked for (the same number without one)
    first: list[int]  # the first visit ever, and
    newest: list[int]  # the newest: their places in ``Explored.visits``

    def __len__(self) -> int:
        return len(self.column)

    def __repr__(self) -> str:  # never where they are
        return f"Squares({len(self)})"


@dataclass(frozen=True, repr=False, eq=False)
class Visit:
    activity_id: int
    day: date  # its local day

    def __repr__(self) -> str:
        return "Visit()"


@dataclass(frozen=True, repr=False, eq=False)
class Explored:
    squares: Squares  # at most ``SQUARES_MAX``
    visits: tuple[Visit, ...]  # the workouts the squares name, in the order of time
    total: int  # the squares of the year (or of all years), also those left out above
    new: int | None  # of them, those no workout before that year was in; None: all years
    block: int  # the side of the largest block of them
    sports: tuple[str, ...]  # the families that have squares in the year, whatever sport was asked for
    pending: bool  # some workouts are not in it yet: a job makes their squares, or their line
    missing: bool  # some are not in it: no line, and nothing makes it now, or one that can't be read

    def __repr__(self) -> str:
        return f"Explored(squares={self.total}, pending={self.pending!r}, missing={self.missing!r})"


def explored(athlete: Athlete | int, *, year: int | None = None, sport: str | None = None) -> Explored:
    """The squares of ``year`` (local days; None: all years), by ``sport`` (a family; None: all). Three
    queries, whatever the history."""
    athlete_id = _athlete_id(athlete)
    if sport is not None and sport not in FAMILIES:
        raise ValueError("not a sport family")
    home = days.home_zone_of(athlete_id)
    every, unfilled, unreadable = _workouts(athlete_id)
    pending, missing = _lines_to_come(athlete_id)

    def asked(one: _Workout) -> bool:
        return year is None or local_day(one.start, one.offset, home).year == year

    with_squares = {one.family for one in every if one.squares.shape[0] and asked(one)}
    own = [one for one in every if sport is None or one.family == sport]
    in_year = np.array([asked(one) for one in own], dtype=bool)
    ever = visits_of([one.squares for one in own])
    shown = ever if year is None else visits_of(
        [one.squares for one, there in zip(own, in_year.tolist(), strict=True) if there])
    squares, named = _squares(ever, shown)
    return Explored(
        squares=squares,
        visits=tuple(Visit(own[i].activity_id, local_day(own[i].start, own[i].offset, home)) for i in named),
        total=len(shown), new=None if year is None else int(in_year[ever.first].sum()),
        block=largest_block(shown.squares), sports=tuple(f for f in FAMILIES if f in with_squares),
        pending=pending or unfilled, missing=missing or unreadable)


def _squares(ever: Visits, shown: Visits) -> tuple[Squares, list[int]]:
    """The squares ``shown`` with what ``ever`` knows of them (every one of them is in it), and which workouts
    they name."""
    kept = np.arange(len(shown))
    if len(shown) > SQUARES_MAX:
        kept = np.sort(np.argsort(-shown.newest, kind="stable")[:SQUARES_MAX])
    at = np.searchsorted(ever.squares, shown.squares[kept])
    column, row = columns_and_rows(shown.squares[kept])
    first, newest = ever.first[at], ever.newest[at]
    named = np.unique(np.concatenate((first, newest)))
    return Squares(column.tolist(), row.tolist(), ever.passes[at].tolist(), shown.passes[kept].tolist(),
                   np.searchsorted(named, first).tolist(), np.searchsorted(named, newest).tolist()
                   ), named.tolist()


# ------------------------------------------------------------------ a workout's page, Records and Home


class _Joined(Aggregate):
    """All the squares of the rows in one value: cheaper than a row each."""

    function = "string_agg"
    template = "%(function)s(%(expressions)s, ''::bytea)"
    output_field = BinaryField()


def new_squares(athlete: Athlete | int, activity_id: int) -> int | None:
    """In how many squares the workout was the first of all his workouts. None: not known yet (the module's
    text), its line can't be read, or it is none that counts. Two queries at most."""
    athlete_id = _athlete_id(athlete)
    if type(activity_id) is not int:
        raise TypeError("the id of an activity")
    counted = _counted(athlete_id)
    own = (counted.annotate(there=stored.fresh(), coming=_line_coming(athlete_id))
           .filter(activity_id=activity_id)
           .values_list("squares", "there", "activity__start_time", "coming").first())
    if own is None or own[0] is None or not own[1] or own[3]:
        return None
    before = counted.filter(Q(activity__start_time__lt=own[2])
                            | Q(activity__start_time=own[2], activity_id__lt=activity_id))
    found = before.aggregate(joined=_Joined("squares"), rows=Count("pk"),
                             there=Count("pk", filter=stored.fresh()))
    if found["rows"] != found["there"]:
        return None
    mine = unpacked(bytes(own[0]))
    return int((~np.isin(mine, unpacked(bytes(found["joined"] or b"")))).sum())


def ladder(athlete: Athlete | int, *, home: tzinfo | None = None) -> MilestoneLadder | None:
    """The round numbers of squares he has reached, of all sports together, each with the workout that was the
    first in the last one. None: not known yet (the module's text). Three queries at most; one fewer when the
    caller has his home zone; one below the lowest step."""
    athlete_id = _athlete_id(athlete)
    rows = list(_counted(athlete_id).annotate(there=stored.fresh(), coming=_line_coming(athlete_id))
                .order_by("activity__start_time", "activity_id")
                .values_list("activity_id", "squares", "there", "coming"))
    if not all(there and not coming for _, _, there, coming in rows):
        return None
    found = visits_of(_squares_each([squares for _, squares, _, _ in rows]))
    sums = np.cumsum(np.bincount(found.first, minlength=len(rows)))  # after each workout
    if len(found) < SQUARE_GOALS[0]:
        return squares_ladder([])
    # Only these workouts are asked for their day: those that reached a step, and the last one.
    at = sorted({*np.searchsorted(sums, [goal for goal in SQUARE_GOALS if goal <= len(found)]).tolist(),
                 len(rows) - 1})
    zone = days.home_zone_of(athlete_id) if home is None else home
    day = {pk: local_day(start, offset, zone) for pk, start, offset in
           Activity.objects.of(athlete_id).filter(pk__in=[rows[i][0] for i in at])
           .values_list("pk", "start_time", "utc_offset_min")}
    if len(day) < len(at):  # one was deleted this moment: the next answer knows
        return None
    more = np.diff(sums[at], prepend=0).tolist()
    return squares_ladder([(count, day[rows[i][0]], rows[i][0]) for i, count in zip(at, more, strict=True)])
