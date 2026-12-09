"""Why an XML workout file was refused as ``xml_malformed``: a diagnosis, for the import's dry run only.

Strava's TCX export is said to put white space before the XML declaration (``<?xml ...?>``), which XML
allows nowhere but at the very start of a file: the parser stops with "declaration not at start of entity",
and the reader says ``xml_malformed``. That is a known Strava quirk, **not confirmed** for Ákos' archive. So
the readers are not made tolerant of it (yet): this module only says which case a refused file is, and whether
the file would read with that prefix taken away, so a dry run on the NAS can confirm the cause first.

What the parser does (defusedxml over expat, tried 9 Dec): a byte order mark (BOM) right before the
declaration is fine; spaces, tabs or line ends before it are refused; so is a BOM after them, a second BOM, or
a BOM followed by white space. A file with white space and no declaration parses.

``XmlDamage`` is never raised and never stored on a file: a refused file keeps the reader's code. Only fixed
words and the reader's codes leave this module.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from trailden_engine.errors import EngineError, Stage
from trailden_engine.loading import LoadedFile
from trailden_engine.model import SourceFormat
from trailden_engine.pipeline import read_loaded
from trailden_engine.readers import xmlsafe

_BOM = b"\xef\xbb\xbf"
_WHITE_SPACE = frozenset(b" \t\r\n")
_DECLARATION = b"<?xml"
# How far the prefix is looked for. Strava's is said to be some spaces; more than this is not that quirk.
MAX_PREFIX_BYTES = 4096


class XmlDamage(StrEnum):
    NOT_DAMAGED = "not_damaged"  # it parses as it is
    # Only white space before the declaration (perhaps after one BOM at the very start), and without it the
    # file parses.
    WHITESPACE_BEFORE_DECLARATION = "whitespace_before_declaration"
    # A BOM where the parser refuses one (after white space, or a second one), perhaps with white space;
    # without the prefix the file parses.
    BOM_BEFORE_DECLARATION = "bom_before_declaration"
    # White space or a BOM before the declaration, and the file is still refused without them.
    LEADING_JUNK_AND_OTHER_DAMAGE = "leading_junk_and_other_damage"
    # Nothing before the declaration that the parser would refuse: it is damaged somewhere else.
    OTHER_DAMAGE = "other_damage"


@dataclass(frozen=True)
class _Prefix:
    end: int  # where the declaration starts
    bom: bool  # a BOM is part of what the parser refuses


def _prefix(data: bytes) -> _Prefix | None:
    """The bytes before the declaration, when they are only white space and BOMs and the parser would refuse
    them; None when there is no declaration after them, or nothing the parser refuses."""
    index = boms = spaces = 0
    bom_after_start = False
    limit = min(len(data), MAX_PREFIX_BYTES)
    while index < limit:
        if data.startswith(_BOM, index):
            boms += 1
            bom_after_start = bom_after_start or index > 0
            index += len(_BOM)
        elif data[index] in _WHITE_SPACE:
            spaces += 1
            index += 1
        else:
            break
    if not data.startswith(_DECLARATION, index):
        return None
    if spaces == 0 and boms <= 1:
        return None  # nothing, or one BOM at the very start: the parser takes that
    return _Prefix(index, bom=bom_after_start)


def _parses(data: bytes) -> bool:
    try:
        xmlsafe.parse(data, Stage.LOAD)
    except EngineError:
        return False
    return True


def xml_damage(data: bytes) -> XmlDamage:
    """Which case an XML file is (``data`` after gunzip). Parses the file at most twice."""
    if _parses(data):
        return XmlDamage.NOT_DAMAGED
    prefix = _prefix(data)
    if prefix is None:
        return XmlDamage.OTHER_DAMAGE
    if not _parses(data[prefix.end:]):
        return XmlDamage.LEADING_JUNK_AND_OTHER_DAMAGE
    return XmlDamage.BOM_BEFORE_DECLARATION if prefix.bom else XmlDamage.WHITESPACE_BEFORE_DECLARATION


def without_prefix(data: bytes) -> bytes | None:
    """The file from its declaration on, when only white space and BOMs the parser refuses come before it;
    else None. For the diagnosis only: no reader uses it."""
    prefix = _prefix(data)
    return data[prefix.end:] if prefix is not None else None


@dataclass(frozen=True)
class XmlDiagnosis:
    damage: XmlDamage
    # The engine's verdict on the file without its prefix: "ok" (it reads), the reader's code, or None (no
    # prefix to take away, or the file is no XML workout).
    read_without_prefix: str | None


def diagnose(loaded: LoadedFile) -> XmlDiagnosis:
    """The diagnosis of a loaded GPX or TCX file the reader refused as ``xml_malformed``."""
    if loaded.format not in (SourceFormat.GPX, SourceFormat.TCX):
        return XmlDiagnosis(XmlDamage.OTHER_DAMAGE, None)
    damage = xml_damage(loaded.data)
    if damage not in (XmlDamage.WHITESPACE_BEFORE_DECLARATION, XmlDamage.BOM_BEFORE_DECLARATION):
        return XmlDiagnosis(damage, None)
    trimmed = without_prefix(loaded.data)
    if trimmed is None:  # pragma: no cover - xml_damage found a prefix
        return XmlDiagnosis(damage, None)
    try:
        read_loaded(replace(loaded, data=trimmed))
    except EngineError as error:
        return XmlDiagnosis(damage, error.code.value)
    return XmlDiagnosis(damage, "ok")


__all__ = ["MAX_PREFIX_BYTES", "XmlDamage", "XmlDiagnosis", "diagnose", "without_prefix",
           "xml_damage"]
