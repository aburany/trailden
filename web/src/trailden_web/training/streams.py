"""The second-by-second streams of one activity, as one compressed numpy file (``.npz``).

Ákos' decision (6 Dec): numpy's own compressed format, not Parquet, so no new package. Streams are always
rebuilt from the kept raw file, so a later switch is a recompute. What is in the file (our choice):

- ``start_epoch`` (int64), ``active`` (bool, one per second);
- ``channel_<name>`` (float64, one per second, NaN when there is no value) for each channel the file had;
- ``format_version`` (1) and ``engine_version`` (text).

Read with ``allow_pickle=False``: nothing in the file can run code.
"""

from __future__ import annotations

import io
from typing import BinaryIO

import numpy as np

from trailden_engine.model import CHANNELS, Streams1Hz
from trailden_engine.version import ENGINE_VERSION
from trailden_web.training import files

FORMAT_VERSION = 1
# A day at 1 Hz with every channel, compressed, is far under this; a file over it is not ours.
MAX_STREAMS_BYTES = 256 * 1024 * 1024
_PREFIX = "channel_"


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
            for key in sorted(names - {"format_version", "engine_version", "start_epoch", "active"}):
                name = key.removeprefix(_PREFIX)
                if not key.startswith(_PREFIX) or name not in CHANNELS:
                    raise files.StorageError("streams_unreadable")
                channels[name] = npz[key]
    except files.StorageError:
        raise
    except Exception as exc:  # noqa: BLE001 (a broken file: numpy's text is of no use and is not kept)
        raise files.StorageError("streams_unreadable", exc) from None
    n = active.shape[0] if active.ndim == 1 else -1
    if (active.dtype != np.bool_ or n < 0 or start.shape != () or start.dtype != np.int64
            or any(v.dtype != np.float64 or v.shape != (n,) for v in channels.values())):
        raise files.StorageError("streams_unreadable")
    return Streams1Hz(start_epoch=int(start), active=active, channels=channels)
