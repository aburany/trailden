"""Walking an unpacked export and building its inventory.

One bad file never stops the run: it is counted under a fixed code and the walk goes on. Nothing is run or
imported from the files; FIT, GPX and TCX go through the engine's own readers (with their size limits),
CSV and JSON are only parsed as text; EDF and the layout of a ResMed card are ``cardscan.py``'s.
"""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

from garmin_fit_sdk import Profile

from trailden_engine.archive import (
    DEFAULT_LIMITS,
    ArchiveError,
    ArchiveErrorCode,
    ArchiveLimits,
    GunzipBudget,
    UnpackResult,
    open_binary,
)
from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.inventory.cardscan import CardScan, rounded_mb
from trailden_engine.inventory.csvscan import CsvShape, scan_csv
from trailden_engine.inventory.jsonscan import JsonShape, PathStat, scan_json
from trailden_engine.inventory.masking import mask_path, pattern_is_safe, safe_ending
from trailden_engine.inventory.report import (
    ArchiveFacts,
    CsvGroup,
    Duplicates,
    FitMessageRow,
    FitReport,
    FitTypeRow,
    Inventory,
    JsonGroup,
    JsonPathRow,
    PatternRow,
    RepeatedName,
    TypeRow,
    XmlReport,
)
from trailden_engine.inventory.skip import ScanSkip
from trailden_engine.loading import LoadedFile, load_path
from trailden_engine.model import SourceFormat
from trailden_engine.pipeline import read_loaded
from trailden_engine.readers.fit import decode_fit, fit_file_type
from trailden_engine.structure import fit_message_structure
from trailden_engine.version import ENGINE_VERSION

_SAME_SHAPE = 0.8  # JSON files whose key paths overlap this much are one group
_HASH_CHUNK = 1024 * 1024

# What a FIT file may be to be decoded. A real activity is some hundred KB (an ultra at 1 Hz a few MB); the
# decoder keeps every message as a Python dict, so a bigger file is counted as "too_large", not decoded.
FIT_MAX_BYTES = 32 * 1024 * 1024
FIT_MAX_MESSAGES = 500_000
XML_MAX_BYTES = 64 * 1024 * 1024  # a GPX or TCX is held as a tree of about 8 times its size (61 MB: 0.5 GB)
TOO_LARGE = "too_large"
NESTED_ZIP_UNREADABLE = "nested_zip_unreadable"  # a ZIP inside the ZIP that could not be read, kept as a file

# Groups are capped so that an archive of odd files cannot make the report (or the grouping) grow without end.
MAX_JSON_GROUPS_PER_PATTERN = 16
MAX_JSON_GROUPS = 1_000
MAX_CSV_GROUPS = 2_000

_FIT = {"fit", "fit.gz"}
_GPX = {"gpx", "gpx.gz"}
_TCX = {"tcx", "tcx.gz"}
_CSV = {"csv", "csv.gz", "tsv", "tsv.gz"}
_JSON = {"json", "json.gz"}
_EDF = {"edf"}
_UNKNOWN = {"(other)", "(none)"}
_PROFILE_FILE_TYPES = frozenset(str(name) for name in Profile["types"]["file"].values())


def fit_type_label(raw: str | None) -> str:
    """The file_id.type as it may be shown: a name from Garmin's profile, or the number of a type the
    profile does not name (that number is the thing to learn about a new kind of file)."""
    if raw is None:
        return "(no type)"
    if raw in _PROFILE_FILE_TYPES:
        return raw
    if raw.isascii() and raw.isdigit() and int(raw) <= 255:
        return f"type {int(raw)}"
    return "(other)"


@dataclass
class _MessageAgg:
    files: int = 0
    messages: int = 0
    fields: Counter[str] = field(default_factory=Counter)
    developer: int = 0


@dataclass
class _FitTypeAgg:
    files: int = 0
    messages: dict[str, _MessageAgg] = field(default_factory=dict)


