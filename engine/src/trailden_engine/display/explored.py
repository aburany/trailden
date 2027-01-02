"""Explored areas: the map cut into squares, and every square a workout's line was in.

**The squares** are the web map's own grid at zoom 14 (``GRID_ZOOM``): 16,384 columns round the Earth, counted
from -180 degrees eastwards, and as many rows, counted from the north. A square is 2.4 km wide at the equator
and 1.7 km at 47 degrees north: **smaller further north**, always as wide as high.

**Which squares a line was in** (``squares_along``):

- It is walked through the grid from point to point, straight on the map, as the map draws it. So a square
  that is only crossed between two points counts, and so does one with a single point in it.
- **An edge** belongs to the square east or south of it: a point on it, or a line along it, is in that one
  only.
- **A corner** that the line only goes through adds neither of the two squares beside it.
- **The date line:** longitudes run on past 180 degrees along a workout; the column is taken round the circle.
- **Near the poles** (past 85.05 degrees) the web map has no grid: no square, never an error.

Of a route, only the training segments (``squares_of``): never a cut one (a car, a lift), and never across a
gap, since a gap is where one segment ends and the next begins.

**Largest block** (``largest_block``): the side of the biggest square area with every small square visited,
7 for 7 x 7. None: 0. A block across the date line is not looked for: it is counted as the two parts it has
on the map.

**Who was first** (``visits_of``) is worked out from all workouts' squares in the order of time, each time
it is asked: never kept as a fact of a workout, so an edit, a merge or a deleted workout changes it by
itself.

**A square is a position.** Nothing here prints one, and every failure leaves with a fixed code.

``GRID_VERSION`` is stored beside the squares. It is not the engine's version: another rule here means the
squares are worked out again from the stored lines, and no file is read.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from trailden_engine.display.route import KIND_ROUTE, RouteLine
from trailden_engine.errors import Stage
from trailden_engine.load.serial import expect, guard
from trailden_engine.model import FloatArray

GRID_ZOOM = 14
GRID_SIDE = 1 << GRID_ZOOM  # columns, and rows
GRID_VERSION = "z14-1"

# A square as one number: its column, then its row. Four bytes, sorted, each once: what is stored.
SquareArray = npt.NDArray[np.int64]
_STORED = np.dtype("<u4")
SQUARE_BYTES = _STORED.itemsize
_TOO_FAR_NORTH = 89.9  # the projection has no end at a pole; here it is far outside the grid already
_MAX_LON = 1e6  # a line goes round the Earth a few times at most
_MIN_PART = 1e-9  # of a piece: two edges crossed at once (a corner) differ by rounding only

NOTHING: SquareArray = np.zeros(0, dtype=np.int64)
NOTHING.flags.writeable = False


def _on_grid(lat: FloatArray, lon: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Places as columns and rows with their fractions (the web map's projection). Columns are not brought
    back into one turn."""
    phi = np.radians(np.clip(lat, -_TOO_FAR_NORTH, _TOO_FAR_NORTH))
    x: FloatArray = (lon + 180.0) / 360.0 * GRID_SIDE
    y: FloatArray = (1.0 - np.arcsinh(np.tan(phi)) / np.pi) / 2.0 * GRID_SIDE
    return x, y


def _crossed(x0: float, y0: float, x1: float, y1: float) -> tuple[FloatArray, FloatArray]:
    """A point inside each square that the piece goes through between its two ends."""
    at = [np.array([0.0, 1.0])]
    for start, end in ((x0, x1), (y0, y1)):
        low, high = min(start, end), max(start, end)
        edges = np.arange(np.floor(low) + 1.0, np.ceil(high))
        if edges.shape[0]:
            at.append((edges - start) / (end - start))
    along = np.sort(np.concatenate(at))
    middle = ((along[1:] + along[:-1]) / 2.0)[np.diff(along) > _MIN_PART]
    return x0 + middle * (x1 - x0), y0 + middle * (y1 - y0)


def _codes(x: FloatArray, y: FloatArray) -> SquareArray:
    """The squares these places are in, as numbers; a place off the grid has none."""
    row = np.floor(y)
    there = (row >= 0) & (row < GRID_SIDE)
    column = np.floor(x[there]).astype(np.int64) % GRID_SIDE
    found: SquareArray = column * GRID_SIDE + row[there].astype(np.int64)
    return found


