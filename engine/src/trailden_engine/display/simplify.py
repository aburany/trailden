"""Douglas-Peucker on a flat line: which points to keep so that the rest stay within a tolerance.

``simplify(x, y, tolerance)`` takes one line as two arrays of metres (a local projection of one segment of a
route) and returns the **indices** of the points to keep, the first and the last always among them. Every
point it leaves out lies within ``tolerance`` of the straight piece between the two kept points around it:
the distance is measured to that piece itself, not to the endless line through it, so a hairpin or a closed
loop (a chord of no length) is handled.

**No recursion.** The ranges still to look at wait on a list, so a 10-hour line needs no deeper call stack
than a 10-second one.

**Bounded time.** A range is normally cut at its farthest point. A made-up line (a sawtooth that grows) can
make every such cut peel off one point, which costs the square of the line's length: on a 14-day grid that is
hours, and files are untrusted. So the points looked at are counted, and past ``WORK_PER_POINT`` looks per
point a range that is still outside the tolerance is cut **in its middle** instead: more points are kept than
needed, none is ever outside the tolerance, and the time stays near n log n. Real lines use about a tenth of
that budget (see the README).

``limit`` stops early: with more than ``limit`` points to keep, the answer is None (the route code then asks
again with a wider tolerance). Nothing here knows about positions: the arrays are metres, and the result is
whole numbers.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

from trailden_engine.errors import Stage
from trailden_engine.load.serial import expect, guard, is_float_array, is_number, is_whole
from trailden_engine.model import FloatArray

IntArray = npt.NDArray[np.int64]

# The looks a line may spend per point before ranges are cut in the middle. Real lines need about a tenth.
WORK_PER_POINT = 200
WORK_BASE = 10_000


@guard(Stage.ROUTE)
def simplify(x: FloatArray, y: FloatArray, tolerance: float, *, limit: int | None = None) -> IntArray | None:
    """The indices to keep (ascending; the first and the last always), or None when there would be more than
    ``limit`` of them. ``x`` and ``y`` are metres and must be finite; ``tolerance`` is metres, 0 or more."""
    expect(is_float_array(x) and is_float_array(y, int(x.shape[0])) and is_number(tolerance)
           and tolerance >= 0 and (limit is None or (is_whole(limit) and limit >= 0)), Stage.ROUTE)
    n = int(x.shape[0])
    expect(bool(np.isfinite(x).all()) and bool(np.isfinite(y).all()), Stage.ROUTE)
    if n <= 2:
        return None if limit is not None and n > limit else np.arange(n, dtype=np.int64)
    # A point is a complex number, east + north * i: one multiplication then gives both how far along a piece
    # a point lies and how far off it, in fewer steps than two arrays would take.
    place = np.asarray(x, dtype=np.float64) + 1j * np.asarray(y, dtype=np.float64)
    at_index: list[complex] = place.tolist()
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    kept = 2
    if limit is not None and kept > limit:
        return None
    furthest = float(tolerance)
    budget = WORK_PER_POINT * n + WORK_BASE
    work = 0
    todo: list[tuple[int, int]] = [(0, n - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        work += b - a - 1
        origin = at_index[a]
        piece = at_index[b] - origin
        off = place[a + 1:b] - origin
        length = piece.real * piece.real + piece.imag * piece.imag
        if length > 0.0:
            # How far along the piece the nearest spot is: before its start is 0, past its end is 1.
            along = (off * (piece.conjugate() / length)).real
            np.maximum(along, 0.0, out=along)
            np.minimum(along, 1.0, out=along)
            off -= along * piece
        away = np.abs(off)
        at = int(away.argmax())  # the first of equal ones
        if float(away[at]) <= furthest:
            continue
        cut = a + 1 + at if work <= budget else (a + b) // 2
        keep[cut] = True
        kept += 1
        if limit is not None and kept > limit:
            return None
        todo.append((cut, b))
        todo.append((a, cut))
    found: IntArray = np.flatnonzero(keep).astype(np.int64)
    return found


__all__ = ["WORK_BASE", "WORK_PER_POINT", "IntArray", "simplify"]
