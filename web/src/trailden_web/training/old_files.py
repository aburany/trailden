"""Reading his kept files once more, for what a new release needs of them: the rows of the page "Progress"
(``progress``) and the watch's resting heart rate (``watch_values``). One go at it: ``Go``.

**A go is short.** There is one worker, so a job that read 900 files in one piece would hold up his uploads,
the syncs and the heartbeat, and every page would say "Stuck". The job (``jobs.read_old_files``) works for
about ``GO_S``, saves itself again behind everything else that waits, and ends.

**One file never stops the others.** A file the disk won't give, or whose result it won't take, is noted
(``RawFile.look_failed_at``) and the go goes on. It is left alone for ``AGAIN_AFTER``, then taken up by the
look of every hour (``jobs.progress_look``). After ``MAX_TRIES`` such tries it is given up (``look_tries``):
whoever reads it stores "no value", so no page waits for it for ever. ``progress_check`` counts them.
``recompute --all`` reads them again, and a file that is read then is a file like any other.

**Unless it is the disk.** A full disk, or a data folder that isn't mounted, would give all his files up in
three hours. So at every trouble the disk itself is asked (``_disk``): does it take a small file, and does it
give back a file that was read before? When not, the go ends there and nothing is held against any file. When
nothing can say it (no file was read before, and no other one comes), the trouble is noted and not counted.

Logs: ids and codes only.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Callable
from datetime import timedelta

from django.db.models import Q, QuerySet

from trailden_engine.loading import MAX_INPUT_BYTES
from trailden_web import clock
from trailden_web.training import files
from trailden_web.training.codes import RawFileStatus, StoreError
from trailden_web.training.models import RawFile

LOGGER = logging.getLogger("trailden_web.training")

GO_S = 60.0
AGAIN_AFTER = timedelta(minutes=50)  # less than the hour between two looks
MAX_TRIES = 3
ASKED_FOR = 3  # files read before: one of them must come
# Our file is gone, or is another one: nothing to read there, now or later.
GONE = frozenset({StoreError.RAW_FILE_MISSING.value, StoreError.RAW_FILE_CHANGED.value})


def resting(prefix: str = "") -> Q:
    """The raw files (a filter on ``RawFile``) that failed a moment ago: not to be tried now."""
    return Q(**{f"{prefix}look_failed_at__gt": clock.now() - AGAIN_AFTER})


def given_up() -> Q:
    """The raw files that never could be read, or are gone."""
    return Q(look_tries__gte=MAX_TRIES)


class Go:
    """One go at an athlete's files. ``seconds`` None: until all are read (a command, not the worker), and
    also those that failed a moment ago."""

    def __init__(self, athlete_id: int, *, seconds: float | None = None,
                 stop: Callable[[], bool] = lambda: False) -> None:
        self.athlete_id = athlete_id
        self.all = seconds is None
        self.errors: Counter[str] = Counter()
        self.moved = 0  # files read, noted or given up: a go that moved none must not call for another
        self.disk_failed = False
        self.failed: set[int] = set()  # raw files that failed in this go: the second read leaves them alone
        self._until = None if seconds is None else time.monotonic() + seconds
        self._stop = stop

    def over(self) -> bool:
        """Asked between two files."""
        return self.disk_failed or (self._until is not None and time.monotonic() >= self._until) \
            or self._stop()

    def trouble(self, raw_file_id: int, code: str) -> bool:
        """The disk would not give this file, or not take what was made of it. True: that was the last try,
        the caller stores "no value". False: leave it as it is."""
        works = self._disk(raw_file_id)
        self.disk_failed = works is False
        self.errors[code] += 1
        if self.disk_failed:
            LOGGER.warning("old files: stopped, the disk doesn't work: %s", code)
            return False
        return self._note(raw_file_id, code, counts=works is True) >= MAX_TRIES

    def gone(self, raw_file_id: int, code: str) -> bool:
        """Our file is not there, or is another one. True: so it is, the caller stores "no value". False: it
        may be the disk (nothing else is there either)."""
        works = self._disk(raw_file_id)
        self.disk_failed = works is False
        if self.disk_failed:
            self.errors[code] += 1
            LOGGER.warning("old files: stopped, the disk doesn't work: %s", code)
            return False
        if works is None and self._others(raw_file_id).exists():
            self._note(raw_file_id, code, counts=False)
            return False
        RawFile.objects.of(self.athlete_id).filter(pk=raw_file_id).update(look_tries=MAX_TRIES)
        return True

    def _note(self, raw_file_id: int, code: str, *, counts: bool) -> int:
        """Leave a file alone until the next look. Returns its tries."""
        raw = RawFile.objects.of(self.athlete_id).get(pk=raw_file_id)
        now = clock.now()
        # Tried again by hand within the hour: not one more try.
        if counts and (raw.look_failed_at is None or raw.look_failed_at <= now - AGAIN_AFTER):
            raw.look_tries += 1
        raw.look_failed_at = now
        raw.save(update_fields=["look_tries", "look_failed_at"])
        self.moved += 1
        self.failed.add(raw_file_id)
        LOGGER.warning("old files: raw file %s could not be used: %s (try %s)", raw_file_id, code,
                       raw.look_tries)
        return raw.look_tries

    def _others(self, but: int) -> QuerySet[RawFile]:
        return (RawFile.objects.of(self.athlete_id)
                .filter(look_tries=0, status=RawFileStatus.PROCESSED.value, stored_path__isnull=False)
                .exclude(pk=but).order_by("-id"))

    def _disk(self, but: int) -> bool | None:
        """Whether the disk takes a file and gives one that it gave before (another than ``but``). None:
        nothing can say it."""
        try:
            files.try_out()
        except files.StorageError:
            return False
        others = self._others(but).values_list("stored_path", flat=True)
        before = list(others.filter(Q(watch_values_read=True) | ~Q(sensor_word=""))[:ASKED_FOR])
        for path in before or others[:ASKED_FOR]:
            try:
                files.read_bytes(path or "", MAX_INPUT_BYTES)
            except files.StorageError:
                continue
            return True
        return False if before else None


__all__ = ["AGAIN_AFTER", "GONE", "GO_S", "MAX_TRIES", "Go", "given_up", "resting"]
