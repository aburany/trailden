"""Which local day a workout belongs to: the one rule every later step uses.

Ákos' rule (6 Dec): a workout belongs to the local day of its start, in the time zone the watch recorded.
A run at 23:30 in New York counts on that day, not on the next day in Budapest. A file that recorded no time
zone (GPX, TCX, many FIT files) uses the athlete's home time zone at that instant, so summer and winter time
count.

What a watch records is an offset from UTC, not a named zone (FIT ``activity.local_timestamp``). An offset
outside UTC-12:00 to UTC+14:00 (the range of the world's zones), or not a whole multiple of 15 minutes (every
zone in use is), counts as no offset at all: it is a broken or hand-made file, and the home zone is the safer
guess.

The offset is a hint at where the athlete was: it never goes into a report meant for pasting, a log line or a
job's arguments.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone, tzinfo

MIN_OFFSET_MIN = -12 * 60  # UTC-12:00
MAX_OFFSET_MIN = 14 * 60  # UTC+14:00
OFFSET_STEP_MIN = 15


def plausible_offset_min(minutes: object) -> bool:
    """A whole number of minutes in the range, in 15-minute steps. Booleans are not numbers here."""
    return (isinstance(minutes, int) and not isinstance(minutes, bool)
            and MIN_OFFSET_MIN <= minutes <= MAX_OFFSET_MIN and minutes % OFFSET_STEP_MIN == 0)


def offset_min_from_seconds(seconds: object) -> int | None:
    """The offset in minutes from one in whole seconds, or None when it is not plausible. Checked in seconds,
    so 3599 s is refused instead of being rounded to an hour."""
    if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds % (OFFSET_STEP_MIN * 60) != 0:
        return None
    minutes = seconds // 60
    return minutes if plausible_offset_min(minutes) else None


def local_start(start: datetime, utc_offset_min: int | None, home: tzinfo) -> datetime:
    """The start as the athlete's clock showed it: in the recorded offset when there is a plausible one, else
    in ``home`` (a named zone such as ``ZoneInfo("Europe/Budapest")``) at that instant.

    ``start`` must carry its time zone: a naive time would silently be read in the computer's own zone."""
    if start.tzinfo is None or start.utcoffset() is None:
        raise ValueError("the start must carry a time zone (UTC)")
    zone: tzinfo = home
    if utc_offset_min is not None and plausible_offset_min(utc_offset_min):
        zone = UTC if utc_offset_min == 0 else timezone(timedelta(minutes=utc_offset_min))
    return start.astimezone(zone)


def local_day(start: datetime, utc_offset_min: int | None, home: tzinfo) -> date:
    """The day a workout belongs to: the date of its local start (see ``local_start``)."""
    return local_start(start, utc_offset_min, home).date()


def week_start(day: date) -> date:
    """The Monday that starts the week of ``day``: a week runs Monday to Sunday in the home zone, and a
    workout belongs to the week of its local day (``local_day``). The one week rule every step uses."""
    return day - timedelta(days=day.weekday())
