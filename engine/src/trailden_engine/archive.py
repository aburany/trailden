"""Safe unpacking of an export ZIP (Strava, Garmin) into a new folder.

The ZIP is untrusted, even when it is your own export: the unpacker never runs, imports or evaluates
anything from it and never lets an entry write outside the target. It refuses, with a fixed code and with
nothing left behind, anything it can't be sure of (see ``ArchiveErrorCode``). Unpacking happens in a hidden
temporary folder next to the target and the finished tree is renamed into place at the very end, so a
refusal (or a crash) never leaves a half-filled target. A killed run leaves ``.partial-*`` next to the
target: ``ops/inventory.sh`` removes those.

Limits (``ArchiveLimits``) are plain constants with defaults for multi-GB exports; ``--max-*`` flags of the
command line override them. Sizes are counted three ways, because a ZIP's own header sizes can lie:

- before anything is written, from the headers (a plain "this will not fit" answer);
- while streaming, bytes actually written, shared by the ZIP and every ZIP nested in it;
- the compression ratio of one member, as bytes written over compressed bytes actually *read from the file*
  (not the header's ``compress_size``), checked once the member passed ``ratio_floor_bytes``;
- the compression ratio of the whole archive, as the bytes of the files written over the size of the ZIP on
  disk, which a header can't lie about, checked once the total passed ``total_ratio_floor_bytes``; and the
  same for the scratch copies of nested ZIPs, on their own. Many members that each stay under the per-member
  floor add up to this.

``.gz`` members are NOT unpacked: ``open_binary`` reads them through gzip with the same caps when they are
inspected, and with the run's ``GunzipBudget`` when one is given.
"""

from __future__ import annotations

import errno
import gzip
import io
import lzma
import os
import shutil
import signal
import stat
import struct
import tempfile
import threading
import unicodedata
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, BinaryIO

from trailden_engine.version import ENGINE_VERSION

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB
_CHUNK = 32 * KIB
_ZIP_MAGIC = b"PK"


class ArchiveErrorCode(StrEnum):
    # The file itself
    ARCHIVE_UNREADABLE = "archive_unreadable"  # missing, not a ZIP, or no readable central directory
    ARCHIVE_CORRUPT = "archive_corrupt"  # a member fails its CRC or its data is damaged
    ARCHIVE_UNSUPPORTED = "archive_unsupported"  # a compression method Python's zipfile can't read
    # The target folder
    TARGET_NOT_EMPTY = "target_not_empty"
    WRITE_FAILED = "write_failed"
    DISK_SPACE_LOW = "disk_space_low"
    # Names
    PATH_ABSOLUTE = "path_absolute"
    PATH_TRAVERSAL = "path_traversal"  # a ".." or "." part
    PATH_BACKSLASH = "path_backslash"
    PATH_DRIVE = "path_drive"  # "C:" at the start of a part
    PATH_INVALID = "path_invalid"  # empty name or empty part ("a//b")
    PATH_TOO_DEEP = "path_too_deep"
    NAME_CONTROL_CHARACTER = "name_control_character"
    NAME_TOO_LONG = "name_too_long"
    NAME_NOT_UTF8 = "name_not_utf8"  # flagged UTF-8 but is not
    # Entries
    ENTRY_SYMLINK = "entry_symlink"
    ENTRY_SPECIAL = "entry_special"  # a device, pipe or socket
    ENTRY_ENCRYPTED = "entry_encrypted"
    ENTRY_DUPLICATE = "entry_duplicate"
    ENTRY_CASE_COLLISION = "entry_case_collision"  # two names that differ only in case or Unicode form
    ENTRY_CONFLICT = "entry_conflict"  # a name that is both a file and a folder
    # Sizes
    TOO_MANY_MEMBERS = "too_many_members"
    TOTAL_TOO_LARGE = "total_too_large"
    MEMBER_TOO_LARGE = "member_too_large"
    RATIO_TOO_HIGH = "ratio_too_high"
    SIZE_MISMATCH = "size_mismatch"  # a header size that does not match the data
    NESTING_TOO_DEEP = "nesting_too_deep"
    GUNZIP_BUDGET_SPENT = "gunzip_budget_spent"  # reading .gz files after the unpacking (GunzipBudget)
    INTERNAL = "internal_error"


