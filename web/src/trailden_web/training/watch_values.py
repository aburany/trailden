"""What a watch writes about its owner into a workout file: for now its resting heart rate
(``RawFile.fit_resting_hr``, the engine's ``watch_resting_hr``).

Every file the app processes gives it at once (``processing``: an upload, an import and the Garmin sync are
the same there). Files read before the app took it (release v0.5.0) are read once more for this alone:
``read_missing``, in the job that every update saves (``old_files``). No activity, curve, load or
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
from trailden_web.training import files, old_files
from trailden_web.training.codes import RawFileStatus
from trailden_web.training.freshness_read import reading_alive
from trailden_web.training.models import RawFile

LOGGER = logging.getLogger("trailden_web.training")
FIT = "fit"


class FilesRead(StrEnum):
    """How far his files are looked at for it: all (``READ``), some to come while a job that reads them waits
    or runs (``READING``), or some left until the look of the next hour (``UNREAD``)."""

    READ = "read"
    READING = "reading"
    UNREAD = "unread"


def state(athlete: Athlete) -> FilesRead:
    """One query, two when something is left."""
    if not unread(athlete).exists():
        return FilesRead.READ
    return FilesRead.READING if reading_alive(athlete.pk).exists() else FilesRead.UNREAD


def unread(athlete: Athlete | int) -> QuerySet[RawFile]:
    """The processed FIT files that were not looked at for what the watch wrote."""
    return RawFile.objects.of(athlete).filter(status=RawFileStatus.PROCESSED.value, format=FIT,
                                              watch_values_read=False, stored_path__isnull=False)


def read_missing(athlete_id: int, go: old_files.Go | None = None) -> int:
    """Read the watch's value out of every file that was not looked at for it, one small write per file, for
    as long as ``go`` lasts (None: until all are read). Returns how many were read. A file that is gone, or
    that the engine refuses now, counts as looked at, with no value; so does one that the disk would not give
    several times (``old_files``). Run twice, the second run finds nothing to do; a run that is cut off is
    taken up where it was."""
    go = go or old_files.Go(athlete_id)
    done = refused = 0
    due = unread(athlete_id) if go.all else unread(athlete_id).exclude(old_files.resting())
    for pk, stored_path, sha256 in list(due.order_by("id").values_list("id", "stored_path", "sha256")):
        if go.over():
            break
        if pk in go.failed:
            continue
        value: int | None = None
        try:
            value = read_watch_resting_hr(files.read_bytes(stored_path or "", MAX_INPUT_BYTES), sha256)
        except EngineError:
            refused += 1
        except files.StorageError as exc:
            if not (go.gone if exc.code in old_files.GONE else go.trouble)(pk, exc.code):
                continue
            refused += 1
        else:
            RawFile.objects.of(athlete_id).filter(pk=pk, look_tries__gt=0).update(look_tries=0,
                                                                                  look_failed_at=None)
        unread(athlete_id).filter(pk=pk).update(fit_resting_hr=value, watch_values_read=True)
        done += 1
        go.moved += 1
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
