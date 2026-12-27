"""Reading his kept files once more, for what a new release needs of them: the rows of the page "Progress"
(``progress``) and the watch's resting heart rate (``watch_values``). One go at it: ``Go``.

**A go is short.** There is one worker, so a job that read 900 files in one piece would hold up his uploads,
the syncs and the heartbeat, and every page would say "Stuck". The job (``jobs.read_old_files``) works for
about ``GO_S``, saves itself again behind everything else that waits, and ends.

**A go must make headway** (``headway``): another one follows only when less is left to do than before, by a
count that no clock can move. Else a file that counts as unread the moment it was read would call for go after
go, for ever.

**One file never stops the others.** A file the disk won't give, or whose result it won't take, is noted
(``RawFile.look_failed_at``) and the go goes on. It is left alone for ``AGAIN_AFTER``, then taken up by the
look of every hour (``jobs.progress_look``), behind the files that never failed. After ``MAX_TRIES`` such
tries it is given up (``look_tries``): whoever reads it stores "no value", so no page waits for it for ever.
``progress_check`` counts them. ``recompute --all`` reads them again, and a file that is read then is a file
like any other. The try is noted **before** the file is read and taken back when it was read, so a file that
kills the worker (its memory) is given up too.

**Unless it is the disk.** A full disk, a folder that can't be written, or a data folder that isn't mounted,
would give all his files up in three hours. So at every trouble the disk itself is asked (``_disk``): does it
give back one of the files that were read before, and take a small file beside it, where the streams go? Asked
are those this go has just read and some of all his years, so that a few files gone together don't pass for a
broken disk. When none does, the go ends there and nothing is held against any file. When nothing can say it
(no file was read before, and no other one comes), the trouble is noted and not counted.

Logs: ids and codes only.
"""

from __future__ import annotations

import logging
import math
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta

from django.db.models import F, Q, QuerySet, Sum
from django.db.models.functions import Least

from trailden_engine.loading import MAX_INPUT_BYTES
from trailden_web import clock
from trailden_web.training import files
from trailden_web.training.codes import RawFileStatus, StoreError
from trailden_web.training.models import RawFile

LOGGER = logging.getLogger("trailden_web.training")

GO_S = 60.0
AGAIN_AFTER = timedelta(minutes=50)  # less than the hour between two looks
MAX_TRIES = 3
ANEW_AFTER = timedelta(days=1)  # a file given up longer ago, and wanted again (a new release): tried anew
ASKED_FOR = 3  # files this go has just read, and
ASKED_OF_ALL_YEARS = 12  # files read before, spread over all of them: one must come
# Our file is gone, or is another one: nothing to read there, now or later.
GONE = frozenset({StoreError.RAW_FILE_MISSING.value, StoreError.RAW_FILE_CHANGED.value})


def resting(prefix: str = "") -> Q:
    """The raw files (a filter on ``RawFile``) that failed a moment ago: not to be tried now."""
    # Not one that failed in the future: the clock was wrong then, and he would wait until it has passed.
    now = clock.now()
    return Q(**{f"{prefix}look_failed_at__gt": now - AGAIN_AFTER, f"{prefix}look_failed_at__lte": now})


def given_up() -> Q:
    """The raw files that never could be read, or are gone."""
    return Q(look_tries__gte=MAX_TRIES)


def headway(unread: QuerySet[RawFile]) -> int:
    """How much is left to do for these files: the tries each still has. It falls with every file that is read
    and with every try that is counted, whatever the clocks say."""
    left = unread.aggregate(left=Sum(MAX_TRIES + 1 - Least(F("look_tries"), MAX_TRIES)))["left"]
    return int(left or 0)


