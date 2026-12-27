"""The second-by-second streams of one activity, as one compressed numpy file (``.npz``).

Ákos' decision (6 Dec): numpy's own compressed format, not Parquet, so no new package. Streams are always
rebuilt from the kept raw file, so a later switch is a recompute. What is in the file (our choice):

- ``start_epoch`` (int64), ``active`` (bool, one per second);
- ``channel_<name>`` (float64, one per second, NaN when there is no value) for each channel the file had;
- ``format_version`` (1) and ``engine_version`` (text);
- **only for a pool swim with lengths** (the engine's ``Streams1Hz.pool``): ``pool_m`` (float64: the pool's
  length in metres), ``pool_unit`` (text: the unit the watch shows it in, "" for none) and ``pool_lengths``
  (float64, one row per length in file order: 1 or 0 for active or idle, its start in epoch seconds, its
  elapsed and its timer time; NaN where the file has none). The best efforts of a pool swim are whole
  lengths, and every derived row is worked out from this file alone (an edit, a recompute), so the lengths
  are kept here. All three or none. A file without them is laid out exactly as before.
- **a fifth column of ``pool_lengths``, only when the watch named a stroke** (batch 6): the length's stroke,
  as its place in ``STROKE_ORDER``; NaN for none. A file with four columns is read as one that names none.

Release v0.5.0 reads the fifth column and leaves it out. One older than that does not read a file that has it,
and one older than the lengths none that has those (``streams_unreadable``). That only matters when the update
to this release is rolled back after its recompute has started rewriting files (web README, "Where files go"):
the old release's ``recompute --all`` writes them again its own way.

Read with ``allow_pickle=False``: nothing in the file can run code.
"""

from __future__ import annotations

import io
from typing import BinaryIO

import numpy as np

from trailden_engine.model import (
    CHANNELS,
    POOL_UNITS,
    PoolLength,
    PoolSwim,
    Streams1Hz,
)
from trailden_engine.version import ENGINE_VERSION
from trailden_web.training import files

FORMAT_VERSION = 1
# A day at 1 Hz with every channel, compressed, is far under this; a file over it is not ours.
MAX_STREAMS_BYTES = 256 * 1024 * 1024
_PREFIX = "channel_"
_POOL_KEYS = frozenset({"pool_m", "pool_unit", "pool_lengths"})
_LENGTH_COLUMNS = 4  # active (1 or 0), start, elapsed, timer; then the stroke, when any length names one
# A stored stroke is its place in here. Only ever added to, at the end (a test holds it to the engine's list).
STROKE_ORDER = ("freestyle", "backstroke", "breaststroke", "butterfly", "drill", "mixed", "im", "im_by_round",
                "rimo")


def _or_nan(value: float | None) -> float:
    return np.nan if value is None else float(value)


def _or_none(value: float) -> float | None:
    return float(value) if np.isfinite(value) else None


def _pool_arrays(pool: PoolSwim) -> dict[str, np.ndarray]:
    rows = np.asarray([[1.0 if length.active else 0.0, _or_nan(length.start), _or_nan(length.elapsed_s),
                        _or_nan(length.timer_s)] for length in pool.lengths], dtype=np.float64)
    rows = rows.reshape(len(pool.lengths), _LENGTH_COLUMNS)
    if any(length.stroke is not None for length in pool.lengths):
        strokes = [np.nan if length.stroke is None else float(STROKE_ORDER.index(length.stroke))
                   for length in pool.lengths]
        rows = np.column_stack([rows, np.asarray(strokes, dtype=np.float64)])
    return {"pool_m": np.array(float(pool.pool_m), dtype=np.float64),
            "pool_unit": np.array(pool.unit or ""), "pool_lengths": rows}


