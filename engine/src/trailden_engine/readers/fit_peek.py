"""A FIT file's ``file_id``, read cheaply: the first few hundred bytes, no CRC, no full decode.

A Garmin export holds thousands of FIT files that are not workouts (monitoring, sleep, HRV, settings). An
importer needs to know which ones are activities without decoding them all: Garmin's SDK keeps every message
as a Python dict, and checking a file's CRC reads it to its end. The FIT protocol puts ``file_id`` first, so
this reads the header and the records up to the first data message, and nothing more:

- the 12- or 14-byte header (its size, the ``.FIT`` mark; the header's CRC is not checked: that is the full
  reader's work, ``readers.fit.integrity_ok``);
- definition messages (little- or big-endian, with or without developer fields), up to the first data
  message, which must be ``file_id`` (global message 0);
- of ``file_id``: ``type`` (field 0), ``manufacturer`` (1), ``serial_number`` (3) and ``time_created`` (4),
  each only at its own size, and as Garmin's SDK reads them: a field's "invalid" value is no value, and
  ``time_created`` counts seconds from 1989-12-31 00:00 UTC.

Anything else is a fixed code (``PeekCode``), never a guess: the caller decodes such a file in full. Whatever
this says of an activity file is checked against the full decoder's ``file_id`` by the importer (and against
the SDK on every made-up file by the tests). Nothing here raises: the bytes are untrusted.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal

from garmin_fit_sdk import Profile

# What the peek reads of a file: ``file_id`` comes first, so a few hundred bytes are plenty; 4 KiB also covers
# a file whose first definitions carry many developer fields.
PEEK_BYTES = 4096
# Definition messages are allowed before the first data message, up to this many.
_MAX_DEFINITIONS = 16
FIT_EPOCH = datetime(1989, 12, 31, tzinfo=UTC)
FILE_ID = 0  # the global message number of file_id
ACTIVITY = 4  # file_id.type of an activity (Garmin's profile)
_FILE_TYPES: dict[int, str] = {int(number): str(name) for number, name in Profile["types"]["file"].items()}

# (field number, size) of the four fields read; a field of another size is not read (an array, or a writer of
# its own: the full decoder decides those).
_TYPE = (0, 1)
_MANUFACTURER = (1, 2)
_SERIAL = (3, 4)
_TIME_CREATED = (4, 4)
_WANTED = (_TYPE, _MANUFACTURER, _SERIAL, _TIME_CREATED)
# The base types (their number: the low five bits of the definition's byte) whose "no value" is 0, and the
# signed ones (their "no value" is the largest positive number); every other integer's is all bits set. As
# the SDK reads them: by the base type the file's definition gives, not by the profile.
_ZERO_INVALID = frozenset({0x0A, 0x0B, 0x0C, 0x10})  # uint8z, uint16z, uint32z, uint64z
_SIGNED = frozenset({0x01, 0x03, 0x05, 0x0E})  # sint8, sint16, sint32, sint64


class PeekCode(StrEnum):
    OK = "ok"
    NOT_FIT = "not_fit"  # no FIT header (size 12 or 14 and ".FIT")
    TRUNCATED = "truncated"  # the bytes end before file_id was read
    COMPRESSED_TIMESTAMP_FIRST = "compressed_timestamp_first"  # a data record of that kind before file_id
    UNDEFINED_LOCAL_MESSAGE = "undefined_local_message"  # a data record with no definition before it
    BAD_DEFINITION = "bad_definition"  # an architecture other than little- or big-endian
    TOO_MANY_DEFINITIONS = "too_many_definitions"  # more than _MAX_DEFINITIONS before the first data record
    FIRST_MESSAGE_NOT_FILE_ID = "first_message_not_file_id"


@dataclass(frozen=True)
class FileIdPeek:
    code: PeekCode
    type_number: int | None = None
    manufacturer: int | None = None
    serial_number: int | None = None
    time_created: datetime | None = None

    @property
    def is_activity(self) -> bool:
        return self.code is PeekCode.OK and self.type_number == ACTIVITY

    @property
    def type_label(self) -> str:
        """The type as it may be shown (as the inventory shows it): a name from Garmin's profile, or the
        number of a type the profile does not name; "(no type)" without one."""
        if self.type_number is None:
            return "(no type)"
        return _FILE_TYPES.get(self.type_number, f"type {self.type_number}")


def type_label_of(kind: str | None) -> str:
    """The label of a type as Garmin's SDK decodes it (``readers.fit.fit_file_type``: a profile name or a
    number), the way ``FileIdPeek.type_label`` shows it; anything else is "(other)", never the text."""
    if kind is None:
        return "(no type)"
    if kind in _FILE_TYPES.values():
        return kind
    if kind.isascii() and kind.isdigit() and int(kind) <= 255:
        return _FILE_TYPES.get(int(kind), f"type {int(kind)}")
    return "(other)"


@dataclass(frozen=True)
class _Definition:
    global_number: int
    endian: str  # "<" or ">"
    fields: tuple[tuple[int, int, int], ...]  # (number, size, base type)
    developer_bytes: int


def peek_file_id(head: bytes) -> FileIdPeek:
    """``file_id`` from the first bytes of a FIT file (``PEEK_BYTES`` are enough; more are fine)."""
    if len(head) < 12 or head[0] not in (12, 14) or head[8:12] != b".FIT":
        return FileIdPeek(PeekCode.NOT_FIT)
    position = head[0]
    definitions: dict[int, _Definition] = {}
    for _ in range(_MAX_DEFINITIONS + 1):
        if position >= len(head):
            return FileIdPeek(PeekCode.TRUNCATED)
        record = head[position]
        position += 1
        if record & 0x80:
            return FileIdPeek(PeekCode.COMPRESSED_TIMESTAMP_FIRST)
        local = record & 0x0F
        if record & 0x40:
            parsed = _definition(head, position, has_developer_fields=bool(record & 0x20))
            if isinstance(parsed, PeekCode):
                return FileIdPeek(parsed)
            definitions[local], position = parsed
            continue
        definition = definitions.get(local)
        if definition is None:
            return FileIdPeek(PeekCode.UNDEFINED_LOCAL_MESSAGE)
        if definition.global_number != FILE_ID:
            return FileIdPeek(PeekCode.FIRST_MESSAGE_NOT_FILE_ID)
        return _file_id(head, position, definition)
    return FileIdPeek(PeekCode.TOO_MANY_DEFINITIONS)


def _definition(head: bytes, position: int, *,
                has_developer_fields: bool) -> tuple[_Definition, int] | PeekCode:
    if position + 5 > len(head):
        return PeekCode.TRUNCATED
    architecture = head[position + 1]
    if architecture not in (0, 1):
        return PeekCode.BAD_DEFINITION
    endian = "<" if architecture == 0 else ">"
    global_number = struct.unpack_from(f"{endian}H", head, position + 2)[0]
    count = head[position + 4]
    position += 5
    if position + 3 * count > len(head):
        return PeekCode.TRUNCATED
    fields = tuple((head[position + 3 * i], head[position + 3 * i + 1], head[position + 3 * i + 2])
                   for i in range(count))
    position += 3 * count
    developer_bytes = 0
    if has_developer_fields:
        if position + 1 > len(head):
            return PeekCode.TRUNCATED
        developer_count = head[position]
        position += 1
        if position + 3 * developer_count > len(head):
            return PeekCode.TRUNCATED
        developer_bytes = sum(head[position + 3 * i + 1] for i in range(developer_count))
        position += 3 * developer_count
    return _Definition(global_number, endian, fields, developer_bytes), position


def _file_id(head: bytes, position: int, definition: _Definition) -> FileIdPeek:
    size = sum(field[1] for field in definition.fields) + definition.developer_bytes
    if position + size > len(head):
        return FileIdPeek(PeekCode.TRUNCATED)
    values: dict[int, int] = {}
    order: Literal["little", "big"] = "little" if definition.endian == "<" else "big"
    for number, field_size, base in definition.fields:
        raw = head[position:position + field_size]
        position += field_size
        if (number, field_size) not in _WANTED:
            continue
        kind = base & 0x1F
        signed = kind in _SIGNED
        value = int.from_bytes(raw, order, signed=signed)
        invalid = 0 if kind in _ZERO_INVALID else (1 << (8 * field_size - 1)) - 1 if signed \
            else (1 << (8 * field_size)) - 1
        if value != invalid:
            values[number] = value
    created = values.get(_TIME_CREATED[0])
    return FileIdPeek(
        PeekCode.OK,
        type_number=values.get(_TYPE[0]),
        manufacturer=values.get(_MANUFACTURER[0]),
        serial_number=values.get(_SERIAL[0]),
        time_created=FIT_EPOCH + timedelta(seconds=created) if created is not None else None,
    )