# What each code means in plain words, and the command line flag that raises its limit (if it is a limit).
RULES: Mapping[ArchiveErrorCode, tuple[str, str | None]] = {
    ArchiveErrorCode.ARCHIVE_UNREADABLE: ("the file is missing or is not a readable ZIP", None),
    ArchiveErrorCode.ARCHIVE_CORRUPT: ("a member of the ZIP is damaged (wrong checksum or data)", None),
    ArchiveErrorCode.ARCHIVE_UNSUPPORTED: ("a member uses a compression method that is not supported", None),
    ArchiveErrorCode.TARGET_NOT_EMPTY: ("the target folder exists and is not empty", None),
    ArchiveErrorCode.WRITE_FAILED: ("a file or folder could not be written", None),
    ArchiveErrorCode.DISK_SPACE_LOW: ("there is not enough free disk space for the unpacked files",
                                      "--max-total-gb"),
    ArchiveErrorCode.PATH_ABSOLUTE: ("a member name starts with a slash", None),
    ArchiveErrorCode.PATH_TRAVERSAL: ("a member name goes up a folder ('..') or contains a '.' part", None),
    ArchiveErrorCode.PATH_BACKSLASH: ("a member name contains a backslash", None),
    ArchiveErrorCode.PATH_DRIVE: ("a member name starts with a drive letter", None),
    ArchiveErrorCode.PATH_INVALID: ("a member name is empty or has an empty part", None),
    ArchiveErrorCode.PATH_TOO_DEEP: ("a member name has too many folder levels", None),
    ArchiveErrorCode.NAME_CONTROL_CHARACTER: ("a member name contains a control character", None),
    ArchiveErrorCode.NAME_TOO_LONG: ("a member name is longer than the filesystem allows", None),
    ArchiveErrorCode.NAME_NOT_UTF8: ("a member name is marked UTF-8 but is not valid UTF-8", None),
    ArchiveErrorCode.ENTRY_SYMLINK: ("the ZIP holds a symbolic link", None),
    ArchiveErrorCode.ENTRY_SPECIAL: ("the ZIP holds a device, pipe or socket entry", None),
    ArchiveErrorCode.ENTRY_ENCRYPTED: ("a member is encrypted", None),
    ArchiveErrorCode.ENTRY_DUPLICATE: ("two members have the same name", None),
    ArchiveErrorCode.ENTRY_CASE_COLLISION: ("two members differ only in upper/lower case", None),
    ArchiveErrorCode.ENTRY_CONFLICT: ("a name is both a file and a folder", None),
    ArchiveErrorCode.TOO_MANY_MEMBERS: ("the ZIP holds more members than the limit", "--max-members"),
    ArchiveErrorCode.TOTAL_TOO_LARGE: ("the unpacked files add up to more than the limit", "--max-total-gb"),
    ArchiveErrorCode.MEMBER_TOO_LARGE: ("one member is larger than the limit", "--max-member-gb"),
    ArchiveErrorCode.RATIO_TOO_HIGH: ("a member is compressed far more than any real file (zip bomb?)",
                                      "--max-ratio"),
    ArchiveErrorCode.SIZE_MISMATCH: ("a member's real size differs from the size in its header", None),
    ArchiveErrorCode.NESTING_TOO_DEEP: ("ZIPs inside ZIPs go deeper than the limit", None),
    ArchiveErrorCode.GUNZIP_BUDGET_SPENT: ("the .gz files read so far gave more bytes than the limit for the "
                                           "whole run (the ratio limit times the size of the ZIP)",
                                           "--max-ratio"),
    ArchiveErrorCode.INTERNAL: ("an unexpected failure (the class name is in 'cause_type')", None),
}


class ArchiveError(Exception):
    """A refusal with a fixed code. Safe to show and to paste: whole numbers and fixed words only."""

    def __init__(self, code: ArchiveErrorCode, counts: Mapping[str, int] | None = None,
                 cause: BaseException | None = None) -> None:
        clean: dict[str, int] = {}
        for key, value in (counts or {}).items():
            if not key.isidentifier() or type(value) is not int:
                raise TypeError("ArchiveError counts must be identifier names with int values")
            clean[key] = value
        self.code = code
        self.counts = clean
        self.cause_type = type(cause).__name__ if cause is not None else None
        super().__init__(self._text())

    def _text(self) -> str:
        parts = [self.code.value]
        if self.counts:
            parts.append(", ".join(f"{k}={v}" for k, v in sorted(self.counts.items())))
        if self.cause_type:
            parts.append(f"cause {self.cause_type}")
        return "; ".join(parts)

    def report(self) -> dict[str, object]:
        rule, flag = RULES[self.code]
        return {
            "error": self.code.value,
            "rule": rule,
            "raise_with": flag,
            "counts": dict(sorted(self.counts.items())),
            "cause_type": self.cause_type,
            "engine_version": ENGINE_VERSION,
        }


