"""Where workout files go under ``TRAILDEN_DATA_DIR``, and how they are written and read.

The layout (our choice)::

    <TRAILDEN_DATA_DIR>/workouts/<athlete id>/<first two hex of sha256>/<sha256>.<fit|gpx|tcx|unknown>[.gz]
    <TRAILDEN_DATA_DIR>/workouts/<athlete id>/<first two hex of sha256>/<sha256>.streams.npz

Content-addressed: the name is the file's sha256 (the engine's, of the unpacked content), so the same file is
never stored twice. The raw file is kept exactly as it came (gzipped or not). Its streams are next to it.

- Written to a temporary name in the same folder, flushed to disk and renamed: a reader sees all of a file or
  none of it.
- Owner-only: files 0600, folders 0700. Nothing is ever read or written through a symbolic link.
- Paths in the database are relative to ``TRAILDEN_DATA_DIR``; nothing outside it is ever touched.
- The data folder itself is never created here: if it is missing (a dataset that isn't mounted), writing
  stops with ``data_dir_missing`` instead of filling the disk under it.

Errors leave as ``StorageError`` with a fixed code: an ``OSError``'s text names the path.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import stat
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO

from django.conf import settings

from trailden_web.training import locks

WORKOUTS = "workouts"
FILE_MODE = 0o600
DIR_MODE = 0o700
TEMP_SUFFIX = ".tmp"
TRY_BYTES = 2_000_000
STREAMS_SUFFIX = ".streams.npz"
_SHA256 = re.compile(r"[0-9a-f]{64}")
_FORMAT = re.compile(r"fit|gpx|tcx|unknown")


class StorageError(Exception):
    """A file could not be written or read. Only a fixed code; never a path or an OS message."""

    def __init__(self, code: str, cause: BaseException | None = None) -> None:
        self.code = code
        self.cause_type = type(cause).__name__ if cause is not None else None
        super().__init__(code if self.cause_type is None else f"{code} (cause {self.cause_type})")


def data_dir() -> Path:
    """The data folder. It must exist already, and be a real folder (not a link)."""
    base = Path(settings.TRAILDEN_DATA_DIR)
    try:
        info = os.lstat(base)
    except OSError:
        raise StorageError("data_dir_missing") from None
    if not base.is_absolute() or not stat.S_ISDIR(info.st_mode):
        raise StorageError("data_dir_missing")
    return base


def raw_path(athlete_id: int, sha256: str, fmt: str, gzipped: bool) -> str:
    """Where a raw file goes, relative to the data folder."""
    if not _FORMAT.fullmatch(fmt or "unknown"):
        raise StorageError("bad_path")
    name = f"{sha256}.{fmt or 'unknown'}{'.gz' if gzipped else ''}"
    return _relative(athlete_id, sha256, name)


def streams_path(athlete_id: int, sha256: str) -> str:
    """Where the streams of the activity read from that raw file go: next to it."""
    return _relative(athlete_id, sha256, f"{sha256}{STREAMS_SUFFIX}")


def _relative(athlete_id: int, sha256: str, name: str) -> str:
    if type(athlete_id) is not int or athlete_id <= 0 or not _SHA256.fullmatch(sha256):
        raise StorageError("bad_path")
    return f"{WORKOUTS}/{athlete_id}/{sha256[:2]}/{name}"


def _parts(relative: str) -> list[str]:
    """The folders and the name of a path made by this module. Anything else is refused."""
    parts = relative.split("/")
    if (len(parts) != 4 or parts[0] != WORKOUTS or not parts[1].isdigit() or not re.fullmatch(r"[0-9a-f]{2}",
                                                                                             parts[2])
            or not parts[3].startswith(parts[2]) or parts[3].startswith(".")):
        raise StorageError("bad_path")
    return parts


def _folder(base: Path, parts: list[str], *, create: bool, missing: str = "raw_file_missing") -> Path:
    """The file's folder, created level by level (0700) when asked. A link on the way is refused. A folder
    that isn't there (and isn't to be made) is ``missing``."""
    folder = base
    for part in parts[:-1]:
        folder = folder / part
        try:
            info = os.lstat(folder)
        except FileNotFoundError:
            if not create:
                raise StorageError(missing) from None
            try:
                os.mkdir(folder, DIR_MODE)
                os.chmod(folder, DIR_MODE)  # mkdir's mode is cut by the umask
            except FileExistsError:
                pass  # made at the same moment by another writer: checked below
            except OSError as exc:
                raise StorageError("storage_failed", exc) from None
            info = os.lstat(folder)
        except OSError as exc:
            raise StorageError("storage_failed", exc) from None
        if not stat.S_ISDIR(info.st_mode):
            raise StorageError("storage_failed")
    return folder


def absolute(relative: str) -> Path:
    """The absolute path of a stored file (it need not exist)."""
    parts = _parts(relative)
    return data_dir().joinpath(*parts)


def write_atomic(relative: str, write: bytes | Callable[[BinaryIO], None]) -> bool:
    """Write a file under the data folder: a temporary name, flushed, renamed into place (0600).

    Returns whether the file is new (it did not exist before). An existing file is replaced: a name is the
    content's hash, so it holds the same bytes."""
    parts = _parts(relative)
    folder = _folder(data_dir(), parts, create=True)
    final = folder / parts[-1]
    existed = _exists(final)
    temp = folder / f".{parts[-1]}.{secrets.token_hex(8)}{TEMP_SUFFIX}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(temp, flags, FILE_MODE)
        try:
            os.fchmod(fd, FILE_MODE)
            with os.fdopen(fd, "wb", closefd=False) as handle:
                if isinstance(write, bytes):
                    handle.write(write)
                else:
                    write(handle)
                handle.flush()
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temp, final)
        _fsync_folder(folder)
    except StorageError:
        _unlink_quietly(temp)
        raise
    except Exception as exc:  # noqa: BLE001 (any failure while writing: the text could name the path)
        _unlink_quietly(temp)
        raise StorageError("storage_failed", exc) from None
    return not existed


