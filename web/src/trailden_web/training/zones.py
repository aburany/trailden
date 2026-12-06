"""The athlete's home time zone: a named zone from the IANA database, such as ``Europe/Budapest``.

It says which local day a workout belongs to when its file recorded no offset (``days.py``). A name is checked
when it is saved: it must be one of the zones Python knows (``zoneinfo.available_timezones()``) and must load.
Python reads the zones from the system or from the ``tzdata`` package; on the NAS that package comes in only
through ``procrastinate`` -> ``python-dateutil`` (``uv.lock``), and a test loads a zone with the system's
database switched off, so losing it shows there and not on the NAS.

A home zone is a hint at where the athlete lives: it never goes into a log line or an error text.
"""

from __future__ import annotations

import re
from zoneinfo import ZoneInfo, available_timezones

DEFAULT_HOME_ZONE = "Europe/Budapest"
MAX_ZONE_NAME = 64
# The shape of an IANA name: words joined by "/". The database checks it too (models.AthleteProfile).
ZONE_NAME_SHAPE = r"^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+)*$"
# Names the database lists that are not a place: the computer's own zone, and a zone that means "unknown".
NOT_A_PLACE: tuple[str, ...] = ("localtime", "posixrules", "Factory")

_SHAPE = re.compile(ZONE_NAME_SHAPE)


class ZoneRefused(ValueError):
    """Not a named time zone. The text is fixed: it never repeats the name."""

    def __init__(self) -> None:
        super().__init__("not a named time zone (such as Europe/Budapest)")


def checked_zone(name: object) -> ZoneInfo:
    """The zone of ``name``, or ``ZoneRefused``."""
    if (not isinstance(name, str) or len(name) > MAX_ZONE_NAME or not _SHAPE.fullmatch(name)
            or name in NOT_A_PLACE or name not in available_timezones()):
        raise ZoneRefused
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 (a folder, a broken file: any failure means "not a zone")
        raise ZoneRefused from None