@dataclass(frozen=True)
class ArchiveLimits:
    """The refusal limits. Defaults suit multi-GB exports (Strava with media, a Garmin full export)."""

    max_members: int = 250_000  # entries of the ZIP and of every ZIP inside it, folders included
    max_total_bytes: int = 64 * GIB  # bytes written to disk over the whole unpacking
    max_member_bytes: int = 8 * GIB  # one member, unpacked (also the cap for reading one .gz)
    max_ratio: int = 200  # unpacked bytes per compressed byte actually read
    ratio_floor_bytes: int = 16 * MIB  # the ratio is only judged for members above this size
    total_ratio_floor_bytes: int = 256 * MIB  # ... and for the whole archive once it wrote this much
    max_depth: int = 3  # ZIPs inside ZIPs: the export, and 3 levels inside it
    max_component_bytes: int = 255  # one name part, UTF-8 (the usual filesystem limit)
    max_path_bytes: int = 1024
    max_path_parts: int = 32
    free_space_reserve_bytes: int = 1 * GIB  # left free after unpacking

    def with_overrides(self, *, members: int | None = None, total_gb: int | None = None,
                       member_gb: int | None = None, ratio: int | None = None) -> ArchiveLimits:
        changes: dict[str, int] = {}
        if members is not None:
            changes["max_members"] = members
        if total_gb is not None:
            changes["max_total_bytes"] = total_gb * GIB
        if member_gb is not None:
            changes["max_member_bytes"] = member_gb * GIB
        if ratio is not None:
            changes["max_ratio"] = ratio
        return ArchiveLimits(**{**asdict(self), **changes})


DEFAULT_LIMITS = ArchiveLimits()


@dataclass
class UnpackResult:
    members: int = 0  # entries seen, folders included, in every ZIP
    files: int = 0
    folders: int = 0
    nested_archives: int = 0
    deepest_nesting: int = 0  # 0 = no ZIP inside the ZIP
    bytes_written: int = 0
    highest_ratio: int = 0
    names_not_utf8: int = 0  # names the ZIP did not mark as UTF-8 and that are not UTF-8 either
    nested_unreadable: int = 0  # ZIPs inside the ZIP that could not be read: kept as ordinary files


@dataclass
class _Entry:
    info: zipfile.ZipInfo
    parts: tuple[str, ...]
    is_dir: bool
    nested: bool  # a ".zip" member: unpacked into a folder of its own


@dataclass
class _Context:
    limits: ArchiveLimits
    result: UnpackResult = field(default_factory=UnpackResult)
    depth: int = 0
    declared_bytes: int = 0
    scratch: Path | None = None
    scratch_counter: int = 0
    archive_bytes: int = 0  # the size of the ZIP on disk (the outermost one)
    scratch_written: int = 0  # bytes written to scratch copies of nested ZIPs (not files of the export)

    def error(self, code: ArchiveErrorCode, counts: Mapping[str, int] | None = None,
              cause: BaseException | None = None) -> ArchiveError:
        base = {"depth": self.depth, "members_seen": self.result.members}
        return ArchiveError(code, {**base, **(counts or {})}, cause)


def _mb(size: int) -> int:
    return size // 1_000_000


# ------------------------------------------------------------------ the public entry point


def unpack(archive: Path, into: Path, limits: ArchiveLimits = DEFAULT_LIMITS) -> UnpackResult:
    """Unpack ``archive`` into the new, empty folder ``into``. Raises ``ArchiveError`` and nothing else;
    on any failure ``into`` is exactly as it was and nothing is left next to it."""
    workspace: Path | None = None
    try:
        _check_target(into)
        into.parent.mkdir(parents=True, exist_ok=True)
        workspace = Path(_make_workspace(into.parent))
        tree, scratch = workspace / "tree", workspace / "scratch"
        tree.mkdir(mode=0o750)
        scratch.mkdir(mode=0o750)
        context = _Context(limits, scratch=scratch)
        _unpack_zip(archive, tree, context)
        # Renaming a folder onto an empty folder replaces it in one step, so when the rename fails the
        # caller's empty folder is still there, exactly as it was.
        os.rename(tree, into)
        shutil.rmtree(workspace, ignore_errors=True)
        return context.result
    except ArchiveError:
        _discard(workspace)
        raise
    except OSError as exc:
        _discard(workspace)
        raise ArchiveError(ArchiveErrorCode.WRITE_FAILED, cause=exc) from exc
    except BaseException as exc:
        _discard(workspace)
        if isinstance(exc, KeyboardInterrupt | SystemExit):
            raise
        raise ArchiveError(ArchiveErrorCode.INTERNAL, cause=exc) from exc


def _make_workspace(parent: Path) -> str:
    return tempfile.mkdtemp(prefix=".partial-", dir=parent)


_STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def _discard(workspace: Path | None) -> None:
    """Remove the hidden workspace. SIGTERM, SIGINT and SIGHUP are ignored while it is removed, so a second
    stop (systemd stopping the unit again, Ctrl-C twice) cannot cut the removal short and leave the folder
    (review 1-4, A7). A removal that still fails leaves it; the command line says so
    (``partial_folder_left``)."""
    if workspace is None:
        return
    with _stop_signals_ignored():
        shutil.rmtree(workspace, ignore_errors=True)


@contextmanager
def _stop_signals_ignored() -> Iterator[None]:
    if threading.current_thread() is not threading.main_thread():  # a handler can only be set there
        yield
        return
    previous: dict[signal.Signals, Any] = {}
    try:
        for number in _STOP_SIGNALS:
            previous[number] = signal.signal(number, signal.SIG_IGN)
        yield
    finally:
        for number, handler in previous.items():
            if handler is not None:  # None: a handler not set from Python, which can't be put back
                signal.signal(number, handler)