@dataclass
class _CsvAgg:
    files: int = 0
    rows_min: int = 0
    rows_max: int = 0
    columns: int = 0
    other_widths: bool = False
    delimiter: str = ""
    encodings: Counter[str] = field(default_factory=Counter)
    shape: CsvShape | None = None


@dataclass
class _JsonAgg:
    files: int = 0
    paths: dict[str, PathStat] = field(default_factory=dict)
    truncated: bool = False
    depth_capped: bool = False
    nodes_capped: bool = False
    maps: int = 0
    merged_over_cap: bool = False  # files beyond the per-pattern group cap were merged into this group
    keys: set[str] = field(default_factory=set)  # the paths, kept as a set for the comparisons


@dataclass
class _JsonGroups:
    """The groups of one name pattern, found by the exact set of key paths first, and compared only with the
    few groups of the same pattern."""

    groups: list[_JsonAgg] = field(default_factory=list)
    by_signature: dict[bytes, _JsonAgg] = field(default_factory=dict)


def _round_mb(size: int) -> int:
    return (size + 500_000) // 1_000_000


class _Collector:
    def __init__(self, limits: ArchiveLimits, gunzip: GunzipBudget) -> None:
        self.limits = limits
        self.gunzip = gunzip  # bytes read out of .gz files, all of them together
        self.patterns: Counter[str] = Counter()
        self.type_files: Counter[str] = Counter()
        self.type_bytes: Counter[str] = Counter()
        self.looks_like: Counter[str] = Counter()
        self.digests: Counter[bytes] = Counter()
        self.problems: Counter[str] = Counter()
        self.folders = 0
        self.files = 0
        self.total_bytes = 0
        self.fit = FitReport()
        self.fit_types: dict[str, _FitTypeAgg] = {}
        self.gpx = XmlReport()
        self.tcx = XmlReport()
        self.card = CardScan()
        self.csv: dict[tuple[str, int, str, tuple[str, ...]], _CsvAgg] = {}
        self.csv_files_over_cap = 0  # CSV files of shapes beyond MAX_CSV_GROUPS: counted, not listed
        self.json: dict[str, _JsonGroups] = {}  # by name pattern, then by shape
        self.json_group_count = 0
        self.json_files_over_cap = 0  # JSON files of patterns beyond MAX_JSON_GROUPS: counted, not listed

    # -------------------------------------------------------------- the walk

    def walk(self, root: Path) -> None:
        for directory, names, files in _walk(root, self.problems):
            self.folders += len(names)
            self.card.folder(directory, names, [name for name, _ in files])
            for name, size in files:
                parts = (*directory, name)
                self.file(root.joinpath(*parts), parts, size)

    def file(self, path: Path, parts: tuple[str, ...], size: int) -> None:
        self.files += 1
        self.total_bytes += size
        ending = safe_ending(parts[-1])
        pattern = mask_path(parts)
        if not pattern_is_safe(pattern):
            pattern = "<unsafe name>"
        self.patterns[pattern] += 1
        self.type_files[ending] += 1
        self.type_bytes[ending] += size
        digest: bytes | None = None
        counted = False
        try:
            if ending in _FIT:
                digest = self.read_fit(path, ending)
                counted = True
            elif ending in _GPX | _TCX:
                digest = self.read_xml(path, ending)
                counted = True
            elif ending in _CSV:
                counted = self.read_csv(path, pattern)
            elif ending in _JSON:
                counted = self.read_json(path, pattern)
            elif ending in _EDF:
                self.card.edf(path, parts[-1])
            elif ending in _UNKNOWN:
                self.sniff(path)
        except (OSError, MemoryError, RecursionError, ArchiveError, ScanSkip, EngineError) as exc:
            # Whatever a handler did not catch itself: one code, never the message.
            self.problems[_code_of(exc)] += 1
            counted = True
        except Exception as exc:  # noqa: BLE001 - one odd file must never stop the run: its class name is kept
            self.problems[f"internal_error_{type(exc).__name__}"] += 1
            counted = True
        if digest is None:
            digest = self.hash(path, count_problems=not counted)
        if digest is not None:
            self.digests[digest] += 1

    # -------------------------------------------------------------- the readers

    def read_fit(self, path: Path, ending: str) -> bytes | None:
        fit = self.fit
        fit.files += 1
        fit.gzipped += ending.endswith(".gz")
        if self.gunzip.spent and _is_gzip(path):
            _bump(fit.not_readable, ArchiveErrorCode.GUNZIP_BUDGET_SPENT.value)
            return None
        try:
            loaded = load_path(path, max_bytes=FIT_MAX_BYTES, max_decompressed=FIT_MAX_BYTES)
        except EngineError as error:
            _bump(fit.not_readable, _load_code(error))
            return None
        self._charge(loaded)
        digest = bytes.fromhex(loaded.sha256)
        try:
            # Sub-fields off: their names are chosen by a value (``garmin_product``, ``total_strides``). The
            # reader below takes only one thing from a sub-field, the device's product text, which the
            # inventory does not use (tests/test_inventory_fit_fields.py checks that the read is the same).
            messages = decode_fit(loaded.data, max_messages=FIT_MAX_MESSAGES, expand_sub_fields=False)
        except EngineError as error:
            _bump(fit.not_readable, _load_code(error))
            return digest
        label = fit_type_label(fit_file_type(messages))
        aggregate = self.fit_types.setdefault(label, _FitTypeAgg())
        aggregate.files += 1
        for name, body in fit_message_structure(messages).items():
            message = aggregate.messages.setdefault(name.removesuffix("_mesgs"), _MessageAgg())
            message.files += 1
            count = body["count"]
            fields = body["fields"]
            developer = body["developer_fields"]
            if isinstance(count, int):
                message.messages += count
            if isinstance(fields, dict):
                message.fields.update({str(key): int(value) for key, value in fields.items()})
            if isinstance(developer, int):
                message.developer += developer
        if label == "activity":
            fit.activities += 1
            try:
                read_loaded(loaded, messages)
            except EngineError as error:
                _bump(fit.activities_not_read, error.code.value)
            else:
                fit.activities_read += 1
        return digest

    def read_xml(self, path: Path, ending: str) -> bytes | None:
        report = self.gpx if ending in _GPX else self.tcx
        report.files += 1
        report.gzipped += ending.endswith(".gz")
        if self.gunzip.spent and _is_gzip(path):
            _bump(report.not_read, ArchiveErrorCode.GUNZIP_BUDGET_SPENT.value)
            return None
        try:
            loaded = load_path(path, max_bytes=XML_MAX_BYTES, max_decompressed=XML_MAX_BYTES)
        except EngineError as error:
            _bump(report.not_read, _load_code(error))
            return None
        self._charge(loaded)
        digest = bytes.fromhex(loaded.sha256)
        if loaded.format is SourceFormat.FIT:
            # FIT content under a GPX or TCX name is not decoded here: the reader would decode it with no
            # cap on the messages (the caps are on the FIT path only; tiny FIT messages take 119 MB per MiB).
            _bump(report.not_read, ErrorCode.UNKNOWN_FORMAT.value)
            return digest
        try:
            read_loaded(loaded)
        except EngineError as error:
            _bump(report.not_read, error.code.value)
        else:
            report.read += 1
        return digest

    def read_csv(self, path: Path, pattern: str) -> bool:
        try:
            shape = scan_csv(lambda: open_binary(path, self.limits, self.gunzip))
        except (ScanSkip, ArchiveError, OSError, MemoryError) as exc:
            self.problems[_code_of(exc)] += 1
            return True
        key = (pattern, shape.columns, shape.delimiter, shape.header)
        group = self.csv.get(key)
        if group is None:
            if len(self.csv) >= MAX_CSV_GROUPS:
                self.csv_files_over_cap += 1
                return False
            group = self.csv[key] = _CsvAgg(rows_min=shape.rows, rows_max=shape.rows, columns=shape.columns,
                                            delimiter=shape.delimiter, shape=shape)
        group.files += 1
        group.rows_min = min(group.rows_min, shape.rows)
        group.rows_max = max(group.rows_max, shape.rows)
        group.other_widths = group.other_widths or shape.widths > 1
        group.encodings[shape.encoding] += 1
        return False

    def read_json(self, path: Path, pattern: str) -> bool:
        try:
            shape = scan_json(lambda: open_binary(path, self.limits, self.gunzip))
        except (ScanSkip, ArchiveError, OSError, MemoryError) as exc:
            self.problems[_code_of(exc)] += 1
            return True
        groups = self.json.get(pattern)
        if groups is None:
            if self.json_group_count >= MAX_JSON_GROUPS:
                self.json_files_over_cap += 1
                return False
            groups = self.json[pattern] = _JsonGroups()
        group = _place_json(groups, shape, self)
        if group is None:
            self.json_files_over_cap += 1
            return False
        group.files += 1
        for key, stat in shape.paths.items():
            group.paths.setdefault(key, PathStat()).merge(replace(stat, files=1))
        group.keys.update(shape.paths)
        group.truncated = group.truncated or shape.truncated
        group.depth_capped = group.depth_capped or shape.depth_capped
        group.nodes_capped = group.nodes_capped or shape.nodes_capped
        group.maps += shape.maps_collapsed
        return False

    def _charge(self, loaded: LoadedFile) -> None:
        """A FIT, GPX or TCX file is gunzipped whole when it is loaded (at most its own cap): counted
        after."""
        if loaded.was_gzipped:
            self.gunzip.charge(len(loaded.data))

    def sniff(self, path: Path) -> None:
        with path.open("rb") as handle:
            head = handle.read(512)
        self.looks_like[_looks_like(head)] += 1

    def hash(self, path: Path, *, count_problems: bool) -> bytes | None:
        """sha256 of the content after gunzip; of the stored bytes when the gunzip is refused."""
        for gunzip in (True, False):
            digest = hashlib.sha256()
            try:
                stream = open_binary(path, self.limits, self.gunzip) if gunzip else path.open("rb")
                with stream:
                    while chunk := stream.read(_HASH_CHUNK):
                        digest.update(chunk)
                return digest.digest()
            except ArchiveError as error:
                if gunzip and count_problems:
                    self.problems[error.code.value] += 1
            except OSError:
                if count_problems:
                    self.problems["file_unreadable"] += 1
                return None
        return None  # pragma: no cover - the second round returns or raises

    # -------------------------------------------------------------- the report

    def inventory(self, number: int, archive_size: int, unpacked: UnpackResult | None) -> Inventory:
        ranked = sorted(self.patterns.items(), key=lambda pair: (-pair[1], pair[0]))
        copies = [count for count in self.digests.values() if count > 1]
        card = self.card.card()
        size_mb = _round_mb if card is None else rounded_mb
        archive = ArchiveFacts(
            number=number, size_mb=size_mb(archive_size), files=self.files, folders=self.folders,
            unpacked_mb=size_mb(self.total_bytes),
            members=unpacked.members if unpacked else None,
            nested_archives=unpacked.nested_archives if unpacked else None,
            deepest_nesting=unpacked.deepest_nesting if unpacked else None,
            highest_ratio=unpacked.highest_ratio if unpacked else None,
            names_not_utf8=unpacked.names_not_utf8 if unpacked else None,
        )
        csv_groups = sorted(self.csv.items(), key=lambda item: (item[0][0], -item[1].files, item[0][1:]))
        json_groups = sorted(((pattern, group) for pattern, groups in self.json.items()
                              for group in groups.groups), key=lambda item: (item[0], -item[1].files))
        return Inventory(
            engine_version=ENGINE_VERSION,
            archive=archive,
            patterns=[PatternRow(pattern, count) for pattern, count in ranked],
            types=[TypeRow(ending, files, size_mb(self.type_bytes[ending]))
                   for ending, files in sorted(self.type_files.items(),
                                               key=lambda pair: (-pair[1], pair[0]))],
            fit=self._fit_report(),
            gpx=self.gpx,
            tcx=self.tcx,
            csv=[self._csv_group(key[0], group) for key, group in csv_groups],
            json=[self._json_group(pattern, group) for pattern, group in json_groups],
            csv_files_over_group_cap=self.csv_files_over_cap,
            json_files_over_group_cap=self.json_files_over_cap,
            other_files_look_like=dict(self.looks_like),
            duplicates=Duplicates(groups=len(copies), extra_files=sum(count - 1 for count in copies)),
            problems=dict(self.problems),
            card=card,
            edf=self.card.report(),
        )

    def _fit_report(self) -> FitReport:
        report = self.fit
        report.types = [
            FitTypeRow(label, aggregate.files, [
                FitMessageRow(name, message.files, message.messages,
                              dict(sorted(message.fields.items())), message.developer)
                for name, message in sorted(aggregate.messages.items())
            ])
            for label, aggregate in sorted(self.fit_types.items(), key=lambda pair: (-pair[1].files, pair[0]))
        ]
        return report

    @staticmethod
    def _csv_group(pattern: str, group: _CsvAgg) -> CsvGroup:
        shape = group.shape
        assert shape is not None
        header = list(shape.header)
        positions: dict[str, list[int]] = {}
        if shape.header_confirmed:
            for index, name in enumerate(header, start=1):
                if name != "<empty>" and not name.startswith("<cell "):
                    positions.setdefault(name, []).append(index)
        return CsvGroup(
            pattern=pattern, files=group.files, rows_min=group.rows_min, rows_max=group.rows_max,
            columns=group.columns, other_widths=group.other_widths, delimiter=group.delimiter,
            encodings=dict(group.encodings), header_confirmed=shape.header_confirmed, header=header,
            columns_not_shown=max(0, group.columns - len(header)),
            repeated_names=[RepeatedName(name, found) for name, found in positions.items() if len(found) > 1],
            header_failed=list(shape.header_failed), header_cells=shape.header_cells,
            header_cells_not_generic=shape.header_cells_not_generic,
        )

    @staticmethod
    def _json_group(pattern: str, group: _JsonAgg) -> JsonGroup:
        paths = sorted(group.paths)
        return JsonGroup(
            pattern=pattern, files=group.files,
            paths=[JsonPathRow(path, dict(group.paths[path].types), group.paths[path].array_min,
                               group.paths[path].array_max, group.paths[path].files)
                   for path in paths],
            paths_capped_in_some_file=group.truncated,
            maps_collapsed=group.maps, depth_capped=group.depth_capped,
            nodes_capped_in_some_file=group.nodes_capped, merged_over_group_cap=group.merged_over_cap,
        )


