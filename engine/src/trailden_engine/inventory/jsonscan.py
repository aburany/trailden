"""Looking at a JSON file without showing a value from it.

What is reported: the key paths (``$.items[].distance``), the types found at each path and, for arrays, the
range of their lengths. Never a value.

A key is shown only when every word in it is in a fixed list of generic field words
(``vocabulary.is_generic_key``: ``distance``, ``avgHr``, ``summarizedActivitiesExport``) and holds no digit;
every other key (names, dates, ids, text, e-mail addresses, ``hr_219``) is ``<key>``. A key that is a person's
value (a gear item, a city, a name) cannot be told from a field name by its shape, so there is no shape rule
any more: a word that is not in the list is masked.

Besides, the keys of an object can be data as a whole (gear, places or days keyed by name). Such an object is
a "map keyed by data", and ALL its keys are ``<key>``, the generic ones too, when either

- it has a key that is not made of list words (``vocabulary.is_list_key``: a word in no list, a digit,
  another alphabet; a lone weak word such as ``id`` is a list word), and all its values that are not null
  have one type (all numbers, all objects...): ``{"Carbon": .., "Zyphox": ..}``, ``{"HR": 3, "HU": 9}``; or
- more than half of its keys would not be shown (lone weak words too), whatever the values are (a missing
  entry, an optional field, values of different types). This is the rule from before review 1-4.

The objects of one list are judged together, as if they were one object, and each one alone as well; an object
is masked when either says data. So a list of one-key objects (``[{"Carbon": ..}, {"Zyphox": ..}]``) is a map
like any other. A record keeps its field names: an unknown key among values of several types masks only itself
(but a record of numbers only with one unknown key looks like a map, and shows no key; in a list of such
records, one unknown key masks the keys of all of them). Nothing that was masked before review 1-4 is shown
now. What can still show: a key made only of list words that is a value anyway (a gear item called
``Commute``), in an object or list whose other keys are list words as well, or alone in an object that is not
in a list.

The walk is bounded: depth 12, 400 distinct paths per file, 2,000,000 values per file (a larger file is read
up to there and marked as truncated), and a file over ``MAX_JSON_BYTES`` is counted, not read. Judging an
object's keys looks at each key once (a list's objects before the list is walked); that look has the same
budget of 2,000,000 keys, and past it the keys are masked and the file is marked as truncated.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import BinaryIO

from trailden_engine.inventory.skip import ScanSkip
from trailden_engine.inventory.vocabulary import is_generic_key, is_list_key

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
    looked: int = 0  # keys looked at to judge whether an object's keys are data (same budget as nodes)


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


@dataclass
class _Keys:
    """What the keys of one object, or of all the objects of one list taken together, look like."""

    count: int = 0
    not_listed: int = 0  # not made of list words (vocabulary.is_list_key): the one-type rule needs one
    not_shown: int = 0  # would not be shown (vocabulary.is_generic_key): what the half rule counts
    types: set[str] = field(default_factory=set)  # of the values that are not null

    def add(self, shown: bool, listed: bool, value: object) -> None:
        self.count += 1
        self.not_shown += not shown
        self.not_listed += not listed
        if value is not None:
            self.types.add(_type_name(value))

    def keyed_by_data(self) -> bool:
        if self.count < MAP_MIN_KEYS:
            return False
        return (self.not_listed > 0 and len(self.types) <= 1) or self.not_shown * 2 > self.count


def _judge(objects: Iterable[dict[str, object]], state: _State) -> tuple[bool, list[bool]]:
    """Whether the keys of these objects are data (see the module docstring): for all of them taken together,
    and for each one alone. Each key is looked at once. Past the look budget: data, and the file is
    truncated."""
    together = _Keys()
    each: list[bool] = []
    for item in objects:
        alone = _Keys()
        for key, value in item.items():
            state.looked += 1
            if state.looked > MAX_NODES:
                state.nodes_capped = state.truncated = True
                return True, []
            text = str(key)
            shown, listed = is_generic_key(text), is_list_key(text)
            together.add(shown, listed, value)
            alone.add(shown, listed, value)
        each.append(alone.keyed_by_data())
    return together.keyed_by_data(), each


def _children(path: str, value: dict[str, object] | list[object], state: _State,
              judged: bool | None) -> Iterator[tuple[str, object, bool | None]]:
    """The children of an object or a list, with their paths. ``judged`` is the verdict for an object in a
    list (its list's, or its own when that says data); None for an object that is not in a list."""
    if isinstance(value, list):
        item_path = f"{path}[]"
        together, each = _judge((item for item in value if isinstance(item, dict)), state)
        position = 0
        for item in value:
            verdict: bool | None = None
            if isinstance(item, dict):
                verdict = together or (each[position] if position < len(each) else True)
                position += 1
            yield item_path, item, verdict
        return
    collapsed = _judge((value,), state)[0] if judged is None else judged
    if collapsed:
        state.maps += 1
    for key, item in value.items():
        yield f"{path}.{'<key>' if collapsed else shown_key(str(key))}", item, None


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
    stack: list[tuple[int, Iterator[tuple[str, object, bool | None]]]] = []

    def descend(path: str, value: object, depth: int, stat: PathStat | None, judged: bool | None) -> None:
        if stat is None or not isinstance(value, dict | list):
            return
        if depth >= MAX_DEPTH:
            state.depth_capped = True
            return
        if isinstance(value, list):
            stat.add_array(len(value))
        stack.append((depth, _children(path, value, state, judged)))

    descend("$", document, 0, record("$", document), None)
    while stack:
        depth, children = stack[-1]
        if state.nodes >= MAX_NODES:
            state.nodes_capped = state.truncated = True
            break
        try:
            path, item, judged = next(children)
        except StopIteration:
            stack.pop()
            continue
        descend(path, item, depth + 1, record(path, item), judged)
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