@guard(Stage.ROUTE)
def squares_along(lat: FloatArray | Sequence[float], lon: FloatArray | Sequence[float]) -> SquareArray:
    """The squares of one unbroken line (the module text), sorted, each once. One point is enough."""
    lats, lons = np.asarray(lat, dtype=np.float64), np.asarray(lon, dtype=np.float64)
    expect(lats.ndim == 1 and lats.shape == lons.shape and bool(np.all(np.abs(lats) <= 90.0))
           and bool(np.all(np.abs(lons) <= _MAX_LON)), Stage.ROUTE)
    x, y = _on_grid(lats, lons)
    found = [_codes(x, y)]
    column, row = np.floor(x), np.floor(y)
    # Most pieces stay in one square: only the others are walked.
    for i in np.flatnonzero((np.diff(column) != 0) | (np.diff(row) != 0)).tolist():
        found.append(_codes(*_crossed(float(x[i]), float(y[i]), float(x[i + 1]), float(y[i + 1]))))
    return np.unique(np.concatenate(found))


@guard(Stage.ROUTE)
def squares_of(line: RouteLine | None) -> SquareArray:
    """The squares of a route's line (its detail line): its training segments only. No line: none."""
    parts = [squares_along(segment.lat, segment.lon)
             for segment in (line.segments if line is not None else ()) if segment.kind == KIND_ROUTE]
    return np.unique(np.concatenate(parts)) if parts else NOTHING


def packed(squares: SquareArray) -> bytes:
    """The squares as they are stored: four bytes each."""
    return squares.astype(_STORED).tobytes()


@guard(Stage.ROUTE)
def unpacked(stored: bytes) -> SquareArray:
    """``packed`` back. Stored bytes that can't be squares are refused."""
    expect(len(stored) % SQUARE_BYTES == 0, Stage.ROUTE)
    found: SquareArray = np.frombuffer(stored, dtype=_STORED).astype(np.int64)
    expect(bool(np.all(found < GRID_SIDE * GRID_SIDE)), Stage.ROUTE)
    return found


def columns_and_rows(squares: SquareArray) -> tuple[SquareArray, SquareArray]:
    return squares // GRID_SIDE, squares % GRID_SIDE


def largest_block(squares: SquareArray) -> int:
    """The side of the biggest square area in which every small square is among ``squares`` (each once)."""
    best = 0
    side: dict[int, int] = {}  # of the biggest block whose south-east corner is this square
    # Sorted, a column after the other and north to south in it: the three squares asked for came before.
    for one in np.sort(squares).tolist():
        if one % GRID_SIDE == 0:  # the north edge: the square before it in number is another column's
            side[one] = 1
        else:
            side[one] = 1 + min(side.get(one - 1, 0), side.get(one - GRID_SIDE, 0),
                                side.get(one - GRID_SIDE - 1, 0))
        best = max(best, side[one])
    return best


@dataclass(frozen=True, repr=False, eq=False)
class Visits:
    """Every square of some workouts, each once, sorted by its number: how many of the workouts were in it,
    and which was the first and which the newest (their places in the list given). Prints as a count."""

    squares: SquareArray
    passes: SquareArray
    first: SquareArray
    newest: SquareArray

    def __len__(self) -> int:
        return int(self.squares.shape[0])

    def __repr__(self) -> str:
        return f"Visits(squares={len(self)})"


@guard(Stage.ROUTE)
def visits_of(workouts: Sequence[SquareArray]) -> Visits:
    """The visits of workouts given in the order of time, each with its squares (each once)."""
    if not workouts:
        return Visits(NOTHING, NOTHING, NOTHING, NOTHING)
    every = np.concatenate(workouts)
    whose = np.repeat(np.arange(len(workouts)), [one.shape[0] for one in workouts])
    squares, first, passes = np.unique(every, return_index=True, return_counts=True)
    _, from_end = np.unique(every[::-1], return_index=True)
    return Visits(squares, passes.astype(np.int64), whose[first], whose[every.shape[0] - 1 - from_end])


__all__ = [
    "GRID_SIDE", "GRID_VERSION", "GRID_ZOOM", "NOTHING", "SQUARE_BYTES", "SquareArray", "Visits",
    "columns_and_rows", "largest_block", "packed", "squares_along", "squares_of", "unpacked", "visits_of",
]