_Level = tuple[tuple[str, ...], list[str], list[tuple[str, int]]]


def _walk(root: Path, problems: Counter[str]) -> Iterator[_Level]:
    """(folder as parts, names of its folders, (name, size) of its regular files), sorted. Links are not
    followed and not counted as files. A folder or file that can't be read is counted and left out."""
    stack: list[tuple[str, ...]] = [()]
    while stack:
        directory = stack.pop()
        folders: list[str] = []
        files: list[tuple[str, int]] = []
        try:
            with os.scandir(root.joinpath(*directory)) as entries:
                for entry in sorted(entries, key=lambda item: item.name):
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            folders.append(entry.name)
                        elif entry.is_file(follow_symlinks=False):
                            files.append((entry.name, entry.stat(follow_symlinks=False).st_size))
                    except OSError:
                        problems["file_unreadable"] += 1
        except OSError:
            problems["folder_unreadable"] += 1
        yield directory, folders, files
        stack.extend((*directory, name) for name in reversed(folders))


def _signature(shape: JsonShape) -> bytes:
    digest = hashlib.blake2b(digest_size=16)
    for path in sorted(shape.paths):
        digest.update(path.encode())
        digest.update(b"\0")
    return digest.digest()


def _place_json(groups: _JsonGroups, shape: JsonShape, collector: _Collector) -> _JsonAgg | None:
    """The group a file's key paths belong to: the one with exactly the same paths, else the best one that
    overlaps by 80 % or more, else a new one. A pattern has at most ``MAX_JSON_GROUPS_PER_PATTERN`` groups;
    past that the file joins the closest one however little it overlaps."""
    signature = _signature(shape)
    exact = groups.by_signature.get(signature)
    if exact is not None:
        return exact
    paths = set(shape.paths)
    best: _JsonAgg | None = None
    best_score = -1.0
    for group in groups.groups:
        score = len(paths & group.keys) / max(len(paths | group.keys), 1)
        if score > best_score:
            best, best_score = group, score
    if best is not None and (best_score >= _SAME_SHAPE or len(groups.groups) >= MAX_JSON_GROUPS_PER_PATTERN):
        best.merged_over_cap = best.merged_over_cap or best_score < _SAME_SHAPE
        groups.by_signature[signature] = best
        return best
    if collector.json_group_count >= MAX_JSON_GROUPS:
        return None
    best = _JsonAgg()
    groups.groups.append(best)
    collector.json_group_count += 1
    groups.by_signature[signature] = best
    return best


