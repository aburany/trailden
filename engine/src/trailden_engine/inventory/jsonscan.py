"""Looking at a JSON file without showing a value from it.

What is reported: the key paths (``$.items[].distance``), the types found at each path and, for arrays, the
range of their lengths. Never a value.

A key is shown only when every word in it is in a fixed list of generic field words
(``vocabulary.is_generic_key``: ``distance``, ``avgHr``, ``summarizedActivitiesExport``) and holds no digit;
every other key (names, dates, ids, text, e-mail addresses, ``hr_219``) is ``<key>``. A key that is a person's
value (a gear item, a city, a name) cannot be told from a field name by its shape, so there is no shape rule
any more: a word that is not in the list is masked. Besides, an object whose keys are mostly not generic words
(more than half) is treated as a map keyed by data, and ALL its keys are ``<key>``, whatever the values are:
that is how a list of gear or places keyed by name would look, with a missing entry, an optional field or
values of different types. What can still show: a key made only of generic words that is a value anyway (a
gear item called ``Bike``), in an object whose other keys are generic words as well.

The walk is bounded: depth 12, 400 distinct paths per file, 2,000,000 values per file (a larger file is read
up to there and marked as truncated), and a file over ``MAX_JSON_BYTES`` is counted, not read.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import BinaryIO

from trailden_engine.inventory.skip import ScanSkip
from trailden_engine.inventory.vocabulary import is_generic_key

MAX_JSON_BYTES = 48 * 1024 * 1024  # parsing takes up to 36 times the size: see engine/README.md
MAX_DEPTH = 12
MAX_PATHS = 400
MAX_NODES = 2_000_000
MAP_MIN_KEYS = 2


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
    truncated: bool  # more than MAX_PATHS paths or MAX_NODES values: the rest is not listed
    depth_capped: bool
    maps_collapsed: int  # objects whose keys were masked as data-keyed maps
    nodes_capped: bool = False  # the MAX_NODES budget was used up


@dataclass
class _State:
    truncated: bool = False
    depth_capped: bool = False
    nodes_capped: bool = False
    maps: int = 0
    nodes: int = 0


def shown_key(key: str) -> str:
    return key if is_generic_key(key) else "<key>"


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


def _is_data_keyed(value: dict[str, object]) -> bool:
    """More than half of the keys are not generic field words: the keys are data, so all are masked."""
    if len(value) < MAP_MIN_KEYS:
        return False
    unknown = sum(not is_generic_key(str(key)) for key in value)
    return unknown * 2 > len(value)


def _children(path: str, value: dict[str, object] | list[object],
              state: _State) -> Iterator[tuple[str, object]]:
    if isinstance(value, list):
        item_path = f"{path}[]"
        for item in value:
            yield item_path, item
        return
    collapsed = _is_data_keyed(value)
    if collapsed:
        state.maps += 1
    for key, item in value.items():
        yield f"{path}.{'<key>' if collapsed else shown_key(str(key))}", item


def shape_of(document: object) -> JsonShape:
    paths: dict[str, PathStat] = {}
    state = _State()

    def record(path: str, value: object) -> PathStat | None:
        state.nodes += 1
        stat = paths.get(path)
        if stat is None:
            if len(paths) >= MAX_PATHS:
                state.truncated = True
                return None
            stat = paths[path] = PathStat()
        stat.types[_type_name(value)] += 1
        return stat

    # An explicit stack of iterators (no recursion, and the children of a long list are never built at once).
    stack: list[tuple[int, Iterator[tuple[str, object]]]] = []

    def descend(path: str, value: object, depth: int, stat: PathStat | None) -> None:
        if stat is None or not isinstance(value, dict | list):
            return
        if depth >= MAX_DEPTH:
            state.depth_capped = True
            return
        if isinstance(value, list):
            stat.add_array(len(value))
        stack.append((depth, _children(path, value, state)))

    descend("$", document, 0, record("$", document))
    while stack:
        depth, children = stack[-1]
        if state.nodes >= MAX_NODES:
            state.nodes_capped = state.truncated = True
            break
        try:
            path, item = next(children)
        except StopIteration:
            stack.pop()
            continue
        descend(path, item, depth + 1, record(path, item))
    return JsonShape(paths, state.truncated, state.depth_capped, state.maps, state.nodes_capped)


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
