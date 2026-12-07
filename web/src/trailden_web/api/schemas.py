"""The shapes the API answers and takes (the contract ``web/openapi.json`` is made from).

The rules for every shape are in ``web/README.md``, "The API": units in the names, UTC instants with the
server's ``day`` and ``local_start`` next to them, fixed codes instead of sentences.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from ninja import Field, Schema

from trailden_web.training.zones import MAX_ZONE_NAME

# The one type of every float the API takes, in a body or a query: finite only. The JSON parser refuses the
# tokens NaN and Infinity, but ``1e999`` is a number to it, which Python reads as infinity, and a query (or a
# string in a body) can say "nan" or "inf": pydantic takes all of them as a float unless told not to. Stored,
# one such value would make every later read fail. A test reads every input schema for a bare ``float``.
Finite = Annotated[float, Field(allow_inf_nan=False)]


class ErrorItem(Schema):
    loc: list[str | int]  # where: "body", then the field's name (a list's index is a number)
    type: str  # which rule: a fixed code (pydantic's, or the endpoint's)


class Error(Schema):
    """Every answer other than 2xx."""

    code: str  # a fixed code: "not_found", "csrf_failed", "invalid_request", "zone_refused" ...
    detail: list[ErrorItem] | None = None  # only on a 422


class Counts(Schema):
    workouts: int  # activities stored
    files_waiting: int  # files stored and not processed yet
    files_failed: int  # files the engine refused (or that failed for another reason)


class Me(Schema):
    """Who is signed in, and what every page needs before it asks for anything else."""

    email: str
    home_zone: str  # an IANA name, such as "Europe/Budapest"
    today: date  # today in the home zone: the server says what today is, never the browser
    first_workout_day: date | None  # the local day of the first workout; None: no workouts yet
    last_workout_day: date | None
    counts: Counts
    release: str | None  # "vN.N.N", or None when the release file can't be read
    csrf_token: str  # send it as X-CSRFToken on every call that is not GET (the cookie is HttpOnly)


class HomeZoneIn(Schema):
    home_zone: str = Field(max_length=MAX_ZONE_NAME)


class HomeZone(Schema):
    home_zone: str
    today: date  # today in the new home zone


def responses(ok: Any, *errors: int) -> dict[int, Any]:
    """An operation's answers for the schema: ``ok`` on 200, ``Error`` on 403 (no CSRF token), 500 and
    ``errors``."""
    return {200: ok, **dict.fromkeys((403, *errors, 500), Error)}