class Go:
    """One go at an athlete's files. ``seconds`` None: until all are read (a command, not the worker), and
    also those that failed a moment ago."""

    def __init__(self, athlete_id: int, *, seconds: float | None = None,
                 stop: Callable[[], bool] = lambda: False) -> None:
        self.athlete_id = athlete_id
        self.all = seconds is None
        self.errors: Counter[str] = Counter()
        self.disk_failed = False
        self.failed: set[int] = set()  # raw files that failed in this go: the second read leaves them alone
        self._got: list[str] = []  # the last files that came
        self._before: tuple[int, datetime | None] = (0, None)  # of the file in hand: what ``begin`` found
        self._until = None if seconds is None else time.monotonic() + seconds
        self._stop = stop

    def over(self) -> bool:
        """Asked between two files."""
        return self.disk_failed or (self._until is not None and time.monotonic() >= self._until) \
            or self._stop()

    def begin(self, raw_file_id: int) -> bool:
        """Before a file is read: note the try (within the hour after another it is not one more). False: it
        had all its tries, the caller stores "no value" without reading it."""
        raw = self._mine(raw_file_id).get()
        now, tries, failed_at = clock.now(), raw.look_tries, raw.look_failed_at
        if tries >= MAX_TRIES:
            if failed_at is not None and now - ANEW_AFTER < failed_at <= now:
                return False
            tries = 0
        self._before = (tries, failed_at)
        again = failed_at is not None and now - AGAIN_AFTER < failed_at <= now
        self._mine(raw_file_id).update(look_tries=tries if again else tries + 1, look_failed_at=now)
        return True

    def came(self, path: str) -> None:
        """The disk gave this file."""
        self._got = [*self._got[1 - ASKED_FOR:], path]

    def fine(self, raw_file_id: int) -> None:
        """Nothing was wrong with it: a file like any other."""
        self._mine(raw_file_id).update(look_tries=0, look_failed_at=None)

    def trouble(self, raw_file_id: int, code: str) -> bool:
        """The disk would not give this file, or not take what was made of it. True: that was the last try,
        the caller stores "no value". False: leave it as it is."""
        works = self._disk(raw_file_id)
        self.errors[code] += 1
        if works is False:
            self._stopped(raw_file_id, code)
            return False
        if works is None:
            self._not_counted(raw_file_id)
        self.failed.add(raw_file_id)
        tries = self._mine(raw_file_id).get().look_tries
        LOGGER.warning("old files: raw file %s could not be used: %s (try %s)", raw_file_id, code, tries)
        return tries >= MAX_TRIES

    def gone(self, raw_file_id: int, code: str) -> bool:
        """Our file is not there, or is another one. True: so it is, the caller stores "no value". False: it
        may be the disk (nothing else is there either)."""
        works = self._disk(raw_file_id)
        if works is False:
            self.errors[code] += 1
            self._stopped(raw_file_id, code)
            return False
        back = code == StoreError.RAW_FILE_MISSING.value and works and self._there(raw_file_id)
        if back or (works is None and self._others(raw_file_id).exists()):
            self.errors[code] += 1
            self._not_counted(raw_file_id)
            self.failed.add(raw_file_id)
            return False
        self._mine(raw_file_id).update(look_tries=MAX_TRIES)
        return True

    def _mine(self, raw_file_id: int) -> QuerySet[RawFile]:
        return RawFile.objects.of(self.athlete_id).filter(pk=raw_file_id)

    def _there(self, raw_file_id: int) -> bool:
        """It was the disk after all, and it is back: the file that was missing comes now."""
        try:
            files.read_bytes(self._mine(raw_file_id).get().stored_path or "", MAX_INPUT_BYTES)
        except files.StorageError:
            return False
        return True

    def _stopped(self, raw_file_id: int, code: str) -> None:
        self.disk_failed = True
        tries, failed_at = self._before
        self._mine(raw_file_id).update(look_tries=tries, look_failed_at=failed_at)
        LOGGER.warning("old files: stopped, the disk doesn't work: %s", code)

    def _not_counted(self, raw_file_id: int) -> None:
        """Left alone until the next look, and no try."""
        self._mine(raw_file_id).update(look_tries=self._before[0], look_failed_at=clock.now())

    def _others(self, but: int) -> QuerySet[RawFile]:
        return (RawFile.objects.of(self.athlete_id)
                .filter(look_tries=0, status=RawFileStatus.PROCESSED.value, stored_path__isnull=False)
                .exclude(pk=but))

    def _disk(self, but: int) -> bool | None:
        """Whether the disk gives a file that it gave before (another than ``but``) and takes one beside it.
        None: nothing can say it."""
        others = self._others(but)
        before = self._got[::-1] + _spread(others.filter(Q(watch_values_read=True) | ~Q(sensor_word="")))
        for path in before or _spread(others):
            try:
                files.read_bytes(path, MAX_INPUT_BYTES)
                files.try_out(path)
            except files.StorageError:
                continue
            return True
        return False if before else None


def _spread(raws: QuerySet[RawFile]) -> list[str]:
    """The paths of some of these files, from the first to the last of all his years."""
    paths = [path for path in raws.order_by("read_start", "id").values_list("stored_path", flat=True) if path]
    step = max(1, math.ceil(len(paths) / ASKED_OF_ALL_YEARS))
    return paths[::step]


__all__ = ["AGAIN_AFTER", "GONE", "GO_S", "MAX_TRIES", "Go", "given_up", "headway", "resting"]