def _check_target(into: Path) -> None:
    if into.is_symlink():
        raise ArchiveError(ArchiveErrorCode.TARGET_NOT_EMPTY)
    if not into.exists():
        return
    if not into.is_dir():
        raise ArchiveError(ArchiveErrorCode.TARGET_NOT_EMPTY)
    with os.scandir(into) as entries:
        if any(True for _ in entries):
            raise ArchiveError(ArchiveErrorCode.TARGET_NOT_EMPTY)


# ------------------------------------------------------------------ one ZIP (and the ZIPs inside it)


def _unpack_zip(path: Path, dest: Path, context: _Context) -> None:
    _precheck_central_directory(path, context)
    if context.depth == 0:
        try:
            context.archive_bytes = path.stat().st_size
        except OSError as exc:
            raise context.error(ArchiveErrorCode.ARCHIVE_UNREADABLE, cause=exc) from exc
    zf = _open_zip(path, context)
    with zf:
        entries = _plan(zf, context)
        _check_space(dest, context, sum(e.info.file_size for e in entries if not e.is_dir))
        for entry in entries:
            target = dest.joinpath(*entry.parts)
            if entry.is_dir:
                context.result.folders += 1
                _make_dirs(target, context)
                continue
            _make_dirs(target.parent, context)
            if entry.nested:
                _unpack_nested(zf, entry, target, context)
            else:
                _copy_member(zf, entry.info, target, context)
                context.result.files += 1


def _open_zip(path: Path, context: _Context) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(path)
    except UnicodeDecodeError as exc:
        raise context.error(ArchiveErrorCode.NAME_NOT_UTF8, cause=exc) from exc
    except NotImplementedError as exc:
        raise context.error(ArchiveErrorCode.ARCHIVE_UNSUPPORTED, cause=exc) from exc
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, ValueError, struct.error, zlib.error,
            OSError) as exc:
        # The messages hold file names; only the class name is kept.
        raise context.error(ArchiveErrorCode.ARCHIVE_UNREADABLE, cause=exc) from exc


_EOCD = struct.Struct("<4sHHHHIIH")  # the end-of-central-directory record
_ZIP64_LOCATOR = struct.Struct("<4sLQL")
_ZIP64_RECORD_SIZE = 56
_ENTRY_BYTES = 300  # what a directory entry may take on average (46 bytes of header and a name of ~100)


def _read_end_claims(handle: BinaryIO, size: int) -> tuple[int, int]:
    """The number of entries and the bytes of central directory a ZIP claims, read the way ``zipfile`` reads
    them (``zipfile._EndRecData``): the last end record in the final 64 KB, then, whenever the ZIP64 locator
    stands right before it (not only when the plain record says 0xFFFF), the ZIP64 end record, which
    overrides the plain one. Where ``zipfile`` would look in more than one place, every place is read and the
    larger claim wins. Nothing is validated here: ``zipfile`` does that, and refuses what is wrong."""
    tail_size = min(size, _EOCD.size + 65536)
    handle.seek(size - tail_size)
    tail = handle.read(tail_size)
    position = tail.rfind(b"PK\x05\x06")
    if position < 0 or len(tail) - position < _EOCD.size:
        raise ValueError("no end record")
    end_at = size - tail_size + position
    _, _, _, _, entries, directory_bytes, _, _ = _EOCD.unpack(tail[position:position + _EOCD.size])
    records: list[tuple[int, int]] = []
    locator_at = end_at - _ZIP64_LOCATOR.size
    if locator_at >= 0:
        handle.seek(locator_at)
        locator = handle.read(_ZIP64_LOCATOR.size)
        if len(locator) == _ZIP64_LOCATOR.size and locator[:4] == b"PK\x06\x07":
            _, _, record_at, _ = _ZIP64_LOCATOR.unpack(locator)
            # where the locator says the record is, and where zipfile falls back to look for it
            for at in (record_at, locator_at - _ZIP64_RECORD_SIZE):
                if not 0 <= at <= size - _ZIP64_RECORD_SIZE:
                    continue
                handle.seek(at)
                record = handle.read(_ZIP64_RECORD_SIZE)
                if len(record) == _ZIP64_RECORD_SIZE and record[:4] == b"PK\x06\x06":
                    records.append(struct.unpack("<QQ", record[32:48]))
    # A plain number that is all ones means "see the ZIP64 record": it is not a claim in itself.
    plain_entries = 0 if entries == 0xFFFF and records else entries
    plain_bytes = 0 if directory_bytes == 0xFFFFFFFF and records else directory_bytes
    entries = max([plain_entries, *(count for count, _ in records)])
    return entries, max([plain_bytes, *(raw for _, raw in records)])


