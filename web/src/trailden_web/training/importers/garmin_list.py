"""Garmin's own list of the workouts: ``DI_CONNECT/DI-Connect-Fitness/<email>_<n>_summarizedActivities.json``
(two files in Ákos' export, 528 entries; inventory of 9 Dec), read strictly by key.

Each file is ``[ { "summarizedActivitiesExport": [ {entry}, ... ] } ]``. An entry is read **by its keys**,
each checked for its type (``KeyCode``): ``present``, ``missing`` (not there), ``null``, ``wrong_type``.
Nothing is taken by position, nothing converted from text that should be a number. The keys read
(``READ_KEYS``):

- ``activityId``: a whole number from 1 to 10^19 (or such a number written as digits: counted apart, as a
  ``text_digits`` id); the workout's identity (``SourceRecord.source_id``);
- ``name``: text (the edit form's rule is the importer's: ``names.checked_source_name``);
- ``activityType``: Garmin's type, as a word (``running``) or as an object with a ``typeKey`` word: both are
  read, and counted by shape;
- ``startTimeGmt``, ``startTimeLocal``, ``beginTimestamp``, ``duration``, ``elapsedDuration``,
  ``movingDuration``, ``distance``: finite numbers, in units **this module does not assume**: the importer
  counts them against the files (``garmin.py``) and reads them in the unit the counts back.

The other keys (``sportType``, ``timeZoneId``, ``elevationGain``, ``deviceId``, the training load, calories,
the start's position and place name, ...) are not read: only how many distinct keys there were.

A file that can't be read is refused by a fixed code (``ListRefused``), and the others are still read: the
dry run counts it, the real import refuses. Never a value, a key's text or a file name in an error.
"""

from __future__ import annotations

import json
import math
import os
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from trailden_web.training.importers.layout import DI_CONNECT, FITNESS, LIST_SUFFIX

MAX_LIST_BYTES = 64 * 1024 * 1024  # Ákos' two files are some hundred KB: 64 MiB is no list of workouts
MAX_LIST_FILES = 64
MAX_ID = 10**19
EXPORT_KEY = "summarizedActivitiesExport"
NUMBER_KEYS = ("startTimeGmt", "startTimeLocal", "beginTimestamp", "duration", "elapsedDuration",
               "movingDuration", "distance")
READ_KEYS = ("activityId", "name", "activityType", *NUMBER_KEYS)


class KeyCode(StrEnum):
    PRESENT = "present"
    MISSING = "missing"
    NULL = "null"
    WRONG_TYPE = "wrong_type"


class ListRefused(Exception):
    """A list file that can't be read. ``code`` is a fixed word."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ListEntry:
    """One entry of Garmin's list, as it read. ``activity_id``: the id as plain digits, when it is a valid
    one; ``type_key``: Garmin's type word (never printed); ``numbers``: the number keys that read, by key."""

    activity_id: str | None
    id_shape: str  # "number", "text_digits", "missing", "other"
    name: str  # "" when there is none
    name_code: KeyCode
    type_key: str | None
    type_shape: str  # "text", "object", "missing", "other"
    numbers: dict[str, float]
    codes: dict[str, KeyCode]  # every key of READ_KEYS


@dataclass
class GarminList:
    files: int = 0
    refused: Counter[str] = field(default_factory=Counter)  # list files that could not be read, by code
    shapes: Counter[str] = field(default_factory=Counter)  # how the files' insides are laid out
    entries: list[ListEntry] = field(default_factory=list)
    other_keys: set[str] = field(default_factory=set)  # the keys not read (only their number is shown)


def list_files(folder: Path) -> list[Path]:
    """The list files of an unpacked export, sorted by name (regular files, no links). Never printed."""
    fitness = folder / DI_CONNECT / FITNESS
    try:
        if fitness.is_symlink() or not fitness.is_dir():
            return []
        with os.scandir(fitness) as found:
            names = sorted(entry.name for entry in found
                           if entry.is_file(follow_symlinks=False) and entry.name.endswith(LIST_SUFFIX))
    except OSError:
        return []
    return [fitness / name for name in names]


