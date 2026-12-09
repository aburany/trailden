"""Parsing XML from untrusted files.

defusedxml refuses document type declarations, entity expansion ("billion laughs") and external
references, which plain ElementTree would process or attempt.

**White space before the declaration** (Strava's TCX export: confirmed on Ákos' archive, 9 Dec, all 16 TCX
files): XML allows the declaration (``<?xml ...?>``) only at the very start of a file, and the parser stops
with "declaration not at start of entity". What the parser does (defusedxml over expat, tried 9 Dec): one byte
order mark (BOM) right before the declaration is fine; spaces, tabs or line ends before it are refused; so is
a BOM after them, a second BOM, or a BOM followed by white space. ``refused_prefix`` finds exactly that
prefix (only those bytes, at most ``MAX_PREFIX_BYTES`` of them, and a declaration right after); the TCX reader
reads the file from its declaration on (``from_declaration``). Anything else before the declaration is
refused as before, and so is a GPX file with the prefix (no export is known to write one).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from trailden_engine.errors import EngineError, ErrorCode, Stage

BOM = b"\xef\xbb\xbf"
_WHITE_SPACE = frozenset(b" \t\r\n")
DECLARATION = b"<?xml"
# How far the prefix is looked for. Strava's is some spaces; more than this is not that quirk.
MAX_PREFIX_BYTES = 4096


@dataclass(frozen=True)
class RefusedPrefix:
    """The bytes before a declaration that the parser would refuse."""

    end: int  # where the declaration starts
    bom: bool  # a BOM is part of what the parser refuses (one after white space, or a second one)


def refused_prefix(data: bytes) -> RefusedPrefix | None:
    """The bytes before the declaration, when they are only white space and BOMs (at most
    ``MAX_PREFIX_BYTES``) and the parser would refuse them; None when there is no declaration right after
    them, or nothing the parser refuses (nothing at all, or one BOM at the very start)."""
    index = boms = spaces = 0
    bom_after_start = False
    limit = min(len(data), MAX_PREFIX_BYTES)
    while index < limit:
        if data.startswith(BOM, index):
            boms += 1
            bom_after_start = bom_after_start or index > 0
            index += len(BOM)
        elif data[index] in _WHITE_SPACE:
            spaces += 1
            index += 1
        else:
            break
    if not data.startswith(DECLARATION, index):
        return None
    if spaces == 0 and boms <= 1:
        return None  # nothing, or one BOM at the very start: the parser takes that
    return RefusedPrefix(index, bom=bom_after_start)


def from_declaration(data: bytes) -> bytes:
    """``data`` from its XML declaration on, when only the prefix ``refused_prefix`` finds comes before it;
    else ``data`` as it is (and the parser decides)."""
    prefix = refused_prefix(data)
    return data if prefix is None else data[prefix.end:]


def parse(data: bytes, stage: Stage) -> Element:
    try:
        root: Element = fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except DefusedXmlException as exc:
        raise EngineError(ErrorCode.XML_UNSAFE, stage, cause=exc) from exc
    except ParseError as exc:
        raise EngineError(ErrorCode.XML_MALFORMED, stage, cause=exc) from exc
    except Exception as exc:
        # Every library failure becomes our own code; its message could quote a value from the file.
        raise EngineError(ErrorCode.XML_MALFORMED, stage, cause=exc) from exc
    return root


def local(tag: str) -> str:
    """The element name without its namespace: '{http://...}trkpt' -> 'trkpt'."""
    return tag.rsplit("}", 1)[-1]


def children(element: Element, name: str) -> Iterator[Element]:
    return (child for child in element if local(child.tag) == name)


def child(element: Element, name: str) -> Element | None:
    return next(children(element, name), None)


def child_text(element: Element, *path: str) -> str | None:
    node: Element | None = element
    for name in path:
        node = child(node, name) if node is not None else None
    return node.text if node is not None else None


def descendant_text(element: Element, names: set[str]) -> dict[str, str]:
    """Text of descendants whose local name is in ``names`` (first one wins), e.g. extension values."""
    found: dict[str, str] = {}
    for node in element.iter():
        name = local(node.tag)
        if name in names and name not in found and node.text:
            found[name] = node.text
    return found


def to_float(text: str | None) -> float | None:
    if text is None:
        return None
    text = text.strip()
    if not text or len(text) > 32:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value == value and value not in (float("inf"), float("-inf")) else None