def _precheck_central_directory(path: Path, context: _Context) -> None:
    """Refuse a ZIP that claims too many members before Python parses its (possibly huge) directory."""
    limits = context.limits
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            total, directory_size = _read_end_claims(handle, size)
    except (OSError, ValueError, struct.error) as exc:
        raise context.error(ArchiveErrorCode.ARCHIVE_UNREADABLE, cause=exc) from exc
    if context.result.members + total > limits.max_members \
            or directory_size > limits.max_members * _ENTRY_BYTES + MIB:
        raise context.error(ArchiveErrorCode.TOO_MANY_MEMBERS, {
            "limit": limits.max_members, "claimed": min(total, 2**31),
            "directory_mb": min(directory_size // 1_000_000, 2**31)})


# ------------------------------------------------------------------ checking every entry first


def _plan(zf: zipfile.ZipFile, context: _Context) -> list[_Entry]:
    """Check every entry of one ZIP (names, types, sizes) before anything is written."""
    limits, result = context.limits, context.result
    registry: dict[tuple[int, str], _Node] = {}
    entries: list[_Entry] = []
    declared = 0
    for info in zf.infolist():
        name, not_utf8 = _decoded_name(info)
        if not_utf8:
            result.names_not_utf8 += 1
        parts, is_dir = _split_name(name, context)
        _check_type(info, context)
        nested = not is_dir and parts[-1].lower().endswith(".zip")
        if not is_dir:
            if info.file_size > limits.max_member_bytes:
                raise context.error(ArchiveErrorCode.MEMBER_TOO_LARGE, {
                    "limit_mb": _mb(limits.max_member_bytes), "member_mb": _mb(info.file_size)})
            declared += info.file_size
            if context.declared_bytes + declared > limits.max_total_bytes:
                raise context.error(ArchiveErrorCode.TOTAL_TOO_LARGE, {
                    "limit_mb": _mb(limits.max_total_bytes),
                    "declared_mb": _mb(context.declared_bytes + declared)})
            if info.file_size >= limits.ratio_floor_bytes \
                    and info.file_size > max(info.compress_size, 1) * limits.max_ratio:
                ratio = info.file_size // max(info.compress_size, 1)
                raise context.error(ArchiveErrorCode.RATIO_TOO_HIGH, {
                    "limit": limits.max_ratio, "ratio": min(ratio, 10**9), "member_mb": _mb(info.file_size)})
        _claim(registry, parts, "dir" if is_dir else ("nested" if nested else "file"), context)
        entries.append(_Entry(info, parts, is_dir, nested))
    context.declared_bytes += declared
    return entries


def _decoded_name(info: zipfile.ZipInfo) -> tuple[str, bool]:
    """The member's name as text, and whether it is not UTF-8.

    Python decodes a name without the UTF-8 flag as cp437, which never fails; many tools write plain UTF-8
    without the flag, so that is tried first. A name that is neither is kept as cp437 and counted.
    """
    name = info.filename
    if info.flag_bits & 0x800 or name.isascii():
        return name, False
    try:
        return name.encode("cp437").decode("utf-8"), False
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name, True


def _split_name(name: str, context: _Context) -> tuple[tuple[str, ...], bool]:
    limits = context.limits
    if not name:
        raise context.error(ArchiveErrorCode.PATH_INVALID)
    if "\\" in name:
        raise context.error(ArchiveErrorCode.PATH_BACKSLASH)
    if name.startswith("/"):
        raise context.error(ArchiveErrorCode.PATH_ABSOLUTE)
    is_dir = name.endswith("/")
    parts = tuple(name[:-1].split("/") if is_dir else name.split("/"))
    for part in parts:
        if part == "":
            raise context.error(ArchiveErrorCode.PATH_INVALID)
        if part in (".", ".."):
            raise context.error(ArchiveErrorCode.PATH_TRAVERSAL)
        if len(part) >= 2 and part[1] == ":" and part[0].isascii() and part[0].isalpha():
            raise context.error(ArchiveErrorCode.PATH_DRIVE)
        for character in part:
            if _is_unsafe_character(character):
                raise context.error(ArchiveErrorCode.NAME_CONTROL_CHARACTER)
        try:
            encoded = part.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise context.error(ArchiveErrorCode.NAME_CONTROL_CHARACTER, cause=exc) from exc
        if len(encoded) > limits.max_component_bytes:
            raise context.error(ArchiveErrorCode.NAME_TOO_LONG, {"limit": limits.max_component_bytes})
    if len(parts) > limits.max_path_parts:
        raise context.error(ArchiveErrorCode.PATH_TOO_DEEP, {"limit": limits.max_path_parts})
    if len(name.encode("utf-8")) > limits.max_path_bytes:
        raise context.error(ArchiveErrorCode.NAME_TOO_LONG, {"limit": limits.max_path_bytes})
    return parts, is_dir


_BIDI_CONTROLS = frozenset("‎‏‪‫‬‭‮⁦⁧⁨⁩")


def _is_unsafe_character(character: str) -> bool:
    """Control characters (also C1, line and paragraph separators), lone surrogates and the characters
    that make a name display differently from what it is (right-to-left overrides)."""
    return unicodedata.category(character) in {"Cc", "Cs", "Zl", "Zp"} or character in _BIDI_CONTROLS


def _check_type(info: zipfile.ZipInfo, context: _Context) -> None:
    if info.flag_bits & 0x1:  # bit 6 (strong encryption) always comes with bit 0
        raise context.error(ArchiveErrorCode.ENTRY_ENCRYPTED)
    if info.create_system != 3:  # only Unix ZIPs carry a file type in the attributes
        return
    kind = stat.S_IFMT((info.external_attr >> 16) & 0xFFFF)
    if kind == stat.S_IFLNK:
        raise context.error(ArchiveErrorCode.ENTRY_SYMLINK)
    if kind in (stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK):
        raise context.error(ArchiveErrorCode.ENTRY_SPECIAL)
    if kind == stat.S_IFDIR and not info.is_dir():
        raise context.error(ArchiveErrorCode.ENTRY_SPECIAL)


@dataclass
class _Node:
    """One folder or file of the tree the ZIP's names make: its own spelling and kind, no path."""

    spelling: str
    kind: str  # "dir", "file" or "nested"
    ident: int


def _claim(registry: dict[tuple[int, str], _Node], parts: tuple[str, ...], kind: str,
           context: _Context) -> None:
    """Walk the names of one entry down the tree of everything seen so far, making what is new.

    A name is looked up by its parent folder and its own normalised part (NFC + case folding), so the tree
    holds each folder once however many entries it has, and refuses names that collide on a filesystem that
    ignores case or Unicode form (the NAS dataset may be one), and a name used as a file and as a folder.
    Every path that is new counts as a member of the ZIP, a folder the ZIP only implies too."""
    result, limit = context.result, context.limits.max_members
    parent = 0
    for depth, part in enumerate(parts):
        last = depth == len(parts) - 1
        part_kind = kind if last else "dir"
        key = (parent, unicodedata.normalize("NFC", part).casefold())
        node = registry.get(key)
        if node is None:
            node = registry[key] = _Node(part, part_kind, len(registry) + 1)
            result.members += 1
            if result.members > limit:
                raise context.error(ArchiveErrorCode.TOO_MANY_MEMBERS, {"limit": limit})
        elif node.spelling != part:
            raise context.error(ArchiveErrorCode.ENTRY_CASE_COLLISION)
        elif node.kind == "dir" and part_kind == "dir":
            pass
        elif node.kind != "dir" and part_kind != "dir":
            raise context.error(ArchiveErrorCode.ENTRY_DUPLICATE)
        else:
            raise context.error(ArchiveErrorCode.ENTRY_CONFLICT)
        parent = node.ident


def _check_space(dest: Path, context: _Context, declared: int) -> None:
    free = shutil.disk_usage(dest).free
    needed = declared + context.limits.free_space_reserve_bytes
    if free < needed:
        raise context.error(ArchiveErrorCode.DISK_SPACE_LOW, {"needed_mb": _mb(needed), "free_mb": _mb(free)})


# ------------------------------------------------------------------ writing


def _make_dirs(path: Path, context: _Context) -> None:
    try:
        os.makedirs(path, mode=0o750, exist_ok=True)
    except OSError as exc:
        raise context.error(ArchiveErrorCode.WRITE_FAILED, cause=exc) from exc


def _copy_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path, context: _Context,
                 scratch: bool = False) -> None:
    limits, result = context.limits, context.result
    written = 0
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(target, flags, 0o640)
    except OSError as exc:
        raise context.error(ArchiveErrorCode.WRITE_FAILED, cause=exc) from exc
    # The ZIP's side (opening and reading the member) and ours (writing the file) fail with the same OSError,
    # so each is caught where it happens: a damaged member is not a failed write (review 1-4, A8).
    with _writing(context), os.fdopen(handle, "wb") as out:
        with _reading(context):
            source = zf.open(info)
        with source:
            while True:
                with _reading(context):
                    chunk = source.read(_CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                result.bytes_written += len(chunk)
                if scratch:
                    context.scratch_written += len(chunk)
                if result.bytes_written > limits.max_total_bytes:
                    raise context.error(ArchiveErrorCode.TOTAL_TOO_LARGE, {
                        "limit_mb": _mb(limits.max_total_bytes), "written_mb": _mb(result.bytes_written)})
                if written > limits.max_member_bytes:
                    raise context.error(ArchiveErrorCode.MEMBER_TOO_LARGE, {
                        "limit_mb": _mb(limits.max_member_bytes), "member_mb": _mb(written)})
                if written > info.file_size:
                    raise context.error(ArchiveErrorCode.SIZE_MISMATCH)
                if written >= limits.ratio_floor_bytes:
                    _judge_ratio(zf, info, written, context)
                _judge_total_ratio(context)
                out.write(chunk)
            _note_ratio(zf, info, written, context)
    if written != info.file_size:
        raise context.error(ArchiveErrorCode.SIZE_MISMATCH)


# What reading a member can raise when the ZIP is damaged: zipfile's own errors, the decompressors' (bzip2
# says OSError "Invalid data stream", lzma its own LZMAError), a seek to a bad offset (OSError), and a local
# header whose copy of the name is marked UTF-8 and is not (the name in the directory is the one checked).
_DAMAGED = (zipfile.BadZipFile, zlib.error, EOFError, OSError, UnicodeDecodeError, lzma.LZMAError)


@contextmanager
def _reading(context: _Context) -> Iterator[None]:
    """Turns an error of opening or reading a member (the ZIP's side) into its code."""
    try:
        yield
    except NotImplementedError as exc:
        raise context.error(ArchiveErrorCode.ARCHIVE_UNSUPPORTED, cause=exc) from exc
    except RuntimeError as exc:  # "File is encrypted, password required"
        raise context.error(ArchiveErrorCode.ENTRY_ENCRYPTED, cause=exc) from exc
    except _DAMAGED as exc:
        raise context.error(ArchiveErrorCode.ARCHIVE_CORRUPT, cause=exc) from exc


@contextmanager
def _writing(context: _Context) -> Iterator[None]:
    """Turns an error of writing the file (our side: the disk, a file size limit) into its code."""
    try:
        yield
    except OSError as exc:
        code = ArchiveErrorCode.DISK_SPACE_LOW if exc.errno == errno.ENOSPC else ArchiveErrorCode.WRITE_FAILED
        raise context.error(code, cause=exc) from exc


def _consumed(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> int:
    """Compressed bytes read from the file for this member so far: the file position minus where the
    member starts. (The header's ``compress_size`` can lie, the position can't.) It runs ahead of the real
    consumption by up to one read chunk."""
    fp = zf.fp
    if fp is None:  # pragma: no cover - the ZIP is open while a member is read
        return max(info.compress_size, 1)
    return max(fp.tell() - info.header_offset, 1)


def _judge_ratio(zf: zipfile.ZipFile, info: zipfile.ZipInfo, written: int, context: _Context) -> None:
    ratio = written // _consumed(zf, info)
    if ratio > context.limits.max_ratio:
        raise context.error(ArchiveErrorCode.RATIO_TOO_HIGH, {
            "limit": context.limits.max_ratio, "ratio": min(ratio, 10**9), "member_mb": _mb(written)})


def _judge_total_ratio(context: _Context) -> None:
    """The ratio of the whole archive, over the size of the ZIP on disk, judged twice: for the files written
    so far, and on its own for the scratch copies of nested ZIPs (a ZIP of ZIPs of empty, padded ZIPs writes
    nothing but scratch copies; review 1-4, A5). Each is judged once it passed the floor. Many members that
    each stay under the per-member floor add up here. The two are kept apart so that a real nested ZIP, whose
    scratch copy and files both count, is not judged on twice its bytes."""
    limits = context.limits
    files = context.result.bytes_written - context.scratch_written
    for written, key in ((files, "total_mb"), (context.scratch_written, "nested_mb")):
        if written >= limits.total_ratio_floor_bytes:
            ratio = written // max(context.archive_bytes, 1)
            if ratio > limits.max_ratio:
                raise context.error(ArchiveErrorCode.RATIO_TOO_HIGH, {
                    "limit": limits.max_ratio, "ratio": min(ratio, 10**9), key: _mb(written)})


def _note_ratio(zf: zipfile.ZipFile, info: zipfile.ZipInfo, written: int, context: _Context) -> None:
    if written >= 64 * KIB:
        context.result.highest_ratio = max(context.result.highest_ratio, written // _consumed(zf, info))
        if written >= context.limits.ratio_floor_bytes:
            _judge_ratio(zf, info, written, context)


# What a ZIP inside the ZIP may fail with and still be kept as an ordinary file: it can't be read, and nothing
# that was read of it is unsafe. Names (also one that is not UTF-8), entry types, limits and our own failures
# (a write, the disk) still refuse the whole archive.
_UNREADABLE_INSIDE = frozenset({
    ArchiveErrorCode.ARCHIVE_UNREADABLE, ArchiveErrorCode.ARCHIVE_CORRUPT,
    ArchiveErrorCode.ARCHIVE_UNSUPPORTED, ArchiveErrorCode.ENTRY_ENCRYPTED, ArchiveErrorCode.SIZE_MISMATCH,
})


def _unpack_nested(zf: zipfile.ZipFile, entry: _Entry, target: Path, context: _Context) -> None:
    """A ".zip" member: written to a scratch file, then unpacked into a folder named like the member. One that
    turns out not to be a ZIP, or a ZIP that can't be read (``_UNREADABLE_INSIDE``), is kept as an ordinary
    file."""
    assert context.scratch is not None
    context.scratch_counter += 1
    scratch_file = context.scratch / f"nested-{context.scratch_counter}.zip"
    _copy_member(zf, entry.info, scratch_file, context, scratch=True)
    with scratch_file.open("rb") as handle:
        magic = handle.read(2)
    if magic != _ZIP_MAGIC:  # a file called .zip that is not one: kept as an ordinary file
        _keep_as_file(scratch_file, target, entry, context)
        return
    if context.depth + 1 > context.limits.max_depth:
        raise context.error(ArchiveErrorCode.NESTING_TOO_DEEP, {"limit": context.limits.max_depth})
    before = (context.result.files, context.result.folders, context.result.nested_archives,
              context.result.deepest_nesting)
    context.result.nested_archives += 1
    context.result.deepest_nesting = max(context.result.deepest_nesting, context.depth + 1)
    _make_dirs(target, context)
    outer_depth = context.depth
    context.depth = outer_depth + 1
    try:
        _unpack_zip(scratch_file, target, context)
    except ArchiveError as error:
        if error.code not in _UNREADABLE_INSIDE:
            raise
        # A damaged ZIP inside the export (review 1-4, A6): what was unpacked of it goes, the ZIP itself stays
        # as a file and is counted. Members seen and bytes written stay counted: the limits are about work
        # done.
        context.depth = outer_depth
        shutil.rmtree(target)
        (context.result.files, context.result.folders, context.result.nested_archives,
         context.result.deepest_nesting) = before
        context.result.nested_unreadable += 1
        _keep_as_file(scratch_file, target, entry, context)
        return
    finally:
        context.depth = outer_depth
    scratch_file.unlink()


def _keep_as_file(scratch_file: Path, target: Path, entry: _Entry, context: _Context) -> None:
    os.replace(scratch_file, target)
    context.scratch_written -= entry.info.file_size  # it is a file of the export after all
    context.result.files += 1


# ------------------------------------------------------------------ reading a member that is a .gz


class GunzipBudget:
    """How many bytes a run may read out of .gz files, all of them together: ``max_ratio`` times the size of
    the ZIP, and at least ``total_ratio_floor_bytes`` (the same rule as for the bytes written). A .gz member
    costs a few hundred bytes in the ZIP and gives up to 16 MiB before its own ratio is judged, and the
    inventory reads a file more than once; without a budget, a ZIP of 1.5 MB kept a run busy for hours
    (review 1-4, A4). Each read that comes after the budget is spent raises ``gunzip_budget_spent``; the read
    that crosses it still finishes."""

    def __init__(self, archive_bytes: int, limits: ArchiveLimits) -> None:
        self.limit = max(limits.total_ratio_floor_bytes, limits.max_ratio * archive_bytes)
        self.used = 0

    @property
    def spent(self) -> bool:
        return self.used >= self.limit

    def charge(self, count: int) -> None:
        self.used += count

    def error(self) -> ArchiveError:
        return ArchiveError(ArchiveErrorCode.GUNZIP_BUDGET_SPENT, {"limit_mb": _mb(self.limit)})


class _BoundedGzip(io.RawIOBase):
    """A gzip file read with the same caps as unpacking: bytes out, and bytes out per compressed byte read;
    and, when one is given, the budget of the whole run."""

    def __init__(self, path: Path, limits: ArchiveLimits, budget: GunzipBudget | None = None) -> None:
        super().__init__()
        self._raw = path.open("rb")
        self._gz = gzip.GzipFile(fileobj=self._raw)
        self._limits = limits
        self._budget = budget
        self._out = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        if self._budget is not None and self._budget.spent:
            raise self._budget.error()
        try:
            data = self._gz.read(len(buffer))
        except (OSError, EOFError, zlib.error) as exc:
            raise ArchiveError(ArchiveErrorCode.ARCHIVE_CORRUPT, cause=exc) from exc
        count = len(data)
        buffer[:count] = data
        self._out += count
        if self._budget is not None:
            self._budget.charge(count)
        limits = self._limits
        if self._out > limits.max_member_bytes:
            raise ArchiveError(ArchiveErrorCode.MEMBER_TOO_LARGE, {"limit_mb": _mb(limits.max_member_bytes)})
        if self._out >= limits.ratio_floor_bytes and self._out // max(self._raw.tell(), 1) > limits.max_ratio:
            raise ArchiveError(ArchiveErrorCode.RATIO_TOO_HIGH, {"limit": limits.max_ratio})
        return count

    def close(self) -> None:
        try:
            self._gz.close()
            self._raw.close()
        finally:
            super().close()


def open_binary(path: Path, limits: ArchiveLimits = DEFAULT_LIMITS,
                budget: GunzipBudget | None = None) -> BinaryIO:
    """The bytes of a file, gunzipped when it starts with the gzip magic. A .gz is never written to disk.
    Raises ``ArchiveError`` while reading when a cap (or the ``budget``, if given) is passed; ``OSError`` if
    it can't be opened."""
    handle = path.open("rb")
    try:
        magic = handle.read(2)
    except OSError:
        handle.close()
        raise
    if magic != b"\x1f\x8b":
        handle.seek(0)
        return handle
    handle.close()
    return io.BufferedReader(_BoundedGzip(path, limits, budget))
