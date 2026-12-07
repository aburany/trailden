"""The one clock of the web app's endpoints: "now", in one place, so tests can set it.

The API asks ``clock.now()`` (always through the module, so a test that sets the clock reaches it) and hands
the moment to the readers, which take ``now`` or ``today`` as an argument and never read a clock of their own
when they are given one. A test sets the clock with the ``clock_at`` fixture (``web/tests/conftest.py``),
which replaces ``now`` here.
"""

from __future__ import annotations

from datetime import date, datetime, tzinfo

from django.utils import timezone


def now() -> datetime:
    """The moment, aware, in UTC."""
    return timezone.now()


def today_in(zone: tzinfo) -> date:
    """Today in ``zone`` (an athlete's home zone): the date a page calls "today"."""
    return now().astimezone(zone).date()