def try_out(beside: str) -> None:
    """Does the disk take a file beside this one, of about the size of a long workout's streams?
    ``StorageError`` if not. Its name is taken away as soon as it is open, so nothing can be left behind."""
    path = _folder(data_dir(), _parts(beside), create=False) / f".{secrets.token_hex(8)}{TEMP_SUFFIX}"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, FILE_MODE)
        try:
            os.unlink(path)
            left = memoryview(secrets.token_bytes(TRY_BYTES))
            while left:
                left = left[os.write(fd, left):]
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        raise StorageError("storage_failed", exc) from None


def read_bytes(relative: str, max_bytes: int, *, missing: str = "raw_file_missing") -> bytes:
    """Read a stored file: a regular file only, never through a link, at most ``max_bytes``. A file that
    isn't there is ``missing``."""
    parts = _parts(relative)
    path = _folder(data_dir(), parts, create=False, missing=missing) / parts[-1]
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise StorageError(missing) from None
    except OSError as exc:
        raise StorageError("storage_failed", exc) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise StorageError("storage_failed")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(max_bytes + 1)
    except OSError as exc:
        raise StorageError("storage_failed", exc) from None
    finally:
        os.close(fd)
    if len(data) > max_bytes:
        raise StorageError("file_too_large")
    return data


def remove(relative: str) -> None:
    """Delete a stored file if it is there."""
    parts = _parts(relative)
    try:
        folder = _folder(data_dir(), parts, create=False)
    except StorageError:
        return  # its folder is gone: so is the file
    _unlink_quietly(folder / parts[-1])


def exists(relative: str) -> bool:
    """Is the stored file on the disk? (A missing data folder is an error, never a no.)"""
    parts = _parts(relative)
    base = data_dir()
    try:
        folder = _folder(base, parts, create=False)
    except StorageError as exc:
        if exc.code == "raw_file_missing":
            return False
        raise
    return _exists(folder / parts[-1])


def sweep(referenced: Callable[[int], set[str]], named: Callable[[int, str], bool],
          older_than: timedelta) -> int:
    """Delete files under ``workouts/`` that no row refers to and that are older than ``older_than``.

    ``referenced(athlete_id)`` gives the relative paths the database knows for that athlete, read once: it
    finds the files to look at. **Each of those is asked for again** (``named(athlete_id, relative)``) once
    the file's lock is held: who stores or reads a file holds that lock until its row is saved, so a file
    written meanwhile is never deleted, whatever ``older_than`` is. Leftover temporary files go too. Returns
    the number of files deleted. Not to be called in a transaction (the lock outlives one)."""
    root = data_dir() / WORKOUTS
    if not root.is_dir() or root.is_symlink():
        return 0
    cutoff = time.time() - older_than.total_seconds()
    removed = 0
    for athlete_dir in sorted(root.iterdir()):
        if athlete_dir.is_symlink() or not athlete_dir.is_dir() or not athlete_dir.name.isdigit():
            continue
        athlete_id = int(athlete_dir.name)
        known = referenced(athlete_id)
        for shard in sorted(athlete_dir.iterdir()):
            if shard.is_symlink() or not shard.is_dir():
                continue
            for item in sorted(shard.iterdir()):
                relative = f"{WORKOUTS}/{athlete_dir.name}/{shard.name}/{item.name}"
                if relative in known or not _old(item, cutoff):
                    continue
                sha256 = _SHA256.match(item.name.removeprefix("."))
                with (contextlib.nullcontext() if sha256 is None
                      else locks.file_lock(athlete_id, sha256.group())):
                    if _old(item, cutoff) and not named(athlete_id, relative):
                        _unlink_quietly(item)
                        removed += 1
    return removed


def _old(path: Path, cutoff: float) -> bool:
    """A regular file last written before ``cutoff`` (False for one that is gone)."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_mtime <= cutoff


def _exists(path: Path) -> bool:
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def _unlink_quietly(path: Path) -> None:
    # Already gone is fine; a file that can't be deleted is left for the sweep (nothing refers to it).
    with contextlib.suppress(OSError):
        os.unlink(path)


def _fsync_folder(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
