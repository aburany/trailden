"""Unpacking what Garmin sends for one workout: limits on the number and the size of the files. Of a member's
name (it may hold a person's) only the file extension and the workout id it starts with are kept."""

from __future__ import annotations

import io
import re
import zipfile
from typing import NamedTuple

from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_connectors.garmin import MAX_DOWNLOAD_BYTES

MAX_MEMBERS = 20
MAX_UNPACKED_BYTES = 4 * MAX_DOWNLOAD_BYTES
_EXTENSION = re.compile(r"\.([A-Za-z0-9]{1,8})$")
_LEADING_ID = re.compile(r"(?:^|/)([1-9][0-9]{0,18})(?=[_.])[^/]*$", re.ASCII)


class Member(NamedTuple):
    extension: str  # "(none)" without one
    data: bytes
    number: int | None = None  # the id the name starts with ("<id>_ACTIVITY.fit"), if it does


def unpack(body: bytes) -> tuple[str, list[Member]]:
    """The files in Garmin's download. Never raises anything but ``ConnectorError``."""
    if body[:4] != b"PK\x03\x04":
        return "a single file", [Member("(no name)", body)]
    files: list[Member] = []
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            members = [info for info in archive.infolist() if not info.is_dir()]
            if len(members) > MAX_MEMBERS:
                raise ConnectorError(ErrorCode.DOWNLOAD_TOO_LARGE, stage="unpack")
            for info in members:
                with archive.open(info) as handle:
                    data = handle.read(MAX_DOWNLOAD_BYTES + 1)
                total += len(data)
                if len(data) > MAX_DOWNLOAD_BYTES or total > MAX_UNPACKED_BYTES:
                    raise ConnectorError(ErrorCode.DOWNLOAD_TOO_LARGE, stage="unpack")
                files.append(Member(_extension(info.filename), data, _leading_id(info.filename)))
    except ConnectorError:
        raise
    except Exception as exc:  # noqa: BLE001 (deliberate) BadZipFile, encrypted or unsupported members, zlib errors...
        raise ConnectorError(ErrorCode.DOWNLOAD_NOT_A_FILE, stage="unpack", cause=exc) from None
    return "a ZIP", files


def _extension(name: str) -> str:
    match = _EXTENSION.search(name)
    return match.group(1).lower() if match else "(none)"


def _leading_id(name: str) -> int | None:
    match = _LEADING_ID.search(name)
    return int(match.group(1)) if match else None