def _not_finite(_text: str) -> Any:
    raise ValueError("not a finite number")


def _load(path: Path) -> object:
    try:
        if path.stat().st_size > MAX_LIST_BYTES:
            raise ListRefused("list_too_large")
        raw = path.read_bytes()
    except OSError as exc:
        raise ListRefused("list_unreadable") from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ListRefused("list_not_utf8") from exc
    try:
        return json.loads(text, parse_constant=_not_finite)
    except RecursionError as exc:
        raise ListRefused("list_too_deep") from exc
    except ValueError as exc:  # JSONDecodeError is one; so are NaN and a number too long for int
        raise ListRefused("list_malformed") from exc


def _activity_id(entry: dict[str, Any]) -> tuple[str | None, str]:
    if "activityId" not in entry:
        return None, "missing"
    value = entry["activityId"]
    if isinstance(value, int) and not isinstance(value, bool):
        return (str(value), "number") if 1 <= value < MAX_ID else (None, "other")
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 19 \
            and value[0] != "0":
        return value, "text_digits"
    return None, "other"


def _code(entry: dict[str, Any], key: str, kind: tuple[type, ...]) -> KeyCode:
    if key not in entry:
        return KeyCode.MISSING
    value = entry[key]
    if value is None:
        return KeyCode.NULL
    if isinstance(value, bool) or not isinstance(value, kind):
        return KeyCode.WRONG_TYPE
    if isinstance(value, float) and not math.isfinite(value):
        return KeyCode.WRONG_TYPE  # pragma: no cover - json refuses these already
    return KeyCode.PRESENT


def read_entry(entry: dict[str, Any]) -> ListEntry:
    """One entry, by key (the module's text)."""
    activity_id, id_shape = _activity_id(entry)
    codes = {"activityId": KeyCode.PRESENT if activity_id is not None
             else KeyCode.MISSING if id_shape == "missing" else KeyCode.WRONG_TYPE}
    codes["name"] = _code(entry, "name", (str,))
    name = entry["name"] if codes["name"] is KeyCode.PRESENT else ""
    raw_type = entry.get("activityType")
    type_key: str | None = None
    if "activityType" not in entry:
        type_shape, codes["activityType"] = "missing", KeyCode.MISSING
    elif isinstance(raw_type, str):
        type_shape, type_key = "text", raw_type
    elif isinstance(raw_type, dict) and isinstance(raw_type.get("typeKey"), str):
        type_shape, type_key = "object", raw_type["typeKey"]
    else:
        type_shape = "other"
    if "activityType" in entry:
        codes["activityType"] = (KeyCode.PRESENT if type_key is not None
                                 else KeyCode.NULL if raw_type is None else KeyCode.WRONG_TYPE)
    numbers: dict[str, float] = {}
    for key in NUMBER_KEYS:
        codes[key] = _code(entry, key, (int, float))
        if codes[key] is KeyCode.PRESENT:
            numbers[key] = float(entry[key])
    return ListEntry(activity_id, id_shape, name, codes["name"], type_key, type_shape, numbers, codes)


def read_list(folder: Path) -> GarminList:
    """Every list file of the unpacked export, every entry by key. A file that can't be read is counted by its
    code; the others are read."""
    found = GarminList()
    paths = list_files(folder)
    found.files = len(paths)
    if len(paths) > MAX_LIST_FILES:
        found.refused["too_many_list_files"] += len(paths)
        return found
    for path in paths:
        try:
            document = _load(path)
        except ListRefused as refused:
            found.refused[refused.code] += 1
            continue
        if not isinstance(document, list):
            found.shapes["file_not_a_list"] += 1
            continue
        for element in document:
            exports = element.get(EXPORT_KEY) if isinstance(element, dict) else None
            if not isinstance(exports, list):
                found.shapes["element_without_the_list"] += 1
                continue
            found.shapes["lists"] += 1
            for entry in exports:
                if not isinstance(entry, dict):
                    found.shapes["entry_not_an_object"] += 1
                    continue
                found.entries.append(read_entry(entry))
                found.other_keys.update(key for key in entry if key not in READ_KEYS)
    return found