def _load_code(error: EngineError) -> str:
    """The code a FIT, GPX or TCX file is counted under; a file that is too big to read is "too_large"."""
    too_large = (ErrorCode.FILE_TOO_LARGE, ErrorCode.DECOMPRESSED_TOO_LARGE, ErrorCode.FIT_TOO_MANY_MESSAGES)
    if error.code in too_large:
        return TOO_LARGE
    return error.code.value


def _bump(counts: dict[str, int], code: str) -> None:
    counts[code] = counts.get(code, 0) + 1


def _code_of(exc: BaseException) -> str:
    if isinstance(exc, ArchiveError):
        return exc.code.value
    if isinstance(exc, ScanSkip):
        return exc.code
    if isinstance(exc, EngineError):
        return exc.code.value
    if isinstance(exc, MemoryError | RecursionError):
        return "resource_limit"
    return "file_unreadable"


def _is_gzip(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(2) == b"\x1f\x8b"


def _looks_like(head: bytes) -> str:
    if head[8:12] == b".FIT":
        return "fit"
    if head[:2] == b"\x1f\x8b":
        return "gzip"
    if head[:2] == b"PK":
        return "zip"
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(b"<"):
        return "xml"
    if stripped[:1] in (b"{", b"["):
        return "json"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError:
        return "binary"
    return "text" if head else "empty"


def build_inventory(root: Path, *, number: int = 1, archive_size: int = 0,
                    unpacked: UnpackResult | None = None,
                    limits: ArchiveLimits = DEFAULT_LIMITS) -> Inventory:
    """The inventory of an unpacked folder. ``archive_size`` is the size of the ZIP it came from; it sets the
    budget for reading .gz files (``GunzipBudget``: ``max_ratio`` times it, at least 256 MiB)."""
    collector = _Collector(limits, GunzipBudget(archive_size, limits))
    collector.walk(root)
    if unpacked is not None and unpacked.nested_unreadable:
        # ZIPs inside the ZIP that could not be read are in the tree as ordinary files: say so, by our code.
        collector.problems[NESTED_ZIP_UNREADABLE] += unpacked.nested_unreadable
    return collector.inventory(number, archive_size, unpacked)
