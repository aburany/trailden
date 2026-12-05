"""Looking at a JSON file without showing a value from it.

What is reported: the key paths (``$.items[].distance``), the types found at each path and, for arrays, the
range of their lengths. Never a value.

A key is shown only when it is identifier-shaped (``^[A-Za-z_][A-Za-z0-9_]{0,39}$``) and holds no run of
4 or more digits and no run of 8 or more hex characters. Every other key (dates, ids, text) is ``<key>``.
Besides, an object with 4 or more keys whose values all have the same shape (the same type, or objects with
the same keys) is treated as a map keyed by data, and all its keys are ``<key>``: that is how a list of
gear or places keyed by name would look. What can still show: a plain one-word key in a small map, or in an
object whose values differ in type.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import BinaryIO

from trailden_engine.inventory.skip import ScanSkip

MAX_JSON_BYTES = 128 * 1024 * 1024
MAX_DEPTH = 12
MAX_PATHS = 400
MAP_MIN_KEYS = 4

_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")
_LONG_DIGITS = re.compile(r"\d{4,}")
_LONG_HEX = re.compile(r"[0-9A-Fa-f]{8,}")


@dataclass
class PathStat:
    types: Counter[str] = field(default_factory=Counter)
    array_min: int | None = None
    array_max: int | None = None
    files: int = 0  # in how many files the path was seen (set when files are put together)

    def add_array(self, length: int) -> None:
        self.array_min = length if self.array_min is None else min(self.array_min, length)
        self.array_max = length if self.array_max is None else max(self.array_max, length)

    def merge(self, other: PathStat) -> None:
        self.files += other.files or 1
        self.types.update(other.types)
        for length in (other.array_min, other.array_max):
            if length is not None:
                self.add_array(length)


@dataclass
class JsonShape:
    paths: dict[str, PathStat]
    truncated: bool  # more than MAX_PATHS distinct paths: the rest are not listed
    depth_capped: bool
    maps_collapsed: int  # objects whose keys were masked as data-keyed maps


@dataclass
class _State:
    truncated: bool = False
    depth_capped: bool = False
    maps: int = 0


def shown_key(key: str) -> str:
    if _KEY.fullmatch(key) and not _LONG_DIGITS.search(key) and not _LONG_HEX.search(key):
        return key
    return "<key>"


def _type_name(value: object) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if value is None:
        return "null"
    return "array" if isinstance(value, list) else "object"


def _shape(value: object) -> object:
    if isinstance(value, dict):
        return ("object", tuple(sorted(value)))
    return _type_name(value)


def _is_data_keyed(value: dict[str, object]) -> bool:
    if len(value) < MAP_MIN_KEYS:
        return False
    iterator = iter(value.values())
    first = _shape(next(iterator))
    return all(_shape(item) == first for item in iterator)


def shape_of(document: object) -> JsonShape:
    paths: dict[str, PathStat] = {}
    state = _State()

    def record(path: str, value: object) -> PathStat | None:
        stat = paths.get(path)
        if stat is None:
            if len(paths) >= MAX_PATHS:
                state.truncated = True
                return None
            stat = paths[path] = PathStat()
        stat.types[_type_name(value)] += 1
        return stat

    stack: list[tuple[str, object, int]] = [("$", document, 0)]
    while stack:
        path, value, depth = stack.pop()
        stat = record(path, value)
        if stat is None or not isinstance(value, dict | list):
            continue
        if depth >= MAX_DEPTH:
            state.depth_capped = True
            continue
        if isinstance(value, list):
            stat.add_array(len(value))
            children = [(f"{path}[]", item) for item in value]
        else:
            collapsed = _is_data_keyed(value)
            if collapsed:
                state.maps += 1
            children = [(f"{path}.{'<key>' if collapsed else shown_key(str(key))}", item)
                        for key, item in value.items()]
        for child_path, item in children:
            if isinstance(item, dict | list):
                stack.append((child_path, item, depth + 1))
            else:
                record(child_path, item)
    return JsonShape(paths, state.truncated, state.depth_capped, state.maps)


def scan_json(opener: Callable[[], BinaryIO]) -> JsonShape:
    with opener() as stream:
        data = stream.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise ScanSkip("json_too_large")
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ScanSkip("json_not_utf8") from exc
    except RecursionError as exc:
        raise ScanSkip("json_too_deep") from exc
    except MemoryError as exc:
        raise ScanSkip("json_too_large") from exc
    except ValueError as exc:  # json.JSONDecodeError: its message is never kept
        raise ScanSkip("json_malformed") from exc
    del data
    try:
        return shape_of(document)
    except (RecursionError, MemoryError) as exc:
        raise ScanSkip("json_too_large") from exc