def _pool(pool_m: np.ndarray, unit: np.ndarray, lengths: np.ndarray) -> PoolSwim:
    """The stored lengths back as the engine's ``PoolSwim``; anything that isn't our layout is refused."""
    text = str(unit[()]) if unit.shape == () and unit.dtype.kind == "U" else None
    if (pool_m.shape != () or pool_m.dtype != np.float64 or not np.isfinite(pool_m) or float(pool_m) <= 0
            or text is None or text not in ("", *POOL_UNITS)
            or lengths.dtype != np.float64 or lengths.ndim != 2
            or lengths.shape[1] not in (_LENGTH_COLUMNS, _LENGTH_COLUMNS + 1)
            or not bool(np.isin(lengths[:, 0], (0.0, 1.0)).all()) or not bool((lengths[:, 0] == 1.0).any())):
        raise files.StorageError("streams_unreadable")
    named = lengths[:, _LENGTH_COLUMNS:]
    if not bool((np.isnan(named) | np.isin(named, np.arange(len(STROKE_ORDER)))).all()):
        raise files.StorageError("streams_unreadable")
    strokes = [STROKE_ORDER[int(row[0])] if row.size and not np.isnan(row[0]) else None for row in named]
    return PoolSwim(pool_m=float(pool_m), unit=text or None, lengths=tuple(
        PoolLength(active=bool(row[0] == 1.0), start=_or_none(row[1]), elapsed_s=_or_none(row[2]),
                   timer_s=_or_none(row[3]), stroke=stroke)
        for row, stroke in zip(lengths, strokes, strict=True)))


def write(relative: str, streams: Streams1Hz) -> bool:
    """Write the streams under the data folder. Returns whether the file is new."""
    arrays: dict[str, np.ndarray] = {
        "format_version": np.array(FORMAT_VERSION, dtype=np.int64),
        "engine_version": np.array(ENGINE_VERSION),
        "start_epoch": np.array(streams.start_epoch, dtype=np.int64),
        "active": np.asarray(streams.active, dtype=np.bool_),
    }
    for name, values in sorted(streams.channels.items()):
        arrays[_PREFIX + name] = np.asarray(values, dtype=np.float64)
    if streams.pool is not None:
        arrays.update(_pool_arrays(streams.pool))

    def save(handle: BinaryIO) -> None:
        # An open file: given a name, numpy would add ".npz" to the temporary name.
        np.savez_compressed(handle, **arrays)  # type: ignore[arg-type]

    return files.write_atomic(relative, save)


def read(relative: str) -> Streams1Hz:
    """Read the streams back exactly as written. Anything that isn't our layout is ``streams_unreadable``."""
    data = files.read_bytes(relative, MAX_STREAMS_BYTES, missing="streams_missing")
    try:
        with np.load(io.BytesIO(data), allow_pickle=False) as npz:
            names = set(npz.files)
            if int(npz["format_version"]) != FORMAT_VERSION:
                raise files.StorageError("streams_unreadable")
            active = npz["active"]
            start = npz["start_epoch"]
            channels: dict[str, np.ndarray] = {}
            fixed = {"format_version", "engine_version", "start_epoch", "active"}
            for key in sorted(names - fixed - _POOL_KEYS):
                name = key.removeprefix(_PREFIX)
                if not key.startswith(_PREFIX) or name not in CHANNELS:
                    raise files.StorageError("streams_unreadable")
                channels[name] = npz[key]
            stored_pool = names & _POOL_KEYS
            if stored_pool and stored_pool != _POOL_KEYS:
                raise files.StorageError("streams_unreadable")
            pool = _pool(npz["pool_m"], npz["pool_unit"], npz["pool_lengths"]) if stored_pool else None
    except files.StorageError:
        raise
    except Exception as exc:  # noqa: BLE001 (a broken file: numpy's text is of no use and is not kept)
        raise files.StorageError("streams_unreadable", exc) from None
    n = active.shape[0] if active.ndim == 1 else -1
    if (active.dtype != np.bool_ or n < 0 or start.shape != () or start.dtype != np.int64
            or any(v.dtype != np.float64 or v.shape != (n,) for v in channels.values())):
        raise files.StorageError("streams_unreadable")
    return Streams1Hz(start_epoch=int(start), active=active, channels=channels, pool=pool)
