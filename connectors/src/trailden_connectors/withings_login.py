"""The Withings login's file: one per athlete, in a folder of the app user, readable by that user only.

Not in the database (its dumps are the backups) and in no backup. When the file is lost, he connects again.

**A crash can't lose the login.** A new one is written to a file beside it, flushed to the disk, and then put
in the old one's place in one step: at every moment the file holds the old login or the new one, whole. And
Withings keeps the old refresh token alive until the new access token is used, which happens only after
``replace`` returned (``withings``).

**Two processes write it**: the web app (he connects, he disconnects) and the worker (the renewal). A
lock on a second file keeps them apart, and every login has a ``mark``, a random word made when he connected:
the worker's ``replace`` does nothing unless the file still holds the login it renewed.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from trailden_connectors.withings import Tokens

MAX_FILE_BYTES = 64 * 1024


class LoginGone(Exception):
    """The file no longer holds this login: he disconnected, or connected again."""


class LoginFile:
    def __init__(self, folder: Path, athlete_id: int) -> None:
        self._path = folder / f"withings-login-{int(athlete_id)}.json"
        self._lock = folder / f"withings-login-{int(athlete_id)}.lock"

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    def read(self, mark: str) -> Tokens | None:
        """The login that was stored under ``mark``; None: there is none, another one, or it can't be read."""
        found = self._read()
        return found[1] if found is not None and found[0] == mark else None

    def store(self, mark: str, tokens: Tokens) -> None:
        """He connected. Raises ``OSError`` when it can't be written."""
        with self._locked():
            self._write(mark, tokens)

    def try_out(self, mark: str) -> None:
        """Can a new login be written? The old one is written beside itself, flushed, and taken away again: as
        ``replace`` will. Asked before Withings makes a new login, which begins the end of the old one.
        ``LoginGone``, ``OSError``: as ``replace``."""
        with self._locked():
            found = self._read()
            if found is None or found[0] != mark:
                raise LoginGone
            self._write_beside(*found)
            self._beside().unlink()

    def replace(self, mark: str, tokens: Tokens) -> None:
        """The same login, renewed. ``LoginGone``: nothing written. ``OSError``: the old one stays."""
        with self._locked():
            found = self._read()
            if found is None or found[0] != mark:
                raise LoginGone
            self._write(mark, tokens)

    def forget(self) -> None:
        """Raises ``OSError`` when a file is there and can't be deleted."""
        if not self._path.parent.exists():
            return  # no folder, no file
        with self._locked():
            for path in (self._beside(), self._path):
                path.unlink(missing_ok=True)

    @staticmethod
    def athletes(folder: Path) -> list[int]:
        """Whose login files are in the folder."""
        shape = re.compile(r"withings-login-([0-9]{1,18})\.json")
        found = (shape.fullmatch(path.name) for path in folder.glob("*.json"))
        return sorted(int(one[1]) for one in found if one is not None)

    # --- the file

    def _beside(self) -> Path:
        return self._path.with_name(self._path.name + ".new")

    @contextmanager
    def _locked(self) -> Iterator[None]:
        descriptor = os.open(self._lock, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)  # and the lock with it

    def _read(self) -> tuple[str, Tokens] | None:
        try:
            with self._path.open("rb") as handle:
                stored = json.loads(handle.read(MAX_FILE_BYTES))
        except (OSError, ValueError, RecursionError):
            return None
        if not isinstance(stored, dict):
            return None
        words = [stored.get(name) for name in ("mark", "access", "refresh", "user_id")]
        expires_at = stored.get("expires_at")
        if not all(isinstance(word, str) and word for word in words):
            return None
        if not isinstance(expires_at, int | float) or not math.isfinite(expires_at):
            return None
        mark, access, refresh, user_id = (str(word) for word in words)
        return mark, Tokens(access, refresh, float(expires_at), user_id)

    def _write_beside(self, mark: str, tokens: Tokens) -> None:
        beside = self._beside()
        with contextlib.suppress(FileNotFoundError):
            beside.unlink()  # left by a crash; made anew, so its mode is ours
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        descriptor = os.open(beside, flags, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            json.dump({"mark": mark, "access": tokens.access, "refresh": tokens.refresh,
                       "expires_at": tokens.expires_at, "user_id": tokens.user_id}, handle)
            handle.flush()
            os.fsync(handle.fileno())

    def _write(self, mark: str, tokens: Tokens) -> None:
        self._write_beside(mark, tokens)
        os.replace(self._beside(), self._path)
        folder = os.open(self._path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
