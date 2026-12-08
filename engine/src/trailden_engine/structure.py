"""What a file is made of, without any of its values. Safe to paste.

For FIT: each message type with its count and the names of the fields it carries.
For GPX/TCX: each element path with its count, and the attribute names used.
Names come from Garmin's profile or the XML schema; anything that doesn't look like a plain name is
replaced, so a value can't hide in a name. Message and field numbers Garmin's profile doesn't know are
kept as numbers: they are ids, not values, and the import inventories need them.

FIT files are decoded here with Garmin's "sub-fields" off. A sub-field is a second name the decoder gives a
field when another field holds a certain value (``product`` is ``garmin_product`` or ``favero_product`` by the
manufacturer, ``total_cycles`` is ``total_strides`` or ``total_pushes`` by the sport, ``event.data`` is
``radar_threat_alert`` by the event), and some expand into more fields (``radar_threat_count``). Each such
name tells a value, so the field is counted under its own name only. The workout reader is not changed.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any
from xml.etree.ElementTree import Element

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.loading import LoadedFile
from trailden_engine.model import SourceFormat
from trailden_engine.readers import xmlsafe
from trailden_engine.readers.fit import decode_fit, fit_file_type
from trailden_engine.version import ENGINE_VERSION

_PLAIN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}|[0-9]{1,5}")
_MAX_DEPTH = 8


def _name(raw: object) -> str:
    text = str(raw)
    return text if _PLAIN_NAME.fullmatch(text) else "(other)"


def describe(loaded: LoadedFile) -> dict[str, object]:
    try:
        body = _describe_fit(loaded.data) if loaded.format is SourceFormat.FIT else _describe_xml(loaded)
    except EngineError:
        raise
    except Exception as exc:
        # Nothing else may leave the engine: a raw message could quote a value from the file.
        raise EngineError(ErrorCode.INTERNAL, Stage.LOAD, cause=exc) from exc
    return {
        "format": loaded.format.value,
        "gzipped": loaded.was_gzipped,
        "size_bytes": len(loaded.data),
        "engine_version": ENGINE_VERSION,
        **body,
    }


_KNOWN_TYPES = {"activity", "settings", "sport", "workout", "course", "schedules", "weight", "totals",
                "goals", "blood_pressure", "monitoring_a", "activity_summary", "monitoring_daily",
                "monitoring_b", "segment", "segment_list", "exd_configuration", "device"}


def fit_message_structure(messages: Mapping[str, list[dict[str, Any]]]) -> dict[str, dict[str, object]]:
    """Per message type: how many messages, and how many of them carry each field (names only, no values)."""
    described: dict[str, dict[str, object]] = {}
    for kind, items in sorted(messages.items()):
        fields: Counter[str] = Counter()
        developer = 0
        for item in items:
            for key, value in item.items():
                if key == "developer_fields" and isinstance(value, dict):
                    developer += len(value)
                else:
                    fields[_name(key)] += 1
        described[_name(kind)] = {"count": len(items), "fields": dict(sorted(fields.items())),
                                  "developer_fields": developer}
    return described


def _describe_fit(data: bytes) -> dict[str, object]:
    messages = decode_fit(data, expand_sub_fields=False)  # see the module docstring
    fit_type = fit_file_type(messages)
    return {"fit_type": fit_type if fit_type in _KNOWN_TYPES else "(other)",
            "messages": fit_message_structure(messages)}


def _describe_xml(loaded: LoadedFile) -> dict[str, object]:
    stage = Stage.GPX if loaded.format is SourceFormat.GPX else Stage.TCX
    root = xmlsafe.parse(loaded.data, stage)
    paths: Counter[str] = Counter()
    attributes: dict[str, set[str]] = defaultdict(set)

    def walk(node: Element, prefix: str, depth: int) -> None:
        path = f"{prefix}/{_name(xmlsafe.local(node.tag))}" if prefix else _name(xmlsafe.local(node.tag))
        paths[path] += 1
        for attribute in node.attrib:
            attributes[path].add(_name(xmlsafe.local(attribute)))
        if depth < _MAX_DEPTH:
            for child in node:
                walk(child, path, depth + 1)

    walk(root, "", 0)
    return {"elements": dict(sorted(paths.items())),
            "attributes": {k: sorted(v) for k, v in sorted(attributes.items())}}
