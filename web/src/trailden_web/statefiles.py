"""The small files ops/ leaves for the status page, read strictly, and the one file the update buttons write.

Root writes ``update-available``, ``update-check``, ``update-result``, ``backup-result`` and
``restore-test-result`` in the app's home (ops/update.sh, backup.sh, restore-test.sh). The app only reads
them, and believes nothing it has not checked: a file is read at most 512 bytes, only if it is a plain file
(never through a link), as ASCII, with exactly the expected keys in order and every value of exactly the
expected shape. A file that isn't there reads as "never"; anything else that is wrong reads as "unknown". No
error text is kept.

The one file the app writes is ``update-request``: one line, ``check`` or ``update vN.N.N``, written to a
temporary name and renamed into place, so root never sees half a line. Root treats it as input from a less
privileged user and checks it again (ops/update.sh).
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from trailden_web.report import (
    BACKUP_OUTCOMES,
    CHECK_OUTCOMES,
    NEVER,
    NONE,
    RESTORE_TEST_OUTCOMES,
    UNKNOWN,
    UPDATE_OUTCOMES,
    UPDATE_STEPS,
    Stamped,
    UpdateResult,
    release_key,
)

MAX_BYTES = 512
_TIME = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
_TAG_OR_UNKNOWN = r"unknown|v[0-9]+\.[0-9]+\.[0-9]+"
_TAG_OR_NONE = r"none|v[0-9]+\.[0-9]+\.[0-9]+"
_COUNT = r"[0-9]{1,9}"
_TABLE = r"[a-z0-9_]{1,63}"


def _words(words: frozenset[str]) -> str:
    return "|".join(sorted(words))


# The exact shape of each file: the keys in order, and what each value must look like.
UPDATE_CHECK_SHAPE = {"time": _TIME, "outcome": _words(CHECK_OUTCOMES)}
UPDATE_RESULT_SHAPE = {"time": _TIME, "from": _TAG_OR_UNKNOWN, "to": _TAG_OR_NONE,
                       "outcome": _words(UPDATE_OUTCOMES), "step": _words(UPDATE_STEPS), "restored": "yes|no"}
BACKUP_RESULT_SHAPE = {"time": _TIME, "outcome": _words(BACKUP_OUTCOMES), "kind": "nightly|pre-update",
                       "size_mb": _COUNT, "kept": _COUNT}
RESTORE_TEST_SHAPE = {"time": _TIME, "outcome": _words(RESTORE_TEST_OUTCOMES), "tables": _COUNT,
                      "mismatched": _COUNT, "mismatched_tables": rf"none|{_TABLE}(,{_TABLE}){{0,19}}",
                      "migrations": "same|differ|unknown"}

# ops/backup.sh's file names. Only names of exactly this shape are ever counted; none is ever shown.
_BACKUP_NAME = re.compile(r"trailden-[0-9]{8}T[0-9]{6}Z(-pre-update)?\.dump", re.ASCII)
_UPDATE_REQUEST = re.compile(r"update v[0-9]+\.[0-9]+\.[0-9]+", re.ASCII)


def _read_text(path: Path) -> str | None:
    """The file's text, or None when it is missing (the caller says "never"). Raises ValueError for anything
    unexpected: a link, a folder, a pipe, a big file, a byte that isn't ASCII."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError("unreadable") from None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("not a plain file")
        raw = os.read(descriptor, MAX_BYTES + 1)
    except OSError:
        raise ValueError("unreadable") from None
    finally:
        os.close(descriptor)
    if len(raw) > MAX_BYTES:
        raise ValueError("too big")
    try:
        return raw.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("not ASCII") from None


def read_pairs(path: Path, shape: Mapping[str, str]) -> dict[str, str] | str:
    """The ``key=value`` lines of a state file as a dict; "never" if there is no file; "unknown" if off."""
    try:
        text = _read_text(path)
    except ValueError:
        return UNKNOWN
    if text is None:
        return NEVER
    if not text.endswith("\n"):
        return UNKNOWN
    found: dict[str, str] = {}
    for line in text[:-1].split("\n"):
        key, separator, value = line.partition("=")
        if not separator or key in found or key not in shape or not re.fullmatch(shape[key], value, re.ASCII):
            return UNKNOWN
        found[key] = value
    return found if list(found) == list(shape) else UNKNOWN


def _minutes_ago(stamp: str, now: datetime) -> int | None:
    try:
        then = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return max(0, int((now - then).total_seconds() // 60))


def _stamped(path: Path, shape: Mapping[str, str], outcomes: frozenset[str], now: datetime) -> Stamped | str:
    found = read_pairs(path, shape)
    if isinstance(found, str):
        return found
    minutes = _minutes_ago(found["time"], now)
    if minutes is None or found["outcome"] not in outcomes:
        return UNKNOWN
    return Stamped(minutes, found["outcome"])


def read_update_check(path: Path, *, now: datetime) -> Stamped | str:
    return _stamped(path, UPDATE_CHECK_SHAPE, CHECK_OUTCOMES, now)


def read_backup_result(path: Path, *, now: datetime) -> Stamped | str:
    return _stamped(path, BACKUP_RESULT_SHAPE, BACKUP_OUTCOMES, now)


def read_restore_test_result(path: Path, *, now: datetime) -> Stamped | str:
    return _stamped(path, RESTORE_TEST_SHAPE, RESTORE_TEST_OUTCOMES, now)


def read_update_result(path: Path, *, now: datetime) -> UpdateResult | str:
    found = read_pairs(path, UPDATE_RESULT_SHAPE)
    if isinstance(found, str):
        return found
    minutes = _minutes_ago(found["time"], now)
    if minutes is None:
        return UNKNOWN
    return UpdateResult(minutes, found["outcome"], found["from"], found["to"], found["step"],
                        found["restored"] == "yes")


def read_update_available(path: Path) -> str:
    """The release tag in ``update-available`` (one line, ``vN.N.N``); "never" if no file; else "unknown"."""
    try:
        text = _read_text(path)
    except ValueError:
        return UNKNOWN
    if text is None:
        return NEVER
    tag = text.removesuffix("\n")
    return tag if text.endswith("\n") and release_key(tag) is not None else UNKNOWN


def newest_release(available: str, check: Stamped | str) -> str:
    """What the card calls "the newest release found": the tag, or "none" when no release tag was found."""
    if release_key(available) is not None:
        return available
    if available == NEVER and isinstance(check, Stamped) and check.outcome == "no_tags":
        return NONE
    return UNKNOWN


def count_backups(folder: Path) -> int | None:
    """How many dumps are in the folder: plain files named exactly as ops/backup.sh names them. A folder that
    isn't there holds none; one that can't be read is None. Names are counted, never kept."""
    try:
        with os.scandir(folder) as entries:
            return sum(1 for entry in entries
                       if _BACKUP_NAME.fullmatch(entry.name) and entry.is_file(follow_symlinks=False))
    except FileNotFoundError:
        return 0
    except OSError:
        return None


def request_waiting(path: Path) -> bool:
    """Whether a request is lying there (a link counts: root removes whatever is there)."""
    return os.path.lexists(path)


def valid_request(text: str) -> bool:
    return text == "check" or _UPDATE_REQUEST.fullmatch(text) is not None


def write_update_request(path: Path, text: str) -> None:
    """Write the request (one line) so that root sees all of it or none. Raises ValueError for any other text,
    and OSError when the file can't be written."""
    if not valid_request(text):
        raise ValueError("not a request")
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".update-request.")
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(text + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o640)  # the owner and root (the group is the app's own)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
