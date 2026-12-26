"""What a watch writes about its owner into a workout file: for now its resting heart rate
(``RawFile.fit_resting_hr``, the engine's ``watch_resting_hr``).

Every file the app processes gives it at once (``processing``: an upload, an import and the Garmin sync are
the same there). Files read before the app took it (release v0.5.0) are read once more for this alone:
``read_missing``, the last part of the version recompute that every update runs. No activity, curve, load or
record is touched, and no engine version changed, so every page stays right while it runs; only the
suggestion for the resting heart rate waits until it is done (``thresholds.offers``), because half of the
files could name another value.

``readings`` is what the suggestion is made from. The value and the watch's serial number stay in here: never
in a log line, an error or an answer.
"""

from __future__ import annotations

import logging
from enum import StrEnum

from django.db.models import QuerySet

from trailden_engine.errors import EngineError
from trailden_engine.load import WatchReading
from trailden_engine.loading import MAX_INPUT_BYTES
from trailden_engine.pipeline import read_watch_resting_hr
from trailden_web.core.models import Athlete
from trailden_web.training import files
from trailden_web.training.codes import RawFileStatus, StoreError
from trailden_web.training.freshness_read import recompute_alive
from trailden_web.training.models import RawFile

LOGGER = logging.getLogger("trailden_web.training")
FIT = "fit"
# Our file is gone, or is another one: nothing to read there, now or later.
_GONE = frozenset({StoreError.RAW_FILE_MISSING.value, StoreError.RAW_FILE_CHANGED.value})


class FilesRead(StrEnum):
    """How far his files are looked at for it: all (``READ``), some to come while a recompute of this athlete
    waits or runs (``READING``), or some left with nothing on its way (``UNREAD``: the next update's)."""

    READ = "read"
    READING = "reading"
    UNREAD = "unread"


def state(athlete: Athlete) -> FilesRead:
    """One query, two when something is left."""
    if not unread(athlete).exists():
        return FilesRead.READ
    return FilesRead.READING if recompute_alive(athlete.pk).exists() else FilesRead.UNREAD


def unread(athlete: Athlete | int) -> QuerySet[RawFile]:
    """The processed FIT files that were not looked at for what the watch wrote."""
    return RawFile.objects.of(athlete).filter(status=RawFileStatus.PROCESSED.value, format=FIT,
                                              watch_values_read=False, stored_path__isnull=False)


def read_missing(athlete_id: int) -> int:
    """Read the watch's value out of every file that was not looked at for it, one small write per file.
    Returns how many were read. A file that is gone, or that the engine refuses now, counts as looked at,
    with no value. A disk that can't be read leaves them as they are for the next update. Run twice, the
    second run finds nothing to do; a run that is cut off is taken up where it was."""
    done = refused = 0
    for pk, stored_path, sha256 in list(unread(athlete_id).order_by("id")
                                        .values_list("id", "stored_path", "sha256")):
        value: int | None = None
        try:
            value = read_watch_resting_hr(files.read_bytes(stored_path or "", MAX_INPUT_BYTES), sha256)
        except EngineError:
            refused += 1
        except files.StorageError as exc:
            if exc.code not in _GONE:
                LOGGER.warning("watch values: stopped after %s files: %s", done, exc.code)
                break
            refused += 1
        unread(athlete_id).filter(pk=pk).update(fit_resting_hr=value, watch_values_read=True)
        done += 1
    if done:
        LOGGER.info("watch values: %s files read, %s of them refused", done, refused)
    return done


def readings(athlete: Athlete | int) -> list[WatchReading]:
    """Every resting heart rate his files hold, with its workout's start and offset (which day it is) and the
    watch it came from. A workout with two files gives both: one value a day counts, whatever their number.
    One query."""
    rows = (RawFile.objects.of(athlete).filter(fit_resting_hr__isnull=False, source__isnull=False)
            .order_by("source__activity__start_time", "id")
            .values_list("source__activity__start_time", "source__activity__utc_offset_min", "fit_resting_hr",
                         "fit_serial_number", "fit_manufacturer", "fit_product"))
    return [WatchReading(start, float(bpm), offset, _watch(serial, maker, product))
            for start, offset, bpm, serial, maker, product in rows if bpm is not None]


def _watch(serial: int | None, maker: str | None, product: str | None) -> str:
    """One word per watch: its serial number, else its make and model."""
    return str(serial) if serial else f"{maker or ''} {product or ''}".strip()


__all__ = ["FilesRead", "read_missing", "readings", "state", "unread"]
